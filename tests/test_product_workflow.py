from datetime import datetime, timedelta, timezone
import io
import zipfile

import pytest

from test_product_drafts import imported, TEMPLATE, WAREHOUSE
from test_workbench_actions import app, api_settings, delete_request
from xianyu_pipeline import web_ui
from xianyu_pipeline.product_templates import TEMPLATE_KEYS


def rows(app):
    return app.get("/api/drafts")[1]["drafts"]


def entry(row):
    return {"id": row["id"], "revision": row["revision"]}


def export_text(app, row):
    handler = app.handler.__new__(app.handler)
    handler.path = "/api/product-drafts/" + row["id"] + "/export"
    handler.headers = {"Host": "127.0.0.1:18765"}
    handler.wfile = io.BytesIO()
    handler.send_response = handler.send_header = handler.end_headers = lambda *args: None
    handler.do_GET()
    with zipfile.ZipFile(handler.wfile) as package:
        return package.read("delivery.txt").decode()


def test_copy_export_and_publish_resolve_current_link_without_rebinding_replaced_file(app):
    identity, row = imported(app, upload_remote_fid="first")
    assert row["delivery"]["state"] == "unknown"
    url = "https://pan.quark.cn/s/New"
    app.store.update(identity, share_url=url)
    text = export_text(app, row)
    assert url in text and row["share_url"] not in text
    assert app.post("/api/drafts/delivery", entry(row))[1]["text"] == text
    assert app.post("/api/drafts/preflight", {"entries": [entry(row)]})[1]["items"][0]["error"] == ""
    app.store.update(identity, upload_remote_fid="other")
    assert "pan.quark" not in export_text(app, row)
    assert rows(app)[0]["delivery"]["state"] == "invalid"
    assert app.post("/api/drafts/delivery", entry(row))[0] == 400
    assert app.post("/api/drafts/publish", {"entries": [entry(row)]})[0] == 400


@pytest.mark.parametrize("days,age,status", [
    (0, 500, "normal"), (7, 2, "normal"), (7, 6, "expiring"), (7, 8, "expired"), (None, 1, "unknown"),
])
def test_delivery_expiry_uses_original_policy_and_expired_links_are_not_exported(app, days, age, status):
    identity, row = imported(app)
    app.store.update(identity, share_created_at=(datetime.now(timezone.utc) - timedelta(days=age)).isoformat(),
                     share_expire_days=days)
    assert rows(app)[0]["delivery"]["state"] == status
    assert ("pan.quark" in export_text(app, row)) == (status != "expired")


def version(app, name, number, **changes):
    return app.task(name, **dict({"message_id": number, "upload_status": "completed", "upload_provider": "quark_api",
                                 "share_url": "https://pan.quark.cn/s/file" + str(number),
                                 "upload_filename": name, "upload_target": "original", "upload_size": 123,
                                 "upload_remote_fid": f"file-{number}"}, **changes))


def test_same_model_group_requires_one_verified_share_and_protects_secondary_file(app, monkeypatch):
    assert api_settings(app)[0] == 200
    ids = [version(app, "Dragon STL.zip", 1), version(app, "Dragon OBJ.zip", 2)]
    body = {"ids": ids, "mode": "group"}
    review = app.post("/api/drafts/review", body)[1]["items"]
    assert len(review) == 1 and "OBJ" in review[0]["versions"]
    assert app.post("/api/drafts/create", body)[0] == 200
    row, = rows(app)
    assert not row["share_url"] and len(row["versions"]) == 2
    assert "pan.quark" not in export_text(app, row)
    calls = []
    monkeypatch.setattr(web_ui.QuarkAPIStorageAdapter, "share_verified", lambda self, tasks, title:
                        calls.append([t["upload_remote_fid"] for t in tasks]) or "https://pan.quark.cn/s/both")
    assert app.post("/api/drafts/renew", entry(row))[0] == 200
    app.run()
    row, = rows(app)
    assert calls == [["file-1", "file-2"]]
    assert row["share_url"].endswith("/both") and app.store.get(ids[0])["share_url"].endswith("/file1")
    assert "Dragon OBJ.zip" in export_text(app, row)
    links = app.post("/api/drafts/associations", {"id": ids[1]})[1]["items"]
    assert links[0]["id"] == row["id"]
    assert delete_request(app, ids[1], remote_fid="file-2")[0] == 400
    app.store.update(ids[1], upload_status="deleted", share_url="")
    assert rows(app)[0]["delivery"]["state"] == "invalid"
    assert "pan.quark" not in export_text(app, row)


