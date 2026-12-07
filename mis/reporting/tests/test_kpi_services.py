"""KPI dùng chung (`reporting.services`, story 8.1) trên bộ dữ liệu có đáp số biết
trước.

Sự kiện ghi thẳng bằng ORM với `occurred_at` tường minh (services ghi `now()` giống
nhau trong một test; sổ chỉ chặn UPDATE/DELETE, INSERT được). Khoảng xem là ngày
10/11/2026 giờ Việt Nam.

Mười lần nâng hạ theo lệnh trong khoảng (hai lần đảo chuyển), một lần đặt YARD_IN bị
hoàn tác:

| # | giờ   | container | thao tác              | lệnh      | RTG |
|---|-------|-----------|-----------------------|-----------|-----|
| 1 | 08:05 | c1        | PLACE F1-1-1-1        | YARD_IN   | A   |
| 2 | 08:30 | c2        | PLACE F1-1-2-1        | YARD_IN   | A   |
| 3 | 08:50 | c3        | PLACE F1-1-3-1        | YARD_IN   | A   |
| 4 | 09:00 | c4 (tàu)  | PLACE H1-1-1-1        | DISCHARGE | B   |
| 5 | 09:20 | c5 (tàu)  | PLACE H1-1-2-1        | DISCHARGE | B   |
| 6 | 09:40 | c4 (tàu)  | MOVE → H1-2-1-1       | RESHUFFLE | B   |
| 7 | 10:10 | c1        | MOVE → F1-2-1-1       | RESHUFFLE | A   |
| 8 | 11:00 | c6        | PLACE F2-1-1-1        | YARD_IN   | B   |
| 9 | 12:00 | c7        | PLACE F2-1-2-1 (bù)   | YARD_IN   | B   |
| 10| 15:00 | c6        | REMOVE F2-1-1-1       | YARD_OUT  | B   |

Ngoài ra: lần đặt trước khoảng (c8) và đúng lúc hết khoảng (c9) không tính; c11 (tàu)
đặt bằng SEED hôm trước, nhấc bằng CORRECTION 10:00 (dwell 24 giờ); c13 chưa rời
bãi; c14 nhấc rồi bị hoàn tác (không tính dwell).
"""

from __future__ import annotations

import itertools
from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from mis.audit.models import OperationEvent
from mis.catalog import services as catalog_services
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.gate.models import GateTransaction
from mis.gate.models import TruckVisit
from mis.identity.tests.factories import UserFactory
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderStatus
from mis.reporting import services
from mis.reporting.rules import kpi as kpi_rules
from mis.reporting.rules import overview as overview_rules
from mis.reporting.rules.kpi import BreakdownRow
from mis.reporting.rules.kpi import Dimension
from mis.reporting.rules.kpi import KpiCode
from mis.reporting.rules.periods import day_range
from mis.yard.tests.factories import create_claim

pytestmark = pytest.mark.django_db

VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")
DAY = day_range(date(2026, 11, 10))
_SERIALS = itertools.count(810_001)
_ORDER_IDS = itertools.count(1)


def vn(day: int, hour: int, minute: int = 0) -> datetime:
    """Giờ Việt Nam trong tháng 11/2026."""
    return datetime(2026, 11, day, hour, minute, tzinfo=VIETNAM)


def window(**values: Any) -> services.KpiFilter:
    return services.KpiFilter(start=DAY.start, end=DAY.end, **values)


