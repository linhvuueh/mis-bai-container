"""Schema của API cấu hình bãi khớp nhóm trường bố cục (story 2.1).

`mis/yard/api.py` dựng `LayoutChanges` từ `BlockLayoutPatchIn.model_dump()`, nên hai bên
phải cùng tập trường; `BlockOut` có đủ trường bố cục.
"""

from __future__ import annotations

from dataclasses import fields

from mis.catalog.rules.layout import LAYOUT_FIELDS
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.layout import LayoutChanges
from mis.catalog.schemas import BlockOut
from mis.yard.schemas import BlockLayoutPatchIn


def test_patch_schema_and_layout_changes_have_the_layout_fields():
    expected = {"layout_version", *LAYOUT_FIELDS}

    assert set(BlockLayoutPatchIn.model_fields) == expected
    assert {field.name for field in fields(LayoutChanges)} == expected


def test_block_out_has_the_code_the_layout_fields_and_the_flags():
    assert set(BlockOut.model_fields) == {
        "code",
        *LAYOUT_FIELDS,
        "layout_version",
        "is_code_locked",
    }


def test_patch_payload_becomes_layout_changes_with_enum_values():
    payload = BlockLayoutPatchIn.model_validate(
        {"layout_version": 3, "tier_limit": 2, "direction": "EMPTY"},
    )

    changes = LayoutChanges(**payload.model_dump())

    assert changes == LayoutChanges(
        layout_version=3,
        tier_limit=2,
        direction=BlockDirection.EMPTY,
    )
    assert isinstance(changes.direction, BlockDirection)
    assert changes.special_zone is None
    assert changes.rows is None
