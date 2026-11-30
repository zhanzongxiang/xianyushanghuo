"""Offline acceptance for the channel dropdown and adjacent source actions.

Run: .venv/Scripts/python.exe tests/check_channel_header_ui.py
Uses the channel-picker fixture; no Telegram or cloud account requests run.
"""
from __future__ import annotations

from check_channel_picker_ui import (
    ARTIFACTS, LONG_TITLE, Fixture, assert_no_overflow, check, refresh,
)


def assert_header(page, label: str) -> None:
    assert page.locator(".heading #channel-select").is_visible()
    assert page.locator("#channel-catalog-pane #channel-picker").count() == 0
    assert page.locator("#channel-source-actions").is_visible()
    assert page.locator("#channel-source-actions").evaluate(
        "element => element.previousElementSibling.id === 'scan-channel'")
    for selector in ("#channel-select", "#scan-channel", "#channel-source-actions"):
        box = page.locator(selector).bounding_box()
        assert box and box["x"] >= 0 and box["y"] >= 0, (label, selector, box)
        assert box["x"] + box["width"] <= page.viewport_size["width"] + 1, (label, selector, box)
    scan = page.locator("#scan-channel").bounding_box()
    actions = page.locator("#channel-source-actions").bounding_box()
    assert abs(scan["y"] - actions["y"]) < 2, (label, scan, actions)
    assert scan["x"] + scan["width"] <= actions["x"], (label, scan, actions)
    assert_no_overflow(page, f"{label}: heading overflow")


def choose(page, key: str) -> None:
    page.locator("#channel-select").click()
    page.locator(f"#channel-options [data-channel-key='{key}']").click()
    page.wait_for_function("!document.getElementById('channel-select').disabled")


