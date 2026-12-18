from __future__ import annotations

import asyncio
import copy
import hashlib
import inspect
import json
import logging
import os
import re
import socket
import shutil
import sys
import ctypes
import time
import zipfile
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Callable, Protocol
from urllib.parse import urlparse
from uuid import uuid4

from .archive_validation import ArchiveValidationError, validate_rar
from .browser_download import BrowserDownloadMonitor, DownloadCancelled
from .models import SourceMessage
from .browser_profiles import launch_browser_context
from .download_scheduler import DownloadScheduler
from .download_diagnostics import DownloadTrace
from .download_resume import DownloadCheckpoint
from .model_grouping import annotate_model_groups, model_group_info
from .runtime import telegram_crypto_backend
from .telegram_sources import message_topic_id, source_scope


class TelegramAdapter(Protocol):
    def fetch_messages(self, chat: str, message_ids: list[int], channel_url: str = "", mode: str = "message_ids", limit: int = 20) -> list[SourceMessage]: ...


class CloudStorageAdapter(Protocol):
    def upload(self, local_path: Path, remote_folder: str) -> str: ...


def has_real_avatar(entity) -> bool:
    """Return whether a Telethon entity has a downloadable profile photo."""
    photo = getattr(entity, "photo", None)
    if photo is None or type(photo).__name__ == "ChatPhotoEmpty":
        return False
    return bool(getattr(photo, "photo_id", 0) or getattr(photo, "dc_id", 0))


class LocalTelegramAdapter:
    """本地验收适配器：从 inbox 读取预置素材，不连接 Telegram。"""

    def __init__(self, inbox_dir: Path):
        self.inbox_dir = inbox_dir

    def fetch_messages(self, chat: str, message_ids: list[int], channel_url: str = "", mode: str = "message_ids", limit: int = 20) -> list[SourceMessage]:
        attachments = sorted(path for path in self.inbox_dir.iterdir() if path.is_file())
        return [
            SourceMessage(
                message_id=message_ids[0] if message_ids else 0,
                chat=chat or "local-inbox",
                text="Local inbox fixture",
                attachment_paths=attachments,
            )
        ]


def parse_telegram_api_proxy(value: str) -> dict | None:
    if not isinstance(value, str):
        raise ValueError("Telegram API 代理地址必须为字符串")
    if not value:
        return None
    if re.search(r"\s", value):
        raise ValueError("Telegram API 代理地址不能包含空白字符")
    parsed = urlparse(value)
    try:
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Telegram API 代理主机或端口无效") from exc
    if (parsed.scheme not in {"socks5", "http"} or not host or not port or "@" in parsed.netloc
            or parsed.path or parsed.query or parsed.fragment):
        raise ValueError("Telegram API 代理须为 socks5://主机:端口 或 http://主机:端口，不包含账号密码")
    return {"proxy_type": parsed.scheme, "addr": host, "port": port, "rdns": True}


def parse_telegram_dc2_server(value: str) -> tuple[str, int] | None:
    if value == "":
        return None
    if value != "149.154.167.50:443":
        raise ValueError("仅支持图中的 DC 2 生产地址 149.154.167.50:443，不使用测试服务器")
    return "149.154.167.50", 443


class _TransferEvents:
    """One attachment's snapshots; byte counts and rates never come from a timer."""

    def __init__(self, callback, message_id: int, chat: str, name: str, title: str, size=0,
                 *, topic_id: int = 0, source_kind: str = "channel"):
        self.callback = callback
        self.data = dict(message_id=message_id, chat=chat, filename=name,
                         title=re.sub(r"\s+", " ", title).strip()[:180] or name,
                         size=size or 0, received=0, speed=0, eta=None, image_paths=[],
                         image_source="", image_message_ids=[], image_group_id="")
        self.data.update(topic_id=topic_id, source_kind=source_kind)
        self.data.update(resumable=False, resumed_bytes=0, average_speed=0,
                         download_phase="", download_note="", download_engine="telethon")
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", chat) and chat != "joinchat" and message_id > 0:
            self.data["source_url"] = f"https://t.me/{chat}/{message_id}"
        elif re.fullmatch(r"-[0-9]+", chat) and int(chat) < -1000000000000 and message_id > 0:
            self.data["source_url"] = f"https://t.me/c/{-int(chat) - 1000000000000}/{message_id}"
        self.sample_time = None
        self.sample_bytes = 0
        self.samples = deque()
        self.last_emit = None
        self.started_at = None
        self.started_bytes = 0
        self.reported_bytes = False
        self.terminal = False

    def emit(self, status: str, **fields) -> None:
        if self.terminal:
            return
        self.data.update(fields, download_status=status)
        if status != "downloading":
            self.data.update(speed=0, eta=None)
        self.terminal = status in {"completed", "failed", "cancelled"}
        if self.callback is not None:
            try:
                self.callback({**self.data, "image_paths": list(self.data["image_paths"]),
                               "image_message_ids": list(self.data["image_message_ids"])})
            except (Exception, asyncio.CancelledError):
                logging.exception("下载事件回调失败，继续处理附件")

    def start(self, received: int = 0) -> None:
        self.sample_time = time.monotonic()
        self.started_at = self.sample_time
        self.sample_bytes = self.started_bytes = received
        self.samples = deque([(self.sample_time, received)])
        self.last_emit = self.sample_time
        self.emit("downloading", received=received, resumed_bytes=received,
                  download_phase="transferring", download_note="")

    def progress(self, received: int, size: int | None) -> None:
        now = time.monotonic()
        if self.started_at is None:
            self.start()
        self.samples.append((now, received))
        while len(self.samples) > 2 and self.samples[1][0] <= now - 5:
            self.samples.popleft()
        sampled_at, sampled_bytes = self.samples[0]
        elapsed = now - sampled_at
        speed = max(0, received - sampled_bytes) / elapsed if elapsed >= 1 else 0
        total_elapsed = now - self.started_at
        average = max(0, received - self.started_bytes) / total_elapsed if total_elapsed >= 1 else 0
        total = size if size is not None else self.data["size"]
        eta = max(0, total - received) / speed if total > 0 and speed > 0 else None
        self.data.update(received=received, size=total, speed=speed, eta=eta,
                         average_speed=average, download_phase="transferring", download_note="")
        if (not self.reported_bytes and received > self.started_bytes
                or now - self.last_emit >= 1 or received == total):
            self.reported_bytes = received > self.started_bytes
            self.last_emit = now
            self.emit("downloading")

    def fail(self, error: BaseException, local_path: Path | None = None) -> None:
        cause = error
        while cause is not None:
            if getattr(cause, "local_path", None):
                local_path = Path(cause.local_path)
                break
            cause = cause.__cause__
        fields = {"error": f"{type(error).__name__}: {error}"}
        if local_path is not None:
            fields["local_path"] = str(local_path.resolve())
        status = "cancelled" if isinstance(error, (DownloadCancelled, asyncio.CancelledError, KeyboardInterrupt)) else "failed"
        self.emit(status, **fields)


_PREVIEW_TIMEOUT_SECONDS = 3.0
_PHOTO_LOOKUP_TIMEOUT_SECONDS = 15.0
_PHOTO_TIMEOUT_SECONDS = 30.0
_ALBUM_TIMEOUT_SECONDS = 90.0
_CATALOG_COVER_CONCURRENCY = 4
_CATALOG_PREVIEW_TIMEOUT_SECONDS = 30.0
_CATALOG_FULL_TIMEOUT_SECONDS = 90.0
_CHANNEL_LIST_TIMEOUT_SECONDS = 180.0
_CHANNEL_AVATAR_TIMEOUT_SECONDS = 4.0
_CHANNEL_AVATAR_BATCH_TIMEOUT_SECONDS = 30.0
_ARCHIVE_PARALLEL_MIN_BYTES = 8 * 1024 * 1024
_ARCHIVE_REQUEST_BYTES = 512 * 1024
_ARCHIVE_CHUNK_TIMEOUT_SECONDS = 60.0
_ARCHIVE_CHUNK_RETRIES = 2
_ARCHIVE_RETRY_DELAY_SECONDS = 1.0
_ARCHIVE_CONNECTION_RECOVERIES = 3
_ARCHIVE_CONNECT_TIMEOUT_SECONDS = 45.0


class _DownloadChunkError(ConnectionError):
    def __init__(self, offset: int, cause: Exception):
        reason = (f"等待分块超过 {_ARCHIVE_CHUNK_TIMEOUT_SECONDS:g} 秒"
                  if isinstance(cause, TimeoutError) else str(cause) or type(cause).__name__)
        super().__init__(f"Telegram 分块传输失败: offset={offset}; {reason}")
        self.offset = offset


def _retryable_download_error(error: Exception) -> bool:
    if isinstance(error, (TimeoutError, ConnectionError, OSError, EOFError)):
        return True
    try:
        from telethon.errors import ServerError, TimedOutError
    except ImportError:
        return False
    return isinstance(error, (ServerError, TimedOutError))


