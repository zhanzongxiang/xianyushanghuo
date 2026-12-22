from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
import zipfile
from dataclasses import replace
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event
from urllib.parse import urlparse, parse_qs
from uuid import uuid4

from .adapters import (LocalCloudStorageAdapter, LocalTelegramAdapter,
                       TelethonTelegramAdapter, parse_telegram_api_proxy, parse_telegram_dc2_server)
from .config import PipelineConfig
from .pipeline import run_pipeline
from .quark_browser import QuarkBrowserStorageAdapter
from .quark_login import LOGIN_URL as QUARK_LOGIN_URL, login_and_capture_cookie
from .quark_cli import QuarkCLIStorageAdapter, validate_quark_cli_settings
from .quark_api import (FID, QuarkAPIError, QuarkAPIStorageAdapter, QuarkDeletePending,
                        validate_cookie, validate_quark_api_settings)
from .models import utc_now
from .runtime import configure_logging, validate_browser_path, telegram_crypto_backend
from .archive_validation import find_archive_tester, validate_rar
from .browser_profiles import check_browser, detect_browsers, resolve_browser_profile, version_text
from .browser_download import DownloadCancelled
from .channel_catalog import ChannelCatalog
from .model_grouping import archive_parts
from .channel_sources import ChannelDirectory, normalize_public_channel
from .telegram_sources import source_scope, split_scope
from .server_sync import ServerSync
from .data_protocol import validate_endpoint
from .local_settings import remember_telegram_settings, restore_telegram_settings
from .workbench import TransferStore, channel_key, image_type, image_version, is_library_item
from .admin_auth import AuthHandlerMixin, AdminAuth, LOGOUT_HTML
from .download_diagnostics import export_diagnostics
from .naming import NameTranslator, validate_name, validate_naming_settings
from .product_drafts import ProductDraftStore, DraftConflict, missing_fields, validate_qianniu_url
from .product_delivery import MAX_BATCH, associations, delivery, duplicates, share_clock, sources
from .product_templates import bulk_edit
from .product_workflow import ProductWorkflow
from .qianniu_browser import (QianniuDraftAdapter, QianniuSavePending, QianniuSessionError,
                             template_issues, validate_adapter, validate_category_source)
from .qianniu_products import copy_product_url, products_url, read_products
from .qianniu_shop import shop_name
from .qianniu_warehouse import validate_publish_url, validate_warehouse_title, warehouse_edit_url, warehouse_item_id
from .telegram_login import TelegramLogin, TelegramLoginBusy


QIANNU_TEMPLATE_FIELDS = {
    "qianniu_shop_name", "qianniu_publish_url", "qianniu_auto_create_draft", "qianniu_auto_save_draft",
    "qianniu_default_price", "qianniu_default_stock", "qianniu_default_category", "qianniu_default_format",
    "qianniu_default_variant", "qianniu_default_description", "qianniu_form_selectors", "qianniu_save_target",
}
SHOP_CONFIRM_SECONDS = 15 * 60
QIANNIU_LOOKUPS = {
    "/api/qianniu/categories": "读取淘宝类目",
    "/api/qianniu/products": "读取店铺商品",
    "/api/qianniu/product-template": "核对模板商品",
}


class MemoryLogHandler(logging.Handler):
    def __init__(self, state: "WebState"):
        super().__init__()
        self.state = state

    def emit(self, record: logging.LogRecord) -> None:
        self.state.add_log(self.format(record))


class WebState:
    def __init__(self, config_path: Path):
        self.config_path = config_path
        self.logs: list[str] = []
        self.running = False
        self.action = ""
        self.task_id = ""
        self.error = ""
        self.stop_event = Event()
        self.channel_scan: dict = {}
        self.channel_scan_started = 0.0
        self.channel_requests = deque()
        self.channel_request_keys = set()
        self.channel_requests_open = False
        self.telegram_channels = {"stage": "idle", "scanned_at": "", "error": "",
                                  "found": 0, "added": 0, "updated": 0}
        self.telegram_topics = {"stage": "idle", "channel": "", "found": 0, "error": ""}
        self.qianniu_shop = {"stage": "idle", "ticket": "", "candidates": [], "error": ""}
        self.qianniu_categories = {}
        self.qianniu_products = {}
        self.quark_login = {"stage": "idle", "message": "", "saved_at": ""}
        self.lock = threading.Lock()
        # Serialize configuration saves and validated starts without holding the log lock.
        self.control_lock = threading.Lock()

    def add_log(self, message: str) -> None:
        with self.lock:
            self.logs.append(message)
            self.logs = self.logs[-500:]

    def product_snapshot(self):
        with self.lock:
            products = self.qianniu_products
            if products.get("stage") == "ready" and time.monotonic() >= products["expires"]:
                self.qianniu_products = {"task_id": products["task_id"], "stage": "expired", "items": [],
                                         "error": "商品列表已过期，请重新读取"}
            return {key: value for key, value in self.qianniu_products.items() if key != "expires"}

    def snapshot(self) -> dict:
        with self.lock:
            scan = dict(self.channel_scan)
            if scan and "elapsed_seconds" not in scan:
                scan["elapsed_seconds"] = round(time.monotonic() - self.channel_scan_started, 1)
            telegram_channels = dict(self.telegram_channels)
            shop = dict(self.qianniu_shop)
            if shop.get("stage") == "detected" and time.time() - shop.get("detected_at", 0) > SHOP_CONFIRM_SECONDS:
                shop.update(stage="expired", ticket="", candidates=[])
            return {"running": self.running, "logs": list(self.logs), "action": self.action,
                    "task_id": self.task_id, "stop_requested": self.running and self.stop_event.is_set(),
                    "error": self.error, "channel_scan": scan,
                    "channel_requests_open": self.channel_requests_open,
                    "telegram_channels": telegram_channels, "telegram_topics": dict(self.telegram_topics),
                    "qianniu_shop": shop, "quark_login": dict(self.quark_login)}

    def busy_reasons(self) -> list[str]:
        """Return active work that must finish before an update or shutdown."""
        with self.lock:
            reasons = []
            if self.running:
                reasons.append(self.action or "后台任务")
            if self.channel_requests_open or self.channel_requests:
                reasons.append("频道图片请求")
            if self.channel_scan.get("stage") not in {None, "", "completed", "failed", "cancelled"}:
                reasons.append("频道扫描")
            if self.telegram_channels.get("stage") in {"starting", "scanning", "loading"}:
                reasons.append("账号频道扫描")
            if self.telegram_topics.get("stage") in {"starting", "scanning", "loading"}:
                reasons.append("群组话题扫描")
            if self.qianniu_shop.get("stage") in {"starting", "waiting", "loading", "recognizing"}:
                reasons.append("千牛店铺识别")
            if self.quark_login.get("stage") in {"opening", "waiting", "verifying"}:
                reasons.append("夸克登录")
            return reasons

    def take_channel_request(self) -> dict | None:
        with self.lock:
            return self.channel_requests.popleft() if self.channel_requests else None

    def close_channel_requests(self) -> bool:
        with self.lock:
            if self.channel_requests:
                return False
            self.channel_requests_open = False
            return True

    def scan_progress(self, progress: dict) -> None:
        with self.lock:
            self.channel_scan.update(progress)
            if progress.get("stage") in {"completed", "failed", "cancelled"}:
                self.channel_scan["elapsed_seconds"] = round(time.monotonic() - self.channel_scan_started, 1)


HTML = (Path(__file__).parent / "static" / "workbench.html").read_text(encoding="utf-8")


def config_payload(config: PipelineConfig) -> dict:
    try:
        parse_telegram_api_proxy(config.telegram_api_proxy_url)
        visible_proxy_url = config.telegram_api_proxy_url
    except ValueError:
        visible_proxy_url = ""
    return {
        "source_chat": "",
        "data_server_enabled": config.data_server_enabled,
        "data_server_backend": config.data_server_backend,
        "data_server_db_host": config.data_server_db_host,
        "data_server_db_port": config.data_server_db_port,
        "data_server_db_name": config.data_server_db_name,
        "data_server_db_user": config.data_server_db_user,
        "data_server_db_password_configured": bool(config.data_server_db_password),
        "data_server_db_tls": config.data_server_db_tls,
        "data_server_db_ca": config.data_server_db_ca,
        "data_server_url": config.data_server_url,
        "data_server_workspace": config.data_server_workspace,
        "data_server_interval_seconds": config.data_server_interval_seconds,
        "data_server_token_configured": bool(config.data_server_token),
        "browser_executable_path": config.browser_executable_path,
        "telegram_api_id": config.telegram_api_id,
        "telegram_api_configured": bool(config.telegram_api_hash),
        "telegram_api_proxy_url": visible_proxy_url,
        "telegram_proxy_mode": config.telegram_proxy_mode,
        "telegram_ghelper_profile": config.telegram_ghelper_profile,
        "telegram_api_dc2_server": config.telegram_api_dc2_server,
        "download_start_timeout_seconds": config.download_start_timeout_seconds,
        "download_transfer_timeout_seconds": config.download_transfer_timeout_seconds,
        "download_workers": config.download_workers,
        "download_file_concurrency": config.download_file_concurrency,
        "telegram_download_engine": config.telegram_download_engine,
        "telegram_crypto_backend": telegram_crypto_backend(),
        "archive_test_executable_path": config.archive_test_executable_path,
        "inbox_dir": str(config.inbox_dir.resolve()),
        "download_dir": str(config.inbox_dir.resolve()),
        "unverified_dir": str((config.inbox_dir / ".unverified").resolve()),
        "log_path": str((config.output_dir / "logs" / "pipeline.log").resolve()),
        "source_channel_url": config.source_channel_url,
        "source_topic_id": config.source_topic_id,
        "fetch_mode": "recent",
        "recent_message_limit": config.recent_message_limit,
        "channel_message_limit": config.channel_message_limit,
        "telegram_run_mode": "once",
        "message_ids": [],
        "telegram_access_mode": "api",
        "exclude_forwarded_posts": config.exclude_forwarded_posts,
        "upload_provider": config.upload_provider,
        "quark_cookie_configured": bool(config.quark_cookie),
        "quark_api_parent_fid": config.quark_api_parent_fid,
        "quark_api_folder_path": config.quark_api_folder_path,
        "quark_api_timeout_seconds": config.quark_api_timeout_seconds,
        "quark_api_file_concurrency": config.quark_api_file_concurrency,
        "quark_folder_url": config.quark_folder_url,
        "quark_headless": config.quark_headless,
        "quark_share_expire_days": config.quark_share_expire_days,
        "auto_upload_after_download": config.auto_upload_after_download,
        **{key: getattr(config, key) for key in QIANNU_TEMPLATE_FIELDS},
        "rename_translation_provider": config.rename_translation_provider,
        "rename_glossary": config.rename_glossary,
        "quark_cli_mode": config.quark_cli_mode,
        "quark_cli_executable_path": config.quark_cli_executable_path,
        "quark_cli_wsl_distribution": config.quark_cli_wsl_distribution,
        "quark_cli_node_command": config.quark_cli_node_command,
        "quark_cli_script_path": config.quark_cli_script_path,
        "quark_cli_parent_fid": config.quark_cli_parent_fid,
        "quark_cli_timeout_seconds": config.quark_cli_timeout_seconds,
        "quark_cli_share_expired_type": config.quark_cli_share_expired_type,
        "quark_cli_share_url_type": config.quark_cli_share_url_type,
    }


def with_default_browser(config: PipelineConfig, options: list[dict[str, str]] | None = None) -> PipelineConfig:
    """Bind a browser to this operation only; never replace an explicit profile choice."""
    if config.browser_executable_path:
        return config
    if options is None:
        options = detect_browsers()
    return replace(config, browser_executable_path=options[0]["path"]) if options else config


def browser_payload(config: PipelineConfig) -> dict:
    if config.upload_provider != "quark_browser":
        return {"browser_version": "", "browser_profile_dir": "", "browser_profile_status": "",
                "browser_profile_error": ""}
    try:
        profile = resolve_browser_profile(config.quark_browser_profile, config.browser_executable_path)
        return {"browser_version": version_text(profile.version), "browser_profile_dir": str(profile.directory),
                "browser_profile_status": profile.status, "browser_profile_error": ""}
    except (ValueError, RuntimeError, OSError) as exc:
        return {"browser_version": "", "browser_profile_dir": "", "browser_profile_status": "",
                "browser_profile_error": str(exc)}


def write_config(path: Path, payload: dict, *, logout_quark: bool = False) -> None:
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    updates = dict(payload)
    if ("quark_api_parent_fid" in updates
            and updates["quark_api_parent_fid"] != existing.get("quark_api_parent_fid", "0")
            and "quark_api_folder_path" not in updates):
        updates["quark_api_folder_path"] = ""
    for secret in ("telegram_api_hash", "quark_cookie", "data_server_token", "data_server_db_password"):
        if not updates.get(secret):
            updates.pop(secret, None)
    if logout_quark:
        # Rotate the base for *all* browsers in the same atomic write as the Cookie.
        # A profile may be shared with an imported config; never delete it.
        base = Path(existing.get("quark_browser_profile", PipelineConfig().quark_browser_profile))
        updates.update(quark_cookie="", quark_api_parent_fid="0", quark_api_folder_path="",
                       quark_folder_url="", quark_browser_profile=str(base.parent / f"quark-{uuid4().hex[:16]}"))
    existing.update(updates)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    remember_telegram_settings(path, existing)


def save_product_template(path: Path, config: PipelineConfig, drafts: ProductDraftStore, values: dict) -> int:
    saved = replace(config, **values)
    if saved.qianniu_auto_save_draft:
        validate_adapter(with_default_browser(saved))
    write_config(path, values)
    try:
        return drafts.bind_unassigned_shop(saved.qianniu_shop_name) if saved.qianniu_shop_name.strip() else 0
    except OSError:
        # Keep confirmation retryable when the independent draft file cannot be saved.
        write_config(path, {key: getattr(config, key) for key in values})
        raise


def prepare_download_directory(value: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请填写下载保存目录")
    path = Path(value.strip())
    if not path.is_absolute():
        raise ValueError("下载保存目录必须是绝对路径")
    path = path.resolve()
    if path == Path(path.anchor):
        raise ValueError("请选择磁盘根目录下的文件夹，不要使用磁盘根目录")
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=path):
            pass
    except OSError as exc:
        raise ValueError(f"下载保存目录不可写: {exc}") from exc
    return path


def validate_upload_batch_names(tasks: list[dict]) -> None:
    names = set()
    for task in tasks:
        name = (task.get("upload_filename", "") if task["upload_status"] == "link_pending"
                else Path(task.get("local_path", "")).name)
        target = (task.get("chinese_filename") if task.get("naming_quality") == "manual"
                  and task.get("chinese_filename") else task.get("rename_target", ""))
        keys = {value.casefold() for value in (name, target) if value}
        if keys & names:
            raise ValueError("本批次包含同名文件，请分批上传并核对内容，避免在目标目录生成重名文件")
        names.update(keys)


