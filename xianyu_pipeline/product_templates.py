"""Local named publishing templates and revision-checked editorial previews."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from .product_delivery import members
from .product_drafts import DraftConflict

DEFAULT_FIELDS = ("price", "stock", "category", "format", "variant", "description")
TEMPLATE_KEYS = {"qianniu_default_" + k for k in DEFAULT_FIELDS} | {"qianniu_publish_url", "qianniu_save_target"}


class TemplateLibrary:
    def __init__(self, store):
        self.path = store.root / "templates.json"
        self.lock = store.lock

    def all(self, config):
        with self.lock:
            return [p for p in self._read() if p["shop"] == config.qianniu_shop_name.strip()]

    def _read(self):
        items = json.loads(self.path.read_text("utf-8")) if self.path.exists() else []
        if not isinstance(items, list) or not all(isinstance(p, dict) and isinstance(p.get("values"), dict)
                                                and set(p["values"]) == TEMPLATE_KEYS and "shop" in p for p in items):
            raise ValueError("模板库格式无效，原文件已保留")
        return items

    def save(self, args, config):
        with self.lock:
            items = self._read()
            shop = config.qianniu_shop_name.strip()
            if not shop or args.get("shop") != shop:
                raise ValueError("请先保存当前店铺，再管理该店铺的模板")
            key = args.get("id")
            original = next((p for p in items if p["id"] == key and p["shop"] == shop), None)
            if key != "" and (not original or args.get("revision") != original["revision"]):
                raise DraftConflict("模板已变化，请重新打开模板库")
            if original:
                items.remove(original)
            if args.get("delete") is True:
                if not original or set(args) != {"id", "revision", "shop", "delete"}:
                    raise ValueError("请选择已有模板")
            else:
                fields = {"name", "prefix", "suffix", "channel", "format", "keyword"}
                if set(args) != fields | {"id", "revision", "shop", "values"} or any(
                        not isinstance(args[k], str) or len(args[k]) > 100 or "\x00" in args[k] for k in fields):
                    raise ValueError("请检查模板资料，每个规则最多 100 个字符")
                name = args["name"].strip()
                if not name or any(p["shop"] == shop and p["name"] == name for p in items):
                    raise ValueError("请填写不重复的模板名")
                values = args["values"]
                if (not isinstance(values, dict) or set(values) != TEMPLATE_KEYS or len(items) >= 100
                        or type(args["revision"]) is not int):
                    raise ValueError("模板内容无效或已达到 100 套上限")
                saved = replace(config, **values)
                if saved.qianniu_save_target == "warehouse" and saved.qianniu_publish_url:
                    from .qianniu_warehouse import validate_publish_url
                    validate_publish_url(saved.qianniu_publish_url)
                key = key or uuid4().hex
                items.append({**args, "id": key, "name": name, "revision": original["revision"] + 1 if original else 1,
                              "values": {k: getattr(saved, k) for k in TEMPLATE_KEYS},
                              "destination": {"name": name, "target": saved.qianniu_save_target,
                                              "url": saved.qianniu_publish_url}})
            temp = self.path.with_name("templates-" + uuid4().hex + ".tmp")
            try:
                temp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
                temp.replace(self.path)
            finally:
                temp.unlink(missing_ok=True)
            return {"id": key, "message": "模板已删除" if args.get("delete") else "已保存至模板库"}

    def selected(self, config, key):
        if key == "":
            return config, None
        for preset in self.all(config):
            if preset["id"] == key and set(preset["values"]) == TEMPLATE_KEYS:
                return replace(config, **preset["values"]), preset
        raise ValueError("所选模板不存在或不属于当前店铺")

    def recommend(self, config, tasks):
        channels = " ".join(t.get("chat", "") for t in tasks).casefold()
        names = " ".join(t["filename"] for t in tasks).casefold()
        scores = []
        for p in self.all(config):
            rules = [(p[k].strip().casefold(), text) for k, text in (
                ("channel", channels), ("format", names), ("keyword", names)) if p[k].strip()]
            if rules and all(word in text for word, text in rules):
                scores.append((len(rules), p["id"]))
        return max(scores)[1] if scores else ""


def bulk_edit(store, library, transfers, config, args):
    entries = args.get("entries")
    values = args.get("values")
    if (set(args) - {"entries", "values", "template", "fill", "prefix", "suffix", "rebuild", "preview"}
            or not isinstance(entries, list) or not 1 <= len(entries) <= 100 or not isinstance(values, dict)
            or set(values) - set(DEFAULT_FIELDS) or type(args.get("fill")) is not bool
            or type(args.get("rebuild", False)) is not bool
            or any(not isinstance(args.get(k, ""), str) or len(args.get(k, "")) > 100 for k in ("prefix", "suffix"))):
        raise ValueError("批量编辑参数无效，请选择 1 至 100 件商品")
    template_id = args.get("template", "")
    with transfers.lock, store.lock:
        template, preset = library.selected(config, "" if template_id == "default" else template_id)
        edits, report = {}, []
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"id", "revision"}:
                raise ValueError("请选择要编辑的商品")
            original = store.get(entry["id"])
            key = original["id"]
            if key in edits:
                raise ValueError("请勿重复选择商品")
            edits[key] = original
            if template_id and original["shop_name"] != config.qianniu_shop_name.strip():
                raise ValueError("套用模板时请选择当前店铺的商品")
            data = {k: getattr(template, "qianniu_default_" + k) for k in DEFAULT_FIELDS} if template_id else {}
            data.update(values)
            title = original["title"]
            if args.get("rebuild"):
                task = transfers.get(original["task_id"])
                name = task.get("chinese_filename") or task.get("remote_filename") or task.get("rename_target")
                if not name:
                    raise ValueError("尚无中文名：" + original["filename"])
                title = Path(name).stem
            prefix = args.get("prefix") or (preset["prefix"] if preset else "")
            suffix = args.get("suffix") or (preset["suffix"] if preset else "")
            if prefix or suffix or args.get("rebuild"):
                data["title"] = ("" if title.startswith(prefix) else prefix) + title + ("" if title.endswith(suffix) else suffix)
            data = {k: v for k, v in data.items() if v != "" and (not args["fill"] or not original.get(k))}
            if "description" in data and isinstance(data["description"], str):
                data["description"] = data["description"].replace("{title}", data.get("title", original["title"])).replace(
                    "{filename}", "\n".join(m["filename"] for m in members(original))).replace(
                    "{format}", str(data.get("format", original["format"])))
            row = store.edited(key, entry["revision"], data)
            if template_id and (not args["fill"] or not original.get("preset")):
                row["preset"] = preset["destination"] if preset else None
            changes = {k: [original.get(k), row.get(k)] for k in [*data, "preset"] if row.get(k) != original.get(k)}
            if changes:
                edits[key] = row
            report.append(dict(id=key, revision=original["revision"], title=original["title"], changes=changes))
        token = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()
        if "preview" in args:
            if args["preview"] != token:
                raise DraftConflict("商品或模板内容已变化，请重新预览")
            updates = {r["id"]: edits[r["id"]] for r in report if r["changes"]}
            if updates:
                store.commit(updates)
            return {"message": f"已更新 {len(updates)} 件商品"}
        return {"items": report, "preview": token}