class TelethonTelegramAdapter:
    """Telegram 实际适配器；需要额外安装 telethon 并完成首次登录。

    on_event receives synchronous dict snapshots (bytes, bytes/second, seconds).
    Without a callback, preview downloads are disabled and CLI output is unchanged.
    """

    def __init__(self, api_id: int, api_hash: str, session_path: str | Path, download_dir: Path,
                 scan_limit: int = 200, archive_test_executable_path: str = "",
                 archive_test_timeout_seconds: int = 600, proxy_url: str = "",
                 dc2_server: str = "", download_start_timeout_seconds: int = 180,
                 download_transfer_timeout_seconds: int = 3600, stop_event: Event | None = None,
                 on_event: Callable[[dict], None] | None = None,
                 exclude_forwarded_posts: bool = False, download_workers: int = 4,
                 download_file_concurrency: int = 2, source_kind: str = "channel", topic_id: int = 0,
                 download_engine: str = "telethon", proxy_mode: str = "manual", ghelper_profile: str = ""):
        from .ghelper_proxy import validate_settings
        validate_settings(proxy_mode, ghelper_profile)
        if not api_id or not api_hash:
            raise ValueError("Telegram 适配器需要 api_id 和 api_hash")
        if type(download_workers) is not int or not 1 <= download_workers <= 8:
            raise ValueError("download_workers 必须为 1 到 8 的整数")
        if type(download_file_concurrency) is not int or not 1 <= download_file_concurrency <= 2:
            raise ValueError("download_file_concurrency 必须为 1 到 2 的整数")
        self.api_id = api_id
        self.api_hash = api_hash
        self.session_path = str(session_path)
        self.download_dir = Path(download_dir)
        self.scan_limit = scan_limit
        self.archive_test_executable_path = archive_test_executable_path
        self.archive_test_timeout_seconds = archive_test_timeout_seconds
        self.proxy_mode, self.ghelper_profile = proxy_mode, ghelper_profile
        self.proxy_url = proxy_url
        if proxy_mode == "auto":
            parse_telegram_api_proxy(proxy_url)
        self.proxy = parse_telegram_api_proxy(proxy_url) if proxy_mode == "manual" else None
        self.dc2_server = parse_telegram_dc2_server(dc2_server)
        self.download_start_timeout_seconds = download_start_timeout_seconds
        self.download_transfer_timeout_seconds = download_transfer_timeout_seconds
        self.download_workers = download_workers
        self.download_file_concurrency = download_file_concurrency
        if not isinstance(download_engine, str) or download_engine not in {"telethon", "tdlib"}:
            raise ValueError("Telegram 下载引擎必须为 telethon 或 tdlib")
        self.download_engine = download_engine
        self.stop_event = stop_event
        self.on_event = on_event
        self.exclude_forwarded_posts = exclude_forwarded_posts
        source_scope("validation", topic_id)
        if source_kind not in {"channel", "supergroup", "forum"}:
            raise ValueError("Telegram 来源类型无效")
        self.source_kind = "forum" if topic_id else source_kind
        self.topic_id = topic_id

    def _client(self, *, session=None):
        self._prepare_proxy()
        from telethon.sync import TelegramClient
        backend = telegram_crypto_backend()
        logging.info("Telegram 下载解密组件: %s; 同时下载文件=%d, 单文件分块=%d, 媒体请求上限=%d",
                     backend, self.download_file_concurrency, self.download_workers, DownloadScheduler.request_limit)
        if backend == "Python":
            logging.warning("Telegram 正在使用较慢的 Python 解密，请安装 cryptg 或更新便携包")
        if self.proxy:
            try:
                import python_socks  # noqa: F401
            except ImportError as exc:
                raise RuntimeError("Telegram API 代理依赖缺失，请重新安装 requirements.txt 或更新便携包") from exc
        client_type = TelegramClient
        if self.dc2_server:
            dc2_server = self.dc2_server

            # Telethon resolves media DCs independently of the session's initial DC.
            class Dc2TelegramClient(TelegramClient):
                async def _get_dc(self, dc_id, cdn=False):
                    dc = await super()._get_dc(dc_id, cdn=cdn)
                    if dc_id == 2 and not cdn:
                        selected = copy.copy(dc)
                        selected.ip_address, selected.port = dc2_server
                        logging.info("Telegram API 跨 DC 文件连接使用 DC 2 生产节点: %s:%d",
                                     *dc2_server)
                        return selected
                    return dc

            client_type = Dc2TelegramClient
        options = {"proxy": self.proxy} if self.proxy else {}
        if self.proxy_mode in {"auto", "ghelper"}:
            options["timeout"] = 50
        if session is not None:
            options["receive_updates"] = False
        client = client_type(self.session_path if session is None else session,
                             self.api_id, self.api_hash, **options)
        if self.dc2_server:
            session = client.session
            if session.dc_id in (0, 2) and session.auth_key is None:
                session.set_dc(2, *self.dc2_server)
                session.save()
                logging.info("Telegram API 使用可选的 DC 2 生产节点: %s:%d", *self.dc2_server)
            elif session.server_address != self.dc2_server[0]:
                logging.info("Telegram API 已有会话密钥或其他 DC，保留会话原节点: %s:%s",
                             session.server_address, session.port)
        if self.proxy:
            logging.info("Telegram API 使用代理: %s://%s:%d",
                         self.proxy["proxy_type"], self.proxy["addr"], self.proxy["port"])
        return client

    def _prepare_proxy(self) -> None:
        if self.proxy_mode == "auto":
            from .telegram_proxy import proxy_for_telegram
            self.proxy = proxy_for_telegram(self.ghelper_profile, self.proxy_url)
        elif self.proxy_mode == "ghelper":
            from .ghelper_proxy import proxy_for_ghelper
            self.proxy = proxy_for_ghelper(self.ghelper_profile)

    def _check_proxy(self) -> None:
        if self.proxy_mode == "auto":
            from .telegram_proxy import get_bridge
            # Check the selected route before Telethon turns a bridge failure into
            # a generic connection exception. TDLib has its own status reporting.
            get_bridge(self.ghelper_profile, self.proxy_url).ensure_available()
        self._prepare_proxy()
        if self.proxy and self.proxy["addr"] in {"127.0.0.1", "localhost", "::1"}:
            try:
                with socket.create_connection((self.proxy["addr"], self.proxy["port"]), timeout=1):
                    pass
            except OSError as exc:
                raise RuntimeError(
                    f"本机 API 代理 {self.proxy['addr']}:{self.proxy['port']} 未监听；"
                    "请启动代理服务，或在设置中改为代理软件实际监听的端口，然后重试") from exc

    def _new_download_client(self, original):
        from telethon.sessions import MemorySession

        session = MemorySession()
        session.set_dc(original.session.dc_id, original.session.server_address, original.session.port)
        session.auth_key = original.session.auth_key
        # Each recovery owns its transport. Never disconnect a sender shared by other files/photos.
        return self._client(session=session)

    def login(self) -> None:
        Path(self.session_path).parent.mkdir(parents=True, exist_ok=True)
        client = self._client()
        try:
            self._check_proxy()
            try:
                client.start()
            except (ConnectionError, OSError) as exc:
                raise RuntimeError("Telegram API 无法连接，请检查网络或配置的代理") from exc
            if not client.is_user_authorized():
                raise RuntimeError("Telegram API 授权未完成")
        finally:
            client.disconnect()
        logging.info("Telegram API 登录成功，会话已保存在本机")

    def list_joined_channels(self, *, limit: int | None = None,
                             avatar_dir: Path | None = None) -> list[dict]:
        """Read joined broadcast channels and supergroups, including archives."""
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 5000):
            raise ValueError("已加入频道扫描数量必须为 1 到 5000 的整数")
        Path(self.session_path).parent.mkdir(parents=True, exist_ok=True)
        client = self._client()
        rows, avatar_jobs = [], []

        async def resolve(value):
            return await value if inspect.isawaitable(value) else value

        def check_stop():
            if self.stop_event and self.stop_event.is_set():
                raise DownloadCancelled("已请求停止已加入频道扫描")

        async def scan():
            check_stop()
            await asyncio.to_thread(self._check_proxy)
            try:
                await resolve(client.connect())
            except (ConnectionError, OSError) as exc:
                raise RuntimeError("Telegram API 无法连接，请检查网络或配置的代理") from exc
            if not await resolve(client.is_user_authorized()):
                raise RuntimeError("Telegram API 尚未登录，请先在设置中完成账号授权")
            # folder=None includes both normal and archived dialogs in Telethon.
            iterator = client.iter_dialogs(limit=limit, folder=None)

            async def dialogs():
                if hasattr(iterator, "__aiter__"):
                    async for dialog in iterator:
                        yield dialog
                else:
                    for dialog in iterator:
                        yield dialog

            seen = set()
            async for dialog in dialogs():
                check_stop()
                entity = getattr(dialog, "entity", None)
                if (entity is None or not (getattr(entity, "broadcast", False)
                                          or getattr(entity, "megagroup", False))
                        or getattr(entity, "left", False)
                        or getattr(entity, "deactivated", False)
                        or type(entity).__name__ == "ChannelForbidden"):
                    continue
                identity = int(getattr(entity, "id", 0) or 0)
                if identity <= 0 or identity in seen:
                    continue
                seen.add(identity)
                username = str(getattr(entity, "username", "") or "").strip()
                title = str(getattr(entity, "title", "") or getattr(dialog, "name", "") or "").strip()
                url = f"https://t.me/{username}" if username else ""
                # Telethon marks channel peers by adding a 10^12 offset.
                key = username.lower() if username else str(-(1000000000000 + identity))
                row = {
                    "id": identity, "title": title or username or str(identity),
                    "username": username, "key": key, "target": url or key,
                    "url": url, "public": bool(username), "avatar_url": "",
                    "avatar_present": has_real_avatar(entity),
                    "verified": bool(getattr(entity, "verified", False)),
                    "scam": bool(getattr(entity, "scam", False)),
                    "fake": bool(getattr(entity, "fake", False)),
                    "kind": ("forum" if getattr(entity, "forum", False) else
                             "supergroup" if getattr(entity, "megagroup", False) else "channel"),
                    "forum": bool(getattr(entity, "forum", False)),
                }
                rows.append(row)
                if avatar_dir is not None and has_real_avatar(entity):
                    avatar_jobs.append((entity, row))
                await asyncio.sleep(0)

        async def avatars():
            from .workbench import image_type

            semaphore = asyncio.Semaphore(4)
            root = Path(avatar_dir).resolve()
            try:
                root.mkdir(parents=True, exist_ok=True)
            except OSError:
                logging.warning("频道头像缓存目录不可写，继续展示频道名称")
                return

            async def photo(entity, row):
                async with semaphore:
                    check_stop()
                    destination = root / f"{row['id']}.jpg"
                    metadata = root / f"{row['id']}.json"
                    version = int(getattr(entity.photo, "photo_id", 0) or 0)
                    avatar_url = f"/api/channel-avatar/{row['id']}?v={version}"
                    # Keep a previously downloaded avatar visible while a refresh
                    # is temporarily unavailable. The next scan will retry it.
                    try:
                        cached = json.loads(metadata.read_text(encoding="utf-8"))
                        cached_version = int(cached.get("photo_id", 0) or 0)
                        cached_digest = cached.get("sha256", "")
                        valid_cache = image_type(destination) == "image/jpeg"
                        if valid_cache and cached_digest:
                            digest = hashlib.sha256(destination.read_bytes()).hexdigest()
                            valid_cache = digest == cached_digest
                        if cached_version > 0 and valid_cache:
                            row["avatar_url"] = f"/api/channel-avatar/{row['id']}?v={cached_version}"
                    except (OSError, ValueError, TypeError, AttributeError):
                        pass
                    try:
                        cached = json.loads(metadata.read_text(encoding="utf-8"))
                        if (version and destination.resolve().parent == root
                                and metadata.resolve().parent == root
                                and image_type(destination) == "image/jpeg"
                                and cached.get("photo_id") == version
                                and (not cached.get("sha256")
                                     or hashlib.sha256(destination.read_bytes()).hexdigest() == cached["sha256"])):
                            row["avatar_url"] = avatar_url
                            return
                    except (OSError, ValueError, AttributeError):
                        pass
                    candidate = root / f"{row['id']}-{uuid4().hex}.jpg"
                    try:
                        returned = await asyncio.wait_for(
                            resolve(client.download_profile_photo(
                                entity, file=str(candidate), download_big=False)),
                            timeout=_CHANNEL_AVATAR_TIMEOUT_SECONDS,
                        )
                        source = Path(returned).resolve() if isinstance(returned, (str, Path)) else candidate
                        if source.parent != root or image_type(source) != "image/jpeg":
                            return
                        digest = hashlib.sha256(source.read_bytes()).hexdigest()
                        temporary_image = root / f".{row['id']}-{uuid4().hex}.jpg.tmp"
                        temporary_meta = root / f".{row['id']}-{uuid4().hex}.json.tmp"
                        source.replace(temporary_image)
                        with temporary_meta.open("w", encoding="utf-8", newline="") as handle:
                            handle.write(json.dumps({"photo_id": version, "sha256": digest}))
                            handle.flush()
                            os.fsync(handle.fileno())
                        temporary_image.replace(destination)
                        row["avatar_url"] = avatar_url
                        if metadata.resolve().parent == root:
                            temporary_meta.replace(metadata)
                        else:
                            temporary_meta.unlink(missing_ok=True)
                    except (OSError, ValueError, RuntimeError, asyncio.TimeoutError) as exc:
                        logging.debug("频道 %s 头像获取失败: %s", row["id"], exc)
                    except Exception as exc:
                        logging.debug("频道 %s 头像不可用: %s", row["id"], exc)
                    finally:
                        try:
                            candidate.unlink(missing_ok=True)
                            for temporary in root.glob(f".{row['id']}-*.tmp"):
                                temporary.unlink(missing_ok=True)
                        except OSError:
                            pass

            jobs = [asyncio.create_task(photo(entity, row)) for entity, row in avatar_jobs]
            try:
                await asyncio.wait_for(asyncio.gather(*jobs),
                                       timeout=_CHANNEL_AVATAR_BATCH_TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                logging.info("频道头像获取达到时间限制，频道列表已保留")
            finally:
                for job in jobs:
                    if not job.done():
                        job.cancel()
                await asyncio.gather(*jobs, return_exceptions=True)

        async def retrieve():
            await asyncio.wait_for(scan(), timeout=_CHANNEL_LIST_TIMEOUT_SECONDS)
            if avatar_jobs:
                await avatars()

        async def guarded():
            task = asyncio.create_task(retrieve())
            try:
                while True:
                    check_stop()
                    done, _ = await asyncio.wait((task,), timeout=0.2)
                    if done:
                        return await task
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await resolve(client.disconnect())

        try:
            coroutine = guarded()
            loop = getattr(client, "loop", None)
            loop.run_until_complete(coroutine) if loop is not None else asyncio.run(coroutine)
            rows.sort(key=lambda row: (row["title"].casefold(), row["id"]))
            logging.info("Telegram API 已加入频道扫描完成: %d 个频道", len(rows))
            return rows
        except asyncio.TimeoutError as exc:
            raise RuntimeError("获取账号频道超时，请检查网络或代理后重试") from exc

    def list_forum_topics(self, channel: str) -> list[dict]:
        from telethon.tl.functions.messages import GetForumTopicsRequest
        from telethon.tl.types import ForumTopic

        target = self.normalize_channel(channel)
        Path(self.session_path).parent.mkdir(parents=True, exist_ok=True)
        client = self._client()

        async def resolve(value):
            return await value if inspect.isawaitable(value) else value

        def check_stop():
            if self.stop_event and self.stop_event.is_set():
                raise DownloadCancelled("已请求停止话题扫描")

        async def scan():
            await resolve(client.connect())
            if not await resolve(client.is_user_authorized()):
                raise RuntimeError("Telegram API 尚未登录，请先在设置中完成账号授权")
            entity = await resolve(client.get_entity(target))
            if not getattr(entity, "forum", False):
                raise ValueError("该来源未开启论坛话题")
            peer = await resolve(client.get_input_entity(entity))
            offset_date, offset_id, offset_topic = 0, 0, 0
            rows, seen_offsets = {}, set()
            while True:
                check_stop()
                result = await resolve(client(GetForumTopicsRequest(
                    peer, offset_date=offset_date, offset_id=offset_id,
                    offset_topic=offset_topic, limit=100)))
                topics = [topic for topic in result.topics if isinstance(topic, ForumTopic)]
                for topic in topics:
                    rows[topic.id] = {"topic_id": topic.id, "title": topic.title,
                                      "closed": bool(topic.closed), "hidden": bool(topic.hidden),
                                      "top_message_id": topic.top_message}
                if not result.topics or len(rows) >= result.count:
                    return list(rows.values())
                if not topics:
                    raise RuntimeError("话题列表分页不完整，原列表已保留")
                last = topics[-1]
                messages = {message.id: message for message in result.messages}
                date = (last.date if getattr(result, "order_by_create_date", False)
                        else getattr(messages.get(last.top_message), "date", None))
                if date is None:
                    raise RuntimeError("话题分页游标缺失，原列表已保留")
                offset_date, offset_id, offset_topic = date, last.top_message, last.id
                marker = (offset_date, offset_id, offset_topic)
                if marker in seen_offsets:
                    raise RuntimeError("话题列表分页未前进，原列表已保留")
                seen_offsets.add(marker)

        async def guarded():
            task = asyncio.create_task(asyncio.wait_for(scan(), timeout=_CHANNEL_LIST_TIMEOUT_SECONDS))
            try:
                while True:
                    check_stop()
                    done, _ = await asyncio.wait((task,), timeout=0.2)
                    if done:
                        return await task
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await resolve(client.disconnect())

        try:
            coroutine = guarded()
            loop = getattr(client, "loop", None)
            return loop.run_until_complete(coroutine) if loop is not None else asyncio.run(coroutine)
        except asyncio.TimeoutError as exc:
            raise RuntimeError("获取话题列表超时，原列表已保留，请检查网络后重试") from exc

    def _validate_source(self, client, target) -> None:
        if hasattr(client, "get_entity"):
            entity = client.get_entity(target)
            if getattr(entity, "forum", False):
                self.source_kind = "forum"
            elif getattr(entity, "megagroup", False):
                self.source_kind = "supergroup"
            elif self.topic_id:
                raise ValueError("该来源已关闭论坛话题，请重新获取账号频道")
        if self.source_kind == "forum" and not self.topic_id:
            raise ValueError("该超级群组启用了话题，请在来源频道中获取并选择话题")

    def _topic_options(self) -> dict:
        # General is ordinary group history, not replies to message #1.
        return {"reply_to": self.topic_id} if self.topic_id > 1 else {}

    def _in_topic(self, message) -> bool:
        return bool(message) and (not self.topic_id or message_topic_id(message) == self.topic_id)

    async def _photo_history(self, client, target, message_id: int) -> list:
        if not self.topic_id:
            value = client.get_messages(target, limit=6, offset_id=message_id)
            return await value if inspect.isawaitable(value) else value
        iterator = client.iter_messages(target, limit=1000 if self.topic_id == 1 else 6,
                                        offset_id=message_id, **self._topic_options())
        history = []
        if hasattr(iterator, "__aiter__"):
            async for message in iterator:
                if self.stop_event and self.stop_event.is_set():
                    raise DownloadCancelled("已请求停止话题图片查询")
                if self._in_topic(message):
                    history.append(message)
                    if len(history) == 6:
                        break
        else:
            for message in iterator:
                if self.stop_event and self.stop_event.is_set():
                    raise DownloadCancelled("已请求停止话题图片查询")
                if self._in_topic(message):
                    history.append(message)
                    if len(history) == 6:
                        break
        return history

    @staticmethod
    def normalize_channel(channel: str) -> str | int:
        value = str(channel).strip()
        if value.startswith("https://t.me/") or value.startswith("http://t.me/"):
            parsed = urlparse(value)
            if parsed.hostname != "t.me":
                raise ValueError("频道链接必须是 t.me 地址")
            parts = [part for part in parsed.path.split("/") if part]
            if not parts or parts[0] == "c":
                raise ValueError("暂不支持仅凭私有频道链接推断频道，请填写可访问的频道用户名或聊天 ID")
            value = parts[0]
        value = value.removeprefix("@").strip()
        if not value or not re.fullmatch(r"[A-Za-z0-9_+\-]+", value):
            raise ValueError("频道链接或用户名格式不正确")
        return int(value) if re.fullmatch(r"-[0-9]+", value) else value

    @staticmethod
    def _archive_name(message) -> str | None:
        name = getattr(getattr(message, "file", None), "name", None)
        if isinstance(name, str) and re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]+\.(?:zip|rar)', name, re.I):
            return name
        return None

    @staticmethod
    def _series_info(filename: str) -> tuple[str, str, int | None]:
        """Return a stable series key/name/index for split archive volumes."""
        stem = Path(filename).stem
        match = re.search(r"(?:[._\- ]?part)[._\- ]?(\d+)$", stem, re.I)
        if not match:
            return stem.casefold(), stem, None
        base = stem[:match.start()].rstrip(" ._-" )
        return base.casefold(), base, int(match.group(1))

    @staticmethod
    def _model_group_info(filename: str) -> tuple[str, str, str, list[str]]:
        return model_group_info(filename)

    @classmethod
    def _annotate_series(cls, rows: list[dict]) -> None:
        groups: dict[str, list[dict]] = {}
        for row in rows:
            key, name, index = cls._series_info(str(row.get("filename", "")))
            row["series_key"] = key
            row["series_name"] = name
            row["series_index"] = index
            groups.setdefault(key, []).append(row)
        for members in groups.values():
            is_series = len(members) > 1 or any(item.get("series_index") is not None for item in members)
            for item in members:
                item["series"] = is_series
                item["series_total"] = len(members) if is_series else 1
        annotate_model_groups(rows)

    def _is_channel_post(self, message) -> bool:
        if (not self._in_topic(message)
                or self.source_kind == "channel" and getattr(message, "post", True) is False):
            return False
        return not self.exclude_forwarded_posts or not getattr(message, "fwd_from", None)

    async def _download_preview(self, client, media, message_id: int, timeout: float,
                                 directory: Path | None = None, thumb: int = -1) -> str:
        started = time.monotonic()
        # Telethon 1.45 accepts size-type strings, but _get_thumb does not
        # accept PhotoSizeProgressive instances even though it can download them.
        # Resolve by type against this media's sizes instead of passing the object.
        thumb = getattr(thumb, "type", thumb)
        preview = (directory or self.download_dir.resolve() / ".previews") / f"{int(message_id)}-{uuid4().hex}.jpg"
        saved = False
        try:
            preview.parent.mkdir(parents=True, exist_ok=True)

            async def transfer():
                result = client.download_media(media, file=str(preview), thumb=thumb)
                return await result if inspect.isawaitable(result) else result

            returned = await asyncio.wait_for(transfer(), timeout=timeout)
            # Telethon normally returns the requested path, but cached photo sizes
            # and some document-thumbnail paths may return the bytes or None.
            # Persist returned bytes before probing the filesystem.
            if isinstance(returned, (bytes, bytearray, memoryview)) and returned:
                preview.write_bytes(bytes(returned))
            elif returned is None and not preview.is_file():
                # A stale PhotoSize/file reference can make Telethon return None
                # without creating the requested file. Retry in memory so the
                # high-resolution preview does not fail only because of a path
                # naming quirk in the Telegram client.
                try:
                    fallback = client.download_media(media, file=bytes, thumb=thumb)
                    fallback = await asyncio.wait_for(fallback, timeout=timeout) if inspect.isawaitable(fallback) else fallback
                except (TypeError, ValueError, OSError):
                    fallback = None
                if isinstance(fallback, (bytes, bytearray, memoryview)) and fallback:
                    preview.write_bytes(bytes(fallback))
            # The file written by the transfer is the source of truth.
            candidates: list[Path] = []
            if preview.is_file():
                candidates.append(preview)
            if isinstance(returned, (str, Path)):
                returned_path = Path(returned)
                if not returned_path.is_absolute():
                    returned_path = Path.cwd() / returned_path
                try:
                    if returned_path.is_file() and returned_path.resolve().parent == preview.resolve().parent:
                        candidates.append(returned_path)
                except OSError:
                    pass
            try:
                for sibling in preview.parent.glob(f"{preview.stem}.*"):
                    if sibling.is_file():
                        candidates.append(sibling)
            except OSError:
                pass
            source = next((path for path in candidates if path.is_file()), None)
            if source is None:
                generated = []
                try:
                    generated = [path.name for path in preview.parent.glob(f"{preview.stem}.*")]
                except OSError:
                    pass
                logging.warning(
                    "预览图未生成预期文件: 请求=%s, 返回=%r, 同前缀文件=%s",
                    preview, returned, generated,
                )
                raise RuntimeError("预览图未生成预期文件")
            if source.stat().st_size > 12 * 1024 * 1024:
                raise RuntimeError("预览图超过 12 MiB 限制")
            with source.open("rb") as stream:
                header = stream.read(12)
            # Telegram can return a video thumbnail. Only publish bitmap previews.
            if header.startswith(b"\xff\xd8\xff"):
                suffix = ".jpg"
            elif header.startswith(b"\x89PNG\r\n\x1a\n"):
                suffix = ".png"
            elif header.startswith(b"RIFF") and header[8:12] == b"WEBP":
                suffix = ".webp"
            else:
                raise RuntimeError("预览内容不是支持的图片")
            target = preview.with_suffix(suffix)
            if source != target:
                if source.resolve().parent == target.resolve().parent:
                    source.replace(target)
                else:
                    shutil.copyfile(source, target)
            saved = True
            logging.info("Telegram 图片下载完成: 图片消息=%s, 尺寸=%s, 字节=%d, 耗时=%.2fs",
                         message_id, thumb, target.stat().st_size, time.monotonic() - started)
            return str(target)
        finally:
            # Failed or timed-out thumbnail writes must never become image_paths.
            if not saved:
                try:
                    for path in preview.parent.glob(f"{preview.stem}.*"):
                        if path.is_file():
                            path.unlink()
                except OSError:
                    logging.warning("缩略图临时文件清理失败: %s", preview)

    def _download_thumbnail(self, client, message) -> list[str]:
        document = getattr(message, "document", None)
        if self.on_event is None or not getattr(document, "thumbs", None):
            return []
        try:
            coroutine = self._download_preview(client, document, message.id, _PREVIEW_TIMEOUT_SECONDS)
            loop = getattr(client, "loop", None)
            return [loop.run_until_complete(coroutine) if loop is not None else asyncio.run(coroutine)]
        except (Exception, asyncio.CancelledError) as exc:
            logging.warning("消息 %s 的 document 缩略图不可用，附件继续传输: %s: %s",
                            message.id, type(exc).__name__, exc)
            return []

    def _preceding_photo_group(self, history, archive_id: int) -> list:
        from telethon.tl.types import MessageMediaPhoto

        photos = []
        group_id = None
        previous_id = archive_id
        for item in history:
            if item is None:
                break
            if not self._in_topic(item):
                continue
            # Unfiltered history preserves intervening text/files as hard boundaries.
            # message.photo alone also includes webpage and service-message photos.
            if (not self._is_channel_post(item) or not isinstance(getattr(item, "media", None), MessageMediaPhoto)
                    or not getattr(item, "photo", None) or not 0 < item.id < previous_id):
                break
            current_group = getattr(item, "grouped_id", None)
            if photos and (group_id is None or current_group != group_id):
                break
            group_id = current_group
            photos.append(item)
            previous_id = item.id
            if len(photos) == 5:
                break
        return list(reversed(photos))

    def _download_preceding_photos(self, client, message, chat: str) -> dict:
        coroutine = self._download_preceding_photos_async(client, message, chat)
        loop = getattr(client, "loop", None)
        return loop.run_until_complete(coroutine) if loop is not None else asyncio.run(coroutine)

    async def _download_preceding_photos_async(self, client, message, chat: str) -> dict:
        if self.on_event is None:
            return {}
        paths, message_ids = [], []
        group_id = ""

        async def retrieve():
            nonlocal group_id

            async def lookup():
                return await self._photo_history(client, self.normalize_channel(chat), message.id)

            history = await asyncio.wait_for(lookup(), timeout=_PHOTO_LOOKUP_TIMEOUT_SECONDS)
            photos = self._preceding_photo_group(history, message.id)
            if not photos:
                return
            group_id = str(getattr(photos[0], "grouped_id", None) or "")
            logging.info("Telegram API 前置配图: 压缩包消息=%s, 图片消息=%s（按相邻位置自动关联）",
                         message.id, [photo.id for photo in photos])
            for photo in photos:
                if self.stop_event and self.stop_event.is_set():
                    raise DownloadCancelled("已请求停止 Telegram API 下载")
                try:
                    path = await self._download_preview(client, photo.photo, photo.id, _PHOTO_TIMEOUT_SECONDS)
                except Exception as exc:
                    logging.warning("配图消息 %s 下载失败，继续处理附件: %s: %s",
                                    photo.id, type(exc).__name__, exc)
                    continue
                paths.append(path)
                message_ids.append(photo.id)

        async def guarded():
            async def bounded():
                return await asyncio.wait_for(retrieve(), timeout=_ALBUM_TIMEOUT_SECONDS)

            task = asyncio.create_task(bounded())
            try:
                while True:
                    if self.stop_event and self.stop_event.is_set():
                        raise DownloadCancelled("已请求停止 Telegram API 下载")
                    done, _ = await asyncio.wait((task,), timeout=0.2)
                    if task in done:
                        return await task
            finally:
                if not task.done():
                    task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        try:
            await guarded()
        except DownloadCancelled:
            for path in paths:
                try:
                    Path(path).unlink(missing_ok=True)
                except OSError:
                    logging.warning("已取消任务的配图清理失败: %s", path)
            raise
        except (Exception, asyncio.CancelledError) as exc:
            if isinstance(exc, asyncio.CancelledError) and asyncio.current_task().cancelling():
                raise
            logging.warning("消息 %s 的前置配图获取未完成，保留 %d 张，附件继续传输: %s: %s",
                            message.id, len(paths), type(exc).__name__, exc)
        return {"image_paths": paths, "image_source": "preceding_album" if group_id else "preceding_photo",
                "image_message_ids": message_ids, "image_group_id": group_id} if paths else {}

    def _download_archive(self, client, message, name: str, transfer: _TransferEvents | None = None) -> Path:
        try:
            if transfer is not None:
                previews = self._download_preceding_photos(client, message, transfer.data["chat"])
                if self.stop_event and self.stop_event.is_set():
                    raise DownloadCancelled("已请求停止 Telegram API 下载")
                if not previews:
                    image_paths = self._download_thumbnail(client, message)
                    if image_paths:
                        previews = dict(image_paths=image_paths, image_source="document_thumbnail",
                                        image_message_ids=[message.id], image_group_id="")
                if previews:
                    transfer.emit("queued", **previews)
        except (Exception, asyncio.CancelledError) as exc:
            if transfer is not None:
                transfer.fail(exc)
            raise
        coroutine = self._download_archive_async(client, message, name, transfer)
        loop = getattr(client, "loop", None)
        return loop.run_until_complete(coroutine) if loop is not None else asyncio.run(coroutine)

    async def _download_archive_async(self, client, message, name: str,
                                      transfer: _TransferEvents | None = None,
                                      scheduler: DownloadScheduler | None = None) -> Path:
        if self.download_engine == "tdlib":
            from .tdlib_download import download_archive
            return await download_archive(self, client, message, name, transfer)
        scheduler = scheduler or DownloadScheduler(self.download_file_concurrency)
        staging = self.download_dir / ".telegram-api-downloads" / uuid4().hex
        source = staging / name
        received = 0
        parallel = False
        checkpoint = None
        invalid_content = False
        trace = DownloadTrace(message=message, filename=name, client=client,
                              workers=self.download_workers,
                              file_concurrency=self.download_file_concurrency,
                              crypto_backend=telegram_crypto_backend(), proxy=self.proxy)
        try:
            staging.mkdir(parents=True, exist_ok=True)
            if self.stop_event and self.stop_event.is_set():
                raise DownloadCancelled("已请求停止 Telegram API 下载")
            size = getattr(message.file, "size", None)
            chunked = (type(size) is int and size > 0
                       and source.suffix.lower() in {".zip", ".rar"}
                       and callable(getattr(client, "iter_download", None)))
            parallel = chunked and self.download_workers > 1 and size >= _ARCHIVE_PARALLEL_MIN_BYTES
            if chunked:
                peer = getattr(message, "peer_id", None)
                checkpoint = DownloadCheckpoint(
                    self.download_dir, session=self.session_path,
                    peer=str(peer) if peer is not None else (transfer.data["chat"] if transfer else ""),
                    message_id=message.id, document_id=getattr(getattr(message, "document", None), "id", None),
                    filename=name, size=size, chunk_size=_ARCHIVE_REQUEST_BYTES)
                checkpoint.acquire()
                source = checkpoint.source
                restoring = asyncio.create_task(asyncio.to_thread(checkpoint.restore))
                try:
                    received = await asyncio.shield(restoring)
                except asyncio.CancelledError:
                    await restoring
                    raise
                if transfer is not None:
                    transfer.data.update(resumable=True, resumed_bytes=received)
                if received:
                    logging.info("Telegram API 恢复分块断点: 消息=%d, 已校验=%d/%d 字节, 分块=%d",
                                 message.id, received, size, len(checkpoint.completed))
            started = last_progress = last_report = time.monotonic()
            first_byte_at = None
            resumed_bytes = received
            trace.resumed_bytes = received

            def on_progress(current: int, total: int | None) -> None:
                nonlocal last_progress, last_report, received, first_byte_at
                now = time.monotonic()
                if current > 0 and first_byte_at is None:
                    first_byte_at = now
                    logging.info("Telegram API 首字节: 消息=%d, 等待=%.2f 秒", message.id, now - started)
                received = current
                last_progress = now
                trace.progress(current - resumed_bytes)
                if transfer is not None:
                    callback_at = time.monotonic()
                    transfer.progress(current, total)
                    trace.callback_s += time.monotonic() - callback_at
                if current and (current == total or now - last_report >= 15):
                    logging.info("Telegram API 下载进度: 消息=%d, 已接收=%d/%s 字节",
                                 message.id, current, total if total is not None else "?")
                    last_report = now

            async def parallel_download():
                request_size = _ARCHIVE_REQUEST_BYTES
                chunks = (size + request_size - 1) // request_size
                worker_count = min(self.download_workers if parallel else 1, chunks)
                download_client = client
                private_client = None
                recoveries = 0
                can_reconnect = getattr(getattr(client, "session", None), "auth_key", None) is not None
                logging.info("Telegram API 单文件分块并发: 消息=%d, 工人=%d, 请求块=%d 字节",
                             message.id, worker_count, request_size)
                # 同一事件循环内 seek/write 之间没有 await，无需线程或多个会话。
                # 不预分配文件；进度按成功写入的字节求和，不能使用最高 offset。
                with source.open("r+b" if source.exists() else "w+b", buffering=0) as output:
                    async def worker(index):
                        first = index * chunks // worker_count
                        last = (index + 1) * chunks // worker_count
                        position = first * request_size
                        end = min(size, last * request_size)
                        retries = 0
                        while position < end:
                            if self.stop_event and self.stop_event.is_set():
                                raise DownloadCancelled("已请求停止 Telegram API 下载")
                            if position // request_size in checkpoint.completed:
                                position = min(end, position + request_size)
                                continue
                            boundary = position // request_size + 1
                            while boundary < last and boundary not in checkpoint.completed:
                                boundary += 1
                            gap_end = min(end, boundary * request_size)
                            iterator = download_client.iter_download(
                                message, offset=position,
                                limit=(gap_end - position + request_size - 1) // request_size,
                                request_size=request_size)
                            failed, retry_error = False, None
                            try:
                                stream = iterator.__aiter__()
                                while position < gap_end:
                                    queued_at = time.monotonic()
                                    trace.request_state(index, position, "queue")
                                    async with scheduler.requests:
                                        request_at = time.monotonic()
                                        trace.request_state(index, position, "fetch")
                                        try:
                                            chunk = await asyncio.wait_for(
                                                anext(stream), timeout=_ARCHIVE_CHUNK_TIMEOUT_SECONDS)
                                        except StopAsyncIteration as exc:
                                            raise RuntimeError(
                                                f"Telegram API 分块提前结束: offset={position}, 区间终点={gap_end}") from exc
                                        except Exception as exc:
                                            if _retryable_download_error(exc):
                                                retry_error = exc
                                            raise
                                        fetched_at = time.monotonic()
                                    if self.stop_event and self.stop_event.is_set():
                                        raise DownloadCancelled("已请求停止 Telegram API 下载")
                                    expected = min(request_size, gap_end - position)
                                    if (not isinstance(chunk, (bytes, bytearray, memoryview))
                                            or len(chunk) != expected):
                                        raise RuntimeError(f"Telegram API 分块长度不一致: offset={position}, "
                                                           f"预期={expected} 字节")
                                    trace.request_state(index, position, "write")
                                    write_at = time.monotonic()
                                    output.seek(position)
                                    written = output.write(chunk)
                                    if written != expected:
                                        raise RuntimeError("Telegram API 分块文件写入不完整")
                                    checkpoint.record(position // request_size, chunk)
                                    checkpoint.flush(output)
                                    trace.chunk(worker=index, offset=position, size=written,
                                                queue_s=request_at - queued_at,
                                                fetch_s=fetched_at - request_at,
                                                write_s=time.monotonic() - write_at,
                                                sender=getattr(stream, "_sender", None))
                                    position += written
                                    retries = 0
                                    on_progress(received + written, size)
                            except BaseException as exc:
                                failed = True
                                trace.request_failed(index, exc)
                                if retry_error is None:
                                    raise
                                if can_reconnect or retries >= _ARCHIVE_CHUNK_RETRIES:
                                    raise _DownloadChunkError(position, retry_error) from retry_error
                            finally:
                                close = getattr(iterator, "close", None) or getattr(iterator, "aclose", None)
                                if close is not None:
                                    try:
                                        result = close()
                                        if inspect.isawaitable(result):
                                            closing = asyncio.ensure_future(result)
                                            try:
                                                await asyncio.shield(closing)
                                            except asyncio.CancelledError:
                                                await closing
                                                raise
                                    except Exception as exc:
                                        if not failed:
                                            raise
                                        logging.warning("Telegram API 下载迭代器收尾失败: %s", type(exc).__name__)
                            if retry_error is not None:
                                retries += 1
                                logging.warning("Telegram API 分块重试: 消息=%d, offset=%d, 次数=%d/%d, 原因=%s",
                                                message.id, position, retries, _ARCHIVE_CHUNK_RETRIES,
                                                type(retry_error).__name__)
                                trace.event("chunk_retry", worker=index, offset=position, attempt=retries,
                                            error_type=type(retry_error).__name__)
                                if transfer is not None:
                                    transfer.emit("downloading", speed=0, eta=None, download_phase="retrying",
                                                  download_note=f"分块等待失败，正在重试 {retries}/{_ARCHIVE_CHUNK_RETRIES}")
                                await asyncio.sleep(_ARCHIVE_RETRY_DELAY_SECONDS * 2 ** (retries - 1))

                    async def run_workers():
                        workers = [asyncio.create_task(worker(index)) for index in range(worker_count)]
                        group = asyncio.gather(*workers)
                        try:
                            try:
                                # Drain every writer before reconnecting or committing the checkpoint.
                                await asyncio.shield(group)
                            finally:
                                for job in workers:
                                    if not job.done():
                                        job.cancel()
                                cleanup = asyncio.gather(group, *workers, return_exceptions=True)
                                try:
                                    await asyncio.shield(cleanup)
                                except asyncio.CancelledError:
                                    await cleanup
                                    raise
                        finally:
                            checkpoint.flush(output, force=True)

                    async def close_private():
                        nonlocal private_client
                        if private_client is not None:
                            closing_client, private_client = private_client, None
                            result = closing_client.disconnect()
                            if inspect.isawaitable(result):
                                closing = asyncio.ensure_future(result)
                                try:
                                    await asyncio.shield(closing)
                                except asyncio.CancelledError:
                                    await closing
                                    raise

                    try:
                        while True:
                            try:
                                await run_workers()
                                break
                            except _DownloadChunkError as exc:
                                if not can_reconnect:
                                    raise RuntimeError(
                                        f"{exc}；分块重试 {_ARCHIVE_CHUNK_RETRIES} 次仍失败") from exc
                                if recoveries >= _ARCHIVE_CONNECTION_RECOVERIES:
                                    raise RuntimeError(
                                        f"{exc}；已重建连接 {recoveries}/{_ARCHIVE_CONNECTION_RECOVERIES} 次，"
                                        "请检查代理节点，已完成分块会保留") from exc
                                await close_private()
                                recoveries += 1
                                worker_count = max(1, worker_count // 2)
                                note = (f"正在重建下载连接 {recoveries}/{_ARCHIVE_CONNECTION_RECOVERIES}，"
                                        f"并发降至 {worker_count}，保留已下载分块")
                                logging.warning("Telegram API %s: 消息=%d, offset=%d",
                                                note, message.id, exc.offset)
                                trace.event("connection_recovery", attempt=recoveries,
                                            workers=worker_count, offset=exc.offset)
                                if transfer is not None:
                                    transfer.emit("downloading", speed=0, eta=None,
                                                  download_phase="retrying", download_note=note)
                                if self.stop_event and self.stop_event.is_set():
                                    raise DownloadCancelled("已请求停止 Telegram API 下载")
                                await asyncio.to_thread(self._check_proxy)
                                private_client = self._new_download_client(client)
                                try:
                                    result = private_client.connect()
                                    if inspect.isawaitable(result):
                                        await asyncio.wait_for(result, _ARCHIVE_CONNECT_TIMEOUT_SECONDS)
                                except (TimeoutError, ConnectionError, OSError) as connection_error:
                                    raise RuntimeError(
                                        "Telegram 下载连接重建失败，请检查代理节点；已完成分块会保留"
                                    ) from connection_error
                                download_client = private_client
                    finally:
                        await close_private()
                    output.truncate(size)
                if received != size:
                    raise RuntimeError("Telegram API 分块总长度与消息元数据不一致")
                return str(source)

            async def guarded_download():
                nonlocal last_report

                async def transfer():
                    if chunked:
                        return await parallel_download()
                    async with scheduler.requests:
                        result = client.download_media(message, file=str(source), progress_callback=on_progress)
                        return await result if inspect.isawaitable(result) else result

                task = asyncio.create_task(transfer())
                try:
                    while True:
                        wait_at = time.monotonic()
                        done, _ = await asyncio.wait((task,), timeout=1)
                        trace.max_loop_lag_s = max(trace.max_loop_lag_s,
                                                  time.monotonic() - wait_at - 1)
                        if task in done:
                            return await task
                        now = time.monotonic()
                        trace.heartbeat()
                        if self.stop_event and self.stop_event.is_set():
                            raise DownloadCancelled("已请求停止 Telegram API 下载")
                        if now - last_progress >= self.download_start_timeout_seconds:
                            raise RuntimeError(
                                f"Telegram API 下载连续 {self.download_start_timeout_seconds} 秒无进展")
                        if now - started >= self.download_transfer_timeout_seconds:
                            raise RuntimeError(
                                f"Telegram API 下载超过 {self.download_transfer_timeout_seconds} 秒总时限")
                        if now - last_report >= 30:
                            logging.info("Telegram API 下载等待: 消息=%d, 已接收=%d 字节, "
                                         "距上次进展=%d 秒", message.id, received, int(now - last_progress))
                            last_report = now
                finally:
                    if not task.done():
                        task.cancel()
                    cleanup = asyncio.gather(task, return_exceptions=True)
                    try:
                        await asyncio.shield(cleanup)
                    except asyncio.CancelledError:
                        await cleanup
                        raise

            if self.stop_event and self.stop_event.is_set():
                raise DownloadCancelled("已请求停止 Telegram API 下载")
            if transfer is not None:
                transfer.start(received)
            trace.begin(parallel, _ARCHIVE_REQUEST_BYTES)
            logging.info("Telegram API 开始下载: 消息=%d, 文件=%s, 预期=%s 字节",
                         message.id, name, getattr(message.file, "size", "?"))
            returned = await guarded_download()
            transferred_at = time.monotonic()
            trace.transferred()
            if not returned or Path(returned).resolve() != source.resolve() or not source.is_file():
                raise RuntimeError("Telegram API 下载未生成预期的压缩包文件")
            if self.stop_event and self.stop_event.is_set():
                raise DownloadCancelled("已请求停止 Telegram API 下载")
            if transfer is not None:
                transfer.emit("validating", received=source.stat().st_size)
            size = getattr(message.file, "size", None)
            if not source.stat().st_size or (size is not None and source.stat().st_size != size):
                invalid_content = True
                raise RuntimeError("Telegram API 下载文件大小与消息元数据不一致")
            def validate():
                nonlocal invalid_content
                try:
                    if source.suffix.lower() == ".zip":
                        with zipfile.ZipFile(source) as archive:
                            bad = archive.testzip()
                            if bad:
                                raise RuntimeError(f"ZIP 内容校验失败: {bad}")
                    else:
                        validate_rar(source, self.archive_test_executable_path, self.archive_test_timeout_seconds)
                except Exception:
                    invalid_content = True
                    raise

            # CRC/RAR tests must not block concurrent message and preview requests.
            trace.validating()
            validation = asyncio.create_task(asyncio.to_thread(validate))
            try:
                await asyncio.shield(validation)
            except asyncio.CancelledError:
                await validation
                raise
            if self.stop_event and self.stop_event.is_set():
                raise DownloadCancelled("已请求停止 Telegram API 下载")
            target = self.download_dir / name
            index = 2
            while target.exists():
                target = self.download_dir / f"{Path(name).stem}-{index}{Path(name).suffix}"
                index += 1
            trace.saving()
            source.replace(target)
            if checkpoint is not None:
                try:
                    checkpoint.discard()
                except OSError:
                    logging.warning("文件已保存，旧断点记录暂未清理: 消息=%d", message.id)
            logging.info("Telegram API 附件已校验保存: 消息=%d, 文件=%s, 字节=%d",
                         message.id, target, target.stat().st_size)
            elapsed = max(0.001, transferred_at - started)
            logging.info("Telegram API 下载统计: 消息=%d, 传输耗时=%.2f 秒, 平均=%.2f MiB/s, 分块=%s",
                         message.id, elapsed, (target.stat().st_size - resumed_bytes) / elapsed / 1024 / 1024,
                         self.download_workers if parallel else 1)
            if transfer is not None:
                transfer.emit("completed", local_path=str(target.resolve()), received=target.stat().st_size,
                              size=target.stat().st_size)
            trace.finish("completed")
            return target
        except (Exception, asyncio.CancelledError, KeyboardInterrupt) as exc:
            trace.finish("cancelled" if isinstance(exc, (DownloadCancelled, asyncio.CancelledError, KeyboardInterrupt))
                         else "failed", exc)
            recovery = None
            reason = str(exc) or type(exc).__name__
            detail = f"消息 {message.id} 的 {name} 下载失败: {reason}"
            if source.is_file():
                size = source.stat().st_size
                resumable = checkpoint is not None and checkpoint.lease is not None and not invalid_content
                if resumable and checkpoint.received:
                    recovery = source
                    detail = (f"消息 {message.id} 的 {name} 下载中断，已接收 {received} 字节；"
                              f"分块断点已保留，重试时继续下载: {source}; 原因: {reason}")
                elif not size:
                    try:
                        source.unlink()
                    except OSError:
                        recovery = source
                        logging.exception("零字节 API 暂存文件清理失败: %s", source)
                    detail = f"消息 {message.id} 的 {name} 下载失败，未收到文件字节: {reason}"
                else:
                    if checkpoint is not None and checkpoint.lease is not None:
                        checkpoint.discard()
                    recovery = self.download_dir / ".unverified" / uuid4().hex / name
                    try:
                        recovery.parent.mkdir(parents=True, exist_ok=True)
                        source.replace(recovery)
                    except OSError:
                        recovery = source
                        logging.exception("API 下载隔离失败，保留原暂存文件: %s", source)
                    actual_received = received if chunked else size
                    detail = (f"消息 {message.id} 的 {name} 未通过下载/校验，已接收 {actual_received} 字节，"
                              f"文件保留待检查: {recovery}; 原因: {reason}")
                if transfer is not None:
                    transfer.data["received"] = received if chunked else size
                    transfer.data["resumable"] = resumable and bool(checkpoint.received)
            if transfer is not None:
                transfer.fail(exc, recovery)
            if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt)):
                raise
            raise RuntimeError(detail) from exc
        finally:
            if checkpoint is not None:
                checkpoint.release()
            if staging.is_dir() and not any(staging.iterdir()):
                staging.rmdir()

    def fetch_messages(self, chat: str, message_ids: list[int], channel_url: str = "",
                       mode: str = "message_ids", limit: int = 20) -> list[SourceMessage]:
        target = self.normalize_channel(channel_url or chat)
        if mode == "message_ids" and not message_ids:
            raise ValueError("指定消息模式需要 message_ids；或将 fetch_mode 改为 recent")
        if mode not in {"message_ids", "recent"} or not 1 <= limit <= 100 or not 1 <= self.scan_limit <= 1000:
            raise ValueError("Telegram API 抓取模式、数量或扫描上限无效")
        self.download_dir.mkdir(parents=True, exist_ok=True)
        Path(self.session_path).parent.mkdir(parents=True, exist_ok=True)
        client = self._client()
        try:
            self._check_proxy()
            try:
                client.connect()
            except (ConnectionError, OSError) as exc:
                raise RuntimeError("Telegram API 无法连接，请检查网络或配置的代理") from exc
            if not client.is_user_authorized():
                raise RuntimeError("Telegram API 尚未登录，请先在界面点击“首次登录 Telegram”完成账号授权")
            self._validate_source(client, target)
            iterator = (client.iter_messages(target, limit=self.scan_limit, **self._topic_options()) if mode == "recent"
                        else (client.get_messages(target, ids=mid) for mid in message_ids))
            chosen = []
            scanned = 0
            excluded = 0
            for message in iterator:
                scanned += 1
                if message and not self._is_channel_post(message):
                    excluded += 1
                    continue
                if message and (name := self._archive_name(message)):
                    chosen.append((message, name))
                    if mode == "recent" and len(chosen) >= limit:
                        break
            logging.info("Telegram API 频道主帖扫描: 检查=%d, 排除=%d, ZIP/RAR 消息=%d, 目标=%d",
                         scanned, excluded, len(chosen), limit)
            if mode == "message_ids" and excluded and not chosen:
                raise ValueError("所选消息不属于当前来源话题、不是频道主帖，或已被转发帖过滤排除")
            messages = []
            jobs = [(message, name, _TransferEvents(self.on_event, message.id, str(target), name,
                                                   message.message or "", getattr(message.file, "size", 0),
                                                   topic_id=self.topic_id, source_kind=self.source_kind))
                    for message, name in (reversed(chosen) if mode == "recent" else chosen)]
            for _, _, transfer in jobs:
                transfer.emit("queued")
            async def download_all():
                scheduler = DownloadScheduler(self.download_file_concurrency)
                batch_failed = False

                async def download(message, name, transfer):
                    nonlocal batch_failed
                    async with scheduler.file():
                        try:
                            if batch_failed or self.stop_event and self.stop_event.is_set():
                                raise DownloadCancelled("本批次已中止，未继续下载")
                            if self.on_event is not None:
                                async with scheduler.background():
                                    previews = await self._download_preceding_photos_async(client, message, str(target))
                                    if not previews and getattr(getattr(message, "document", None), "thumbs", None):
                                        try:
                                            path = await self._download_preview(
                                                client, message.document, message.id, _PREVIEW_TIMEOUT_SECONDS)
                                            previews = {"image_paths": [path], "image_source": "document_thumbnail",
                                                        "image_message_ids": [message.id], "image_group_id": ""}
                                        except DownloadCancelled:
                                            raise
                                        except asyncio.CancelledError:
                                            if asyncio.current_task().cancelling():
                                                raise
                                            logging.warning("附件缩略图请求被取消，继续下载文件")
                                        except Exception:
                                            logging.warning("附件缩略图不可用，继续下载文件", exc_info=True)
                                    if previews:
                                        transfer.emit("queued", **previews)
                            path = await self._download_archive_async(client, message, name, transfer, scheduler)
                            return SourceMessage(message_id=message.id, chat=str(target),
                                                 text=message.message or "", attachment_paths=[path],
                                                 topic_id=self.topic_id, source_kind=self.source_kind)
                        except BaseException:
                            batch_failed = True
                            raise

                tasks = [asyncio.create_task(download(*job)) for job in jobs]
                try:
                    return await asyncio.gather(*tasks)
                finally:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)

            try:
                coroutine = download_all()
                loop = getattr(client, "loop", None)
                messages = loop.run_until_complete(coroutine) if loop is not None else asyncio.run(coroutine)
            except (Exception, asyncio.CancelledError, KeyboardInterrupt) as exc:
                for _, _, transfer in jobs:
                    if not transfer.terminal:
                        transfer.emit("cancelled", error=f"本批次已中止，未继续下载: {type(exc).__name__}: {exc}")
                raise
            return messages
        finally:
            client.disconnect()

    @staticmethod
    def _catalog_photo_size(media, *, full: bool = False):
        from telethon.tl.types import PhotoCachedSize, PhotoSize, PhotoSizeProgressive

        sizes = [size for size in (getattr(media, "sizes", None) or getattr(media, "thumbs", None) or [])
                 if isinstance(size, (PhotoSize, PhotoCachedSize, PhotoSizeProgressive)) and size.w > 0 and size.h > 0]
        sizes.sort(key=lambda size: (max(size.w, size.h), size.w * size.h))
        if not sizes:
            return -1
        if full:
            return sizes[-1]
        return next((size for size in sizes if max(size.w, size.h) >= 320), sizes[-1])

    async def _catalog_cover(self, client, target: str, message, preview_dir: Path,
                             history: list | None, *, full: bool = False, original: bool = True,
                             cover_message_id: int = 0) -> dict:
        if history is None and cover_message_id and cover_message_id != message.id:
            try:
                value = client.get_messages(target, ids=cover_message_id)
                photo = await asyncio.wait_for(value, timeout=_PHOTO_LOOKUP_TIMEOUT_SECONDS) if inspect.isawaitable(value) else value
                from telethon.tl.types import MessageMediaPhoto
                if self._is_channel_post(photo) and isinstance(getattr(photo, "media", None), MessageMediaPhoto) and getattr(photo, "photo", None):
                    history = [photo]
            except (Exception,):
                logging.info("缓存图片关联失效，回退相邻消息查询: %s", cover_message_id)
        if history is None:
            async def lookup():
                return await self._photo_history(client, target, message.id)

            history = await asyncio.wait_for(lookup(), timeout=_PHOTO_LOOKUP_TIMEOUT_SECONDS)
        photos = self._preceding_photo_group(history, message.id)
        photo = photos[0] if photos else None
        media = (photo.photo if photo else
                 message.document if getattr(getattr(message, "document", None), "thumbs", None) else None)
        if media is None:
            if full:
                raise ValueError("该消息没有可用的图片")
            return {"cover_status": "none"}
        message_id = photo.id if photo else message.id
        quality = "full" if full and photo else "preview" if photo else "document_thumbnail"
        try:
            size = self._catalog_photo_size(media, full=full)
            if full and photo and not original:
                candidates = [s for s in getattr(media, "sizes", []) if getattr(s, "w", 0) > 0 and getattr(s, "h", 0) > 0]
                candidates.sort(key=lambda s: max(s.w, s.h))
                size = next((s for s in candidates if max(s.w, s.h) >= 960), candidates[-1] if candidates else size)
                quality = "large"
            path = await self._download_preview(
                client, media, message_id,
                _CATALOG_FULL_TIMEOUT_SECONDS if full else _CATALOG_PREVIEW_TIMEOUT_SECONDS,
                preview_dir, thumb=size)
        except Exception as exc:
            logging.warning("频道图片获取失败: 附件消息=%s, 图片消息=%s, 质量=%s, 原因=%s: %s",
                            message.id, message_id, quality, type(exc).__name__, exc)
            raise
        if full:
            return {"full_cover_path": path, "full_cover_message_id": message_id,
                    "full_status": "ready", "full_error": "", "full_quality": quality}
        return {"cover_path": path, "cover_message_id": message_id,
                "cover_message_ids": [item.id for item in photos] if photos else [message.id],
                "cover_quality": quality, "cover_status": "ready", "cover_error": ""}

    async def _catalog_album(self, client, target, message, preview_dir, *, original=False,
                             photo_id=0, refresh=False, cached=None, scheduler=None, on_progress=None):
        from .workbench import image_type

        history = await asyncio.wait_for(self._photo_history(client, target, message.id),
                                         timeout=_PHOTO_LOOKUP_TIMEOUT_SECONDS)
        photos = self._preceding_photo_group(history, message.id)
        if not photos and not getattr(getattr(message, "document", None), "thumbs", None):
            raise ValueError("该消息没有可用的图片")
        sources = photos or [message]
        if photo_id and photo_id not in {item.id for item in sources}:
            raise ValueError("所选图片已不属于该资源的相邻图集，请重新获取图集")
        previous = {item["message_id"]: item for item in cached or []}
        images = []
        for item in sources:
            saved = dict(previous.get(item.id, {}))
            path = Path(saved.get("full_cover_path") or ".").resolve()
            usable = path.is_relative_to(preview_dir.resolve()) and bool(image_type(path))
            upgrade = original and (not photo_id or photo_id == item.id) and saved.get("full_quality") not in {"full", "document_thumbnail"}
            replace = refresh and (not photo_id or photo_id == item.id)
            images.append({**saved, "message_id": item.id, "full_status": "ready" if usable and not upgrade and not replace else "loading",
                           "full_error": ""})
        semaphore = asyncio.Semaphore(2)
        scheduler = scheduler or DownloadScheduler(self.download_file_concurrency)

        def result(finished=False):
            errors = sum(item["full_status"] == "failed" for item in images)
            first = images[0]
            return {**{key: value for key, value in first.items() if key.startswith("full_")},
                    "full_images": copy.deepcopy(images),
                    "full_status": ("failed" if errors else "ready") if finished else "loading",
                    "full_error": f"{errors} 张图片未加载，可单独重试" if errors else ""}

        def publish():
            if on_progress:
                on_progress(result())

        async def load(item, row):
            if row["full_status"] == "ready":
                return
            try:
                async with semaphore, scheduler.requests:
                    if self.stop_event and self.stop_event.is_set():
                        raise DownloadCancelled("已停止图集加载")
                    values = await self._catalog_cover(client, target, message, preview_dir,
                        [item] if photos else [], full=True,
                        original=original and (not photo_id or photo_id == item.id))
                    row.update(values)
            except (DownloadCancelled, asyncio.CancelledError):
                raise
            except Exception as exc:
                row.update(full_status="failed", full_error=f"{type(exc).__name__}: {exc}")
            publish()

        publish()
        tasks = [asyncio.create_task(load(item, row)) for item, row in zip(sources, images)]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return result(finished=True)

    def list_archives(self, channel: str, *, before_id: int = 0, limit: int = 12,
                      preview_dir: Path, known_covers: dict[int, dict] | None = None,
                      on_page: Callable[[dict], None] | None = None,
                      on_progress: Callable[[dict], None] | None = None,
                      take_request: Callable[[], dict | None] | None = None,
                      close_requests: Callable[[], bool] | None = None,
                      on_request_done: Callable[[dict, dict, str], None] | None = None,
                      on_request_progress: Callable[[dict, dict], None] | None = None,
                      media_only: bool = False) -> dict:
        target = self.normalize_channel(channel)
        if (type(before_id) is not int or before_id < 0
                or type(limit) is not int or not 1 <= limit <= 1000
                or type(self.scan_limit) is not int or not 1 <= self.scan_limit <= 1000):
            raise ValueError("频道消息扫描参数无效")
        # Large catalog pages need extra room for photos, captions, and other posts.
        scan_limit = max(self.scan_limit, limit * 10)
        preview_dir.mkdir(parents=True, exist_ok=True)
        Path(self.session_path).parent.mkdir(parents=True, exist_ok=True)
        client = self._client()
        rows, chosen, history, pending_rows = [], [], [], []
        scanned, oldest = 0, 0
        has_more = True
        last_publish = time.monotonic()
        progress = {"stage": "connecting", "target": limit, "scanned": 0, "found": 0,
                    "processed": 0, "total": 0, "ready": 0, "failed": 0, "no_cover": 0,
                    "cached": 0, "scan_limit": scan_limit}

        def report(**fields):
            progress.update(fields)
            if on_progress is not None:
                on_progress(dict(progress))

        def publish(force=False):
            nonlocal last_publish
            if not pending_rows:
                return
            if not force and len(pending_rows) < 10 and time.monotonic() - last_publish < 0.5:
                return
            if on_page is not None:
                on_page({"messages": [dict(row) for row in pending_rows],
                         "oldest_scanned_id": oldest, "has_more": has_more})
            pending_rows.clear()
            last_publish = time.monotonic()

        try:
            report()
            self._check_proxy()
            try:
                client.connect()
            except (ConnectionError, OSError) as exc:
                self._check_proxy()
                raise RuntimeError("Telegram API 无法连接，请检查网络或配置的代理") from exc
            if not client.is_user_authorized():
                raise RuntimeError("Telegram API 尚未登录，请先在设置中完成账号授权")
            self._validate_source(client, target)
            async def load_catalog():
                scheduler = DownloadScheduler(self.download_file_concurrency)
                full_semaphore = asyncio.Semaphore(1)
                album_semaphore = asyncio.Semaphore(2)
                tasks = set()

                async def load(message, row, preceding):
                    async with scheduler.background():
                        if self.stop_event and self.stop_event.is_set():
                            raise DownloadCancelled("已请求停止频道消息扫描")
                        try:
                            row.update(await self._catalog_cover(client, target, message, preview_dir, preceding))
                        except DownloadCancelled:
                            raise
                        except Exception as exc:
                            row["cover_status"] = "failed"
                            row["cover_error"] = f"{type(exc).__name__}: {exc}"
                            logging.warning("频道消息 %s 的封面获取失败，保留消息元数据: %s: %s",
                                            message.id, type(exc).__name__, exc)
                        pending_rows.append(row)
                        publish()
                        report(processed=progress["processed"] + 1,
                               ready=progress["ready"] + (row["cover_status"] == "ready"),
                               failed=progress["failed"] + (row["cover_status"] == "failed"),
                               no_cover=progress["no_cover"] + (row["cover_status"] == "none"))

                def schedule_covers(final=False):
                    for item in chosen:
                        if item["scheduled"]:
                            continue
                        preceding = history[item["offset"]:item["offset"] + 6]
                        if len(preceding) < 6 and not final:
                            continue
                        publish(force=True)
                        item["scheduled"] = True
                        tasks.add(asyncio.create_task(load(item["message"], item["row"],
                                                           preceding if len(preceding) == 6 else None)))

                async def scan():
                    nonlocal scanned, oldest, has_more
                    options = {"limit": scan_limit, **self._topic_options()}
                    if before_id:
                        options["offset_id"] = before_id
                    report(stage="scanning")
                    iterator = client.iter_messages(target, **options)

                    async def messages():
                        if hasattr(iterator, "__aiter__"):
                            async for message in iterator:
                                yield message
                        else:
                            for message in iterator:
                                yield message

                    async for message in messages():
                        if self.stop_event and self.stop_event.is_set():
                            raise DownloadCancelled("已请求停止频道消息扫描")
                        scanned += 1
                        oldest = message.id
                        if not self._in_topic(message):
                            continue
                        history.append(message)
                        if self._is_channel_post(message) and (name := self._archive_name(message)):
                            cover = (known_covers or {}).get(message.id, {})
                            source_url = (f"https://t.me/c/{-target - 1000000000000}/{message.id}"
                                          if isinstance(target, int) else f"https://t.me/{target}/{message.id}")
                            row = {"message_id": message.id, "chat": str(target), "filename": name,
                                   "topic_id": self.topic_id, "source_kind": self.source_kind,
                                   "size": getattr(message.file, "size", None), "text": message.message or "",
                                   "date": message.date.isoformat() if getattr(message, "date", None) else "",
                                   "source_url": source_url,
                                   **{key: value for key, value in cover.items() if key.startswith("cover_")},
                                   "cover_status": "ready" if cover else "pending",
                                   "forwarded": bool(getattr(message, "fwd_from", None))}
                            rows.append(row)
                            self._annotate_series(rows)
                            pending_rows.append(row)
                            if cover:
                                report(processed=progress["processed"] + 1, ready=progress["ready"] + 1,
                                       cached=progress["cached"] + 1)
                            else:
                                chosen.append({"message": message, "row": row, "offset": len(history),
                                               "scheduled": False})
                            publish()
                            report(scanned=scanned, found=len(rows), total=len(rows))
                        schedule_covers()
                        if scanned % 25 == 0:
                            publish()
                            report(scanned=scanned)
                        await asyncio.sleep(0)
                        if len(rows) >= limit:
                            break
                    has_more = scanned >= scan_limit or len(rows) >= limit
                    publish(force=True)
                    schedule_covers(final=True)
                    if len(rows) < limit:
                        reason = "已达到原始消息扫描上限" if scanned >= scan_limit else "已读完可访问的频道历史"
                        logging.warning("本轮仅找到 %d/%d 条压缩包消息：%s", len(rows), limit, reason)
                    report(stage="covers", scanned=scanned, found=len(rows), total=len(rows))

                async def request_job(request):
                    result, error = {}, ""
                    transfer = None
                    try:
                        slot = scheduler.file() if request["kind"] == "download" else full_semaphore
                        async with slot:
                            if self.stop_event and self.stop_event.is_set():
                                raise DownloadCancelled("已请求停止 Telegram 下载")
                            message = next((item["message"] for item in chosen
                                            if item["row"]["message_id"] == request["message_id"]), None)
                            if message is None:
                                value = client.get_messages(target, ids=request["message_id"])
                                message = await value if inspect.isawaitable(value) else value
                            if (not self._is_channel_post(message)
                                    or self._archive_name(message) != request["filename"]):
                                raise ValueError("频道附件已改变或不符合频道主帖筛选条件，请重新读取")
                            if request["kind"] == "cover":
                                if request.get("gallery"):
                                    result = await self._catalog_album(client, target, message, preview_dir,
                                        original=request.get("original", False), photo_id=request.get("photo_id", 0),
                                        refresh=request.get("refresh", False), cached=request.get("cached_images"),
                                        scheduler=scheduler, on_progress=(lambda value: on_request_progress(request, value))
                                        if on_request_progress else None)
                                else:
                                    async with scheduler.requests:
                                        result = await self._catalog_cover(client, target, message, preview_dir, None, full=True,
                                                                           original=request.get("original", False),
                                                                           cover_message_id=request.get("cover_message_id", 0))
                            else:
                                transfer = _TransferEvents(self.on_event, message.id, str(target), request["filename"],
                                                           message.message or "", getattr(message.file, "size", 0),
                                                           topic_id=self.topic_id, source_kind=self.source_kind)
                                transfer.emit("queued")

                                async def pictures():
                                    async with album_semaphore, scheduler.background():
                                        try:
                                            previews = await self._download_preceding_photos_async(client, message, str(target))
                                            if not previews and getattr(getattr(message, "document", None), "thumbs", None):
                                                path = await self._download_preview(
                                                    client, message.document, message.id,
                                                    _CATALOG_PREVIEW_TIMEOUT_SECONDS,
                                                    thumb=self._catalog_photo_size(message.document))
                                                previews = {"image_paths": [path], "image_source": "document_thumbnail",
                                                            "image_message_ids": [message.id], "image_group_id": ""}
                                            if previews and self.on_event and transfer.data["download_status"] in {
                                                    "queued", "downloading", "validating", "completed"}:
                                                transfer.data.update(previews)
                                                self.on_event({**transfer.data,
                                                               "image_paths": list(transfer.data["image_paths"]),
                                                               "image_message_ids": list(transfer.data["image_message_ids"])})
                                        except DownloadCancelled:
                                            raise
                                        except Exception:
                                            logging.warning("频道附件配图未完成，保留下载结果", exc_info=True)

                                picture_task = asyncio.create_task(pictures())
                                tasks.add(picture_task)
                                try:
                                    await self._download_archive_async(client, message, request["filename"], transfer, scheduler)
                                except BaseException:
                                    picture_task.cancel()
                                    tasks.discard(picture_task)
                                    await asyncio.gather(picture_task, return_exceptions=True)
                                    raise
                    except DownloadCancelled:
                        error = "已停止"
                        raise
                    except asyncio.CancelledError:
                        error = "已停止"
                        raise
                    except Exception as exc:
                        error = f"{type(exc).__name__}: {exc}"
                        logging.warning("频道媒体任务失败: 消息=%s, 类型=%s, %s",
                                        request["message_id"], request["kind"], error)
                        if transfer is not None and not transfer.terminal:
                            transfer.fail(exc)
                    finally:
                        if on_request_done is not None:
                            on_request_done(request, result, error)

                if not media_only:
                    tasks.add(asyncio.create_task(scan()))
                try:
                    while True:
                        if self.stop_event and self.stop_event.is_set():
                            raise DownloadCancelled("已请求停止频道消息扫描")
                        if take_request is not None:
                            while (request := take_request()) is not None:
                                tasks.add(asyncio.create_task(request_job(request)))
                        if not tasks:
                            if close_requests is None or close_requests():
                                break
                            await asyncio.sleep(0)
                            continue
                        done, _ = await asyncio.wait(tuple(tasks), timeout=0.2,
                                                     return_when=asyncio.FIRST_COMPLETED)
                        tasks.difference_update(done)
                        results = await asyncio.gather(*done, return_exceptions=True)
                        for result in results:
                            if isinstance(result, BaseException):
                                raise result
                        publish()
                finally:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    publish(force=True)

            loop = getattr(client, "loop", None)
            coroutine = load_catalog()
            if loop is not None:
                loop.run_until_complete(coroutine)
            else:
                asyncio.run(coroutine)
            if self.stop_event and self.stop_event.is_set():
                raise DownloadCancelled("已请求停止频道消息扫描")
            report(stage="completed")
            logging.info("频道消息扫描: 检查=%d, ZIP/RAR=%d, 更早游标=%d",
                         scanned, len(rows), oldest)
            return {"messages": rows, "oldest_scanned_id": oldest,
                    "has_more": has_more}
        finally:
            try:
                publish(force=True)
            finally:
                client.disconnect()