class Yard:
    """Bộ dữ liệu: block, RTG, chuyến, lượt container, và hàm ghi sự kiện."""

    # Hai lượt rời bãi trong khoảng (fixture `yard` gán), dùng lại cho lượt xe.
    c6: int
    c11: int

    def __init__(self) -> None:
        self.blocks = {block.code: block.pk for block in create_default_blocks()}
        self.rtg_a = create_equipment("RTG01").pk
        self.rtg_b = create_equipment("RTG02").pk
        self.visit = create_vessel_visit()

    def container(self, *, vessel: bool = False) -> int:
        values: dict[str, Any] = {"stage": "IN_YARD"}
        if vessel:
            values["vessel_visit"] = self.visit
        return create_container(container_number(next(_SERIALS)), **values).pk

    def _slot(self, prefix: str, code: str) -> dict[str, Any]:
        block, bay, row, tier = code.split("-")
        return {
            f"{prefix}block_id": self.blocks[block],
            f"{prefix}block_code": block,
            f"{prefix}bay": int(bay),
            f"{prefix}row": int(row),
            f"{prefix}tier": int(tier),
        }

    def event(  # noqa: PLR0913 (các phần của một sự kiện, gọi bằng tên)
        self,
        kind: str,
        container_id: int,
        at: datetime,
        *,
        source: str | None = None,
        target: str | None = None,
        cause: str = "ORDER",
        order_kind: str = "YARD_IN",
        rtg: int | None = None,
        reverses: OperationEvent | None = None,
    ) -> OperationEvent:
        fields: dict[str, Any] = {
            "occurred_at": at,
            "kind": kind,
            "cause": cause,
            "container_id": container_id,
            "container_number": "TCXU0759543",
            "actor_kind": "SYSTEM",
            "correlation_id": uuid4(),
            "exit_via": "TRUCK" if kind == "REMOVE" else "",
            **(self._slot("src_", source) if source else {}),
            **(self._slot("dst_", target) if target else {}),
        }
        if cause == "ORDER":
            fields |= {
                "order_id": next(_ORDER_IDS),
                "order_kind": order_kind,
                "equipment_id": rtg,
            }
        if reverses is not None:
            fields["reverses_id"] = reverses.pk
        return OperationEvent.objects.create(**fields)


@pytest.fixture
def yard() -> Yard:
    """Bộ dữ liệu của docstring module."""
    data = Yard()
    a, b = data.rtg_a, data.rtg_b
    c1, c2, c3 = data.container(), data.container(), data.container()
    c4, c5 = data.container(vessel=True), data.container(vessel=True)
    c6, c7, c8, c9 = (data.container() for _ in range(4))
    c11 = data.container(vessel=True)
    c13, c14 = data.container(), data.container()
    data.c6, data.c11 = c6, c11
    event = data.event

    # Trước khoảng: c8 theo lệnh (không tính), c11, c13, c14 từ dữ liệu mẫu.
    event("PLACE", c8, vn(9, 23), target="F1-3-1-1", rtg=a)
    event("PLACE", c11, vn(9, 10), target="H2-1-1-1", cause="SEED")
    event("PLACE", c13, vn(9, 10), target="H2-1-3-1", cause="SEED")
    event("PLACE", c14, vn(9, 10), target="H2-1-4-1", cause="SEED")
    # Trong khoảng.
    event("PLACE", c1, vn(10, 8, 5), target="F1-1-1-1", rtg=a)
    event("PLACE", c2, vn(10, 8, 30), target="F1-1-2-1", rtg=a)
    event("PLACE", c3, vn(10, 8, 50), target="F1-1-3-1", rtg=a)
    event("PLACE", c4, vn(10, 9), target="H1-1-1-1", order_kind="DISCHARGE", rtg=b)
    event("PLACE", c5, vn(10, 9, 20), target="H1-1-2-1", order_kind="DISCHARGE", rtg=b)
    event(
        "MOVE",
        c4,
        vn(10, 9, 40),
        source="H1-1-1-1",
        target="H1-2-1-1",
        order_kind="RESHUFFLE",
        rtg=b,
    )
    event("REMOVE", c11, vn(10, 10), source="H2-1-1-1", cause="CORRECTION")
    event(
        "MOVE",
        c1,
        vn(10, 10, 10),
        source="F1-1-1-1",
        target="F1-2-1-1",
        order_kind="RESHUFFLE",
        rtg=a,
    )
    event("PLACE", c6, vn(10, 11), target="F2-1-1-1", rtg=b)
    undone = event("PLACE", c7, vn(10, 12), target="F2-1-2-1", rtg=b)
    event("REMOVE", c7, vn(10, 12, 1), source="F2-1-2-1", cause="UNDO", reverses=undone)
    removed = event("REMOVE", c14, vn(10, 14), source="H2-1-4-1", cause="CORRECTION")
    event(
        "PLACE",
        c14,
        vn(10, 14, 1),
        target="H2-1-4-1",
        cause="UNDO",
        reverses=removed,
    )
    event("REMOVE", c6, vn(10, 15), source="F2-1-1-1", order_kind="YARD_OUT", rtg=b)
    # Đúng lúc hết khoảng: không tính (khoảng nửa mở).
    event("PLACE", c9, DAY.end, target="F1-4-1-1", rtg=a)
    return data


