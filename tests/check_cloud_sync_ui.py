"""Offline customer authorization flow at desktop, mobile and narrow widths."""
from __future__ import annotations

import argparse
from pathlib import Path

import check_channel_picker_ui as ui


def check_view(page, fixture, origin, label, unique):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/api/**", fixture.route)
    page.goto(origin)
    page.wait_for_function("!document.getElementById('config-fields').disabled")
    page.locator(".nav-item[data-view='settings']").click()
    assert page.locator("#data-http-fields").is_visible()
    assert page.locator("#data-db-fields").is_hidden()
    assert page.locator("#data-cloud-disconnect").is_hidden()
    page.locator("#data_server_url").fill("http://remote.example")
    page.locator("#data_server_token").fill("Fixture123!ab")
    page.locator("#data-cloud-connect").click()
    assert page.locator("#data_server_url").get_attribute("aria-invalid") == "true"
    page.locator("#data_server_url").fill("https://sync.example.com")
    fixture.cloud_fails = True
    page.locator("#data-cloud-connect").click()
    page.wait_for_function("document.getElementById('data-db-check-result').textContent.includes('同步密码错误')")
    assert not fixture.config.get("data_server_enabled")
    assert page.locator("#data_server_token").input_value() != "********"
    fixture.cloud_fails = False
    # An unrelated unsaved setting must survive authorization and status polling.
    page.locator("[data-settings-target='settings-sec-source']").click()
    page.locator("#channel_message_limit").fill("37")
    page.locator("[data-settings-target='settings-sec-db']").click()
    page.locator("#data-cloud-connect").click()
    page.wait_for_function("document.getElementById('data_server_token').value === '********'")
    assert page.locator("#data_server_workspace").input_value() == "customer_fixture"
    assert page.locator("#data_server_workspace").get_attribute("readonly") is not None
    assert page.locator("#channel_message_limit").input_value() == "37"
    assert fixture.config["channel_message_limit"] != 37
    assert page.locator("#config-dirty").inner_text() == "未保存更改"
    assert page.locator("#data-cloud-disconnect").is_visible()
    ui.refresh(page, fixture)
    assert page.locator("#channel_message_limit").input_value() == "37"
    page.locator("#data_server_url").fill("https://draft.example.com")
    page.locator("#data-cloud-disconnect").click()
    page.wait_for_function("document.getElementById('data-cloud-disconnect').hidden")
    assert not fixture.config["data_server_enabled"]
    assert page.locator("#channel_message_limit").input_value() == "37"
    assert page.locator("#data_server_url").input_value() == "https://draft.example.com"
    assert fixture.config["data_server_url"] == "https://sync.example.com"
    assert page.locator("#config-dirty").inner_text() == "未保存更改"
    assert page.locator("#data_server_token").input_value() == "********"
    ui.assert_no_overflow(page, f"{label}: cloud settings")
    screenshot = ui.ARTIFACTS / f"cloud-sync-{unique}-{label}.png"
    page.screenshot(path=str(screenshot), full_page=True)
    print(screenshot.resolve())
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path)
    parser.add_argument("--executable", type=Path, help="Check the packaged client backend")
    args = parser.parse_args()
    if args.browser:
        ui.BROWSER = args.browser
    ui.check(args.executable, check_callback=check_view)
