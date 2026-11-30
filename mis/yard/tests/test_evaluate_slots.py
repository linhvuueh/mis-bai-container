"""`yard.services.evaluate_slots` và `evaluate_slot` (story 4.3 phần A): bộ chọn ô của
lệnh dời container. Chỉ đọc, không khóa; giả lập đúng cái lúc ghi sẽ kiểm (claim nguồn
đang rời, claim `RESERVED` mới có `seq` lớn nhất).

Bãi có 24 block mặc định ghi thẳng bằng ORM (F5, F6 khu xuất thường; H11 khu reefer
xuất); claim ghi thẳng bằng factory. So sánh với lúc ghi nằm ở
`operations/tests/test_transfer_api.py`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.rules.slot import Slot
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.yard import services
from mis.yard.services import SlotState
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from collections.abc import Callable

    from mis.containers.models import Container
    from mis.yard.services import BayEvaluation
    from mis.yard.services import SlotEvaluation

pytestmark = pytest.mark.django_db

S = Slot.parse
_serials = iter(range(600_000, 999_999))


@pytest.fixture(autouse=True)
def _yard(settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()


def box(code: str | None, claim: str = "OCCUPIED", **values) -> Container:
    """Một lượt (mặc định hàng xuất GP, IN_YARD) có claim `claim` ở ô `code`."""
    claim_values = {
        key: values.pop(key)
        for key in ("seq", "holder_order_id", "leaving_order_id")
        if key in values
    }
    container = create_container(
        container_number(next(_serials)),
        **{"stage": "IN_YARD", **values},
    )
    if code is not None:
        create_claim(container, code, claim, **claim_values)
    return container


def by_code(bay: BayEvaluation) -> dict[str, SlotEvaluation]:
    return {str(slot.slot): slot for slot in bay.slots}


def codes(evaluation: SlotEvaluation) -> list[str]:
    return [issue.code for issue in evaluation.violations]


def refused(call: Callable[[], object]) -> DomainError:
    with pytest.raises(DomainError) as caught:
        call()
    return caught.value


# ---------------------------------------------------------------------------
# Bảng I/O của spec.
# ---------------------------------------------------------------------------


def test_io_bay_of_another_block_lists_every_slot_of_the_bay():
    moving = box("F5-31-2-1")
    other = box("F6-12-1-1")

    bay = services.evaluate_slots(moving.pk, "F6", 12)

    assert bay.container.id == moving.pk
    assert bay.container.number == moving.number
    assert bay.source == S("F5-31-2-1")
    assert (bay.block_code, bay.bay, bay.rows, bay.tiers, bay.tier_limit) == (
        "F6",
        12,
        6,
        4,
        4,
    )
    # Mọi ô của bay (mọi row, mọi tier), sắp theo row rồi tier.
    assert [str(slot.slot) for slot in bay.slots] == [
        f"F6-12-{row}-{tier}" for row in range(1, 7) for tier in range(1, 5)
    ]
    cells = by_code(bay)
    empty = cells["F6-12-3-1"]
    assert empty.state is SlotState.EMPTY
    assert empty.eligible
    assert empty.violations == ()
    assert empty.rests_on is None
    taken = cells["F6-12-1-1"]
    assert taken.state is SlotState.OCCUPIED
    assert not taken.eligible
    assert codes(taken) == ["HC-1"]
    assert taken.violations[0].message == "Vi phạm HC-1: ô F6-12-1-1 đã có container."
    # Trên container khác: đạt; ô lơ lửng: HC-2.
    assert cells["F6-12-1-2"].eligible
    assert codes(cells["F6-12-3-2"]) == ["HC-2"]
    assert other.pk != moving.pk


def test_io_slot_right_above_the_source_is_hc2_as_the_source_is_leaving():
    moving = box("F5-31-2-1")

    cells = by_code(services.evaluate_slots(moving.pk, "F5", 31))

    above = cells["F5-31-2-2"]
    assert above.state is SlotState.EMPTY
    assert codes(above) == ["HC-2"]
    assert "sắp rời đi" in above.violations[0].message


def test_io_source_slot_is_source_and_not_eligible():
    moving = box("F5-31-2-1")

    cells = by_code(services.evaluate_slots(moving.pk, "F5", 31))

    source = cells["F5-31-2-1"]
    assert source.state is SlotState.SOURCE
    assert not source.eligible
    assert [(issue.code, issue.message) for issue in source.violations] == [
        ("SOURCE", "Container đang ở ô này."),
    ]
    assert source.rests_on is None


def test_slot_above_a_reservation_rests_on_its_order_and_passes_hc():
    moving = box("F5-31-2-1")
    box("F6-12-1-1", "RESERVED", seq=500, holder_order_id=77)

    cells = by_code(services.evaluate_slots(moving.pk, "F6", 12))

    above = cells["F6-12-1-2"]
    assert above.eligible
    assert above.rests_on == 77  # noqa: PLR2004
    reserved = cells["F6-12-1-1"]
    assert reserved.state is SlotState.RESERVED
    assert codes(reserved) == ["HC-1"]
    assert "giữ chỗ cho lệnh khác" in reserved.violations[0].message


def test_hc_kernel_messages_for_a_reefer_outside_the_reefer_zone():
    moving = box("H11-5-1-1", kind="RF", set_temperature_c=-18)

    cells = by_code(services.evaluate_slots(moving.pk, "F6", 12))

    assert codes(cells["F6-12-1-1"]) == ["HC-5"]
    assert cells["F6-12-1-1"].violations[0].message == (
        "Vi phạm HC-5: block F6 không phải khu reefer."
    )
    # Cùng block reefer: đạt.
    assert by_code(services.evaluate_slots(moving.pk, "H11", 6))["H11-6-1-1"].eligible


def test_tier_over_the_tier_limit_is_hc3(blocks_with_tier_limit_3):
    moving = box("F5-31-2-1")
    box("F6-12-1-1")
    box("F6-12-1-2")
    box("F6-12-1-3")

    bay = services.evaluate_slots(moving.pk, "F6", 12)

    assert (bay.tiers, bay.tier_limit) == (4, 3)
    assert codes(by_code(bay)["F6-12-1-4"]) == ["HC-3"]


@pytest.fixture
def blocks_with_tier_limit_3():
    """Block F6 chỉ dùng được 3 tier (bố cục vẫn có 4)."""

    Block.objects.filter(code="F6").update(tier_limit=3)


def test_block_code_is_case_insensitive():
    moving = box("F5-31-2-1")

    assert services.evaluate_slots(moving.pk, "f6", 12).block_code == "F6"


# ---------------------------------------------------------------------------
# Một ô (mã gõ tay).
# ---------------------------------------------------------------------------


def test_single_slot_matches_the_bay():
    moving = box("F5-31-2-1")
    box("F6-12-1-1")
    bay = by_code(services.evaluate_slots(moving.pk, "F6", 12))

    for code in ("F6-12-1-1", "F6-12-1-2", "F6-12-3-1", "F6-12-3-2"):
        assert services.evaluate_slot(moving.pk, S(code)) == bay[code]
    assert services.evaluate_slot(moving.pk, S("F5-31-2-1")).state is SlotState.SOURCE


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("X9-1-1-1", "Block X9 không có trong bãi."),
        ("F6-76-1-1", "Ô F6-76-1-1 nằm ngoài block F6 (block có 75 bay, 6 row)."),
        ("F6-12-7-1", "Ô F6-12-7-1 nằm ngoài block F6 (block có 75 bay, 6 row)."),
        ("F6-12-1-5", "Ô F6-12-1-5 nằm ngoài block F6 (block có 4 tier)."),
    ],
)
def test_single_slot_outside_the_yard_is_422_at_the_field(code, message):
    moving = box("F5-31-2-1")

    error = refused(lambda: services.evaluate_slot(moving.pk, S(code), field="slot"))

    assert error.code is ErrorCode.VALIDATION_ERROR
    assert error.fields == {"slot": [message]}


# ---------------------------------------------------------------------------
# Lỗi đầu vào và trạng thái container.
# ---------------------------------------------------------------------------


def test_missing_container_is_404():
    assert refused(lambda: services.evaluate_slots(999_999, "F6", 12)).code is (
        ErrorCode.NOT_FOUND
    )
    assert refused(lambda: services.evaluate_slot(999_999, S("F6-12-1-1"))).code is (
        ErrorCode.NOT_FOUND
    )


@pytest.mark.parametrize("stage", ["EXPECTED", "IN_YARD"])
def test_container_not_in_the_yard_is_invalid_transition(stage):
    outside = box(None, stage=stage)

    error = refused(lambda: services.evaluate_slots(outside.pk, "F6", 12))

    assert error.code is ErrorCode.INVALID_TRANSITION
    assert outside.number in error.message


@pytest.mark.parametrize(
    ("block", "bay", "fields"),
    [
        ("X9", 12, {"block": ["Block X9 không có trong bãi."]}),
        ("F6", 76, {"bay": ["Bay 76 nằm ngoài block F6 (block có 75 bay)."]}),
    ],
)
def test_wrong_block_or_bay_is_422_at_the_field(block, bay, fields):
    moving = box("F5-31-2-1")

    error = refused(lambda: services.evaluate_slots(moving.pk, block, bay))

    assert error.code is ErrorCode.VALIDATION_ERROR
    assert error.fields == fields


def test_reads_without_locks_or_writes():
    moving = box("F5-31-2-1")
    box("F6-12-1-1")

    with CaptureQueriesContext(connection) as queries:
        services.evaluate_slots(moving.pk, "F6", 12)
        services.evaluate_slot(moving.pk, S("F6-12-3-1"))

    sqls = [query["sql"].upper() for query in queries.captured_queries]
    assert not any("FOR UPDATE" in sql or "FOR SHARE" in sql for sql in sqls)
    assert not any("PG_ADVISORY" in sql for sql in sqls)
    assert not any(
        sql.lstrip().startswith(("INSERT", "UPDATE", "DELETE")) for sql in sqls
    )


# ---------------------------------------------------------------------------
# `bay_claims` trả `leaving_order_id` (cho D2).
# ---------------------------------------------------------------------------


def test_bay_claims_carry_the_leaving_order():

    box("F5-31-1-1", leaving_order_id=42)
    box("F5-31-2-1")

    claims = services.bay_claims(Block.objects.get(code="F5").pk, 31)

    assert [(claim.row, claim.leaving_order_id) for claim in claims] == [
        (1, 42),
        (2, None),
    ]


# ---------------------------------------------------------------------------
# Lệnh có sẵn (story 4.7 phần A): `evaluate_order_slots`, `evaluate_order_slot`.
# ---------------------------------------------------------------------------

OWN_ORDER = 77
OTHER_ORDER = 88


def test_own_reservation_is_left_out_but_others_still_count():
    moving = box("F5-31-2-1", leaving_order_id=OWN_ORDER)
    create_claim(moving, "F6-12-1-1", "RESERVED", seq=500, holder_order_id=OWN_ORDER)
    box("F6-12-2-1", "RESERVED", seq=501, holder_order_id=OTHER_ORDER)

    cells = by_code(
        services.evaluate_order_slots(OWN_ORDER, moving.pk, "F6", 12, leaving=True),
    )

    own = cells["F6-12-1-1"]
    assert own.state is SlotState.EMPTY
    assert own.eligible
    assert own.rests_on is None
    # Ô ngay trên ô giữ chỗ cũ của chính lệnh: không còn chỗ tựa.
    assert codes(cells["F6-12-1-2"]) == ["HC-2"]
    assert codes(cells["F6-12-2-1"]) == ["HC-1"]
    assert cells["F6-12-2-2"].rests_on == OTHER_ORDER
    single = services.evaluate_order_slot(
        OWN_ORDER,
        moving.pk,
        S("F6-12-1-1"),
        leaving=True,
    )
    assert single == own
    # Bộ chọn ô dời container (lệnh mới) vẫn thấy ô đó đang giữ chỗ.
    assert codes(
        by_code(services.evaluate_slots(moving.pk, "F6", 12))["F6-12-1-1"],
    ) == [
        "HC-1",
    ]


def test_source_is_leaving_only_when_asked():
    moving = box("F5-31-2-1")

    leaving = by_code(
        services.evaluate_order_slots(OWN_ORDER, moving.pk, "F5", 31, leaving=True),
    )
    staying = by_code(
        services.evaluate_order_slots(OWN_ORDER, moving.pk, "F5", 31, leaving=False),
    )

    assert codes(leaving["F5-31-2-2"]) == ["HC-2"]
    assert staying["F5-31-2-2"].eligible
    assert staying["F5-31-2-1"].state is SlotState.SOURCE
