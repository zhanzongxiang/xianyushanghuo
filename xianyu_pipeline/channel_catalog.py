"""Cached channel archive metadata, separate from download tasks."""
from __future__ import annotations

import copy
from contextlib import contextmanager
import json
import logging
import os
import threading
import time
from pathlib import Path
from uuid import uuid4

from .models import utc_now
from .model_grouping import annotate_model_groups
from .workbench import channel_key, image_type, image_version
from .telegram_sources import split_scope, source_scope


MESSAGE_CACHE_LIMIT = 1000


class ChannelCatalog:
    def __init__(self, output_dir: Path):
        self.output_dir = output_dir
        self.path = output_dir / "channel-catalog.json"
        self.catalog_root = output_dir / ".channel-catalog"
        self.preview_root = output_dir / ".channel-previews"
        self.lock = threading.RLock()
        self.data = self._empty("")

    @contextmanager
    def _process_write_lock(self):
        """Serialize catalog replacements across multiple application processes."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        lock_path = self.output_dir / ".channel-catalog.write.lock"
        with lock_path.open("a+b") as handle:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                handle.write(b"\0")
                handle.flush()
                deadline = time.monotonic() + 15
                while True:
                    try:
                        handle.seek(0)
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(0.05)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _write_catalog(self, path: Path, value: dict) -> None:
        """Write JSON atomically, tolerating short Windows file-sharing conflicts."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._process_write_lock():
            temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
            try:
                with temporary.open("w", encoding="utf-8", newline="") as handle:
                    json.dump(value, handle, ensure_ascii=False, indent=2)
                    handle.flush()
                    os.fsync(handle.fileno())
                last_error = None
                for delay in (0, 0.05, 0.1, 0.2, 0.4, 0.8, 1.2, 2.0):
                    if delay:
                        time.sleep(delay)
                    try:
                        os.replace(temporary, path)
                        last_error = None
                        break
                    except PermissionError as error:
                        last_error = error
                        if getattr(error, "winerror", None) not in {5, 32} and getattr(error, "errno", None) not in {13, 16}:
                            raise
                if last_error is not None:
                    raise last_error
            finally:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    logging.warning("频道缓存临时文件清理失败: %s", temporary)

    @staticmethod
    def _empty(channel: str) -> dict:
        peer, topic_id = split_scope(channel) if channel else ("", 0)
        return {"channel": channel, "chat": peer, "topic_id": topic_id, "messages": [], "oldest_scanned_id": 0,
                "has_more": False, "scanned_at": ""}

    def _current(self, channel: str) -> dict:
        key = channel_key(channel)
        path = self._path(key)
        stored = self._read(path)
        if stored is not None and stored["channel"] == key:
            return stored
        # v42 and earlier stored the active channel in one shared file. Read it
        # as a migration source, but never let another channel reuse its rows.
        if self.path.exists():
            stored = self._read(self.path)
            if stored is not None and stored["channel"] == key:
                return stored
        return self._empty(key)

    def _path(self, key: str) -> Path:
        split_scope(key)
        return self.catalog_root / f"{key}.json"

    @staticmethod
    def _valid(stored: object) -> dict | None:
        if (not isinstance(stored, dict) or not isinstance(stored.get("channel"), str)
                or not isinstance(stored.get("messages"), list)
                or not all(isinstance(row, dict) and type(row.get("message_id")) is int
                           and row["message_id"] > 0 for row in stored["messages"])
                or type(stored.get("oldest_scanned_id")) is not int
                or type(stored.get("has_more")) is not bool):
            return None
        return stored

    def _read(self, path: Path) -> dict | None:
        try:
            return self._valid(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            if path.exists():
                logging.exception("频道消息缓存无法读取，原文件已保留: %s", path)
            return None

    def _cover(self, row: dict, *, full: bool = False) -> Path | None:
        try:
            value = row.get("full_cover_path") if full else row.get("cover_path")
            if full and not value and row.get("cover_quality") == "full":
                value = row.get("cover_path")
            for candidate in (value, row.get("full_cover_path") if not full else None):
                if not isinstance(candidate, str) or not candidate:
                    continue
                path = Path(candidate).resolve()
                if path.is_relative_to(self.preview_root.resolve()) and image_type(path):
                    return path
        except (OSError, ValueError):
            pass
        return None

    def recover_interrupted(self, channel: str | None = None) -> int:
        """Call only at startup or after the channel's media worker has stopped."""
        with self.lock:
            sources = ([self._path(channel_key(channel)), self.path] if channel else
                       [*self.catalog_root.glob("*.json"), self.path])
            recovered = 0
            for path in sources:
                current = self._read(path)
                if current is None or channel and current["channel"] != channel_key(channel):
                    continue
                changed = False
                for row in current["messages"]:
                    for entry, prefix in [(row, "cover"), (row, "full"),
                                          *((image, "full") for image in self._album(row))]:
                        if entry.get(f"{prefix}_status") not in {"pending", "loading"}:
                            continue
                        cached_cover = prefix == "cover" and self._cover(entry)
                        entry[f"{prefix}_status"] = "ready" if cached_cover else "cancelled"
                        entry[f"{prefix}_error"] = "" if cached_cover else "上次图片加载已中断，可重新加载"
                        recovered += 1
                        changed = True
                if changed:
                    self._write_catalog(path, current)
            return recovered

    @staticmethod
    def _album(row):
        images = row.get("full_images", [])
        if not isinstance(images, list):
            return []
        return [item for item in images[:5] if isinstance(item, dict)
                and type(item.get("message_id")) is int and item["message_id"] > 0]

    def album_cache(self, channel: str, message_id: int) -> list[dict]:
        with self.lock:
            row = next((row for row in self._current(channel)["messages"] if row["message_id"] == message_id), {})
            images = self._album(row)
            if not images and row.get("full_cover_message_id"):
                images = [{"message_id": row["full_cover_message_id"],
                           **{key: value for key, value in row.items() if key.startswith("full_") and key != "full_images"}}]
            return copy.deepcopy(images)

    def task_previews(self, tasks: list[dict]) -> dict[str, list[tuple[Path, int]]]:
        """Find owned cached images without guessing across ambiguous local files."""
        with self.lock:
            local = any(task.get("chat") == "local-inbox" and not task.get("message_id") for task in tasks)
            catalogs = {}
            if local:
                for path in [*self.catalog_root.glob("*.json"), self.path]:
                    current = self._read(path)
                    if current is None:
                        continue
                    try:
                        scope = channel_key(current["channel"])
                        split_scope(scope)
                    except ValueError:
                        continue
                    if path != self.path and path != self._path(scope):
                        continue
                    catalogs.setdefault(scope, current)
            for task in tasks:
                if task.get("message_id") and task.get("chat"):
                    try:
                        scope = source_scope(task["chat"], task.get("topic_id", 0))
                    except ValueError:
                        continue
                    if scope not in catalogs:
                        catalogs[scope] = self._current(scope)
            by_message, by_file = {}, {}
            for scope, current in catalogs.items():
                for row in current["messages"]:
                    by_message[scope, row["message_id"]] = row
                    if isinstance(row.get("filename"), str) and type(row.get("size")) is int and row["size"] > 0:
                        by_file.setdefault((row["filename"].casefold(), row["size"]), []).append(row)
            result = {}
            for task in tasks:
                if task.get("chat") == "local-inbox" and not task.get("message_id"):
                    matches = by_file.get((str(task.get("filename", "")).casefold(), task.get("size", 0)), [])
                    row = matches[0] if len(matches) == 1 else None
                else:
                    try:
                        scope = source_scope(task["chat"], task.get("topic_id", 0))
                    except (KeyError, ValueError):
                        continue
                    row = by_message.get((scope, task.get("message_id")))
                if not row:
                    continue
                images = []
                seen = set()
                for item in self._album(row):
                    path = self._cover(item, full=True)
                    if path and item["message_id"] not in seen:
                        images.append((path, item["message_id"]))
                        seen.add(item["message_id"])
                full = self._cover(row, full=True)
                path = full or self._cover(row)
                photo_id = (row.get("full_cover_message_id") or row.get("cover_message_id")) if full else row.get("cover_message_id")
                if path and (not images or photo_id and photo_id not in seen):
                    images.append((path, photo_id or 0))
                if images:
                    result[task["id"]] = images[:5]
            return result

    def covers(self, channel: str) -> dict[int, dict]:
        with self.lock:
            return {row["message_id"]: {key: value for key, value in row.items()
                                       if key.startswith("cover_") or key.startswith("full_")}
                    for row in self._current(channel)["messages"]
                    if isinstance(row, dict) and isinstance(row.get("message_id"), int)
                    and row.get("cover_quality") in {"full", "preview", "document_thumbnail"} and self._cover(row)}

    def snapshot(self, channel: str, *, exclude_forwarded_posts: bool = False) -> dict:
        with self.lock:
            current = self._current(channel)
            annotate_model_groups(current["messages"])
            rows = copy.deepcopy([row for row in current["messages"]
                                  if not exclude_forwarded_posts or not row.get("forwarded", False)])
            for row in rows:
                cover = self._cover(row)
                full = self._cover(row, full=True)
                row["cover_url"] = (f"/api/channel-preview/{row['message_id']}?v={image_version(cover)}&source={current['channel']}" if cover else "")
                row["full_cover_url"] = (f"/api/channel-full-preview/{row['message_id']}?v={image_version(full)}&source={current['channel']}" if full else "")
                for prefix, asset in (("cover", cover), ("full", full)):
                    if not asset and row.get(f"{prefix}_status") == "ready":
                        row[f"{prefix}_status"] = "failed"
                        row[f"{prefix}_error"] = "本地图片缓存已失效，可重新加载"
                row.pop("cover_path", None)
                row.pop("full_cover_path", None)
                if "full_images" in row:
                    images = []
                    for item in self._album(row):
                        asset = self._cover(item, full=True)
                        images.append({"message_id": item["message_id"],
                            "full_cover_url": (f"/api/channel-full-preview/{row['message_id']}?v={image_version(asset)}&source={current['channel']}&photo={item['message_id']}" if asset else ""),
                            "full_quality": item.get("full_quality", ""),
                            "full_status": "failed" if not asset and item.get("full_status") == "ready" else item.get("full_status", "pending"),
                            "full_error": "本地图片缓存已失效，可重新加载" if not asset and item.get("full_status") == "ready" else item.get("full_error", "")})
                    row["full_images"] = images
            return {**{key: value for key, value in current.items() if key != "messages"},
                    "messages": rows}

    def contains(self, channel: str, message_id: int, *, exclude_forwarded_posts: bool = False) -> bool:
        with self.lock:
            return any(isinstance(row, dict) and row.get("message_id") == message_id
                       and (not exclude_forwarded_posts or not row.get("forwarded", False))
                       for row in self._current(channel)["messages"])

    def preview(self, channel: str, message_id: int, *, exclude_forwarded_posts: bool = False,
                full: bool = False, photo_id: int = 0) -> tuple[Path, str]:
        with self.lock:
            row = next((row for row in self._current(channel)["messages"]
                        if isinstance(row, dict) and row.get("message_id") == message_id
                        and (not exclude_forwarded_posts or not row.get("forwarded", False))), None)
            if photo_id and row:
                row = next((image for image in self._album(row) if image["message_id"] == photo_id), None)
            cover = self._cover(row, full=full) if row else None
            if cover is None:
                raise ValueError("频道预览图不存在")
            return cover, image_type(cover)

    def update_cover(self, channel: str, message_id: int, **values) -> None:
        with self.lock:
            current = self._current(channel)
            row = next((row for row in current["messages"] if row["message_id"] == message_id), None)
            if row is None:
                raise ValueError("消息不在当前频道中")
            values = {key: value for key, value in values.items()
                      if key.startswith("cover_") or key.startswith("full_")}
            if values.get("full_cover_path") and not self._cover(row):
                values.update(cover_path=values["full_cover_path"], cover_status="ready",
                              cover_message_id=values.get("full_cover_message_id", 0),
                              cover_quality=values.get("full_quality", "full"))
            self.merge(channel, {"messages": [{**row, **values}],
                                "oldest_scanned_id": current["oldest_scanned_id"],
                                "has_more": current["has_more"]})

    def merge(self, channel: str, page: dict, *, older: bool = False) -> None:
        with self.lock:
            key = channel_key(channel)
            peer, topic_id = split_scope(key)
            current = self._current(key)
            existing = {row["message_id"]: row for row in current["messages"]
                        if isinstance(row, dict) and isinstance(row.get("message_id"), int)}
            for item in page["messages"]:
                row = dict(item)
                if topic_id:
                    if source_scope(row.get("chat", peer), row.get("topic_id", topic_id)) != key:
                        raise ValueError("消息不属于当前话题")
                    row.update(chat=peer, topic_id=topic_id, source_kind="forum")
                previous = existing.get(row["message_id"], {})
                for field, value in previous.items():
                    if field.startswith("full_") and field not in row:
                        row[field] = value
                if not row.get("cover_path") and previous.get("cover_path") and self._cover(previous):
                    row["cover_path"] = previous["cover_path"]
                    row["cover_message_id"] = previous.get("cover_message_id", 0)
                    row["cover_quality"] = previous.get("cover_quality", "")
                    if previous.get("cover_status") == "ready":
                        row["cover_status"] = "ready"
                existing[row["message_id"]] = row
            cursor = (page["oldest_scanned_id"] if older or not current["oldest_scanned_id"]
                      else current["oldest_scanned_id"])
            self.data = {"channel": key, "chat": peer, "topic_id": topic_id,
                         "messages": sorted(existing.values(), key=lambda row: row["message_id"], reverse=True)[:MESSAGE_CACHE_LIMIT],
                         "oldest_scanned_id": cursor,
                         "has_more": page["has_more"] if older or not current["oldest_scanned_id"] else current["has_more"],
                         "scanned_at": utc_now()}
            annotate_model_groups(self.data["messages"])
            target = self._path(key)
            self._write_catalog(target, self.data)
