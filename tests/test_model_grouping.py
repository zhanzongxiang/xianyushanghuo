"""Display grouping must keep versions, multipart files and task identity distinct."""
import json

import pytest

from xianyu_pipeline.channel_catalog import ChannelCatalog
from xianyu_pipeline.model_grouping import annotate_model_groups, model_group_info


@pytest.mark.parametrize("names", [
    ["ZEZ Studio - Zatana.part1.rar", "ZEZ Studio - Zatana.part2.rar"],
    ["SW3D- Mara Jade Sculpture.part2.rar", "SW3D- Mara Jade Sculpture.part1.rar"],
    ["ZEZ Studio - Zatana.part1", "ZEZ Studio - Zatana.part2"],
    ["Modelpart1.rar", "Modelpart2.rar"],
])
def test_parts_are_one_version_and_keep_original_identity(names):
    rows = [{"message_id": index + 1, "filename": name, "id": f"task-{index}"}
            for index, name in enumerate(names)]
    original = [dict(row) for row in rows]
    annotate_model_groups(rows)
    assert len({row["model_group_key"] for row in rows}) == 1
    assert len({row["model_variant_key"] for row in rows}) == 1
    assert {row["model_part_index"] for row in rows} == {1, 2}
    assert all(row["model_group_total"] == 1 and row["model_group_file_total"] == 2 for row in rows)
    assert [{key: row[key] for key in before} for row, before in zip(rows, original)] == original


def test_support_scale_and_parts_form_separate_versions_of_one_model():
    names = ["Alice in Wonderland 1-6 Unsupported.rar",
             "Alice in Wonderland 1-6 Presupported.rar",
             "Alice in Wonderland 1-12 Presupported.part1.rar",
             "Alice in Wonderland 1-12 Presupported.part2.rar"]
    rows = [{"filename": name} for name in names]
    annotate_model_groups(rows)
    assert {row["model_group_name"] for row in rows} == {"Alice in Wonderland"}
    assert len({row["model_group_key"] for row in rows}) == 1
    assert all(row["model_group_total"] == 3 and row["model_group_file_total"] == 4 for row in rows)
    assert rows[0]["model_variant"] == "1:6 · 无支撑"
    assert rows[1]["model_variant"] == "1:6 · 预支撑"
    assert rows[2]["model_variant_key"] == rows[3]["model_variant_key"]
    assert rows[1]["model_variant_key"] != rows[2]["model_variant_key"]


def test_standalone_reposts_and_different_archive_formats_are_not_volumes():
    names = ["Foo.rar", "Foo.rar", "Foo.part1.rar", "Foo.part2.rar", "Foo.part1.zip"]
    rows = [{"message_id": mid, "filename": name} for mid, name in enumerate(names, 10)]
    annotate_model_groups(rows)
    assert {row["model_group_key"] for row in rows} == {"foo"}
    assert all(row["model_group_total"] == 4 for row in rows)
    keys = [row["model_variant_key"] for row in rows]
    assert keys[2] == keys[3]
    assert len({keys[0], keys[1], keys[2], keys[4]}) == 4
    annotate_model_groups(rows[::-1])
    assert [row["model_variant_key"] for row in rows] == keys


@pytest.mark.parametrize("marker, tag", [("Pre-supported", "预支撑"), ("Supported", "预支撑"),
                                            ("Un-supported", "无支撑"), ("No supports", "无支撑")])
def test_support_tokens_are_explicit(marker, tag):
    _, name, variant, tags = model_group_info(f"Alice {marker}.rar")
    assert name == "Alice" and variant == tag and tags == [tag]


def test_no_fuzzy_merge_or_removal_of_model_versions_and_identity_numbers():
    rows = [{"filename": name} for name in ["Alice v1.zip", "Alice v2.zip", "Alice Bust.zip",
                                                "Alice Statue.zip", "Alice 2.zip", "Alicia.zip"]]
    annotate_model_groups(rows)
    assert len({row["model_group_key"] for row in rows}) == len(rows)
    assert not any(row["model_group"] for row in rows)


