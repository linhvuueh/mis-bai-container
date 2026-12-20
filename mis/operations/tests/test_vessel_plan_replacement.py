"""Kế hoạch thay thế khi tàu đổi lịch (story 6.6 phần A).

Phủ: đổi cut-off ở D4 sinh kế hoạch thay thế (lệnh mới không claim, chưa có ô đề xuất,
job bỏ claim của lệnh cũ), đổi ETB không sinh, import tàu/chuyến đổi ETA sinh, đổi lần
hai hủy kế hoạch thay thế cũ; áp dụng job (ô đề xuất cộng dồn, không claim; job hết
hạn hay lỗi thì kế hoạch thay thế bị hủy, không dự phòng, mục D1); duyệt kế hoạch thay
thế (lệnh cũ hủy bằng SYSTEM, claim mới đúng ô đề xuất, dòng vi phạm ở lại kèm mã HC,
lệnh cũ đang làm giữ nguyên và dòng của nó bị hủy, kế hoạch cũ `SUPERSEDED`, lệnh tới
cabin); kế hoạch cũ bị khóa thao tác, hủy kế hoạch cũ hủy luôn kế hoạch thay thế; quét
lệnh xếp bị giữ; cạnh tranh giữa sửa lịch và duyệt (hai luồng thật trên PostgreSQL).
Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from dataclasses import replace as dataclass_replace
from datetime import datetime
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any

import pytest

from mis.audit.models import AuditEntry
from mis.catalog.models import Block
from mis.catalog.rules.vessel_visit import VesselSchedule
from mis.catalog.rules.vessel_visit import VesselVisitChanges
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.catalog.tests.factories import schedule_with_cutoff
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes
from mis.operations import services
from mis.operations.models import ORDER_PROPOSED
from mis.operations.models import VesselListItem
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderStatus
from mis.operations.tests.helpers import client_for
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import refused
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import run
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import expire_job
from mis.operations.tests.plans import fail_job
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_job
from mis.operations.tests.plans import plan_orders
from mis.operations.tests.plans import succeed_job
from mis.operations.tests.test_held_load_release import approved_plan
from mis.operations.tests.test_held_load_release import clear_customs
from mis.operations.tests.test_held_load_release import expected
from mis.operations.tests.test_held_load_release import in_yard
from mis.operations.tests.test_vessel_plan_actions import cancel
from mis.operations.tests.test_vessel_plan_actions import entries
from mis.operations.tests.test_vessel_plan_actions import recompute
from mis.operations.tests.test_vessel_plan_actions import retarget_item
from mis.operations.tests.test_vessel_plan_approve import approve
from mis.operations.tests.test_vessel_plan_approve import cabin_codes
from mis.operations.tests.test_vessel_visit_import import committed
from mis.operations.tests.test_vessel_visit_import import row as import_row
from mis.operations.tests.test_vessel_visit_import import validated
from mis.optimization import services as optimization_services
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.catalog.models import VesselVisit
    from mis.common.actors import Actor
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

URL = "/api/vessel-plans"
VISITS_URL = "/api/vessel-visits"
ATTENTION_URL = "/api/attention/lane-and-alerts"
THREE = 3
NEW_CUTOFF = "2026-11-15T10:30:00+07:00"
OTHER_CUTOFF = "2026-11-15T09:00:00+07:00"
NO_RESULT = "Bộ tối ưu không trả kết quả; kế hoạch cũ giữ nguyên."
# Ô gợi ý MIP của kế hoạch thay thế: chồng F7-6-1 (dòng sau nằm trên dòng trước) và
# một ô riêng.
PROPOSED = ("F7-6-1-1", "F7-6-1-2", "F7-5-3-1")
# Ô gợi ý không chồng lên nhau (dòng bị hủy lúc duyệt không làm dòng khác lơ lửng).
SIDE_BY_SIDE = ("F7-5-1-1", "F7-5-2-1", "F7-5-3-1")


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
def rtg() -> Equipment:
    """RTG-07 phụ trách F7 (ô của luật dự phòng và của các ô đề xuất)."""
    return create_equipment("RTG-07", blocks=("F7",))


@pytest.fixture
def operator(rtg) -> User:
    """Lái RTG được gán RTG-07 trong ca hiện tại."""
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtg, user, NOW.date())
    return user


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def pending_plan(voyage: VesselVisit, *serials: int) -> VesselPlan:
    """Kế hoạch dỡ đã áp dụng job hết hạn (dự phòng): lệnh `PENDING_APPROVAL` ở
    F7-1-1-1, F7-1-2-1, F7-1-3-1… theo thứ tự."""
    plan = make_plan(voyage, [discharge_box(serial, voyage) for serial in serials])
    apply_plan(plan, expire_job(plan))
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"
    return plan


def change_schedule(actor: Actor, visit: VesselVisit, **changes: datetime) -> None:
    """Sửa lịch chuyến qua đúng điểm vào D4 (`update_vessel_visit`); thời điểm gửi
    dạng ISO-8601 như body PATCH."""
    visit.refresh_from_db()
    moments: dict[str, Any] = {
        name: value.isoformat() for name, value in changes.items()
    }
    services.update_vessel_visit(
        actor,
        visit.pk,
        VesselVisitChanges(version=visit.version, **moments),
    )


def later_cutoff(visit: VesselVisit, minutes: int = 30) -> dict[str, datetime]:
    visit.refresh_from_db()
    return {"cutoff": visit.cutoff + timedelta(minutes=minutes)}


def replacement_of(plan: VesselPlan) -> VesselPlan:
    """Kế hoạch thay thế mới nhất của `plan`."""
    return VesselPlan.objects.filter(supersedes=plan).latest("pk")


def rows_of(plan: VesselPlan) -> list[WorkOrder]:
    return plan_orders(plan)


def proposed_code(order: WorkOrder) -> str | None:
    order.refresh_from_db()
    if order.proposed_block is None:
        return None
    slot = ORDER_PROPOSED.to_slot(order, order.proposed_block.code)
    return None if slot is None else slot.code


def target_code(order: WorkOrder) -> str | None:
    slot = view(order.pk).target
    return None if slot is None else slot.code


def proposed_replacement(
    plan: VesselPlan,
    slots: tuple[str, ...] = PROPOSED,
) -> VesselPlan:
    """Kế hoạch thay thế của `plan` sau khi áp dụng job thành công, gợi ý MIP theo
    thứ tự dòng."""
    replacement = replacement_of(plan)
    rows = rows_of(replacement)
    job = succeed_job(
        replacement,
        {row.container_id: S(slot) for row, slot in zip(rows, slots, strict=False)},
    )
    apply_plan(replacement, job)
    replacement.refresh_from_db()
    return replacement


def detail(client: Client, plan: VesselPlan) -> dict:
    return ok(client.get(f"{URL}/{plan.code}"))


def has_replacement(plan: VesselPlan) -> str:
    return (
        f"Kế hoạch đang có kế hoạch thay thế chờ duyệt ({replacement_of(plan).code})."
    )


# ---------------------------------------------------------------------------
# Sinh kế hoạch thay thế.
# ---------------------------------------------------------------------------


def test_cutoff_change_in_d4_spawns_a_replacement_without_claims(voyage, admin):
    plan = pending_plan(voyage, 1, 2, 3)
    old_rows = rows_of(plan)
    old_slots = [target_code(order) for order in old_rows]

    response = admin.patch(
        f"{VISITS_URL}/{voyage.pk}",
        data={"version": voyage.version, "cutoff": NEW_CUTOFF},
        content_type="application/json",
    )

    assert response.status_code == 200, response.content  # noqa: PLR2004
    replacement = replacement_of(plan)
    assert replacement.status == "COMPUTING"
    assert replacement.vessel_visit_id == voyage.pk
    assert replacement.code.startswith("KH-")
    rows = rows_of(replacement)
    assert [row.replaces_id for row in rows] == [order.pk for order in old_rows]
    for row, old in zip(rows, old_rows, strict=True):
        assert row.kind == "DISCHARGE"
        assert row.container_id == old.container_id
        assert row.status == "PENDING_APPROVAL"
        assert row.origin == "PLAN"
        assert row.target_block_id is None
        assert row.proposed_block_id is None
        assert row.current_job_id == replacement.current_job_id
        assert not SlotClaim.objects.filter(holder_order_id=row.pk).exists()
    assert VesselListItem.objects.filter(plan=replacement).count() == THREE
    # Kế hoạch cũ và claim của nó giữ nguyên.
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"
    for old, slot in zip(old_rows, old_slots, strict=True):
        old.refresh_from_db()
        assert old.status == "PENDING_APPROVAL"
        assert reserved_at(slot).holder_order_id == old.pk
    # Job bỏ claim `RESERVED` của các lệnh cũ chưa bắt đầu.
    job = plan_job(replacement)
    assert job.kind == "VESSEL_BATCH"
    assert job.subject_kind == "VESSEL_PLAN"
    assert job.subject_id == replacement.pk
    claimed = {claim["slot"]["code"] for claim in job.payload["snapshot"]["claims"]}
    assert claimed.isdisjoint(old_slots)
    assert len(job.payload["request"]["place"]) == THREE
    [created] = entries("VESSEL_PLAN_CREATE", replacement.pk)
    assert created.after["supersedes"] == plan.code
    assert created.actor_kind == "USER"
    body = detail(admin, plan)
    assert body["replacement_code"] == replacement.code
    assert body["approve_count"] == 0
    replaced = detail(admin, replacement)
    assert replaced["supersedes_code"] == plan.code
    assert [item["replaces_code"] for item in replaced["items"]] == [
        order.code for order in old_rows
    ]
    assert [item["proposed_target"] for item in replaced["items"]] == [None] * THREE
    listed = ok(admin.get(URL))["items"]
    assert {item["code"]: item["supersedes_code"] for item in listed} == {
        plan.code: None,
        replacement.code: plan.code,
    }


def test_etb_change_spawns_nothing(voyage, actor):
    plan = pending_plan(voyage, 1)
    voyage.refresh_from_db()

    change_schedule(actor, voyage, etb=voyage.etb + timedelta(hours=1))

    assert not VesselPlan.objects.filter(supersedes=plan).exists()


def test_vessel_visit_import_changing_the_eta_spawns_a_replacement(voyage, admin):
    plan = pending_plan(voyage, 1)
    eta = datetime(2026, 11, 15, 11, 0)  # noqa: DTZ001 (giờ Việt Nam như ô Excel)

    checked = validated(admin, [import_row("SONGHAU", "2611W", eta=eta)])
    assert checked["validation"]["update"] == 1
    done = committed(admin, checked["id"])

    assert done["commit"]["update"] == 1
    replacement = replacement_of(plan)
    assert replacement.status == "COMPUTING"
    assert [row.replaces_id for row in rows_of(replacement)] == [
        order.pk for order in rows_of(plan)
    ]


def test_second_change_cancels_the_open_replacement(voyage, actor):
    plan = pending_plan(voyage, 1, 2)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    first = replacement_of(plan)
    first_job = plan_job(first)

    change_schedule(actor, voyage, **later_cutoff(voyage))

    first.refresh_from_db()
    assert first.status == "CANCELLED"
    assert all(row.status == "CANCELLED" for row in rows_of(first))
    [cancelled] = entries("VESSEL_PLAN_CANCEL", first.pk)
    assert (cancelled.actor_kind, cancelled.reason) == (
        "SYSTEM",
        "Lịch tàu đổi lần nữa",
    )
    second = replacement_of(plan)
    assert second.pk != first.pk
    assert second.status == "COMPUTING"
    # Job của kế hoạch thay thế cũ áp dụng muộn: không đổi gì.
    token_job = succeed_job(first, {rows_of(first)[0].container_id: S("F7-6-1-1")})
    assert token_job.pk == first_job.pk
    result = apply_plan(first, token_job)
    assert result is not None
    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB
    assert all(row.proposed_block_id is None for row in rows_of(first))


# ---------------------------------------------------------------------------
# Áp dụng job của kế hoạch thay thế.
# ---------------------------------------------------------------------------


def test_successful_job_writes_cumulative_proposals_without_claims(
    voyage,
    actor,
    admin,
):
    """Ô đề xuất cộng dồn trong bộ nhớ: dòng hai nằm trên dòng một (tier 2) vẫn đạt;
    gợi ý trùng ô cũ của kế hoạch bị thay vẫn đạt vì bãi dự kiến bỏ claim của nó."""
    plan = pending_plan(voyage, 1, 2, 3)
    old_slot = target_code(rows_of(plan)[0])
    change_schedule(actor, voyage, **later_cutoff(voyage))
    claims_before = list(SlotClaim.objects.order_by("pk").values())

    replacement = proposed_replacement(
        plan,
        ("F7-6-1-1", "F7-6-1-2", old_slot),
    )

    assert replacement.status == "PENDING_APPROVAL"
    rows = rows_of(replacement)
    assert [proposed_code(row) for row in rows] == ["F7-6-1-1", "F7-6-1-2", old_slot]
    for row in rows:
        assert row.target_block_id is None
        assert row.target_source is None
        assert row.blocked_reason in ({}, None)
    assert list(SlotClaim.objects.order_by("pk").values()) == claims_before
    assert_claims_match_orders()
    body = detail(admin, replacement)
    assert [item["proposed_target"] for item in body["items"]] == [
        "F7-6-1-1",
        "F7-6-1-2",
        old_slot,
    ]
    assert body["failure"] is None


def test_floating_proposal_without_the_row_below_is_no_feasible_slot(voyage, actor):
    plan = pending_plan(voyage, 1, 2, 3)
    change_schedule(actor, voyage, **later_cutoff(voyage))

    replacement = proposed_replacement(plan, ("F7-6-2-2", "F7-5-1-1"))

    first, second, third = rows_of(replacement)
    assert proposed_code(first) is None
    assert first.blocked_reason["code"] == "NO_FEASIBLE_SLOT"
    assert proposed_code(second) == "F7-5-1-1"
    # Dòng ba không có gợi ý MIP: cũng không có ô đề xuất (không dự phòng).
    assert proposed_code(third) is None
    assert third.blocked_reason["code"] == "NO_FEASIBLE_SLOT"
    assert replacement.status == "PENDING_APPROVAL"


def no_suggestion(plan: VesselPlan) -> Any:
    return succeed_job(plan, {})


def only_floating(plan: VesselPlan) -> Any:
    """Bộ tối ưu chỉ gợi ý ô lơ lửng: không gợi ý nào được nhận."""
    return succeed_job(plan, {rows_of(plan)[0].container_id: S("F7-6-2-2")})


@pytest.mark.parametrize(
    ("finish", "code"),
    [
        (expire_job, "EXPIRED"),
        (fail_job, "FAILED"),
        (no_suggestion, "NO_RESULT"),
        (only_floating, "NO_RESULT"),
    ],
    ids=["expired", "failed", "no-suggestion", "all-rejected"],
)
@pytest.mark.usefixtures("rtg")
def test_job_without_result_cancels_the_replacement(
    voyage,
    actor,
    admin,
    finish,
    code,
):
    plan = pending_plan(voyage, 1, 2)
    old_rows = rows_of(plan)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = replacement_of(plan)

    apply_plan(replacement, finish(replacement))

    replacement.refresh_from_db()
    assert replacement.status == "CANCELLED"
    assert replacement.failure["message"] == NO_RESULT
    assert replacement.failure == {"code": code, "message": NO_RESULT}
    for row in rows_of(replacement):
        assert row.status == "CANCELLED"
        assert row.target_block_id is None
        assert row.proposed_block_id is None
    # Không dự phòng; kế hoạch cũ chạy tiếp.
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"
    assert all(view(order.pk).status.value == "PENDING_APPROVAL" for order in old_rows)
    body = detail(admin, replacement)
    assert body["failure"] == replacement.failure
    assert detail(admin, plan)["replacement_code"] is None
    attention = ok(admin.get(ATTENTION_URL))
    [item] = attention["replacement_items"]
    assert (item["code"], item["supersedes_code"], item["message"]) == (
        replacement.code,
        plan.code,
        NO_RESULT,
    )
    assert item["visit_code"] == "SONGHAU / 2611W"
    assert (item["vessel_visit_id"], item["failure_code"]) == (voyage.pk, code)
    manager = ok(client_for(Role.MANAGER).get(ATTENTION_URL))
    assert manager["replacement_items"] == []
    # Kế hoạch cũ lại thao tác được (không còn kế hoạch thay thế mở).
    ok(approve(admin, plan))


def test_giving_up_the_replacement_job_cancels_the_replacement(voyage, actor):
    """Retro Epic 5 A4: bỏ cuộc với job của kế hoạch thay thế đang mở đi đúng đường
    `_fail_replacement` (kế hoạch `CANCELLED` kèm `failure`, có trong
    `failed_replacement_plans`); kế hoạch cũ chạy tiếp."""
    plan = pending_plan(voyage, 1)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = replacement_of(plan)
    job = expire_job(replacement)

    result = services.give_up_vessel_plan_job(job.pk, replacement.pk)

    assert result is not None
    assert result.outcome is services.ApplyOutcome.REPLACEMENT_FAILED
    job.refresh_from_db()
    assert job.applied_at is not None
    assert job.apply_result["outcome"] == "REPLACEMENT_FAILED"
    replacement.refresh_from_db()
    assert replacement.status == "CANCELLED"
    assert replacement.failure == {"code": "EXPIRED", "message": NO_RESULT}
    assert all(row.status == "CANCELLED" for row in rows_of(replacement))
    assert [item.code for item in services.failed_replacement_plans()] == [
        replacement.code,
    ]
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"


# ---------------------------------------------------------------------------
# Duyệt kế hoạch thay thế.
# ---------------------------------------------------------------------------


def test_approving_the_replacement_swaps_the_orders(voyage, actor, admin, operator):
    plan = pending_plan(voyage, 1, 2, 3)
    old_rows = rows_of(plan)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan)
    rows = rows_of(replacement)
    # Dòng ba vượt VGM tối đa (HC-8) sau khi áp dụng job.
    Container.objects.filter(pk=rows[2].container_id).update(vgm_kg=40_000)

    body = ok(approve(admin, replacement))

    assert (body["released_count"], body["kept_count"]) == (2, 1)
    assert body["plan"]["status"] == "APPROVED"
    for old in old_rows:
        old.refresh_from_db()
        assert old.status == "CANCELLED"
        [entry] = entries("WORK_ORDER_CANCEL", old.pk)
        assert entry.actor_kind == "SYSTEM"
        assert entry.reason == f"Thay bằng kế hoạch {replacement.code}"
    first, second, third = (WorkOrder.objects.get(pk=row.pk) for row in rows)
    for order, slot in ((first, PROPOSED[0]), (second, PROPOSED[1])):
        assert order.status == "RELEASED"
        assert target_code(order) == slot
        assert reserved_at(slot).holder_order_id == order.pk
        assert order.proposed_block_id is None
    assert third.status == "PENDING_APPROVAL"
    assert third.target_block_id is None
    assert third.blocked_reason["code"] == "HC_8"
    assert proposed_code(third) == PROPOSED[2]
    assert reserved_at(PROPOSED[2]) is None
    plan.refresh_from_db()
    replacement.refresh_from_db()
    assert plan.status == "SUPERSEDED"
    assert replacement.status == "APPROVED"
    [superseded] = entries("VESSEL_PLAN_SUPERSEDE", plan.pk)
    assert superseded.after == {"status": "SUPERSEDED", "replacement": replacement.code}
    [approved] = entries("VESSEL_PLAN_APPROVE", replacement.pk)
    assert approved.after["supersedes"] == plan.code
    assert approved.after["kept_count"] == 1
    assert cabin_codes(operator) == ({first.code, second.code}, 2)
    # Kế hoạch đã duyệt thành kế hoạch thường; kế hoạch cũ đã bị thay.
    assert detail(admin, plan)["replacement_code"] is None
    assert detail(admin, replacement)["approve_count"] == 1


def test_started_old_order_stays_and_its_row_is_cancelled(
    voyage,
    actor,
    admin,
    operator,
):
    """Kế hoạch cũ đã duyệt; Lái RTG bắt đầu một lệnh cũ trong lúc kế hoạch thay thế
    chờ duyệt: lệnh đó giữ nguyên, dòng thay nó bị hủy."""
    plan = pending_plan(voyage, 1, 2, 3)
    ok(approve(admin, plan))
    old_rows = rows_of(plan)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, SIDE_BY_SIDE)
    started = start(view(old_rows[0].pk))
    assert started.status.value == "IN_PROGRESS"

    body = ok(approve(admin, replacement))

    assert body["plan"]["status"] == "APPROVED"
    head = WorkOrder.objects.get(pk=old_rows[0].pk)
    assert head.status == "IN_PROGRESS"
    assert head.version == started.version
    for old in old_rows[1:]:
        old.refresh_from_db()
        assert old.status == "CANCELLED"
    first, second, third = (
        WorkOrder.objects.get(pk=row.pk)
        for row in rows_of(
            replacement,
        )
    )
    assert first.status == "CANCELLED"
    [entry] = entries("WORK_ORDER_CANCEL", first.pk)
    assert (entry.actor_kind, entry.reason) == ("SYSTEM", "Lệnh cũ đã bắt đầu")
    assert (second.status, third.status) == ("RELEASED", "RELEASED")
    assert (target_code(second), target_code(third)) == SIDE_BY_SIDE[1:]
    plan.refresh_from_db()
    assert plan.status == "SUPERSEDED"


def test_replacement_of_a_cancelled_plan_cannot_be_approved(voyage, actor, admin):
    plan = pending_plan(voyage, 1)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan)
    ok(cancel(admin, plan))

    replacement.refresh_from_db()
    assert replacement.status == "CANCELLED"
    refused(approve(admin, replacement), ErrorCode.INVALID_TRANSITION)


# ---------------------------------------------------------------------------
# Kế hoạch cũ khi có kế hoạch thay thế mở.
# ---------------------------------------------------------------------------


def test_the_replaced_plan_is_locked_while_the_replacement_is_open(
    voyage,
    actor,
    admin,
):
    plan = pending_plan(voyage, 1, 2)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    message = has_replacement(plan)
    head = rows_of(plan)[0]

    for response in (
        retarget_item(admin, plan, head),
        recompute(admin, plan),
        approve(admin, plan),
    ):
        body = refused(response, ErrorCode.INVALID_TRANSITION)
        assert body["message"] == message
    head.refresh_from_db()
    assert head.status == "PENDING_APPROVAL"


def test_cancelling_the_replaced_plan_cancels_the_replacement(voyage, actor, admin):
    plan = pending_plan(voyage, 1, 2)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = replacement_of(plan)

    ok(cancel(admin, plan))

    plan.refresh_from_db()
    replacement.refresh_from_db()
    assert (plan.status, replacement.status) == ("CANCELLED", "CANCELLED")
    assert all(row.status == "CANCELLED" for row in rows_of(replacement))
    assert all(row.status == "CANCELLED" for row in rows_of(plan))
    [entry] = entries("VESSEL_PLAN_CANCEL", replacement.pk)
    assert entry.actor_kind == "USER"


# ---------------------------------------------------------------------------
# Quét lệnh xếp bị giữ (6.5A).
# ---------------------------------------------------------------------------


def test_sweep_never_releases_rows_of_replacement_or_superseded_plans(actor, admin):
    voyage = create_vessel_visit(
        "SONGHAU",
        "2611W",
        **schedule_with_cutoff(NOW + timedelta(hours=3)),
    )
    create_equipment("RTG-05", blocks=("F5",))
    box = in_yard(11, voyage)
    plan = approved_plan(voyage, actor, box)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = replacement_of(plan)
    # Kế hoạch thay thế chỉ có dòng xếp: chờ duyệt ngay, không job.
    assert replacement.status == "PENDING_APPROVAL"
    assert replacement.current_job_id is None
    held_row = WorkOrder.objects.get(vessel_plan=replacement, container=box)
    old_held = WorkOrder.objects.get(vessel_plan=plan, container=box)
    Container.objects.filter(pk=box.pk).update(customs_status="CLEARED")

    # Chỉ lệnh của kế hoạch cũ (đã duyệt) được quét; dòng thay thế không.
    assert services.held_load_container_ids() == [box.pk]
    assert services.sweep_held_loads() == 1
    held_row.refresh_from_db()
    assert held_row.status == "PENDING_APPROVAL"
    old_held.refresh_from_db()
    assert old_held.status == "RELEASED"

    ok(approve(admin, replacement))

    plan.refresh_from_db()
    assert plan.status == "SUPERSEDED"
    old_held.refresh_from_db()
    assert old_held.status == "CANCELLED"
    held_row.refresh_from_db()
    assert held_row.status == "RELEASED"
    audit = AuditEntry.objects.count()
    assert services.held_load_container_ids() == []
    assert services.sweep_held_loads() == 0
    assert AuditEntry.objects.count() == audit


# ---------------------------------------------------------------------------
# Cạnh tranh khóa (hai luồng thật).
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_schedule_change_and_replacement_approval_do_not_deadlock():
    """Sửa lịch (khóa kế hoạch, lệnh, block, Container rồi dòng chuyến) và duyệt kế
    hoạch thay thế (khóa hai kế hoạch, lệnh, block, Container) cùng lúc: không vòng
    chờ; một trong hai thứ tự xảy ra, cả hai kết quả nhất quán."""
    voyage = create_vessel_visit("SONGHAU", "2611W")
    create_equipment("RTG-07", blocks=("F7",))
    actor = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    plan = pending_plan(voyage, 1, 2)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, PROPOSED[:2])
    voyage.refresh_from_db()
    calls = [
        lambda: services.update_vessel_visit(
            actor,
            voyage.pk,
            VesselVisitChanges(
                version=voyage.version,
                cutoff=(voyage.cutoff + timedelta(minutes=30)).isoformat(),
            ),
        ),
        lambda: services.approve_vessel_plan(actor, replacement.code),
    ]

    successes, errors = split_outcomes(run_together(*calls))

    replacement.refresh_from_db()
    plan.refresh_from_db()
    if errors:
        # Sửa lịch trước: kế hoạch thay thế bị hủy và thay bằng kế hoạch mới.
        assert len(successes) == 1
        [error] = errors
        assert error.code == ErrorCode.INVALID_TRANSITION
        assert replacement.status == "CANCELLED"
        assert plan.status == "PENDING_APPROVAL"
        assert replacement_of(plan).status == "COMPUTING"
    else:
        # Duyệt trước: kế hoạch thay thế đã duyệt là kế hoạch thường, lần sửa lịch sinh
        # kế hoạch thay thế cho nó.
        assert plan.status == "SUPERSEDED"
        assert replacement.status == "APPROVED"
        assert replacement_of(replacement).status == "COMPUTING"
    assert_claims_match_orders()


# ---------------------------------------------------------------------------
# Sửa sau review: duyệt, lịch, khóa, đọc.
# ---------------------------------------------------------------------------


def test_eta_change_in_d4_spawns_a_replacement(voyage, actor):
    plan = pending_plan(voyage, 1)
    voyage.refresh_from_db()

    change_schedule(actor, voyage, eta=voyage.eta - timedelta(hours=1))

    replacement = replacement_of(plan)
    assert replacement.status == "COMPUTING"
    assert [row.replaces_id for row in rows_of(replacement)] == [
        order.pk for order in rows_of(plan)
    ]


def test_computing_plan_gets_a_fresh_job_on_the_new_schedule(voyage, actor):
    plan = make_plan(voyage, [discharge_box(1, voyage), discharge_box(2, voyage)])
    old_job = plan_job(plan)

    change_schedule(actor, voyage, **later_cutoff(voyage))

    plan.refresh_from_db()
    assert plan.status == "COMPUTING"
    assert not VesselPlan.objects.filter(supersedes=plan).exists()
    new_job = plan_job(plan)
    assert new_job.pk != old_job.pk
    assert new_job.kind == "VESSEL_BATCH"
    assert {row.current_job_id for row in rows_of(plan)} == {new_job.pk}
    [entry] = entries("VESSEL_PLAN_RECOMPUTE", plan.pk)
    assert entry.after["job_code"] == new_job.code
    assert entry.reason == services.SCHEDULE_CHANGE_REASON
    # Job cũ nộp muộn chỉ là SUPERSEDED_JOB.
    late = succeed_job_by_pk(old_job.pk)
    result = services.apply_vessel_plan_job(late, plan.pk)
    assert result is not None
    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB


def succeed_job_by_pk(job_id: int) -> int:
    """Bộ tối ưu nhận và nộp một job theo id (không gợi ý)."""
    token = optimization_services.claim_job(job_id).claim_token
    assert token is not None
    optimization_services.submit_result_by_id(job_id, token)
    return job_id


def test_non_schedule_edit_takes_no_plan_locks(voyage, actor, monkeypatch):
    pending_plan(voyage, 1)
    calls: list[int] = []
    original = services.lock_vessel_visit_plans

    def spy(visit_id: int) -> frozenset[int]:
        calls.append(visit_id)
        return original(visit_id)

    monkeypatch.setattr(services, "lock_vessel_visit_plans", spy)
    voyage.refresh_from_db()

    services.update_vessel_visit(
        actor,
        voyage.pk,
        VesselVisitChanges(version=voyage.version, line="MAERSK"),
    )
    change_schedule(actor, voyage, etb=voyage.etb + timedelta(hours=1))
    assert calls == []

    change_schedule(actor, voyage, **later_cutoff(voyage))
    assert calls == [voyage.pk]


def test_hook_refuses_a_plan_outside_the_prelocked_set(voyage):
    pending_plan(voyage, 1)
    voyage.refresh_from_db()
    before = voyage_schedule(voyage)
    after = replace_cutoff(before, timedelta(minutes=30))

    error = run_refused(
        lambda: services.after_vessel_schedule_change(
            SYSTEM,
            voyage.pk,
            before,
            after,
            locked_plan_ids=frozenset(),
        ),
    )

    assert error.code == ErrorCode.CONFLICT_RETRY


def voyage_schedule(visit: VesselVisit) -> VesselSchedule:
    return VesselSchedule(
        eta=visit.eta,
        etb=visit.etb,
        etd=visit.etd,
        cutoff=visit.cutoff,
    )


def replace_cutoff(schedule: VesselSchedule, delta: timedelta) -> VesselSchedule:
    return dataclass_replace(schedule, cutoff=schedule.cutoff + delta)


def run_refused(call: Any) -> DomainError:
    with pytest.raises(DomainError) as caught:
        run(call)
    return caught.value


@pytest.mark.usefixtures("rtg", "operator")
def test_detail_reports_the_latest_replacement_in_any_status(voyage, actor, admin):
    plan = pending_plan(voyage, 1)
    assert detail(admin, plan)["latest_replacement"] is None

    # Kế hoạch thay thế đang tạo gợi ý, rồi lỗi (quá hạn): hủy, có mã lý do.
    change_schedule(actor, voyage, **later_cutoff(voyage))
    failed = replacement_of(plan)
    assert detail(admin, plan)["latest_replacement"] == {
        "code": failed.code,
        "status": "COMPUTING",
        "failure_code": None,
    }
    apply_plan(failed, expire_job(failed))
    assert detail(admin, plan)["latest_replacement"] == {
        "code": failed.code,
        "status": "CANCELLED",
        "failure_code": "EXPIRED",
    }

    # Lịch đổi lần nữa: kế hoạch thay thế mới nhất là kế hoạch mới, chờ duyệt.
    change_schedule(actor, voyage, **later_cutoff(voyage, 60))
    replacement = proposed_replacement(plan, ("F7-5-1-1",))
    assert replacement.code != failed.code
    assert detail(admin, plan)["latest_replacement"] == {
        "code": replacement.code,
        "status": "PENDING_APPROVAL",
        "failure_code": None,
    }

    # Duyệt: kế hoạch cũ SUPERSEDED, liên kết tới kế hoạch đã duyệt.
    ok(approve(admin, replacement))
    body = detail(admin, plan)
    assert body["status"] == "SUPERSEDED"
    assert body["latest_replacement"] == {
        "code": replacement.code,
        "status": "APPROVED",
        "failure_code": None,
    }
    assert detail(admin, replacement)["latest_replacement"] is None


def test_pending_approval_list_hides_a_plan_with_an_open_replacement(voyage, actor):
    plan = pending_plan(voyage, 1)
    assert [row.code for row in services.pending_approval_plans()] == [plan.code]

    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, ("F7-5-1-1",))

    assert [row.code for row in services.pending_approval_plans()] == [
        replacement.code,
    ]
    # D1 "Kế hoạch chờ duyệt" ghi kế hoạch cũ mà kế hoạch thay thế thay cho.
    [item] = ok(client_for(Role.DISPATCHER_ADMIN).get(ATTENTION_URL))["plan_items"]
    assert (item["code"], item["supersedes_code"]) == (replacement.code, plan.code)


def test_replacement_rows_cannot_be_released_or_transitioned(voyage, actor):
    plan = pending_plan(voyage, 1)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, ("F7-5-1-1",))
    [row] = rows_of(replacement)
    message = services.ORDER_IN_OPEN_REPLACEMENT.format(
        code=row.code,
        plan=replacement.code,
    )
    audit = AuditEntry.objects.count()

    for call in (
        lambda: services.release_order(actor, row.pk, row.version),
        lambda: services.transition_order(
            actor,
            row.pk,
            OrderStatus.PLANNING,
            row.version,
        ),
    ):
        with pytest.raises(DomainError) as caught:
            call()
        assert caught.value.code == ErrorCode.INVALID_TRANSITION
        assert caught.value.message == message
    row.refresh_from_db()
    assert row.status == "PENDING_APPROVAL"
    assert AuditEntry.objects.count() == audit


def test_d5_queue_lists_the_old_orders_not_the_replacement_rows(
    voyage,
    actor,
    admin,
):
    plan = pending_plan(voyage, 1, 2)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, SIDE_BY_SIDE)

    queue = services.list_work_order_queue(actor, limit=100)

    codes = {item.code for item in queue.items}
    assert codes == {order.code for order in rows_of(plan)}
    assert codes.isdisjoint(row.code for row in rows_of(replacement))
    body = ok(admin.get("/api/work-orders/queue"))
    assert {item["code"] for item in body["items"]} == codes


def test_approval_moves_an_unstarted_old_order_without_a_replacement_row(
    voyage,
    actor,
    admin,
    operator,
):
    """Lệnh cũ đang làm lúc sinh kế hoạch thay thế (không có dòng thay), sau đó quay về
    `RELEASED`: lúc duyệt nó được chuyển nguyên sang kế hoạch mới, không bị hủy."""
    plan = pending_plan(voyage, 1, 2)
    ok(approve(admin, plan))
    head, tail = rows_of(plan)
    start(view(head.pk))
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, SIDE_BY_SIDE[1:])
    assert [row.replaces_id for row in rows_of(replacement)] == [tail.pk]
    # Lệnh đầu quay về `RELEASED` (dữ liệu test: giả lập lùi trạng thái).
    WorkOrder.objects.filter(pk=head.pk).update(status="RELEASED", started_by=None)
    head_before = WorkOrder.objects.get(pk=head.pk)
    head_slot = target_code(head_before)

    ok(approve(admin, replacement))

    moved = WorkOrder.objects.get(pk=head.pk)
    assert moved.vessel_plan_id == replacement.pk
    assert moved.status == "RELEASED"
    assert moved.version == head_before.version
    assert target_code(moved) == head_slot
    assert reserved_at(head_slot).holder_order_id == moved.pk
    assert VesselListItem.objects.get(work_order=moved).plan_id == replacement.pk
    tail.refresh_from_db()
    assert tail.status == "CANCELLED"
    [superseded] = entries("VESSEL_PLAN_SUPERSEDE", plan.pk)
    assert superseded.after["moved"] == [moved.code]


def test_all_rows_cancelled_still_approves_the_replacement(
    voyage,
    actor,
    admin,
    operator,
):
    """Mọi lệnh cũ đã bắt đầu hay đã hủy lúc duyệt: mọi dòng bị hủy (lý do theo lệnh
    cũ), kế hoạch thay thế vẫn sang Đã duyệt, không phát hành gì."""
    plan = pending_plan(voyage, 1, 2)
    ok(approve(admin, plan))
    head, tail = rows_of(plan)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, SIDE_BY_SIDE)
    start(view(head.pk))
    tail = WorkOrder.objects.get(pk=tail.pk)
    services.cancel_order(actor, tail.pk, tail.version, "Hãng hủy container")

    body = ok(approve(admin, replacement))

    assert (body["released_count"], body["kept_count"]) == (0, 0)
    assert body["plan"]["status"] == "APPROVED"
    first, second = rows_of(replacement)
    assert (first.status, second.status) == ("CANCELLED", "CANCELLED")
    assert entries("WORK_ORDER_CANCEL", first.pk)[0].reason == "Lệnh cũ đã bắt đầu"
    assert entries("WORK_ORDER_CANCEL", second.pk)[0].reason == "Lệnh cũ đã hủy."
    plan.refresh_from_db()
    assert plan.status == "SUPERSEDED"
    assert WorkOrder.objects.get(pk=head.pk).status == "IN_PROGRESS"
    refused(approve(admin, replacement), ErrorCode.INVALID_TRANSITION)


def test_proposal_outside_a_shrunk_block_keeps_the_row(voyage, actor, admin, rtg):
    plan = pending_plan(voyage, 1, 2)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, ("F7-1-4-1", "F7-9-1-1"))
    # Bố cục F7 thu nhỏ sau khi đề xuất: bay 9 không còn.
    Block.objects.filter(code="F7").update(bays=4)

    body = ok(approve(admin, replacement))

    assert (body["released_count"], body["kept_count"]) == (1, 1)
    first, second = rows_of(replacement)
    assert first.status == "RELEASED"
    assert second.status == "PENDING_APPROVAL"
    assert second.target_block_id is None
    assert second.blocked_reason["code"] in {"NO_FEASIBLE_SLOT", "HC_1", "HC_3"}
    assert proposed_code(second) == "F7-9-1-1"


def test_detail_says_whether_the_plan_is_an_open_replacement(voyage, actor, admin, rtg):
    """Retro Epic 6 B7: duyệt mà không dòng nào phát hành thì kế hoạch còn "Chờ duyệt"
    nhưng đã là kế hoạch thường, D3 mở lại sửa dòng và tính lại."""
    plan = pending_plan(voyage, 1)
    assert detail(admin, plan)["open_replacement"] is False
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, ("F7-9-1-1",))
    assert detail(admin, replacement)["open_replacement"] is True
    assert detail(admin, plan)["open_replacement"] is False
    Block.objects.filter(code="F7").update(bays=4)

    ok(approve(admin, replacement))

    body = detail(admin, replacement)
    assert (body["status"], body["open_replacement"]) == ("PENDING_APPROVAL", False)
    assert body["items"][0]["proposed_target"] == "F7-9-1-1"
    body = ok(recompute(admin, replacement))
    assert (body["status"], body["open_replacement"]) == ("COMPUTING", False)
    assert body["items"][0]["proposed_target"] is None


def test_a_plan_whose_job_was_just_applied_has_not_given_up(voyage, monkeypatch):
    """Kế hoạch đọc trước lúc `worker-realtime` ghi, job đọc sau: không báo dừng."""
    plan = make_plan(voyage, [discharge_box(1, voyage)])
    apply_plan(plan, expire_job(plan))
    stale = VesselPlan.objects.get(pk=plan.pk)
    stale.status = "COMPUTING"
    monkeypatch.setattr(services, "_plan_by_code", lambda *_args, **_kwargs: stale)

    body = services.get_vessel_plan(plan.code)

    assert (body.gave_up, body.fallback_used) == (False, False)


def test_approving_after_the_old_plan_was_superseded_uses_the_normal_path(
    voyage,
    actor,
    admin,
):
    """Lần duyệt trước của kế hoạch thay thế không phát hành được gì (kế hoạch cũ đã
    `SUPERSEDED`, kế hoạch này nay là kế hoạch thường): lõi duyệt thay thế đi đường
    duyệt thường, không 409."""
    plan = pending_plan(voyage, 1)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, ("F7-5-1-1",))
    [row] = rows_of(replacement)
    Container.objects.filter(pk=row.container_id).update(vgm_kg=40_000)
    first = ok(approve(admin, replacement))
    assert first["plan"]["status"] == "PENDING_APPROVAL"
    plan.refresh_from_db()
    assert plan.status == "SUPERSEDED"

    again = run(lambda: services.approve_replacement_core(actor, replacement.code))

    assert again.kept_count == 1
    assert again.detail.status is not None


def test_set_target_clears_a_refused_proposal(voyage, actor, admin, rtg):
    plan = pending_plan(voyage, 1)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan, ("F7-5-1-1",))
    [row] = rows_of(replacement)
    Container.objects.filter(pk=row.container_id).update(vgm_kg=40_000)
    ok(approve(admin, replacement))
    row.refresh_from_db()
    assert row.blocked_reason["code"] == "HC_8"
    assert proposed_code(row) == "F7-5-1-1"
    Container.objects.filter(pk=row.container_id).update(vgm_kg=20_000)

    ok(retarget_item(admin, replacement, row, "F7-7-1-1"))

    row.refresh_from_db()
    assert target_code(row) == "F7-7-1-1"
    assert row.proposed_block_id is None
    [item] = detail(admin, replacement)["items"]
    assert (item["target"]["code"], item["proposed_target"]) == ("F7-7-1-1", None)


def test_approving_a_computing_replacement_or_editing_it_is_refused(
    voyage,
    actor,
    admin,
):
    plan = pending_plan(voyage, 1)
    old_rows = rows_of(plan)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = replacement_of(plan)
    before = list(WorkOrder.objects.filter(vessel_plan=plan).values())

    body = refused(approve(admin, replacement), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == services.REPLACEMENT_NOT_PENDING.format(
        code=replacement.code,
        status="Đang tạo gợi ý",
    )
    assert list(WorkOrder.objects.filter(vessel_plan=plan).values()) == before
    assert old_rows
    replacement = proposed_replacement(plan, ("F7-5-1-1",))
    [row] = rows_of(replacement)
    message = services.PLAN_IS_REPLACEMENT.format(code=replacement.code)
    for response in (
        retarget_item(admin, replacement, row, "F7-7-1-1"),
        recompute(admin, replacement),
    ):
        assert refused(response, ErrorCode.INVALID_TRANSITION)["message"] == message


def test_d4_order_count_and_d7_load_order_stay_on_the_old_orders(actor, admin):
    voyage = create_vessel_visit(
        "SONGHAU",
        "2611W",
        **schedule_with_cutoff(NOW + timedelta(hours=3)),
    )
    create_equipment("RTG-05", blocks=("F5",))
    box = in_yard(11, voyage)
    plan = approved_plan(voyage, actor, box)
    old_load = WorkOrder.objects.get(vessel_plan=plan, container=box)
    counts_before = services.vessel_visit_order_counts([voyage.pk])

    change_schedule(actor, voyage, **later_cutoff(voyage))

    assert VesselPlan.objects.filter(supersedes=plan).exists()
    assert services.vessel_visit_order_counts([voyage.pk]) == counts_before
    rows = ok(admin.get(VISITS_URL))["items"]
    [visit_row] = [item for item in rows if item["id"] == voyage.pk]
    assert visit_row["order_count"] == counts_before[voyage.pk]
    lookup = ok(admin.get(f"/api/containers/{box.number}"))
    assert lookup["visits"][0]["load_order"]["code"] == old_load.code


def test_status_counts_leave_out_rows_of_an_open_replacement(voyage, actor, admin):
    """KPI "số lệnh theo trạng thái": lệnh cũ không bị đếm thêm lần nữa qua dòng thay
    thế, kể cả dòng của lần đổi lịch trước đã bị hủy; duyệt xong thì đếm lệnh mới."""
    plan = pending_plan(voyage, 1, 2)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan)
    assert VesselPlan.objects.filter(supersedes=plan).count() == 2  # noqa: PLR2004

    for visit_id in (None, voyage.pk):
        assert services.count_orders_by_status(visit_id) == {
            OrderStatus.PENDING_APPROVAL: 2,
        }

    ok(approve(admin, replacement))
    assert services.count_orders_by_status(voyage.pk) == {
        OrderStatus.CANCELLED: 2,
        OrderStatus.RELEASED: 2,
    }


def test_a_container_whose_old_order_was_cancelled_can_be_listed_again(
    voyage,
    actor,
    admin,
):
    """Lệnh cũ bị hủy khi kế hoạch thay thế còn mở: import lại container cho cùng chuyến
    được ngay, dòng thay thế của nó bị hủy lúc duyệt, chỉ còn một lệnh sống."""
    plan = pending_plan(voyage, 1, 2)
    ok(approve(admin, plan))
    head, tail = rows_of(plan)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = proposed_replacement(plan)
    key = (voyage.pk, head.container_id)
    assert key in services.vessel_list_facts().listed
    head = WorkOrder.objects.get(pk=head.pk)
    services.cancel_order(actor, head.pk, head.version, "Hãng hủy container")
    assert key not in services.vessel_list_facts().listed
    assert (voyage.pk, tail.container_id) in services.vessel_list_facts().listed
    assert services.has_open_orders(head.container_id) is False
    assert services.has_open_orders(tail.container_id) is True

    again = make_plan(voyage, [head.container])
    ok(approve(admin, replacement))

    [new_order] = rows_of(again)
    live = WorkOrder.objects.filter(container=head.container).exclude(
        status="CANCELLED",
    )
    assert [order.pk for order in live] == [new_order.pk]


def test_held_load_filters_never_touch_replacement_rows(actor):
    """Dòng xếp của kế hoạch thay thế (lệnh cũ đã phát hành, hay container chưa vào
    bãi) không bị phản ứng dữ kiện hay bước quét động tới."""
    voyage = create_vessel_visit(
        "SONGHAU",
        "2611W",
        **schedule_with_cutoff(NOW + timedelta(hours=3)),
    )
    create_equipment("RTG-05", blocks=("F5",))
    outside = expected(12, voyage)
    plan = approved_plan(voyage, actor, outside)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    replacement = replacement_of(plan)
    rows = rows_of(replacement)
    # Dòng của container mốc (lệnh cũ đã phát hành) và của `outside` (chưa vào bãi).
    assert len(rows) == len(rows_of(plan))
    versions = {row.pk: row.version for row in rows}
    audits = {
        row.pk: AuditEntry.objects.filter(
            object_type="WorkOrder",
            object_id=row.pk,
        ).count()
        for row in rows
    }

    assert set(services.held_load_container_ids()).isdisjoint(
        row.container_id for row in rows if row.container_id != outside.pk
    )
    clear_customs(actor, outside)
    services.sweep_held_loads()

    for row in rows:
        row.refresh_from_db()
        assert row.status == "PENDING_APPROVAL"
        assert row.version == versions[row.pk]
        assert (
            AuditEntry.objects.filter(object_type="WorkOrder", object_id=row.pk).count()
            == audits[row.pk]
        )


def test_replacement_items_hide_stale_failures(voyage, actor, admin):
    plan = pending_plan(voyage, 1)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    failed = replacement_of(plan)
    apply_plan(failed, expire_job(failed))
    assert [item.code for item in services.failed_replacement_plans()] == [failed.code]

    change_schedule(actor, voyage, **later_cutoff(voyage))

    assert services.failed_replacement_plans() == []
    ok(cancel(admin, plan))
    assert ok(admin.get(ATTENTION_URL))["replacement_items"] == []


def test_cancelling_the_old_plan_removes_its_failed_item(voyage, actor, admin):
    plan = pending_plan(voyage, 1)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    failed = replacement_of(plan)
    apply_plan(failed, fail_job(failed))
    assert len(ok(admin.get(ATTENTION_URL))["replacement_items"]) == 1

    ok(cancel(admin, plan))

    assert ok(admin.get(ATTENTION_URL))["replacement_items"] == []


def test_queue_order_of_old_orders_follows_the_new_cutoff(actor, settings):
    """Sắp lại ưu tiên: lệnh xếp cũ của chuyến đổi cut-off đứng theo cut-off mới."""
    settings.MIS_LOAD_PRIORITY_CUTOFF_HOURS = 48
    create_equipment("RTG-05", blocks=("F5",))
    early = create_vessel_visit(
        "SONGHAU",
        "2611W",
        **schedule_with_cutoff(NOW + timedelta(hours=2)),
    )
    late = create_vessel_visit(
        "SONGHAU",
        "2612W",
        **schedule_with_cutoff(NOW + timedelta(hours=4)),
    )
    loads = {}
    for serial, bay, visit in ((41, 11, early), (42, 12, late)):
        box = in_yard(serial, visit, bay=bay, customs_status="CLEARED")
        plan = make_plan(visit, [], load=[box])
        services.approve_vessel_plan(actor, plan.code)
        loads[visit.pk] = WorkOrder.objects.get(vessel_plan=plan).code

    def queue_codes() -> list[str]:
        items = services.list_work_order_queue(actor, limit=100).items
        return [item.code for item in items if item.code in loads.values()]

    assert queue_codes() == [loads[early.pk], loads[late.pk]]

    change_schedule(actor, late, cutoff=NOW + timedelta(hours=1))

    assert queue_codes() == [loads[late.pk], loads[early.pk]]
