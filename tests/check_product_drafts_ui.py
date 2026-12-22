"""Offline product-draft UI and browser-adapter acceptance; no account is used."""
from __future__ import annotations

from dataclasses import replace
import io
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from check_workbench_ui import make_fixtures, isolated_environment, stop_process, LocalAPI, Budget, DEFAULT_BROWSER
from xianyu_pipeline.config import PipelineConfig
from xianyu_pipeline.workbench import TransferStore
from xianyu_pipeline.product_drafts import ProductDraftStore
from xianyu_pipeline.qianniu_browser import QianniuDraftAdapter, QianniuSavePending, QianniuSessionError
from xianyu_pipeline.qianniu_shop import SHOP_INFO_PATH, ShopDetector, page_login_state, page_shops


def check_adapter(browser, config, image):
    """Run the actual fill/save adapter against a fully intercepted publisher page."""
    url = "https://item.publish.taobao.com/offline-draft-fixture"
    selectors = {key: "#" + key for key in ("shop", "title", "price", "stock", "category", "description", "images", "save", "success")}
    config = replace(config, qianniu_shop_name="离线测试店铺", qianniu_publish_url=url,
                     qianniu_form_selectors=selectors, qianniu_save_target="draft")
    html = """<!doctype html><meta charset="utf-8"><div id="shop">离线测试店铺</div>
    <input id="title"><input id="price"><input id="stock"><select id="category"><option>店铺实际类目</option></select>
    <textarea id="description"></textarea><input id="images" type="file" multiple>
    <button id="save" onclick="document.querySelector('#success').hidden=false">保存草稿</button>
    <div id="success" hidden>商品草稿保存成功</div>"""
    context = browser.new_context()
    context.route("**/*", lambda route: route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html))
    page = context.new_page()
    page.goto(url)
    row = dict(shop_name="离线测试店铺", title="模型标题", price="9.90", stock=10, category="店铺实际类目", description="详情", image_indices=[0])
    adapter = QianniuDraftAdapter(config, threading.Event())
    result = adapter.fill_and_save(page, row, [image])
    assert result["confirmed_by"] == "receipt"
    assert page.locator("#title").input_value() == row["title"]
    assert page.locator("#images").evaluate("(el) => el.files.length") == 1
    for text in ("草稿未保存成功", "草稿保存失败，图片上传成功"):
        page.goto(url)
        page.locator("#success").evaluate("(el, text) => el.textContent = text", text)
        try:
            adapter.fill_and_save(page, row, [image])
        except QianniuSavePending as exc:
            assert "草稿保存未成功" in str(exc)
        else:
            raise AssertionError(f"Invalid draft receipt accepted: {text}")
    for text in ("发布", "提交", "放入仓库"):
        page.goto(url)
        page.locator("#save").evaluate("(el, text) => el.textContent=text", text)
        try:
            adapter.fill_and_save(page, row, [image])
        except ValueError:
            pass
        else:
            raise AssertionError("Non-draft button was clicked")
        assert page.locator("#success").is_hidden()
    page.goto(url)
    page.locator("#save").evaluate("(el) => el.onclick = () => { document.querySelector('#success').hidden=false; document.querySelector('#success').textContent='商品草稿保存成功'; }")
    page.locator("#shop").evaluate("(el) => el.textContent='另一家店铺'")
    try:
        adapter.fill_and_save(page, row, [image])
    except QianniuSessionError:
        pass
    else:
        raise AssertionError("A different shop was accepted")
    page.goto(url)
    stop = threading.Event()
    page.locator("#save").evaluate("(el) => el.onclick = () => window.notifyClicked()")
    page.expose_function("notifyClicked", lambda: stop.set())
    try:
        QianniuDraftAdapter(config, stop).fill_and_save(page, row, [image])
    except QianniuSavePending:
        pass
    else:
        raise AssertionError("An interrupted click did not become pending")
    page.goto(url)
    assert page_shops(page, "#shop")[0]["name"] == "离线测试店铺"
    page.set_content("""<header><span>账号昵称并不是店铺名</span>
      <a href="https://shop123.taobao.com/">我的店铺</a></header>
      <main><a href="https://shop999.taobao.com/">推荐的其他店铺</a></main>""")
    assert not page_shops(page)
    page.locator("header a").evaluate("(el) => { el.textContent='自动识别的模型店'; }")
    assert page_shops(page) == [{"name": "自动识别的模型店", "shop_id": "123", "source": "页面店铺信息"}]
    page.set_content("""<nav><a href="https://shop123.taobao.com/" title="店铺甲">进入店铺</a></nav>
      <div data-shop-name="店铺甲"></div><div data-shop-name="不可见店铺" hidden></div>""")
    assert page_shops(page) == [{"name": "店铺甲", "shop_id": "123", "source": "页面店铺信息"}]
    page.set_content("<header><div>店铺名称：本机测试店</div></header>")
    assert page_shops(page)[0]["name"] == "本机测试店"
    assert page_login_state(page) == "recognizing"
    page.set_content('<main>扫码登录更便捷</main><input type="password">')
    assert page_login_state(page) == "waiting"
    page.set_content("<main>加载中...</main>")
    assert page_login_state(page) == "loading"
    page.set_content('<main>千牛工作台</main><iframe src="https://item.publish.taobao.com/offline-login-fixture"></iframe>')
    page.frames[1].set_content('<input type="password">')
    assert page_login_state(page) == "waiting"
    page.locator("iframe").evaluate("(el) => el.hidden=true")
    assert page_login_state(page) == "recognizing"
    detector = ShopDetector()
    context.on("requestfinished", detector.request_finished)
    context.route("**/shopinfo", lambda route: route.fulfill(
        content_type="application/json", body='{"shopName":"offline network shop","shopId":"456"}'))
    page.evaluate("fetch('/shopinfo').then(r => r.json())")
    page.wait_for_timeout(100)
    assert detector.responses == [{"name": "offline network shop", "shop_id": "456", "source": "卖家页面店铺信息"}]
    detector.responses.clear()
    page.set_content("""<div id="qn-worbench-container"><div id="qn-workbench-inner-container">
      <main><div class="rightSide--fixture"><div class="ShopInfo_topTitle__fixture">
        <div class="ShopInfo_name__fixture">工作台结构测试店</div></div></div></main>
      <div class="ShopInfo_name__hidden" hidden>不可见店铺</div></div></div>
      <aside><div class="ShopInfo_name__outside">组件范围之外的店铺</div></aside>""")
    assert page_shops(page) == [{"name": "工作台结构测试店", "shop_id": "", "source": "页面店铺信息"}]
    mtop_url = "https://h5api.m.taobao.com" + SHOP_INFO_PATH + "?callback=mtopjsonp12"
    context.route(mtop_url, lambda route: route.fulfill(
        content_type="application/javascript",
        body='mtopjsonp12({"data":{"result":{"shopName":"工作台结构测试店","shopId":"123456"}}})'))
    page.evaluate("""url => new Promise((resolve, reject) => {
      const script = document.createElement("script");
      window.mtopjsonp12 = () => {};
      script.onload = resolve; script.onerror = reject; script.src = url;
      document.head.appendChild(script);
    })""", mtop_url)
    page.wait_for_timeout(100)
    assert detector.scan([page]) == [
        {"name": "工作台结构测试店", "shop_id": "123456", "source": "卖家页面店铺信息"}]
    context.close()


