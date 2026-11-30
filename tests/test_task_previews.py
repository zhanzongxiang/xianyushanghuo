"""Recover real task pictures from owned channel caches without network work."""
from __future__ import annotations

import pytest

from test_workbench import PNG
from xianyu_pipeline.channel_catalog import ChannelCatalog
from xianyu_pipeline.config import PipelineConfig
from xianyu_pipeline.telegram_sources import split_scope
from xianyu_pipeline.workbench import TransferStore, task_key


@pytest.fixture
def stores(tmp_path):
    config = PipelineConfig(inbox_dir=tmp_path / "inbox", work_dir=tmp_path / "work",
                            output_dir=tmp_path / "output")
    config.ensure_directories()
    (config.inbox_dir / "model.rar").write_bytes(b"archive fixture")
    return TransferStore(config), ChannelCatalog(config.output_dir)


def cached(catalog, scope="example_channel", mid=10, *, size=15, images=1, full=False, filename="model.rar"):
    folder = catalog.preview_root / scope
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / f"{mid}-{index}.png" for index in range(images)]
    for path in paths:
        path.write_bytes(PNG)
    chat, topic = split_scope(scope)
    row = {"message_id": mid, "chat": chat, "topic_id": topic, "filename": filename, "size": size}
    if paths:
        row.update(cover_path=str(paths[0]), cover_quality="preview", cover_message_id=mid - 1)
    if full and paths:
        row.update(full_cover_path=str(paths[0]), full_cover_message_id=mid - 1,
                   full_images=[{"message_id": mid - 1 - index, "full_cover_path": str(path),
                                 "full_status": "ready"} for index, path in enumerate(paths)])
    catalog.merge(scope, {"messages": [row], "oldest_scanned_id": mid, "has_more": False})
    return paths


@pytest.mark.parametrize("full", [False, True])
def test_local_rar_recovers_owned_images_without_changing_task_or_upload(stores, full):
    store, catalog = stores
    identity = task_key("local-inbox", 0, "model.rar")
    store.update(identity, upload_status="completed", upload_provider="quark_api",
                 upload_remote_fid="confirmed-file", upload_target="original-folder",
                 share_url="https://pan.quark.cn/s/Fixture")
    before = store.get(identity)
    sources = cached(catalog, full=full, images=5 if full else 1)
    assert store.recover_catalog_previews(catalog) == 1
    after = store.get(identity)
    changed = {"image_paths", "image_source", "image_message_ids", "image_group_id", "updated_at"}
    assert {key: value for key, value in after.items() if key not in changed} == {
        key: value for key, value in before.items() if key not in changed}
    assert len(after["image_paths"]) == len(sources)
    assert store.recover_catalog_previews(catalog) == 0
    for index, path in enumerate(sources):
        copied, mime = store.preview(identity, index)
        assert copied.is_relative_to(store.config.inbox_dir / ".previews" / identity)
        assert copied != path and mime == "image/png"
        path.unlink()
    restarted = TransferStore(store.config)
    for index in range(len(sources)):
        assert restarted.preview(identity, index)[0].read_bytes() == PNG


@pytest.mark.parametrize("size", [0, 14, 16])
def test_local_filename_alone_is_not_enough_to_match(stores, size):
    store, catalog = stores
    cached(catalog, size=size)
    assert store.recover_catalog_previews(catalog) == 0
    assert store.snapshot()["tasks"][0]["images"] == []


@pytest.mark.parametrize("second_scope,second_mid", [("another_channel", 10), ("example_channel", 20),
                                                     ("example_channel~3", 10)])
def test_ambiguous_local_matches_are_skipped_even_when_only_one_has_pictures(stores, second_scope, second_mid):
    store, catalog = stores
    cached(catalog)
    cached(catalog, second_scope, second_mid, images=0)
    assert store.recover_catalog_previews(catalog) == 0
    assert store.snapshot()["tasks"][0]["images"] == []


