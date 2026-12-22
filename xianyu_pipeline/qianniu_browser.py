"""Visible, explicitly mapped Qianniu draft saving with receipt verification."""
from __future__ import annotations

import re
import logging
import math
import time
from contextlib import ExitStack
from pathlib import Path

from .browser_download import DownloadCancelled
from .browser_profiles import launch_browser_context
from .product_drafts import missing_fields, validate_qianniu_url
from .qianniu_shop import QIANNIU_HOME_URL, ShopDetector, login_page
from .runtime import validate_browser_path

LOGIN_WAIT_SECONDS = 300
SHOP_DETECTION_SECONDS = 30
SHOP_SCAN_INTERVAL_MS = 750


class QianniuSavePending(RuntimeError):
    """The save click may have reached the platform; do not create again."""


class QianniuSessionError(RuntimeError):
    """The entire batch needs the seller to restore the browser or shop."""


def draft_save_succeeded(text: str) -> bool:
    # A nearby “成功” may refer to an image upload, or be part of “未保存成功”.
    message = re.sub(r"\s+", "", text).rstrip("。！!")
    return re.fullmatch(
        r"(?:商品|宝贝)?(?:"
        r"草稿已?(?:保存成功|成功保存)"
        r"|保?存[为至到入]?草稿箱?成功"
        r"|已?成功保?存[为至到入]?草稿箱?"
        r")", message,
    ) is not None


def template_issues(config) -> dict[str, str]:
    """Report only template requirements, without opening or probing a browser."""
    issues = {}
    warehouse = config.qianniu_save_target == "warehouse"
    if not config.qianniu_publish_url:
        issues["url"] = "淘宝复制商品页链接" if warehouse else "千牛商品发布页链接"
    elif warehouse:
        from .qianniu_warehouse import validate_publish_url
        try:
            validate_publish_url(config.qianniu_publish_url)
        except ValueError:
            issues["url"] = "有效的淘宝复制商品页链接（不能用原商品编辑链接）"
    required = {"shop", "title", "price", "stock", "category", "description", "images", "save", "success"}
    if not warehouse and any(not config.qianniu_form_selectors.get(key, "").strip() for key in required):
        issues["selectors"] = "千牛草稿箱页面控件"
    return issues


def validate_adapter(config):
    if not config.qianniu_shop_name.strip():
        raise ValueError("请先登录千牛识别并确认目标店铺，或在发布模板中填写店铺名称")
    validate_browser_path(config.browser_executable_path)
    issues = template_issues(config)
    if issues:
        raise ValueError("请在发布模板中补充：" + "、".join(issues.values()))
    validate_qianniu_url(config.qianniu_publish_url, required=True)


def validate_category_source(config):
    if not config.qianniu_shop_name.strip():
        raise ValueError("请先确认目标店铺，或手动填写店铺名称")
    if not config.qianniu_publish_url:
        raise ValueError("请先填写淘宝复制商品页链接或千牛商品发布页链接")
    validate_qianniu_url(config.qianniu_publish_url, required=True)
    if config.qianniu_save_target == "warehouse":
        from .qianniu_warehouse import validate_publish_url
        validate_publish_url(config.qianniu_publish_url)
    elif not all(config.qianniu_form_selectors.get(key, "").strip() for key in ("shop", "category")):
        raise ValueError("请先在千牛页面适配中配置店铺和类目下拉框（shop、category），或手动填写类目")
    validate_browser_path(config.browser_executable_path)