def check_existing_draft(page, expect, api, origin, draft_id, artifact_dir):
    """A detected candidate and a synced shop are not the local destination."""
    detection = {"stage": "detected", "ticket": "offline", "candidates": [{"name": "离线测试店铺"}]}
    remote_id = "b" * 24

    def overview(route):
        response = route.fetch()
        body = response.json()
        body["qianniu_shop"] = detection
        body["drafts"].append(dict(body["drafts"][0], id=remote_id, shop_name="远端店铺", remote_device=True,
                                   title="另一台设备的商品", status="ready", category="远端类目"))
        route.fulfill(response=response, json=body)

    page.route(origin + "/api/drafts", overview)
    try:
        page.evaluate("window.ProductDrafts.refresh()")
        page.locator('[data-draft-filter="remote"]').click()
        expect(page.locator("#draft-list .draft-row")).to_have_count(1)
        page.locator(f'[data-draft-open="{remote_id}"]').click()
        expect(page.locator("#draft-save-note")).to_contain_text("仅可在原设备")
        expect(page.locator("#draft-title")).to_be_disabled()
        expect(page.locator("#draft-next")).to_be_hidden()
        expect(page.locator("#draft-publish")).to_be_hidden()
        page.locator('[data-draft-filter="all"]').click()
        page.locator(f'[data-draft-open="{draft_id}"]').click()
        expect(page.locator("#draft-next")).to_have_text("确认店铺")
        expect(page.locator("#draft-save-local")).to_be_disabled()
        expect(page.locator("#draft-validation")).to_contain_text("商品类目")
        expect(page.locator("#draft-validation")).to_contain_text("尚未确认")
        page.locator("#draft-next").click()
        expect(page.locator("#dt-shop-candidate")).to_be_focused()
        page.locator("#dt-save").click()
        expect(page.locator("#dt-error")).to_contain_text("确认使用")
        expect(page.locator("#dt-shop-use")).to_be_focused()
        assert not api.json("/api/drafts")["template"]["qianniu_shop_name"]
        page.keyboard.press("Escape")
        detection.update(stage="expired", candidates=[], ticket="")
        page.evaluate("window.ProductDrafts.refresh()")
        expect(page.locator("#draft-next")).to_have_text("重新识别店铺")
        page.screenshot(path=str(artifact_dir / "existing-draft.png"))
        page.locator("#draft-next").click()
        expect(page.locator("#dt-shop-detect")).to_be_focused()
        expect(page.locator("#dt-shop-result")).to_be_hidden()
        page.keyboard.press("Escape")
        expect(page.locator("#draft-next")).to_be_focused()
    finally:
        page.unroute(origin + "/api/drafts", overview)
    page.evaluate("window.ProductDrafts.refresh()")
    expect(page.locator("#draft-next")).to_have_text("绑定店铺")
    page.locator("#draft-title").fill("绑定前修改的商品名")
    page.locator("#draft-next").click()
    expect(page.locator("#dt-shop")).to_be_focused()
    page.locator("#dt-shop").fill("离线测试店铺")
    page.locator("#dt-category").fill("店铺实际类目")
    page.locator("#dt-save").click()
    expect(page.locator("#draft-next")).to_have_text("使用模板类目")
    expect(page.locator("#draft-title")).to_have_value("绑定前修改的商品名")
    expect(page.locator("#draft-category")).to_have_value("")
    saved = next(r for r in api.json("/api/drafts")["drafts"] if r["id"] == draft_id)
    assert saved["title"] == "绑定前修改的商品名" and saved["shop_name"] == "离线测试店铺"
    assert not saved["category"]
    page.locator("#draft-next").click()
    expect(page.locator("#draft-category")).to_have_value("店铺实际类目")
    expect(page.locator("#draft-category")).to_be_focused()
    expect(page.locator("#draft-save-local")).to_be_enabled()