# ---------------------------------------------------------------------------
# Tỷ lệ đảo chuyển.
# ---------------------------------------------------------------------------


def test_reshuffle_rate_skips_reversed_pair(yard):
    result = services.reshuffle_rate_kpi(window())

    assert result.code == KpiCode.RESHUFFLE_RATE
    assert (result.value, result.sample_size) == (22.2, 9)
    assert result.breakdown == (
        BreakdownRow(Dimension.ZONE, "F", "Khu F", 16.7, 1, 6),
        BreakdownRow(Dimension.ZONE, "H", "Khu H", 33.3, 1, 3),
    )
    assert result.ignored_filters == ()
    assert result.definition == kpi_rules.RESHUFFLE_RATE_DEFINITION


def test_reshuffle_rate_filters_by_zone_block_and_vessel(yard):
    by_zone = services.reshuffle_rate_kpi(window(zone="H"))
    assert (by_zone.value, by_zone.sample_size) == (33.3, 3)
    by_block = services.reshuffle_rate_kpi(window(block_codes={"F1"}))
    assert (by_block.value, by_block.sample_size) == (25.0, 4)
    by_vessel = services.reshuffle_rate_kpi(window(vessel_visit_id=yard.visit.pk))
    assert (by_vessel.value, by_vessel.sample_size) == (33.3, 3)


def test_reshuffle_rate_without_lifts_is_none(yard):
    result = services.reshuffle_rate_kpi(
        services.KpiFilter(start=vn(12, 0), end=vn(13, 0)),
    )

    assert result.value is None
    assert result.sample_size == 0


def test_vessel_without_containers_has_no_sample(yard):
    other = create_vessel_visit(voyage_no="999S")

    result = services.reshuffle_rate_kpi(window(vessel_visit_id=other.pk))

    assert result.value is None
    assert result.sample_size == 0


# ---------------------------------------------------------------------------
# Năng suất RTG.
# ---------------------------------------------------------------------------


def test_rtg_productivity_by_active_clock_hours(yard):
    result = services.rtg_productivity_kpi(window())

    # A: 4 lệnh trong khung 08:00 và 10:00; B: 5 lệnh trong 09:00, 11:00, 15:00.
    assert (result.value, result.sample_size) == (1.8, 9)
    assert result.breakdown == (
        BreakdownRow(Dimension.RTG, str(yard.rtg_a), "RTG01", 2.0, 4, 2),
        BreakdownRow(Dimension.RTG, str(yard.rtg_b), "RTG02", 1.7, 5, 3),
    )


def test_rtg_productivity_with_vessel_filter_and_without_sample(yard):
    by_vessel = services.rtg_productivity_kpi(window(vessel_visit_id=yard.visit.pk))
    empty = services.rtg_productivity_kpi(
        services.KpiFilter(start=vn(12, 0), end=vn(13, 0)),
    )

    assert (by_vessel.value, [row.label for row in by_vessel.breakdown]) == (
        3.0,
        ["RTG02"],
    )
    assert empty.value is None
    assert empty.breakdown == ()


# ---------------------------------------------------------------------------
# Dwell time.
# ---------------------------------------------------------------------------


def test_dwell_counts_only_settled_removals(yard):
    result = services.dwell_time_kpi(window())

    # c6: 4 giờ; c11: 24 giờ. c7 (REMOVE của hoàn tác), c14 (REMOVE bị bù), c13
    # (chưa rời bãi) không tính.
    assert (result.value, result.extra, result.sample_size) == (14.0, {"p95": 24.0}, 2)