def test_native_task_uses_its_channel_and_topic_instead_of_filename(stores):
    store, catalog = stores
    cached(catalog)
    cached(catalog, "another_channel")
    expected = cached(catalog, "example_channel~3", full=True)[0]
    identity = store.event({"chat": "example_channel", "topic_id": 3, "message_id": 10,
                            "filename": "model.rar", "size": 15, "download_status": "queued"})
    assert store.recover_catalog_previews(catalog) == 1
    assert store.preview(identity, 0)[0].read_bytes() == expected.read_bytes()
    assert store.get(identity)["image_message_ids"] == [9]
    assert "example_channel~3" in str(expected)
    # Each cache has the same image bytes; also verify the actual selected path.
    selected = catalog.task_previews([store.get(identity)])[identity]
    assert selected == [(expected, 9)]


def test_legacy_catalog_is_not_counted_twice_during_local_matching(stores):
    store, catalog = stores
    cached(catalog)
    catalog.path.write_bytes(catalog._path("example_channel").read_bytes())
    assert store.recover_catalog_previews(catalog) == 1


def test_stale_task_picture_is_repaired_but_existing_owned_picture_is_preserved(stores):
    store, catalog = stores
    identity = task_key("local-inbox", 0, "model.rar")
    store.update(identity, image_paths=[str(store.config.inbox_dir / "missing.png")])
    failed_url = store.snapshot()["tasks"][0]["images"][0]["url"]
    cached(catalog)
    assert store.recover_catalog_previews(catalog) == 1
    assert store.snapshot()["tasks"][0]["images"][0]["url"] != failed_url
    before = store.get(identity)
    cached(catalog, full=True, images=3)
    assert store.recover_catalog_previews(catalog) == 0
    assert store.get(identity) == before


def test_task_picture_url_changes_when_file_is_replaced(stores):
    store, catalog = stores
    identity = task_key("local-inbox", 0, "model.rar")
    cached(catalog)
    store.recover_catalog_previews(catalog)
    before = store.snapshot()["tasks"][0]["images"][0]["url"]
    assert "?v=" in before
    store.preview(identity, 0)[0].write_bytes(PNG + b"updated picture")
    after = store.snapshot()["tasks"][0]["images"][0]["url"]
    assert after != before


def test_removed_records_are_not_restored(stores):
    store, catalog = stores
    identity = task_key("local-inbox", 0, "model.rar")
    store.remove_record(identity)
    cached(catalog)
    assert store.recover_catalog_previews(catalog) == 0
    assert store.snapshot()["tasks"] == []
    assert store.tasks[identity]["image_paths"] == []


def test_catalog_picture_outside_owned_cache_is_rejected(stores, tmp_path):
    store, catalog = stores
    outside = tmp_path / "outside.png"
    outside.write_bytes(PNG)
    catalog.merge("example_channel", {"messages": [{"message_id": 10, "filename": "model.rar", "size": 15,
                    "cover_path": str(outside), "full_cover_path": str(outside)}],
                    "oldest_scanned_id": 10, "has_more": False})
    assert store.recover_catalog_previews(catalog) == 0
    assert store.snapshot()["tasks"][0]["images"] == []


def test_copy_cannot_escape_task_storage_root(stores):
    store, catalog = stores
    source = cached(catalog)[0]
    task = store.get(task_key("local-inbox", 0, "model.rar"))
    task["id"] = "../../../escape"
    store.tasks[task["id"]] = task
    with pytest.raises(ValueError, match="目录"):
        store.cache_previews(task["id"], [(source, 9)])


def test_existing_task_uses_original_storage_after_download_directory_changes(stores, tmp_path):
    store, catalog = stores
    identity = task_key("local-inbox", 0, "model.rar")
    original_root = store.config.inbox_dir
    store.use_config(PipelineConfig(inbox_dir=tmp_path / "new-inbox", work_dir=store.config.work_dir,
                                    output_dir=store.config.output_dir))
    cached(catalog)
    assert store.recover_catalog_previews(catalog) == 1
    assert store.preview(identity, 0)[0].is_relative_to(original_root)