def check_shop_discovery_ui(page, expect, origin, artifact_dir):
    """UI responses are explicitly offline; real HTTP confirmation is covered by pytest."""
    detection = {"stage": "idle", "ticket": "offline-ui", "candidates": [], "error": ""}
    calls = []
    products = {}

    def drafts(route):
        response = route.fetch()
        body = response.json()
        body["qianniu_shop"] = detection
        body["qianniu_products"] = products
        route.fulfill(response=response, json=body)

    def login(route):
        calls.append(route.request.post_data_json)
        detection.update(stage="waiting", candidates=[])
        route.fulfill(json={"message": "离线测试：开始识别"})

    def confirm(route):
        assert route.request.post_data_json == {"ticket": "offline-ui", "index": 1}
        detection.update(stage="confirmed")
        route.fulfill(json={"message": "离线测试：店铺已确认", "shop_name": "离线测试店铺", "bound_drafts": 0})

    def load(route):
        assert route.request.post_data_json == {"shop": "离线测试店铺", "page": 1}
        products.update(task_id="automatic", stage="reading", items=[])
        route.fulfill(json={"task_id": products["task_id"]})

    def stop(route):
        assert route.request.post_data_json == {"task_id": "automatic", "action": "qianniu/products"}
        products.update(stage="cancelled", error="已停止读取店铺商品")
        route.fulfill(json={"message": "已停止"})

    page.route(origin + "/api/qianniu/products", load)
    page.route(origin + "/api/stop", stop)
    page.route(origin + "/api/drafts", drafts)
    page.route(origin + "/api/qianniu/login", login)
    page.route(origin + "/api/qianniu/shop/confirm", confirm)
    try:
        page.locator("#draft-open-template").click()
        assert not page.locator("#dt-shop").get_attribute("required")
        page.locator("#dt-price").fill("16.80")
        page.locator("#dt-shop-detect").click()
        expect(page.locator("#dt-shop-status")).to_have_text("等待在千牛窗口中完成登录")
        expect(page.locator("#dt-shop-result")).not_to_be_visible()
        detection.update(stage="recognizing", remaining_seconds=30)
        expect(page.locator("#dt-shop-status")).to_have_text("正在识别店铺（剩余 30 秒）", timeout=10000)
        detection.update(remaining_seconds=10)
        expect(page.locator("#dt-shop-status")).to_have_text("正在识别店铺（剩余 10 秒）", timeout=10000)
        detection.update(stage="failed", error="千牛页面已打开，但 30 秒内未识别到店铺名称。请手动填写店铺名称")
        expect(page.locator("#dt-shop-status")).to_contain_text("请手动填写店铺名称", timeout=10000)
        expect(page.locator("#dt-shop")).to_be_editable()
        expect(page.locator("#dt-save")).to_be_enabled()
        detection.update(stage="detected", candidates=[
            {"name": "另一个离线店铺", "shop_id": "456", "source": "页面店铺信息"},
            {"name": "离线测试店铺", "shop_id": "123", "source": "页面店铺信息"}])
        expect(page.locator("#dt-shop-result")).to_be_visible(timeout=10000)
        expect(page.locator("#dt-shop")).to_have_value("离线测试店铺")
        page.locator("#dt-shop-candidate").select_option("1")
        for width, height, name in ((1440, 1000, "shop-discovery-desktop"), (390, 844, "shop-discovery-mobile")):
            page.set_viewport_size({"width": width, "height": height})
            page.screenshot(path=str(artifact_dir / (name + ".png")), full_page=True)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        page.locator("#dt-target").select_option("warehouse")
        page.locator("#dt-shop-use").click()
        expect(page.locator("#dt-products-dialog")).to_be_visible()
        page.locator("#dt-products-stop").click()
        expect(page.locator("#dt-products-status")).to_have_text("已停止读取店铺商品")
        page.keyboard.press("Escape")
        expect(page.locator("#dt-shop-status")).to_contain_text("店铺已确认并保存")
        expect(page.locator("#dt-price")).to_have_value("16.80")
        expect(page.locator("#dt-shop")).to_have_value("离线测试店铺")
        expect(page.locator("#dt-shop-result")).not_to_be_visible()
        assert len(calls) == 1 and calls[0]["url"] == ""
        detection.update(stage="failed", candidates=[], error="离线测试：未找到店铺")
        expect(page.locator("#dt-shop-status")).to_have_text("离线测试：未找到店铺", timeout=10000)
        page.locator("#draft-template-dialog [data-draft-close]").click()
        page.set_viewport_size({"width": 1600, "height": 1100})
    finally:
        page.unroute(origin + "/api/drafts", drafts)
        page.unroute(origin + "/api/qianniu/login", login)
        page.unroute(origin + "/api/qianniu/shop/confirm", confirm)
        page.unroute(origin + "/api/qianniu/products", load)
        page.unroute(origin + "/api/stop", stop)