def validate_browser_settings(payload: dict, require_browser: bool = True) -> None:
    if not isinstance(payload.get("browser_executable_path", ""), str):
        raise ValueError("浏览器程序路径必须为字符串")
    if require_browser:
        validate_browser_path(payload.get("browser_executable_path", ""))
    for key, maximum in (("download_start_timeout_seconds", 86400),
                         ("download_transfer_timeout_seconds", 604800)):
        value = payload.get(key)
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f"{key} 必须为 1 到 {maximum} 的整数秒")
    if not isinstance(payload.get("archive_test_executable_path", ""), str):
        raise ValueError("RAR 校验程序路径必须为字符串")
    if payload.get("archive_test_executable_path"):
        find_archive_tester(payload["archive_test_executable_path"])


def validate_source_settings(payload: dict, existing: PipelineConfig, *, require_upload: bool = True,
                             require_quark_cookie: bool = True) -> None:
    mode = payload.get("telegram_access_mode", existing.telegram_access_mode)
    if mode != "api":
        raise ValueError("仅支持 Telegram API 获取消息，请先保存 API 配置")
    if type(payload.get("exclude_forwarded_posts", existing.exclude_forwarded_posts)) is not bool:
        raise ValueError("排除转发帖选项必须为布尔值")
    workers = payload.get("download_workers", existing.download_workers)
    if type(workers) is not int or not 1 <= workers <= 8:
        raise ValueError("download_workers 必须为 1 到 8 的整数")
    file_concurrency = payload.get("download_file_concurrency", existing.download_file_concurrency)
    if type(file_concurrency) is not int or not 1 <= file_concurrency <= 2:
        raise ValueError("download_file_concurrency 必须为 1 到 2 的整数")
    source = payload.get("source_channel_url", existing.source_channel_url)
    if source:
        normalize_public_channel(source)
    channel_limit = payload.get("channel_message_limit", existing.channel_message_limit)
    if type(channel_limit) is not int or not 1 <= channel_limit <= 1000:
        raise ValueError("频道消息每轮读取数量必须为 1 到 1000 的整数")
    if type(payload.get("auto_upload_after_download", existing.auto_upload_after_download)) is not bool:
        raise ValueError("下载后自动上传开关必须为布尔值")
    expiry = payload.get("quark_share_expire_days", existing.quark_share_expire_days)
    if type(expiry) is not int or expiry not in {0, 1, 7, 30}:
        raise ValueError("分享有效期仅支持1、7、30天或永久")
    provider = payload.get("upload_provider", existing.upload_provider)
    if provider not in {"local", "quark_browser", "quark_cli", "quark_api"}:
        raise ValueError("上传方式必须为本地模拟、夸克网页、夸克 CLI / WSL 或夸克 API")
    if "quark_cookie" in payload:
        validate_cookie(payload["quark_cookie"], required=False)
    validate_quark_api_settings(payload, existing, require_cookie=require_upload and provider == "quark_api"
                                and require_quark_cookie)
    validate_naming_settings(payload, existing)
    validate_browser_settings(payload, require_browser=require_upload and provider == "quark_browser")
    if require_upload and provider == "quark_cli":
        validate_quark_cli_settings(payload, existing)
    validate_telegram_settings(payload, existing)


def validate_telegram_settings(payload: dict, existing: PipelineConfig) -> None:
    """Validate account access independently of source links and upload setup."""
    if payload.get("telegram_access_mode", existing.telegram_access_mode) != "api":
        raise ValueError("仅支持 Telegram API 获取消息，请先保存 API 配置")
    from .ghelper_proxy import validate_settings
    mode = payload.get("telegram_proxy_mode", existing.telegram_proxy_mode)
    validate_settings(mode, payload.get("telegram_ghelper_profile", existing.telegram_ghelper_profile))
    parse_telegram_api_proxy(payload.get("telegram_api_proxy_url", existing.telegram_api_proxy_url))
    parse_telegram_dc2_server(payload.get("telegram_api_dc2_server", existing.telegram_api_dc2_server))
    engine = payload.get("telegram_download_engine", existing.telegram_download_engine)
    if not isinstance(engine, str) or engine not in {"telethon", "tdlib"}:
        raise ValueError("Telegram 下载引擎必须为 telethon 或 tdlib")
    api_id = payload.get("telegram_api_id", existing.telegram_api_id)
    api_hash = payload.get("telegram_api_hash") or existing.telegram_api_hash
    if type(api_id) is not int or not 1 <= api_id <= 2147483647:
        raise ValueError("Telegram API ID 必须为正整数")
    if not isinstance(api_hash, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash):
        raise ValueError("Telegram API Hash 必须为 32 位十六进制字符串")
    if payload.get("telegram_run_mode", existing.telegram_run_mode) != "once":
        raise ValueError("Telegram API 仅支持抓取一次")