@pytest.mark.parametrize("name,changes", [
    ("Dragon OBJ.zip", {"topic_id": 7}), ("Dragon OBJ.part1.rar", {}),
    ("Dragon STL.rar", {}), ("Dragon OBJ.zip", {"upload_remote_fid": "file-1"}),
    ("Dragon OBJ.zip", {"upload_provider": "quark_browser"}),
])
def test_ambiguous_and_unverifiable_packages_do_not_merge(app, name, changes):
    ids = [version(app, "Dragon STL.zip", 1), version(app, name, 2, **changes)]
    report = app.post("/api/drafts/review", {"ids": ids, "mode": "group"})[1]
    assert len(report["items"]) == 2


def test_identical_content_is_not_treated_as_two_distinct_variants(app):
    ids = [version(app, "Dragon STL.zip", 1, upload_md5="a" * 32),
           version(app, "Dragon OBJ.zip", 2, upload_md5="a" * 32)]
    report = app.post("/api/drafts/review", {"ids": ids, "mode": "group"})[1]
    assert len(report["items"]) == 2
    assert app.post("/api/drafts/create", {"ids": ids[:1]})[0] == 200
    match = app.post("/api/drafts/review", {"ids": ids[1:], "mode": "group"})[1]["items"][0]["duplicates"][0]
    assert "文件哈希相同" in match["reasons"]


def test_single_file_renewal_after_expiry_keeps_title_and_original_revision(app, monkeypatch):
    assert api_settings(app)[0] == 200
    identity, row = imported(app, upload_remote_fid="original-fid", upload_filename="asset.zip",
                             upload_target="original", upload_size=100)
    app.store.update(identity, share_expire_days=1, share_created_at="2021-01-01T01:00:00+00:00")
    assert rows(app)[0]["delivery"]["state"] == "expired"
    monkeypatch.setattr(web_ui.QuarkAPIStorageAdapter, "share_verified", lambda *a: "https://pan.quark.cn/s/fresh")
    assert app.post("/api/drafts/renew", entry(row))[0] == 200
    app.run()
    after, = rows(app)
    assert after["share_url"] == app.store.get(identity)["share_url"] == "https://pan.quark.cn/s/fresh"
    assert after["title"] == row["title"] and entry(after) == entry(row)
    assert after["delivery"]["state"] == "normal"


def test_upload_groups_two_versions_with_independent_file_receipts_and_one_delivery(app, monkeypatch):
    assert api_settings(app)[0] == 200
    assert app.post("/api/drafts/template", {**TEMPLATE, "qianniu_auto_create_draft": True})[0] == 200
    ids = [app.task(f"Dragon {fmt}.zip", message_id=i, rename_target=f"模型 {fmt}.zip")
           for i, fmt in enumerate(["STL", "OBJ"], 1)]
    calls = []

    def upload(self, source, target, new_name):
        fid = source.stem[-3:]
        self._remote(upload_remote_fid=fid, remote_filename=new_name)
        return "https://pan.quark.cn/s/" + fid

    def share(self, tasks, title):
        calls.append([t["upload_remote_fid"] for t in tasks])
        return "https://pan.quark.cn/s/unified"

    monkeypatch.setattr(web_ui.QuarkAPIStorageAdapter, "upload", upload)
    monkeypatch.setattr(web_ui.QuarkAPIStorageAdapter, "share_verified", share)
    assert app.post("/api/upload", {"ids": ids})[0] == 200
    app.run()
    row, = rows(app)
    assert calls == [["STL", "OBJ"]] and row["share_url"].endswith("/unified")
    assert len(row["versions"]) == 2 and row["delivery"]["state"] == "normal"
    assert row["format"] == "STL、OBJ" and "【文件格式】STL、OBJ" in row["description"]
    assert "模型 OBJ.zip" in row["delivery"]["text"]