def test_dwell_filters_by_zone_and_vessel(yard):
    by_zone = services.dwell_time_kpi(window(zone="F"))
    assert (by_zone.value, by_zone.sample_size) == (4.0, 1)
    by_vessel = services.dwell_time_kpi(window(vessel_visit_id=yard.visit.pk))
    assert (by_vessel.value, by_vessel.sample_size) == (24.0, 1)


def test_dwell_skips_visits_without_place():
    data = Yard()
    lone = data.container()
    data.event("REMOVE", lone, vn(10, 9), source="F1-1-1-1", cause="CORRECTION")

    result = services.dwell_time_kpi(window())

    assert result.value is None
    assert result.sample_size == 0
    assert result.extra == {"p95": None}


def test_dwell_starts_at_first_place_not_undo_or_reversed_place():
    data = Yard()
    visit = data.container()
    # PLACE theo lệnh bị hoàn tác: không phải lần đặt đầu tiên.
    undone = data.event("PLACE", visit, vn(9, 8), target="F1-1-1-1", rtg=data.rtg_a)
    data.event(
        "REMOVE",
        visit,
        vn(9, 8, 1),
        source="F1-1-1-1",
        cause="UNDO",
        reverses=undone,
    )
    data.event("PLACE", visit, vn(9, 10), target="F1-1-1-1", cause="SEED")
    # Nhấc rồi bị hoàn tác (PLACE của hoàn tác không tính), rồi nhấc thật.
    removed = data.event(
        "REMOVE",
        visit,
        vn(10, 9),
        source="F1-1-1-1",
        cause="CORRECTION",
    )
    data.event(
        "PLACE",
        visit,
        vn(10, 9, 1),
        target="F1-1-1-1",
        cause="UNDO",
        reverses=removed,
    )
    data.event(
        "REMOVE",
        visit,
        vn(10, 12),
        source="F1-1-1-1",
        order_kind="YARD_OUT",
        rtg=data.rtg_a,
    )

    result = services.dwell_time_kpi(window())

    # Từ PLACE SEED 09/11 10:00 tới REMOVE 10/11 12:00.
    assert (result.value, result.sample_size) == (26.0, 1)


def test_dwell_uses_the_last_removal_in_range():
    data = Yard()
    visit = data.container()
    data.event("PLACE", visit, vn(9, 10), target="F1-1-1-1", cause="SEED")
    data.event("REMOVE", visit, vn(10, 8), source="F1-1-1-1", cause="CORRECTION")
    data.event("PLACE", visit, vn(10, 9), target="F1-1-2-1", cause="CORRECTION")
    data.event("REMOVE", visit, vn(10, 11), source="F1-1-2-1", cause="CORRECTION")

    result = services.dwell_time_kpi(window())

    # Từ PLACE đầu tiên (09/11 10:00) tới REMOVE sau cùng (10/11 11:00).
    assert (result.value, result.sample_size) == (25.0, 1)


# ---------------------------------------------------------------------------
# Lấp đầy và tồn bãi.
# ---------------------------------------------------------------------------


def _capacity(*codes: str) -> int:
    return sum(
        overview_rules.block_capacity(block.rows, block.bays, block.tier_limit)
        for block in catalog_services.list_blocks().items
        if block.code in codes
    )


def _occupied(result: kpi_rules.KpiResult) -> dict[str, int]:
    return {
        row.key: row.numerator
        for row in result.breakdown
        if row.dimension == Dimension.BLOCK and row.numerator
    }


def test_yard_fill_in_the_past_replays_events_before_end(yard):
    result = services.yard_fill_kpi(window(vessel_visit_id=yard.visit.pk))

    # c1, c2, c3, c8 ở F1; c4, c5 ở H1; c13, c14 ở H2. c9 đặt đúng lúc hết khoảng.
    assert _occupied(result) == {"F1": 4, "H1": 2, "H2": 2}
    assert (result.sample_size, result.value) == (
        8,
        overview_rules.fill_percent(8, _capacity(*yard.blocks)),
    )
    assert result.ignored_filters == ("start", "vessel_visit_id")
    zones = [row for row in result.breakdown if row.dimension == Dimension.ZONE]
    assert [(row.key, row.numerator) for row in zones] == [("F", 4), ("H", 4)]


