"""Read-only template candidates from the seller's own product manager."""
from __future__ import annotations

import re
import time
from urllib.parse import parse_qs, urlsplit

from .browser_download import DownloadCancelled
from .qianniu_shop import QIANNIU_HOME_URL, ShopDetector, page_login_state, seller_page
from .qianniu_warehouse import PUBLISH_HOST, PUBLISH_PATH


PRODUCTS_PATH = "/home.htm/SellManage/all"
PAGE_SIZE = 20
PAGE_LIMIT = 500
ITEM_ID = re.compile(r"[1-9][0-9]{1,23}")


def products_url(page: int) -> str:
    if type(page) is not int or not 1 <= page <= PAGE_LIMIT:
        raise ValueError("商品列表页码无效")
    return f"https://myseller.taobao.com{PRODUCTS_PATH}?current={page}&pageSize={PAGE_SIZE}"


def copy_product_url(item_id: str) -> str:
    if not isinstance(item_id, str) or not ITEM_ID.fullmatch(item_id):
        raise ValueError("模板商品 ID 无效")
    return f"https://{PUBLISH_HOST}{PUBLISH_PATH}?copyItem=true&itemId={item_id}"


def is_products_page(url, number):
    if not seller_page(url):
        return False
    parsed = urlsplit(url)
    return (parsed.hostname == "myseller.taobao.com"
            and parsed.path.rstrip("/").lower() == PRODUCTS_PATH.lower()
            and parse_qs(parsed.query, keep_blank_values=True).get("current", ["1"]) == [str(number)])


# Never read arbitrary item links from the workbench home, ads or recommendations.
# Require a product row and an unambiguous ID. Keep IDs as strings throughout.
DOM_PRODUCTS = r"""() => {
  const visible = el => el.getClientRects().length && getComputedStyle(el).visibility !== "hidden";
  const text = el => (el?.innerText || "").replace(/\s+/g, " ").trim();
  const rows = [], idPattern = /^[1-9][0-9]{1,23}$/;
  const active = [...document.querySelectorAll('.next-pagination-item.next-current, .ant-pagination-item-active, [aria-current="page"]')].find(visible);
  if ([...document.querySelectorAll('.next-loading-tip, .ant-spin-spinning, [aria-busy="true"]')].some(visible))
    return {rows, empty: false, more: null};
  const selectors = 'tbody tr, [role="row"], .next-table-row, [data-item-id], [data-itemid], [data-row-key]';
  for (const row of document.querySelectorAll(selectors)) {
    if (!visible(row) || row.closest('aside,nav,header,[class*="recommend" i],[class*="advert" i]')) continue;
    const ids = new Set();
    const add = value => { if (idPattern.test(value || "")) ids.add(value); };
    add(row.getAttribute('data-item-id'));
    add(row.getAttribute('data-itemid'));
    let title = "";
    for (const link of row.querySelectorAll('a[href]')) {
      if (!visible(link)) continue;
      let url;
      try { url = new URL(link.href); } catch { continue; }
      if (url.protocol !== "https:" || url.username || url.password || url.port) continue;
      if (['item.taobao.com', 'detail.tmall.com'].includes(url.hostname) && url.pathname === '/item.htm') {
        for (const id of url.searchParams.getAll('id')) add(id);
        title ||= (link.title || text(link) || link.querySelector('img')?.alt || "").trim();
      } else if (url.hostname === 'item.upload.taobao.com' && url.pathname === '/sell/v2/publish.htm') {
        for (const id of url.searchParams.getAll('itemId')) add(id);
      }
    }
    for (const m of row.innerText.matchAll(/(?:^|\s)(?:商品|宝贝)?\s*ID\s*[:：]\s*([1-9]\d{1,23})(?!\d)/gi)) add(m[1]);
    const name = row.querySelector('[data-item-title], [class*="itemTitle" i], [class*="item-title" i], [class*="goodsTitle" i], [class*="productTitle" i]');
    if (name && visible(name)) title ||= (name.getAttribute('data-item-title') || name.title || text(name)).trim();
    if (ids.size === 1 && title && title.length <= 200) rows.push({id: [...ids][0], title});
    if (rows.length >= 100) break;
  }
  const next = [...document.querySelectorAll('.next-pagination-item.next-next, .next-pagination-item.next-pagination-item-next, .ant-pagination-next, [aria-label="下一页"], [title="下一页"]')].find(visible);
  const empty = [...document.querySelectorAll('.next-table-empty, .ant-empty, [class*="empty" i], td')].some(el =>
    visible(el) && /^(?:暂无|没有|未找到|没有找到)(?:相关|符合条件的)?(?:数据|商品|宝贝|记录|搜索结果)[！。！!]*$/.test(text(el)));
  return {rows, empty, current: text(active), more: next ? !next.matches(':disabled,[disabled],[aria-disabled="true"],[class*="disabled"]') : null};
}"""


