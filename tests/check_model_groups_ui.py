"""Offline model -> variant -> original files acceptance; no account transfers."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

import check_channel_picker_ui as harness

sys.path.insert(0, str(harness.ROOT))
from xianyu_pipeline.model_grouping import annotate_model_groups


class ModelFixture(harness.Fixture):
    def __init__(self, origin):
        super().__init__(origin)
        self.workbench["tasks"] = []
        names = [
            (25627, "ZEZ Studio - Zatana.part1.rar", False),
            (25626, "ZEZ Studio - Zatana.part2.rar", True),
            (25505, "SW3D- Mara Jade Sculpture.part2.rar", False),
            (25504, "SW3D- Mara Jade Sculpture.part1.rar", True),
            (25326, "Alice in Wonderland 1-6 Unsupported.rar", False),
            (25325, "Alice in Wonderland 1-6 Presupported.rar", True),
            (24900, "Rubim Figure - Marciana supported.zip", False),
            (24899, "Rubim Figure - Marciana STL.zip", False),
            (24898, "Rubim Figure - Marciana Merge STL.zip", True),
        ]
        self.catalog.update(messages=[{
            "message_id": mid, "filename": name, "size": mid * 8192,
            "chat": "fixture_saved", "date": "2026-12-03T01:00:00Z",
            "text": "Caption <script>window.unsafeGrouping = true</script>",
            "source_url": f"https://t.me/fixture_saved/{mid}",
            "cover_url": f"/api/channel-preview/{mid}?source=fixture_saved" if cover else "",
            "cover_status": "ready" if cover else "no_cover",
        } for mid, name, cover in names], scanned_at="2026-12-03T01:00:00Z")
        annotate_model_groups(self.catalog["messages"])
        self.fail_download = False

    def route(self, route):
        path = route.request.url.split(self.origin, 1)[-1].split("?", 1)[0]
        if path.startswith("/api/channel-preview/"):
            route.fulfill(content_type="image/png", body=harness.avatar_png())
        elif path == "/api/channel-parts":
            payload = route.request.post_data_json
            self.posts.append((path, payload))
            assert payload["channel"] == "fixture_saved"
            assert payload["key"] == self.catalog["messages"][0]["model_review_key"]
            decision = payload["decision"]
            annotate_model_groups(self.catalog["messages"], {} if decision == "auto" else {payload["key"]: decision})
            route.fulfill(json={"message": "已保存判断"})
        elif path == "/api/channel-download":
            self.posts.append((path, route.request.post_data_json))
            route.fulfill(status=400 if self.fail_download else 200,
                          json={"error": "离线队列测试错误"} if self.fail_download else {"message": "queued"})
        else:
            super().route(route)


def check_view(page, _fixture, origin, label, unique):
    fixture = ModelFixture(origin)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/api/**", fixture.route)
    page.goto(origin + "/?view=messages")
    page.wait_for_function("document.querySelectorAll('.channel-message').length === 4 && !document.getElementById('scan-channel').disabled")
    assert page.locator("#channel-visible-count").inner_text() == "4 个模型 · 9 个文件"
    assert page.locator(".channel-message img").count() == 4
    zatana = page.locator('[data-message-id="25627"]')
    assert "1 个版本" in zatana.inner_text() and "2 个文件" in zatana.inner_text()
    assert zatana.locator("img").get_attribute("src").endswith("25626?source=fixture_saved")
    page.screenshot(path=str(harness.ARTIFACTS / f"model-groups-{label}-{unique}.png"), full_page=True)

    zatana.locator('[data-channel-action="inspect"]').first.click()
    assert page.locator(".model-version").count() == 1
    assert page.locator(".model-file").count() == 2
    assert "分卷需全部下载" in page.locator(".model-version-note").inner_text()
    page.locator('[data-model-action="version-download"]').click()
    page.wait_for_function("!document.getElementById('resource-download').disabled")
    assert fixture.posts[-1][1] == {"ids": [25627, 25626], "auto_upload_after_download": False}
    page.locator('.model-file[data-message-id="25626"] [data-model-action="file-download"]').click()
    page.wait_for_function("!document.getElementById('resource-download').disabled")
    assert fixture.posts[-1][1]["ids"] == [25626]
    page.keyboard.press("Escape")
    assert page.locator("#resource-inspector").is_hidden()
    assert page.evaluate("document.activeElement.closest('.channel-message')?.dataset.messageId === '25627'")

    marciana = page.locator('[data-message-id="24900"]')
    assert "3 个版本" in marciana.inner_text()
    assert marciana.locator("img").get_attribute("src").endswith("24898?source=fixture_saved")
    marciana.locator('[data-channel-action="inspect"]').first.click()
    assert page.locator("#resource-title").inner_text() == "Rubim Figure - Marciana"
    assert page.locator(".model-version").count() == 3
    assert page.locator("#resource-download").is_disabled()
    assert page.locator('[data-version-id="24900"] strong').inner_text() == "预支撑 · ZIP"
    assert page.locator('[data-version-id="24899"] strong').inner_text() == "STL · ZIP"
    merged = page.locator('[data-version-id="24898"]')
    assert merged.locator("strong").inner_text() == "STL · 合并版 · ZIP"
    merged.locator('[data-model-action="version-download"]').click()
    page.wait_for_function("!document.querySelector('[data-version-id=\"24898\"] [data-model-action=\"version-download\"]').disabled")
    assert fixture.posts[-1][1] == {"ids": [24898], "auto_upload_after_download": False}
    page.screenshot(path=str(harness.ARTIFACTS / f"model-format-versions-{label}-{unique}.png"))
    page.locator("#resource-close").click()

    alice = page.locator('[data-message-id="25326"]')
    alice.locator('[data-channel-action="inspect"]').first.click()
    assert page.locator(".model-version").count() == 2
    assert page.locator("#resource-download").is_disabled(), "Multiple variants require an explicit choice"
    unsupported = page.locator('[data-version-id="25326"]')
    supported = page.locator('[data-version-id="25325"]')
    assert "无支撑" in unsupported.inner_text() and "预支撑" in supported.inner_text()
    supported.locator("input").check()
    page.locator("#resource-download-upload").click()
    page.wait_for_function("!document.getElementById('resource-download').disabled")
    assert fixture.posts[-1][1] == {"ids": [25325], "auto_upload_after_download": True}

    # A normal poll updates file badges without replacing inputs, focus or scroll.
    supported.locator("input").focus()
    page.evaluate("""() => {
      window.groupInput = document.activeElement;
      window.groupRow = document.querySelector('[data-version-id="25325"]');
      const pane = document.querySelector('.resource-inspector-scroll');
      pane.scrollTop = 120; window.groupScroll = pane.scrollTop;
    }""")
    fixture.workbench["tasks"] = [{"id": "fixture-downloading", "chat": "fixture_saved",
        "message_id": 25326, "filename": "Alice in Wonderland 1-6 Unsupported.rar",
        "size": 100, "received": 25, "download_status": "downloading", "upload_status": "waiting", "images": []}]
    page.locator("#refresh").evaluate("button => button.click()")
    page.wait_for_function("document.querySelector('[data-version-id=\"25326\"] .channel-message-badges').textContent.includes('下载中')")
    assert page.evaluate("""() => window.groupInput === document.activeElement
      && window.groupInput.checked && window.groupRow === document.querySelector('[data-version-id="25325"]')
      && document.querySelector('.resource-inspector-scroll').scrollTop === window.groupScroll""")
    page.screenshot(path=str(harness.ARTIFACTS / f"model-versions-{label}-{unique}.png"))
    fixture.fail_download = True
    supported.locator('[data-model-action="version-download"]').click()
    page.wait_for_function("document.getElementById('errors').textContent.includes('离线队列测试错误')")
    assert page.locator("#resource-action-error").is_visible()
    assert "离线队列测试错误" in page.locator("#resource-action-error").inner_text()
    assert supported.locator("input").is_checked()
    assert not page.evaluate("Boolean(window.unsafeGrouping)")
    page.locator("#resource-close").click()

    page.locator("#channel-search").fill("25325")
    assert page.locator(".channel-message").count() == 1
    page.locator(".channel-checkbox").check()
    assert "1 个文件" in page.locator("#channel-selected-count").inner_text()
    page.locator('[data-channel-action="inspect"]').first.click()
    assert page.locator(".model-version").count() == 2, "Search must retain access to all variants"
    page.locator("#resource-close").click()
    page.locator("#channel-search").fill("")
    page.locator("#channel-group-mode").select_option("file")
    assert page.locator(".channel-message").count() == 9
    page.locator("#channel-list-mode").click()
    assert page.locator(".channel-checkbox:checked").count() == 1
    page.locator("#channel-group-mode").select_option("model")
    page.locator("#channel-clear-selection").click()
    fixture.fail_download = False
    # An exact search for one part must count all eligible volumes, not an
    # independently posted archive that happens to share the same name.
    fixture.catalog["messages"].append({**fixture.catalog["messages"][0], "message_id": 25625,
                                        "filename": "ZEZ Studio - Zatana.rar"})
    annotate_model_groups(fixture.catalog["messages"])
    harness.refresh(page, fixture)
    page.locator("#channel-search").fill("25627")
    page.locator(".channel-checkbox").check()
    assert "2 个文件" in page.locator("#channel-selected-count").inner_text()
    page.locator("#channel-download-upload-selected").click()
    page.wait_for_function("!document.getElementById('channel-download-upload-selected').disabled")
    assert fixture.posts[-1][1] == {"ids": [25627, 25626], "auto_upload_after_download": True}
    page.locator("#channel-select-all").uncheck()
    assert page.locator("#channel-download-selected").is_disabled()
    fixture.workbench["tasks"].append({"id": "remote-part", "chat": "fixture_saved", "message_id": 25626,
        "filename": "ZEZ Studio - Zatana.part2.rar", "remote_device": True, "download_status": "completed",
        "upload_status": "completed", "upload_provider": "quark_api", "images": []})
    harness.refresh(page, fixture)
    page.locator("#channel-select-all").check()
    assert "1 个文件" in page.locator("#channel-selected-count").inner_text()
    page.locator("#channel-download-upload-selected").click()
    page.wait_for_function("!document.getElementById('channel-download-upload-selected').disabled")
    assert fixture.posts[-1][1] == {"ids": [25627], "auto_upload_after_download": True}
    page.locator("#channel-search").fill("")
    # Missing part 1 must stay visible as incomplete; cached counts are not proof of completeness.
    fixture.catalog["messages"] = [row for row in fixture.catalog["messages"] if row["message_id"] not in {25627, 25625}]
    annotate_model_groups(fixture.catalog["messages"])
    page.locator("#refresh").evaluate("button => button.click()")
    page.locator('.channel-message[data-message-id="25626"] h2 [data-channel-action="inspect"]').click()
    assert "分卷不齐" in page.locator(".model-version-note").inner_text()
    page.locator(".resource-version-check").uncheck()
    assert page.locator("#resource-download").is_disabled()
    page.locator("#resource-close").click()
    # Identical names with a smaller last file do not imply real volume order.
    fixture.catalog["messages"] = [
        {"message_id": mid, "filename": name, "size": size * 1048576, "chat": "fixture_saved",
         "date": "2026-12-03T01:00:00Z", "cover_status": "no_cover"}
        for mid, name, size in [(103, "Castle.rar", 40), (102, "Castle.rar", 3000),
                                (101, "Castle.rar", 3000), (100, "Castle v2.rar", 100),
                                (99, "Dragon Part 1 of 3.rar", 3000), (98, "Dragon Part 3 of 3.rar", 500)]]
    annotate_model_groups(fixture.catalog["messages"])
    harness.refresh(page, fixture)
    page.locator('[data-catalog-filter="review"]').click()
    page.locator('.channel-message[data-message-id="103"]').wait_for()
    assert page.locator(".channel-message").count() == 4
    page.locator('.channel-message[data-message-id="99"] [data-channel-action="inspect"]').first.click()
    assert "缺第 2 卷" in page.locator(".model-version-note").inner_text()
    page.locator("#resource-close").click()
    page.locator("#channel-search").fill("103")
    page.locator(".channel-checkbox").check()
    assert "1 个文件" in page.locator("#channel-selected-count").inner_text()
    page.locator(".channel-message .review-warning").click()
    assert page.locator("#review-files button").count() == 3
    assert "最后一个较小" in page.locator("#review-reason").inner_text()
    page.locator('[data-review-file="101"]').click()
    assert page.locator("#resource-mid").inner_text() == "#101"
    harness.assert_no_overflow(page, label)
    page.screenshot(path=str(harness.ARTIFACTS / f"model-review-{label}-{unique}.png"))
    page.locator('[data-review="together"]').click()
    page.locator('[data-review="auto"]').wait_for()
    assert "已确认同组" in page.locator("#review-title").inner_text()
    assert page.locator(".model-file").count() == 3
    assert page.locator("#channel-download-selected").is_disabled()
    page.locator("#resource-download").click()
    page.wait_for_function("!document.getElementById('resource-download').disabled")
    assert sorted(fixture.posts[-1][1]["ids"]) == [101, 102, 103]
    page.locator('[data-review="auto"]').click()
    page.locator('[data-review="separate"]').wait_for()
    page.locator('[data-review="separate"]').click()
    page.locator('[data-review="auto"]').wait_for()
    assert "已标为独立文件" in page.locator("#review-title").inner_text()
    assert page.locator("#resource-versions-section").is_hidden()
    page.locator("#resource-download").click()
    page.wait_for_function("!document.getElementById('resource-download').disabled")
    assert fixture.posts[-1][1]["ids"] == [101]
    page.locator("#resource-close").click()
    # Reposts of a numbered set share a model but must not expand across batches.
    fixture.catalog["messages"] = [
        {"message_id": mid, "filename": f"Kit.part{part}.rar", "size": 3000 * 1048576,
         "chat": "fixture_saved", "date": "2026-12-03T01:00:00Z", "cover_status": "no_cover"}
        for mid, part in [(103, 2), (102, 1), (52, 2), (51, 1)]]
    annotate_model_groups(fixture.catalog["messages"])
    harness.refresh(page, fixture)
    kit = page.locator('.channel-message[data-message-id="103"]')
    kit.locator(".channel-checkbox").check()
    assert "2 个文件" in page.locator("#channel-selected-count").inner_text()
    kit.locator('[data-channel-action="inspect"]').first.click()
    assert "批次 #102" in page.locator('[data-version-id="102"] strong').inner_text()
    assert "核对是否还有尾卷" in page.locator(".model-version-note").first.inner_text()
    page.locator('[data-version-id="102"] [data-model-action="version-download"]').click()
    page.wait_for_function("!document.querySelector('[data-version-id=\"102\"] [data-model-action=\"version-download\"]').disabled")
    assert fixture.posts[-1][1]["ids"] == [102, 103]
    page.locator("#resource-close").click()
    harness.assert_no_overflow(page, label)
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", type=Path)
    args = parser.parse_args()
    if args.browser:
        harness.BROWSER = args.browser
    harness.check(check_callback=check_view)