def download_resource_status(destination: Path) -> dict[str, int | str]:
    """读取真实下载目录磁盘余量与 Windows 物理内存余量；探针失败不阻断下载。"""
    status: dict[str, int | str] = {}
    try:
        status["disk_free"] = shutil.disk_usage(destination).free
    except OSError as exc:
        status["disk_error"] = str(exc).splitlines()[0]
    if sys.platform == "win32":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                        ("total_phys", ctypes.c_ulonglong), ("available_phys", ctypes.c_ulonglong),
                        ("total_page", ctypes.c_ulonglong), ("available_page", ctypes.c_ulonglong),
                        ("total_virtual", ctypes.c_ulonglong), ("available_virtual", ctypes.c_ulonglong),
                        ("available_extended", ctypes.c_ulonglong)]
        memory = MemoryStatus()
        memory.length = ctypes.sizeof(memory)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
            status["memory_available"] = memory.available_phys
            status["page_available"] = memory.available_page
    return status


def launch_telegram_context(playwright, profile_dir: Path, headless: bool,
                            browser_executable_path: str = "", downloads_path: Path | None = None):
    if downloads_path is not None:
        downloads_path.mkdir(parents=True, exist_ok=True)
        logging.info("浏览器暂存目录: %s; 资源=%s", downloads_path.resolve(), download_resource_status(downloads_path))
    return launch_browser_context(playwright, profile_dir, browser_executable_path, headless=headless,
                                  downloads_path=downloads_path)