def test_saved_product_blocks_delete_and_append_only_replaces_delivery_after_receipt(app, monkeypatch):
    assert api_settings(app)[0] == 200
    name = "Dragon STL.zip"
    identity, row = imported(app, name=name, upload_filename=name, upload_remote_fid="original-fid",
                             upload_target="original", upload_size=100)
    assert app.post("/api/drafts/template", WAREHOUSE)[0] == 200
    monkeypatch.setattr(web_ui.QianniuDraftAdapter, "save", lambda *args: {
        "remote_url": web_ui.warehouse_edit_url("654321"), "confirmed_by": "warehouse_receipt"})
    assert app.post("/api/drafts/publish", {"entries": [entry(row)]})[0] == 200
    app.run()
    before, = rows(app)
    linked = app.post("/api/drafts/associations", {"id": identity})[1]["items"]
    assert linked[0]["protected"] and linked[0]["item_id"] == "654321"
    assert delete_request(app, identity, associations=linked)[0] == 400
    new = version(app, "Dragon OBJ.zip", 5)
    review = app.post("/api/drafts/review", {"ids": [new], "mode": "group"})[1]["items"][0]
    assert review["duplicates"][0]["item_id"] == "654321"
    body = {**entry(before), "append": [new]}
    monkeypatch.setattr(web_ui.QuarkAPIStorageAdapter, "share_verified", lambda *a: "")
    assert app.post("/api/drafts/renew", body)[0] == 200
    app.run()
    assert rows(app) == [before]
    monkeypatch.setattr(web_ui.QuarkAPIStorageAdapter, "share_verified", lambda *a: "https://pan.quark.cn/s/group")
    assert app.post("/api/drafts/renew", body)[0] == 200
    app.run()
    current, = rows(app)
    assert current["warehouse_item_id"] == "654321" and len(current["versions"]) == 2
    assert current["title"] == before["title"] and current["status"] == "saved"
    assert delete_request(app, new, remote_fid="file-5")[0] == 400
    assert app.post("/api/drafts/renew", body)[0] == 400


def test_bulk_edit_protects_manual_values_requires_unchanged_preview_and_is_atomic(app):
    ids = [imported(app, name=name)[0] for name in ["horse.zip", "whale.zip"]]
    for i, key in enumerate(ids):
        app.store.update(key, chinese_filename=f"中文模型{i}.zip")
    entries = list(map(entry, rows(app)))
    path = "/api/drafts/bulk"
    body = dict(entries=entries, values={"price": "6.5", "stock": 30}, fill=True, rebuild=True, prefix="套装 ")
    assert all(not r["changes"] for r in app.post(path, body)[1]["items"])
    body["fill"] = False
    result = app.post(path, body)[1]
    assert result["items"][0]["changes"]["price"] == ["9.90", "6.50"]
    assert all(r["stock"] == 12 for r in rows(app))
    assert app.post(path, {**body, "preview": result["preview"], "prefix": "新"})[0] == 409
    assert app.post("/api/drafts/save", {**entries[1], "values": {"price": "32"}})[0] == 200
    assert app.post(path, {**body, "preview": result["preview"]})[0] == 409
    assert all(r["stock"] == 12 for r in rows(app))
    body["entries"] = list(map(entry, rows(app)))
    assert app.post(path, {**body, "preview": app.post(path, body)[1]["preview"]})[0] == 200
    assert all(r["stock"] == 30 and r["title"].startswith("套装 中文模型") for r in rows(app))


