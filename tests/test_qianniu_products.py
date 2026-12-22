import threading

import pytest

from check_workbench_ui import DEFAULT_BROWSER
from test_qianniu_warehouse import browser
from xianyu_pipeline.browser_download import DownloadCancelled
from xianyu_pipeline.config import PipelineConfig
from xianyu_pipeline.qianniu_browser import QianniuDraftAdapter
from xianyu_pipeline.qianniu_products import copy_product_url, is_products_page, products_url, read_products, scan_products
from xianyu_pipeline.qianniu_shop import QIANNIU_HOME_URL
from xianyu_pipeline.qianniu_warehouse import validate_publish_url


def test_only_seller_manager_pages_and_plain_item_ids_are_accepted():
    url = products_url(2)
    assert is_products_page(url, 2)
    for other in (url.replace("https:", "http:"), url.replace("taobao.com", "taobao.com.fake"),
                  url + "&current=1", QIANNIU_HOME_URL, products_url(1)):
        assert not is_products_page(other, 2)
    assert validate_publish_url(copy_product_url("1234567890123456789")) == "1234567890123456789"
    for value in (12345, "01", "12&foo=3", "12\n", "123４", "", None):
        with pytest.raises(ValueError):
            copy_product_url(value)


def test_manager_only_exposes_visible_unambiguous_rows_for_the_requested_page(browser):
    context = browser.new_context(offline=True)
    page = context.new_page()
    page.route("**/*", lambda route: route.fulfill(body="<body></body>", content_type="text/html"))
    try:
        page.goto(products_url(2))
        page.set_content("""
          <aside><div data-item-id="987"><span class="item-title">广告</span></div></aside>
          <div hidden data-item-id="876"><span class="item-title">隐藏</span></div>
          <table><tbody>
            <tr><td><a href="https://item.taobao.com/item.htm?id=1234567890123456789">积木 &amp; 模型</a></td></tr>
            <tr><td><a href="https://detail.tmall.com/item.htm?id=1234567890123456789">重复</a></td></tr>
            <tr><td><a href="https://item.taobao.com.invalid/item.htm?id=666">伪造链接</a></td></tr>
            <tr data-item-id="321"><td><a href="https://item.taobao.com/item.htm?id=444">冲突</a></td></tr>
            <tr><td><div class="itemTitle">花瓶</div>商品ID：123</td></tr>
          </tbody></table>
          <div class="ant-pagination-item-active">1</div><button title="下一页">下一页</button>""")
        assert scan_products(page, 2) is None
        page.locator(".ant-pagination-item-active").evaluate("el => el.textContent = '2'")
        assert scan_products(page, 2) == {"items": [
            {"id": "1234567890123456789", "title": "积木 & 模型"}, {"id": "123", "title": "花瓶"}],
            "has_more": True}
        page.locator("button").evaluate("el => el.disabled = true")
        assert not scan_products(page, 2)["has_more"]
        page.set_content("<p>页面加载中</p>")
        assert scan_products(page, 2) is None
        page.set_content('<div class="next-table-empty">暂无商品</div>')
        assert scan_products(page, 2) == {"items": [], "has_more": False}
    finally:
        context.close()


@pytest.mark.parametrize("home,manager", [("甲", "甲"), ("乙", "甲"), ("甲", "乙")])
def test_read_only_manager_checks_login_and_shop_before_and_after(browser, monkeypatch, home, manager):
    context = browser.new_context(offline=True)
    calls, stages = [], []
    config = PipelineConfig(qianniu_shop_name="甲", browser_executable_path=str(DEFAULT_BROWSER))
    adapter = QianniuDraftAdapter(config, threading.Event())
    monkeypatch.setattr(adapter, "new_page", context.new_page)
    monkeypatch.setattr("xianyu_pipeline.qianniu_browser.SHOP_SCAN_INTERVAL_MS", 50)

    def respond(route):
        calls.append((route.request.method, route.request.url))
        if route.request.url == QIANNIU_HOME_URL:
            html = f"""<input type="password"><script>setTimeout(() =>
                document.body.innerHTML = '<header data-shop-name="{home}">店铺</header>', 200)</script>"""
        else:
            html = f"""<header data-shop-name="{manager}">店铺</header>
              <div data-item-id="666"><span class="item-title">模型</span></div>
              <button onclick="fetch('/submit')">保存</button>"""
        route.fulfill(content_type="text/html; charset=utf-8", body=html)

    context.route("**/*", respond)
    try:
        if home == manager == "甲":
            assert read_products(adapter, 1, stages.append)["items"] == [{"id": "666", "title": "模型"}]
        else:
            with pytest.raises(ValueError, match="店铺"):
                read_products(adapter, 1, stages.append)
        assert "waiting" in stages and stages[-1] == "reading"
        assert calls == [("GET", QIANNIU_HOME_URL)] + ([("GET", products_url(1))] if home == "甲" else [])
        adapter.stop_event.set()
        with pytest.raises(DownloadCancelled):
            read_products(adapter, 1, stages.append)
    finally:
        context.close()
