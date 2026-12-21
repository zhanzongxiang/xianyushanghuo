"""Conservative display-only model, variant and multipart archive grouping."""
from __future__ import annotations

from pathlib import Path
import re


_RATIO_RE = re.compile(
    r"(?<![A-Za-z0-9])(1\s*[-:xX×/]\s*\d{1,3})(?:\s*scale)?(?![A-Za-z0-9])", re.I,
)
_PART_RE = re.compile(r"(?:[._\-\s]*part[._\-\s]*(\d+))$", re.I)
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


def _archive_info(filename: str) -> dict:
    raw = Path(str(filename)).name
    # Only remove archive extensions. A bare title ending in .part1 is valid input.
    stem = re.sub(r"\.(?:rar|zip)$", "", raw, flags=re.I).strip()
    part = _PART_RE.search(stem)
    part_index = int(part.group(1)) if part else None
    stem = _PART_RE.sub("", stem).strip(" ._-")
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
            "model_part_index": part_index}


def model_group_info(filename: str) -> tuple[str, str, str, list[str]]:
    """Return the existing display metadata interface; never rename source files."""
    info = _archive_info(filename)
    return (info["model_group_key"], info["model_group_name"],
            info["model_variant"], info["model_variant_tags"])


def annotate_model_groups(rows: list[dict]) -> None:
    """Derive grouping within one channel/topic snapshot without changing identity."""
    groups: dict[str, list[dict]] = {}
    for index, row in enumerate(rows):
        row.update(_archive_info(str(row.get("filename", ""))))
        # Only explicitly numbered parts may form a multi-file download. A repost
        # or a standalone archive with the same stem is a separate choice.
        if row["model_part_index"] is None:
            row["model_variant_key"] += f"|file:{row.get('message_id', index)}"
        groups.setdefault(row["model_group_key"], []).append(row)
    for members in groups.values():
        variants = len({row["model_variant_key"] for row in members})
        for row in members:
            row["model_group"] = len(members) > 1
            row["model_group_total"] = variants
            row["model_group_file_total"] = len(members)
