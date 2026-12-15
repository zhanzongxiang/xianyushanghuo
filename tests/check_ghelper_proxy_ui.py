"""Offline automatic Telegram routing and responsive settings regression."""
from __future__ import annotations

import argparse
from pathlib import Path

import check_channel_picker_ui as harness


def check_view(page, fixture, origin, label, unique):
    errors, calls, held = [], [], []
    fixture.config.update(telegram_proxy_mode="manual", telegram_ghelper_profile="",
                          telegram_api_proxy_url="socks5://127.0.0.1:7890")
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/api/**", fixture.route)

    def check(route):
        calls.append(route.request.post_data_json)
        held.append(route)

    page.route("**/api/telegram-proxy-check", check)
    page.goto(origin + "/?view=settings")
    page.wait_for_function("!document.getElementById('save-config').disabled")
    assert not calls and page.locator("#ghelper-fields").is_visible()
    assert page.locator("#telegram_proxy_mode").count() == 0
    assert page.locator("#telegram-manual-proxy-field").is_visible()
    assert "延迟最低优先" in page.locator("#ghelper-status").inner_text()
    page.locator("#ghelper-check").click()
    page.wait_for_timeout(100)
    assert held and page.locator("#ghelper-check").is_disabled()
    assert "正在检测" in page.locator("#ghelper-status").inner_text()
    assert not fixture.posts and not fixture.workbench["running"]
    held.pop().fulfill(status=400, json={"message": "线路无法连接，请在插件中切换线路后重试"})
    page.wait_for_function("!document.getElementById('ghelper-check').disabled")
    assert "切换线路" in page.locator("#ghelper-status").inner_text()
    page.locator("#ghelper-check").click()
    page.wait_for_timeout(100)
    assert held
    held.pop().fulfill(json={"connected": True, "selected": "local", "message": "自动选择本地代理（实测延迟最低）",
                            "routes": {"browser": {"connected": True, "elapsed_ms": 1234},
                                       "local": {"connected": True, "elapsed_ms": 100}}})
    page.wait_for_function("!document.getElementById('ghelper-check').disabled")
    assert "自动选择本地代理（实测延迟最低）" in page.locator("#ghelper-status").inner_text()
    assert "本地：可用" in page.locator("#ghelper-status").inner_text()
    page.screenshot(path=str(harness.ARTIFACTS / f"ghelper-{label}-{unique}.png"))
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator("#ghelper-fields").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    assert calls == [{"telegram_ghelper_profile": "", "telegram_api_proxy_url": "socks5://127.0.0.1:7890"}] * 2
    page.locator("#save-config").click()
    page.wait_for_function("document.getElementById('config-dirty').textContent === ''")
    assert fixture.config["telegram_proxy_mode"] == "auto"
    assert fixture.config["telegram_api_proxy_url"] == "socks5://127.0.0.1:7890"
    page.reload()
    page.wait_for_function("!document.getElementById('save-config').disabled")
    assert page.locator("#telegram_proxy_mode").count() == 0
    assert page.locator("#telegram-manual-proxy-field").is_visible()
    assert len(calls) == 2
    page.locator("#ghelper-check").click()
    page.wait_for_timeout(100)
    assert held
    page.locator("#telegram_ghelper_profile").fill("C:\\Browser\\Profile 1")
    held.pop().fulfill(json={"connected": True, "message": "STALE", "nodes": 3, "elapsed_ms": 0})
    page.wait_for_timeout(100)
    assert "STALE" not in page.locator("#ghelper-status").inner_text()
    page.locator("#telegram_api_proxy_url").fill("http://127.0.0.1:8888")
    page.locator("#ghelper-check").click()
    page.wait_for_timeout(100)
    assert held
    held.pop().fulfill(json={"connected": True, "selected": "local", "message": "自动选择本地代理（实测延迟最低）",
                            "routes": {"browser": {"connected": False, "message": "未启用"},
                                       "local": {"connected": True, "elapsed_ms": 100}}})
    page.wait_for_function("!document.getElementById('ghelper-check').disabled")
    assert "自动选择本地代理" in page.locator("#ghelper-status").inner_text()
    page.locator("#telegram_api_proxy_url").fill("socks5://127.0.0.1:7890")
    assert page.locator("#telegram_api_proxy_url").input_value().endswith(":7890")
    page.locator("#ghelper-check").click()
    page.wait_for_timeout(100)
    assert held
    held.pop().fulfill(json={"connected": False, "selected": "", "message": "浏览器与本地代理均不可用",
                            "routes": {"browser": {"connected": False, "stage": "proxy_connect",
                                                   "message": "Ghelper HTTPS 节点拒绝转接（HTTP 400）"},
                                       "local": {"connected": False, "stage": "proxy_connect",
                                                 "message": "无法连接本地代理 127.0.0.1:7890，请在 FlClash 中启用服务并确认端口"}}})
    page.wait_for_function("!document.getElementById('ghelper-check').disabled")
    status = page.locator("#ghelper-status").inner_text()
    assert "HTTP 400" in status and "127.0.0.1:7890" in status
    assert "FlClash" in status
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator("#ghelper-fields").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    page.screenshot(path=str(harness.ARTIFACTS / f"ghelper-errors-{label}-{unique}.png"))
    assert all(path == "/api/config" for path, _ in fixture.posts)
    assert not errors, errors
    print(f"{label}: automatic routing, both channels, retry, save/reload, stale results and layout PASS")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path, required=True)
    args = parser.parse_args()
    harness.BROWSER = args.browser
    harness.check(check_callback=check_view)
