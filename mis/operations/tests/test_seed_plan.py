"""Kế hoạch dữ liệu bãi mẫu `operations.rules.seed_plan` (story 2.6): Python thuần.

Các dòng thuần của bảng I/O ở quy mô 1.0 (tất định, HC, lấp đầy, số container,
reefer), cùng thiết bị, chuyến, lịch sử và quy mô nhỏ.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC
from datetime import datetime
from datetime import timedelta

import pytest

from mis.audit.rules.events import YardExit
from mis.catalog.rules.equipment import EquipmentType
from mis.catalog.rules.layout import BLOCK_CODES
from mis.catalog.rules.layout import BlockDirection
from mis.common.rules.slot import Slot
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.iso6346 import check_number
from mis.containers.rules.visit import CustomsStatus
from mis.operations.rules import seed_plan
from mis.operations.rules.seed_plan import DepartGate
from mis.operations.rules.seed_plan import MoveVisit
from mis.operations.rules.seed_plan import OpenVisit
from mis.operations.rules.seed_plan import PlaceVisit
from mis.operations.rules.seed_plan import RemoveVisit
from mis.operations.rules.seed_plan import SetCustoms
from mis.yard.rules import hc

NOW = datetime(2026, 11, 24, 8, 0, tzinfo=UTC)
MAX_VGM_KG = 30_480
BAY_SLOTS = 24
CUTOFF_WARNING = timedelta(hours=6)
REAL_LINE_CODES = ("MSC", "MAERSK", "CMA", "COSCO", "EVERGREEN", "ONE", "HAPAG", "ZIM")


@pytest.fixture(scope="module")
def plan() -> seed_plan.SeedPlan:
    return seed_plan.build_plan(42, NOW, 1.0)


@pytest.fixture(scope="module")
def final(plan) -> hc.Projection:
    replayed = seed_plan.replay(plan, max_vgm_kg=MAX_VGM_KG)
    assert replayed.failure is None
    return replayed.projection


def in_yard(plan, final) -> list[seed_plan.VisitSpec]:
    return [
        plan.visits[claim.container.container_id] for claim in final.claims.values()
    ]


def customs(plan) -> dict[int, CustomsStatus]:
    """Cờ hải quan cuối của mỗi lượt (lượt mới là NOT_CLEARED)."""
    status = {}
    for step in plan.steps:
        if isinstance(step, OpenVisit):
            status[step.visit] = CustomsStatus.NOT_CLEARED
        elif isinstance(step, SetCustoms):
            status[step.visit] = step.status
    return status


# ---------------------------------------------------------------------------
# Tất định.
# ---------------------------------------------------------------------------


def test_same_seed_and_scale_give_the_same_plan(plan):
    assert seed_plan.build_plan(42, NOW, 1.0) == plan


def test_another_seed_gives_another_plan(plan):
    other = seed_plan.build_plan(7, NOW, 1.0)

    assert other.visits != plan.visits
    assert other.equipment == plan.equipment
    assert other.voyages == plan.voyages


def test_times_are_offsets_from_now(plan):
    later = seed_plan.build_plan(42, NOW + timedelta(days=1), 1.0)

    assert later.visits == plan.visits
    assert later.steps == plan.steps
    for shifted, voyage in zip(later.voyages, plan.voyages, strict=True):
        assert shifted.eta - voyage.eta == timedelta(days=1)
        assert shifted.cutoff - voyage.cutoff == timedelta(days=1)


@pytest.mark.parametrize("scale", [0, -1.0])
def test_scale_must_be_positive(scale):
    with pytest.raises(ValueError, match="scale phải dương"):
        seed_plan.build_plan(42, NOW, scale)


def test_now_must_have_a_timezone():
    with pytest.raises(ValueError, match="múi giờ"):
        seed_plan.build_plan(42, datetime(2026, 11, 24, 8, 0), 1.0)  # noqa: DTZ001


# ---------------------------------------------------------------------------
# HC.
# ---------------------------------------------------------------------------


def test_every_step_passes_the_hc_kernel_and_the_final_yard_is_clean(plan, final):
    assert hc.existing_violations(final, max_vgm_kg=MAX_VGM_KG) == {}
    assert len(final.claims) == seed_plan.IN_YARD_TOTAL


def test_a_lower_vgm_limit_is_respected():
    lower = seed_plan.build_plan(42, NOW, 0.1, max_vgm_kg=25_000)

    assert max(visit.vgm_kg for visit in lower.visits) <= 25_000  # noqa: PLR2004
    assert seed_plan.replay(lower, max_vgm_kg=25_000).failure is None


def test_in_yard_places_go_tier_by_tier(plan):
    history_end = max(
        index for index, step in enumerate(plan.steps) if isinstance(step, RemoveVisit)
    )
    tiers = [
        step.slot.tier
        for step in plan.steps[history_end:]
        if isinstance(step, PlaceVisit)
    ]

    assert len(tiers) == seed_plan.IN_YARD_TOTAL
    assert tiers == sorted(tiers)


def test_dg_in_one_block_touch_only_the_same_class(plan, final):
    for slot, claim in final.claims.items():
        if not claim.container.is_dg:
            continue
        for bay, row, tier in (
            (slot.bay + 1, slot.row, slot.tier),
            (slot.bay, slot.row + 1, slot.tier),
            (slot.bay, slot.row, slot.tier + 1),
        ):
            neighbor = final.claims.get(Slot(slot.block_code, bay, row, tier))
            if neighbor is not None and neighbor.container.is_dg:
                assert neighbor.container.imdg_class == claim.container.imdg_class
    classes = {
        claim.container.imdg_class
        for slot, claim in final.claims.items()
        if slot.block_code == "F10"
    }
    assert len(classes) > 1


# ---------------------------------------------------------------------------
# Lấp đầy.
# ---------------------------------------------------------------------------


def test_dense_bays_in_at_least_three_blocks(final):
    per_bay = Counter((slot.block_code, slot.bay) for slot in final.claims)
    dense = {
        code
        for (code, _bay), count in per_bay.items()
        if 0.80 <= count / BAY_SLOTS <= 0.95  # noqa: PLR2004
    }

    assert len(dense) >= 3  # noqa: PLR2004
    assert dense <= {code for code, *_ in seed_plan.DENSE_BLOCKS}
    assert all(count / BAY_SLOTS <= 0.95 for count in per_bay.values())  # noqa: PLR2004


def test_containers_crowd_into_about_eight_blocks(final):
    per_block = Counter(slot.block_code for slot in final.claims)
    crowded = [code for code, count in per_block.most_common(8)]

    assert set(crowded) == {code for code, *_ in seed_plan.DENSE_BLOCKS}
    assert sum(per_block[code] for code in crowded) >= 900  # noqa: PLR2004
    assert all(per_block[code] <= 15 for code in per_block if code not in crowded)  # noqa: PLR2004


def test_every_direction_and_kind_is_in_the_yard(plan, final):
    visits = in_yard(plan, final)

    assert {visit.direction for visit in visits} == set(BlockDirection)
    assert {visit.kind for visit in visits} == set(CargoKind)
    assert any(
        visit.kind == CargoKind.RF and visit.direction == BlockDirection.EMPTY
        for visit in visits
    )


def test_ten_to_fifteen_percent_are_not_cleared(plan, final):
    status = customs(plan)
    held = [
        claim
        for claim in final.claims.values()
        if status[claim.container.container_id] == CustomsStatus.NOT_CLEARED
    ]

    assert 0.10 <= len(held) / len(final.claims) <= 0.15  # noqa: PLR2004


# ---------------------------------------------------------------------------
# Số container, thuộc tính.
# ---------------------------------------------------------------------------


def test_every_number_has_a_valid_check_digit_and_a_simulated_owner(plan):
    for visit in plan.visits:
        assert check_number(visit.number) is None
        assert visit.number[:3] in {"TCX", "MIN", "VNL"}
        assert visit.number[3] == "U"
        assert visit.line == visit.number[:3]


def test_in_yard_numbers_are_unique_and_some_numbers_have_several_visits(
    plan,
    final,
):
    numbers = [visit.number for visit in in_yard(plan, final)]
    visits_per_number = Counter(visit.number for visit in plan.visits)

    assert len(set(numbers)) == len(numbers)
    assert sum(1 for count in visits_per_number.values() if count > 1) > 100  # noqa: PLR2004


def test_attributes_of_every_visit(plan):
    for visit in plan.visits:
        assert visit.vgm_kg <= MAX_VGM_KG
        laden = visit.direction != BlockDirection.EMPTY
        assert (visit.seal_no is not None) == laden
        assert (visit.imdg_class is not None) == (visit.kind == CargoKind.DG)
        assert (visit.set_temperature_c is not None) == (
            visit.kind == CargoKind.RF and laden
        )
        if visit.direction == BlockDirection.EXPORT:
            assert visit.voyage is not None
            assert visit.pod is not None
        else:
            assert visit.voyage is None
            assert visit.pod is None


def test_in_yard_exports_go_on_a_voyage_that_has_not_left(plan, final):
    for visit in in_yard(plan, final):
        if visit.direction == BlockDirection.EXPORT:
            assert plan.voyages[visit.voyage].etd > NOW


def test_reefer_blocks_stay_within_their_plugs(plan, final):
    for code in ("H11", "H12"):
        plugged = [
            claim
            for slot, claim in final.claims.items()
            if slot.block_code == code and claim.container.needs_reefer_plug
        ]
        assert 0 < len(plugged) <= plan.layouts[code].reefer_plugs


# ---------------------------------------------------------------------------
# Thiết bị và chuyến.
# ---------------------------------------------------------------------------


def test_equipment(plan):
    sts = [spec for spec in plan.equipment if spec.type == EquipmentType.STS]
    rtgs = [spec for spec in plan.equipment if spec.type == EquipmentType.RTG]

    assert [spec.code for spec in sts] == [f"QC{number}" for number in range(15, 22)]
    assert [spec.code for spec in rtgs] == [f"RTG-{n:02d}" for n in range(1, 21)]
    assert all(not spec.blocks and not spec.maintenance for spec in sts)
    assert [len(spec.blocks) for spec in rtgs[:12]] == [2] * 12
    assert [block for spec in rtgs for block in spec.blocks] == list(BLOCK_CODES)
    assert all(not spec.blocks for spec in rtgs[12:])
    maintenance = [spec for spec in plan.equipment if spec.maintenance]
    assert len(maintenance) == 1
    assert maintenance[0] in rtgs[12:]


def test_voyages_cover_each_schedule_case(plan):
    voyages = plan.voyages
    departed = [voyage for voyage in voyages if voyage.etd < NOW]
    near_cutoff = [
        voyage for voyage in voyages if NOW < voyage.cutoff <= NOW + CUTOFF_WARNING
    ]
    past_cutoff = [voyage for voyage in voyages if voyage.cutoff < NOW < voyage.etb]
    future = [voyage for voyage in voyages if voyage.cutoff > NOW + CUTOFF_WARNING]

    assert len(voyages) == 6  # noqa: PLR2004
    assert (len(departed), len(near_cutoff), len(past_cutoff), len(future)) == (
        1,
        1,
        1,
        3,
    )
    for voyage in voyages:
        assert voyage.eta <= voyage.etb <= voyage.etd
        assert voyage.cutoff < voyage.etb
        assert voyage.line in seed_plan.OWNERS
        for code in REAL_LINE_CODES:
            assert code not in voyage.vessel_name.split()
            assert code not in voyage.line.split()
    assert len({voyage.vessel_name for voyage in voyages}) == 6  # noqa: PLR2004


# ---------------------------------------------------------------------------
# Lịch sử.
# ---------------------------------------------------------------------------


def test_history_departs_by_vessel_or_by_gate(plan):
    removes = [step for step in plan.steps if isinstance(step, RemoveVisit)]
    gates = {step.visit for step in plan.steps if isinstance(step, DepartGate)}
    moves = Counter(step.visit for step in plan.steps if isinstance(step, MoveVisit))

    assert len(removes) == seed_plan.HISTORY_VISITS
    for step in removes:
        visit = plan.visits[step.visit]
        assert moves[step.visit] == 1
        if visit.direction == BlockDirection.EXPORT:
            assert step.exit_via == YardExit.VESSEL
            assert step.visit not in gates
            assert visit.voyage == seed_plan.DEPARTED_VOYAGE
        else:
            assert step.exit_via == YardExit.TRUCK
            assert step.visit in gates


def test_events_and_departed_visits_reach_ten_thousand(plan):
    kinds = Counter(type(step) for step in plan.steps)
    events = kinds[PlaceVisit] + kinds[MoveVisit] + kinds[RemoveVisit]
    departed = (
        sum(
            1
            for step in plan.steps
            if isinstance(step, RemoveVisit) and step.exit_via == YardExit.VESSEL
        )
        + kinds[DepartGate]
    )

    assert departed == seed_plan.HISTORY_VISITS
    assert events + departed >= 10_000  # noqa: PLR2004


# ---------------------------------------------------------------------------
# Quy mô nhỏ.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("scale", [0.01, 0.05])
def test_small_scale_keeps_every_branch(scale):
    small = seed_plan.build_plan(42, NOW, scale)
    replayed = seed_plan.replay(small)
    visits = [
        small.visits[claim.container.container_id]
        for claim in replayed.projection.claims.values()
    ]
    status = customs(small)

    assert replayed.failure is None
    assert hc.existing_violations(replayed.projection, max_vgm_kg=MAX_VGM_KG) == {}
    assert {visit.direction for visit in visits} == set(BlockDirection)
    assert {visit.kind for visit in visits} == set(CargoKind)
    assert CustomsStatus.NOT_CLEARED in {
        status[claim.container.container_id]
        for claim in replayed.projection.claims.values()
    }
    assert 0 < len(visits) < seed_plan.IN_YARD_TOTAL
    assert sum(isinstance(step, RemoveVisit) for step in small.steps) == round(
        seed_plan.HISTORY_VISITS * scale,
    )
    # Cách bố trí như quy mô 1.0: mọi block dồn có bay 80-95%, có reefer rỗng, dải DG.
    per_bay = Counter(
        (slot.block_code, slot.bay) for slot in replayed.projection.claims
    )
    dense = {
        code
        for (code, _bay), count in per_bay.items()
        if 0.80 <= count / BAY_SLOTS <= 0.95  # noqa: PLR2004
    }
    assert dense == {code for code, *_ in seed_plan.DENSE_BLOCKS}
    assert any(
        visit.kind == CargoKind.RF and visit.direction == BlockDirection.EMPTY
        for visit in visits
    )
    assert seed_plan.BAND_IMDG_CLASS in {visit.imdg_class for visit in visits}


# ---------------------------------------------------------------------------
# replay và lỗi của kế hoạch.
# ---------------------------------------------------------------------------


def hand_plan(plan, steps) -> seed_plan.SeedPlan:
    """Kế hoạch dựng tay: bố cục thật, hai lượt hàng xuất GP, các bước cho sẵn."""
    visit = seed_plan.VisitSpec(
        number="TCXU0759543",
        direction=BlockDirection.EXPORT,
        kind=CargoKind.GP,
        vgm_kg=20_000,
        line="TCX",
    )
    return seed_plan.SeedPlan(
        now=NOW,
        blocks=plan.blocks,
        equipment=(),
        voyages=(),
        visits=(visit, visit),
        steps=tuple(steps),
    )


def test_replay_reports_the_first_violating_step(plan):
    bad = hand_plan(
        plan,
        [
            OpenVisit(0),
            SetCustoms(0, CustomsStatus.CLEARED),
            PlaceVisit(0, Slot("F1", 1, 1, 1)),
            OpenVisit(1),
            PlaceVisit(1, Slot("F1", 5, 1, 2)),
            DepartGate(1),
            PlaceVisit(1, Slot("F1", 6, 1, 3)),
        ],
    )

    replayed = seed_plan.replay(bad)

    assert replayed.failure is not None
    index, violations = replayed.failure
    assert index == 4  # noqa: PLR2004
    assert hc.HcCode.HC_2 in {violation.code for violation in violations}
    # Bãi dừng ngay trước bước vi phạm.
    assert list(replayed.projection.claims) == [Slot("F1", 1, 1, 1)]


def test_replay_refuses_an_unknown_step(plan):
    with pytest.raises(TypeError, match="loại bước lạ"):
        seed_plan.replay(hand_plan(plan, [OpenVisit(0), "PLACE"]))


def test_build_plan_raises_when_replay_finds_a_violation(monkeypatch):
    violation = hc.HcViolation(code=hc.HcCode.HC_2, message="Vi phạm HC-2: giả lập.")

    def failing(plan, *, max_vgm_kg):
        return seed_plan.Replay(
            projection=hc.project(plan.layouts, []),
            failure=(3, (violation,)),
        )

    monkeypatch.setattr(seed_plan, "replay", failing)

    with pytest.raises(ValueError, match="vi phạm HC ở bước 3: Vi phạm HC-2: giả lập"):
        seed_plan.build_plan(42, NOW, 0.01)


# ---------------------------------------------------------------------------
# Bố cục mặc định 6 x 38 x 4 (spec 38 bay, 19/12/2026).
# ---------------------------------------------------------------------------

DEFAULT_BAYS = 38


def test_every_planned_slot_fits_the_38_bay_layout(plan, final):
    bays = {block.code: block.layout.bays for block in seed_plan.default_blocks()}
    assert bays == dict.fromkeys(BLOCK_CODES, DEFAULT_BAYS)
    slots = [step.slot for step in plan.steps if isinstance(step, PlaceVisit)]
    slots += [step.target for step in plan.steps if isinstance(step, MoveVisit)]

    assert slots
    assert max(slot.bay for slot in slots) <= DEFAULT_BAYS
    assert max(slot.bay for slot in final.claims) <= DEFAULT_BAYS


@pytest.mark.parametrize("scale", [1.4, 2.0])
def test_scale_beyond_the_38_bay_capacity_is_refused(scale):
    with pytest.raises(ValueError, match="không đủ bay cho"):
        seed_plan.build_plan(42, NOW, scale)