def test_marciana_support_stl_and_merge_stl_are_three_variants():
    names = ["Rubim Figure - Marciana supported.zip",
             "Rubim Figure - Marciana STL.zip",
             "Rubim Figure - Marciana Merge STL.zip"]
    rows = [{"message_id": 24900 - index, "filename": name} for index, name in enumerate(names)]
    annotate_model_groups(rows)
    assert {row["model_group_name"] for row in rows} == {"Rubim Figure - Marciana"}
    assert {row["model_group_key"] for row in rows} == {"rubim figure marciana"}
    assert all(row["model_group_total"] == 3 and row["model_group_file_total"] == 3 for row in rows)
    assert [row["model_variant"] for row in rows] == ["预支撑", "STL", "STL · 合并版"]
    assert len({row["model_variant_key"] for row in rows}) == 3
    assert [row["filename"] for row in rows] == names
    assert [row["message_id"] for row in rows] == [24900, 24899, 24898]


@pytest.mark.parametrize("suffix, tags", [
    ("STL", ["STL"]), ("Merge STL", ["STL", "合并版"]),
    ("Merged_STL", ["STL", "合并版"]), ("[Merge STL]", ["STL", "合并版"]),
    ("(STL)", ["STL"]), ("OBJ", ["OBJ"]), ("3MF", ["3MF"]),
    ("STL supported", ["STL", "预支撑"]),
])
def test_trailing_format_labels_keep_scale_support_and_parts(suffix, tags):
    rows = [{"filename": f"Marciana 1-6 {suffix}.part{part}.rar"} for part in (1, 2)]
    annotate_model_groups(rows)
    assert {row["model_group_name"] for row in rows} == {"Marciana"}
    assert all(row["model_variant_tags"] == ["1:6", *tags] for row in rows)
    assert len({row["model_variant_key"] for row in rows}) == 1
    assert all(row["model_group_total"] == 1 for row in rows)


@pytest.mark.parametrize("name, expected", [
    ("STL Studio - Marciana STL", "STL Studio - Marciana"),
    ("Merge Dragon STL", "Merge Dragon"),
    ("Marciana Merge", "Marciana Merge"),
    ("Marciana STL Sculpture", "Marciana STL Sculpture"),
    ("Marciana v2 STL", "Marciana v2"),
    ("Marciana Bust Merge STL", "Marciana Bust"),
])
def test_format_rules_keep_studio_words_model_words_and_versions(name, expected):
    assert model_group_info(name + ".zip")[1] == expected


def test_legacy_cache_grouping_is_derived_after_filtering_and_scope_isolated(tmp_path):
    catalog = ChannelCatalog(tmp_path)
    data = {"channel": "fixture_channel", "messages": [
        {"message_id": 10, "filename": "Alice 1-6 Presupported.rar", "forwarded": False},
        {"message_id": 11, "filename": "Alice 1-6 Unsupported.rar", "forwarded": True}],
        "oldest_scanned_id": 10, "has_more": False}
    catalog.path.write_text(json.dumps(data), encoding="utf-8")
    assert catalog.snapshot("fixture_channel")["messages"][0]["model_group_total"] == 2
    filtered = catalog.snapshot("fixture_channel", exclude_forwarded_posts=True)["messages"]
    assert len(filtered) == 1 and not filtered[0]["model_group"]
    assert filtered[0]["model_group_total"] == 1
    assert not catalog.snapshot("other_channel")["messages"]
    assert json.loads(catalog.path.read_text(encoding="utf-8")) == data


def test_old_format_group_metadata_is_recomputed_without_rewriting_cache(tmp_path):
    catalog = ChannelCatalog(tmp_path)
    names = ["Rubim Figure - Marciana supported.zip",
             "Rubim Figure - Marciana STL.zip", "Rubim Figure - Marciana Merge STL.zip"]
    data = {"channel": "fixture_channel", "oldest_scanned_id": 24898, "has_more": True,
            "messages": [{"message_id": 24900 - i, "filename": name,
                          "model_group_key": f"old-separate-{i}", "model_group": False}
                         for i, name in enumerate(names)]}
    catalog.path.write_text(json.dumps(data), encoding="utf-8")
    snapshot = catalog.snapshot("fixture_channel")
    assert {row["model_group_key"] for row in snapshot["messages"]} == {"rubim figure marciana"}
    assert all(row["model_group_total"] == 3 for row in snapshot["messages"])
    assert snapshot["has_more"] and snapshot["oldest_scanned_id"] == 24898
    assert json.loads(catalog.path.read_text(encoding="utf-8")) == data


