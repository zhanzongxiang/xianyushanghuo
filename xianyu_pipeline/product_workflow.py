"""Workbench product operations shared by manual imports and upload completion."""
from __future__ import annotations

from .models import utc_now
from .product_delivery import (associations, binding, can_renew, delivery, duplicates, group_uploads,
                               members, product_name, share_clock, sources, versions)
from .product_drafts import DraftConflict
from .product_templates import TemplateLibrary
from .quark_api import SHARE_URL


class ProductWorkflow:
    def __init__(self, store, transfers, catalog):
        self.store, self.transfers, self.catalog = store, transfers, catalog
        self.library = TemplateLibrary(store)

    def snapshot(self, config):
        result = self.store.snapshot()
        try:
            result["templates"] = self.library.all(config)
        except (ValueError, OSError):
            result.update(templates=[], template_error="模板库读取失败，原文件已保留，请检查本机模板文件")
        result["share_days"] = config.quark_share_expire_days
        for row in result["drafts"]:
            row["delivery"] = delivery(row, self.transfers)
            row["share_url"] = row["delivery"]["url"]
            row["versions"] = [{"filename": m["filename"], "variant": versions([m]),
                                "message_id": m.get("message_id", 0)} for m in members(row)]
            row.pop("members", None)
        return result

    def guard_delete(self, task, args):
        if task.get("cloud_delete_status") == "pending" and task.get("cloud_delete_task_id"):
            return  # Receipt lookup only.
        linked = associations(self.store, task)
        if any(r["protected"] for r in linked):
            raise DraftConflict("文件关联已保存或结果待确认的商品，不能删除：" +
                                "、".join(r["title"] for r in linked if r["protected"]))
        if linked and args.get("associations") != linked:
            raise DraftConflict("文件关联商品草稿，请重新核对后确认删除")

    def groups(self, ids, config, mode):
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 100 or any(not isinstance(i, str) for i in ids)
                or len(set(ids)) != len(ids) or mode not in ("separate", "group")):
            raise ValueError("请选择 1 至 100 个不重复的素材")
        tasks = [self.transfers.get(i) for i in ids]
        groups = group_uploads(tasks, self.catalog, config)
        return groups if mode == "group" else [[t] for t in tasks]

    def review(self, args, config):
        if set(args) != {"ids", "mode"}:
            raise ValueError("素材预览参数无效")
        groups = self.groups(args["ids"], config, args["mode"])
        items = []
        for group in groups:
            matches = duplicates(self.store, group, config.qianniu_shop_name.strip())
            items.append(dict(ids=[t["id"] for t in group], title=product_name(group), versions=versions(group),
                              files=[t["filename"] for t in group], duplicates=matches,
                              review=any(t["model_part_state"] not in ("single", "separate") for t in group),
                              recommended=self.library.recommend(config, group)))
        return {"items": items}

    def create(self, args, config):
        if set(args) - {"ids", "mode", "template", "choices", "shop"}:
            raise ValueError("素材添加参数无效")
        groups = self.groups(args.get("ids"), config, args.get("mode", "separate"))
        if "choices" in args:
            choices = args["choices"]
            if (not isinstance(choices, list) or len(choices) != len(groups) or "template" in args
                    or args.get("shop") != config.qianniu_shop_name.strip()):
                raise DraftConflict("店铺或分组已变化，请重新核对")
        else:
            choices = [{"ids": [t["id"] for t in group], "template": args.get("template", "")} for group in groups]
        planned = []
        for group, choice in zip(groups, choices):
            if not isinstance(choice, dict) or choice.get("ids") != [t["id"] for t in group]:
                raise DraftConflict("素材分组已变化，请重新核对")
            if choice.get("skip") is True:
                continue
            selected, preset = self.library.selected(config, choice.get("template", ""))
            if "choices" in args and preset and choice.get("revision") != preset["revision"]:
                raise DraftConflict("模板已变化，请重新核对")
            planned.append((group, selected, preset))
        if not planned:
            raise ValueError("请勾选要整理的商品")
        rows = [self.store.create(group[0], selected, group=group, template=preset)
                for group, selected, preset in planned]
        pending = sum(len(members(row)) > 1 and not row.get("share_url") for row in rows)
        message = f"已整理 {len(rows)} 件商品，保留已有编辑" + (f"；{pending} 件需生成统一链接" if pending else "")
        return {"ids": [row["id"] for row in rows], "message": message}

    def renewal(self, args, config):
        if set(args) - {"id", "revision", "append"} or type(args.get("revision")) is not int:
            raise ValueError("交付更新参数无效")
        row = self.store.get(args.get("id"))
        if row["revision"] != args["revision"] or row["status"] in {"saving", "pending"}:
            raise DraftConflict("商品状态已变化或待核对，请刷新后再操作")
        tasks = sources(row, self.transfers)
        if "append" in args:
            if not isinstance(args["append"], list) or not args["append"]:
                raise ValueError("请选择要追加的版本")
            ids = [t["id"] for t in tasks] + args["append"]
            groups = self.groups(ids, config, "group")
            if len(groups) != 1 or row["shop_name"] != config.qianniu_shop_name.strip():
                raise ValueError("只可追加当前店铺、同一频道和话题下可核实的不同版本")
            tasks = groups[0]
        if config.upload_provider != "quark_api" or not all(map(can_renew, tasks)):
            raise ValueError("请使用夸克 API，并核对原上传目录、文件 ID 和大小")
        return row, tasks

    def renew(self, args, config, adapter):
        row, tasks = self.renewal(args, config)
        url = adapter.share_verified(tasks, row["title"] or product_name(tasks))
        if not isinstance(url, str) or not SHARE_URL.fullmatch(url):
            raise ValueError("未取得有效的夸克分享链接")
        with self.transfers.lock, self.store.lock:
            current = self.store.get(row["id"])
            if current["revision"] != row["revision"] or any(
                    self.transfers.get(t["id"]).get("updated_at") != t["updated_at"] for t in tasks):
                raise DraftConflict("商品或来源已变化，请重新核对分享")
            if len(tasks) == 1:
                self.transfers.update(tasks[0]["id"], share_url=url, **share_clock(config))
                self.store.sync_link(self.transfers.get(tasks[0]["id"]))
            else:
                current.update(members=[binding(t) for t in tasks], share_url=url, updated_at=utc_now(),
                               revision=current["revision"] + 1, **share_clock(config))
                self.store.commit({row["id"]: current})