def check_header(page, fixture: Fixture, origin: str, label: str, unique: str) -> None:
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/api/**", fixture.route)
    page.goto(origin + "/?view=messages")
    page.wait_for_function("!document.getElementById('scan-channel').disabled")
    assert_header(page, label)
    assert page.locator("#channel-open-current").get_attribute("href") == "https://t.me/fixture_saved"
    assert page.locator("#channel-remove-current").is_disabled()
    assert "先切换" in page.locator("#channel-remove-current").get_attribute("title")

    fixture.complete()
    refresh(page, fixture)
    choose(page, "fixture_public")
    assert fixture.saved["active"] == "fixture_public"
    assert LONG_TITLE in page.locator("#channel-select").inner_text()
    assert page.locator("#channel-open-current").get_attribute("href") == "https://t.me/fixture_public"
    assert page.locator("#channel-edit-current").get_attribute("data-channel-key") == "fixture_public"
    assert not any(path in {"/api/channel-scan", "/api/channel-cover", "/api/channel-download"}
                   for path, _ in fixture.posts)
    assert_header(page, label)
    if label == "desktop":
        for width in (1024, 768):
            page.set_viewport_size({"width": width, "height": 880})
            assert_header(page, str(width))
            assert page.locator(".heading").bounding_box()["height"] < 220
        page.set_viewport_size({"width": 1360, "height": 880})

    picker = page.locator("#channel-select")
    picker.click()
    search = page.locator("#channel-picker-search")
    search.fill(LONG_TITLE)
    assert page.locator("#channel-options [data-channel-option]").count() == 1
    page.wait_for_timeout(2300)
    assert search.input_value() == LONG_TITLE
    assert search.evaluate("element => element === document.activeElement")
    assert_no_overflow(page, f"{label}: popup overflow")
    page.screenshot(path=str(ARTIFACTS / f"channel-header-dropdown-{unique}-{label}.png"), full_page=True)
    page.keyboard.press("Escape")
    assert picker.evaluate("element => element === document.activeElement")
    assert page.locator("#channel-picker-panel").is_hidden()
    picker.click()
    page.locator("#page-title").click()
    assert page.locator("#channel-picker-panel").is_hidden()

    page.locator("#channel-edit-current").click()
    page.locator("#channel-editor-name").fill("模型资源频道")
    page.locator("#channel-editor-save").click()
    page.locator("#channel-editor-dialog").wait_for(state="hidden")
    page.wait_for_function("document.getElementById('channel-selected-title').textContent === '模型资源频道'")
    assert fixture.posts[-1] == ("/api/channels/rename", {"key": "fixture_public", "name": "模型资源频道"})
    assert page.locator("#channel-edit-current").evaluate("element => element === document.activeElement")
    page.locator("#scan-channel").click()
    page.locator(".channel-message").wait_for(state="visible")
    assert sum(path == "/api/channel-scan" for path, _ in fixture.posts) == 1
    page.screenshot(path=str(ARTIFACTS / f"channel-header-{unique}-{label}.png"), full_page=True)

    picker.click()
    search.fill("私有素材频道")
    fixture.selection_fails = True
    page.keyboard.press("Enter")
    page.wait_for_function("document.getElementById('errors').textContent.includes('fixture selection failed')")
    assert fixture.saved["active"] == "fixture_public"
    assert page.locator("#channel-open-current").get_attribute("href") == "https://t.me/fixture_public"
    fixture.selection_fails = False
    picker.click()
    search.fill("私有素材频道")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    page.wait_for_function("document.getElementById('channel-selected-title').textContent === '私有素材频道'")
    assert not page.locator("#channel-open-current").get_attribute("href")
    assert page.locator("#channel-open-current").get_attribute("aria-disabled") == "true"

    page.locator("#toggle-channel-manager").click()
    page.locator("#channels-section").wait_for(state="visible")
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#saved-channel-list [data-channel-management='remove'][data-channel-key='fixture_public']").click()
    page.wait_for_function("document.getElementById('saved-channel-count').textContent === '4'")
    page.locator("#toggle-channel-manager").click()
    assert page.locator("#channels-section").is_hidden()
    picker.click()
    assert page.locator("#channel-options [data-channel-key='fixture_public']").count() == 0
    search.fill("missing-channel")
    assert page.locator("#channel-picker-empty").is_visible()
    page.keyboard.press("Escape")

    fixture.workbench.update(running=True, action="telegram-channels-scan", task_id="fixture-busy")
    refresh(page, fixture)
    assert picker.is_disabled()
    assert page.locator("#scan-channel").is_disabled()
    assert page.locator("#channel-edit-current").is_disabled()
    fixture.workbench.update(running=False, action="", task_id="")
    fixture.saved.update(active="", channels=[])
    fixture.config.update(source_channel_url="", source_chat="")
    page.reload()
    page.wait_for_function("document.getElementById('channel-selected-title').textContent === '尚未保存频道'")
    assert picker.is_disabled()
    assert page.locator("#scan-channel").is_disabled()
    assert page.locator("#channel-edit-current").is_disabled()
    assert page.locator("#channel-remove-current").is_disabled()
    assert_no_overflow(page, f"{label}: empty heading overflow")
    if label == "desktop":
        # Simulate a running service retaining the pre-change HTML structure.
        def legacy_markup(route):
            response = route.fetch()
            bootstrap = """(() => {
                const switcher = document.getElementById('channel-header-picker');
                switcher.removeAttribute('id');
                document.getElementById('channel-catalog-pane').prepend(switcher);
                const manager = document.createElement('button');
                manager.dataset.view = 'channels';
                switcher.append(manager);
                const group = document.getElementById('channel-message-actions');
                group.before(document.getElementById('scan-channel'));
                group.remove();
            })();\n"""
            route.fulfill(response=response, body=bootstrap + response.text())

        fixture.saved.update(active="legacy_channel", channels=[{
            "key": "legacy_channel", "name": "Legacy channel", "username": "legacy_channel",
            "url": "https://t.me/legacy_channel", "id": 0, "public": True,
        }])
        fixture.config.update(source_channel_url="https://t.me/legacy_channel", source_chat="legacy_channel")
        page.route("**/static/workbench.js", legacy_markup)
        page.reload()
        page.wait_for_function("!document.getElementById('scan-channel').disabled")
        assert_header(page, "legacy HTML")
        assert page.locator("#channel-picker").count() == 1
        assert page.locator("#channel-source-actions").count() == 1
        assert "Legacy channel" in picker.inner_text()
    assert not errors, errors
    print(f"Channel header {label}: PASS")


if __name__ == "__main__":
    check(check_callback=check_header)
