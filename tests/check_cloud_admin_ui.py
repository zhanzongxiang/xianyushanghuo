"""Real loopback administrator flows at desktop, mobile and narrow widths.

Uses isolated SQLite/configuration and fixture credentials. Never connects to
production, Telegram or Quark. Screenshots are kept in tests/artifacts.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import tempfile

import httpx
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_cloud_admin import PASSWORD, running_gateway
from test_cloud_gateway import payload
from test_cloud_shared import SYNC_PASSWORD, NEW_PASSWORD

ARTIFACTS = ROOT / "tests" / "artifacts"


def no_overflow(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")


def check_shared(page, cloud, name):
    old_code = cloud.store.issue("customer_fixture")
    page.locator("#shared-workspace").fill("customer_fixture")
    page.locator("#shared-password").fill(SYNC_PASSWORD)
    page.locator("#shared-confirm").fill(NEW_PASSWORD)
    page.locator("#save-shared").click()
    page.wait_for_function("() => document.getElementById('error').textContent.includes('不一致')")
    assert not cloud.store.shared_status()["configured"]
    page.locator("#shared-password").fill(PASSWORD)
    page.locator("#shared-confirm").fill(PASSWORD)
    page.locator("#save-shared").click()
    page.wait_for_function("() => document.getElementById('error').textContent.includes('管理员')")
    assert not cloud.store.shared_status()["configured"]
    page.locator("#shared-password").fill(SYNC_PASSWORD)
    page.locator("#shared-confirm").fill(SYNC_PASSWORD)
    def fail_save(route):
        if route.request.method == "POST":
            route.fulfill(status=503, json={"message": "测试保存失败"})
        else:
            route.continue_()
    page.route("**/admin/api/shared-sync", fail_save)
    page.locator("#save-shared").click()
    page.wait_for_function("() => document.getElementById('error').textContent.includes('保存失败')")
    assert page.locator("#shared-password").input_value() == SYNC_PASSWORD
    assert page.locator("#shared-workspace").input_value() == "customer_fixture"
    page.unroute("**/admin/api/shared-sync", fail_save)
    page.locator("#save-shared").click()
    page.wait_for_function("() => document.getElementById('shared-status').textContent.includes('已启用')")
    assert page.locator("#legacy-management").is_hidden()
    assert page.locator("#shared-workspace").get_attribute("readonly") is not None
    assert page.locator("#shared-url").input_value() == cloud.url
    assert page.locator("#shared-password").input_value() == ""
    assert page.locator("#shared-confirm").input_value() == ""
    with httpx.Client(base_url=cloud.url, trust_env=False) as client:
        def health(password):
            return client.get("/v1/health", headers={"Authorization": "Bearer " + password})
        assert health(old_code).status_code == 401
        assert health(SYNC_PASSWORD).status_code == 200
        page.locator("#shared-password").fill(NEW_PASSWORD)
        page.locator("#shared-confirm").fill(NEW_PASSWORD)
        page.locator("#refresh-shared").click()
        page.wait_for_function("() => !document.getElementById('refresh-shared').disabled")
        assert page.locator("#shared-password").input_value() == NEW_PASSWORD
        assert "1 / 0" in page.locator("#shared-usage").inner_text()
        page.locator("#shared-confirm").press("Enter")
        page.wait_for_function("() => document.getElementById('shared-password').value === ''")
        assert health(SYNC_PASSWORD).status_code == 401
        assert health(NEW_PASSWORD).status_code == 200
        page.locator("#toggle-shared").click()
        page.wait_for_function("() => document.getElementById('shared-status').textContent.includes('已停用')")
        assert health(NEW_PASSWORD).status_code == 401
        assert health(old_code).status_code == 401
        page.locator("#toggle-shared").click()
        page.wait_for_function("() => document.getElementById('shared-status').textContent.includes('已启用')")
        assert health(NEW_PASSWORD).status_code == 200
    page.reload()
    page.wait_for_function("() => document.getElementById('shared-status').textContent.includes('已启用')")
    assert page.locator("#legacy-management").is_hidden()
    assert page.locator("#shared-password").input_value() == ""
    assert page.evaluate("localStorage.length + sessionStorage.length") == 0
    no_overflow(page)
    page.screenshot(path=str(ARTIFACTS / f"cloud-shared-{name}.png"), full_page=True)


def check(browser, size, name):
    errors = []
    with tempfile.TemporaryDirectory(prefix="xianyu-admin-ui-") as directory, running_gateway(Path(directory)) as cloud:
        context = browser.new_context(viewport=size, reduced_motion="reduce")
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=cloud.url)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(cloud.url + "/admin/")
        page.wait_for_url("**/admin/login")
        page.locator("#username").fill("admin")
        page.locator("#password").fill("wrong-password-1234")
        page.locator("#login").click()
        page.wait_for_function("() => document.getElementById('error').textContent.includes('错误')")
        assert page.locator("#password").input_value() == ""
        no_overflow(page)
        page.locator("#password").fill(PASSWORD)
        page.locator("#password").press("Enter")
        page.wait_for_url("**/admin/")
        page.locator("#empty").wait_for(state="visible")
        assert page.locator("#total").inner_text() == "0"
        label = '客户甲 <img src=x onerror="alert(1)"> · 办公电脑'
        page.locator("#grant-label").fill(label)
        page.locator("#grant-workspace").fill("customer_fixture")
        # A creation failure retains the form and permits an explicit retry.
        def fail_issue(route):
            if route.request.method == "POST":
                route.fulfill(status=503, json={"message": "测试服务暂时不可用"})
            else:
                route.continue_()
        page.route("**/admin/api/grants", fail_issue)
        page.locator("#issue").click()
        page.wait_for_function("() => document.getElementById('error').textContent.includes('暂时不可用')")
        assert page.locator("#grant-label").input_value() == label
        assert not page.locator("#issued-dialog").is_visible()
        page.unroute("**/admin/api/grants", fail_issue)
        page.locator("#issue").click()
        page.locator("#issued-dialog").wait_for(state="visible")
        code = page.locator("#issued-code").input_value()
        assert len(code) >= 48
        assert page.locator("#issued-url").input_value() == cloud.url
        page.locator("#copy-issued").click()
        page.wait_for_function("() => document.getElementById('copy-result').textContent.includes('已复制')")
        assert code in page.evaluate("navigator.clipboard.readText()")
        no_overflow(page)
        page.keyboard.press("Escape")
        page.locator("#issued-dialog").wait_for(state="hidden")
        page.wait_for_function("() => document.getElementById('issued-code').value === ''")
        assert page.locator("#issued-code").input_value() == ""
        page.locator(".admin-grant").wait_for()
        assert page.locator(".admin-grant h3").inner_text() == label
        assert page.locator(".admin-grant img").count() == 0
        assert code not in page.locator("main").inner_text()
        assert page.evaluate("localStorage.length + sessionStorage.length") == 0
        with httpx.Client(base_url=cloud.url, headers={"Authorization": "Bearer " + code}, trust_env=False) as native:
            assert native.get("/v1/health").status_code == 200
            assert native.post("/v1/sync", json=payload("customer_fixture")).status_code == 200
            page.locator("#refresh").click()
            page.wait_for_function("() => document.getElementById('used').textContent === '1'")
            assert "2 / 1" in page.locator(".admin-grant").inner_text()
            page.locator('[data-action="toggle"]').click()
            page.wait_for_function("() => document.getElementById('disabled').textContent === '1'")
            assert native.get("/v1/health").status_code == 401
            page.locator("#status").select_option("enabled")
            page.locator("#empty").wait_for(state="visible")
            page.locator("#status").select_option("disabled")
            assert page.locator(".admin-grant").count() == 1
            page.locator("#search").fill("not-found")
            page.locator("#empty").wait_for(state="visible")
            page.locator("#search").fill("客户甲")
            page.locator('[data-action="delete"]').click()
            page.locator("#delete-dialog").wait_for(state="visible")
            assert page.locator("#cancel-delete").evaluate("el => document.activeElement === el")
            page.keyboard.press("Escape")
            page.locator("#delete-dialog").wait_for(state="hidden")
            assert page.locator('[data-action="delete"]').evaluate("el => document.activeElement === el")
            page.locator("#status").select_option("all")
            page.locator('[data-action="toggle"]').click()
            page.wait_for_function("() => document.getElementById('disabled').textContent === '0'")
            assert native.get("/v1/health").status_code == 200
            # Failed list refresh preserves unsaved generation fields and current list.
            page.locator("#grant-label").fill("尚未保存的新客户")
            def fail_list(route):
                route.fulfill(status=503, json={"message": "测试读取失败，请重试"})
            page.route("**/admin/api/grants", fail_list)
            page.locator("#refresh").click()
            page.wait_for_function("() => document.getElementById('error').textContent.includes('读取失败')")
            assert page.locator(".admin-grant").count() == 1
            assert page.locator("#grant-label").input_value() == "尚未保存的新客户"
            page.unroute("**/admin/api/grants", fail_list)
            page.locator("#refresh").click()
            page.wait_for_function("() => document.getElementById('loading').hidden")
            no_overflow(page)
            page.screenshot(path=str(ARTIFACTS / f"cloud-admin-{name}.png"), full_page=True)
            page.locator('[data-action="delete"]').click()
            page.locator("#confirm-delete").click()
            page.locator("#delete-dialog").wait_for(state="hidden")
            page.wait_for_function("() => document.getElementById('total').textContent === '0'")
            assert native.get("/v1/health").status_code == 401
        check_shared(page, cloud, name)
        page.locator("#logout").click()
        page.wait_for_url("**/admin/login")
        assert page.request.get(cloud.url + "/admin/api/grants").status == 401
        assert not errors, errors
        context.close()
        print(f"{name}: legacy grants, shared password setup, errors, rotation, usage, toggle, reload, logout passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path, default=Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"))
    args = parser.parse_args()
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(args.browser), headless=True)
        try:
            for name, size in (("desktop", {"width": 1360, "height": 880}), ("mobile", {"width": 390, "height": 844}),
                               ("narrow", {"width": 320, "height": 720})):
                check(browser, size, name)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