def test_yard_fill_counts_only_events_before_the_moment(yard):
    result = services.yard_fill_kpi(
        services.KpiFilter(start=DAY.start, end=vn(10, 11, 30)),
    )

    # c6 vừa đặt ở F2 lúc 11:00; c11 đã nhấc lúc 10:00; c1 đã dời trong F1.
    assert _occupied(result) == {"F1": 4, "F2": 1, "H1": 2, "H2": 2}


def test_yard_fill_filters_blocks_and_zone(yard):
    result = services.yard_fill_kpi(window(block_codes={"F1", "H1"}))

    assert result.value == overview_rules.fill_percent(6, _capacity("F1", "H1"))
    assert [row.key for row in result.breakdown] == ["F1", "H1", "F", "H"]
    only_h = services.yard_fill_kpi(window(zone="H"))
    assert {row.key for row in only_h.breakdown} == {f"H{n}" for n in range(1, 13)} | {
        "H",
    }


def test_yard_fill_now_reads_current_claims(yard):
    # Cuối khoảng ở tương lai: đếm claim hiện tại (test không có claim nào), không gộp
    # sự kiện.
    result = services.yard_fill_kpi(
        services.KpiFilter(start=DAY.start, end=timezone.now() + timedelta(days=1)),
    )

    assert result.value == 0.0
    assert result.sample_size == 0


def test_yard_fill_now_counts_claims_and_matches_replay():
    data = Yard()
    placed = {
        data.container(): "F1-1-1-1",
        data.container(): "F1-1-2-1",
        data.container(): "H1-1-1-1",
    }
    for container_id, code in placed.items():
        data.event("PLACE", container_id, vn(9, 10), target=code, cause="SEED")
        create_claim(Container.objects.get(pk=container_id), code)

    now = services.yard_fill_kpi(
        services.KpiFilter(start=DAY.start, end=timezone.now() + timedelta(days=1)),
    )
    past = services.yard_fill_kpi(window())

    assert _occupied(now) == {"F1": 2, "H1": 1}
    by_block = {row.key: row.value for row in now.breakdown}
    assert (by_block["F1"], by_block["H1"]) == (
        overview_rules.fill_percent(2, _capacity("F1")),
        overview_rules.fill_percent(1, _capacity("H1")),
    )
    assert now.value == overview_rules.fill_percent(3, _capacity(*data.blocks))
    assert past == now


def test_yard_fill_cuts_by_id_when_occurred_at_is_out_of_order():
    data = Yard()
    visit = data.container()
    # PLACE ghi trước (id nhỏ) nhưng transaction bắt đầu muộn hơn MOVE ghi sau nó.
    data.event("PLACE", visit, vn(10, 12), target="F1-1-1-1", cause="SEED")
    data.event(
        "MOVE",
        visit,
        vn(10, 11),
        source="F1-1-1-1",
        target="F2-1-1-1",
        cause="CORRECTION",
    )

    result = services.yard_fill_kpi(
        services.KpiFilter(start=DAY.start, end=vn(10, 11, 30)),
    )

    assert _occupied(result) == {"F2": 1}


def test_yard_fill_without_blocks_is_none():
    result = services.yard_fill_kpi(window())

    assert result.value is None
    assert result.breakdown == ()


# ---------------------------------------------------------------------------
# Thời gian xe trong cảng.
# ---------------------------------------------------------------------------


