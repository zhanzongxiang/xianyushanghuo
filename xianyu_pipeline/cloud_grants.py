"""Private grant storage shared by the cloud CLI and administrator portal."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time

from .data_protocol import DIGEST
from .models import utc_now
from .cloud_shared import PASSWORD_HASH, hash_sync_password


def load_settings(path: Path) -> dict:
    if path.stat().st_size > 512 * 1024:
        raise ValueError("Cloud configuration is too large")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or not isinstance(value.get("grants"), dict):
        raise ValueError("Invalid cloud configuration")
    shared = value.get("shared_sync")
    if "shared_sync" in value and (not isinstance(shared, dict)
            or not isinstance(shared.get("password_hash"), str)
            or not re.fullmatch(PASSWORD_HASH, shared["password_hash"])):
        raise ValueError("Invalid shared synchronization configuration")
    records = list(value["grants"].items()) + ([("0" * 64, shared)] if shared is not None else [])
    for digest, grant in records:
        if (not re.fullmatch(DIGEST, digest) or not isinstance(grant, dict)
                or not isinstance(grant.get("workspace"), str)
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", grant["workspace"])
                or type(grant.get("enabled")) is not bool):
            raise ValueError("Invalid cloud grant")
        if not isinstance(grant.get("label", ""), str) or len(grant.get("label", "")) > 128:
            raise ValueError("Invalid cloud grant label")
        for field in ("request_count", "sync_count"):
            if field in grant and (type(grant[field]) is not int or grant[field] < 0):
                raise ValueError("Invalid cloud usage counter")
        for field in ("created_at", "updated_at", "first_used_at", "last_used_at", "last_sync_at"):
            if field in grant:
                timestamp = grant[field]
                if (not isinstance(timestamp, str) or len(timestamp) > 64
                        or datetime.fromisoformat(timestamp).tzinfo is None):
                    raise ValueError("Invalid cloud grant timestamp")
    hosts = value.get("allowed_hosts", [])
    if (not isinstance(hosts, list) or any(not isinstance(host, str)
            or not re.fullmatch(r"[a-zA-Z0-9.\[\]:_-]{1,260}", host) for host in hosts)):
        raise ValueError("Invalid cloud hosts")
    return value


@contextmanager
def settings_lock(path: Path):
    with path.with_suffix(path.suffix + ".lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if not handle.seek(0, os.SEEK_END):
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


def update_settings(path: Path, mutate):
    """Serialize grant updates and publish a complete file, preserving its private mode."""
    with settings_lock(path):
        value = load_settings(path)
        result = mutate(value)
        _replace_settings(path, value)
        return result


def _replace_settings(path: Path, value: dict):
    permissions = path.stat()
    contents = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    if len(contents.encode("utf-8")) > 512 * 1024:
        raise ValueError("Cloud configuration is too large")
    temporary = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            os.chmod(temporary, stat.S_IMODE(permissions.st_mode) & 0o640)
            if hasattr(os, "chown"):
                os.chown(temporary, permissions.st_uid, permissions.st_gid)
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def issue_access(path: Path, workspace: str, label: str = "") -> str:
    return GrantStore(path).issue(workspace, label)


def revoke_access(path: Path, digest: str):
    GrantStore(path).change(digest, {"enabled": False})


def configured_path(settings_path: Path, filename: str) -> Path:
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("Invalid private file path")
    path = Path(filename)
    return path if path.is_absolute() else settings_path.parent / path


def validate_new_grant(workspace, label):
    if not isinstance(workspace, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", workspace):
        raise ValueError("工作空间只能使用1至64位字母、数字、下划线和短横线")
    if not isinstance(label, str) or len(label) > 128 or any(ord(c) < 32 for c in label):
        raise ValueError("客户备注最多128个字符，不能包含控制字符")


def public_grant(digest, grant):
    """Explicit allowlist; never return storage or credential configuration."""
    return {
        "id": digest, "workspace": grant["workspace"], "label": grant.get("label", ""),
        "enabled": grant["enabled"], "created_at": grant.get("created_at"),
        "first_used_at": grant.get("first_used_at"), "last_used_at": grant.get("last_used_at"),
        "last_sync_at": grant.get("last_sync_at"), "request_count": grant.get("request_count", 0),
        "sync_count": grant.get("sync_count", 0),
        "usage_status": "used" if grant.get("last_used_at") else "unused" if grant.get("created_at") else "unknown",
    }


class GrantStore:
    def __init__(self, settings_path: Path):
        self.settings_path = Path(settings_path).resolve()
        settings = load_settings(self.settings_path)
        self.path = (configured_path(self.settings_path, settings["grants_file"]).resolve()
                     if "grants_file" in settings else self.settings_path)
        if self.path == self.settings_path and "grants_file" in settings:
            raise ValueError("Grant storage must be separate from configuration")
        self.tracking_error = threading.Event()

    def load(self):
        # Once external storage is selected, never fall back to embedded grants:
        # a removed/revoked code must not be restored by an old configuration.
        return load_settings(self.path)["grants"]

    def authorization(self):
        return load_settings(self.path)

    def shared_status(self):
        state = self.authorization()
        shared = state.get("shared_sync")
        if shared is None:
            spaces = sorted({g["workspace"] for g in state["grants"].values()})
            return {"configured": False, "workspace": spaces[0] if len(spaces) == 1 else "default" if not spaces else "",
                    "existing_workspaces": spaces, "enabled": False}
        status = public_grant("shared", shared)
        status.pop("id")
        return {**status, "configured": True, "updated_at": shared.get("updated_at"),
                "usage_warning": self.tracking_error.is_set()}

    def configure_shared(self, *, password=None, workspace=None, enabled=None):
        if enabled is not None and type(enabled) is not bool:
            raise ValueError("启用状态必须是布尔值")
        # Hash before acquiring the storage lock; concurrent updates still reload
        # the final workspace under the lock and cannot change it after setup.
        password_hash = hash_sync_password(password) if password is not None else None
        def configure(value):
            previous = value.get("shared_sync")
            if previous is None and password_hash is None:
                raise ValueError("请先设置同步密码")
            if previous is not None:
                target = previous["workspace"]
                if workspace is not None and workspace != target:
                    raise ValueError("共享空间已绑定，修改密码不会更换业务数据空间")
            else:
                spaces = {g["workspace"] for g in value["grants"].values()}
                target = workspace if workspace is not None else next(iter(spaces)) if len(spaces) == 1 else "default" if not spaces else None
                if target is None:
                    raise ValueError("已有多个空间，请明确选择需要共享的原空间；不会自动合并数据")
            validate_new_grant(target, "")
            shared = dict(previous or {"workspace": target, "created_at": utc_now(), "enabled": True})
            if password_hash is not None:
                shared["password_hash"] = password_hash
            if enabled is not None:
                shared["enabled"] = enabled
            shared["updated_at"] = utc_now()
            value["shared_sync"] = shared
        update_settings(self.path, configure)
        return self.shared_status()

    def migrate(self):
        if self.path == self.settings_path:
            raise ValueError("请先在配置中指定独立的 grants_file")
        settings = load_settings(self.settings_path)
        contents = {key: settings[key] for key in ("grants", "shared_sync") if key in settings}
        with settings_lock(self.path):
            if self.path.exists():
                raise FileExistsError("授权文件已存在，拒绝覆盖")
            temporary = self.path.with_name(self.path.name + "." + secrets.token_hex(8) + ".tmp")
            try:
                descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    stream.write(json.dumps(contents, ensure_ascii=False, indent=2) + "\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                temporary.replace(self.path)
            finally:
                temporary.unlink(missing_ok=True)

    def issue(self, workspace, label=""):
        validate_new_grant(workspace, label)
        token = secrets.token_urlsafe(48)
        def add(value):
            if "shared_sync" in value:
                raise ValueError("已启用统一密码模式，无需再发放授权码")
            value["grants"][hashlib.sha256(token.encode()).hexdigest()] = {
                "workspace": workspace, "label": label.strip(), "enabled": True, "created_at": utc_now(),
            }
        update_settings(self.path, add)
        return token

    def change(self, digest, changes):
        if not isinstance(digest, str) or not re.fullmatch(DIGEST, digest):
            raise ValueError("授权标识无效")
        if not isinstance(changes, dict) or not changes or set(changes) - {"label", "enabled"}:
            raise ValueError("只能修改备注和启用状态；更换空间请重新发码")
        if "enabled" in changes and type(changes["enabled"]) is not bool:
            raise ValueError("启用状态必须是布尔值")
        if "label" in changes:
            validate_new_grant("validation", changes["label"])
        def change(value):
            if digest not in value["grants"]:
                raise KeyError("授权记录不存在")
            value["grants"][digest].update(changes)
            return public_grant(digest, value["grants"][digest])
        return update_settings(self.path, change)

    def delete(self, digest):
        if not isinstance(digest, str) or not re.fullmatch(DIGEST, digest):
            raise ValueError("授权标识无效")
        def remove(value):
            if digest not in value["grants"]:
                raise KeyError("授权记录不存在")
            del value["grants"][digest]
        update_settings(self.path, remove)

    def listing(self, query="", status="all"):
        if (len(query) > 128 or status not in {"all", "enabled", "disabled", "used", "unused", "unknown"}):
            raise ValueError("查询条件无效")
        grants = [public_grant(key, value) for key, value in self.load().items()]
        summary = {"total": len(grants), "enabled": sum(g["enabled"] for g in grants),
                   "used": sum(g["usage_status"] == "used" for g in grants),
                   "disabled": sum(not g["enabled"] for g in grants)}
        query = query.casefold().strip()
        rows = [g for g in grants if (not query or any(query in str(g[k]).casefold() for k in ("id", "workspace", "label")))
                and (status == "all" or status == "enabled" and g["enabled"]
                     or status == "disabled" and not g["enabled"] or g["usage_status"] == status)]
        rows.sort(key=lambda g: (g["created_at"] or "", g["id"]), reverse=True)
        return {"grants": rows, "summary": summary, "usage_warning": self.tracking_error.is_set()}

    def record_success(self, digest, *, sync=False, shared=False):
        def record(value):
            grant = value.get("shared_sync") if shared else value["grants"].get(digest)
            if grant is None or not grant["enabled"]:
                return  # A concurrent deletion/revocation must never resurrect a grant.
            if shared and hashlib.sha256(grant["password_hash"].encode()).hexdigest() != digest:
                return  # A request accepted before password rotation cannot update its replacement.
            now = utc_now()
            grant.setdefault("first_used_at", now)
            grant["last_used_at"] = now
            grant["request_count"] = grant.get("request_count", 0) + 1
            if sync:
                grant["last_sync_at"] = now
                grant["sync_count"] = grant.get("sync_count", 0) + 1
        try:
            update_settings(self.path, record)
        except (OSError, ValueError, TypeError):
            # Telemetry failure must not turn a committed business operation into an error.
            if not self.tracking_error.is_set():
                logging.getLogger(__name__).warning("Cloud grant usage could not be persisted")
            self.tracking_error.set()