def check_category_ui(page, expect, api, origin, artifact_dir):
    """Exercise the async picker independently of a logged-in account."""
    calls, lookup = [], {}

    def read(route):
        payload = route.request.post_data_json
        calls.append(payload)
        lookup.update(task_id=f"offline-{len(calls)}", stage="reading", items=[])
        route.fulfill(json={"task_id": lookup["task_id"]})

    def drafts(route):
        response = route.fetch()
        body = response.json()
        body["qianniu_categories"] = lookup
        route.fulfill(response=response, json=body)

    page.route(origin + "/api/qianniu/categories", read)
    page.route(origin + "/api/drafts", drafts)
    try:
        page.set_viewport_size({"width": 1440, "height": 960})
        page.locator("#draft-open-template").click()
        page.locator(".draft-adapter-settings:not(#dt-library) summary").click()
        page.locator("#dt-selectors").fill('{"shop":"#shop","category":"#category"}')
        page.locator("#dt-category-read").click()
        expect(page.locator("#dt-category-status")).to_contain_text("正在从淘宝页面读取")
        lookup.update(stage="ready", items=["类目甲", "类目乙"])
        page.evaluate("window.ProductDrafts.refresh()")
        expect(page.locator("#dt-category-choices")).to_be_visible()
        page.locator("#dt-category-list").select_option("类目乙")
        page.evaluate("window.ProductDrafts.refresh()")
        expect(page.locator("#dt-category-list")).to_have_value("类目乙")
        expect(page.locator("#dt-category")).to_have_value("店铺实际类目")
        page.locator("#dt-category-apply").click()
        expect(page.locator("#dt-category")).to_have_value("类目乙")
        page.locator("#dt-category-read").click()
        expect(page.locator("#dt-category-status")).to_contain_text("正在从淘宝页面读取")
        page.locator("#dt-shop").fill("改选其他店铺")
        lookup.update(stage="ready", items=["旧店铺类目"])
        page.evaluate("window.ProductDrafts.refresh()")
        expect(page.locator("#dt-category-choices")).to_be_hidden()
        expect(page.locator("#dt-category")).to_have_value("类目乙")
        page.locator("#dt-shop").fill("离线测试店铺")
        page.locator("#dt-target").select_option("warehouse")
        expect(page.locator("#dt-url-label")).to_have_text("淘宝复制商品页链接")
        page.locator("#dt-url").fill("https://item.upload.taobao.com/sell/v2/publish.htm?copyItem=true&itemId=123456")
        page.locator("#dt-save").click()
        expect(page.locator("#draft-publish")).to_be_visible()
        original = page.locator("#draft-category").input_value()
        page.locator("#draft-category-read").click()
        expect(page.locator("#draft-category-status")).to_contain_text("正在从淘宝页面读取")
        lookup.update(stage="ready", items=["玩具 >> 积木模型"])
        page.evaluate("window.ProductDrafts.refresh()")
        expect(page.locator("#draft-category-list")).to_have_value("玩具 >> 积木模型")
        expect(page.locator("#draft-category")).to_have_value(original)
        page.screenshot(path=str(artifact_dir / "category-picker.png"))
        page.locator("#draft-category-apply").click()
        expect(page.locator("#draft-category")).to_have_value("玩具 >> 积木模型")
        expect(page.locator("#draft-save-local")).to_be_enabled()
        assert calls[0]["selectors"] == {"shop": "#shop", "category": "#category"}
        assert calls[-1]["target"] == "warehouse" and calls[-1]["selectors"] == {}
        assert api.json("/api/drafts")["template"]["qianniu_default_category"] == "类目乙"
        page.locator("#draft-category-read").click()
        expect(page.locator("#draft-category-status")).to_contain_text("正在从淘宝页面读取")
        lookup.update(stage="failed", error="请重新登录千牛")
        page.evaluate("window.ProductDrafts.refresh()")
        expect(page.locator("#draft-category-status")).to_have_text("请重新登录千牛")
        expect(page.locator("#draft-category")).to_have_value("玩具 >> 积木模型")
        expect(page.locator("#draft-category-choices")).to_be_hidden()
    finally:
        page.unroute(origin + "/api/qianniu/categories", read)
        page.unroute(origin + "/api/drafts", drafts)