def test_named_template_shop_scope_recommendation_and_publishing_destination(app):
    _, row = imported(app, name="Dragon STL.zip")
    default = app.get("/api/drafts")[1]["template"]
    values = {**{k: default[k] for k in TEMPLATE_KEYS}, "qianniu_default_price": "19.80",
              "qianniu_save_target": "warehouse", "qianniu_publish_url": WAREHOUSE["qianniu_publish_url"]}
    preset = dict(id="", revision=0, shop=row["shop_name"], name="模型", prefix="模型 ", suffix=" 套",
                  channel="fixture", keyword="Dragon", format="STL", values=values)
    path = "/api/drafts/templates"
    assert app.post(path, {**preset, "values": {**values, "quark_cookie": "x"}})[0] == 400
    key = app.post(path, preset)[1]["id"]
    assert app.get("/api/drafts")[1]["template"] == default
    report = app.post("/api/drafts/review", {"ids": [row["task_id"]], "mode": "group"})[1]
    assert report["items"][0]["recommended"] == key
    extra = version(app, "Dragon 3MF.zip", 444)
    choices = [{"ids": [row["task_id"]], "skip": True}, {"ids": [extra], "template": key, "revision": 9}]
    request = {"mode": "separate", "shop": row["shop_name"], "ids": [row["task_id"], extra], "choices": choices}
    assert app.post("/api/drafts/create", request)[0] == 409
    assert len(rows(app)) == 1
    body = dict(entries=[entry(row)], values={}, template=key, fill=False)
    preview = app.post("/api/drafts/bulk", body)[1]["preview"]
    assert app.post("/api/drafts/bulk", {**body, "preview": preview})[0] == 200
    edited, = rows(app)
    assert edited["title"] == "模型 Dragon STL 套" and edited["price"] == "19.80"
    assert app.post("/api/drafts/publish", {"entries": [entry(edited)]})[0] == 400
    assert not app.workers
    choices[1]["revision"] = 1
    assert len(app.post("/api/drafts/create", request)[1]["ids"]) == 1
    assert next(r for r in rows(app) if r["task_id"] == extra)["title"] == "模型 Dragon 3MF 套"
    assert app.post("/api/drafts/template", {"qianniu_shop_name": "其他店"})[0] == 200
    assert not app.get("/api/drafts")[1]["templates"]
    assert app.post("/api/drafts/create", {"ids": [row["task_id"]], "template": key})[0] == 400


@pytest.mark.parametrize("uncertain", [True, False])
def test_auto_save_batches_twenty_and_stops_all_batches_if_receipt_uncertain(app, monkeypatch, uncertain):
    assert app.post("/api/drafts/template", {**TEMPLATE, "qianniu_auto_create_draft": True,
                                            "qianniu_auto_save_draft": True})[0] == 200
    batches = []
    image = app.store.config.inbox_dir / "photo.jpg"
    image.write_bytes(b"\xff\xd8\xffpreview")
    ids = [app.task(f"item{i}.zip", message_id=i, image_paths=[str(image)]) for i in range(1, 23)]

    class Adapter(web_ui.QianniuDraftAdapter):
        def __enter__(self):
            batches.append([])
            return super().__enter__()

        def save(self, row, images):
            batches[-1].append(row["task_id"])
            if uncertain and len(batches[-1]) == 20:
                raise web_ui.QianniuSavePending("fixture missing receipt")
            return {"remote_url": "https://qn.taobao.com/draft/fixture", "confirmed_by": "receipt"}

    monkeypatch.setattr(web_ui, "QianniuDraftAdapter", Adapter)
    assert app.post("/api/upload", {"ids": ids})[0] == 200
    app.run()
    assert list(map(len, batches)) == ([20] if uncertain else [20, 2])
    assert all(app.store.get(key)["upload_status"] == "completed" for key in ids)
    assert sum(r["status"] == "pending" for r in rows(app)) == int(uncertain)


def test_read_warehouse_category_blocks_wrong_category_before_launch(app, monkeypatch):
    _, row = imported(app)
    assert app.post("/api/drafts/template", WAREHOUSE)[0] == 200
    monkeypatch.setattr(web_ui.QianniuDraftAdapter, "read_categories", lambda self: ["玩具 >> 拼装模型"])
    request = dict(target="warehouse", url=WAREHOUSE["qianniu_publish_url"], shop=row["shop_name"], selectors={})
    assert app.post("/api/qianniu/categories", request)[0] == 200
    app.run()
    body = {"entries": [entry(row)]}
    assert "拼装模型" in app.post("/api/drafts/preflight", body)[1]["items"][0]["error"]
    assert app.post("/api/drafts/publish", body)[0] == 400 and not app.workers