class QianniuDraftAdapter:
    def __init__(self, config, stop_event):
        self.config, self.stop_event = config, stop_event
        self._stack = self._context = None
        self.on_submission = None

    def __enter__(self):
        self._stack = ExitStack()
        return self

    def __exit__(self, *exc):
        try:
            self._stack.close()
        except Exception:
            logging.warning("千牛窗口清理未完成，保留已取得的保存结果", exc_info=True)
        finally:
            self._stack = self._context = None

    def new_page(self):
        from playwright.sync_api import sync_playwright
        try:
            if self._context is None:
                playwright = self._stack.enter_context(sync_playwright())
                self._context = launch_browser_context(
                    playwright, self.config.qianniu_browser_profile, self.config.browser_executable_path,
                    headless=False, accept_downloads=False,
                    block_service_workers=self.config.qianniu_save_target == "warehouse")
                self._stack.callback(self._context.close)
            # Keep the initial tab alive between products; never reuse an edited form.
            return self._context.new_page()
        except Exception as exc:
            raise QianniuSessionError("千牛浏览器不可用，已停止本批保存，请检查登录窗口") from exc

    def check_stop(self):
        if self.stop_event.is_set():
            raise DownloadCancelled("千牛操作已停止")

    def read_categories(self):
        """Read the selected copy template or the configured publisher's native options only."""
        from playwright.sync_api import Error
        from .qianniu_warehouse import TaobaoWarehouseAdapter
        validate_category_source(self.config)
        self.check_stop()
        page = self.new_page()
        try:
            page.goto(self.config.qianniu_publish_url, wait_until="domcontentloaded", timeout=45000)
            self.check_stop()
            if login_page(page.url):
                raise QianniuSessionError("请先登录千牛并确认店铺，再读取类目")
            shop = self.config.qianniu_shop_name.strip()
            if self.config.qianniu_save_target == "warehouse":
                adapter = TaobaoWarehouseAdapter(self.config, self.stop_event)
                adapter.assert_template(page.url)
                adapter.assert_shop(page, {"shop_name": shop})
                items = [adapter.current_category(page)]
                adapter.assert_template(page.url)
                adapter.assert_shop(page, {"shop_name": shop})
            else:
                validate_qianniu_url(page.url, required=True)
                selectors = self.config.qianniu_form_selectors
                seller = page.locator(selectors["shop"])
                if seller.inner_text(timeout=15000).strip() != shop:
                    raise QianniuSessionError("发布页店铺与目标店铺不一致，请核对登录账号")
                field = page.locator(selectors["category"])
                field.wait_for(timeout=15000)
                if field.evaluate("el => el.tagName") != "SELECT":
                    raise ValueError("该发布页没有标准类目下拉框，请手动填写类目")
                options = field.locator("option:enabled:not([hidden]):not([value=''])")
                options.first.wait_for(state="attached", timeout=10000)
                labels = options.evaluate_all("els => els.length > 1000 ? [] : els.map(el => el.label)")
                items = [label for label in labels if 0 < len(label) <= 200 and label == label.strip()
                         and not label.startswith("请选择") and all(ord(c) >= 32 for c in label)]
                if not items:
                    raise ValueError("类目列表为空或过长，请在千牛中核对并手动填写")
                if len(set(items)) != len(items):
                    raise ValueError("发布页有同名类目，无法唯一确定，请在千牛核对类目路径")
                validate_qianniu_url(page.url, required=True)
                if seller.inner_text(timeout=5000).strip() != shop:
                    raise QianniuSessionError("读取期间店铺发生变化，请重新确认店铺")
            self.check_stop()
            return items
        except Error as exc:
            self.check_stop()
            raise ValueError("无法读取淘宝类目，请检查登录状态、发布页地址和类目控件，或手动填写") from exc
        finally:
            if not page.is_closed():
                page.close()

    def login(self, on_status=None):
        self.check_stop()
        validate_browser_path(self.config.browser_executable_path)
        url = self.config.qianniu_publish_url or QIANNIU_HOME_URL
        validate_qianniu_url(url, required=True)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            context = launch_browser_context(playwright, self.config.qianniu_browser_profile,
                                             self.config.browser_executable_path, headless=False,
                                             accept_downloads=False)
            try:
                detector = ShopDetector(self.config.qianniu_form_selectors.get("shop", ""))
                context.on("requestfinished", detector.request_finished)
                page = context.pages[0] if context.pages else context.new_page()
                if on_status:
                    on_status({"stage": "waiting", "candidates": [], "error": ""})
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                return self.wait_for_shop(context, detector, on_status)
            finally:
                try:
                    context.close()
                except Exception:
                    logging.warning("千牛登录窗口关闭未完成", exc_info=True)

    def wait_for_shop(self, context, detector, on_status=None):
        from playwright.sync_api import Error

        started = time.monotonic()
        login_deadline = started + LOGIN_WAIT_SECONDS
        recognition_deadline = None
        previous, last_progress = [], None
        while time.monotonic() < login_deadline:
            self.check_stop()
            pages = [item for item in context.pages if not item.is_closed()]
            if not pages:
                raise DownloadCancelled("千牛登录窗口已关闭，店铺识别已停止")
            stage = detector.login_state(pages)
            candidates = [] if stage == "waiting" else detector.scan(pages)
            now = time.monotonic()
            if stage == "waiting":
                recognition_deadline = None
            elif stage == "recognizing" or candidates:
                if recognition_deadline is None:
                    recognition_deadline = min(now + SHOP_DETECTION_SECONDS, login_deadline)
                    logging.info("千牛页面已打开，开始识别店铺，最多等待 %d 秒", SHOP_DETECTION_SECONDS)
            if candidates and candidates == previous:
                logging.info("千牛店铺识别完成，耗时 %.1f 秒", now - started)
                if on_status:
                    on_status({"stage": "detected", "candidates": candidates, "error": "", "remaining_seconds": 0})
                return candidates
            previous = candidates
            if recognition_deadline is not None:
                stage = "recognizing"
                if now >= recognition_deadline:
                    raise ValueError(
                        f"千牛页面已打开，但 {SHOP_DETECTION_SECONDS} 秒内未识别到店铺名称。"
                        "请手动填写店铺名称，或配置店铺名称控件后重试")
            remaining = math.ceil(max(0, (recognition_deadline or login_deadline) - now))
            progress = (stage, remaining)
            if on_status and progress != last_progress:
                on_status({"stage": stage, "candidates": [], "error": "", "remaining_seconds": remaining})
            if last_progress is None or last_progress[0] != stage:
                if stage == "waiting":
                    logging.info("千牛仍显示登录页面，等待在本次打开的窗口中完成登录")
                elif stage == "loading":
                    logging.info("正在等待千牛页面加载")
            last_progress = progress
            try:
                pages[0].wait_for_timeout(SHOP_SCAN_INTERVAL_MS)
            except Error:
                self.check_stop()
                if not pages[0].is_closed():
                    raise
        raise ValueError("等待千牛登录超时（5 分钟）。请在程序打开的千牛窗口完成登录后重试")

    def save(self, row: dict, images: list[Path]):
        if self._stack is None:
            with self:
                return self.save(row, images)
        self.check_stop()
        validate_adapter(self.config)
        if missing_fields(row, require_shop=True):
            raise ValueError("请补充：" + "、".join(missing_fields(row, require_shop=True)))
        if row["shop_name"] != self.config.qianniu_shop_name.strip():
            raise ValueError("草稿所属店铺与当前发布模板不一致")
        if len(images) != len(row["image_indices"]) or not all(path.is_file() for path in images):
            raise ValueError("所选商品图片缺失，请重新整理资料")
        page = self.new_page()
        try:
            page.goto(self.config.qianniu_publish_url, wait_until="domcontentloaded", timeout=45000)
            if login_page(page.url):
                raise QianniuSessionError("千牛登录已失效，请重新登录后继续")
            return self.fill_and_save(page, row, images)
        finally:
            try:
                page.close()
            except Exception:
                logging.warning("千牛商品页面关闭未完成", exc_info=True)

    def fill_and_save(self, page, row, images):
        self.check_stop()
        if self.config.qianniu_save_target == "warehouse":
            from .qianniu_warehouse import TaobaoWarehouseAdapter
            return TaobaoWarehouseAdapter(self.config, self.stop_event, self.on_submission).save(page, row, images)
        selectors = self.config.qianniu_form_selectors

        def unique(name):
            locator = page.locator(selectors[name])
            locator.wait_for(state="attached", timeout=15000)
            if locator.count() != 1:
                raise ValueError("千牛页面控件不唯一：" + name)
            return locator

        validate_qianniu_url(page.url, required=True)
        shop = unique("shop")
        if shop.inner_text(timeout=5000).strip() != row["shop_name"]:
            raise QianniuSessionError("当前千牛店铺与草稿目标不一致，请核对登录账号")
        for name in ("title", "price", "stock", "category", "description"):
            self.check_stop()
            control = unique(name)
            value = str(row[name])
            if control.evaluate("(el) => el.tagName") == "SELECT":
                control.select_option(label=value, timeout=10000)
                actual = control.locator("option:checked").evaluate("el => el.label")
            else:
                control.fill(value, timeout=10000)
                actual = control.evaluate("(el) => el.isContentEditable ? el.innerText : el.value")
            if str(actual).strip() != value.strip():
                raise ValueError("千牛字段回读不一致：" + name)
        image_input = unique("images")
        image_input.set_input_files([str(path) for path in images], timeout=15000)
        button = unique("save")
        if not re.fullmatch(r"(?:存为|保存为|保存)草稿", button.inner_text(timeout=5000).strip()):
            raise ValueError("目标按钮未确认为保存草稿，已停止自动操作")
        receipt = page.locator(selectors["success"])
        if receipt.is_visible():
            raise ValueError("页面已存在保存回执，请核对已有草稿")
        self.check_stop()
        validate_qianniu_url(page.url, required=True)
        try:
            # A failed click can still have reached the server.
            button.click(timeout=15000)
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                if receipt.is_visible():
                    text = receipt.inner_text(timeout=2000).strip()
                    if draft_save_succeeded(text):
                        validate_qianniu_url(page.url, required=True)
                        return {"remote_url": page.url, "confirmed_by": "receipt"}
                    if "草稿" in text and re.search(r"失败|未保存成功|未能保存|不成功|无法保存", text):
                        raise RuntimeError("千牛提示草稿保存未成功")
                self.check_stop()
                page.wait_for_timeout(250)
            raise RuntimeError("未取得新的草稿保存成功回执")
        except Exception as exc:
            raise QianniuSavePending("保存结果待确认，请先在千牛核对，避免重复创建：" + str(exc)) from exc