def messages(*names):
    return [{"message_id": mid, "filename": name} for mid, name in enumerate(names, 10)]


def test_only_the_outer_part_number_is_used_and_missing_tail_is_detected():
    rows = messages("Model Part 1 of 3.rar", "Model Part 2 of 3.rar",
                    "Model Part 2 of 3.part01.rar", "Model Part 2 of 3.part02.rar")
    annotate_model_groups(rows)
    assert rows[0]["model_part_total"] == 3
    assert rows[1]["model_part_state"] == "missing" and rows[1]["model_part_missing"] == [3]
    assert rows[2]["model_group_key"] != rows[0]["model_group_key"]
    assert rows[2]["model_part_state"] == "unknown" and rows[2]["model_part_total"] is None
    rows.append({"message_id": 14, "filename": "Model Part 3 of 3.rar"})
    annotate_model_groups(rows)
    assert rows[0]["model_part_state"] == "numbered" and not rows[0]["model_part_missing"]


@pytest.mark.parametrize("marker", ["第{}卷", "分卷_{}", "part{}", "Part-{}"])
def test_numbered_gaps_and_only_first_volume(marker):
    rows = messages(f"模型 {marker.format(1)}.rar", f"模型 {marker.format(3)}.rar")
    annotate_model_groups(rows)
    assert all(r["series_total"] == 2 and r["model_part_missing"] == [2] for r in rows)
    annotate_model_groups(rows[:1])
    assert rows[0]["model_part_state"] == "first_only" and rows[0]["series_total"] == 1
    assert not rows[0]["model_review_key"] and not rows[0]["model_part_missing"]


def test_reposts_are_different_batches_in_both_scan_orders():
    rows = messages("A.part2.rar", "A.part1.rar", "A.part1.rar", "A.part2.rar")
    rows[2]["message_id"], rows[3]["message_id"] = 61, 62
    annotate_model_groups(rows)
    keys = [r["model_variant_key"] for r in rows]
    assert keys[0] == keys[1] != keys[2] == keys[3]
    assert [r["model_batch"] for r in rows] == [10, 10, 61, 61]
    assert all(r["series_total"] == 2 for r in rows)
    annotate_model_groups(rows[::-1])
    assert [r["model_variant_key"] for r in rows] == keys
    rows[2].update(message_id=12, date="2026-01-12T04:00:00Z")
    rows[3].update(message_id=13, date="2026-01-12T04:00:01Z")
    rows[1]["date"] = "2026-01-01T04:00:00Z"
    annotate_model_groups(rows)
    assert [r["model_batch"] for r in rows] == [10, 10, 12, 12]


@pytest.mark.parametrize("names", [
    ["A.part1.rar", "A.part1.rar", "A.part2.rar"],
    ["A.part1of2.zip", "A.part2of3.zip"],
    ["A.part0.rar"], ["A.part3of2.rar"], ["A.part" + "9" * 5000 + ".rar"],
])
def test_ambiguous_or_invalid_numbers_never_link_downloads(names):
    rows = messages(*names)
    annotate_model_groups(rows)
    assert all(r["model_part_state"] == "conflict" and not r["model_part_missing"] for r in rows)
    assert len({r["model_variant_key"] for r in rows}) == len(rows)


@pytest.mark.parametrize("pattern", ["Model pt.{} (Studio - 2026)", "Model_pt_{}_extra",
                                     "Model_Part_{}_–_extra", "Model Vol_{}", "Model Pack {}", "Model {}"])
def test_weak_numbers_are_only_suggestions_and_can_be_confirmed(pattern):
    rows = messages(*(pattern.format(i) + ".zip" for i in [2, 1]))
    annotate_model_groups(rows)
    assert all(r["model_part_state"] == "candidate" and not r["series"] and not r["model_group"] for r in rows)
    key = rows[0]["model_review_key"]
    assert key and rows[1]["model_review_key"] == key
    annotate_model_groups(rows[::-1], {key: "together"})
    assert all(r["model_part_state"] == "confirmed" and r["model_part_index"] is None for r in rows)
    assert rows[0]["model_variant_key"] == rows[1]["model_variant_key"]