def _truck_visit(
    container_id: int,
    status: str,
    gated_in: datetime | None = None,
    gated_out: datetime | None = None,
) -> TruckVisit:
    serial = next(_SERIALS)
    customer = UserFactory.create(role="CUSTOMER")
    assert customer.company is not None
    row = GateTransaction.objects.create(
        company=customer.company,
        created_by=customer,
        container_id=container_id,
        kind="IMPORT_PICKUP",
        cargo_kind="GP",
        document_no="DO-1",
        expected_date=date(2026, 11, 10),
        status="APPROVED",
        code=f"GD-{serial}",
        decided_at=gated_in or vn(10, 0),
        decided_by=UserFactory.create(role="GATE"),
    )
    values: dict[str, Any] = {}
    if gated_in is not None:
        values |= {"gated_in_at": gated_in, "lane_in": "IN1"}
    if gated_out is not None:
        values |= {"gated_out_at": gated_out, "lane_out": "OUT1"}
    return TruckVisit.objects.create(
        code=f"LX-{serial}",
        transaction=row,
        status=status,
        **values,
    )


@pytest.fixture
def trucks(yard):
    _truck_visit(yard.c6, "GATED_OUT", vn(10, 10), vn(10, 10, 30))
    _truck_visit(yard.c11, "GATED_OUT", vn(10, 11), vn(10, 12))
    # Chưa ra cổng; ra cổng trước khoảng: không tính.
    _truck_visit(yard.container(), "GATED_IN", vn(10, 9))
    _truck_visit(yard.container(), "GATED_OUT", vn(9, 20), vn(9, 21))
    return yard


def test_truck_turnaround_mean_and_p95(trucks):
    result = services.truck_turnaround_kpi(window())

    assert (result.value, result.extra, result.sample_size) == (45.0, {"p95": 60.0}, 2)
    assert result.unit == "phút"


def test_truck_turnaround_ignores_zone_and_filters_vessel(trucks):
    by_zone = services.truck_turnaround_kpi(window(zone="F", block_codes={"F1"}))
    by_vessel = services.truck_turnaround_kpi(window(vessel_visit_id=trucks.visit.pk))

    assert (by_zone.value, by_zone.ignored_filters) == (45.0, ("block_codes", "zone"))
    assert (by_vessel.value, by_vessel.sample_size) == (60.0, 1)


def test_truck_turnaround_without_visits_is_none(yard):
    result = services.truck_turnaround_kpi(window())

    assert result.value is None
    assert result.extra == {"p95": None}


# ---------------------------------------------------------------------------
# Số lệnh theo trạng thái.
# ---------------------------------------------------------------------------


def _order(container_id: int, status: str, plan: VesselPlan | None = None) -> None:
    serial = next(_SERIALS)
    WorkOrder.objects.create(
        code=f"L-{serial}",
        kind="TRANSFER",
        status=status,
        origin="PLAN" if plan else "DISPATCHER",
        container_id=container_id,
        vessel_plan=plan,
    )


def test_orders_by_status_snapshot_with_vessel_filter(yard):
    plan = VesselPlan.objects.create(
        code="KH-900001",
        vessel_visit=yard.visit,
        status="APPROVED",
    )
    _order(yard.container(), "PLANNING")
    _order(yard.container(), "DONE")
    _order(yard.container(), "DONE", plan)
    _order(yard.container(), "RELEASED", plan)

    result = services.orders_by_status_kpi(window(zone="F"))
    by_vessel = services.orders_by_status_kpi(window(vessel_visit_id=yard.visit.pk))

    assert (result.value, [row.value for row in result.breakdown]) == (
        4,
        [1, 0, 1, 0, 0, 2, 0],
    )
    assert result.ignored_filters == ("start", "end", "zone")
    assert (by_vessel.value, [row.value for row in by_vessel.breakdown]) == (
        2,
        [0, 0, 1, 0, 0, 1, 0],
    )


def test_orders_by_status_without_orders_lists_seven_zeros(yard):
    result = services.orders_by_status_kpi(window())

    assert result.value == 0
    assert [row.value for row in result.breakdown] == [0] * len(OrderStatus)


# ---------------------------------------------------------------------------
# Chung: định nghĩa, `all_kpis`, lỗi bộ lọc.
# ---------------------------------------------------------------------------