ARCHIVE_NAME_SELECTOR = "[class*='document-name'], [class*='file-name'], [class*='document-title']"
DOCUMENT_CARD_SELECTOR = "[class*='document-container']:not(:has([class*='document-container']))"
ARCHIVE_CARDS_JS = r"""(message, customSelector) => {
    const nameSelector = '[class*="document-name"], [class*="file-name"], [class*="document-title"]';
    const archiveName = value => typeof value === 'string' &&
        /^[^\\/:*?"<>|\r\n]+\.(zip|rar)$/i.test(value.trim());
    const results = [];
    if (customSelector) {
        for (const card of message.querySelectorAll(customSelector)) {
            const named = Array.from(card.querySelectorAll(nameSelector), el => el.textContent.trim());
            const lines = (card.innerText || '').split(/\r?\n/).map(line => line.trim());
            const matches = [...named, ...lines].filter(archiveName);
            if (new Set(matches).size === 1) results.push({name: matches[0], source: 'custom'});
        }
        return results;
    }
    for (const card of message.querySelectorAll('[class*="document-container"]')) {
        if (card.querySelector('[class*="document-container"]')) continue;
        const names = Array.from(card.querySelectorAll(nameSelector), el => el.textContent.trim())
            .filter(archiveName);
        if (names.length === 1) results.push({name: names[0], source: 'document'});
    }
    for (const nameNode of message.querySelectorAll(nameSelector)) {
        if (nameNode.closest('[class*="document-container"], a[download]')) continue;
        const name = nameNode.textContent.trim();
        if (archiveName(name)) results.push({name, source: 'name'});
    }
    for (const link of message.querySelectorAll('a[download]')) {
        if (link.closest('[class*="document-container"]')) continue;
        const name = link.getAttribute('download');
        if (archiveName(name)) results.push({name: name.trim(), source: 'link'});
    }
    return results;
}"""