@pytest.mark.parametrize("names", [
    ("Model 1-1.rar", "Model 1-2.rar"), ("Model v1.rar", "Model v2.rar"),
    ("Model 2025.zip", "Model 2026.zip"), ("Model 1.rar", "Model 2.zip"),
    ("A pt.1 STL.zip", "A pt.2 OBJ.zip"), ("Model Vol_1.rar", "Model Vol_3.rar"),
    ("A 1.rar", "B 2.rar"), ("A pt.1.rar", "A pt.1.rar"),
])
def test_no_candidate_from_specification_differences_or_unpaired_numbers(names):
    rows = messages(*names)
    annotate_model_groups(rows)
    assert not any(r["model_review_key"] or r["series"] for r in rows)


def test_identical_names_need_close_timing_and_chunk_sizes():
    rows = messages("Model.rar", "Model.rar", "Model.rar")
    for row, size in zip(rows, (3950, 3950, 1033)):
        row.update(size=size * 1048576, date="2026-01-01T00:00:00Z")
    annotate_model_groups(rows[::-1])
    assert all(row["model_review_reason"] == "smaller_tail" and not row["model_group"] for row in rows)
    rows[0]["date"] = "2025-12-01T00:00:00Z"
    annotate_model_groups(rows)
    assert not rows[0]["model_review_key"]
    rows[1]["size"] += 123
    annotate_model_groups(rows)
    assert not any(r["model_review_key"] or r["series"] for r in rows)


def test_equal_large_volumes_warn_only_when_the_total_is_not_known():
    rows = messages("A.part1.rar", "A.part2.rar", "B.part1of2.rar", "B.part2of2.rar")
    for row in rows:
        row["size"] = 2040109465
    annotate_model_groups(rows)
    assert [r["model_part_state"] for r in rows] == ["check_tail", "check_tail", "numbered", "numbered"]
    assert not any(r["model_part_missing"] for r in rows)


def test_review_scoped_to_unchanged_visible_files_survives_merge_and_restart(tmp_path):
    catalog = ChannelCatalog(tmp_path)
    rows = messages("Model pt1.zip", "Model pt2.zip")
    rows[0]["forwarded"] = True
    page = {"messages": rows, "oldest_scanned_id": 10, "has_more": True}
    for scope in ("fixture~1", "fixture~2"):
        catalog.merge(scope, page)
    key = catalog.snapshot("fixture~1")["messages"][0]["model_review_key"]
    with pytest.raises(ValueError, match="变化"):
        catalog.review_parts("fixture~1", key, "together", exclude_forwarded_posts=True)
    catalog.review_parts("fixture~1", key, "together")
    catalog.merge("fixture~1", page)
    catalog = ChannelCatalog(tmp_path)
    assert catalog.snapshot("fixture~1")["messages"][0]["model_part_state"] == "confirmed"
    assert "model_reviews" not in catalog.snapshot("fixture~1")
    assert catalog.snapshot("fixture~2")["messages"][0]["model_part_state"] == "candidate"
    assert not catalog.snapshot("fixture~1", exclude_forwarded_posts=True)["messages"][0]["model_group"]
    catalog.review_parts("fixture~1", key, "separate")
    assert not catalog.pending_bundles("fixture~1")
    catalog.review_parts("fixture~1", key, "auto")
    assert len(catalog.pending_bundles("fixture~1")) == 2
    catalog.review_parts("fixture~1", key, "together")
    rows.append({"message_id": 12, "filename": "Model pt3.zip"})
    catalog.merge("fixture~1", page)
    assert all(r["model_part_state"] == "candidate" for r in catalog.snapshot("fixture~1")["messages"])
    with pytest.raises(ValueError, match="变化"):
        catalog.review_parts("fixture~1", key, "together")
    rows[0]["filename"] = "Other.zip"
    catalog.merge("fixture~1", page)
    assert not any(r["model_review_key"] for r in catalog.snapshot("fixture~1")["messages"])
