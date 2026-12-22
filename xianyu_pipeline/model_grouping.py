"""Classify cached archive messages without changing file or task identities."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re


_RATIO_RE = re.compile(
    r"(?<![A-Za-z0-9])(1\s*[-:xX×/]\s*\d{1,3})(?:\s*scale)?(?![A-Za-z0-9])", re.I,
)
PART_TOKEN = (r"(?:part[._\s-]*[0-9]+(?:[._\s-]*of[._\s-]*[0-9]+)?"
              r"|第\s*[0-9]+\s*卷|分卷[._\s-]*[0-9]+)")
_PART_RE = re.compile(PART_TOKEN + r"$", re.I)
_HINT_RE = re.compile(r"(?<![a-z0-9])(?:pt|vol|part|pack)[._\s-]*([0-9]{1,3})(?![a-z0-9])", re.I)
_TRAILING_NUMBER_RE = re.compile(r"[._\s-]([0-9]{1,2})$")
_LARGE_PART = 1000 * 1024 * 1024
_SUPPORT_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:un[\s._-]*supported|no[\s._-]+supports?|"
    r"pre[\s._-]*supported|supported[\s._-]+pre|supported|pre)(?![A-Za-z0-9])", re.I,
)
_FORMAT_SUFFIX_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:(merge(?:d)?)[\s._-]+)?(stl|obj|3mf)[\s)\]]*$", re.I,
)


def _clean_display_name(value: str) -> str:
    return re.sub(r"[_\s]+", " ", value).strip(" ._-")


def _key(value: str) -> str:
    return re.sub(r"[^\w]+", " ", value.casefold(), flags=re.UNICODE).strip()


def archive_parts(filename: str) -> tuple[str, int | None, int | None]:
    """Read only the outermost suffix. A title may itself contain 'Part 2 of 3'."""
    stem = re.sub(r"\.(?:rar|zip)$", "", Path(filename).name, flags=re.I).strip()
    match = _PART_RE.search(stem)
    if not match:
        return stem.strip(" ._-"), None, None
    numbers = re.findall("[0-9]+", match[0])
    # Malformed or unbounded ordinals are never used to allocate a range.
    index, *total = [int(n) if len(n) <= 4 else 0 for n in numbers]
    return stem[:match.start()].strip(" ._-"), index, total[0] if total else None


def _archive_info(filename: str) -> dict:
    raw = Path(str(filename)).name
    stem, part_index, total = archive_parts(raw)
    tags: list[str] = []

    def ratio_replacement(match: re.Match[str]) -> str:
        ratio = re.sub(r"\s+", "", match.group(1))
        tags.append(re.sub(r"[-xX×/]", ":", ratio))
        return " "

    name = _RATIO_RE.sub(ratio_replacement, stem)
    supports = _SUPPORT_RE.findall(name)
    if supports:
        markers = {"无支撑" if re.match(r"^(?:un|no)", marker, re.I) else "预支撑"
                   for marker in supports}
        # Conflicting labels stay in the model name rather than guessing.
        if len(markers) == 1:
            tags.extend(markers)
            name = _SUPPORT_RE.sub(" ", name)
    # Formats describe the download variant only when they end the title. Keep
    # studio names and words such as "Merge Dragon" inside the actual model name.
    format_suffix = _FORMAT_SUFFIX_RE.search(name)
    if format_suffix:
        tags.append(format_suffix.group(2).upper())
        if format_suffix.group(1):
            tags.append("合并版")
        name = name[:format_suffix.start()].rstrip(" ._-([")
    display = _clean_display_name(name) or _clean_display_name(stem) or "未命名模型"
    tags = sorted(set(tags))
    extension = Path(raw).suffix.lower() if re.search(r"\.(rar|zip)$", raw, re.I) else ""
    return {"model_group_key": _key(display) or display, "model_group_name": display,
            "model_variant": " · ".join(tags) if tags else "标准版",
            "model_variant_tags": tags,
            "model_variant_key": f"{stem.casefold()}|{extension}",
            "model_part_index": part_index, "model_part_total": total,
            "series_name": stem}


def model_group_info(filename: str) -> tuple[str, str, str, list[str]]:
    """Return the existing display metadata interface; never rename source files."""
    info = _archive_info(filename)
    return (info["model_group_key"], info["model_group_name"],
            info["model_variant"], info["model_variant_tags"])


def _near(left: dict, right: dict, gap: int, seconds: int) -> bool:
    if right.get("message_id", 0) - left.get("message_id", 0) > gap:
        return False
    try:
        elapsed = datetime.fromisoformat(right["date"]) - datetime.fromisoformat(left["date"])
    except (KeyError, ValueError, TypeError):
        return True  # Legacy caches may only have the message IDs.
    return abs(elapsed.total_seconds()) <= seconds


def _batches(rows: list[dict], gap: int, seconds: int) -> list[list[dict]]:
    batches: list[list[dict]] = []
    for row in sorted(rows, key=lambda item: item.get("message_id", 0)):
        if not batches or not _near(batches[-1][-1], row, gap, seconds):
            batches.append([])
        batches[-1].append(row)
    return batches


def _review(files: list[dict], reason: str, reviews: dict) -> None:
    # Bind a decision to exactly the files shown, including their original names.
    identity = [(r["message_id"], r["filename"], r.get("size")) for r in files]
    key = hashlib.sha256(json.dumps([reason, identity]).encode()).hexdigest()
    decision = reviews.get(key)
    if decision not in ("separate", "together"):
        decision = None
    for row in files:
        row.update(model_review_key=key, model_review_reason=reason)
        if decision == "separate" or (not decision and reason != "numbered"):
            row.update(model_part_state="separate" if decision else "candidate",
                       model_group_key=f"file:{row['message_id']}",
                       model_variant_key=f"file:{row['message_id']}")
        elif decision == "together" and reason != "numbered":
            row.update(model_part_state="confirmed", model_group_key=f"bundle:{key}",
                       model_variant_key=f"bundle:{key}", model_group_name=files[0]["model_group_name"])


def _numbered_parts(files: list[dict], reviews: dict) -> None:
    batches = _batches(files, 12, 6 * 3600)
    for batch in batches:
        indices = {r["model_part_index"] for r in batch}
        totals = {r["model_part_total"] for r in batch if r["model_part_total"] is not None}
        total = next(iter(totals)) if len(totals) == 1 else None
        last = max(indices)
        missing = []
        if (len(indices) != len(batch) or 0 in indices or len(totals) > 1
                or total is not None and total < last or not batch[0]["series_name"]):
            status = "conflict"
        elif len(indices) < (total or last):
            status = "missing"
            for n in range(1, (total or last) + 1):
                if n not in indices:
                    missing.append(n)
                    if len(missing) == 8:
                        break
        elif total:
            status = "numbered"
        elif (len(batch) > 1 and type(batch[0].get("size")) is int and batch[0]["size"] >= _LARGE_PART
              and all(r.get("size") == batch[0]["size"] for r in batch)):
            status = "check_tail"
        else:
            status = "first_only" if last == 1 else "unknown"
        for position, row in enumerate(batch):
            row.update(model_part_state=status, model_part_total=total, model_part_missing=missing)
            if len(batches) > 1:
                row["model_batch"] = batch[0]["message_id"]
                row["model_variant_key"] += f"|batch:{row['model_batch']}"
            if status == "conflict":
                row["model_variant_key"] += f"|file:{row.get('message_id', position)}"
        if status != "conflict" and len(batch) > 1 and all(r.get("message_id") for r in batch):
            _review(batch, "numbered", reviews)


def _hint(stem: str) -> tuple[str, int] | None:
    match = _HINT_RE.search(stem)
    if not match:
        match = _TRAILING_NUMBER_RE.search(stem)
        if not match or _RATIO_RE.search(stem) or re.search(r"(?:\bv|version|ver)[._\s-]*$", stem[:match.start()], re.I):
            return None
    if not stem[:match.start()].strip(" ._-") or not int(match[1]):
        return None
    return (stem[:match.start(1)] + "#" + stem[match.end(1):]).casefold(), int(match[1])


def _possible_bundles(standalone: dict[str, list[dict]], reviews: dict) -> None:
    hints = defaultdict(list)
    for files in standalone.values():
        # Some posts use *identical* filenames for every volume. Even the size
        # pattern is only a hint, never a source for invented volume numbers.
        if len(files) > 1:
            for batch in _batches(files, 1, 120):
                if len(batch) < 2:
                    continue
                sizes = [r.get("size") for r in batch]
                if not all(type(n) is int and n > 0 for n in sizes):
                    continue
                if (sizes[0] >= _LARGE_PART and sizes[0] % 1048576 == 0
                        and all(n == sizes[0] for n in sizes[:-1]) and sizes[-1] <= sizes[0]):
                    _review(batch, "same_size" if sizes[-1] == sizes[0] else "smaller_tail", reviews)
        for row in files:
            if not row["model_review_key"] and (hint := _hint(row["series_name"])):
                hints[hint[0], Path(row["filename"]).suffix.lower()].append(row)
    for files in hints.values():
        if len(files) < 2:
            continue
        for batch in _batches(files, 6, 1800):
            indices = {_hint(r["series_name"])[1] for r in batch}
            if len(batch) >= 2 and len(indices) == len(batch) and 1 in indices and max(indices) == len(batch):
                _review(batch, "sequence", reviews)


def annotate_model_groups(rows: list[dict], reviews: dict | None = None) -> None:
    """Derive grouping within one channel/topic snapshot without changing identity."""
    reviews = reviews if isinstance(reviews, dict) else {}
    parts, standalone = defaultdict(list), defaultdict(list)
    for index, row in enumerate(rows):
        filename = row.get("filename")
        row.update(_archive_info(filename if isinstance(filename, str) else ""))
        row.update(model_part_state="single", model_part_missing=[], model_batch=None,
                   model_review_key="", model_review_reason="")
        if row["model_part_index"] is None:
            if row.get("message_id") and isinstance(filename, str) and filename:
                standalone[filename.casefold()].append(row)
            row["model_variant_key"] += f"|file:{row.get('message_id', index)}"
        else:
            parts[row["model_variant_key"]].append(row)
    for files in parts.values():
        _numbered_parts(files, reviews)
    _possible_bundles(standalone, reviews)
    groups = defaultdict(list)
    counts = Counter(row["model_variant_key"] for row in rows)
    for row in rows:
        key = row["model_variant_key"]
        series = row["model_part_index"] is not None and row["model_part_state"] != "separate"
        row.update(series=series, series_index=row["model_part_index"] if series else None,
                   series_key=key, series_total=counts[key] if series else 1)
        groups[row["model_group_key"]].append(row)
    for members in groups.values():
        variants = len({row["model_variant_key"] for row in members})
        for row in members:
            row["model_group"] = len(members) > 1
            row["model_group_total"] = variants
            row["model_group_file_total"] = len(members)