def scan_products(page, number):
    """Ignore frames outside seller origins and reject ambiguous rows or page changes."""
    if not is_products_page(page.url, number):
        return None
    entries, empty, more = {}, False, None
    for frame in page.frames:
        if not seller_page(frame.url):
            continue
        if frame != page.main_frame and not frame.frame_element().is_visible():
            continue
        data = frame.evaluate(DOM_PRODUCTS)
        if (data["rows"] or data["empty"]) and data.get("current", "").isdigit() and int(data["current"]) != number:
            return None
        for row in data["rows"]:
            identity, title = row["id"], row["title"].strip()
            if ITEM_ID.fullmatch(identity) and title and len(title) <= 200 and all(ord(c) >= 32 for c in title):
                entries.setdefault(identity, title)
        empty |= data["empty"]
        if data["more"] is not None:
            more = data["more"]
    if (not entries and not empty) or not is_products_page(page.url, number):
        return None
    return {"items": [{"id": key, "title": value} for key, value in entries.items()],
            "has_more": number < PAGE_LIMIT and bool(entries) and (len(entries) >= PAGE_SIZE if more is None else more)}


def read_products(adapter, number, on_stage):
    """Use the same dedicated Qianniu session to verify the shop and open its product manager."""
    from playwright.sync_api import Error
    expected = adapter.config.qianniu_shop_name.strip()
    url = products_url(number)
    adapter.check_stop()
    page = adapter.new_page()
    context = page.context
    detector = ShopDetector()
    context.on("requestfinished", detector.request_finished)

    def wait_for_identity():
        candidates = adapter.wait_for_shop(context, detector, lambda progress: on_stage(
            "waiting" if progress["stage"] == "waiting" else "reading"))
        if len(candidates) != 1 or candidates[0]["name"] != expected:
            raise ValueError("千牛登录店铺与目标店铺不一致或不唯一，请重新识别并确认店铺")
        return candidates[0]["shop_id"]

    def open_manager():
        adapter.check_stop()
        # A QR login can complete in a new tab and close the original one.
        target = next((p for p in reversed(context.pages) if not p.is_closed() and seller_page(p.url)), None)
        if target is None:
            raise DownloadCancelled("千牛窗口已关闭")
        detector.responses.clear()
        target.goto(url, wait_until="domcontentloaded", timeout=45000)
        return target

    try:
        for tab in context.pages:
            if tab != page and tab.url == "about:blank":
                tab.close()
        page.goto(QIANNIU_HOME_URL, wait_until="domcontentloaded", timeout=45000)
        shop_id = wait_for_identity()
        page = open_manager()
        deadline = time.monotonic() + 25
        retried = False
        previous = None
        while time.monotonic() < deadline:
            adapter.check_stop()
            if page.is_closed():
                raise DownloadCancelled("千牛窗口已关闭")
            if page_login_state(page) == "waiting":
                if retried:
                    raise ValueError("商品管理需要重新登录，请在千牛确认店铺后重试")
                on_stage("waiting")
                current_id = wait_for_identity()
                if shop_id and current_id and shop_id != current_id:
                    raise ValueError("登录店铺已变化，请重新确认店铺")
                page = open_manager()
                deadline, previous, retried = time.monotonic() + 25, None, True
                continue
            current = scan_products(page, number)
            if current is not None and current == previous:
                identities = detector.scan([page])
                # Some layouts only show the account name on the home page.
                if not identities:
                    page.goto(QIANNIU_HOME_URL, wait_until="domcontentloaded", timeout=45000)
                    current_id = wait_for_identity()
                elif len(identities) == 1 and identities[0]["name"] == expected:
                    current_id = identities[0]["shop_id"]
                else:
                    raise ValueError("读取期间千牛店铺发生变化，请重新确认店铺")
                if shop_id and current_id and shop_id != current_id:
                    raise ValueError("读取期间千牛店铺发生变化，请重新确认店铺")
                adapter.check_stop()
                return current
            previous = current
            page.wait_for_timeout(600)
        raise ValueError("未识别到千牛商品列表，请检查商品管理权限，或手动粘贴复制商品页链接")
    except Error as exc:
        adapter.check_stop()
        if page.is_closed():
            raise DownloadCancelled("千牛窗口已关闭") from exc
        raise ValueError("千牛商品管理页面读取失败，请重新登录或手动粘贴复制商品页链接") from exc
