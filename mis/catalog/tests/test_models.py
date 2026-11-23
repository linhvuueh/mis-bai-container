"""Bảng Block (story 2.1) và Equipment (story 2.2): ràng buộc CSDL giữ dữ liệu đúng cả
khi ghi không qua service.

Giá trị chép trong `catalog/models.py` (models không import rules, AD-2) phải khớp luật.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from django.db import IntegrityError
from django.db import transaction
from django.db.models import ProtectedError

from mis.catalog import models
from mis.catalog.models import Block
from mis.catalog.models import Equipment
from mis.catalog.rules import equipment as equipment_rules
from mis.catalog.rules import layout as rules
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment

pytestmark = pytest.mark.django_db


def violates(name: str) -> str:
    """Mẫu `match` của IntegrityError nêu đúng tên ràng buộc (không chỉ tiền tố)."""
    return re.escape(f'constraint "{name}"')


def block_values(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "code": "F1",
        "rows": 6,
        "bays": 75,
        "tiers": 4,
        "tier_limit": 4,
        "direction": "EXPORT",
        "special_zone": "NONE",
        "reefer_plugs": 0,
    }
    values.update(overrides)
    return values


def test_model_literals_match_the_rules():
    assert models.BLOCK_CODES == rules.BLOCK_CODES
    assert tuple(rules.BlockDirection) == models.DIRECTIONS
    assert tuple(rules.SpecialZone) == models.SPECIAL_ZONES


def test_a_valid_block_is_saved_with_layout_version_1():
    block = Block.objects.create(**block_values())

    assert block.layout_version == 1
    assert str(block) == "F1"


@pytest.mark.parametrize(
    "overrides",
    [
        {"special_zone": "REEFER", "reefer_plugs": 1800},
        # Cận lớn nhất: tích row x bay x giới hạn tier không tràn smallint.
        {
            "rows": 99,
            "bays": 99,
            "tiers": 99,
            "tier_limit": 99,
            "special_zone": "REEFER",
            "reefer_plugs": 99 * 99 * 99,
        },
    ],
    ids=["reefer-day-o", "can-lon-nhat"],
)
def test_reefer_plugs_up_to_the_slot_count_are_saved(overrides):
    block = Block.objects.create(**block_values(**overrides))

    assert block.reefer_plugs == overrides["reefer_plugs"]


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"rows": 0}, "catalog_block_dimensions_positive"),
        ({"bays": 0}, "catalog_block_dimensions_positive"),
        ({"tiers": 0, "tier_limit": 0}, "catalog_block_dimensions_positive"),
        ({"tier_limit": 0}, "catalog_block_dimensions_positive"),
        ({"tier_limit": 5}, "catalog_block_tier_limit_within_tiers"),
        # `reefer_plugs >= 0`: ràng buộc sẵn có của PositiveIntegerField.
        (
            {"special_zone": "REEFER", "reefer_plugs": -1},
            "catalog_block_reefer_plugs_check",
        ),
        (
            {"special_zone": "DG", "reefer_plugs": 5},
            "catalog_block_reefer_plugs_only_in_reefer_zone",
        ),
        (
            {"special_zone": "NONE", "reefer_plugs": 1},
            "catalog_block_reefer_plugs_only_in_reefer_zone",
        ),
        (
            {"special_zone": "REEFER", "tier_limit": 3, "reefer_plugs": 1351},
            "catalog_block_reefer_plugs_within_slots",
        ),
        ({"code": "Z9"}, "catalog_block_code_valid"),
        ({"direction": "SIDEWAYS"}, "catalog_block_direction_valid"),
        ({"special_zone": "OOG"}, "catalog_block_special_zone_valid"),
    ],
)
def test_database_rejects_an_invalid_block(overrides, constraint):
    with (
        pytest.raises(IntegrityError, match=violates(constraint)),
        transaction.atomic(),
    ):
        Block.objects.create(**block_values(**overrides))

    assert not Block.objects.exists()


def test_block_id_is_int4_for_the_advisory_lock_key():
    """`(BLOCK, id)` dùng `pg_advisory_xact_lock(int, int)`: id của Block là int4."""
    assert Block._meta.pk.get_internal_type() == "AutoField"  # noqa: SLF001


def test_block_code_is_unique():
    Block.objects.create(**block_values())

    with (
        pytest.raises(IntegrityError, match=violates("catalog_block_code_unique")),
        transaction.atomic(),
    ):
        Block.objects.create(**block_values())


# ---------------------------------------------------------------------------
# Equipment và nhóm trường "RTG phụ trách" của Block (story 2.2).
# ---------------------------------------------------------------------------


def test_equipment_literals_match_the_rules():
    assert tuple(equipment_rules.EquipmentType) == models.EQUIPMENT_TYPES
    assert tuple(equipment_rules.EquipmentStatus) == models.EQUIPMENT_STATUSES
    assert f"^{equipment_rules.CODE_PATTERN.pattern}$" == models.EQUIPMENT_CODE_REGEX
    assert models.EQUIPMENT_RTG == equipment_rules.EquipmentType.RTG
    code_field = Equipment._meta.get_field("code")  # noqa: SLF001
    assert code_field.max_length == equipment_rules.CODE_MAX_LENGTH


def test_new_equipment_is_active_with_version_1():
    equipment = Equipment.objects.create(code="RTG-07", type="RTG")

    assert (equipment.status, equipment.version) == ("ACTIVE", 1)
    assert str(equipment) == "RTG-07"


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"code": "rtg-07"}, "catalog_equipment_code_valid"),
        ({"code": "R"}, "catalog_equipment_code_valid"),
        ({"code": ""}, "catalog_equipment_code_valid"),
        ({"code": "RTG 07"}, "catalog_equipment_code_valid"),
        ({"code": "RTG_07"}, "catalog_equipment_code_valid"),
        ({"code": "RTG-07\n"}, "catalog_equipment_code_valid"),
        ({"type": "CRANE"}, "catalog_equipment_type_valid"),
        ({"status": "BROKEN"}, "catalog_equipment_status_valid"),
    ],
)
def test_database_rejects_an_invalid_equipment(values, constraint):
    with (
        pytest.raises(IntegrityError, match=violates(constraint)),
        transaction.atomic(),
    ):
        Equipment.objects.create(**{"code": "RTG-07", "type": "RTG", **values})

    assert not Equipment.objects.exists()


def test_equipment_code_is_unique():
    Equipment.objects.create(code="RTG-07", type="RTG")

    with (
        pytest.raises(IntegrityError, match=violates("catalog_equipment_code_unique")),
        transaction.atomic(),
    ):
        Equipment.objects.create(code="RTG-07", type="STS")


def test_block_starts_without_an_rtg_and_rtg_version_1():
    block = Block.objects.create(**block_values())

    assert (block.rtg, block.rtg_version) == (None, 1)


def test_an_rtg_with_blocks_cannot_be_deleted():
    """`PROTECT`: xóa thiết bị đang phụ trách block là lỗi, block giữ RTG."""
    create_default_blocks()
    rtg = create_equipment("RTG-07", blocks=("F5", "F6"))

    with pytest.raises(ProtectedError), transaction.atomic():
        rtg.delete()

    assert set(rtg.blocks.values_list("code", flat=True)) == {"F5", "F6"}