def test_all_kpis_match_each_function_and_have_definitions(trucks):
    kpi_filter = window(zone="F")

    results = services.all_kpis(kpi_filter)

    assert [result.code for result in results] == list(KpiCode)
    assert results == [
        services.reshuffle_rate_kpi(kpi_filter),
        services.truck_turnaround_kpi(kpi_filter),
        services.rtg_productivity_kpi(kpi_filter),
        services.yard_fill_kpi(kpi_filter),
        services.dwell_time_kpi(kpi_filter),
        services.orders_by_status_kpi(kpi_filter),
    ]
    for result in results:
        assert result.definition.strip()
        assert result.definition == kpi_rules.KPI_META[result.code].definition


@pytest.mark.parametrize(
    ("values", "field"),
    [
        pytest.param({"start": DAY.end, "end": DAY.start}, "end", id="nguoc"),
        pytest.param({"start": DAY.start, "end": DAY.start}, "end", id="bang-nhau"),
        pytest.param(
            {"start": datetime(2026, 11, 10), "end": DAY.end},  # noqa: DTZ001 (lỗi đang thử)
            "start",
            id="khong-mui-gio",
        ),
        pytest.param({"zone": "X"}, "zone", id="khu-la"),
        pytest.param({"block_codes": {"Z1"}}, "block_codes", id="block-la"),
        pytest.param({"vessel_visit_id": 2**63}, "vessel_visit_id", id="tau-qua-lon"),
        pytest.param({"vessel_visit_id": 0}, "vessel_visit_id", id="tau-0"),
        pytest.param(
            {"vessel_visit_id": 999_999},
            "vessel_visit_id",
            id="tau-khong-co",
        ),
    ],
)
def test_invalid_filter_is_validation_error(yard, values, field):
    kpi_filter = services.KpiFilter(**{"start": DAY.start, "end": DAY.end, **values})

    for function in (services.reshuffle_rate_kpi, services.all_kpis):
        with pytest.raises(DomainError) as caught:
            function(kpi_filter)
        assert caught.value.code == ErrorCode.VALIDATION_ERROR
        assert list(caught.value.fields) == [field]


# ---------------------------------------------------------------------------
# Nâng hạ theo giờ (story 8.2).
# ---------------------------------------------------------------------------


def test_hourly_moves_sum_equals_reshuffle_denominator(yard):
    for kpi_filter in (
        window(),
        window(zone="H"),
        window(block_codes={"F1"}),
        window(vessel_visit_id=yard.visit.pk),
    ):
        buckets = services.hourly_moves(kpi_filter)

        assert len(buckets) == 24  # noqa: PLR2004
        assert sum(bucket.count for bucket in buckets) == (
            services.reshuffle_rate_kpi(kpi_filter).sample_size
        )


def test_hourly_moves_by_vietnam_hour_skip_reversed_pair(yard):
    counts = {
        bucket.start: bucket.count
        for bucket in services.hourly_moves(window())
        if bucket.count
    }

    # c7 lúc 12:00 bị hoàn tác: không tính; REMOVE CORRECTION 10:00 không theo lệnh;
    # c9 đúng lúc hết khoảng không tính.
    assert counts == {
        vn(10, 8): 3,
        vn(10, 9): 3,
        vn(10, 10): 1,
        vn(10, 11): 1,
        vn(10, 15): 1,
    }
    assert vn(10, 12) not in counts


def test_hourly_moves_start_at_vietnam_midnight(yard):
    buckets = services.hourly_moves(window())

    assert buckets[0].start == DAY.start == vn(10, 0)
    assert buckets[0].start.astimezone(UTC) == datetime(
        2026,
        11,
        9,
        17,
        tzinfo=UTC,
    )
    assert all(bucket.count == 0 for bucket in buckets[:8])


def test_hourly_moves_rejects_bad_filter(yard):
    with pytest.raises(DomainError) as caught:
        services.hourly_moves(services.KpiFilter(start=DAY.end, end=DAY.start))

    assert caught.value.code == ErrorCode.VALIDATION_ERROR