@dataclass(frozen=True)
class ArchiveCard:
    name: str
    source: str


@dataclass(frozen=True)
class MessageSnapshot:
    message_id: int
    attribute: str
    value: str
    text: str
    cards: tuple[ArchiveCard, ...]


class TelegramBrowserAdapter:
    """通过 Telegram Web 的持久化浏览器会话抓取附件。

    首次使用时以可见窗口登录；登录状态保存在 profile_dir，后续可选择后台运行。
    页面选择器允许配置，但默认只使用公开的稳定属性和文本，不调用 Telegram 内部 API。
    on_event is a synchronous dict observer; browser previews remain unavailable.
    """

    def __init__(self, profile_dir: Path, download_dir: Path, headless: bool = False,
                 timeout_seconds: int = 180, message_selector: str = "",
                 attachment_selector: str = "", watch_mode: bool = False,
                 stop_event: Event | None = None, scan_limit: int = 200, on_message=None,
                 browser_executable_path: str = "", start_timeout_seconds: int = 180,
                 start_grace_seconds: int = 30, transfer_timeout_seconds: int = 3600,
                 archive_test_executable_path: str = "", archive_test_timeout_seconds: int = 600,
                 on_event: Callable[[dict], None] | None = None):
        self.on_message = on_message
        self.on_event = on_event
        self._scanned_snapshots: dict[int, MessageSnapshot] = {}
        self.watch_mode = watch_mode
        self.stop_event = stop_event or Event()
        self.scan_limit = scan_limit
        self.profile_dir = Path(profile_dir)
        self.download_dir = Path(download_dir)
        self.headless = headless
        self.timeout_ms = timeout_seconds * 1000
        self.message_selector = message_selector.strip() or '[data-message-id], [data-mid], .bubble'
        self.attachment_selector = attachment_selector.strip()
        self.browser_executable_path = browser_executable_path
        for name, value, minimum in (("下载启动超时", start_timeout_seconds, 1),
                                     ("下载启动宽限", start_grace_seconds, 0),
                                     ("下载传输超时", transfer_timeout_seconds, 1),
                                     ("压缩包校验超时", archive_test_timeout_seconds, 1)):
            if type(value) is not int or value < minimum:
                raise ValueError(f"{name}必须为不小于 {minimum} 的整数秒")
        self.start_timeout_seconds = start_timeout_seconds
        self.start_grace_seconds = start_grace_seconds
        self.transfer_timeout_seconds = transfer_timeout_seconds
        self.archive_test_executable_path = archive_test_executable_path
        self.archive_test_timeout_seconds = archive_test_timeout_seconds

    @staticmethod
    def normalize_channel(channel: str) -> str:
        value = channel.strip()
        if not value.startswith(("https://t.me/", "http://t.me/")):
            raise ValueError("浏览器模式需要填写公开 Telegram 频道链接，例如 https://t.me/example_channel")
        parsed = urlparse(value)
        if parsed.hostname not in {"t.me", "telegram.me"}:
            raise ValueError("频道链接必须是 t.me 或 telegram.me 地址")
        parts = [part for part in parsed.path.split("/") if part]
        if not parts or parts[0] in {"c", "joinchat"} or not re.fullmatch(r"[A-Za-z0-9_]+", parts[0]):
            raise ValueError("浏览器模式只支持公开频道用户名链接")
        return parts[0]

    @staticmethod
    def channel_web_url(channel: str) -> str:
        """直接进入 Web K 的频道聊天；绝不导航到 t.me 公开落地页。"""
        return f"https://web.telegram.org/k/#@{TelegramBrowserAdapter.normalize_channel(channel)}"

    @staticmethod
    def _parse_archive_cards(raw_cards) -> tuple[ArchiveCard, ...]:
        cards = []
        for raw in raw_cards or []:
            if not isinstance(raw, dict):
                continue
            name, source = raw.get("name"), raw.get("source")
            if (isinstance(name, str) and isinstance(source, str)
                    and source in {"document", "name", "link", "custom"}
                    and re.fullmatch(r'[^\\/:*?"<>|\r\n]+\.(?:zip|rar)', name, re.I)):
                cards.append(ArchiveCard(name, source))
        return tuple(cards)

    def _unique_message_nodes(self, nodes, limit: int):
        """Capture one DOM state so a virtual-list update cannot invalidate nth(index)."""
        raw_nodes = nodes.evaluate_all("""(elements, selector) => elements.map(element => ({
            message_id: element.getAttribute('data-message-id'),
            mid: element.getAttribute('data-mid'),
            text: element.innerText,
            cards: (""" + ARCHIVE_CARDS_JS + """)(element, selector)
        }))""", self.attachment_selector)
        by_id: dict[int, MessageSnapshot] = {}
        order: list[int] = []
        for raw_node in raw_nodes:
            for attribute, key in (("data-message-id", "message_id"), ("data-mid", "mid")):
                value = raw_node.get(key)
                match = re.search(r"(\d+)$", value) if isinstance(value, str) else None
                if match:
                    message_id = int(match.group(1))
                    if message_id not in by_id:
                        by_id[message_id] = MessageSnapshot(
                            message_id, attribute, value, raw_node.get("text") or "",
                            self._parse_archive_cards(raw_node.get("cards")))
                        order.append(message_id)
                    break
        return [by_id[message_id] for message_id in order[-limit:]]

    def _message_locator(self, page, snapshot: MessageSnapshot):
        selector = f'[{snapshot.attribute}={json.dumps(snapshot.value)}]'
        return page.locator(self.message_selector).and_(page.locator(selector)).first

    def _archive_cards(self, message) -> tuple[ArchiveCard, ...]:
        return self._parse_archive_cards(message.evaluate(ARCHIVE_CARDS_JS, self.attachment_selector))

    def _card_locator(self, message, card: ArchiveCard):
        exact_name = re.compile(rf"^\s*{re.escape(card.name)}\s*$")
        if card.source == "document":
            return message.locator(DOCUMENT_CARD_SELECTOR).filter(
                has_text=re.compile(rf"^\s*{re.escape(card.name)}\s*$", re.M))
        if card.source == "name":
            return message.locator(ARCHIVE_NAME_SELECTOR).filter(has_text=exact_name)
        if card.source == "link":
            return message.locator(f'a[download={json.dumps(card.name)}]')
        return message.locator(self.attachment_selector).filter(
            has_text=re.compile(rf"^\s*{re.escape(card.name)}\s*$", re.M))

    @staticmethod
    def _card_still_matches(button, card: ArchiveCard) -> bool:
        return button.evaluate("""(element, card) => {
            const selector = '[class*="document-name"], [class*="file-name"], [class*="document-title"]';
            if (card.source === 'link') return element.getAttribute('download') === card.name;
            if (card.source === 'name') return element.textContent.trim() === card.name;
            const names = Array.from(element.querySelectorAll(selector), el => el.textContent.trim());
            if (card.source === 'document') return names.length === 1 && names[0] === card.name;
            const lines = (element.innerText || '').split(/\\r?\\n/).map(line => line.trim());
            return names.includes(card.name) || lines.includes(card.name);
        }""", {"name": card.name, "source": card.source})

    @staticmethod
    def _missing_messages_reason(body: str) -> str:
        if "Waiting for network" in body or "等待网络" in body:
            return ("Telegram Web 正在等待网络，频道消息尚未加载。"
                    "请确认该浏览器能正常访问 Telegram Web，并检查当前网络或代理后重试。")
        return ("Telegram Web 未读取到频道消息：若出现二维码，请确认抓取与首次登录使用"
                "同一浏览器登录态目录；否则请检查频道访问权限或页面结构。")

    def _open_channel_messages(self, page, channel_url: str):
        page.set_default_timeout(self.timeout_ms)
        logging.info("等待 Telegram Web 页面及频道消息，单步最多 %d 秒", self.timeout_ms // 1000)
        page.goto("https://web.telegram.org/k/", wait_until="domcontentloaded", timeout=self.timeout_ms)
        logging.info("Telegram Web 登录检查: URL=%s, 标题=%s", page.url, page.title())
        target_url = self.channel_web_url(channel_url)
        logging.info("打开 Telegram Web 频道聊天: %s", target_url)
        page.goto(target_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        if not page.url.startswith("https://web.telegram.org/"):
            raise RuntimeError(f"未进入 Telegram Web 聊天页面，当前 URL: {page.url}")
        message_nodes = page.locator(self.message_selector)
        try:
            message_nodes.first.wait_for(timeout=self.timeout_ms)
        except Exception as exc:
            try:
                body = page.locator("body").inner_text(timeout=1500)
            except Exception:
                body = ""
            logging.error("频道诊断: URL=%s, 标题=%s, 消息节点数=%d, 等待网络=%s",
                          page.url, page.title(), message_nodes.count(), "Waiting for network" in body)
            raise RuntimeError(self._missing_messages_reason(body)) from exc
        return message_nodes

    def _scan_archive_ids(self, page, nodes, limit: int) -> list[int]:
        """Only count archive-bearing document cards or named download links."""
        self._scanned_snapshots = {}
        found: list[int] = []
        found_ids: set[int] = set()
        seen: set[int] = set()
        deadline = time.monotonic() + min(self.timeout_ms / 1000, 90)
        stagnant = 0
        scroll_failures = 0
        while len(seen) < self.scan_limit and time.monotonic() < deadline and not self.stop_event.is_set():
            unique = self._unique_message_nodes(nodes, self.scan_limit)
            before = len(seen)
            for snapshot in reversed(unique):
                mid = snapshot.message_id
                if mid not in seen and len(seen) >= self.scan_limit:
                    continue
                seen.add(mid)
                if snapshot.cards and mid not in found_ids:
                    found.append(mid)
                    found_ids.add(mid)
                    self._scanned_snapshots[mid] = snapshot
            if len(found) >= limit:
                break
            if not unique:
                page.wait_for_timeout(700)
                continue
            try:
                self._message_locator(page, unique[0]).evaluate(
                    "el => el.scrollIntoView({block: 'start'})", timeout=1000)
                page.mouse.wheel(0, -800)
            except Exception as exc:
                logging.warning("向前加载历史消息失败: %s", str(exc).splitlines()[0])
                scroll_failures += 1
                if scroll_failures >= 3:
                    break
                page.wait_for_timeout(500)
                continue
            scroll_failures = 0
            page.wait_for_timeout(1200)
            stagnant = stagnant + 1 if before == len(seen) else 0
            if stagnant >= 4:
                break
        logging.info("压缩包消息扫描: 已检查=%d, ZIP/RAR消息=%d, 目标=%d, 扫描上限=%d", len(seen), len(found), limit, self.scan_limit)
        return list(reversed(found[:limit]))

    def _locate_message(self, page, nodes, message_id: int):
        for snapshot in self._unique_message_nodes(nodes, self.scan_limit):
            if snapshot.message_id == message_id:
                return self._message_locator(page, snapshot)
        # 虚拟列表滚动时向下找回节点；找不到则明确失败，不猜 Web K 私有深链。
        stagnant = 0
        previous_ids: tuple[int, ...] = ()
        for _ in range(self.scan_limit):
            page.mouse.wheel(0, 800)
            page.wait_for_timeout(350)
            snapshots = self._unique_message_nodes(nodes, self.scan_limit)
            for snapshot in snapshots:
                if snapshot.message_id == message_id:
                    return self._message_locator(page, snapshot)
            visible_ids = tuple(snapshot.message_id for snapshot in snapshots)
            stagnant = stagnant + 1 if visible_ids == previous_ids else 0
            if stagnant >= 4:
                break
            previous_ids = visible_ids
        return None

    def _wait_for_messages(self, page, nodes, limit: int):
        """等待 Web K 异步渲染；不足时向上加载历史，不把首个节点当成完成。"""
        deadline = time.monotonic() + min(self.timeout_ms / 1000, 45)
        last_ids = ()
        stable_since = time.monotonic()
        scrolls = 0
        newest_id = None
        while time.monotonic() < deadline:
            unique = self._unique_message_nodes(nodes, limit)
            ids = tuple(snapshot.message_id for snapshot in unique)
            if newest_id is None and ids:
                newest_id = ids[-1]
            if ids != last_ids:
                last_ids = ids
                stable_since = time.monotonic()
            if len(unique) >= limit and ids[-1] == newest_id and time.monotonic() - stable_since >= 1.5:
                return unique
            # 先给频道初始异步渲染留时间，再对虚拟列表向上加载。
            if len(unique) < limit and time.monotonic() - stable_since >= 2 and scrolls < 8 and unique:
                try:
                    self._message_locator(page, unique[0]).evaluate(
                        "el => el.scrollIntoView({block: 'start'})", timeout=1000)
                    page.mouse.wheel(0, -750)
                    scrolls += 1
                except Exception as exc:
                    logging.warning("加载更早消息失败: %s", str(exc).splitlines()[0])
                    break
            page.wait_for_timeout(500)
        return self._unique_message_nodes(nodes, limit)

    @staticmethod
    def _visible_archive_names(button) -> list[str]:
        """仅从所点击文件卡片内读取附件名，不从整条消息正文臆测。"""
        text = button.inner_text(timeout=5000)
        return [line.strip() for line in text.splitlines()
                if re.fullmatch(r"[^\\/:*?\"<>|\r\n]+\.(?:zip|rar)", line.strip(), re.I)]

    @staticmethod
    def _diagnose_download_failure(download, partial: Path, page=None, context=None,
                                   resource_status=None) -> None:
        """在清理 .part 和浏览器前记录状态；诊断本身不能掩盖原始异常。"""
        def probe(label, reader):
            try:
                return reader()
            except Exception as exc:
                return f"不可读取({type(exc).__name__}: {str(exc).splitlines()[0]})"

        page_closed = probe("page", page.is_closed) if page is not None else "未提供"
        page_url = probe("url", lambda: page.url) if page is not None and page_closed is False else "不可用"
        context_pages = probe("context", lambda: len(context.pages)) if context is not None else "未提供"
        partial_size = probe("partial", lambda: partial.stat().st_size if partial.exists() else "不存在")
        # save_as 已抛错，下载通常已终止；若浏览器断开，failure() 可能无法返回，跳过该探针。
        failure = (probe("failure", download.failure)
                   if page_closed is False and isinstance(context_pages, int) else "连接不可用，未查询")
        logging.error(
            "下载失败现场: 浏览器名称=%s; 卡片临时文件=%s; 临时文件大小=%s; "
            "页面已关闭=%s; 页面URL=%s; 上下文页面数=%s; 下载失败原因=%s",
            probe("name", lambda: download.suggested_filename), partial.name, partial_size,
            page_closed, page_url, context_pages, failure,
        )
        logging.error("下载失败资源快照: 下载前=%s; 失败时=%s",
                      resource_status, download_resource_status(partial.parent))

    @staticmethod
    def _verified_download(download, destination: Path, visible_name: str | None = None,
                           page=None, context=None, resource_status=None,
                           archive_test_executable_path: str = "",
                           archive_test_timeout_seconds: int = 600) -> Path:
        """先保存到临时文件，再校验并原子落盘；不覆盖同名已有附件。"""
        suggested = download.suggested_filename
        destination = destination.resolve()
        destination.mkdir(parents=True, exist_ok=True)
        if visible_name and (visible_name in {"", ".", ".."} or Path(visible_name).name != visible_name
                             or re.search(r'[\\/:*?"<>|\x00-\x1f]', visible_name)):
            raise ValueError("页面附件文件名不安全")
        if suggested in {"", ".", ".."} or Path(suggested).name != suggested or re.search(r'[\\/:*?"<>|\x00-\x1f]', suggested):
            raise ValueError("浏览器附件文件名不安全")
        suggested_ext = Path(suggested).suffix.lower()
        # Telegram Web 的 blob 下载可能给 UUID；有其他明确扩展名时不允许冒充压缩包。
        if suggested_ext and suggested_ext not in {".zip", ".rar"}:
            raise ValueError(f"浏览器下载扩展名不是 ZIP/RAR: {suggested}")
        if suggested_ext in {".zip", ".rar"} and visible_name and suggested_ext != Path(visible_name).suffix.lower():
            raise ValueError(f"浏览器文件类型与页面卡片不一致: {suggested} / {visible_name}")
        # 浏览器给出完整压缩包名时优先使用；卡片文字可能被 CSS 缩成省略号。
        name = visible_name if suggested_ext not in {".zip", ".rar"} else suggested
        if not name or Path(name).suffix.lower() not in {".zip", ".rar"}:
            raise ValueError(f"无法确认 ZIP/RAR 文件名: {suggested}")
        if visible_name and name != suggested:
            logging.info("浏览器建议名=%s，使用消息卡片文件名=%s", suggested, name)
        target = destination / name
        if target.exists():
            index = 2
            while (destination / f"{target.stem}-{index}{target.suffix}").exists():
                index += 1
            target = destination / f"{target.stem}-{index}{target.suffix}"
        partial = destination / f".{target.name}.part"
        browser_file = None
        try:
            try:
                # Chromium progress must report completed before the local GUID
                # file is copied; no GB-sized stream is sent through Node/Python.
                browser_file = Path(download.path())
                if not browser_file.is_file():
                    raise RuntimeError("浏览器报告完成，但临时下载文件不存在")
                logging.info("浏览器下载已完成: 临时路径=%s; 大小=%d 字节；永久目标=%s",
                             browser_file, browser_file.stat().st_size, target)
                if shutil.disk_usage(destination).free < browser_file.stat().st_size + 64 * 1024 * 1024:
                    raise RuntimeError("永久保存目录空间不足，无法完整复制下载文件")
                shutil.copyfile(browser_file, partial)
            except Exception as exc:
                TelegramBrowserAdapter._diagnose_download_failure(download, partial, page, context,
                                                                    resource_status)
                if browser_file is not None and browser_file.is_file():
                    recovery = destination / ".unverified" / uuid4().hex / target.name
                    try:
                        recovery.parent.mkdir(parents=True, exist_ok=True)
                        browser_file.replace(recovery)
                    except OSError:
                        logging.exception("完整临时文件转存失败；原位置=%s", browser_file)
                    else:
                        error = RuntimeError(f"永久保存复制失败；完整下载已转存待检查: {recovery}; 原因: {exc}")
                        error.local_path = str(recovery.resolve())
                        raise error from exc
                raise
            failure = download.failure()
            if failure:
                raise RuntimeError(f"浏览器下载失败: {failure}")
            if not partial.is_file() or partial.stat().st_size == 0:
                raise RuntimeError("下载后文件为空")
            if partial.stat().st_size != browser_file.stat().st_size:
                raise RuntimeError("本地复制大小与浏览器下载文件不一致")
            if target.suffix.lower() == ".zip":
                with zipfile.ZipFile(partial) as archive:
                    bad = archive.testzip()
                    if bad:
                        raise RuntimeError(f"ZIP 内容校验失败: {bad}")
                    names = archive.namelist()
                    logging.info("ZIP 内容预览: %s，条目数=%d，前 10 项=%s", target.name, len(names), names[:10])
            if target.suffix.lower() == ".rar":
                quarantine = destination / ".unverified" / uuid4().hex / target.name
                quarantine.parent.mkdir(parents=True, exist_ok=True)
                partial.replace(quarantine)
                try:
                    validate_rar(quarantine, archive_test_executable_path, archive_test_timeout_seconds)
                except ArchiveValidationError as exc:
                    logging.error("RAR 已保存但未通过校验: 分类=%s; 保留路径=%s; 原因=%s",
                                  exc.category, quarantine, exc)
                    error = ArchiveValidationError(exc.category, f"{exc}；文件已保留: {quarantine}")
                    error.local_path = str(quarantine.resolve())
                    raise error from exc
                quarantine.replace(target)
                quarantine.parent.rmdir()
            else:
                partial.replace(target)
            logging.info("附件永久保存并校验通过: %s", target)
            return target
        finally:
            if partial.exists():
                try:
                    partial.unlink()
                except OSError:
                    logging.exception("未完成的 .part 清理失败（不作为成品）: %s", partial)

    def _download_card(self, monitor, button, visible_name: str, transfer: _TransferEvents,
                       page, context) -> Path | None:
        download = None
        transfer.start()
        monitor.on_progress = lambda entry: transfer.progress(
            int(entry.get("receivedBytes") or 0), int(entry.get("totalBytes") or 0))
        try:
            download = monitor.start(button, self.start_timeout_seconds,
                                     self.start_grace_seconds, self.stop_event)
            suggested_ext = Path(download.suggested_filename).suffix.lower()
            if suggested_ext and suggested_ext not in {".zip", ".rar"}:
                download.cancel()
                transfer.emit("cancelled", error=f"浏览器下载不是 ZIP/RAR: {download.suggested_filename}")
                return None
            logging.info("下载已开始，浏览器名称=%s，卡片名称=%s", download.suggested_filename, visible_name)
            resources = download_resource_status(self.download_dir)
            logging.info("采用浏览器本地下载路径复制；下载完成前不复制、不关闭浏览器")
            logging.info("下载前资源: %s", resources)
            if isinstance(resources.get("memory_available"), int) and resources["memory_available"] < 1024 * 1024 * 1024:
                logging.warning("物理内存可用不足 1 GiB，大文件可能导致 Chromium 意外退出；建议关闭占内存程序后重试")
            if isinstance(resources.get("disk_free"), int) and resources["disk_free"] < 512 * 1024 * 1024:
                download.cancel()
                raise RuntimeError("下载目录剩余空间不足 512 MiB，请释放空间后重试")
            monitor.wait_complete(download, self.transfer_timeout_seconds, self.stop_event)
            transfer.emit("validating", received=Path(download.path()).stat().st_size)
            target = self._verified_download(
                download, self.download_dir, visible_name, page=page, context=context,
                resource_status=resources, archive_test_executable_path=self.archive_test_executable_path,
                archive_test_timeout_seconds=self.archive_test_timeout_seconds)
            monitor.release(download)
            transfer.emit("completed", local_path=str(target.resolve()),
                          received=target.stat().st_size, size=target.stat().st_size)
            return target
        except (Exception, asyncio.CancelledError, KeyboardInterrupt) as exc:
            logging.error("下载阶段失败: 暂存目录=%s; 下载状态=%s; 当前资源=%s",
                          monitor.staging_dir, monitor.entries, download_resource_status(self.download_dir))
            retained = None
            if download is not None:
                for path in (monitor.staging_dir / download.guid,
                             monitor.staging_dir / f"{download.guid}.crdownload"):
                    if path.is_file():
                        retained = path
                        transfer.data["received"] = path.stat().st_size
                        break
            transfer.fail(exc, retained)
            if isinstance(exc, ArchiveValidationError) and download is not None:
                monitor.release(download)
            if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt)):
                raise
            stage = "压缩包校验失败（已保留文件）" if isinstance(exc, ArchiveValidationError) else "传输/永久保存失败"
            raise RuntimeError(f"消息 {transfer.data['message_id']} 附件 {visible_name} {stage}: {type(exc).__name__}: {exc}") from exc
        finally:
            monitor.on_progress = None

    def fetch_messages(self, chat: str, message_ids: list[int], channel_url: str = "",
                       mode: str = "message_ids", limit: int = 20) -> list[SourceMessage]:
        if mode != "recent":
            raise ValueError("Telegram 浏览器模式只支持频道最新 N 条发言，请将抓取模式设为 recent")
        if not channel_url:
            raise ValueError("Telegram 浏览器模式需要频道公开链接")
        if not limit or limit < 1 or limit > 100:
            raise ValueError("recent_message_limit 必须在 1 到 100 之间")
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError("缺少 playwright 依赖，请重新构建便携包") from exc
        self.download_dir.mkdir(parents=True, exist_ok=True)
        messages: list[SourceMessage] = []
        with sync_playwright() as playwright:
            staging_dir = self.download_dir.resolve() / ".browser-downloads" / uuid4().hex
            context = launch_telegram_context(playwright, self.profile_dir, self.headless,
                                              self.browser_executable_path, staging_dir)
            close_events = []
            monitor = None
            transfers: dict[tuple[int, str], _TransferEvents] = {}
            abort_reason = "本次抓取已结束，附件未传输"
            context.on("close", lambda _: (close_events.append("上下文关闭"), logging.warning("浏览器事件: Telegram 上下文已关闭")))
            try:
                page = context.pages[0] if context.pages else context.new_page()
                monitor = BrowserDownloadMonitor(page, context, staging_dir)
                page.on("close", lambda _: (close_events.append("页面关闭"), logging.warning("浏览器事件: Telegram 页面已关闭")))
                page.on("crash", lambda _: (close_events.append("页面崩溃"), logging.error("浏览器事件: Telegram 页面已崩溃")))
                message_nodes = self._open_channel_messages(page, channel_url)
                logging.info("频道消息已出现，寻找最新 %d 条 ZIP/RAR 消息", limit)
                if self.watch_mode:
                    self._wait_for_messages(page, message_nodes, min(2, limit))
                baseline = max((item.message_id for item in self._unique_message_nodes(
                    message_nodes, self.scan_limit)), default=0)
                state_path = self.download_dir / ".telegram_archive_processed.json"
                try:
                    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
                except (ValueError, OSError):
                    state = {}
                key = self.normalize_channel(channel_url)
                processed: set[int] = set(state.get(key, []))
                files_downloaded = 0
                logging.info("模式=%s, 启动时最新消息ID=%d, 已处理ID=%d", "持续监测" if self.watch_mode else "抓取一次", baseline, len(processed))
                while not self.stop_event.is_set():
                    if self.watch_mode:
                        if page.is_closed():
                            raise RuntimeError("监测浏览器窗口已关闭")
                        page.wait_for_timeout(2500)
                        snapshots = self._unique_message_nodes(message_nodes, self.scan_limit)
                        self._scanned_snapshots = {item.message_id: item for item in snapshots}
                        ids = [item.message_id for item in snapshots
                               if item.message_id > baseline and item.message_id not in processed and item.cards]
                    else:
                        ids = self._scan_archive_ids(page, message_nodes, limit)
                        if len(ids) < limit:
                            logging.warning("扫描范围内仅找到 %d/%d 条 ZIP/RAR 消息，按实际找到数量处理", len(ids), limit)
                    logging.info("频道诊断: URL=%s, DOM 节点=%d, 本轮 ZIP/RAR 候选消息=%d", page.url, message_nodes.count(), len(ids))
                    for message_id in ids:
                        snapshot = self._scanned_snapshots.get(message_id)
                        if snapshot is not None and message_id not in processed:
                            for card in snapshot.cards:
                                transfer_key = (message_id, card.name)
                                if transfer_key not in transfers or transfers[transfer_key].terminal:
                                    transfer = _TransferEvents(self.on_event, message_id, key, card.name, snapshot.text)
                                    transfers[transfer_key] = transfer
                                    transfer.emit("queued")
                    completed = 0
                    for ordinal, message_id in enumerate(ids, 1):
                        if message_id in processed:
                            continue
                        message = self._locate_message(page, message_nodes, message_id)
                        if message is None:
                            raise RuntimeError(f"ZIP/RAR 消息 {message_id} 被虚拟列表回收，无法重新定位；已停止以避免漏抓")
                        if page.is_closed():
                            raise RuntimeError("Telegram 浏览器窗口已关闭，请在抓取结束前保持窗口打开")
                        try:
                            text = message.inner_text(timeout=5000)
                            cards = self._archive_cards(message)
                        except Exception as exc:
                            raise RuntimeError(f"读取消息 {message_id} 失败，页面可能刷新或浏览器已关闭: {exc}") from exc
                        logging.info("检查第 %d/%d 条候选消息: message_id=%d, 文件卡片=%s, 内容摘要=%s",
                                     ordinal, len(ids), message_id, [card.name for card in cards],
                                     re.sub(r"\s+", " ", text)[:180])
                        if not cards:
                            logging.warning("消息 %d 的 ZIP/RAR 文件卡片已消失或未渲染，跳过且不计为已处理", message_id)
                            continue
                        paths: list[Path] = []
                        saved_names: set[str] = set()
                        for attachment_index, card in enumerate(cards, 1):
                            transfer_key = (message_id, card.name)
                            if transfer_key not in transfers:
                                transfers[transfer_key] = _TransferEvents(self.on_event, message_id, key, card.name, text)
                                transfers[transfer_key].emit("queued")
                            transfer = transfers[transfer_key]
                            button = self._card_locator(message, card)
                            if (sum(item.name == card.name for item in cards) != 1 or button.count() != 1
                                    or self._archive_cards(message).count(card) != 1
                                    or not self._card_still_matches(button, card)):
                                logging.warning("消息 %d: 文件卡片不唯一或已变化，跳过 %s，不点击下载",
                                                message_id, card.name)
                                transfer.emit("cancelled", error="文件卡片不唯一或已变化，未点击下载")
                                continue
                            visible_name = card.name
                            logging.info("消息 %d: 点击已确认文件卡片 %d/%d（%s），等待下载事件",
                                         message_id, attachment_index, len(cards), visible_name)
                            file_key = visible_name
                            if file_key in saved_names:
                                transfer.emit("cancelled", error="本条消息的同名附件已保存，未重复下载")
                                continue
                            target = self._download_card(monitor, button, visible_name, transfer, page, context)
                            if target is None:
                                continue
                            paths.append(target)
                            saved_names.add(file_key)
                            files_downloaded += 1
                            logging.info("消息 %d: 已保存 %s，大小=%d 字节", message_id, target.resolve(), target.stat().st_size)
                        if not paths:
                            logging.warning("消息 %d 没有可安全点击的 ZIP/RAR 卡片，未计为已处理", message_id)
                            continue
                        source = SourceMessage(message_id=message_id, chat=channel_url, text=text, attachment_paths=paths)
                        messages.append(source)
                        if self.on_message is not None:
                            self.on_message(source)
                        processed.add(message_id)
                        completed += 1
                        state[key] = sorted(processed)
                        temporary = state_path.with_suffix(".tmp")
                        temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
                        temporary.replace(state_path)
                    for transfer in transfers.values():
                        if not transfer.terminal:
                            transfer.emit("cancelled", error="扫描后的附件卡片不可用，未下载")
                    if not self.watch_mode:
                        logging.info("本次实际新增处理 ZIP/RAR 消息=%d，筛选目标=%d", completed, limit)
                        break
                    logging.info("监测中：只处理启动后新出现的 ZIP/RAR 消息；已处理=%d", len(processed))
                logging.info("抓取汇总: 有效附件=%d, 含附件消息=%d", files_downloaded, len(messages))
            except (Exception, asyncio.CancelledError, KeyboardInterrupt) as exc:
                abort_reason = f"本批次已中止，未继续下载: {type(exc).__name__}: {exc}"
                raise
            finally:
                for transfer in transfers.values():
                    if not transfer.terminal:
                        transfer.emit("cancelled", error=abort_reason)
                if monitor is not None:
                    monitor.cancel_pending()
                logging.info("程序开始关闭 Telegram 浏览器上下文；此前关闭事件=%s",
                             ", ".join(close_events) if close_events else "无")
                try:
                    context.close()
                except Exception as exc:
                    logging.warning("程序关闭 Telegram 浏览器上下文时出错（可能此前已断开）: %s", exc)
                else:
                    logging.info("程序已完成 Telegram 浏览器上下文关闭")
                if staging_dir.exists() and not any(staging_dir.iterdir()):
                    staging_dir.rmdir()
                elif staging_dir.exists():
                    logging.warning("未清理的下载暂存文件保留在: %s（不作为校验通过的附件）", staging_dir)
        return messages


