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