def check_product_picker(page, expect, api, origin, artifact_dir):
    """Simulate both asynchronous reads; keep the actual template and edited draft intact."""
    before = api.json("/api/drafts")["template"]
    previous = page.locator("#draft-category").input_value()
    shop = before["qianniu_shop_name"]
    url = "https://item.upload.taobao.com/sell/v2/publish.htm?copyItem=true&itemId=87654321"
    listing, check, calls = {}, {}, []
    dialog = page.locator("#dt-products-dialog")
    rows = page.locator("[data-product-id]")
    apply = page.locator("#dt-products-apply")

    def read(route):
        data = route.request.post_data_json
        calls.append(data)
        listing.clear()
        listing.update(task_id=f"list-{len(calls)}", stage="waiting", items=[], **data)
        route.fulfill(json={"task_id": listing["task_id"]})

    def verify(route):
        data = route.request.post_data_json
        calls.append(data)
        check.clear()
        check.update(task_id=f"check-{len(calls)}", stage="reading", items=[],
                     source=data["task_id"], item_id=data["item_id"])
        route.fulfill(json={"task_id": check["task_id"]})

    def drafts(route):
        response = route.fetch()
        body = response.json()
        body.update(qianniu_products=listing, qianniu_categories=check)
        route.fulfill(response=response, json=body)

    def refresh():
        page.evaluate("window.ProductDrafts.refresh()")

    routes = {"/api/drafts": drafts, "/api/qianniu/products": read, "/api/qianniu/product-template": verify}
    for path, handler in routes.items():
        page.route(origin + path, handler)
    try:
        page.locator("#draft-open-template").click()
        page.locator("#dt-target").select_option("draft")
        expect(page.locator("#dt-products-open")).to_be_hidden()
        page.locator("#dt-target").select_option("warehouse")
        page.locator("#dt-price").fill("12.50")
        page.locator("#dt-products-open").click()
        expect(page.locator("#dt-products-status")).to_contain_text("完成登录")
        assert calls == [{"shop": shop, "page": 1}]
        listing.update(stage="ready", items=[{"id": "12345", "title": "<img onerror=alert(1)>"}], has_more=True)
        refresh()
        expect(rows).to_have_count(1)
        expect(rows.locator("img")).to_have_count(0)
        page.locator("#dt-products-next").click()
        expect(page.locator("#dt-products-status")).to_contain_text("完成登录")
        assert calls[-1] == {"shop": shop, "page": 2}
        listing.update(stage="ready", has_more=False, items=[
            {"id": "87654321", "title": "星际飞船 · 拼装模型 STL 文件"},
            {"id": "76543210", "title": "街景建筑模型 · 咖啡馆"},
            {"id": "65432109", "title": "机械手臂 · 桌面摆件"}])
        refresh()
        expect(page.locator("#dt-products-next")).to_be_disabled()
        search = page.locator("#dt-products-search")
        search.fill("不存在的商品")
        expect(page.locator("#dt-products-status")).to_contain_text("没有匹配")
        search.fill("87654")
        expect(rows).to_have_count(1)
        refresh()
        expect(search).to_be_focused()
        expect(search).to_have_value("87654")
        rows.first.click()
        expect(page.locator("#dt-products-status")).to_contain_text("正在核对")
        expect(page.locator("#dt-products-stop")).to_be_enabled()
        assert calls[-1] == {"shop": shop, "task_id": listing["task_id"], "item_id": "87654321"}
        check.update(stage="failed", error="店铺不一致")
        refresh()
        expect(page.locator("#dt-products-status")).to_have_text("店铺不一致")
        expect(apply).to_be_disabled()
        search.fill("")
        expect(rows.first).to_be_enabled()
        rows.first.press("Enter")
        expect(page.locator("#dt-products-status")).to_contain_text("正在核对")
        expect(page.locator("#dt-products-stop")).to_be_enabled()
        check.update(stage="ready", items=["玩具 >> 拼装模型"], url=url)
        refresh()
        expect(apply).to_be_enabled()
        expect(page.locator("#dt-url")).to_have_value(before["qianniu_publish_url"])
        expect(page.locator("#dt-category")).to_have_value(before["qianniu_default_category"])
        for width, height in ((390, 844), (1440, 960)):
            page.set_viewport_size({"width": width, "height": height})
            assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            dialog.screenshot(path=str(artifact_dir / f"template-product-{width}.png"))
        listing["items"].extend({"id": str(400000 + i), "title": f"地形模型 {i} 号"} for i in range(17))
        page.set_viewport_size({"width": 1280, "height": 720})
        refresh()
        expect(rows).to_have_count(20)
        expect(page.locator("#dt-products-preview")).to_be_in_viewport(ratio=1)
        product_list = page.locator("#dt-products-list")
        product_list.evaluate("el => el.scrollTop = 240")
        refresh()
        assert product_list.evaluate("el => el.scrollTop") == 240
        check.update(source="stale-list")
        refresh()
        expect(apply).to_be_disabled()
        check.update(source=listing["task_id"])
        refresh()
        expect(apply).to_be_enabled()
        apply.click()
        expect(dialog).to_be_hidden()
        expect(page.locator("#dt-url")).to_have_value(url)
        expect(page.locator("#dt-category")).to_have_value("玩具 >> 拼装模型")
        expect(page.locator("#dt-category")).to_be_focused()
        expect(page.locator("#dt-price")).to_have_value("12.50")
        page.locator("#dt-products-open").click()
        expect(page.locator("#dt-products-status")).to_contain_text("完成登录")
        listing.update(stage="ready", has_more=False, items=[])
        refresh()
        expect(page.locator("#dt-products-status")).to_contain_text("暂无商品")
        expect(apply).to_be_disabled()
        page.keyboard.press("Escape")
        expect(page.locator("#dt-products-open")).to_be_focused()
        page.keyboard.press("Escape")
        expect(page.locator("#draft-category")).to_have_value(previous)
        assert api.json("/api/drafts")["template"] == before
    finally:
        for path, handler in routes.items():
            page.unroute(origin + path, handler)