def start_web_ui(config_path: str | Path, host: str = "127.0.0.1", port: int = 8765,
                 open_browser: bool = True, *, desktop=None) -> None:
    config_path = Path(config_path).resolve()
    restore_telegram_settings(config_path)
    state = WebState(config_path)
    telegram_login = TelegramLogin()
    configure_logging(PipelineConfig.from_json(config_path).output_dir / "logs", MemoryLogHandler(state))
    transfers = TransferStore(PipelineConfig.from_json(config_path))
    drafts = ProductDraftStore(transfers.config.output_dir)
    catalog = ChannelCatalog(PipelineConfig.from_json(config_path).output_dir)
    products_flow = ProductWorkflow(drafts, transfers, catalog)
    warehouse_categories = {}
    recovered_images = catalog.recover_interrupted()
    if recovered_images:
        logging.info("已恢复 %d 条中断的图片加载状态，可单独重新加载", recovered_images)
    channels = ChannelDirectory(PipelineConfig.from_json(config_path).output_dir)
    initial_config = PipelineConfig.from_json(config_path)
    if initial_config.source_channel_url and (not initial_config.data_server_enabled or not channels.path.exists()):
        channels.ensure(initial_config.source_channel_url)
    def tdlib_busy_reasons() -> list[str]:
        try:
            from .tdlib_client import status_for_config
            status = status_for_config(PipelineConfig.from_json(config_path))
        except (ImportError, OSError, ValueError, RuntimeError):
            return []
        if status.get("active_files", 0):
            return ["TDLib 文件传输"]
        if status.get("auth_pending") or status.get("state") not in {"idle", "ready", "closed"}:
            return ["TDLib 登录"]
        return []

    def sync_busy_reasons() -> list[str]:
        reasons = state.busy_reasons()
        if telegram_login.active:
            reasons.append("Telegram 登录")
        reasons.extend(tdlib_busy_reasons())
        return list(dict.fromkeys(reasons))

    server_sync = ServerSync(initial_config, channels, catalog, transfers,
                             control_lock=state.control_lock, is_busy=lambda: bool(sync_busy_reasons()))
    server_sync.drafts = drafts

    def busy_reasons() -> list[str]:
        reasons = sync_busy_reasons()
        try:
            with server_sync.lock:
                if server_sync.status.get("stage") == "syncing":
                    reasons.append("云端同步")
        except AttributeError:
            pass
        return list(dict.fromkeys(reasons))

    if initial_config.data_server_enabled:
        server_sync.start()
    logging.info("Telegram API 频道工作台; 配置文件=%s", config_path)

    auto_upload_candidates: set[str] = set()
    channel_upload_modes: dict[str, bool] = {}

    def reuse_catalog_preview(identity: str) -> None:
        try:
            sources = catalog.task_previews([transfers.get(identity)]).get(identity, [])
            transfers.cache_previews(identity, sources)
        except (ValueError, OSError):
            logging.warning("任务未能复用频道图片，任务=%s", identity)

    restored_previews = transfers.recover_catalog_previews(catalog)
    if restored_previews:
        logging.info("已从频道缓存补齐 %d 个任务的展示图", restored_previews)

    def transfer_event(event: dict) -> None:
        identity = transfers.event(event)
        if event.get("download_status") == "queued" and not event.get("image_paths"):
            reuse_catalog_preview(identity)
        if event.get("download_status") == "completed":
            transfers.enrich(identity)
            auto_upload_candidates.add(identity)

    def cloud_adapter(config: PipelineConfig, on_stage=None, on_progress=None, on_remote=None, on_phase=None):
        if config.upload_provider == "quark_api":
            return QuarkAPIStorageAdapter(
                config.quark_cookie, parent_fid=config.quark_api_parent_fid,
                timeout_seconds=config.quark_api_timeout_seconds,
                share_expire_days=config.quark_share_expire_days,
                on_stage=on_stage, on_progress=on_progress, on_remote=on_remote,
                on_phase=on_phase, stop_event=state.stop_event,
            )
        if config.upload_provider == "quark_browser":
            return QuarkBrowserStorageAdapter(folder_url=config.quark_folder_url, profile_dir=config.quark_browser_profile,
                headless=config.quark_headless, upload_input_selector=config.quark_upload_input_selector,
                file_row_selector=config.quark_file_row_selector, share_button_selector=config.quark_share_button_selector,
                share_link_selector=config.quark_share_link_selector, share_expire_days=config.quark_share_expire_days, share_create_button_selector=config.quark_share_create_button_selector, folder_ready_selector=config.quark_folder_ready_selector, timeout_seconds=config.quark_timeout_seconds,
                browser_executable_path=config.browser_executable_path, on_stage=on_stage,
                on_progress=on_progress)
        if config.upload_provider == "quark_cli":
            return QuarkCLIStorageAdapter(
                mode=config.quark_cli_mode,
                executable_path=config.quark_cli_executable_path,
                wsl_distribution=config.quark_cli_wsl_distribution,
                node_command=config.quark_cli_node_command,
                script_path=config.quark_cli_script_path,
                parent_fid=config.quark_cli_parent_fid,
                timeout_seconds=config.quark_cli_timeout_seconds,
                share_expired_type=config.quark_cli_share_expired_type,
                share_url_type=config.quark_cli_share_url_type,
                on_stage=on_stage,
                on_progress=on_progress,
                stop_event=state.stop_event,
            )
        if config.upload_provider != "local":
            raise ValueError("上传方式必须为本地模拟、夸克网页上传或夸克 CLI / WSL")
        return LocalCloudStorageAdapter(config.output_dir / "cloud_fixture")

    def api_adapter(config: PipelineConfig, *, source_kind: str | None = None,
                    topic_id: int | None = None) -> TelethonTelegramAdapter:
        row = selected_channel(config)
        return TelethonTelegramAdapter(
            config.telegram_api_id, config.telegram_api_hash, config.telegram_session, config.inbox_dir,
            scan_limit=config.telegram_scan_limit, archive_test_executable_path=config.archive_test_executable_path,
            archive_test_timeout_seconds=config.archive_test_timeout_seconds,
            proxy_url=config.telegram_api_proxy_url, dc2_server=config.telegram_api_dc2_server,
            proxy_mode=config.telegram_proxy_mode, ghelper_profile=config.telegram_ghelper_profile,
            download_start_timeout_seconds=config.download_start_timeout_seconds,
            download_transfer_timeout_seconds=config.download_transfer_timeout_seconds,
            download_workers=config.download_workers,
            download_file_concurrency=config.download_file_concurrency,
            download_engine=config.telegram_download_engine,
            exclude_forwarded_posts=config.exclude_forwarded_posts,
            source_kind=source_kind or (row or {}).get("kind", "channel"),
            topic_id=config.source_topic_id if topic_id is None else topic_id,
            stop_event=state.stop_event, on_event=transfer_event)

    def catalog_source(config: PipelineConfig) -> str:
        return source_scope(config.source_channel_url, config.source_topic_id)

    def selected_channel(config: PipelineConfig) -> dict | None:
        if not config.source_channel_url:
            return None
        try:
            return channels.get(config.source_channel_url)
        except ValueError:
            return None

    def require_selected_channel(config: PipelineConfig) -> None:
        row = selected_channel(config)
        if row is None:
            raise ValueError("请先在来源频道中保存并选择频道，再获取频道消息")
        if row.get("forum") or config.source_topic_id:
            validate_topic_selection(row, config.source_topic_id, required=True)

    def validate_topic_selection(row: dict, topic_id: int, *, required: bool = False) -> None:
        if type(topic_id) is not int or not 0 <= topic_id <= 2147483647:
            raise ValueError("来源话题 ID 无效")
        if topic_id:
            if not row.get("forum"):
                raise ValueError("普通频道或群组不能选择话题")
            channels.get_topic(row["key"], topic_id)
        elif required and row.get("forum"):
            raise ValueError("请先在来源频道中获取话题列表，再选择要读取的话题")

    def media_job_result(config: PipelineConfig, request: dict, result: dict, error: str) -> None:
        try:
            if request["kind"] == "cover":
                if not error and request.get("refresh") and result.get("full_cover_path"):
                    result = {**result, "cover_path": result["full_cover_path"], "cover_status": "ready",
                              "cover_error": "", "cover_message_id": result.get("full_cover_message_id", 0),
                              "cover_quality": "preview" if result.get("full_quality") == "large"
                              else result.get("full_quality", "full")}
                catalog.update_cover(catalog_source(config), request["message_id"], **(
                    {"full_status": "cancelled" if state.stop_event.is_set() else "failed",
                     "full_error": error} if error else result))
                if not error:
                    transfers.recover_catalog_previews(catalog)
            elif error:
                transfers.event({"chat": str(TelethonTelegramAdapter.normalize_channel(config.source_channel_url)),
                                 "topic_id": config.source_topic_id,
                                 "source_kind": (selected_channel(config) or {}).get("kind", "channel"),
                                 "message_id": request["message_id"], "filename": request["filename"],
                                 "download_status": "cancelled" if state.stop_event.is_set() else "failed",
                                 "error": error})
        except ValueError:
            logging.warning("媒体状态未写入，消息已不在当前缓存中: %s", request["message_id"])
        finally:
            with state.lock:
                state.channel_request_keys.discard((request["kind"], request["message_id"]))

    class Handler(AuthHandlerMixin, BaseHTTPRequestHandler):
        auth = AdminAuth.from_environment(host, port)

        def json_response(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if not self.auth_gate("GET"):
                return
            path = urlparse(self.path).path
            allowed_hosts = self.auth.hosts if self.auth else {f"{host}:{port}", f"localhost:{port}"}
            if self.headers.get("Host") not in allowed_hosts:
                self.json_response({"message": "访问地址未获允许"}, 403)
                return
            config = PipelineConfig.from_json(config_path)
            active_channel = selected_channel(config)
            if path == "/":
                body = (HTML + (LOGOUT_HTML if self.auth else "")).encode("utf-8")
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            elif path == "/api/config":
                options = detect_browsers()
                config = with_default_browser(config, options)
                self.json_response({**config_payload(config), **browser_payload(config), "browser_options": options})
            elif path == "/api/logs":
                self.json_response(state.snapshot())
            elif path == "/api/download-diagnostics/export":
                try:
                    body = export_diagnostics(config.output_dir / "logs")
                except OSError:
                    self.json_response({"message": "下载诊断日志暂时无法读取"}, 500)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/workbench":
                self.json_response({**transfers.snapshot(), **{key: value for key, value in state.snapshot().items() if key != "logs"},
                                    "data_sync": server_sync.snapshot(), "cloud_delete_supported": True,
                                    "record_remove_supported": True, "telegram_login": telegram_login.status(),
                                    "busy_reasons": busy_reasons()})
            elif path == "/api/drafts":
                with state.lock:
                    categories = dict(state.qianniu_categories)
                self.json_response({**products_flow.snapshot(config), "template": {
                    key: getattr(config, key) for key in QIANNU_TEMPLATE_FIELDS},
                    "template_issues": template_issues(config),
                    "qianniu_categories": categories,
                    "qianniu_products": state.product_snapshot(),
                    "running": state.running, "action": state.action,
                    "qianniu_shop": state.snapshot()["qianniu_shop"]})
            elif path == "/api/data-sync":
                self.json_response(server_sync.snapshot())
            elif path == "/api/telegram-auth/status":
                self.json_response(telegram_login.status())
            elif path == "/api/telegram-auth/qr":
                query = parse_qs(urlparse(self.path).query)
                try:
                    body = telegram_login.qr_png(query.get("ticket", [""])[0], query.get("v", [""])[0])
                except ValueError:
                    self.json_response({"message": "Telegram 登录二维码已失效，请等待自动刷新"}, 404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/tdlib/status":
                from .tdlib_client import status_for_config
                self.json_response(status_for_config(config))
            elif path == "/api/tdlib/qr":
                from .tdlib_client import client_for_config
                try:
                    client = client_for_config(config, create=False)
                    if client is None:
                        raise ValueError("TDLib 尚未启动")
                    body = client.qr_png()
                except (ValueError, ImportError):
                    self.json_response({"message": "TDLib 登录二维码暂不可用"}, 404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/channels":
                config = PipelineConfig.from_json(config_path)
                self.json_response(channels.list(config.source_channel_url, config.source_topic_id))
            elif path == "/api/telegram-channels":
                self.json_response(state.snapshot()["telegram_channels"])
            elif path == "/api/channel-messages":
                if active_channel and (not active_channel.get("forum") or config.source_topic_id):
                    self.json_response(catalog.snapshot(catalog_source(config),
                                                        exclude_forwarded_posts=config.exclude_forwarded_posts))
                else:
                    self.json_response({"channel": "", "messages": [], "oldest_scanned_id": 0,
                                        "has_more": False, "scanned_at": ""})
            elif path in {"/static/workbench.css", "/static/workbench.js", "/static/lucide.js",
                          "/static/product-drafts.css", "/static/product-drafts.js", "/static/telegram-login.js"}:
                asset = Path(__file__).parent / "static" / Path(path).name
                content_type = "text/css" if asset.suffix == ".css" else "text/javascript"
                self.file_response(asset, content_type + "; charset=utf-8")
            elif re.fullmatch(r"/api/product-drafts/[a-f0-9]{24}/images/[0-9]+", path):
                try:
                    parts = path.split("/")
                    asset, content_type = drafts.preview(parts[3], int(parts[5]))
                    self.file_response(asset, content_type)
                except (ValueError, OSError):
                    self.send_error(404)
            elif re.fullmatch(r"/api/product-drafts/[a-f0-9]{24}/export", path):
                try:
                    import io
                    row = drafts.get(path.split("/")[3])
                    stream = io.BytesIO()
                    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
                        archive.writestr("product.json", json.dumps(
                            {key: row[key] for key in ("title", "price", "stock", "category", "format", "variant", "description")},
                            ensure_ascii=False, indent=2))
                        current = delivery(row, transfers)
                        archive.writestr("delivery.txt", current["text"] or "不可交付：" + current["reason"])
                        for index, selected in enumerate(row["image_indices"]):
                            image, _ = drafts.preview(row["id"], selected)
                            archive.write(image, f"images/{index + 1}{image.suffix}")
                    body = stream.getvalue()
                except (ValueError, OSError):
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Disposition", 'attachment; filename="product-draft.zip"')
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            elif re.fullmatch(r"/api/preview/[a-f0-9]{24}/[0-9]+", path):
                try:
                    _, _, _, identity, index = path.split("/")
                    asset, content_type = transfers.preview(identity, int(index))
                    query = parse_qs(urlparse(self.path).query)
                    self.file_response(asset, content_type, version=query.get("v", [""])[0])
                except (ValueError, OSError):
                    self.send_error(404)
            elif re.fullmatch(r"/api/channel-(?:full-)?preview/[0-9]+", path):
                try:
                    query = parse_qs(urlparse(self.path).query)
                    scope = query.get("source", [""])[0]
                    if scope:
                        peer, topic_id = split_scope(scope)
                        row = channels.get(peer)
                        validate_topic_selection(row, topic_id, required=True)
                    else:
                        require_selected_channel(config)
                        scope = catalog_source(config)
                    message_id = int(path.rsplit("/", 1)[1])
                    config = PipelineConfig.from_json(config_path)
                    asset, content_type = catalog.preview(scope, message_id,
                                                          exclude_forwarded_posts=config.exclude_forwarded_posts,
                                                          photo_id=int(query.get("photo", ["0"])[0]),
                                                          full=path.startswith("/api/channel-full-preview/"))
                    self.file_response(asset, content_type,
                                       version=query.get("v", [""])[0] if query.get("source") else "")
                except (ValueError, OSError):
                    self.send_error(404)
            elif re.fullmatch(r"/api/channel-avatar/[1-9][0-9]*", path):
                try:
                    identity = int(path.rsplit("/", 1)[1])
                    row = next((row for row in channels.list()["channels"]
                                if row.get("id") == identity and row.get("avatar_url")), None)
                    if row is None:
                        raise ValueError("频道头像不存在")
                    root = (config.output_dir / ".channel-avatars").resolve()
                    asset = (root / f"{identity}.jpg").resolve()
                    if asset.parent != root or image_type(asset) != "image/jpeg":
                        raise ValueError("频道头像不存在")
                    self.file_response(asset, "image/jpeg")
                except (ValueError, OSError):
                    self.send_error(404)
            elif re.fullmatch(r"/api/synced-image/[a-f0-9]{64}\.(?:jpg|png|gif|webp)", path):
                asset = (server_sync.root / "assets" / path.rsplit("/", 1)[1]).resolve()
                try:
                    mime = image_type(asset)
                    if asset.parent != (server_sync.root / "assets").resolve() or not mime:
                        raise ValueError("同步图片不存在")
                    self.file_response(asset, mime)
                except (ValueError, OSError):
                    self.send_error(404)
            else:
                self.send_error(404)

        def file_response(self, asset: Path, content_type: str, *, version: str = "") -> None:
            try:
                stream = asset.open("rb")
            except OSError:
                self.send_error(404)
                return
            with stream:
                info = os.fstat(stream.fileno())
                current_version = image_version(asset, info)
                etag = f'W/"{current_version}"'
                immutable = content_type.startswith("image/") and version == current_version
                cache_control = "private, max-age=86400, immutable" if immutable else "private, no-cache"
                matches = self.headers.get("If-None-Match")
                unchanged = False
                if matches is not None:
                    unchanged = any(value.strip() == "*" or value.strip().removeprefix("W/") == etag[2:]
                                    for value in matches.split(","))
                elif modified_since := self.headers.get("If-Modified-Since"):
                    try:
                        unchanged = int(info.st_mtime) <= parsedate_to_datetime(modified_since).timestamp()
                    except (ValueError, TypeError, OverflowError):
                        pass
                self.send_response(304 if unchanged else 200)
                self.send_header("ETag", etag)
                self.send_header("Last-Modified", formatdate(info.st_mtime, usegmt=True))
                self.send_header("Cache-Control", cache_control)
                self.send_header("X-Content-Type-Options", "nosniff")
                if not unchanged:
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(info.st_size))
                self.end_headers()
                if not unchanged:
                    try:
                        shutil.copyfileobj(stream, self.wfile, length=64 * 1024)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass

        def do_POST(self) -> None:
            if not self.auth_gate("POST"):
                return
            expected_hosts = {f"{host}:{port}", f"localhost:{port}"}
            if (self.headers.get("Host") not in expected_hosts
                    or self.headers.get("Sec-Fetch-Site") == "cross-site"
                    or (self.headers.get("Origin") and self.headers["Origin"] not in
                        {f"http://{value}" for value in expected_hosts})):
                self.json_response({"message": "仅允许本机同源请求"}, 403)
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
            except ValueError:
                self.json_response({"message": "请求长度无效"}, 400)
                return
            if length < 0 or length > 65536:
                self.json_response({"message": "请求体过大"}, 413)
                return
            body = self.rfile.read(length)
            path = urlparse(self.path).path
            try:
                arguments = json.loads(body or b"{}")
                if not isinstance(arguments, dict):
                    raise ValueError("请求必须为 JSON 对象")
            except (ValueError, UnicodeDecodeError) as exc:
                self.json_response({"message": str(exc)}, 400)
                return
            if desktop is not None and desktop.closing.is_set():
                self.json_response({"message": "程序正在退出，请等待任务保存"}, 409)
                return
            if path == "/api/channel-parts":
                with state.control_lock:
                    if state.running or (desktop is not None and desktop.closing.is_set()):
                        self.json_response({"message": "请等当前任务结束后再核对分包"}, 409)
                        return
                    try:
                        config = PipelineConfig.from_json(config_path)
                        require_selected_channel(config)
                        scope = catalog_source(config)
                        if set(arguments) != {"channel", "key", "decision"} or arguments["channel"] != scope:
                            raise ValueError("频道或话题已变化，请刷新后重新核对")
                        catalog.review_parts(scope, arguments["key"], arguments["decision"],
                                             exclude_forwarded_posts=config.exclude_forwarded_posts)
                    except ValueError as exc:
                        self.json_response({"message": str(exc)}, 400)
                        return
                    except OSError:
                        self.json_response({"message": "分包核对未保存，请检查本机目录权限和磁盘空间"}, 500)
                        return
                self.json_response({"message": "分包判断已在本机更新"})
                return
            if path == "/api/telegram-proxy-check":
                try:
                    if set(arguments) - {"telegram_ghelper_profile", "telegram_api_proxy_url"}:
                        raise ValueError("Telegram 代理检测参数无效")
                    config = PipelineConfig.from_json(config_path)
                    from .telegram_proxy import check_telegram_proxy
                    result = check_telegram_proxy(
                        arguments.get("telegram_ghelper_profile", config.telegram_ghelper_profile),
                        arguments.get("telegram_api_proxy_url", config.telegram_api_proxy_url))
                except (ValueError, RuntimeError) as exc:
                    self.json_response({"message": str(exc)}, 400)
                    return
                self.json_response(result)
                return
            if path == "/api/quark-logout":
                if set(arguments) != {"confirm"} or arguments["confirm"] is not True:
                    self.json_response({"message": "请确认退出本机夸克账号"}, 400)
                    return
                with state.control_lock:
                    if desktop is not None and desktop.closing.is_set():
                        self.json_response({"message": "程序正在退出，请等待任务保存"}, 409)
                        return
                    if state.busy_reasons() or telegram_login.active:
                        self.json_response({"message": "请在当前任务或登录结束后退出夸克账号"}, 409)
                        return
                    try:
                        write_config(config_path, {}, logout_quark=True)
                        transfers.use_config(PipelineConfig.from_json(config_path))
                    except (OSError, ValueError, TypeError, RuntimeError):
                        self.json_response({"message": "退出夸克账号未完成，请检查本机配置和目录权限后重试"}, 500)
                        return
                    with state.lock:
                        state.quark_login = {"stage": "idle", "message": "", "saved_at": ""}
                        if state.action == "quark-login":
                            state.error = ""
                self.json_response({"message": "已退出本机夸克账号，请重新登录并选择上传目录"})
                return
            if path == "/api/quark-folders":
                try:
                    if set(arguments) - {"parent_fid", "page", "quark_cookie"}:
                        raise ValueError("夸克目录请求参数无效")
                    config = PipelineConfig.from_json(config_path)
                    cookie = arguments.get("quark_cookie", config.quark_cookie)
                    validate_cookie(cookie)
                    # Browsing owns its client and never starts or stops a transfer worker.
                    cloud = QuarkAPIStorageAdapter(cookie, timeout_seconds=15)
                    result = cloud.list_folders(arguments.get("parent_fid", "0"),
                                                page=arguments.get("page", 1))
                except ValueError as exc:
                    self.json_response({"message": str(exc)}, 400)
                    return
                except QuarkAPIError as exc:
                    self.json_response({"message": str(exc)}, 502)
                    return
                self.json_response(result)
                return
            if path in {"/api/telegram-api-login", "/api/telegram-auth/auth", "/api/telegram-auth/cancel"}:
                with state.control_lock:
                    try:
                        if path == "/api/telegram-auth/cancel":
                            if set(arguments) != {"ticket"}:
                                raise ValueError("Telegram 登录参数无效")
                            result = telegram_login.cancel(arguments["ticket"])
                        elif path == "/api/telegram-auth/auth":
                            if set(arguments) != {"ticket", "field", "value"}:
                                raise ValueError("Telegram 登录参数无效")
                            result = telegram_login.submit(arguments["ticket"], arguments["field"], arguments["value"])
                        else:
                            if state.running:
                                raise TelegramLoginBusy("请在当前任务结束后登录 Telegram")
                            if set(arguments) - {"method"}:
                                raise ValueError("Telegram 登录参数无效")
                            config = PipelineConfig.from_json(config_path)
                            validate_telegram_settings({}, config)
                            result = telegram_login.start(lambda: api_adapter(config), arguments.get("method", "qr"))
                    except TelegramLoginBusy as exc:
                        self.json_response({"message": str(exc)}, 409)
                        return
                    except (ValueError, RuntimeError) as exc:
                        self.json_response({"message": str(exc)}, 400)
                        return
                self.json_response(result)
                return
            if path in {"/api/tdlib/login", "/api/tdlib/auth"}:
                with state.control_lock:
                    if state.running or telegram_login.active:
                        self.json_response({"message": "请在当前任务结束后登录 TDLib"}, 409)
                        return
                    try:
                        config = PipelineConfig.from_json(config_path)
                        validate_telegram_settings({}, config)
                        from .tdlib_client import client_for_config, runtime_status
                        if not runtime_status()["available"]:
                            raise RuntimeError("未安装 TDLib，请先安装 requirements.txt")
                        # TDLib reports automatic-route failures through its own
                        # status object; the Telethon preflight would duplicate
                        # the route probe before TDLib has initialized.
                        if config.telegram_proxy_mode != "auto":
                            api_adapter(config)._check_proxy()
                        if path == "/api/tdlib/login":
                            if set(arguments) - {"method"}:
                                raise ValueError("TDLib 登录参数无效")
                            method = arguments.get("method", "qr")
                            if not isinstance(method, str) or method not in {"qr", "phone"}:
                                raise ValueError("TDLib 登录方式无效")
                            result = client_for_config(config).login(method)
                        else:
                            if set(arguments) != {"field", "value"}:
                                raise ValueError("TDLib 登录参数无效")
                            result = client_for_config(config).submit(arguments["field"], arguments["value"])
                        self.json_response(result)
                    except (ValueError, RuntimeError, OSError, TimeoutError) as exc:
                        self.json_response({"message": str(exc)}, 400)
                return
            if path in {"/api/drafts/create", "/api/drafts/save", "/api/drafts/template",
                        "/api/drafts/associations", "/api/drafts/review", "/api/drafts/bulk",
                        "/api/drafts/templates", "/api/drafts/delivery",
                        "/api/drafts/preflight", "/api/drafts/confirm", "/api/drafts/reopen", "/api/qianniu/shop/confirm"}:
                with state.control_lock:
                    try:
                        config = PipelineConfig.from_json(config_path)
                        if path == "/api/drafts/template":
                            if state.running:
                                self.json_response({"message": "任务运行中，暂时不能修改发布模板"}, 409)
                                return
                            if set(arguments) - QIANNU_TEMPLATE_FIELDS:
                                raise ValueError("发布模板字段无效")
                            count = save_product_template(config_path, config, drafts, arguments)
                            if arguments.get("qianniu_shop_name", config.qianniu_shop_name) != config.qianniu_shop_name:
                                with state.lock:
                                    state.qianniu_shop = {"stage": "idle", "ticket": "", "candidates": [], "error": ""}
                                    state.qianniu_products = {}
                            result = {"message": "发布模板已保存", "bound_drafts": count}
                        elif path == "/api/qianniu/shop/confirm":
                            if state.running:
                                self.json_response({"message": "请等待店铺识别任务结束后确认"}, 409)
                                return
                            if set(arguments) != {"ticket", "index"} or type(arguments["index"]) is not int:
                                raise ValueError("店铺确认参数无效")
                            with state.lock:
                                detected = dict(state.qianniu_shop)
                            index = arguments["index"]
                            if (not detected.get("ticket") or arguments["ticket"] != detected["ticket"]
                                    or detected["stage"] != "detected"
                                    or time.time() - detected.get("detected_at", 0) > SHOP_CONFIRM_SECONDS
                                    or not 0 <= index < len(detected["candidates"])):
                                raise DraftConflict("识别结果已失效，请重新登录识别店铺")
                            if config.qianniu_shop_name != detected.get("base_shop", ""):
                                raise DraftConflict("目标店铺已修改，请重新识别后确认")
                            name = shop_name(detected["candidates"][index].get("name"))
                            if not name:
                                raise ValueError("未取得有效店铺名称，请重新识别")
                            count = save_product_template(config_path, config, drafts, {"qianniu_shop_name": name})
                            with state.lock:
                                state.qianniu_shop.update(stage="confirmed", selected=index, error="")
                                state.qianniu_products = {}
                            result = {"message": f"已绑定店铺：{name}", "shop_name": name, "bound_drafts": count}
                        elif path == "/api/drafts/associations":
                            if set(arguments) != {"id"} or not isinstance(arguments["id"], str):
                                raise ValueError("请选择要核对的文件")
                            result = {"items": associations(drafts, transfers.get(arguments["id"]))}
                        elif path == "/api/drafts/delivery":
                            row = drafts.get(arguments.get("id"))
                            if set(arguments) != {"id", "revision"} or arguments["revision"] != row["revision"]:
                                raise DraftConflict("商品已变化，请刷新后重新复制")
                            result = delivery(row, transfers)
                            if not result["url"]:
                                raise ValueError(result["reason"])
                        elif path in {"/api/drafts/create", "/api/drafts/review", "/api/drafts/bulk", "/api/drafts/templates"}:
                            if state.running:
                                raise DraftConflict("请等待当前任务完成后再整理资料")
                            if path == "/api/drafts/review":
                                result = products_flow.review(arguments, config)
                            elif path == "/api/drafts/create":
                                result = products_flow.create(arguments, config)
                            elif path == "/api/drafts/templates":
                                result = products_flow.library.save(arguments, config)
                            else:
                                result = bulk_edit(drafts, products_flow.library, transfers, config, arguments)
                        elif path == "/api/drafts/save":
                            if set(arguments) != {"id", "revision", "values"}:
                                raise ValueError("商品资料保存参数无效")
                            row = drafts.edit(arguments["id"], arguments["revision"], arguments["values"])
                            result = {"message": "商品资料已保存", "id": row["id"], "revision": row["revision"]}
                        elif path == "/api/drafts/preflight":
                            result = draft_preflight(arguments, with_default_browser(config))
                        else:
                            if state.running:
                                raise DraftConflict("请等待当前任务结束后核对")
                            with drafts.lock:
                                result = resolve_pending(arguments, reopen=path == "/api/drafts/reopen")
                    except DraftConflict as exc:
                        self.json_response({"message": str(exc)}, 409)
                        return
                    except (ValueError, RuntimeError, OSError, TypeError) as exc:
                        self.json_response({"message": str(exc)}, 400)
                        return
                self.json_response(result)
                return
            if path == "/api/config":
                with state.control_lock:
                    with state.lock:
                        busy = state.running
                    if busy or telegram_login.active:
                        self.json_response({"message": "任务或 Telegram 登录进行中，不能修改配置"}, 409)
                        return
                    try:
                        existing = PipelineConfig.from_json(config_path)
                        allowed = set(config_payload(existing)) - {
                            "download_dir", "log_path", "unverified_dir", "telegram_api_configured",
                            "telegram_crypto_backend", "quark_cookie_configured",
                            "data_server_token_configured", "data_server_db_password_configured",
                        }
                        allowed.update({"telegram_scan_limit", "cloud_folder", "telegram_api_hash", "quark_cookie",
                                        "data_server_token", "data_server_db_password"})
                        payload = {key: value for key, value in arguments.items() if key in allowed}
                        next_source = payload.get("source_channel_url", existing.source_channel_url)
                        if channel_key(next_source) != channel_key(existing.source_channel_url) and "source_topic_id" not in payload:
                            payload["source_topic_id"] = 0
                        next_topic = payload.get("source_topic_id", existing.source_topic_id)
                        if type(next_topic) is not int or not 0 <= next_topic <= 2147483647:
                            raise ValueError("来源话题 ID 无效")
                        if next_topic:
                            validate_topic_selection(channels.get(next_source), next_topic)
                        if arguments.get("data_server_url") and "data_server_backend" not in arguments:
                            payload["data_server_backend"] = "http"
                        if "data_server_url" in payload:
                            payload["data_server_url"] = validate_endpoint(payload["data_server_url"])
                        if (payload.get("data_server_url", existing.data_server_url) != existing.data_server_url
                                and existing.data_server_token and not payload.get("data_server_token")
                                and payload.get("data_server_backend", existing.data_server_backend) == "http"):
                            raise ValueError("更换云端服务地址时请重新填写同步密码")
                        if arguments.get("telegram_access_mode", "api") != "api" or arguments.get("telegram_run_mode", "once") != "once":
                            raise ValueError("仅支持 Telegram API 抓取一次")
                        validation = {**config_payload(existing), **payload}
                        if validation["upload_provider"] == "quark_browser" and "browser_executable_path" not in payload:
                            validation["browser_executable_path"] = with_default_browser(existing).browser_executable_path
                        validate_source_settings(validation, existing,
                                                 require_quark_cookie=False)
                        replace(existing, **{key: value for key, value in payload.items()
                                             if (key.startswith("data_server_") or key in QIANNU_TEMPLATE_FIELDS) and
                                             (key not in {"data_server_token", "data_server_db_password"} or value)})
                        if "inbox_dir" in payload:
                            payload["inbox_dir"] = str(prepare_download_directory(payload["inbox_dir"]))
                        payload.update({"fetch_mode": "recent", "source_chat": "", "message_ids": [],
                                        "telegram_access_mode": "api", "telegram_run_mode": "once"})
                        write_config(config_path, payload)
                        saved_config = PipelineConfig.from_json(config_path)
                        transfers.use_config(saved_config)
                        transfers.recover_catalog_previews(catalog)
                        with state.lock:
                            if (saved_config.telegram_api_id != existing.telegram_api_id
                                    or saved_config.telegram_api_hash != existing.telegram_api_hash):
                                state.telegram_channels = {
                                    "stage": "idle", "scanned_at": "", "error": "",
                                    "found": 0, "added": 0, "updated": 0,
                                }
                            elif (saved_config.source_channel_url != existing.source_channel_url
                                  or saved_config.source_topic_id != existing.source_topic_id):
                                state.channel_scan = {}
                        if saved_config.source_channel_url and (not saved_config.data_server_enabled
                                or saved_config.source_channel_url != existing.source_channel_url or not channels.path.exists()):
                            channels.ensure(saved_config.source_channel_url)
                    except (ValueError, RuntimeError, OSError) as exc:
                        self.json_response({"message": str(exc)}, 400)
                        return
                server_sync.configure(saved_config)
                if saved_config.data_server_enabled:
                    server_sync.start()
                self.json_response({"message": "配置已保存"})
            elif path == "/api/data-connect":
                import httpx
                from .server_sync import HTTPDataClient
                try:
                    if set(arguments) - {"url", "token"}:
                        raise ValueError("云端连接参数无效")
                    with state.control_lock:
                        if state.running or telegram_login.active:
                            self.json_response({"message": "请等待任务或 Telegram 登录结束后连接云端"}, 409)
                            return
                        before = config_path.read_bytes()
                        existing = PipelineConfig.from_json(config_path)
                        endpoint = validate_endpoint(arguments.get("url", existing.data_server_url))
                        token = arguments.get("token") or existing.data_server_token
                        if endpoint != existing.data_server_url and not arguments.get("token"):
                            raise ValueError("更换云端服务地址时请重新填写同步密码")
                        candidate = replace(existing, data_server_backend="http", data_server_enabled=False,
                                            data_server_url=endpoint, data_server_token=token)
                        if not candidate.data_server_url or not candidate.data_server_token:
                            raise ValueError("请填写云端服务地址和同步密码")
                    client = HTTPDataClient(candidate, discover_workspace=True)
                    try:
                        health = client.health()
                    finally:
                        client.close()
                    workspace = health.get("workspace")
                    if not isinstance(workspace, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", workspace):
                        raise ValueError("此服务未提供共享空间，请联系管理员升级云端接口")
                    with state.control_lock:
                        if (state.running or telegram_login.active or config_path.read_bytes() != before
                                or (desktop is not None and desktop.closing.is_set())):
                            self.json_response({"message": "本机状态或配置已变化，请重新连接云端"}, 409)
                            return
                        saved_config = replace(candidate, data_server_enabled=True, data_server_workspace=workspace)
                        write_config(config_path, {
                            "data_server_backend": "http", "data_server_enabled": True,
                            "data_server_url": saved_config.data_server_url,
                            "data_server_token": saved_config.data_server_token,
                            "data_server_workspace": workspace,
                        })
                        transfers.use_config(saved_config)
                except httpx.HTTPStatusError as exc:
                    message = {401: "同步密码错误或同步已停用，请联系管理员",
                               403: "云端拒绝了此同步请求，请联系管理员",
                               429: "同步密码错误次数过多，请稍后重试"}.get(
                                   exc.response.status_code, "云端服务暂时不可用，请稍后重试")
                    self.json_response({"message": message}, 400)
                    return
                except httpx.TransportError:
                    self.json_response({"message": "云端连接失败，请检查网络、服务地址及 HTTPS 证书"}, 400)
                    return
                except (ValueError, OSError, TypeError):
                    self.json_response({"message": "云端连接未完成，请检查服务地址、同步密码及本地配置"}, 400)
                    return
                server_sync.configure(saved_config)
                server_sync.start()
                self.json_response({"message": "连接成功，已开启云端同步", "workspace": workspace})
            elif path == "/api/data-check":
                config = PipelineConfig.from_json(config_path)
                if arguments:
                    self.json_response({"message": "连接检查参数无效"}, 400)
                    return
                if config.data_server_backend == "http":
                    if not config.data_server_url or not config.data_server_token:
                        self.json_response({"message": "请先保存云端服务地址和同步密码"}, 400)
                        return
                    from .server_sync import HTTPDataClient
                    import httpx
                    client = HTTPDataClient(config)
                    try:
                        client.health()
                    except httpx.HTTPStatusError as exc:
                        message = ({401: "同步密码错误或同步已停用，请联系管理员",
                                    403: "同步密码无权访问所选工作空间，请核对共享空间",
                                    429: "同步密码错误次数过多，请稍后重试"}
                                   .get(exc.response.status_code, "云端服务暂时不可用，请稍后重试"))
                        self.json_response({"message": message}, 400)
                        return
                    except (httpx.TransportError, ValueError):
                        self.json_response({"message": "云端连接失败，请检查网络、服务地址及 HTTPS 证书"}, 400)
                        return
                    finally:
                        client.close()
                    self.json_response({"message": "云端连接成功，共享空间已验证"})
                    return
                if not config.data_server_db_password:
                    self.json_response({"message": "请先保存数据库密码"}, 400)
                    return
                try:
                    replace(config, data_server_enabled=True)
                    from .database_storage import database_engine
                    engine = database_engine(config)
                    try:
                        with engine.connect() as connection:
                            connection.exec_driver_sql("SELECT 1").scalar_one()
                    finally:
                        engine.dispose()
                except Exception:
                    self.json_response({"message": "数据库连接失败，请检查地址、端口、账号权限与 TLS 配置"}, 400)
                    return
                self.json_response({"message": "数据库连接成功"})
            elif path == "/api/data-sync":
                if set(arguments) - {"resolve"}:
                    self.json_response({"message": "同步参数无效"}, 400)
                    return
                if arguments:
                    try:
                        server_sync.resolve(arguments.get("resolve"))
                    except ValueError as exc:
                        self.json_response({"message": str(exc)}, 400)
                        return
                if not server_sync.config.data_server_enabled:
                    self.json_response({"message": "请先在设置中启用服务器数据同步"}, 400)
                    return
                server_sync.wake.set()
                self.json_response({"message": "已请求同步"})
            elif path == "/api/library/remove":
                with state.control_lock:
                    if state.running:
                        self.json_response({"message": "任务运行中，不能移除素材记录"}, 409)
                        return
                    try:
                        if arguments.get("confirm") is not True or not isinstance(arguments.get("id"), str):
                            raise ValueError("请先确认要移除的素材记录")
                        identity = arguments["id"]
                        task = transfers.get(identity)
                        if any(r["protected"] for r in associations(drafts, task)):
                            raise DraftConflict("此记录关联已保存或待确认的商品，移除后将无法核对交付，请保留")
                        transfers.remove_record(identity)
                    except (ValueError, RuntimeError, OSError) as exc:
                        self.json_response({"message": str(exc)}, 400)
                        return
                server_sync.wake.set()
                logging.info("已从素材库移除记录：%s；本地文件和云端文件保留", task["filename"])
                self.json_response({"message": "素材记录已移除，本地文件和云端文件保留"})
            elif path == "/api/names/save":
                with state.control_lock:
                    if state.running:
                        self.json_response({"message": "任务运行中，不能修改中文名称"}, 409)
                        return
                    try:
                        entries = validated_name_entries(arguments)
                        for identity, candidate in entries:
                            transfers.update(identity, chinese_filename=candidate, naming_source="manual",
                                             naming_status="review", naming_error="", naming_quality="manual",
                                             naming_untranslated=[], naming_note="手动编辑，待确认")
                    except (ValueError, RuntimeError, OSError) as exc:
                        self.json_response({"message": str(exc)}, 400)
                        return
                self.json_response({"message": "中文候选名已保存"})
            elif path in {"/api/channels", "/api/channels/select", "/api/telegram-channels/select",
                          "/api/channels/rename", "/api/channels/remove"}:
                with state.control_lock:
                    with state.lock:
                        selecting = path in {"/api/channels/select", "/api/telegram-channels/select"}
                        blocked = state.running and (selecting or state.action in {"telegram-channels-scan", "channel-topics-scan"})
                    if blocked:
                        message = ("任务运行中，不能切换当前频道" if selecting
                                   else "正在获取账号频道或群组话题，请等待扫描结束后修改频道列表")
                        self.json_response({"message": message}, 409)
                        return
                    try:
                        config = PipelineConfig.from_json(config_path)
                        if path == "/api/channels":
                            url = arguments.get("url")
                            if not isinstance(url, str) or not url.strip():
                                raise ValueError("请填写 Telegram 频道公开链接")
                            normalized = normalize_public_channel(url)
                            name = arguments.get("name", "")
                            if not isinstance(name, str):
                                raise ValueError("频道名称必须为字符串")
                            row = channels.add(channels.canonical_url(normalized), name)
                            self.json_response({"message": "频道已添加", "channel": row})
                            return
                        key = arguments.get("key")
                        if not isinstance(key, str) or not key.strip():
                            raise ValueError("频道标识无效")
                        if path in {"/api/channels/select", "/api/telegram-channels/select"}:
                            row = channels.get(key)
                            topic_id = arguments.get("topic_id", 0)
                            validate_topic_selection(row, topic_id)
                            write_config(config_path, {"source_channel_url": row["url"], "source_topic_id": topic_id})
                            saved_config = PipelineConfig.from_json(config_path)
                            transfers.use_config(saved_config)
                            with state.lock:
                                state.channel_scan = {}
                            self.json_response({"message": "频道已切换", "channel": row})
                            return
                        if path == "/api/channels/rename":
                            name = arguments.get("name")
                            if not isinstance(name, str):
                                raise ValueError("频道名称必须为字符串")
                            row = channels.rename(key, name)
                            self.json_response({"message": "频道名称已更新", "channel": row})
                            return
                        row = channels.remove(key, config.source_channel_url)
                        self.json_response({"message": "频道已从列表移除", "channel": row})
                    except (ValueError, RuntimeError, OSError) as exc:
                        self.json_response({"message": str(exc)}, 400)
            elif path in {"/api/open-downloads", "/api/open-task"}:
                try:
                    directory = (transfers.local_file(str(arguments.get("id", ""))).parent if path == "/api/open-task"
                                 else PipelineConfig.from_json(config_path).inbox_dir.resolve())
                    directory.mkdir(parents=True, exist_ok=True)
                    os.startfile(str(directory))
                    self.json_response({"message": "已打开下载目录"})
                except (ValueError, OSError, AttributeError) as exc:
                    self.json_response({"message": f"打开目录失败: {exc}"}, 400)
            elif path == "/api/stop":
                if (not isinstance(arguments.get("task_id"), str) or not arguments["task_id"]
                        or not isinstance(arguments.get("action"), str) or not arguments["action"]
                        or set(arguments) != {"task_id", "action"}):
                    self.json_response({"message": "请刷新任务状态后，停止指定的任务"}, 400)
                    return
                with state.control_lock:
                    with state.lock:
                        if not state.running:
                            message = "当前没有运行中的任务"
                        elif arguments["task_id"] != state.task_id or arguments["action"] != state.action:
                            message = "运行任务已变化，请刷新后重新操作"
                        else:
                            message = ""
                            state.stop_event.set()
                            state.channel_requests_open = False
                            if state.action == "channel-scan":
                                state.channel_scan["stop_requested"] = True
                if message:
                    self.json_response({"message": message}, 409)
                    return
                logging.info("已请求停止指定任务：%s", arguments["action"])
                self.json_response({"message": "已请求停止指定任务"})
            elif path in {"/api/run", "/api/download", "/api/retry", "/api/upload", "/api/channel-scan",
                          "/api/names/generate", "/api/names/apply", "/api/cloud-delete",
                          "/api/telegram-channels-scan", "/api/channel-topics-scan",
                          "/api/channel-download", "/api/channel-cover", "/api/quark-login", "/api/quark-cli-login",
                          "/api/quark-cli-check", "/api/quark-api-check",
                          "/api/browser-check",
                          "/api/drafts/publish", "/api/drafts/renew", "/api/qianniu/login", *QIANNIU_LOOKUPS}:
                with state.control_lock:
                    if telegram_login.active:
                        self.json_response({"message": "Telegram 正在登录，请完成或关闭登录窗口后再开始任务"}, 409)
                        return
                    if desktop is not None and desktop.closing.is_set():
                        self.json_response({"message": "程序正在退出，请等待任务保存"}, 409)
                        return
                    with state.lock:
                        busy = state.running
                        can_enqueue = (state.channel_requests_open and not state.stop_event.is_set()
                                       and path in {"/api/channel-download", "/api/channel-cover"})
                    if busy and not can_enqueue:
                        self.json_response({"message": "已有任务运行中"}, 409)
                        return
                    if (path == "/api/channel-cover" and arguments.get("prefetch") is True
                            and not (busy and can_enqueue)):
                        self.json_response({"message": "图片预加载只能复用正在运行的频道会话"}, 409)
                        return
                    try:
                        config = PipelineConfig.from_json(config_path)
                        if (path in {"/api/browser-check", "/api/quark-login", "/api/qianniu/login",
                                     *QIANNIU_LOOKUPS, "/api/drafts/publish"}
                                or config.upload_provider == "quark_browser" or config.qianniu_auto_save_draft):
                            config = with_default_browser(config)
                        if path in {"/api/download", "/api/retry", "/api/channel-download"}:
                            auto_upload = arguments.get("auto_upload_after_download", config.auto_upload_after_download)
                            if type(auto_upload) is not bool:
                                raise ValueError("下载后上传选项必须为布尔值")
                            config = replace(config, auto_upload_after_download=auto_upload)
                            if auto_upload:
                                if config.upload_provider not in {"quark_browser", "quark_cli", "quark_api"}:
                                    raise ValueError("请先在设置中配置夸克上传方式，再使用下载并上传")
                                if config.upload_provider == "quark_browser":
                                    validate_browser_path(config.browser_executable_path)
                                cloud_adapter(config)
                        if path == "/api/drafts/renew":
                            products_flow.renewal(arguments, config)
                            validate_quark_api_settings({}, config)
                        elif path == "/api/drafts/publish":
                            report = draft_preflight(arguments, config)
                            issues = [f"{item['title']}：{item['error']}" for item in report["items"] if item["error"]]
                            if issues:
                                raise ValueError("；".join(issues))
                        elif path == "/api/qianniu/products":
                            shop = shop_name(arguments.get("shop"))
                            if set(arguments) != {"shop", "page"} or not shop:
                                raise ValueError("请先确认目标店铺，再读取商品列表")
                            products_url(arguments["page"])
                            validate_browser_path(config.browser_executable_path)
                            config = replace(config, qianniu_shop_name=shop, qianniu_save_target="warehouse")
                        elif path == "/api/qianniu/product-template":
                            if set(arguments) != {"shop", "task_id", "item_id"}:
                                raise ValueError("模板商品参数无效")
                            url = copy_product_url(arguments["item_id"])
                            products = state.product_snapshot()
                            if (products.get("stage") != "ready" or arguments["shop"] != products["shop"]
                                    or arguments["task_id"] != products["task_id"]
                                    or not any(row["id"] == arguments["item_id"] for row in products["items"])):
                                raise ValueError("商品不在当前店铺的有效列表中，请重新读取")
                            config = replace(config, qianniu_shop_name=products["shop"],
                                             qianniu_save_target="warehouse", qianniu_publish_url=url)
                            validate_category_source(config)
                        elif path == "/api/qianniu/categories":
                            if (set(arguments) != {"target", "shop", "url", "selectors"}
                                    or not isinstance(arguments["target"], str)
                                    or not isinstance(arguments["selectors"], dict)
                                    or set(arguments["selectors"]) - {"shop", "category"}):
                                raise ValueError("读取类目的参数无效")
                            config = replace(config, qianniu_shop_name=arguments["shop"],
                                             qianniu_save_target=arguments["target"],
                                             qianniu_publish_url=arguments["url"],
                                             qianniu_form_selectors=arguments["selectors"])
                            validate_category_source(config)
                        elif path == "/api/qianniu/login":
                            if set(arguments) - {"url", "shop_selector"}:
                                raise ValueError("千牛登录参数无效")
                            if "shop_selector" in arguments and (
                                    not isinstance(arguments["shop_selector"], str) or len(arguments["shop_selector"]) > 1000):
                                raise ValueError("店铺名称控件无效")
                            selectors = dict(config.qianniu_form_selectors)
                            if arguments.get("shop_selector"):
                                selectors["shop"] = arguments["shop_selector"]
                            elif "shop_selector" in arguments:
                                selectors.pop("shop", None)
                            config = replace(config, qianniu_publish_url=arguments.get("url", config.qianniu_publish_url),
                                             qianniu_form_selectors=selectors)
                            validate_browser_path(config.browser_executable_path)
                            validate_qianniu_url(config.qianniu_publish_url)
                        elif path == "/api/cloud-delete":
                            if arguments.get("confirm") is not True or not isinstance(arguments.get("id"), str):
                                raise ValueError("请先确认要删除的云端文件")
                            task = transfers.get(arguments["id"])
                            if not is_library_item(task):
                                raise ValueError("仅可操作素材库中下载成功或上传成功的文件")
                            if task.get("remote_device"):
                                raise ValueError("其他设备的任务仅可查看")
                            if config.upload_provider != "quark_api" or task.get("upload_provider") != "quark_api":
                                raise ValueError("删除云端文件仅支持夸克 API 上传记录，请切回夸克 API")
                            if task["upload_status"] != "completed":
                                raise ValueError("仅可删除已确认上传完成的文件")
                            fid, target = task.get("upload_remote_fid", ""), task.get("upload_target", "")
                            if (not isinstance(fid, str) or not FID.fullmatch(fid) or fid == "0"
                                    or arguments.get("remote_fid") != fid):
                                raise ValueError("原上传文件 ID 缺失或已变化，请刷新后再确认删除")
                            if not isinstance(target, str) or not FID.fullmatch(target) or target == fid:
                                raise ValueError("原上传目录缺失或无效，无法删除")
                            if type(task.get("upload_size")) is not int or task["upload_size"] <= 0:
                                raise ValueError("原上传文件大小缺失，无法删除")
                            transfers.upload_name(task["id"])
                            products_flow.guard_delete(task, arguments)
                            validate_quark_api_settings({}, config)
                        elif path in {"/api/names/generate", "/api/names/apply"}:
                            identities = arguments.get("ids")
                            if (not isinstance(identities, list) or not 1 <= len(identities) <= 100
                                    or any(not isinstance(identity, str) for identity in identities)
                                    or len(set(identities)) != len(identities)):
                                raise ValueError("请选择 1 到 100 条不重复的素材")
                            chosen = [transfers.get(identity) for identity in identities]
                            for task in chosen:
                                if task["download_status"] != "completed":
                                    raise ValueError("请先下载素材，再生成或应用中文名")
                                if path == "/api/names/apply":
                                    if task.get("cloud_delete_status") in {"deleting", "pending"}:
                                        raise ValueError("请先确认云端删除结果，再应用名称")
                                    validate_name(task.get("chinese_filename", ""), task["filename"])
                                    if task["upload_status"] in {"completed", "link_pending"}:
                                        if task.get("upload_provider") != "quark_api":
                                            raise ValueError("已上传文件的改名仅支持夸克 API")
                                        if not task.get("upload_remote_fid") and not task.get("upload_task_id"):
                                            raise ValueError("缺少原上传文件 ID 或任务 ID，请先补取链接")
                                    if config.upload_provider != "quark_api":
                                        raise ValueError("请先将上传方式设置为夸克 API")
                            if path == "/api/names/apply":
                                names = [row["chinese_filename"].casefold() for row in chosen]
                                if len(names) != len(set(names)):
                                    raise ValueError("选中的中文名称重复，请编辑后再应用")
                                validate_quark_api_settings({}, config)
                            validate_naming_settings({}, config)
                        elif path == "/api/upload":
                            identities = arguments.get("ids")
                            if not isinstance(identities, list) or not identities or len(identities) > 100 or not all(isinstance(item, str) for item in identities):
                                raise ValueError("请选择 1 到 100 个已下载素材")
                            if len(set(identities)) != len(identities):
                                raise ValueError("上传列表包含重复任务")
                            if config.upload_provider == "quark_api":
                                validate_upload_batch_names([transfers.get(identity) for identity in identities])
                            for identity in identities:
                                task = transfers.get(identity)
                                if task.get("cloud_delete_status") in {"deleting", "pending"}:
                                    raise ValueError("请先确认云端删除结果，再重新上传")
                                if (task["upload_status"] in {"completed", "uploading"}
                                        or task["upload_status"] == "local"
                                        and config.upload_provider not in {"quark_browser", "quark_cli", "quark_api"}):
                                    raise ValueError("选中任务已上传或正在上传")
                                if task["upload_status"] == "link_pending":
                                    if task.get("upload_target") != config.cloud_upload_target():
                                        raise ValueError("请恢复该任务原上传目标后再获取链接，不能改目录重复上传")
                                    if (config.upload_provider not in {"quark_browser", "quark_cli", "quark_api"}
                                            or task.get("upload_provider") != config.upload_provider):
                                        raise ValueError("请切回原夸克上传方式核对已有文件")
                                    transfers.upload_name(identity)
                                else:
                                    transfers.local_file(identity, completed=True)
                            if config.upload_provider == "quark_browser":
                                validate_browser_path(config.browser_executable_path)
                            cloud_adapter(config)
                        elif path in {"/api/browser-check", "/api/quark-login", "/api/quark-cli-login", "/api/quark-cli-check", "/api/quark-api-check"}:
                            if path == "/api/quark-api-check":
                                if config.upload_provider != "quark_api":
                                    raise ValueError("当前上传方式不是夸克 API")
                                validate_quark_api_settings({}, config)
                            elif path == "/api/quark-login":
                                if arguments:
                                    raise ValueError("夸克登录不接受请求参数")
                                if config.upload_provider not in {"quark_api", "quark_browser"}:
                                    raise ValueError("请先选择夸克 API 或夸克网页上传")
                            if path in {"/api/quark-cli-login", "/api/quark-cli-check"} and config.upload_provider != "quark_cli":
                                raise ValueError("当前上传方式不是夸克 CLI / WSL")
                            if path in {"/api/browser-check", "/api/quark-login"}:
                                validate_browser_settings(config_payload(config))
                            elif config.upload_provider == "quark_cli":
                                validate_quark_cli_settings(config_payload(config), config)
                            elif path != "/api/quark-api-check":
                                raise ValueError("当前上传方式与该操作不匹配")
                        else:
                            if config.telegram_access_mode != "api":
                                raise ValueError("旧配置使用 Telegram Web，请在设置中保存 API 配置后重试")
                            if path in {"/api/telegram-channels-scan", "/api/channel-topics-scan",
                                        "/api/retry"}:
                                validate_telegram_settings(config_payload(config), config)
                            else:
                                validate_source_settings(
                                    config_payload(config), config,
                                    require_upload=(config.auto_upload_after_download
                                                    if path in {"/api/download", "/api/channel-download"}
                                                    else path not in {"/api/channel-scan", "/api/channel-cover"}),
                                )
                            if path in {"/api/channel-scan", "/api/channel-download", "/api/channel-cover"}:
                                require_selected_channel(config)
                                TelethonTelegramAdapter.normalize_channel(config.source_channel_url)
                            if path in {"/api/download", "/api/run"} and config.source_channel_url:
                                require_selected_channel(config)
                            if path == "/api/channel-scan":
                                if type(arguments.get("older", False)) is not bool:
                                    raise ValueError("扫描范围无效")
                                if arguments.get("older"):
                                    listing = catalog.snapshot(catalog_source(config),
                                                               exclude_forwarded_posts=config.exclude_forwarded_posts)
                                    if not listing["has_more"] or not listing["oldest_scanned_id"]:
                                        raise ValueError("没有可继续读取的更早消息")
                            if path == "/api/telegram-channels-scan" and arguments:
                                raise ValueError("已加入频道扫描不接受请求参数")
                            if path == "/api/channel-topics-scan":
                                if set(arguments) != {"key"} or not isinstance(arguments["key"], str):
                                    raise ValueError("请选择已保存的来源以获取话题")
                                channels.get(arguments["key"])
                            if path in {"/api/channel-download", "/api/channel-cover"}:
                                if path == "/api/channel-cover" and type(arguments.get("refresh", False)) is not bool:
                                    raise ValueError("图片刷新参数无效")
                                if path == "/api/channel-cover":
                                    if type(arguments.get("gallery", False)) is not bool or type(arguments.get("original", False)) is not bool:
                                        raise ValueError("图集参数无效")
                                    photo_id = arguments.get("photo_id", 0)
                                    if type(photo_id) is not int or not 0 <= photo_id <= 2147483647 or photo_id and not arguments.get("gallery"):
                                        raise ValueError("图片消息 ID 无效")
                                ids = arguments.get("ids") if path == "/api/channel-download" else [arguments.get("id")]
                                if (not isinstance(ids, list) or not 1 <= len(ids) <= 20
                                        or any(type(mid) is not int or mid <= 0 for mid in ids)
                                        or len(set(ids)) != len(ids)):
                                    raise ValueError("请选择 1 到 20 条不重复的频道消息")
                                messages = {row["message_id"]: row for row in
                                            catalog.snapshot(catalog_source(config),
                                                             exclude_forwarded_posts=config.exclude_forwarded_posts)["messages"]}
                                for mid in ids:
                                    if mid not in messages:
                                        raise ValueError(f"消息 {mid} 不在当前频道列表中，请先重新读取")
                                    if path == "/api/channel-download" and transfers.has_completed_message(config.source_channel_url, mid):
                                        raise ValueError(f"消息 {mid} 已下载，请在下载任务中查看")
                                if path == "/api/channel-cover" and arguments.get("gallery"):
                                    images = messages[ids[0]].get("full_images", [])
                                    selected = [item for item in images if not photo_id or item["message_id"] == photo_id]
                                    if photo_id and not selected:
                                        raise ValueError("所选图片不在该资源图集中")
                                    if (selected and not arguments.get("refresh") and all(
                                            item.get("full_cover_url") and item.get("full_status") == "ready"
                                            and (not arguments.get("original") or item.get("full_quality") in {"full", "document_thumbnail"})
                                            for item in selected)):
                                        self.json_response({"message": "图集已缓存", "images": selected})
                                        return
                                if (path == "/api/channel-cover" and not arguments.get("gallery") and messages[ids[0]].get("full_cover_url")
                                        and not arguments.get("refresh", False)
                                        and (not arguments.get("original", False) or messages[ids[0]].get("full_quality") in {"full", "document_thumbnail"})):
                                    self.json_response({"message": "高清图已缓存",
                                                        "url": messages[ids[0]]["full_cover_url"]})
                                    return
                            if path == "/api/retry":
                                task = transfers.get(str(arguments.get("id", "")))
                                if not task.get("message_id") or not task.get("chat") or task["download_status"] not in {"failed", "cancelled", "interrupted"}:
                                    raise ValueError("仅支持重新下载失败或中断的 Telegram 任务")
                    except (ValueError, RuntimeError, OSError) as exc:
                        self.json_response({"message": str(exc)}, 400)
                        return
                    registration_error, prepared = "", []
                    with state.lock:
                        if path in {"/api/channel-download", "/api/channel-cover"}:
                            kind = "download" if path == "/api/channel-download" else "cover"
                            keys = [(kind, mid) for mid in ids]
                            if (busy and (not state.channel_requests_open or state.stop_event.is_set())
                                    or len(state.channel_request_keys) + len(keys) > 40
                                    or any(key in state.channel_request_keys for key in keys)):
                                self.json_response({"message": "任务已提交或队列暂不可用，请刷新后重试"}, 409)
                                return
                            try:
                                for mid, key in zip(ids, keys):
                                    row = messages[mid]
                                    prepared.append({"kind": kind, "message_id": mid, "filename": row["filename"],
                                                     "original": arguments.get("original") is True,
                                                     "refresh": arguments.get("refresh") is True,
                                                     "gallery": arguments.get("gallery") is True,
                                                     "photo_id": arguments.get("photo_id", 0),
                                                     "cached_images": catalog.album_cache(catalog_source(config), mid) if kind == "cover" else [],
                                                     "auto_upload_after_download": config.auto_upload_after_download,
                                                     "cover_message_id": row.get("cover_message_id", 0)})
                                    if kind == "download":
                                        identity = transfers.event({
                                            "chat": row["chat"], "message_id": mid,
                                            "topic_id": config.source_topic_id,
                                            "source_kind": (selected_channel(config) or {}).get("kind", "channel"),
                                            "filename": row["filename"], "title": row.get("text") or row["filename"],
                                            "source_url": row.get("source_url", ""), "size": row.get("size") or 0,
                                            "download_status": "queued",
                                        })
                                        reuse_catalog_preview(identity)
                                        channel_upload_modes[identity] = (config.auto_upload_after_download
                                            and row.get("model_part_state") not in ("candidate", "confirmed"))
                                    else:
                                        catalog.update_cover(catalog_source(config), mid, full_status="loading", full_error="")
                                state.channel_request_keys.update(keys)
                                if kind == "cover" and not arguments.get("prefetch", False):
                                    state.channel_requests.extendleft(reversed(prepared))
                                else:
                                    state.channel_requests.extend(prepared)
                            except (ValueError, OSError) as exc:
                                registration_error = str(exc)
                        if not busy and not registration_error:
                            state.stop_event.clear()
                            state.running = True
                            state.action = path.removeprefix("/api/")
                            state.task_id = uuid4().hex
                            state.error = ""
                            state.channel_requests_open = path in {
                                "/api/channel-scan", "/api/channel-cover", "/api/channel-download"}
                        if path == "/api/channel-scan":
                            state.channel_scan_started = time.monotonic()
                            state.channel_scan = {"stage": "connecting", "target": config.channel_message_limit,
                                                  "found": 0, "scanned": 0, "processed": 0, "total": 0,
                                                  "ready": 0, "failed": 0, "no_cover": 0, "cached": 0}
                        if path == "/api/telegram-channels-scan":
                            state.telegram_channels = {"stage": "connecting", "scanned_at": "",
                                                       "error": "", "found": 0, "added": 0, "updated": 0}
                        if path == "/api/channel-topics-scan":
                            state.telegram_topics = {"stage": "loading", "channel": channel_key(arguments["key"]),
                                                     "found": 0, "error": ""}
                        if path == "/api/qianniu/login":
                            state.qianniu_products = {}
                            state.qianniu_shop = {"stage": "starting", "ticket": uuid4().hex,
                                                 "base_shop": config.qianniu_shop_name, "candidates": [], "error": ""}
                        if path in QIANNIU_LOOKUPS:
                            lookup_task = state.task_id
                            lookup = {"task_id": lookup_task, "stage": "reading", "items": []}
                            if path == "/api/qianniu/products":
                                state.qianniu_products = {**lookup, "shop": config.qianniu_shop_name,
                                                          "page": arguments["page"]}
                            else:
                                if path == "/api/qianniu/product-template":
                                    lookup.update(source=arguments["task_id"], item_id=arguments["item_id"])
                                state.qianniu_categories = lookup
                        if path == "/api/quark-login" and config.upload_provider == "quark_api":
                            state.quark_login = {"stage": "opening", "message": "正在打开夸克登录窗口", "saved_at": ""}
                if registration_error:
                    for request in prepared:
                        try:
                            media_job_result(config, request, {}, registration_error)
                        except OSError:
                            logging.warning("任务提交失败，状态保存未完成", exc_info=True)
                    self.json_response({"message": f"任务提交失败: {registration_error}"}, 400)
                    return
                if not busy:
                    threading.Thread(target=worker, args=(path, arguments, config), daemon=True).start()
                if path in QIANNIU_LOOKUPS:
                    self.json_response({"message": "正在" + QIANNIU_LOOKUPS[path], "task_id": lookup_task})
                else:
                    self.json_response({"message": "任务已加入下载/图片队列" if busy else "任务已启动"})
            else:
                self.send_error(404)

        def log_message(self, format: str, *args) -> None:
            if args and isinstance(args[0], str) and any(route in args[0] for route in ("/api/logs", "/api/workbench", "/api/preview", "/static/")):
                return
            logging.info("Web %s", format % args)

    def upload_tasks(identities: list[str], config: PipelineConfig) -> None:
        completed_uploads = []
        if config.upload_provider == "quark_api":
            translator = None
            for identity in identities:
                if state.stop_event.is_set():
                    return
                task = transfers.get(identity)
                manual_draft = task.get("chinese_filename") and task.get("naming_quality") == "manual"
                if task.get("rename_target") and not manual_draft:
                    validate_name(task["rename_target"], task["filename"])
                    continue
                try:
                    transfers.update(identity, naming_status="generating", naming_error="")
                    if task.get("chinese_filename") and task.get("naming_quality") in {"manual", "confirmed"}:
                        suggestion = {"chinese_filename": task["chinese_filename"],
                                      "naming_note": task.get("naming_note", "")}
                    else:
                        if translator is None:
                            translator = NameTranslator(config, state.stop_event)
                        suggestion = translator.suggest(task["filename"])
                    candidate = validate_name(suggestion["chinese_filename"], task["filename"])
                    if state.stop_event.is_set():
                        raise DownloadCancelled("上传前自动翻译已停止")
                    changed = candidate != task["filename"]
                    transfers.update(
                        identity, **{**suggestion, "rename_target": candidate if changed else "",
                                     "naming_status": "ready" if changed else "unchanged", "naming_error": "",
                                     "naming_note": suggestion["naming_note"] + (
                                         "；上传后自动应用" if changed else "；保留原文件名")},
                    )
                    logging.info("上传自动命名：%s → %s", task["filename"], candidate)
                except DownloadCancelled as exc:
                    transfers.update(identity, naming_status="failed", naming_error=str(exc))
                    raise
                except Exception as exc:
                    transfers.update(identity, naming_status="failed", naming_error=str(exc),
                                     naming_note="自动翻译未完成，本次按原文件名上传，可稍后编辑中文名称")
                    logging.warning("上传自动翻译未完成，保留原名：%s，%s", task["filename"], exc)
            # Translations may collide even when the original names are distinct.
            validate_upload_batch_names([transfers.get(identity) for identity in identities])

        def upload_one(identity: str) -> None:
            if state.stop_event.is_set():
                return
            task = transfers.get(identity)
            recovering = task["upload_status"] == "link_pending"
            try:
                def stage(value: str) -> None:
                    if value != "completed":
                        transfers.update(identity, upload_status=value)

                def progress(current: int, total: int, speed: float, eta: float | None) -> None:
                    transfers.update(identity, upload_received=max(0, int(current)), upload_size=max(0, int(total)),
                                     upload_speed=max(0, float(speed)), upload_eta=eta)

                cloud = cloud_adapter(
                    config, on_stage=stage, on_progress=progress,
                    on_remote=lambda values: transfers.update(identity, **values),
                    on_phase=lambda value: transfers.update(identity, upload_phase=value),
                )
                if recovering:
                    source = Path(transfers.upload_name(identity))
                    if not isinstance(cloud, (QuarkBrowserStorageAdapter, QuarkCLIStorageAdapter, QuarkAPIStorageAdapter)):
                        raise ValueError("请切回原夸克上传方式，核对已有文件分享链接")
                    transfers.update(identity, error="")
                    if isinstance(cloud, QuarkAPIStorageAdapter):
                        naming_options = {}
                        if task.get("remote_filename"):
                            naming_options["remote_name"] = task["remote_filename"]
                        if task.get("rename_target"):
                            naming_options["rename_to"] = task["rename_target"]
                        if task.get("rename_pending_name"):
                            naming_options["pending_name"] = task["rename_pending_name"]
                        result = cloud.share_existing(
                            source, task["upload_target"], remote_fid=task.get("upload_remote_fid", ""),
                            size=task.get("upload_size"), md5=task.get("upload_md5", ""),
                            sha1=task.get("upload_sha1", ""), upload_task_id=task.get("upload_task_id", ""),
                            **naming_options,
                        )
                    else:
                        result = cloud.share_existing(source, task["upload_target"])
                else:
                    source = transfers.local_file(identity, completed=True)
                    if source.suffix.lower() == ".zip":
                        with zipfile.ZipFile(source) as archive:
                            if archive.testzip():
                                raise ValueError("ZIP 完整性校验失败，不能上传")
                    else:
                        validate_rar(source, config.archive_test_executable_path, config.archive_test_timeout_seconds)
                    transfers.update(identity, validation="passed", error="", share_url="", upload_status="uploading",
                                     upload_provider=config.upload_provider, upload_filename=source.name,
                                     upload_local_path=str(source.resolve()), upload_target=config.cloud_upload_target(),
                                     upload_received=0, upload_size=source.stat().st_size, upload_speed=0, upload_eta=None,
                                     upload_phase="", upload_remote_fid="", upload_task_id="", upload_md5="", upload_sha1="",
                                     remote_filename="", rename_pending_name="", cloud_delete_status="",
                                     cloud_delete_error="", cloud_delete_task_id="", cloud_deleted_at="")
                    new_name = task.get("rename_target", "") if config.upload_provider == "quark_api" else ""
                    result = cloud.upload(source, config.cloud_upload_target(), **({"new_name": new_name} if new_name else {}))
                final_status = "local" if config.upload_provider == "local" else "completed"
                final_size = task.get("upload_size", 0) if recovering else source.stat().st_size
                transfers.update(identity, upload_status=final_status, share_url=result, error="",
                                 **share_clock(config),
                                 upload_received=final_size, upload_size=final_size,
                                 upload_speed=0, upload_eta=None, upload_phase="completed")
                logging.info("素材上传结束: %s (%s)", source.name, config.upload_provider)
            except Exception as exc:
                current = transfers.get(identity)
                if current.get("naming_status") == "applying":
                    transfers.update(identity, naming_status="failed", naming_error=str(exc))
                status = "link_pending" if recovering or current["upload_status"] == "link_pending" else "failed"
                transfers.update(identity, upload_status=status, error=str(exc), upload_speed=0, upload_eta=None)
                if isinstance(exc, DownloadCancelled):
                    logging.info("素材上传已停止: %s", task["filename"])
                else:
                    with state.lock:
                        state.error = "部分素材上传未完成，请查看任务错误信息"
                    logging.exception("素材上传未完成: %s", task["filename"])
                return
            if final_status == "completed":
                try:
                    drafts.sync_link(transfers.get(identity))
                    if config.qianniu_auto_create_draft:
                        completed_uploads.append(identity)
                except Exception:
                    logging.exception("文件已上传，商品交付链接同步未完成：%s", source.name)
                    with state.lock:
                        state.error = "文件已上传，但商品交付资料同步失败，请核对商品草稿"

        concurrency = config.quark_api_file_concurrency if config.upload_provider == "quark_api" else 1
        logging.info("开始批量上传：%d 个素材，同时上传数=%d", len(identities), concurrency)
        if concurrency == 1:
            for identity in identities:
                upload_one(identity)
        else:
            with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="QuarkUpload") as pool:
                list(pool.map(upload_one, identities))
        if not completed_uploads:
            return
        automatic_drafts = []
        ordered = [i for i in identities if i in completed_uploads]
        for group in products_flow.groups(ordered, config, "group"):
            try:
                matches = duplicates(drafts, group, config.qianniu_shop_name.strip())
                if any("同一素材" in match["reasons"] for match in matches):
                    logging.info("素材已有商品，保留原编辑及交付：%s", group[0]["filename"])
                    continue
                row = (drafts.create(group[0], config, group=group) if len(group) > 1
                       else drafts.create(group[0], config))
                if matches or any(t["model_part_state"] not in ("single", "separate") for t in group):
                    logging.warning("疑似重复或分包，已暂停自动推送：%s", row["title"])
                    drafts.update_status(row["id"], "attention", error="可能已有同款商品或属于分包，请人工核对后推送",
                                         manual_retry=True)
                    continue
                if len(group) > 1 and not state.stop_event.is_set():
                    products_flow.renew({"id": row["id"], "revision": row["revision"]}, config, cloud_adapter(config))
                    row = drafts.get(row["id"])
                if row["status"] == "ready" and not row.get("manual_retry"):
                    automatic_drafts.append((row["id"], row["revision"]))
            except DownloadCancelled:
                return
            except Exception:
                logging.exception("文件已上传，商品资料整理未完成：%s", group[0]["filename"])
                with state.lock:
                    state.error = "文件已上传，但商品资料整理失败，请在商品草稿中核对交付"
        if config.qianniu_auto_save_draft and automatic_drafts and not state.stop_event.is_set():
            with state.lock:
                state.action = "drafts/publish"
            for start in range(0, len(automatic_drafts), MAX_BATCH):
                if state.stop_event.is_set() or not save_product_drafts(dict(automatic_drafts[start:start + MAX_BATCH]), config):
                    break

    def resolve_pending(arguments, *, reopen):
        row = drafts.get(arguments.get("id"))
        if (type(arguments.get("revision")) is not int or arguments["revision"] != row["revision"]
                or row["status"] != "pending"):
            raise DraftConflict("草稿状态已变化，请重新读取")
        if reopen:
            if set(arguments) != {"id", "revision", "confirmed_absent"} or arguments["confirmed_absent"] is not True:
                raise ValueError("请先核对目标店铺，确认未创建商品或草稿")
            if row.get("remote_url") or row.get("saved_at") or row.get("confirmed_by"):
                raise DraftConflict("已有保存回执，请核对已保存的商品")
            drafts.update_status(row["id"], "editing" if missing_fields(row) else "ready",
                                 error="", save_target="", warehouse_candidate_id="", template_item_id="",
                                 manual_retry=True)
            return {"message": "已恢复编辑，请核对后手动推送"}
        warehouse = row.get("save_target") == "warehouse"
        field = "item_id" if warehouse else "remote_url"
        if set(arguments) != {"id", "revision", field, "confirm"} or arguments["confirm"] is not True:
            raise ValueError("请在千牛核对后确认")
        if warehouse:
            url = warehouse_edit_url(arguments["item_id"])
            drafts.check_item(row["id"], arguments["item_id"])
        else:
            url = validate_qianniu_url(arguments["remote_url"], required=True)
        drafts.update_status(row["id"], "saved", remote_url=url, saved_at=utc_now(),
                             confirmed_by="manual", error="", warehouse_candidate_id="")
        return {"message": "已记录人工核对结果"}

    def draft_preflight(arguments, config):
        validate_adapter(config)
        entries = arguments.get("entries")
        if set(arguments) - {"entries", "destination"} or not isinstance(entries, list) or not 1 <= len(entries) <= MAX_BATCH:
            raise ValueError("请选择 1 至 20 条商品草稿")
        destination = {"target": config.qianniu_save_target, "shop": config.qianniu_shop_name.strip(),
                       "url": config.qianniu_publish_url}
        if "destination" in arguments and arguments["destination"] != destination:
            raise DraftConflict("保存位置或模板已变化，请重新检查")
        items, seen = [], set()
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"id", "revision"}:
                raise ValueError("草稿参数无效")
            row = drafts.get(entry["id"])
            if row["id"] in seen:
                raise ValueError("请勿重复选择商品草稿")
            seen.add(row["id"])
            if type(entry["revision"]) is not int or entry["revision"] != row["revision"]:
                raise DraftConflict("商品资料已变化，请刷新列表")
            error, matches = "", []
            try:
                validate_publishable(row, config)
                matches = duplicates(drafts, sources(row, transfers), row["shop_name"], row["id"])
            except (ValueError, OSError) as exc:
                error = str(exc)
            items.append({**entry, "title": row["title"] or row["filename"], "error": error, "duplicates": matches,
                          "price": row["price"], "stock": row["stock"], "images": len(row["image_indices"])})
        return {"destination": destination, "items": items}

    def validate_publishable(row, config):
        if row["status"] not in {"ready", "attention", "editing"} or row.get("remote_url"):
            raise ValueError("仅可保存尚未提交千牛的商品；保存结果待确认时请先核对")
        missing = missing_fields(row, require_shop=True)
        if missing:
            raise ValueError("请补充：" + "、".join(missing))
        if row["shop_name"] != config.qianniu_shop_name.strip():
            raise ValueError("草稿所属店铺与当前发布模板不一致")
        preset = row.get("preset")
        if preset and (preset["target"] != config.qianniu_save_target or preset["url"] != config.qianniu_publish_url):
            raise ValueError(f"请在发布模板中载入并保存「{preset['name']}」的发布位置，或重新套用模板")
        if config.qianniu_save_target == "warehouse":
            validate_warehouse_title(row["title"])
            category = warehouse_categories.get((row["shop_name"], config.qianniu_publish_url))
            if category and row["category"].strip() not in {category, category.split(">>")[-1].strip()}:
                raise ValueError("商品类目与已读取的复制页不一致：" + category)
        current = delivery(row, transfers)
        if not current["url"]:
            raise ValueError(current["reason"])
        row["share_url"] = current["url"]
        return [drafts.preview(row["id"], index)[0] for index in row["image_indices"]]

    def save_product_drafts(revisions, config):
        if not 1 <= len(revisions) <= MAX_BATCH:
            raise ValueError("每批最多推送 20 件商品")
        validate_adapter(config)
        warehouse = config.qianniu_save_target == "warehouse"
        template_id = validate_publish_url(config.qianniu_publish_url) if warehouse else ""
        with QianniuDraftAdapter(config, state.stop_event) as adapter:
            for identity, revision in revisions.items():
                if state.stop_event.is_set():
                    return False
                receipt_received = False
                try:
                    with transfers.lock, drafts.lock:
                        row = drafts.get(identity)
                        if row["revision"] != revision or row["status"] in {"saving", "saved", "pending"}:
                            logging.warning("商品资料已变化，跳过本次千牛提交：%s", identity)
                            continue
                        images = validate_publishable(row, config)
                        drafts.update_status(identity, "saving", error="", save_target=config.qianniu_save_target,
                                             warehouse_candidate_id="", template_item_id=template_id)
                    if warehouse:
                        adapter.on_submission = lambda item_id, key=identity: drafts.record_submission(key, item_id)
                    result = adapter.save(row, images)
                    receipt_received = True
                    with drafts.lock:
                        if warehouse:
                            if result["confirmed_by"] != "warehouse_receipt":
                                raise ValueError("未收到仓库商品回执")
                            drafts.check_item(identity, warehouse_item_id(result["remote_url"]))
                        elif result["confirmed_by"] != "receipt":
                            raise ValueError("未收到草稿回执")
                        url = validate_qianniu_url(result["remote_url"], required=True)
                        drafts.update_status(identity, "saved", remote_url=url, warehouse_candidate_id="",
                                             confirmed_by=result["confirmed_by"], saved_at=utc_now(), error="")
                    logging.info("千牛%s保存已确认：%s", "仓库商品" if warehouse else "草稿", row["title"])
                except Exception as exc:
                    uncertain = receipt_received or isinstance(exc, QianniuSavePending)
                    with drafts.lock:
                        current = drafts.get(identity)
                        if current["status"] == "saving" or current["revision"] == revision:
                            uncertain = uncertain or bool(current.get("warehouse_candidate_id"))
                            drafts.update_status(identity, "pending" if uncertain else "attention", error=str(exc))
                    with state.lock:
                        state.error = "部分商品草稿需要处理，请查看草稿详情"
                    logging.warning("千牛商品未确认保存：%s，%s", identity, exc)
                    if isinstance(exc, (DownloadCancelled, QianniuSessionError)) or uncertain:
                        return False
        return True

    def delete_cloud_file(arguments, config):
        identity = arguments["id"]
        task = transfers.get(identity)
        products_flow.guard_delete(task, arguments)
        pending = task.get("cloud_delete_status") == "pending"
        transfers.update(identity, cloud_delete_status="deleting", cloud_delete_error="")
        try:
            cloud = cloud_adapter(config, on_remote=lambda values: transfers.update(identity, **values))
            cloud.delete_existing(
                task.get("remote_filename") or transfers.upload_name(identity), task["upload_target"],
                remote_fid=task["upload_remote_fid"], size=task["upload_size"],
                md5=task.get("upload_md5", ""), sha1=task.get("upload_sha1", ""),
                delete_task_id=task.get("cloud_delete_task_id", ""), pending=pending,
            )
            deleted_at = utc_now()
            # Multiple local records may reuse the same remote object after deduplication.
            with transfers.lock:
                for other_id, other in list(transfers.tasks.items()):
                    if (other.get("upload_provider") == "quark_api"
                            and other.get("upload_remote_fid") == task["upload_remote_fid"]
                            and other.get("upload_target") == task["upload_target"]):
                        transfers.update(other_id, upload_status="deleted", cloud_delete_status="completed",
                                         cloud_deleted_at=deleted_at, cloud_delete_error="", share_url="",
                                         upload_speed=0, upload_eta=None)
            logging.info("云端文件已删除：%s，FID=%s；本地文件保留", task["filename"], task["upload_remote_fid"])
        except Exception as exc:
            current = transfers.get(identity)
            uncertain = (isinstance(exc, QuarkDeletePending)
                         or current.get("cloud_delete_status") == "pending"
                         or pending and current.get("cloud_delete_status") != "failed")
            transfers.update(identity, cloud_delete_status="pending" if uncertain else "failed",
                             cloud_delete_error=str(exc))
            with state.lock:
                state.error = "云端删除结果待确认，请在任务详情重新确认" if uncertain else "云端删除失败，请查看任务详情"
            logging.warning("云端删除未完成：%s，%s", task["filename"], exc)

    def validated_name_entries(arguments):
        rows = arguments.get("entries")
        if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
            raise ValueError("请提交 1 到 100 条名称")
        result, seen = [], set()
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str) or row["id"] in seen:
                raise ValueError("名称记录无效或重复")
            task = transfers.get(row["id"])
            result.append((row["id"], validate_name(row.get("name"), task["filename"])))
            seen.add(row["id"])
        return result

    def naming_tasks(action, arguments, config):
        translator = NameTranslator(config, state.stop_event)
        for identity in arguments["ids"]:
            if state.stop_event.is_set():
                break
            task = transfers.get(identity)
            try:
                if action == "/api/names/generate":
                    transfers.update(identity, naming_status="generating", naming_error="")
                    suggestion = translator.suggest(task["filename"])
                    transfers.update(identity, **suggestion)
                else:
                    candidate = validate_name(task["chinese_filename"], task["filename"])
                    transfers.update(identity, rename_target=candidate, naming_status="approved", naming_error="")
                    if task["upload_status"] in {"completed", "link_pending"}:
                        transfers.update(identity, naming_status="applying")
                        cloud = cloud_adapter(config, on_remote=lambda values: transfers.update(identity, **values))
                        result = cloud.share_existing(
                            Path(task["upload_filename"]), task["upload_target"],
                            remote_fid=task.get("upload_remote_fid", ""), upload_task_id=task.get("upload_task_id", ""),
                            size=task.get("upload_size"), md5=task.get("upload_md5", ""), sha1=task.get("upload_sha1", ""),
                            remote_name=task.get("remote_filename", ""), rename_to=candidate,
                            pending_name=task.get("rename_pending_name", ""),
                        )
                        transfers.update(identity, share_url=result, upload_status="completed", error="", **share_clock(config))
                        drafts.sync_link(transfers.get(identity))
                    translator.remember(task["filename"], candidate)
                    transfers.update(identity, naming_quality="confirmed", naming_untranslated=[],
                                     naming_note="已人工确认名称")
                    logging.info("中文名称已应用：%s → %s", task["filename"], candidate)
            except Exception as exc:
                transfers.update(identity, naming_status="failed", naming_error=str(exc))
                if isinstance(exc, DownloadCancelled):
                    break
                with state.lock:
                    state.error = "部分中文名称未完成，请查看命名结果"
                logging.warning("中文命名未完成：%s，%s", task["filename"], exc)

    def worker(action: str, arguments: dict, config: PipelineConfig) -> None:
        auto_upload_candidates.clear()
        try:
            logging.info("开始任务，上传方式=%s", config.upload_provider)
            if action == "/api/drafts/renew":
                products_flow.renew(arguments, config, cloud_adapter(config))
                logging.info("已核对原文件并更新商品交付链接")
                return
            if action == "/api/drafts/publish":
                save_product_drafts({entry["id"]: entry["revision"] for entry in arguments["entries"]}, config)
                return
            if action == "/api/qianniu/products":
                def product_stage(stage):
                    with state.lock:
                        state.qianniu_products.update(stage=stage)

                with QianniuDraftAdapter(config, state.stop_event) as adapter:
                    products = read_products(adapter, arguments["page"], product_stage)
                with state.lock:
                    if state.stop_event.is_set():
                        raise DownloadCancelled("已停止读取店铺商品")
                    state.qianniu_products.update(stage="ready", expires=time.monotonic() + SHOP_CONFIRM_SECONDS,
                                                  **products)
                return
            if action in {"/api/qianniu/categories", "/api/qianniu/product-template"}:
                with QianniuDraftAdapter(config, state.stop_event) as adapter:
                    categories = adapter.read_categories()
                if action == "/api/qianniu/product-template":
                    products = state.product_snapshot()
                    if products.get("stage") != "ready" or products["task_id"] != arguments["task_id"]:
                        raise ValueError("商品列表已失效，请重新读取")
                    if len(categories) != 1:
                        raise ValueError("未识别到唯一类目，请换一个模板商品")
                with state.lock:
                    if state.stop_event.is_set():
                        raise DownloadCancelled("已停止读取淘宝类目")
                    if action == "/api/qianniu/product-template":
                        state.qianniu_categories.update(url=config.qianniu_publish_url)
                    if config.qianniu_save_target == "warehouse" and len(categories) == 1:
                        warehouse_categories[config.qianniu_shop_name.strip(), config.qianniu_publish_url] = categories[0]
                    state.qianniu_categories.update(stage="ready", items=categories)
                return
            if action == "/api/qianniu/login":
                def detected_shop(progress):
                    with state.lock:
                        state.qianniu_shop.update(progress)
                        if progress.get("stage") == "detected":
                            state.qianniu_shop["detected_at"] = time.time()

                candidates = QianniuDraftAdapter(config, state.stop_event).login(on_status=detected_shop)
                if not candidates:
                    raise ValueError("未识别到店铺，请重新登录或手动填写")
                detected_shop({"stage": "detected", "candidates": candidates, "error": ""})
                logging.info("已识别 %d 个店铺名称，等待用户确认", len(candidates))
                return
            if action == "/api/cloud-delete":
                delete_cloud_file(arguments, config)
                return
            if action in {"/api/names/generate", "/api/names/apply"}:
                naming_tasks(action, arguments, config)
                return
            if action == "/api/upload":
                upload_tasks(arguments["ids"], config)
                return
            if action == "/api/quark-api-check":
                cloud_adapter(config).check()
                return
            if action == "/api/browser-check":
                check_browser(config.quark_browser_profile, config.browser_executable_path)
                return
            if action == "/api/quark-login":
                if config.upload_provider == "quark_api":
                    def login_status(progress):
                        with state.lock:
                            state.quark_login.update(progress)

                    cookie = login_and_capture_cookie(
                        config.quark_browser_profile, config.browser_executable_path,
                        stop_event=state.stop_event, on_status=login_status)
                    with state.control_lock:
                        if state.stop_event.is_set():
                            raise DownloadCancelled("夸克登录已取消，原 Cookie 已保留")
                        write_config(config_path, {"quark_cookie": validate_cookie(cookie)})
                        transfers.use_config(PipelineConfig.from_json(config_path))
                        login_status({"stage": "completed", "message": "扫码登录成功，Cookie 已验证并保存到本机",
                                      "saved_at": utc_now()})
                    logging.info("夸克扫码登录成功，API Cookie 已保存在本机")
                    return
                from .quark_browser import login_and_inspect
                login_and_inspect(config.quark_folder_url or QUARK_LOGIN_URL, config.quark_browser_profile,
                                  config.browser_executable_path)
                logging.info("夸克登录流程结束")
                return
            if action == "/api/quark-cli-login":
                QuarkCLIStorageAdapter(
                    mode=config.quark_cli_mode,
                    executable_path=config.quark_cli_executable_path,
                    wsl_distribution=config.quark_cli_wsl_distribution,
                    node_command=config.quark_cli_node_command,
                    script_path=config.quark_cli_script_path,
                    parent_fid=config.quark_cli_parent_fid,
                    timeout_seconds=config.quark_cli_timeout_seconds,
                    share_expired_type=config.quark_cli_share_expired_type,
                    share_url_type=config.quark_cli_share_url_type,
                    stop_event=state.stop_event,
                ).login()
                logging.info("夸克 CLI 登录流程结束")
                return
            if action == "/api/quark-cli-check":
                QuarkCLIStorageAdapter(
                    mode=config.quark_cli_mode,
                    executable_path=config.quark_cli_executable_path,
                    wsl_distribution=config.quark_cli_wsl_distribution,
                    node_command=config.quark_cli_node_command,
                    script_path=config.quark_cli_script_path,
                    parent_fid=config.quark_cli_parent_fid,
                    timeout_seconds=config.quark_cli_timeout_seconds,
                    share_expired_type=config.quark_cli_share_expired_type,
                    share_url_type=config.quark_cli_share_url_type,
                    stop_event=state.stop_event,
                ).check()
                logging.info("夸克 CLI 检查流程结束")
                return
            if action == "/api/telegram-channels-scan":
                rows = api_adapter(config).list_joined_channels(
                    avatar_dir=config.output_dir / ".channel-avatars")
                if state.stop_event.is_set():
                    raise DownloadCancelled("已请求停止已加入频道扫描")
                merged = channels.merge_joined(rows)
                with state.lock:
                    state.telegram_channels = {"stage": "completed", "found": len(rows), **merged,
                                               "scanned_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                               "error": ""}
                logging.info("账号频道已保存：获取=%d，新增=%d，更新=%d，列表总数=%d",
                             len(rows), merged["added"], merged["updated"], merged["total"])
                return
            if action == "/api/channel-topics-scan":
                row = channels.get(arguments["key"])
                topics = api_adapter(config, topic_id=0).list_forum_topics(row["url"])
                if state.stop_event.is_set():
                    raise DownloadCancelled("已请求停止话题扫描")
                channels.merge_topics(row["key"], topics)
                with state.lock:
                    state.telegram_topics.update(stage="completed", found=len(topics), error="")
                logging.info("已保存超级群组话题：%s，共 %d 个", row["name"], len(topics))
                return
            if action in {"/api/channel-scan", "/api/channel-cover", "/api/channel-download"}:
                listing = catalog.snapshot(catalog_source(config),
                                           exclude_forwarded_posts=config.exclude_forwarded_posts)
                older = arguments.get("older", False)
                advance_cursor = older or not listing["oldest_scanned_id"]
                preview_dir = catalog.preview_root / listing["channel"]
                def publish(page: dict) -> None:
                    catalog.merge(catalog_source(config), page, older=advance_cursor)

                page = api_adapter(config).list_archives(
                    config.source_channel_url,
                    before_id=listing["oldest_scanned_id"] if older else 0,
                    limit=config.channel_message_limit,
                    preview_dir=preview_dir, known_covers=catalog.covers(catalog_source(config)),
                    on_page=publish if action == "/api/channel-scan" else None,
                    on_progress=state.scan_progress if action == "/api/channel-scan" else None,
                    take_request=state.take_channel_request, close_requests=state.close_channel_requests,
                    on_request_done=lambda request, result, error: media_job_result(config, request, result, error),
                    on_request_progress=lambda request, result: catalog.update_cover(
                        catalog_source(config), request["message_id"], **result),
                    media_only=action != "/api/channel-scan")
                if action == "/api/channel-scan":
                    publish(page)
                    transfers.recover_catalog_previews(catalog)
                    state.scan_progress({"stage": "completed", "found": len(page["messages"])})
                    logging.info("频道消息列表已更新，新增读取压缩包=%d", len(page["messages"]))
                else:
                    logging.info("频道媒体队列已处理完成")
                return
            if config.source_channel_url or config.source_chat:
                telegram = api_adapter(config)
                logging.info("使用 Telegram API 实际抓取")
            else:
                telegram = LocalTelegramAdapter(config.inbox_dir)
                logging.info("使用本地素材模拟抓取")
            if action in {"/api/download", "/api/retry", "/api/channel-download"}:
                if action == "/api/retry":
                    task = transfers.get(arguments["id"])
                    telegram = api_adapter(config, source_kind=task.get("source_kind", "channel"),
                                           topic_id=task.get("topic_id", 0))
                    messages = telegram.fetch_messages(task["chat"], [task["message_id"]], task["chat"], "message_ids", 1)
                elif action == "/api/channel-download":
                    ids = arguments["ids"]
                    messages = telegram.fetch_messages(config.source_chat, ids, config.source_channel_url,
                                                       "message_ids", len(ids))
                else:
                    messages = telegram.fetch_messages(config.source_chat, [], config.source_channel_url, "recent", config.recent_message_limit)
                for message in messages:
                    transfers.accept_message(message)
                    for row in transfers.snapshot()["tasks"]:
                        if (row["message_id"] == message.message_id and channel_key(row["chat"]) == channel_key(message.chat)
                                and row["download_status"] == "completed"):
                            auto_upload_candidates.add(row["id"])
                logging.info("下载任务结束，返回素材消息=%d", len(messages))
                return
            cloud = cloud_adapter(config)
            candidates = run_pipeline(config, telegram, cloud)
            logging.info("任务结束，候选数=%d", len(candidates))
            for item in candidates:
                logging.info("%s status=%s share=%s warnings=%s", item.candidate_id, item.status, item.share_url, item.warnings)
        except DownloadCancelled:
            if action == "/api/qianniu/products":
                with state.lock:
                    state.qianniu_products.update(stage="cancelled", items=[], error="已停止读取店铺商品")
            elif action in QIANNIU_LOOKUPS:
                with state.lock:
                    state.qianniu_categories.update(stage="cancelled", error="已停止" + QIANNIU_LOOKUPS[action])
            if action == "/api/quark-login" and config.upload_provider == "quark_api":
                with state.lock:
                    state.quark_login.update(stage="cancelled", message="夸克登录已取消，原 Cookie 已保留")
            if action == "/api/qianniu/login":
                with state.lock:
                    state.qianniu_shop.update(stage="cancelled", candidates=[], error="店铺识别已停止")
            if action == "/api/channel-scan":
                state.scan_progress({"stage": "cancelled"})
                logging.info("频道加载已停止，已读取的消息保留")
            elif action == "/api/telegram-channels-scan":
                with state.lock:
                    state.telegram_channels["stage"] = "cancelled"
                logging.info("已加入频道扫描已停止")
            elif action == "/api/channel-topics-scan":
                with state.lock:
                    state.telegram_topics["stage"] = "cancelled"
                logging.info("话题扫描已停止，原列表保留")
            else:
                logging.info("任务已停止")
        except Exception as exc:
            if action == "/api/qianniu/products":
                with state.lock:
                    state.qianniu_products.update(stage="failed", items=[], error=str(exc))
            elif action in QIANNIU_LOOKUPS:
                with state.lock:
                    state.qianniu_categories.update(stage="failed", error=str(exc))
            if action == "/api/quark-login" and config.upload_provider == "quark_api":
                with state.lock:
                    state.quark_login.update(stage="failed", message="夸克登录未完成，请重试；原 Cookie 已保留")
            if action == "/api/qianniu/login":
                with state.lock:
                    state.qianniu_shop.update(stage="failed", candidates=[], error=str(exc))
            if action == "/api/channel-scan":
                state.scan_progress({"stage": "failed"})
            elif action == "/api/telegram-channels-scan":
                with state.lock:
                    state.telegram_channels.update({"stage": "failed", "error": str(exc)})
            elif action == "/api/channel-topics-scan":
                with state.lock:
                    state.telegram_topics.update(stage="failed", error=str(exc))
            with state.lock:
                state.error = str(exc)
            logging.exception("任务失败")
        finally:
            try:
                with state.lock:
                    state.channel_requests_open = False
                    requested_uploads = {
                        identity for identity in auto_upload_candidates
                        if (channel_upload_modes.get(identity, False)
                            if action in {"/api/channel-scan", "/api/channel-cover", "/api/channel-download"}
                            else config.auto_upload_after_download
                            and action in {"/api/download", "/api/retry"})
                    }
                try:
                    if requested_uploads and not state.stop_event.is_set():
                        ready = []
                        bundles = {}
                        for identity in sorted(requested_uploads):
                            task = transfers.get(identity)
                            if task["download_status"] != "completed" or task["upload_status"] != "waiting":
                                continue
                            scope = source_scope(task["chat"], task.get("topic_id", 0))
                            if scope not in bundles:
                                bundles[scope] = catalog.pending_bundles(
                                    scope, exclude_forwarded_posts=config.exclude_forwarded_posts)
                            if (archive_parts(task["filename"])[1] is not None
                                    or (task.get("message_id"), task["filename"]) in bundles[scope]):
                                logging.warning("分卷素材需整组核对，跳过自动上传：%s", task["filename"])
                                continue
                            ready.append(identity)
                        if ready:
                            logging.info("下载阶段结束，开始自动上传 %d 个素材包", len(ready))
                            upload_tasks(ready, config)
                except Exception as exc:
                    with state.lock:
                        state.error = str(exc)
                    logging.exception("下载后上传未完成，已下载文件已保留")
                auto_upload_candidates.clear()
                channel_upload_modes.clear()
                with state.lock:
                    abandoned = list(state.channel_requests)
                    state.channel_requests.clear()
                    state.channel_request_keys.clear()
                    state.channel_requests_open = False
                for request in abandoned:
                    if request["kind"] == "cover":
                        catalog.update_cover(catalog_source(config), request["message_id"],
                                             full_status="cancelled" if state.stop_event.is_set() else "failed",
                                             full_error=state.error or "任务未完成，可重新加载")
                if action in {"/api/channel-scan", "/api/channel-cover", "/api/channel-download"}:
                    catalog.recover_interrupted(catalog_source(config))
                transfers.finish(state.error, stopped=state.stop_event.is_set())
            except OSError:
                logging.exception("任务状态保存失败，请检查磁盘空间或文件权限")
            finally:
                with state.lock:
                    state.running = False

    server = ThreadingHTTPServer((host, port), Handler)
    if port == 0:
        port = server.server_address[1]
        if Handler.auth is not None:
            Handler.auth.hosts.difference_update({f"{host}:0", "localhost:0"})
            Handler.auth.hosts.update({f"{host}:{port}", f"localhost:{port}"})
    if open_browser:
        webbrowser.open(f"http://{host}:{port}/")
    logging.info("界面已启动：http://%s:%s", host, port)
    try:
        if desktop is not None:
            desktop.start(server, state, is_busy=lambda: busy_reasons())
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        telegram_login.close()
        server_sync.close()
        from .tdlib_client import close_clients
        close_clients()
        from .ghelper_proxy import close_bridges
        close_bridges()
        from .telegram_proxy import close_bridges as close_telegram_bridges
        close_telegram_bridges()
        if hasattr(server, "server_close"):
            server.server_close()
