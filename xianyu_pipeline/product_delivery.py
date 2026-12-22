"""Bind product deliveries to original uploads, never to editable display names."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from .model_grouping import annotate_model_groups, model_group_info
from .models import utc_now
from .quark_api import FID, SHARE_URL
from .telegram_sources import channel_key, source_scope

MAX_BATCH = 20


def share_clock(config):
    days = config.quark_share_expire_days if config.upload_provider in {"quark_api", "quark_browser"} else None
    return {"share_created_at": utc_now(), "share_expire_days": days}


def members(row):
    return row.get("members") or [row]  # Historical single-file draft.


def binding(task):
    return dict(task_id=task["id"], **{key: task.get(key, "") for key in (
        "filename", "chat", "topic_id", "message_id", "upload_provider", "upload_remote_fid",
        "upload_target", "upload_size", "upload_md5", "upload_sha1")})


def same_upload(member, task):
    return (task["filename"] == member["filename"]
            and task.get("upload_remote_fid", "") == member.get("upload_remote_fid", "")
            and all(not member.get(k) or member[k] == task.get(k)
                    for k in ("upload_provider", "upload_target", "upload_size", "upload_md5", "upload_sha1")))


def can_renew(task):
    fid, folder = task.get("upload_remote_fid", ""), task.get("upload_target", "")
    return bool(task.get("upload_provider") == "quark_api" and FID.fullmatch(fid or "") and fid != "0"
                and FID.fullmatch(folder or "") and fid != folder and type(task.get("upload_size")) is int
                and task["upload_size"] > 0 and (task.get("remote_filename") or task.get("upload_filename")))


def require_source(task):
    if (task.get("remote_device") or task.get("record_removed_at") or task.get("upload_status") != "completed"
            or task.get("upload_provider") not in {"quark_api", "quark_browser", "quark_cli"}
            or task.get("cloud_delete_status") in {"deleting", "pending", "completed"}
            or not SHARE_URL.fullmatch(task.get("share_url") or "")):
        raise ValueError("关联素材未完成上传、已删除或分享待核对")


def sources(row, transfers):
    tasks = []
    for member in members(row):
        task = transfers.get(member["task_id"])
        require_source(task)
        if not same_upload(member, task):
            raise ValueError("原上传文件或目录已变化，不能沿用交付链接")
        tasks.append(task)
    return tasks


def delivery(row, transfers):
    """Derive the current link for every read, including old drafts and exports."""
    result = dict(state="unknown", reason="有效期待核对", expires_at="", url="", renewable=False, text="")
    if row.get("remote_device"):
        return {**result, "reason": "请在原设备核对交付"}
    try:
        tasks = sources(row, transfers)
    except ValueError as exc:
        return {**result, "state": "invalid", "reason": str(exc)}
    result["renewable"] = all(map(can_renew, tasks))
    share = tasks[0] if len(tasks) == 1 else row
    url = share.get("share_url", "")
    if not SHARE_URL.fullmatch(url):
        return {**result, "reason": "请生成包含全部版本的统一链接"}
    try:
        start = datetime.fromisoformat(share["share_created_at"])
        days = share["share_expire_days"]
        now = datetime.now(timezone.utc)
        if start <= now and type(days) is int and days in (0, 1, 7, 30):
            if days == 0:
                result.update(state="normal", reason="长期有效")
            else:
                end = start + timedelta(days=days)
                result.update(expires_at=end.isoformat())
                if end <= now:
                    return {**result, "state": "expired", "reason": "分享已到期"}
                if end - now <= timedelta(days=3):
                    result.update(state="expiring", reason="3 天内到期")
                else:
                    result.update(state="normal", reason="有效期内")
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    filenames = [task.get("remote_filename") or task["filename"] for task in tasks]
    result.update(url=url, text="\n".join([row["title"], *filenames, url]))
    return result


def _distinct_versions(group):
    for key in ("model_variant", "upload_remote_fid", "upload_md5", "upload_sha1"):
        values = [t[key] for t in group if t.get(key)]
        if len(values) != len(set(values)):
            return False
    return True


def group_uploads(tasks, catalog, config):
    """Only distinct, standalone versions in one channel/topic may be combined."""
    scoped, groups = defaultdict(list), defaultdict(list)
    for task in tasks:
        require_source(task)
        try:
            scope = source_scope(task.get("chat", ""), task.get("topic_id", 0))
        except ValueError:
            scope = ""
        scoped[scope].append(task)
    for scope, files in scoped.items():
        index = catalog.model_index(scope, exclude_forwarded_posts=config.exclude_forwarded_posts) if scope else {}
        annotate_model_groups(files)
        for task in files:
            info = index.get((task.get("message_id"), task["filename"]), task)
            task["model_part_state"] = info["model_part_state"]
            if (info["model_part_state"] != "single" or not scope or not can_renew(task)
                    or not task.get("message_id") or task["model_group_name"] == "未命名模型"):
                groups["task", task["id"]].append(task)
            else:
                groups["model", scope, task["model_group_key"]].append(task)
    result = []
    for group in groups.values():
        if not _distinct_versions(group):
            result.extend([[t] for t in group])
        else:
            result.append(group)
    return result


@lru_cache(maxsize=8192)
def _model(filename):
    return model_group_info(filename)[:3]


def versions(tasks):
    return "、".join(_model(task["filename"])[2] for task in tasks)


def product_format(tasks, default):
    if len(tasks) == 1:
        return default
    formats = []
    for task in tasks:
        tags = model_group_info(task["filename"])[3]
        found = next((tag for tag in tags if tag in {"STL", "OBJ", "3MF"}), "")
        if not found:
            return default
        if found not in formats:
            formats.append(found)
    return "、".join(formats)


def product_name(tasks):
    first = tasks[0]
    if len(tasks) > 1:
        return _model(first["filename"])[1]
    return Path(first.get("remote_filename") or first.get("rename_target") or first["filename"]).stem


def associations(store, task):
    fid = task.get("upload_remote_fid")
    result = []
    with store.lock:
        for row in [*store.rows.values(), *store.remote_drafts]:
            if any(m["task_id"] == task["id"] or (fid and m.get("upload_remote_fid") == fid) for m in members(row)):
                result.append(dict(id=row["id"], revision=row["revision"], title=row["title"] or row["filename"],
                                   shop=row["shop_name"], status=row["status"], item_id=store.saved_item_id(row),
                                   protected=row["status"] in {"saved", "saving", "pending"} or bool(row.get("remote_url"))))
    return result


def duplicates(store, tasks, shop, exclude=""):
    matches = []
    with store.lock:
        for row in [*store.rows.values(), *store.remote_drafts]:
            if row["id"] == exclude or row["shop_name"] != shop:
                continue
            evidence = set()
            for m in members(row):
                for task in tasks:
                    if m["task_id"] == task["id"]:
                        evidence.add("同一素材")
                    if (task.get("message_id") and m.get("message_id") == task["message_id"]
                            and channel_key(m.get("chat")) == channel_key(task.get("chat"))):
                        evidence.add("来源消息相同")
                    if task.get("upload_remote_fid") and m.get("upload_remote_fid") == task["upload_remote_fid"]:
                        evidence.add("夸克文件相同")
                    if any(task.get(k) and task[k] == m.get(k) for k in ("upload_md5", "upload_sha1")):
                        evidence.add("文件哈希相同")
                    model, _, version = _model(m["filename"])
                    key, _, variant = _model(task["filename"])
                    if model == key:
                        evidence.add("模型和版本相同" if variant == version else "同模型其他版本")
            if evidence:
                matches.append(dict(id=row["id"], title=row["title"], revision=row["revision"],
                                    status=row["status"], item_id=store.saved_item_id(row), reasons=sorted(evidence),
                                    remote=bool(row.get("remote_device"))))
    return matches
