"""Retro Epic 6 B6: kế hoạch thay thế giữ lại việc của người.

Tàu đổi lịch: lệnh cũ đang có sự cố, RTG gán tay hay ô sửa tay không bị thay bằng lệnh
mới mà chuyển nguyên sang kế hoạch thay thế (R8). Dòng thay thế giữ đúng ô của lệnh cũ
thì nhận luôn claim, nên lệnh nằm trên không bị tạm dừng `HC_2` (R11). Bất biến
claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.catalog.tests.factories import schedule_with_cutoff
from mis.common.actors import user_actor
from mis.operations.models import OrderDependency
from mis.operations.models import VesselListItem
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import incident
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import operator_on
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import leaving_of
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import succeed_job
from mis.operations.tests.test_held_load_release import approved_plan
from mis.operations.tests.test_held_load_release import in_yard
from mis.operations.tests.test_vessel_plan_actions import entries
from mis.operations.tests.test_vessel_plan_actions import recompute
from mis.operations.tests.test_vessel_plan_actions import retarget_item
from mis.operations.tests.test_vessel_plan_approve import approve
from mis.operations.tests.test_vessel_plan_replacement import SIDE_BY_SIDE
from mis.operations.tests.test_vessel_plan_replacement import change_schedule
from mis.operations.tests.test_vessel_plan_replacement import later_cutoff
from mis.operations.tests.test_vessel_plan_replacement import pending_plan
from mis.operations.tests.test_vessel_plan_replacement import proposed_replacement
from mis.operations.tests.test_vessel_plan_replacement import replacement_of
from mis.operations.tests.test_vessel_plan_replacement import rows_of
from mis.operations.tests.test_vessel_plan_replacement import target_code

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import VesselVisit
    from mis.common.actors import Actor
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db

KEPT = (
    "Giữ lệnh cũ: lệnh (hay lệnh nằm trên nó) đang có sự cố, RTG gán tay hoặc ô đích "
    "sửa tay"
)


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def voyage() -> VesselVisit:
    return create_vessel_visit("SONGHAU", "2611W")


@pytest.fixture
def actor(dispatcher) -> Actor:
    return user_actor(dispatcher)


@pytest.fixture
def driver() -> Client:
    """Lái RTG-07 (F7) trong ca hiện tại."""
    client, _ = operator_on(create_equipment("RTG-07", blocks=("F7",)))
    return client


def report_slot_taken(driver: Client, order: WorkOrder) -> None:
    ok(incident(driver, view(order.pk)))
    assert codes_of(order) == ["INCIDENT_SLOT_TAKEN"]


def codes_of(order: WorkOrder) -> list[str]:
    return [reason.code.value for reason in view(order.pk).suspend_reasons]


def assert_moved(order: WorkOrder, replacement: VesselPlan, slot: str) -> WorkOrder:
    """Lệnh cũ nay thuộc kế hoạch thay thế, vẫn giữ ô `slot`."""
    moved = WorkOrder.objects.get(pk=order.pk)
    assert moved.vessel_plan_id == replacement.pk
    assert moved.status != "CANCELLED"
    assert target_code(moved) == slot
    claim = reserved_at(slot)
    assert claim is not None
    assert claim.holder_order_id == moved.pk
    assert VesselListItem.objects.get(work_order=moved).plan_id == replacement.pk
    return moved


# ---------------------------------------------------------------------------
# R8: sự cố, RTG gán tay, ô sửa tay.
# ---------------------------------------------------------------------------


def test_an_order_with_an_incident_keeps_it_through_the_approval(
    voyage,
    actor,
    admin,
    driver,
):
    plan = pending_plan(voyage, 1, 2)
    ok(approve(admin, plan))
    head, tail = rows_of(plan)
    slot = target_code(head)
    report_slot_taken(driver, head)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, SIDE_BY_SIDE)
    assert [row.replaces_id for row in rows_of(replacement)] == [tail.pk]

    ok(approve(admin, replacement))

    moved = assert_moved(head, replacement, slot)
    assert moved.status == "SUSPENDED"
    assert codes_of(moved) == ["INCIDENT_SLOT_TAKEN"]
    tail.refresh_from_db()
    assert tail.status == "CANCELLED"


def test_a_hand_edited_slot_is_kept(voyage, actor, admin, driver):
    plan = pending_plan(voyage, 1, 2)
    head, _ = rows_of(plan)
    ok(retarget_item(admin, plan, head, "F7-3-1-1"))
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, SIDE_BY_SIDE)

    ok(approve(admin, replacement))

    moved = assert_moved(head, replacement, "F7-3-1-1")
    assert (moved.status, moved.target_source) == ("RELEASED", "MANUAL")


def test_a_hand_picked_rtg_is_kept(voyage, actor, admin, driver):
    other = create_equipment("RTG-08", blocks=("F8",))
    plan = pending_plan(voyage, 1, 2)
    ok(approve(admin, plan))
    head, _ = rows_of(plan)
    WorkOrder.objects.filter(pk=head.pk).update(rtg=other, rtg_pinned=True)
    slot = target_code(head)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, SIDE_BY_SIDE)

    ok(approve(admin, replacement))

    moved = assert_moved(head, replacement, slot)
    assert (moved.rtg_id, moved.rtg_pinned) == (other.pk, True)


def test_an_incident_reported_while_the_replacement_waits_for_approval(
    voyage,
    actor,
    admin,
    driver,
):
    """Dòng thay thế đã có: lúc duyệt bị hủy kèm lý do, lệnh cũ ở lại với sự cố."""
    plan = pending_plan(voyage, 1, 2)
    ok(approve(admin, plan))
    head, _ = rows_of(plan)
    slot = target_code(head)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, SIDE_BY_SIDE)
    first, second = rows_of(replacement)
    report_slot_taken(driver, head)

    ok(approve(admin, replacement))

    assert codes_of(assert_moved(head, replacement, slot)) == ["INCIDENT_SLOT_TAKEN"]
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.status, second.status) == ("CANCELLED", "RELEASED")
    assert entries("WORK_ORDER_CANCEL", first.pk)[0].reason == KEPT
    [superseded] = entries("VESSEL_PLAN_SUPERSEDE", plan.pk)
    assert superseded.after["moved"] == [head.code]


def test_a_row_whose_old_order_started_gets_no_proposal(voyage, actor, admin, driver):
    """Job xong sau khi lệnh cũ đã bắt đầu: dòng bị hủy ngay, dòng khác không được đề
    xuất tựa lên ô của nó."""
    plan = pending_plan(voyage, 1, 2, 3)
    ok(approve(admin, plan))
    head = rows_of(plan)[0]
    change_schedule(actor, voyage, **later_cutoff(voyage))
    start(view(head.pk))

    replacement = proposed_replacement(plan, ("F7-6-1-1", "F7-6-1-2", "F7-5-3-1"))

    first, second, third = rows_of(replacement)
    assert first.status == "CANCELLED"
    assert entries("WORK_ORDER_CANCEL", first.pk)[0].reason == "Lệnh cũ đã bắt đầu"
    assert second.blocked_reason["code"] == "NO_FEASIBLE_SLOT"
    assert third.proposed_block_id is not None
    assert replacement.status == "PENDING_APPROVAL"


def test_nothing_left_to_replace_closes_the_replacement(voyage, actor, admin, driver):
    """Mọi lệnh cũ đã được người can thiệp lúc job xong: kế hoạch thay thế đóng lại,
    không báo "không có kết quả", kế hoạch cũ chạy tiếp và hết bị khóa."""
    plan = pending_plan(voyage, 1)
    ok(approve(admin, plan))
    [head] = rows_of(plan)
    slot = target_code(head)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    report_slot_taken(driver, head)

    replacement = proposed_replacement(plan, SIDE_BY_SIDE)

    assert (replacement.status, replacement.failure) == ("CANCELLED", {})
    assert codes_of(head) == ["INCIDENT_SLOT_TAKEN"]
    assert target_code(head) == slot
    body = ok(admin.get(f"/api/vessel-plans/{plan.code}"))
    assert body["status"] == "APPROVED"
    assert body["replacement_code"] is None


def test_the_order_below_a_kept_order_is_kept_too(voyage, actor, admin, driver):
    """Lệnh giữ lại ở tier 2: lệnh cũ ở tier 1 không bị thay, nên lệnh trên không mất
    chỗ tựa."""
    plan = stacked_plan(voyage, admin, "F7-2-1-1", "F7-2-1-2", "F7-4-1-1")
    below, above, other = rows_of(plan)
    ok(approve(admin, plan))
    WorkOrder.objects.filter(pk=above.pk).update(target_source="MANUAL")
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, ("F7-6-1-1",))
    assert [row.replaces_id for row in rows_of(replacement)] == [other.pk]

    ok(approve(admin, replacement))

    for order, slot in ((below, "F7-2-1-1"), (above, "F7-2-1-2")):
        assert assert_moved(order, replacement, slot).status == "RELEASED"
        assert codes_of(order) == []


def test_a_kept_released_order_keeps_the_new_plan_approved(
    voyage,
    actor,
    admin,
    driver,
):
    """Không dòng nào phát hành được nhưng lệnh giữ lại đã ở cabin: kế hoạch thay thế
    sang Đã duyệt, không hủy được như kế hoạch chờ duyệt."""
    plan = pending_plan(voyage, 1, 2)
    ok(approve(admin, plan))
    head, _ = rows_of(plan)
    slot = target_code(head)
    WorkOrder.objects.filter(pk=head.pk).update(rtg_pinned=True)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, ("F7-9-1-1",))
    Block.objects.filter(code="F7").update(bays=4)

    body = ok(approve(admin, replacement))

    assert (body["released_count"], body["kept_count"]) == (0, 1)
    assert body["plan"]["status"] == "APPROVED"
    assert assert_moved(head, replacement, slot).status == "RELEASED"


def test_a_load_order_with_a_hand_picked_rtg_keeps_its_source_mark(actor, admin):
    """Lệnh xếp: RTG gán tay sau khi đã có dòng thay thế; dòng đó bị hủy, lệnh cũ giữ
    dấu "sắp rời" trên claim nguồn."""
    voyage = create_vessel_visit(
        "SONGHAU",
        "2611W",
        **schedule_with_cutoff(NOW + timedelta(hours=3)),
    )
    create_equipment("RTG-05", blocks=("F5",))
    box = in_yard(11, voyage, customs_status="CLEARED")
    plan = approved_plan(voyage, actor, box)
    old = WorkOrder.objects.get(vessel_plan=plan, container=box)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = replacement_of(plan)
    spare = WorkOrder.objects.get(vessel_plan=replacement, container=box)
    WorkOrder.objects.filter(pk=old.pk).update(rtg_pinned=True)

    ok(approve(admin, replacement))

    old.refresh_from_db()
    spare.refresh_from_db()
    assert (old.vessel_plan_id, old.status) == (replacement.pk, "RELEASED")
    assert (spare.status, leaving_of(box)) == ("CANCELLED", old.pk)
    assert entries("WORK_ORDER_CANCEL", spare.pk)[0].reason == KEPT


def test_nothing_to_replace_spawns_nothing(voyage, actor, admin, driver):
    plan = pending_plan(voyage, 1)
    [head] = rows_of(plan)
    ok(retarget_item(admin, plan, head, "F7-3-1-1"))

    change_schedule(actor, voyage, **later_cutoff(voyage))

    assert not VesselPlan.objects.filter(supersedes=plan).exists()
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"


# ---------------------------------------------------------------------------
# R11: giữ đúng ô cũ thì lệnh nằm trên không bị tạm dừng.
# ---------------------------------------------------------------------------


def order_above(actor: Actor) -> WorkOrderView:
    """Lệnh dời đã phát hành, ô đích ngay trên F7-1-1-1."""
    box = placed(50, "F7-9-1-1", direction="IMPORT")
    return move_to(actor, create(actor, box, "F7-1-1-2").order, RELEASED)


def test_an_order_above_the_same_slot_is_not_suspended(voyage, actor, admin, driver):
    plan = pending_plan(voyage, 1)
    ok(approve(admin, plan))
    [head] = rows_of(plan)
    above = order_above(actor)
    claim = reserved_at("F7-1-1-1")
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, ("F7-1-1-1",))

    ok(approve(admin, replacement))

    [row] = rows_of(replacement)
    head.refresh_from_db()
    assert (head.status, row.status) == ("CANCELLED", "RELEASED")
    assert target_code(row) == "F7-1-1-1"
    assert row.proposed_block_id is None
    held = reserved_at("F7-1-1-1")
    assert (held.holder_order_id, held.seq) == (row.pk, claim.seq)
    assert view(above.id).status.value == "RELEASED"
    assert view(above.id).suspend_reasons == ()
    assert list(
        OrderDependency.objects.filter(order_id=above.id).values_list(
            "depends_on_id",
            flat=True,
        ),
    ) == [row.pk]


def test_an_order_above_a_slot_that_moves_is_still_suspended(
    voyage,
    actor,
    admin,
    driver,
):
    plan = pending_plan(voyage, 1)
    ok(approve(admin, plan))
    above = order_above(actor)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, ("F7-5-1-1",))

    ok(approve(admin, replacement))

    assert codes_of(WorkOrder.objects.get(pk=above.id)) == ["HC_2"]


def stacked_plan(voyage: VesselVisit, admin: Client, *slots: str) -> VesselPlan:
    """Kế hoạch dỡ chờ duyệt với ô gợi ý `slots` theo thứ tự dòng."""
    plan = pending_plan(voyage, *range(1, len(slots) + 1))
    ok(recompute(admin, plan))
    propose(plan, *slots)
    assert [target_code(row) for row in rows_of(plan)] == list(slots)
    return plan


def propose(plan: VesselPlan, *slots: str) -> None:
    plan.refresh_from_db()
    rows = rows_of(plan)
    job = succeed_job(
        plan,
        {row.container_id: S(slot) for row, slot in zip(rows, slots, strict=True)},
    )
    apply_plan(plan, job)


def assert_released_at(plan: VesselPlan, *slots: str) -> None:
    rows = rows_of(plan)
    assert [row.status for row in rows] == ["RELEASED"] * len(slots)
    assert [target_code(row) for row in rows] == list(slots)


def test_a_whole_stack_kept_by_the_new_plan_is_handed_over(
    voyage,
    actor,
    admin,
    driver,
):
    plan = stacked_plan(voyage, admin, "F7-2-1-1", "F7-2-1-2")
    seqs = [reserved_at(slot).seq for slot in ("F7-2-1-1", "F7-2-1-2")]
    change_schedule(actor, voyage, **later_cutoff(voyage))
    new = replacement_of(plan)
    propose(new, "F7-2-1-1", "F7-2-1-2")

    ok(approve(admin, new))

    assert_released_at(new, "F7-2-1-1", "F7-2-1-2")
    assert [reserved_at(slot).seq for slot in ("F7-2-1-1", "F7-2-1-2")] == seqs


def test_a_slot_resting_on_a_freed_slot_takes_the_normal_path(
    voyage,
    actor,
    admin,
    driver,
):
    """Dòng ba giữ ô tier 2 cũ, nhưng ô tier 1 đổi sang container khác: nhả rồi giữ lại
    như thường, không dòng nào bị tạm dừng hay chặn."""
    plan = stacked_plan(voyage, admin, "F7-2-1-1", "F7-2-2-1", "F7-2-1-2")
    change_schedule(actor, voyage, **later_cutoff(voyage))
    new = replacement_of(plan)
    propose(new, "F7-5-1-1", "F7-2-1-1", "F7-2-1-2")

    ok(approve(admin, new))

    assert_released_at(new, "F7-5-1-1", "F7-2-1-1", "F7-2-1-2")
