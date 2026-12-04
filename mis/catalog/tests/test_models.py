"""Bảng Block (story 2.1), Equipment (story 2.2), VesselVisit (story 2.3) và Lane
(story 5.1): ràng buộc CSDL giữ dữ liệu đúng cả khi ghi không qua service.

Giá trị chép trong `catalog/models.py` (models không import rules, AD-2) phải khớp luật.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

import pytest
from django.db import IntegrityError
from django.db import transaction
from django.db.models import ProtectedError

from mis.catalog import models
from mis.catalog.models import Block
from mis.catalog.models import Equipment
from mis.catalog.models import Lane
from mis.catalog.models import VesselVisit
from mis.catalog.rules import equipment as equipment_rules
from mis.catalog.rules import lane as lane_rules
from mis.catalog.rules import layout as rules
from mis.catalog.rules import vessel_visit as visit_rules
from mis.catalog.tests.factories import SAMPLE_SCHEDULE
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit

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


# ---------------------------------------------------------------------------
# VesselVisit (story 2.3).
# ---------------------------------------------------------------------------


def test_vessel_visit_literals_match_the_rules():
    assert f"^{visit_rules.VOYAGE_NO_PATTERN.pattern}$" == models.VOYAGE_NO_REGEX
    assert visit_rules.BERTHS == models.BERTHS
    lengths = {
        name: VesselVisit._meta.get_field(name).max_length  # noqa: SLF001
        for name in ("vessel_name", "voyage_no", "line")
    }
    assert lengths == {
        "vessel_name": visit_rules.VESSEL_NAME_MAX_LENGTH,
        "voyage_no": visit_rules.VOYAGE_NO_MAX_LENGTH,
        "line": visit_rules.LINE_MAX_LENGTH,
    }


def test_a_valid_vessel_visit_is_saved_with_version_1():
    visit = create_vessel_visit()

    visit.refresh_from_db()
    assert visit.version == 1
    assert visit.eta == SAMPLE_SCHEDULE["eta"]
    assert str(visit) == "MSC ANNA / 245N"


HOUR = timedelta(hours=1)


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"voyage_no": "245n"}, "catalog_vesselvisit_voyage_no_valid"),
        ({"voyage_no": "245 N"}, "catalog_vesselvisit_voyage_no_valid"),
        ({"voyage_no": ""}, "catalog_vesselvisit_voyage_no_valid"),
        ({"voyage_no": "-"}, "catalog_vesselvisit_voyage_no_valid"),
        ({"voyage_no": "--//"}, "catalog_vesselvisit_voyage_no_valid"),
        ({"vessel_name": "msc anna"}, "catalog_vesselvisit_vessel_name_upper"),
        ({"vessel_name": "MSC anna"}, "catalog_vesselvisit_vessel_name_upper"),
        ({"vessel_name": " MSC ANNA"}, "catalog_vesselvisit_vessel_name_spaces"),
        ({"vessel_name": "MSC ANNA "}, "catalog_vesselvisit_vessel_name_spaces"),
        ({"vessel_name": "MSC  ANNA"}, "catalog_vesselvisit_vessel_name_spaces"),
        ({"vessel_name": ""}, "catalog_vesselvisit_names_not_empty"),
        ({"line": ""}, "catalog_vesselvisit_names_not_empty"),
        ({"line": "   "}, "catalog_vesselvisit_names_not_empty"),
        ({"berth": 3}, "catalog_vesselvisit_berth_valid"),
        ({"berth": 0}, "catalog_vesselvisit_berth_valid"),
        (
            {"eta": SAMPLE_SCHEDULE["etb"] + HOUR},
            "catalog_vesselvisit_schedule_order",
        ),
        (
            {"etd": SAMPLE_SCHEDULE["etb"] - HOUR},
            "catalog_vesselvisit_schedule_order",
        ),
        ({"cutoff": SAMPLE_SCHEDULE["etb"]}, "catalog_vesselvisit_schedule_order"),
    ],
    ids=[
        "so-chuyen-chu-thuong",
        "so-chuyen-dau-cach",
        "so-chuyen-rong",
        "so-chuyen-chi-gach-ngang",
        "so-chuyen-chi-dau",
        "ten-tau-chu-thuong",
        "ten-tau-chu-hoa-lan-thuong",
        "ten-tau-khoang-trang-dau",
        "ten-tau-khoang-trang-cuoi",
        "ten-tau-hai-khoang-trang",
        "ten-tau-rong",
        "hang-tau-rong",
        "hang-tau-chi-khoang-trang",
        "ben-3",
        "ben-0",
        "eta-sau-etb",
        "etd-truoc-etb",
        "cutoff-bang-etb",
    ],
)
def test_database_rejects_an_invalid_vessel_visit(values, constraint):
    with (
        pytest.raises(IntegrityError, match=violates(constraint)),
        transaction.atomic(),
    ):
        create_vessel_visit(**values)

    assert not VesselVisit.objects.exists()


def test_vessel_and_voyage_pair_is_unique():
    create_vessel_visit("MSC ANNA", "245N")
    # Cùng tên tàu khác số chuyến, cùng số chuyến khác tàu: được.
    create_vessel_visit("MSC ANNA", "246N")
    create_vessel_visit("MSC BELLA", "245N")

    with (
        pytest.raises(
            IntegrityError,
            match=violates("catalog_vesselvisit_vessel_voyage_unique"),
        ),
        transaction.atomic(),
    ):
        create_vessel_visit("MSC ANNA", "245N", line="Khác")


def test_a_cleaned_vietnamese_vessel_name_passes_the_database_checks():
    """Tên đã qua `clean_vessel_name` (chữ hoa có dấu, một khoảng trắng giữa) thỏa
    `upper()` của PostgreSQL và luật khoảng trắng."""
    name = visit_rules.clean_vessel_name("  tân   cảng 68 ")

    visit = create_vessel_visit(name, "1")

    visit.refresh_from_db()
    assert visit.vessel_name == "TÂN CẢNG 68"


# ---------------------------------------------------------------------------
# Lane (story 5.1 phần A).
# ---------------------------------------------------------------------------


def test_lane_literals_match_the_rules():
    assert tuple(lane_rules.LaneDirection) == models.LANE_DIRECTIONS
    assert lane_rules.LANE_CODES == models.LANE_CODES
    assert models.LANE_CODE_MAX_LENGTH == lane_rules.CODE_MAX_LENGTH
    code_field = Lane._meta.get_field("code")  # noqa: SLF001
    assert code_field.max_length == lane_rules.CODE_MAX_LENGTH
    assert all(len(code) <= lane_rules.CODE_MAX_LENGTH for code in models.LANE_CODES)


def test_every_standard_lane_passes_the_database_checks():
    for spec in lane_rules.STANDARD_LANES:
        Lane.objects.create(code=spec.code, direction=spec.direction.value)

    assert sorted(Lane.objects.values_list("code", flat=True)) == sorted(
        lane_rules.LANE_CODES,
    )
    assert str(Lane.objects.get(code="IN-3")) == "IN-3"


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"code": "IN-5"}, "catalog_lane_code_valid"),
        ({"code": "in-1"}, "catalog_lane_code_valid"),
        ({"code": "IN-0"}, "catalog_lane_code_valid"),
        ({"code": ""}, "catalog_lane_code_valid"),
        ({"code": "IN-1 "}, "catalog_lane_code_valid"),
        ({"code": "OUT-1"}, "catalog_lane_direction_matches_code"),
        ({"direction": "OUT"}, "catalog_lane_direction_matches_code"),
    ],
)
def test_lane_database_checks(values, constraint):
    with (
        pytest.raises(IntegrityError, match=violates(constraint)),
        transaction.atomic(),
    ):
        Lane.objects.create(**{"code": "IN-1", "direction": "IN", **values})


def test_lane_direction_outside_the_enum_is_refused():
    """Chiều lạ phạm cả `catalog_lane_direction_valid` lẫn ràng buộc khớp mã;
    PostgreSQL chỉ nêu một trong hai."""
    with (
        pytest.raises(
            IntegrityError,
            match=r'constraint "catalog_lane_direction_(valid|matches_code)"',
        ),
        transaction.atomic(),
    ):
        Lane.objects.create(code="IN-1", direction="BOTH")


def test_lane_code_is_unique():
    Lane.objects.create(code="IN-1", direction="IN")

    with (
        pytest.raises(IntegrityError, match=violates("catalog_lane_code_unique")),
        transaction.atomic(),
    ):
        Lane.objects.create(code="IN-1", direction="IN")