def telegram_browser_login(profile_dir: Path, channel_url: str = "", browser_executable_path: str = "") -> None:
    """打开可见 Telegram Web，供用户人工登录并保存会话。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("缺少 playwright 依赖，请重新构建便携包") from exc
    profile_dir = Path(profile_dir)
    if channel_url:
        TelegramBrowserAdapter.normalize_channel(channel_url)
    with sync_playwright() as playwright:
        context = launch_telegram_context(playwright, profile_dir, False, browser_executable_path)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto("https://web.telegram.org/k/", wait_until="domcontentloaded")
            logging.info("Telegram 登录页: URL=%s", page.url)
            logging.info("请在程序打开的 Telegram Web 窗口完成登录；右侧独立桌面客户端的会话不能自动复用。")
            # Web K 登录成功后会从二维码/登录页进入会话列表；不要再强制等待用户关闭窗口。
            logged_in = False
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline and not page.is_closed():
                try:
                    current_url = page.url
                    body_text = page.locator("body").inner_text(timeout=2000)
                    has_login_prompt = bool(re.search(r"扫码|QR|Log in|登录|Phone number", body_text, re.I))
                    has_chat_shell = bool(page.locator("[class*='chat-list'], [class*='dialogs'], [class*='sidebar'], [data-peer-id]").count())
                    if current_url.startswith("https://web.telegram.org/") and has_chat_shell and not has_login_prompt:
                        logged_in = True
                        logging.info("Telegram Web 登录成功，会话已保存到: %s", context._pipeline_profile_dir)
                        break
                except Exception:
                    pass
                page.wait_for_timeout(1000)
            if not logged_in and not page.is_closed():
                logging.warning("等待登录成功超时；请确认页面已进入会话列表")
        finally:
            context.close()


class LocalCloudStorageAdapter:
    """本地验收适配器：模拟固定目录上传并返回 file:// 链接。"""

    def __init__(self, root_dir: Path):
        self.root_dir = root_dir

    def upload(self, local_path: Path, remote_folder: str) -> str:
        destination_dir = self.root_dir / (remote_folder or "default")
        destination_dir.mkdir(parents=True, exist_ok=True)
        destination = destination_dir / local_path.name
        shutil.copy2(local_path, destination)
        return destination.resolve().as_uri()


class QuarkCloudStorageAdapter:
    """夸克网盘适配器占位接口。

    夸克个人网盘没有在本项目中确认可长期依赖的公开上传 API，因此不伪造请求。
    使用时注入一个已验证的 SDK/HTTP 实现，或由浏览器自动化层实现 upload_file。
    """

    def __init__(self, cookie: str, upload_file=None):
        self.cookie = cookie or os.getenv("QUARK_COOKIE", "")
        self._upload_file = upload_file

    def upload(self, local_path: Path, remote_folder: str) -> str:
        if not self.cookie:
            raise RuntimeError("缺少夸克登录态：请通过安全的授权方式提供 QUARK_COOKIE")
        if self._upload_file is None:
            raise NotImplementedError("尚未绑定经过验证的夸克上传实现，未执行任何网络请求")
        return str(self._upload_file(local_path, remote_folder, self.cookie))