def check_warehouse_ui(page, expect, api, origin, artifact_dir):
    """Use the real local preflight, but intercept all calls that could create a product."""
    calls = []

    def capture(route):
        calls.append(route.request.post_data_json)
        route.fulfill(json={"message": "offline"})

    page.route(origin + "/api/drafts/publish", capture)
    expect(page.locator("#draft-publish")).to_contain_text("仓库")
    page.locator("#draft-title").fill("中" * 30 + "A")
    expect(page.locator("#draft-title-count")).to_contain_text("61 / 60")
    expect(page.locator("#draft-publish")).to_be_disabled()
    page.locator("#draft-next").click()
    expect(page.locator("#draft-title")).to_be_focused()
    page.locator("#draft-select-all").check()
    page.locator("#draft-publish-selected").click()
    expect(page.locator("#draft-preflight-summary")).to_contain_text("1 件通过，1 件需处理")
    expect(page.locator("#draft-preflight-list")).to_contain_text("61/60")
    assert not calls and not api.json("/api/workbench")["running"]
    for width, height in ((1440, 960), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        dialog = page.locator("#draft-preflight-dialog")
        assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        dialog.screenshot(path=str(artifact_dir / f"warehouse-review-{width}.png"))
    page.locator("#draft-preflight-submit").click()
    expect(page.locator("#draft-preflight-dialog")).not_to_be_visible()
    assert len(calls) == 1 and len(calls[0]["entries"]) == 1 and calls[0]["destination"]["target"] == "warehouse"
    records = api.json("/api/drafts")
    current = next(r for r in records["drafts"] if r["title"] == "中" * 30 + "A")
    assert current["id"] != calls[0]["entries"][0]["id"]
    current.update(status="pending", revision=current["revision"] + 1, save_target="warehouse",
                   warehouse_candidate_id="654321")
    page.route(origin + "/api/drafts", lambda route: route.fulfill(json=records))
    page.route(origin + "/api/drafts/reopen", capture)
    page.evaluate("window.ProductDrafts.refresh()")
    expect(page.locator("#draft-confirm")).to_be_visible()
    page.locator("#draft-confirm").click()
    expect(page.locator("#draft-confirm-url")).to_have_value("654321")
    expect(page.locator("#draft-confirm-url")).not_to_be_editable()
    page.locator("#draft-confirm-checked").check()
    page.locator("#draft-confirm-result").select_option("absent")
    expect(page.locator("#draft-confirm-checked")).not_to_be_checked()
    expect(page.locator("#draft-confirm-url")).to_be_hidden()
    page.locator("#draft-confirm-checked").check()
    page.locator("#draft-confirm-submit").click()
    expect(page.locator("#draft-confirm-dialog")).not_to_be_visible()
    assert calls[1:] == [{"id": current["id"], "revision": current["revision"], "confirmed_absent": True}]


def check_workflow(page, expect, api, origin, artifact_dir):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
    page.locator("#draft-delivery-filter").select_option("unknown")
    expect(page.locator("#draft-list .draft-row")).to_have_count(2)
    page.locator("#draft-copy").click()
    expect(page.locator("#draft-copy")).to_be_enabled()
    assert "https://pan.quark.cn/s/offline-" in page.evaluate("navigator.clipboard.readText()")
    page.locator("#draft-delivery-filter").select_option("")
    page.locator("#draft-open-template").click()
    page.locator("#dt-library summary").click()
    page.locator("#dt-name").fill("离线模板")
    page.locator("#dt-price").fill("15.88")
    page.locator("#dt-store").click()
    expect(page.locator("#dt-library-note")).to_have_text("已保存至模板库")
    page.keyboard.press("Escape")
    assert api.json("/api/drafts")["template"]["qianniu_default_price"] == "12.50"
    page.locator("#draft-select-all").check()
    page.locator("#draft-bulk").click()
    expect(page.locator("#db-fill")).to_be_checked()
    page.locator("#db-fill").uncheck()
    page.locator("#db-stock").fill("17")
    page.locator("#db-submit").click()
    expect(page.locator("#db-preview")).to_contain_text("库存：99 → 17")
    assert all(r["stock"] == 99 for r in api.json("/api/drafts")["drafts"])
    page.set_viewport_size({"width": 390, "height": 844})
    page.locator("#draft-bulk-dialog").screenshot(path=str(artifact_dir / "batch-mobile.png"))
    page.locator("#db-submit").click()
    expect(page.locator("#draft-bulk-dialog")).not_to_be_visible()
    expect(page.locator("#draft-stock")).to_have_value("17")
    page.locator("#draft-select-all").uncheck()
    assert all(r["stock"] == 17 for r in api.json("/api/drafts")["drafts"])
    page.set_viewport_size({"width": 1440, "height": 960})


def check_version_import(page, expect, origin, artifact_dir):
    page.goto(origin + "/?view=drafts")
    page.locator("#draft-import").click()
    candidates = page.locator(".draft-import-row").filter(has_text="灯塔")
    expect(candidates).to_have_count(2)
    for candidate in candidates.all():
        candidate.locator("input").check()
    page.locator("#draft-import-confirm").click()
    expect(page.locator("#draft-import-note")).to_contain_text("2 个文件 → 1 件商品")
    expect(page.locator("#draft-import-review")).to_contain_text("预支撑")
    expect(page.locator("#draft-import-review")).to_contain_text("无支撑")
    page.locator("#draft-import-dialog").screenshot(path=str(artifact_dir / "version-import.png"))
    page.locator("#draft-import-confirm").click()
    expect(page.locator("#draft-import-dialog")).not_to_be_visible()
    expect(page.locator("#draft-source-file")).to_have_text("包含 2 个版本")
    assert set(page.locator("#draft-format").input_value().split("、")) == {"STL", "OBJ"}
    assert page.locator("#draft-format").input_value() in page.locator("#draft-description").input_value()
    expect(page.locator("#draft-copy")).to_be_disabled()
    expect(page.locator("#draft-delivery-link")).to_be_hidden()
    expect(page.locator("#draft-renew")).to_have_text("生成统一链接")
    expect(page.locator("#draft-publish")).to_be_hidden()
    page.locator("#draft-renew").scroll_into_view_if_needed()
    page.screenshot(path=str(artifact_dir / "version-delivery.png"))


def run(root):
    from playwright.sync_api import sync_playwright, expect
    config_path, settings = make_fixtures(root, DEFAULT_BROWSER)
    settings.update(qianniu_shop_name="", qianniu_default_price="9.90", qianniu_save_target="draft",
                    qianniu_default_stock=99, qianniu_default_category="",
                    qianniu_default_format="STL", qianniu_default_variant="标准版")
    config_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    config = PipelineConfig.from_json(config_path)
    transfers = TransferStore(config)
    for index, task in enumerate(transfers.snapshot()["tasks"]):
        if task["download_status"] == "completed" and task["filename"] != "04-damaged-archive.zip":
            transfers.update(task["id"], upload_status="completed", upload_provider="quark_api",
                             share_url=f"https://pan.quark.cn/s/offline-{index}")
            transfers.enrich(task["id"])
    drafts = ProductDraftStore(config.output_dir)
    task_rows = [transfers.get(t["id"]) for t in transfers.snapshot()["tasks"]
                 if t["download_status"] == "completed" and transfers.get(t["id"]).get("image_paths")]
    drafts.create(task_rows[0], replace(config, qianniu_default_category="原有商品类目"))
    existing = drafts.create(task_rows[1], config)
    for number, suffix in enumerate(["Presupported STL", "Unsupported OBJ"], 701):
        filename = f"海岸灯塔 1-8 {suffix}.zip"
        key = transfers.event(dict(filename=filename, chat="model_fixture", message_id=number,
                                   download_status="completed"))
        transfers.update(key, upload_status="completed", upload_provider="quark_api",
                         upload_filename=filename, upload_size=number, upload_remote_fid=f"file-{number}",
                         upload_target="fixture-folder", share_url=f"https://pan.quark.cn/s/fixture-{number}")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    api = LocalAPI(origin, Budget(110))
    artifact_dir = REPO / "tests/artifacts/product-drafts"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    server = None
    try:
        with (root / "server.log").open("wb") as log:
            server = subprocess.Popen([sys.executable, str(REPO / "run_pipeline.py"), "--config", str(config_path),
                                       "--web-ui", "--no-open-browser", "--web-port", str(port)],
                                      cwd=root, env=isolated_environment(root), stdin=subprocess.DEVNULL,
                                      stdout=log, stderr=subprocess.STDOUT,
                                      creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            for _ in range(100):
                try:
                    api.json("/api/drafts")
                    break
                except OSError:
                    assert server.poll() is None
                    time.sleep(.1)
            errors, external = [], []
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=str(DEFAULT_BROWSER), headless=True)
                check_adapter(browser, config, Path(task_rows[0]["image_paths"][0]))
                context = browser.new_context(viewport={"width": 1600, "height": 1100})

                def route(request):
                    if request.request.url.startswith(origin + "/"):
                        request.continue_()
                    else:
                        external.append(request.request.url)
                        request.abort()

                context.route("**/*", route)
                page = context.new_page()
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(origin + "/?view=drafts")
                expect(page.locator("#draft-title")).to_be_visible()
                expect(page.locator("#draft-list .draft-row")).to_have_count(2)
                expect(page.locator("#draft-hero-image")).to_be_visible()
                page.wait_for_function("document.querySelector('#draft-hero-image').naturalWidth > 0")
                check_existing_draft(page, expect, api, origin, existing["id"], artifact_dir)
                page.locator("#draft-title").fill("人工修改标题，轮询不能覆盖")
                page.wait_for_timeout(2300)
                expect(page.locator("#draft-title")).to_have_value("人工修改标题，轮询不能覆盖")
                page.locator("#draft-save-local").click()
                expect(page.locator("#draft-save-note")).to_have_text("资料已保存至工作台")
                expect(page.locator("#draft-title")).to_have_value("人工修改标题，轮询不能覆盖")
                record = api.json("/api/drafts")["drafts"][0]
                assert any(r["title"] == "人工修改标题，轮询不能覆盖" for r in api.json("/api/drafts")["drafts"])
                page.locator("#draft-set-cover").is_visible()
                page.locator("#draft-hero").click()
                expect(page.locator("#draft-large-image")).to_be_visible()
                page.locator("#draft-image-dialog [data-draft-close]").click()
                with page.expect_download() as download:
                    page.locator("#draft-export").click()
                archive = zipfile.ZipFile(download.value.path())
                assert "product.json" in archive.namelist() and "delivery.txt" in archive.namelist()
                assert "pan.quark.cn" not in archive.read("product.json").decode("utf-8")
                page.locator("#draft-open-template").click()
                expect(page.locator("#draft-template-dialog")).to_be_visible()
                page.locator("#dt-price").fill("12.50")
                page.locator("#dt-save").click()
                expect(page.locator("#draft-template-dialog")).not_to_be_visible()
                assert api.json("/api/drafts")["template"]["qianniu_default_price"] == "12.50"
                assert record["price"] == "9.90"
                check_workflow(page, expect, api, origin, artifact_dir)
                check_shop_discovery_ui(page, expect, origin, artifact_dir)
                with page.expect_response(lambda response: response.url == origin + "/api/drafts/template"
                                          and response.request.method == "POST") as auto_create:
                    page.locator("#draft-auto-create").check()
                assert auto_create.value.status == 200, auto_create.value.text()
                page.wait_for_function("document.querySelector('#draft-auto-create').checked && !document.querySelector('#draft-auto-create').disabled")
                assert api.json("/api/drafts")["template"]["qianniu_auto_create_draft"]
                page.locator("#draft-import").click()
                expect(page.locator("#draft-import-dialog")).to_be_visible()
                page.locator(f'#draft-import-list input[value="{task_rows[0]["id"]}"]').check()
                page.locator("#draft-import-confirm").click()
                expect(page.locator("#draft-import-review")).to_contain_text("同一素材")
                expect(page.locator("[data-include]").first).not_to_be_checked()
                page.locator("[data-include]").first.check()
                page.locator("#draft-import-confirm").click()
                expect(page.locator("#draft-import-dialog")).not_to_be_visible()
                assert len(api.json("/api/drafts")["drafts"]) == 2
                expect(page.locator("#draft-validation")).to_contain_text("千牛商品发布页链接、千牛草稿箱页面控件")
                expect(page.locator("#draft-publish")).to_be_hidden()
                expect(page.locator("#draft-next")).to_have_text("配置发布模板")
                page.locator("#draft-next").click()
                expect(page.locator("#dt-url")).to_be_focused()
                page.locator("#dt-url").fill("https://item.publish.taobao.com/offline-draft-fixture")
                page.locator("#dt-save").click()
                expect(page.locator("#draft-validation")).not_to_contain_text("发布页链接")
                page.locator("#draft-next").click()
                expect(page.locator("#dt-selectors")).to_be_focused()
                page.keyboard.press("Escape")
                assert not api.json("/api/workbench")["running"]
                page.reload()
                expect(page.locator("#draft-title")).to_be_visible()
                for width, height, name in ((1600, 1100, "desktop"), (1440, 1000, "laptop"), (390, 844, "mobile")):
                    page.set_viewport_size({"width": width, "height": height})
                    page.evaluate("document.activeElement?.blur(); window.scrollTo(0, 0)")
                    page.screenshot(path=str(artifact_dir / (name + ".png")), full_page=True)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), f"Overflow at {name}"
                check_category_ui(page, expect, api, origin, artifact_dir)
                check_product_picker(page, expect, api, origin, artifact_dir)
                check_warehouse_ui(page, expect, api, origin, artifact_dir)
                version_page = context.new_page()
                version_page.on("pageerror", lambda error: errors.append(str(error)))
                check_version_import(version_page, expect, origin, artifact_dir)
                assert not errors, errors
                assert not external, external
                browser.close()
            print("PASS: draft editor, templates, import deduplication, preserved edits, real images, export, 3 responsive layouts; shop confirmation, expiry and binding; product picker and copy preview; scoped category choices and manual fallback; adapter receipt/wrong-shop/publish-button/interruption guards; warehouse preflight, subset submission and recovery")
    finally:
        stop_process(server)
        logging.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="product-drafts-ui-", ignore_cleanup_errors=True) as directory:
        run(Path(directory))
