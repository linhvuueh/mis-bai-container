"""Áp dụng job `VESSEL_BATCH` lên kế hoạch tàu (story 6.2 phần A):
`apply_vessel_plan_job`, đường `VESSEL_PLAN` của `worker-realtime`.

Phủ ma trận I/O: hết hạn dùng dự phòng (ô cộng dồn khác nhau, nhật ký SYSTEM), bãi gần
đầy (dòng không còn ô), MIP có kết quả (nguồn SUGGESTION, không nhật ký dự phòng; gợi ý
MIP vi phạm thì dòng đó dùng dự phòng), job cũ, áp dụng lại; thêm kế hoạch hay lệnh đã
hủy, lệnh xếp không đổi, lệnh chờ duyệt không tới cabin (NFR-08). Bất biến claim của
story 4.2 kiểm sau mọi test.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db.models.functions import Now

from mis.audit.models import AuditEntry
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import ORDER_TARGET
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import ReasonCode
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.helpers import vn
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import view
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import expire_job
from mis.operations.tests.plans import fail_job
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_job
from mis.operations.tests.plans import plan_orders
from mis.operations.tests.plans import succeed_job
from mis.optimization import realtime
from mis.optimization import services as optimization_services
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules.job import JobKind
from mis.optimization.rules.job import SubjectKind
from mis.yard.models import SlotClaim
from mis.yard.tests.factories import create_claim

pytestmark = pytest.mark.django_db

ACTION_FALLBACK = "OPTIMIZATION_JOB_FALLBACK"
ACTION_PLAN_STATUS = "VESSEL_PLAN_STATUS"
THREE = 3


@pytest.fixture(autouse=True)
def _yard(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def voyage():
    return create_vessel_visit("SONGHAU", "2611W")


def boxes(voyage, *serials: int):
    return [discharge_box(serial, voyage) for serial in serials]


def tiny_import_yard(stack_height: int) -> None:
    """Bãi nhập chỉ còn một chồng `F7-1-1` cao `stack_height` tier (block khác của khu
    nhập thường bị xóa): lô dỡ chỉ có `stack_height` ô."""
    Block.objects.filter(
        code__in=["F8", "F9", "H7", "H8", "H9"],
    ).delete()
    Block.objects.filter(code="F7").update(
        rows=1,
        bays=1,
        tiers=stack_height,
        tier_limit=stack_height,
    )


def fallback_entries(job: OptimizationJob) -> list[AuditEntry]:
    return list(
        AuditEntry.objects.filter(action=ACTION_FALLBACK, object_id=job.pk).order_by(
            "pk",
        ),
    )


def target_codes(plan: VesselPlan) -> list[str | None]:
    return [
        None if (slot := view(order.pk).target) is None else slot.code
        for order in plan_orders(plan)
    ]


# ---------------------------------------------------------------------------
# Đăng ký và đường của worker.
# ---------------------------------------------------------------------------


def test_worker_cycle_applies_an_expired_plan_job():
    """AC: job của kế hoạch quá hạn; một vòng `worker-realtime` đánh dấu `EXPIRED` rồi
    áp dụng: lệnh dỡ `PENDING_APPROVAL` có claim `RESERVED` không chồng nhau, kế hoạch
    `PENDING_APPROVAL`, nhật ký SYSTEM dùng dự phòng."""
    voyage = create_vessel_visit("SONGHAU", "2611W")
    plan = make_plan(voyage, boxes(voyage, 1, 2, 3))
    job = plan_job(plan)
    OptimizationJob.objects.filter(pk=job.pk).update(
        deadline_at=job.created_at,
    )

    cycle = realtime.Loop("worker-realtime", "worker-realtime-test").cycle()

    assert job.pk in cycle.expired
    assert job.pk in cycle.applied
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"
    orders = plan_orders(plan)
    assert {order.status for order in orders} == {"PENDING_APPROVAL"}
    claims = SlotClaim.objects.filter(holder_order_id__in=[o.pk for o in orders])
    assert claims.count() == THREE
    assert {claim.kind for claim in claims} == {"RESERVED"}
    assert len(set(target_codes(plan))) == THREE
    [entry] = fallback_entries(job)
    assert entry.actor_kind == "SYSTEM"


def test_vessel_plan_containers_follow_plan_order(voyage):
    first, second = boxes(voyage, 2, 1)
    plan = make_plan(voyage, [first, second])

    assert services.vessel_plan_containers(plan.pk) == [first.pk, second.pk]
    assert services.vessel_plan_containers(999_999) == []


# ---------------------------------------------------------------------------
# Ma trận I/O.
# ---------------------------------------------------------------------------


def test_io_expired_job_reserves_distinct_fallback_slots_in_plan_order(voyage):
    plan = make_plan(voyage, boxes(voyage, 3, 1, 2))
    job = expire_job(plan)

    result = apply_plan(plan, job)

    assert result == services.PlanApplication(
        outcome=services.ApplyOutcome.PLAN_APPLIED,
        plan_id=plan.pk,
        placed_count=THREE,
        unplaced_count=0,
    )
    orders = plan_orders(plan)
    # Thứ tự file (dòng danh sách), không theo số container: ô cộng dồn theo thứ tự đó.
    assert target_codes(plan) == ["F7-1-1-1", "F7-1-2-1", "F7-1-3-1"]
    for order in orders:
        assert order.status == "PENDING_APPROVAL"
        assert order.target_source == "FALLBACK"
        assert order.fallback_version == 1
        assert order.applied_suggestion_id is not None
        assert order.blocked_reason in ({}, None)
        claim = reserved_at(view(order.pk).target.code)
        assert claim is not None
        assert claim.holder_order_id == order.pk
    suggestions = PlacementSuggestion.objects.filter(job_id=job.pk)
    assert suggestions.count() == THREE
    assert set(suggestions.values_list("source", flat=True)) == {"FALLBACK"}
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"
    job.refresh_from_db()
    assert job.applied_at is not None
    assert job.apply_result == {
        "outcome": "PLAN_APPLIED",
        "plan_id": plan.pk,
        "placed_count": THREE,
        "unplaced_count": 0,
    }


@pytest.mark.parametrize(
    ("finish", "reason"),
    [("expire", "EXPIRED"), ("fail", "FAILED")],
)
def test_io_fallback_writes_one_system_entry_and_plan_status_entry(
    voyage,
    finish,
    reason,
):
    plan = make_plan(voyage, boxes(voyage, 1, 2))
    job = expire_job(plan) if finish == "expire" else fail_job(plan)

    apply_plan(plan, job)

    [entry] = fallback_entries(job)
    assert (entry.actor_kind, entry.object_type, entry.object_code) == (
        "SYSTEM",
        "OptimizationJob",
        job.code,
    )
    assert entry.after == {
        "reason": reason,
        "plan_code": plan.code,
        "placed_count": 2,
        "unplaced_count": 0,
        "fallback_version": 1,
        "outcome": "PLAN_APPLIED",
    }
    [status] = AuditEntry.objects.filter(action=ACTION_PLAN_STATUS, object_id=plan.pk)
    assert (status.actor_kind, status.object_type, status.object_code) == (
        "SYSTEM",
        "VesselPlan",
        plan.code,
    )
    assert status.before == {"status": "COMPUTING"}
    assert status.after == {"status": "PENDING_APPROVAL", "job_code": job.code}
    # Mỗi lệnh dỡ một nhật ký đổi trạng thái tác nhân SYSTEM kèm mã kế hoạch.
    for order in plan_orders(plan):
        [moved] = AuditEntry.objects.filter(
            action="WORK_ORDER_STATUS",
            object_id=order.pk,
        )
        assert moved.actor_kind == "SYSTEM"
        assert moved.before["status"] == "PLANNING"
        assert moved.after["status"] == "PENDING_APPROVAL"
        assert moved.after["plan_code"] == plan.code


def test_io_nearly_full_yard_leaves_the_last_row_without_a_slot(voyage):
    tiny_import_yard(stack_height=2)
    plan = make_plan(voyage, boxes(voyage, 1, 2, 3))
    job = expire_job(plan)

    result = apply_plan(plan, job)

    assert result is not None
    assert (result.placed_count, result.unplaced_count) == (2, 1)
    assert target_codes(plan) == ["F7-1-1-1", "F7-1-1-2", None]
    last = plan_orders(plan)[-1]
    assert last.status == "PENDING_APPROVAL"
    assert last.target_source is None
    assert last.blocked_reason == {
        "code": "NO_FEASIBLE_SLOT",
        "params": {},
        "root": last.pk,
    }
    assert not SlotClaim.objects.filter(holder_order_id=last.pk).exists()
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"
    assert fallback_entries(job)[0].after["unplaced_count"] == 1
    detail = services.get_vessel_plan(plan.code)
    assert detail.summary.warning_count == 1
    assert detail.items[-1].issue == services.PlanIssue(
        reason_code=ReasonCode.NO_FEASIBLE_SLOT,
        message="Không còn ô hợp lệ cho container",
    )


def test_io_mip_result_is_used_as_suggestion_without_fallback_entry(voyage):
    first, second = boxes(voyage, 1, 2)
    plan = make_plan(voyage, [first, second])
    job = succeed_job(
        plan,
        {first.pk: S("H8-5-2-1"), second.pk: S("F9-10-1-1")},
    )

    result = apply_plan(plan, job)

    assert result is not None
    assert (result.placed_count, result.unplaced_count) == (2, 0)
    assert target_codes(plan) == ["H8-5-2-1", "F9-10-1-1"]
    for order in plan_orders(plan):
        assert order.status == "PENDING_APPROVAL"
        assert order.target_source == "SUGGESTION"
        assert order.fallback_version is None
    assert fallback_entries(job) == []
    assert not PlacementSuggestion.objects.filter(
        job_id=job.pk,
        source="FALLBACK",
    ).exists()


def test_io_rejected_mip_row_falls_back_and_sees_the_earlier_claim(voyage):
    """Hai container cùng gợi ý MIP một ô: dòng đầu giữ ô đó, dòng sau thấy claim của
    dòng đầu (MIP bị từ chối trong khóa) nên dùng dự phòng, ô khác."""
    first, second = boxes(voyage, 1, 2)
    plan = make_plan(voyage, [first, second])
    job = succeed_job(plan, {first.pk: S("F7-1-1-1"), second.pk: S("F7-1-1-1")})

    apply_plan(plan, job)

    head, tail = plan_orders(plan)
    assert view(head.pk).target == S("F7-1-1-1")
    assert head.target_source == "SUGGESTION"
    assert tail.target_source == "FALLBACK"
    assert view(tail.pk).target not in {None, S("F7-1-1-1")}
    # Job SUCCEEDED mà một dòng chuyển sang dự phòng: đúng một nhật ký SYSTEM.
    [entry] = fallback_entries(job)
    assert entry.actor_kind == "SYSTEM"
    assert entry.after["reason"] == "MIP_REJECTED"
    assert (entry.after["placed_count"], entry.after["unplaced_count"]) == (2, 0)


def test_mip_slot_of_an_earlier_row_counts_in_the_fallback_batch(voyage):
    """Ô MIP đã giữ được cộng vào bãi trong bộ nhớ: dòng sau dùng dự phòng không chọn ô
    đó, nên không phải đọc lại bãi (đúng một gợi ý dự phòng cho dòng sau)."""
    first, second, third = boxes(voyage, 1, 2, 3)
    plan = make_plan(voyage, [first, second, third])
    # Dòng 1 dự phòng ở F7-1-1-1; dòng 3 không cộng dồn thì nhận F7-1-2-1, là ô MIP
    # của dòng 2.
    job = succeed_job(plan, {second.pk: S("F7-1-2-1")})

    apply_plan(plan, job)

    assert target_codes(plan) == ["F7-1-1-1", "F7-1-2-1", "F7-1-3-1"]
    assert [order.target_source for order in plan_orders(plan)] == [
        "FALLBACK",
        "SUGGESTION",
        "FALLBACK",
    ]
    assert (
        PlacementSuggestion.objects.filter(
            job_id=job.pk,
            container=third,
            source="FALLBACK",
        ).count()
        == 1
    )


def test_rejected_fallback_slot_is_recomputed_once_on_a_fresh_yard(
    voyage,
    monkeypatch,
):
    """Ô dự phòng bị chiếm sau khi đọc bãi (giữa lúc đọc và lúc khóa): rollback, đọc lại
    bãi, thử lại đúng một lần."""
    first, second = boxes(voyage, 1, 2)
    plan = make_plan(voyage, [first, second])
    job = expire_job(plan)
    original = services.optimization_services.FallbackBatch.__init__

    def stale_init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        # Một lượt khác chiếm F7-1-1-1 ngay sau khi lô đọc bãi.
        intruder = create_container(stage="IN_YARD", direction="IMPORT")
        create_claim(intruder, "F7-1-1-1")

    monkeypatch.setattr(
        services.optimization_services.FallbackBatch,
        "__init__",
        stale_init,
    )

    result = apply_plan(plan, job)

    assert result is not None
    assert result.placed_count == 2  # noqa: PLR2004
    codes = target_codes(plan)
    assert S("F7-1-1-1").code not in codes
    assert len(set(codes)) == 2  # noqa: PLR2004
    # Dòng đầu: gợi ý cũ bị từ chối và một gợi ý tính lại.
    assert (
        PlacementSuggestion.objects.filter(job_id=job.pk, container=first).count() == 2  # noqa: PLR2004
    )


def test_io_superseded_job_changes_nothing(voyage):
    plan = make_plan(voyage, boxes(voyage, 1, 2))
    job = expire_job(plan)
    VesselPlan.objects.filter(pk=plan.pk).update(current_job_id=job.pk + 1000)
    before = list(WorkOrder.objects.filter(vessel_plan=plan).order_by("pk").values())

    result = apply_plan(plan, job)

    assert result == services.PlanApplication(
        outcome=services.ApplyOutcome.SUPERSEDED_JOB,
        plan_id=plan.pk,
    )
    assert list(WorkOrder.objects.filter(vessel_plan=plan).order_by("pk").values()) == (
        before
    )
    plan.refresh_from_db()
    assert plan.status == "COMPUTING"
    job.refresh_from_db()
    assert job.apply_result["outcome"] == "SUPERSEDED_JOB"
    assert fallback_entries(job) == []
    assert not SlotClaim.objects.filter(kind="RESERVED").exists()


def test_io_cancelled_plan_marks_the_job_superseded(voyage):
    plan = make_plan(voyage, boxes(voyage, 1))
    job = expire_job(plan)
    VesselPlan.objects.filter(pk=plan.pk).update(status="CANCELLED")

    result = apply_plan(plan, job)

    assert result is not None
    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB
    assert plan_orders(plan)[0].status == "PLANNING"


def test_io_applying_twice_writes_nothing_the_second_time(voyage):
    plan = make_plan(voyage, boxes(voyage, 1, 2))
    job = expire_job(plan)
    apply_plan(plan, job)
    orders = list(WorkOrder.objects.filter(vessel_plan=plan).order_by("pk").values())
    audit_count = AuditEntry.objects.count()
    suggestions = PlacementSuggestion.objects.count()

    assert apply_plan(plan, job) is None

    assert list(WorkOrder.objects.filter(vessel_plan=plan).order_by("pk").values()) == (
        orders
    )
    assert AuditEntry.objects.count() == audit_count
    assert PlacementSuggestion.objects.count() == suggestions


def test_cancelled_and_load_orders_are_skipped(voyage):
    kept, cancelled = boxes(voyage, 1, 2)
    outbound = create_container(
        container_number(40, "MSC"),
        vessel_visit=voyage,
        vgm_kg=20_000,
    )
    plan = make_plan(voyage, [kept, cancelled], load=[outbound])
    job = expire_job(plan)
    victim = next(o for o in plan_orders(plan) if o.container_id == cancelled.pk)
    services.cancel_order(SYSTEM, victim.pk, victim.version, "Bỏ khỏi danh sách.")
    load = next(o for o in plan_orders(plan) if o.kind == "LOAD")
    load_before = WorkOrder.objects.filter(pk=load.pk).values().get()

    result = apply_plan(plan, job)

    assert result is not None
    assert (result.placed_count, result.unplaced_count) == (1, 0)
    statuses = {order.container_id: order.status for order in plan_orders(plan)}
    assert statuses == {
        kept.pk: "PENDING_APPROVAL",
        cancelled.pk: "CANCELLED",
        outbound.pk: "PENDING_APPROVAL",
    }
    assert WorkOrder.objects.filter(pk=load.pk).values().get() == load_before


def test_a_job_of_another_subject_is_a_value_error(voyage):
    plan = make_plan(voyage, boxes(voyage, 1))
    other = make_plan(voyage, boxes(voyage, 2))
    job = expire_job(plan)

    with pytest.raises(ValueError, match=f"không phải kế hoạch {other.pk}"):
        services.apply_vessel_plan_job(job.pk, other.pk)

    job.refresh_from_db()
    assert job.applied_at is None
    assert job.kind == JobKind.VESSEL_BATCH
    assert job.subject_kind == SubjectKind.VESSEL_PLAN


# ---------------------------------------------------------------------------
# NFR-08: lệnh của kế hoạch chưa duyệt không tới cabin.
# ---------------------------------------------------------------------------


def test_pending_approval_plan_orders_never_reach_the_cabin(voyage, monkeypatch):
    now = vn(29, 10, 0)
    freeze(monkeypatch, now)
    rtg = create_equipment("RTG-07", blocks=("F7",))
    operator = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtg, operator, now.date(), "DAY")
    plan = make_plan(voyage, boxes(voyage, 1, 2))
    apply_plan(plan, expire_job(plan))
    # Kể cả khi lệnh chờ duyệt đã mang RTG (vd. dữ liệu sửa tay), cabin không hiện.
    WorkOrder.objects.filter(vessel_plan=plan).update(rtg=rtg)

    cabin = services.list_cabin_orders(user_actor(operator))

    assert {order.status for order in plan_orders(plan)} == {"PENDING_APPROVAL"}
    assert cabin.count == 0
    assert cabin.current is None
    assert cabin.rtg_code == "RTG-07"


# ---------------------------------------------------------------------------
# Lượt review: lỗi một dòng, bãi trong bộ nhớ cũ, lệnh ngoài job, kế hoạch hết lệnh.
# ---------------------------------------------------------------------------


def test_io_mip_slot_with_hc_violation_falls_back_for_that_row(voyage):
    """Ô MIP lơ lửng (tier 2 trên chồng trống, HC-2): `HC_VIOLATION`, dòng đó dùng dự
    phòng; nhật ký dự phòng lý do `MIP_REJECTED`."""
    (box,) = boxes(voyage, 1)
    plan = make_plan(voyage, [box])
    job = succeed_job(plan, {box.pk: S("F7-2-1-2")})

    apply_plan(plan, job)

    (order,) = plan_orders(plan)
    assert order.status == "PENDING_APPROVAL"
    assert order.target_source == "FALLBACK"
    assert view(order.pk).target == S("F7-1-1-1")
    [entry] = fallback_entries(job)
    assert entry.after["reason"] == "MIP_REJECTED"


def test_succeeded_job_without_mip_for_a_row_writes_no_mip_result(voyage):
    first, second = boxes(voyage, 1, 2)
    plan = make_plan(voyage, [first, second])
    job = succeed_job(plan, {first.pk: S("H8-5-2-1")})

    apply_plan(plan, job)

    assert [order.target_source for order in plan_orders(plan)] == [
        "SUGGESTION",
        "FALLBACK",
    ]
    [entry] = fallback_entries(job)
    assert entry.after["reason"] == "NO_MIP_RESULT"


def test_a_non_hc_domain_error_on_one_row_only_rejects_that_row(voyage, monkeypatch):
    """Ứng viên của một dòng ném `DomainError` khác HC (vd. ô ngoài block đã đổi bố
    cục): chỉ dòng đó bị từ chối (thử lại một lần rồi `NO_FEASIBLE_SLOT`), kế hoạch vẫn
    sang `PENDING_APPROVAL`."""
    first, broken, third = boxes(voyage, 1, 2, 3)
    plan = make_plan(voyage, [first, broken, third])
    job = expire_job(plan)
    original = services._set_target  # noqa: SLF001

    def failing(order, slot, source, suggestion=None):
        if order.container_id == broken.pk and slot is not None:
            raise DomainError(ErrorCode.VALIDATION_ERROR)
        return original(order, slot, source, suggestion)

    monkeypatch.setattr(services, "_set_target", failing)

    result = apply_plan(plan, job)

    assert result is not None
    assert (result.placed_count, result.unplaced_count) == (2, 1)
    head, middle, tail = plan_orders(plan)
    assert (head.status, tail.status) == ("PENDING_APPROVAL", "PENDING_APPROVAL")
    assert view(head.pk).target is not None
    assert view(tail.pk).target is not None
    assert middle.status == "PENDING_APPROVAL"
    assert middle.target_block_id is None
    assert middle.blocked_reason["code"] == "NO_FEASIBLE_SLOT"
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"
    job.refresh_from_db()
    assert job.applied_at is not None


def test_no_slot_on_the_in_memory_yard_is_retried_once_on_a_fresh_yard(
    voyage,
    monkeypatch,
):
    """Bãi trong bộ nhớ báo hết ô nhưng ô đã được nhả sau khi đọc: đọc lại bãi một lần
    và giữ được ô."""
    tiny_import_yard(stack_height=1)
    (box,) = boxes(voyage, 1)
    plan = make_plan(voyage, [box])
    job = expire_job(plan)
    blocker = create_claim(
        create_container(stage="IN_YARD", direction="IMPORT"),
        "F7-1-1-1",
    )
    original = services.optimization_services.FallbackBatch.__init__

    def stale_init(self, *args, **kwargs):
        original(self, *args, **kwargs)
        blocker.delete()

    monkeypatch.setattr(
        services.optimization_services.FallbackBatch,
        "__init__",
        stale_init,
    )

    result = apply_plan(plan, job)

    assert result is not None
    assert (result.placed_count, result.unplaced_count) == (1, 0)
    assert target_codes(plan) == ["F7-1-1-1"]


def test_fallback_batch_accept_reloads_a_stale_projection(voyage):
    (box,) = boxes(voyage, 1)
    batch = optimization_services.FallbackBatch([box.pk], job_id=None)
    stale = batch._projection  # noqa: SLF001

    # Ô ngoài bố cục đã đọc: `reserve_in` ValueError, đọc lại bãi thay vì ném.
    batch.accept(box.pk, S("F7-99-1-1"))

    assert batch._projection is not stale  # noqa: SLF001


def _retarget_by_hand(order: WorkOrder, code: str) -> None:
    """Lệnh dỡ PLANNING được gán ô tay (không còn job hiện hành), ghi thẳng bằng ORM."""
    slot = S(code)
    WorkOrder.objects.filter(pk=order.pk).update(
        target_block=Block.objects.get(code=slot.block_code),
        target_source="MANUAL",
        current_job_id=None,
        **ORDER_TARGET.values(slot),
    )


def test_planning_order_outside_the_job_keeps_its_manual_target(voyage):
    first, manual = boxes(voyage, 1, 2)
    plan = make_plan(voyage, [first, manual])
    job = expire_job(plan)
    _retarget_by_hand(plan_orders(plan)[1], "F8-3-1-1")

    result = apply_plan(plan, job)

    assert result is not None
    assert (result.placed_count, result.unplaced_count) == (2, 0)
    stray = plan_orders(plan)[1]
    assert stray.status == "PENDING_APPROVAL"
    assert stray.target_source == "MANUAL"
    assert view(stray.pk).target == S("F8-3-1-1")
    assert reserved_at("F8-3-1-1").holder_order_id == stray.pk
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"


def test_planning_order_outside_the_job_with_a_taken_slot_gets_no_slot(voyage):
    first, manual = boxes(voyage, 1, 2)
    plan = make_plan(voyage, [first, manual])
    job = expire_job(plan)
    _retarget_by_hand(plan_orders(plan)[1], "F8-3-1-1")
    create_claim(create_container(stage="IN_YARD", direction="IMPORT"), "F8-3-1-1")

    result = apply_plan(plan, job)

    assert result is not None
    assert (result.placed_count, result.unplaced_count) == (1, 1)
    stray = plan_orders(plan)[1]
    assert stray.status == "PENDING_APPROVAL"
    assert stray.target_block_id is None
    assert stray.target_source is None
    assert stray.blocked_reason["code"] == "NO_FEASIBLE_SLOT"


def test_plan_with_every_order_cancelled_is_cancelled(voyage):
    plan = make_plan(voyage, boxes(voyage, 1, 2))
    job = expire_job(plan)
    for order in plan_orders(plan):
        services.cancel_order(SYSTEM, order.pk, order.version, "Bỏ khỏi danh sách.")

    result = apply_plan(plan, job)

    assert result is not None
    assert (result.placed_count, result.unplaced_count) == (0, 0)
    plan.refresh_from_db()
    assert plan.status == "CANCELLED"
    [status] = AuditEntry.objects.filter(action=ACTION_PLAN_STATUS, object_id=plan.pk)
    assert status.actor_kind == "SYSTEM"
    assert status.before == {"status": "COMPUTING"}
    assert status.after == {"status": "CANCELLED", "job_code": job.code}
    assert services.pending_approval_plans() == []


def test_a_job_of_another_kind_is_a_value_error(voyage):
    (box,) = boxes(voyage, 1)
    plan = make_plan(voyage, [box])
    single = optimization_services.create_job(
        JobKind.SINGLE,
        SubjectKind.VESSEL_PLAN,
        plan.pk,
        [box.pk],
    )
    OptimizationJob.objects.filter(pk=single.id).update(
        deadline_at=Now() - timedelta(seconds=1),
    )
    optimization_services.expire_job(single.id)

    with pytest.raises(ValueError, match="chỉ áp dụng job VESSEL_BATCH"):
        services.apply_vessel_plan_job(single.id, plan.pk)

    assert OptimizationJob.objects.get(pk=single.id).applied_at is None


# ---------------------------------------------------------------------------
# Dòng `PENDING_APPROVAL` của lần tính lại (story 6.3 phần A).
# ---------------------------------------------------------------------------


def test_recomputed_pending_rows_take_mip_slots_without_a_status_change(voyage):
    """Dòng `PENDING_APPROVAL` không ô của job hiện hành (sau tính lại) nhận ô MIP qua
    `_set_target` (reserve kiểm HC), không chuyển trạng thái, `version` + 1; dòng sửa
    tay (không còn `current_job_id`) không bị ghi đè."""
    first, second = boxes(voyage, 1, 2)
    plan = make_plan(voyage, [first, second])
    apply_plan(plan, expire_job(plan))
    actor = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    head, tail = plan_orders(plan)
    services.retarget_vessel_plan_item(
        actor,
        plan.code,
        tail.pk,
        target="F8-3-1-1",
        version=tail.version,
        reason="Đổi ô",
    )
    services.recompute_vessel_plan(actor, plan.code)
    head.refresh_from_db()
    version = head.version
    # Job mới chỉ hỏi ô cho dòng không sửa tay.
    job = succeed_job(plan, {first.pk: S("H8-5-2-1")})

    result = apply_plan(plan, job)

    assert result is not None
    assert (result.placed_count, result.unplaced_count) == (1, 0)
    head, tail = plan_orders(plan)
    assert head.status == "PENDING_APPROVAL"
    assert head.target_source == "SUGGESTION"
    assert view(head.pk).target == S("H8-5-2-1")
    assert head.version == version + 1
    assert head.applied_suggestion_id is not None
    assert reserved_at("H8-5-2-1").holder_order_id == head.pk
    assert view(tail.pk).target == S("F8-3-1-1")
    assert tail.target_source == "MANUAL"
    assert tail.current_job_id is None
    plan.refresh_from_db()
    assert plan.status == "PENDING_APPROVAL"
    # Chỉ một lần đổi trạng thái (lần áp dụng đầu): dòng chờ duyệt không chuyển lại.
    assert (
        AuditEntry.objects.filter(action="WORK_ORDER_STATUS", object_id=head.pk).count()
        == 1
    )


def test_recomputed_pending_row_without_slot_keeps_its_status(voyage):
    tiny_import_yard(stack_height=1)
    plan = make_plan(voyage, boxes(voyage, 1))
    apply_plan(plan, expire_job(plan))
    actor = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    services.recompute_vessel_plan(actor, plan.code)
    create_claim(create_container(stage="IN_YARD", direction="IMPORT"), "F7-1-1-1")
    [row] = plan_orders(plan)

    result = apply_plan(plan, expire_job(plan))

    assert result is not None
    assert (result.placed_count, result.unplaced_count) == (0, 1)
    [after] = plan_orders(plan)
    assert after.status == "PENDING_APPROVAL"
    assert after.target_block_id is None
    assert after.blocked_reason["code"] == "NO_FEASIBLE_SLOT"
    assert after.version == row.version + 1
