"""File cấu hình bãi mặc định (`catalog/default_blocks.json`, story 2.1).

File qua cùng luật bố cục với API; nội dung đúng bảng mặc định của Epic 2.
"""

from __future__ import annotations

import json

import pytest
from django.core.exceptions import ImproperlyConfigured

from mis.catalog import services
from mis.catalog.rules import layout as rules
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.layout import SpecialZone

EXPECTED_ZONES: dict[str, tuple[BlockDirection, SpecialZone]] = {
    **{f"F{n}": (BlockDirection.EXPORT, SpecialZone.NONE) for n in range(1, 7)},
    **{f"H{n}": (BlockDirection.EXPORT, SpecialZone.NONE) for n in range(1, 7)},
    **{f"F{n}": (BlockDirection.IMPORT, SpecialZone.NONE) for n in range(7, 10)},
    **{f"H{n}": (BlockDirection.IMPORT, SpecialZone.NONE) for n in range(7, 10)},
    "F10": (BlockDirection.EXPORT, SpecialZone.DG),
    "F11": (BlockDirection.EMPTY, SpecialZone.NONE),
    "F12": (BlockDirection.EMPTY, SpecialZone.NONE),
    "H10": (BlockDirection.IMPORT, SpecialZone.DG),
    "H11": (BlockDirection.EXPORT, SpecialZone.REEFER),
    "H12": (BlockDirection.IMPORT, SpecialZone.REEFER),
}


def test_default_file_passes_the_layout_rules():
    data = json.loads(services.DEFAULT_BLOCKS_FILE.read_text(encoding="utf-8"))

    blocks, problems = rules.check_default_blocks(data)

    assert problems == []
    assert len(blocks) == 24  # noqa: PLR2004


def test_default_blocks_follow_the_epic_2_table():
    blocks = services.default_blocks()

    assert [block.code for block in blocks] == list(rules.BLOCK_CODES)
    for block in blocks:
        layout = block.layout
        assert (layout.rows, layout.bays, layout.tiers, layout.tier_limit) == (
            6,
            38,
            4,
            4,
        ), block.code
        assert (layout.direction, layout.special_zone) == EXPECTED_ZONES[block.code]
        expected_plugs = 150 if block.code in {"H11", "H12"} else 0
        assert layout.reefer_plugs == expected_plugs, block.code
    assert sum(rules.slot_count(block.layout) for block in blocks) == 21_888  # noqa: PLR2004


def test_a_broken_default_file_is_a_configuration_error(tmp_path, monkeypatch):
    data = json.loads(services.DEFAULT_BLOCKS_FILE.read_text(encoding="utf-8"))
    data[0]["tier_limit"] = 9
    broken = tmp_path / "default_blocks.json"
    broken.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(services, "DEFAULT_BLOCKS_FILE", broken)

    with pytest.raises(ImproperlyConfigured, match=r"F1\.tier_limit"):
        services.default_blocks()


def test_an_unreadable_default_file_is_a_configuration_error(tmp_path, monkeypatch):
    broken = tmp_path / "default_blocks.json"
    broken.write_text("[{", encoding="utf-8")
    monkeypatch.setattr(services, "DEFAULT_BLOCKS_FILE", broken)

    with pytest.raises(ImproperlyConfigured, match="Không đọc được"):
        services.default_blocks()
