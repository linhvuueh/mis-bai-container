"""Job đặt chỗ của lệnh và áp dụng kết quả lên lệnh (story 5.2 phần B):
`create_placement_job`, `apply_job` / `apply_job_outcome`, và phần mới của `_set_target`
(gợi ý đã áp dụng, phiên bản luật dự phòng, job hiện hành).

Phủ đủ các dòng của ma trận I/O: MIP đạt, hết hạn, không giải được, MIP vi phạm, ô dự
phòng bị chiếm, hết ô, job cũ, đã áp dụng, lỗi giữa chừng; thêm phát hành bị chặn vì lý
do không phải HC (`BLOCKED`).

Bãi có 24 block mặc định ghi thẳng bằng ORM. Lệnh `YARD_IN` (`origin = GATE`) cho lượt
EXPECTED chưa có ô đích; job tạo bằng `create_placement_job` thật. Bất biến claim của
story 4.2 kiểm sau mọi test.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import transaction
from django.db.models.functions import Now

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import ReasonCode
from mis.operations.rules.work_order import TargetSource
from mis.operations.tests.orders import HELD_REASON
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import create
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import refused
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import row
from mis.operations.tests.orders import run
from mis.operations.tests.orders import start
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import view
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import expire_job
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_orders
from mis.optimization import services as optimization_services
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules.job import JobKind
from mis.optimization.rules.job import SubjectKind
from mis.optimization.rules.job import SuggestionSource
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from mis.containers.models import Container
    from mis.optimization.services import JobState
    from mis.optimization.services import Suggestion

pytestmark = pytest.mark.django_db

MIP = SuggestionSource.MIP
FALLBACK = SuggestionSource.FALLBACK
ACTION_FALLBACK = "OPTIMIZATION_JOB_FALLBACK"
REASON = "Điều độ chọn ô khác."


@pytest.fixture(autouse=True)
def _yard(db, settings):
    settings.MIS_MAX_VGM_KG = 30_480
    create_default_blocks()
    yield
    assert_claims_match_orders()


def planning_order(serial: int, **values: Any) -> services.WorkOrderView:
    """Lệnh YARD_IN `PLANNING` (origin GATE) chưa có ô đích cho một lượt EXPECTED."""
    box = create_container(container_number(serial), **{"vgm_kg": 20_000, **values})
    return services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.GATE,
    ).order


def manual_order(serial: int, target: str) -> services.WorkOrderView:
    """Lệnh YARD_IN `PLANNING` có ô đích gán tay `target`."""
    box = create_container(container_number(serial), vgm_kg=20_000)
    return services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.GATE,
        S(target),
        TargetSource.MANUAL,
    ).order


def with_job(
    serial: int,
    **values: Any,
) -> tuple[services.WorkOrderView, JobState]:
    order = planning_order(serial, **values)
    return order, services.create_placement_job(order.id)


def occupy(serial: int, code: str) -> Container:
    """Một lượt khác chiếm ô `code` (claim OCCUPIED ghi thẳng bằng ORM)."""
    other = create_container(container_number(serial), stage="IN_YARD")
    create_claim(other, code)
    return other


def succeed(job: JobState, mip: str | None = None) -> Suggestion | None:
    """Bộ tối ưu nhận job, (tùy chọn) ghi gợi ý MIP ở ô `mip`, rồi nộp đúng hạn."""
    token = optimization_services.claim_job(job.id).claim_token
    assert token is not None
    suggestion = None
    if mip is not None:
        suggestion = optimization_services.record_suggestion(
            WorkOrder.objects.get(pk=job.subject_id).container_id,
            S(mip),
            MIP,
            job_id=job.id,
        )
    optimization_services.submit_result_by_id(job.id, token)
    return suggestion


def expire(job: JobState) -> None:
    OptimizationJob.objects.filter(pk=job.id).update(
        deadline_at=Now() - timedelta(seconds=1),
    )
    optimization_services.expire_overdue_jobs()


def fail(job: JobState) -> None:
    token = optimization_services.claim_job(job.id).claim_token
    assert token is not None
    optimization_services.fail_job_by_id(job.id, token)


def precompute(order: services.WorkOrderView, job: JobState) -> Suggestion:
    suggestion = optimization_services.suggest_fallback(
        order.container_id,
        job_id=job.id,
    )
    assert suggestion is not None
    return suggestion


def apply(order: services.WorkOrderView, job: JobState) -> services.JobApplication:
    result = services.apply_job(job.id, order.id)
    assert isinstance(result, services.JobApplication)
    return result


def job_row(job: JobState) -> OptimizationJob:
    return OptimizationJob.objects.get(pk=job.id)


def fallback_entries(job: JobState) -> list[AuditEntry]:
    return list(
        AuditEntry.objects.filter(action=ACTION_FALLBACK, object_id=job.id).order_by(
            "pk",
        ),
    )


def order_actions(order_id: int) -> list[tuple[str, str]]:
    return list(
        AuditEntry.objects.filter(object_type="WorkOrder", object_id=order_id)
        .order_by("pk")
        .values_list("action", "actor_kind"),
    )


def assert_released_at(
    order: services.WorkOrderView,
    slot: str,
    source: TargetSource,
) -> WorkOrder:
    stored = WorkOrder.objects.get(pk=order.id)
    assert stored.status == "RELEASED"
    assert view(order.id).target == S(slot)
    assert stored.target_source == source
    assert reserved_at(slot).holder_order_id == order.id
    return stored


# ---------------------------------------------------------------------------
# Tạo job đặt chỗ.
# ---------------------------------------------------------------------------


def test_create_placement_job_makes_it_the_current_job():
    order = planning_order(1)

    job = services.create_placement_job(order.id)

    assert job.kind is JobKind.SINGLE
    assert job.subject_kind is SubjectKind.ORDER
    assert job.subject_id == order.id
    stored = WorkOrder.objects.get(pk=order.id)
    assert stored.current_job_id == job.id
    assert stored.version == order.version
    place = job_row(job).payload["request"]["place"]
    assert [entry["container_number"] for entry in place] == [
        stored.container.number,
    ]


def test_a_new_placement_job_replaces_the_current_one():
    order, first = with_job(1)

    second = services.create_placement_job(order.id, SubjectKind.GATE_ORDER)

    assert second.subject_kind is SubjectKind.GATE_ORDER
    assert WorkOrder.objects.get(pk=order.id).current_job_id == second.id
    assert first.id != second.id


def test_placement_job_needs_a_planning_order():
    order = planning_order(1)
    services.cancel_order(SYSTEM, order.id, order.version, REASON)

    error = refused(lambda: services.create_placement_job(order.id))

    assert error.code == ErrorCode.INVALID_TRANSITION
    assert "Đã hủy" in error.message
    assert not OptimizationJob.objects.exists()
    assert refused(lambda: services.create_placement_job(999_999)).code == (
        ErrorCode.NOT_FOUND
    )


def test_placement_job_for_an_order_without_a_yard_target_is_a_value_error():
    box = placed(1, "F5-31-2-1")
    order = services.create_order(
        SYSTEM,
        OrderKind.YARD_OUT,
        box.pk,
        OrderOrigin.DISPATCHER,
    ).order

    with pytest.raises(ValueError, match="không có ô đích"):
        services.create_placement_job(order.id)
    assert not OptimizationJob.objects.exists()


def test_placement_containers_reads_the_order_container():
    order = planning_order(1)

    assert services.placement_containers(order.id) == [order.container_id]
    assert services.placement_containers(999_999) == []


# ---------------------------------------------------------------------------
# Ma trận I/O: áp dụng kết quả.
# ---------------------------------------------------------------------------


def test_io_mip_result_is_placed_with_source_suggestion():
    order, job = with_job(1)
    mip = succeed(job, "F2-5-1-1")
    assert mip is not None

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.PLACED
    stored = assert_released_at(order, "F2-5-1-1", TargetSource.SUGGESTION)
    assert stored.applied_suggestion_id == mip.id
    assert stored.fallback_version is None
    # Job hiện hành giữ nguyên sau khi áp dụng (story 5.4 đọc trạng thái qua nó).
    assert stored.current_job_id == job.id
    assert fallback_entries(job) == []
    assert order_actions(order.id) == [
        ("WORK_ORDER_CREATE", "SYSTEM"),
        ("WORK_ORDER_RELEASE", "SYSTEM"),
    ]
    stored_job = job_row(job)
    assert stored_job.applied_at is not None
    assert stored_job.apply_lease_until is None
    assert stored_job.apply_result == {
        "outcome": "PLACED",
        "order_id": order.id,
        "suggestion_id": mip.id,
        "source": "MIP",
        "slot": "F2-5-1-1",
        "fallback_reason": None,
        "recomputed": False,
    }


def test_io_expired_job_uses_the_precomputed_fallback():
    order, job = with_job(1)
    ready = precompute(order, job)
    expire(job)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.PLACED
    stored = assert_released_at(order, str(ready.slot), TargetSource.FALLBACK)
    assert stored.applied_suggestion_id == ready.id
    assert stored.fallback_version == 1
    # Không tính lại: chỉ có gợi ý tính sẵn.
    assert PlacementSuggestion.objects.filter(job_id=job.id).count() == 1
    (entry,) = fallback_entries(job)
    assert entry.actor_kind == "SYSTEM"
    assert entry.object_type == "OptimizationJob"
    assert entry.object_code == job.code
    assert entry.after == {
        "reason": "EXPIRED",
        "recomputed": False,
        "slot": str(ready.slot),
        "fallback_version": 1,
        "outcome": "PLACED",
        "order_id": order.id,
    }
    assert job_row(job).apply_result == {
        "outcome": "PLACED",
        "order_id": order.id,
        "suggestion_id": ready.id,
        "source": "FALLBACK",
        "slot": str(ready.slot),
        "fallback_reason": "EXPIRED",
        "recomputed": False,
    }


def test_io_expired_job_without_a_precomputed_fallback_computes_it_now():
    order, job = with_job(1)
    expire(job)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.PLACED
    (suggestion,) = PlacementSuggestion.objects.filter(job_id=job.id)
    assert suggestion.source == "FALLBACK"
    stored = assert_released_at(order, "F1-1-1-1", TargetSource.FALLBACK)
    assert stored.applied_suggestion_id == suggestion.pk
    assert fallback_entries(job)[0].after["recomputed"] is False


def test_io_failed_job_uses_the_fallback():
    order, job = with_job(1)
    fail(job)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.PLACED
    assert result.fallback_reason is services.FallbackReason.FAILED
    assert_released_at(order, "F1-1-1-1", TargetSource.FALLBACK)
    assert fallback_entries(job)[0].after["reason"] == "FAILED"


def test_succeeded_job_without_a_mip_suggestion_uses_the_fallback():
    order, job = with_job(1)
    succeed(job)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.PLACED
    assert result.fallback_reason is services.FallbackReason.NO_MIP_RESULT
    assert_released_at(order, "F1-1-1-1", TargetSource.FALLBACK)
    assert fallback_entries(job)[0].after["reason"] == "NO_MIP_RESULT"


def test_io_mip_slot_taken_is_rolled_back_then_the_fallback_is_used():
    order, job = with_job(1)
    mip = succeed(job, "F2-5-1-1")
    occupy(2, "F2-5-1-1")

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.PLACED
    assert result.fallback_reason is services.FallbackReason.MIP_REJECTED
    stored = assert_released_at(order, "F1-1-1-1", TargetSource.FALLBACK)
    assert mip is not None
    assert stored.applied_suggestion_id != mip.id
    assert stored.fallback_version == 1
    # Lần thử MIP đã rollback: không có nhật ký "bị chặn", chỉ một lần tăng version.
    assert order_actions(order.id) == [
        ("WORK_ORDER_CREATE", "SYSTEM"),
        ("WORK_ORDER_RELEASE", "SYSTEM"),
    ]
    assert stored.version == order.version + 1
    assert stored.target_version == order.target_version + 1
    (entry,) = fallback_entries(job)
    assert entry.after["reason"] == "MIP_REJECTED"
    assert entry.after["slot"] == "F1-1-1-1"


def test_io_taken_fallback_slot_is_recomputed_once():
    order, job = with_job(1)
    ready = precompute(order, job)
    expire(job)
    occupy(2, str(ready.slot))

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.PLACED
    assert result.recomputed is True
    assert result.slot != ready.slot
    assert result.slot is not None
    stored = assert_released_at(order, str(result.slot), TargetSource.FALLBACK)
    newest = PlacementSuggestion.objects.filter(job_id=job.id).order_by("pk").last()
    assert newest is not None
    assert newest.pk != ready.id
    assert stored.applied_suggestion_id == newest.pk
    (entry,) = fallback_entries(job)
    assert entry.after["recomputed"] is True
    assert entry.after["slot"] == str(result.slot)
    assert job_row(job).apply_result["recomputed"] is True


def test_io_no_feasible_slot_leaves_the_order_planning():
    # VGM vượt HC-8: luật dự phòng không còn ô nào.
    order, job = with_job(1, vgm_kg=40_000)
    expire(job)

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.NO_FEASIBLE_SLOT
    stored = WorkOrder.objects.get(pk=order.id)
    assert stored.status == "PLANNING"
    assert stored.target_block_id is None
    assert stored.version == order.version
    assert order_actions(order.id) == [("WORK_ORDER_CREATE", "SYSTEM")]
    (entry,) = fallback_entries(job)
    assert entry.after == {
        "reason": "EXPIRED",
        "recomputed": False,
        "slot": None,
        "fallback_version": 1,
        "outcome": "NO_FEASIBLE_SLOT",
        "order_id": order.id,
    }
    assert job_row(job).apply_result == {
        "outcome": "NO_FEASIBLE_SLOT",
        "order_id": order.id,
        "suggestion_id": None,
        "source": None,
        "slot": None,
        "fallback_reason": "EXPIRED",
        "recomputed": False,
    }


def test_io_recomputed_fallback_still_refused_is_no_feasible_slot(monkeypatch):
    order, job = with_job(1)
    expire(job)
    occupy(2, "F4-1-1-1")
    # Luật dự phòng (giả) luôn chỉ ô đã bị chiếm: lần đầu và lần tính lại đều bị từ
    # chối.
    monkeypatch.setattr(optimization_services, "fallback_slot", lambda _: S("F4-1-1-1"))

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.NO_FEASIBLE_SLOT
    assert result.recomputed is True
    assert WorkOrder.objects.get(pk=order.id).target_block_id is None
    assert PlacementSuggestion.objects.filter(job_id=job.id).count() == 2  # noqa: PLR2004
    (entry,) = fallback_entries(job)
    assert entry.after["slot"] is None
    assert entry.after["recomputed"] is True
    assert order_actions(order.id) == [("WORK_ORDER_CREATE", "SYSTEM")]


def test_non_hc_block_keeps_the_target_and_the_blocked_reason():
    """Ô MIP tựa lên ô giữ chỗ của một lệnh đang tạm dừng: phát hành bị chặn `CASCADE`
    (không phải HC), như phát hành tay: lệnh giữ ô đích và `blocked_reason`."""
    below = manual_order(2, "F3-1-1-1")
    assert services.release_order(SYSTEM, below.id, below.version).released
    suspend([below.id], HELD_REASON)
    order, job = with_job(1)
    mip = succeed(job, "F3-1-1-2")

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.BLOCKED
    assert result.fallback_reason is None
    stored = WorkOrder.objects.get(pk=order.id)
    assert stored.status == "PLANNING"
    assert view(order.id).target == S("F3-1-1-2")
    assert stored.target_source == "SUGGESTION"
    assert mip is not None
    assert stored.applied_suggestion_id == mip.id
    assert stored.blocked_reason["code"] == "CASCADE"
    assert order_actions(order.id)[-1] == ("WORK_ORDER_BLOCK", "SYSTEM")
    assert fallback_entries(job) == []
    assert job_row(job).apply_result["outcome"] == "BLOCKED"


def test_hc_violation_behind_a_cascade_block_is_rejected():
    """Ô MIP vừa tựa lên ô giữ chỗ của lệnh đang tạm dừng (`CASCADE`, mục kiểm đầu
    tiên) vừa vi phạm HC-8 (VGM vượt mức): bị từ chối như vi phạm HC, rollback, rồi
    thử luật dự phòng (không còn ô)."""
    below = manual_order(2, "F3-1-1-1")
    assert services.release_order(SYSTEM, below.id, below.version).released
    suspend([below.id], HELD_REASON)
    order, job = with_job(1, vgm_kg=40_000)
    succeed(job, "F3-1-1-2")

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.NO_FEASIBLE_SLOT
    assert result.fallback_reason is services.FallbackReason.MIP_REJECTED
    stored = WorkOrder.objects.get(pk=order.id)
    assert stored.status == "PLANNING"
    assert stored.target_block_id is None
    assert stored.blocked_reason == {}
    assert order_actions(order.id) == [("WORK_ORDER_CREATE", "SYSTEM")]
    (entry,) = fallback_entries(job)
    assert entry.after["reason"] == "MIP_REJECTED"


@pytest.mark.parametrize("change", ["retarget", "cancel", "new_job", "released"])
def test_io_superseded_job_only_marks_the_job(change):
    if change == "released":
        # Lệnh có ô gán tay xin job, rồi được phát hành tay: job vẫn hiện hành nhưng
        # lệnh không còn `PLANNING`.
        order = manual_order(1, "F6-3-1-1")
        job = services.create_placement_job(order.id)
        assert services.release_order(SYSTEM, order.id, order.version).released
    else:
        order, job = with_job(1)
    if change == "retarget":
        services.retarget_order(SYSTEM, order.id, "F6-2-1-1", order.version, REASON)
    elif change == "cancel":
        services.cancel_order(SYSTEM, order.id, order.version, REASON)
    elif change == "new_job":
        services.create_placement_job(order.id)
    expire(job)
    before = row(order)
    audit_count = AuditEntry.objects.count()

    result = apply(order, job)

    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB
    assert row(order) == before
    assert AuditEntry.objects.count() == audit_count
    assert not PlacementSuggestion.objects.filter(job_id=job.id).exists()
    assert job_row(job).apply_result == {
        "outcome": "SUPERSEDED_JOB",
        "order_id": order.id,
        "suggestion_id": None,
        "source": None,
        "slot": None,
        "fallback_reason": None,
        "recomputed": False,
    }


def test_superseded_when_the_order_is_gone():
    """Chủ thể của job là một lệnh không còn trong CSDL."""
    box = create_container(container_number(1), vgm_kg=20_000)
    job = optimization_services.create_job(
        JobKind.SINGLE,
        SubjectKind.ORDER,
        999_999,
        [box.pk],
    )
    expire(job)
    audit_count = AuditEntry.objects.count()

    result = services.apply_job(job.id, 999_999)

    assert result is not None
    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB
    assert job_row(job).applied_at is not None
    assert job_row(job).apply_result["order_id"] == 999_999  # noqa: PLR2004
    assert AuditEntry.objects.count() == audit_count
    assert not PlacementSuggestion.objects.filter(job_id=job.id).exists()


@pytest.mark.parametrize("mismatch", ["other_order", "other_subject_kind"])
def test_a_job_of_another_subject_is_a_value_error(mismatch):
    """Bên gọi truyền nhầm id: không đánh dấu job, không đổi lệnh nào."""
    order, job = with_job(1)
    if mismatch == "other_order":
        target = planning_order(2)
    else:
        target = order
        job = optimization_services.create_job(
            JobKind.SINGLE,
            SubjectKind.VESSEL_PLAN,
            order.id,
            [order.container_id],
        )
    expire(job)
    before = row(target)

    with pytest.raises(ValueError, match=f"không phải lệnh {target.id}"):
        services.apply_job(job.id, target.id)

    assert job_row(job).applied_at is None
    assert row(target) == before


def test_io_already_applied_job_writes_nothing():
    order, job = with_job(1)
    expire(job)
    first = apply(order, job)
    stored = row(order)
    applied = job_row(job)
    audit_count = AuditEntry.objects.count()

    assert first.outcome is services.ApplyOutcome.PLACED
    assert services.apply_job(job.id, order.id) is None
    assert row(order) == stored
    again = job_row(job)
    assert (again.applied_at, again.apply_result) == (
        applied.applied_at,
        applied.apply_result,
    )
    assert AuditEntry.objects.count() == audit_count


def test_io_error_midway_rolls_everything_back(monkeypatch):
    order, job = with_job(1)
    expire(job)
    before = row(order)

    def broken(*args: object) -> None:
        msg = "lỗi bất ngờ"
        raise RuntimeError(msg)

    monkeypatch.setattr(services, "release_core", broken)

    with pytest.raises(RuntimeError, match="lỗi bất ngờ"):
        apply(order, job)

    assert row(order) == before
    assert job_row(job).applied_at is None
    assert job_row(job).apply_result is None
    # Gợi ý tính ngay trong lần áp dụng cũng rollback.
    assert not PlacementSuggestion.objects.filter(job_id=job.id).exists()
    assert fallback_entries(job) == []
    # Vòng sau nhận lại job (không còn ai giữ quyền áp dụng).
    leased = optimization_services.lease_for_apply([SubjectKind.ORDER], 20)
    assert [leased_job.id for leased_job in leased] == [job.id]


def test_only_single_jobs_are_applied_by_the_single_path():
    order = planning_order(1)
    reshuffle = optimization_services.create_job(
        JobKind.RESHUFFLE,
        SubjectKind.ORDER,
        order.id,
        [order.container_id],
    )
    WorkOrder.objects.filter(pk=order.id).update(current_job_id=reshuffle.id)
    expire(reshuffle)

    with pytest.raises(ValueError, match="SINGLE"), transaction.atomic():
        services.apply_job_outcome(order.id, reshuffle.id)
    assert job_row(reshuffle).applied_at is None


def test_reshuffle_job_of_an_order_not_waiting_for_it_is_superseded():
    """Story 5.6: `apply_job` chuyển job `RESHUFFLE` sang `apply_reshuffle_outcome`;
    lệnh không chờ đảo chuyển (không `BURIED`) chỉ đánh dấu job `SUPERSEDED_JOB`."""
    order = planning_order(1)
    reshuffle = optimization_services.create_job(
        JobKind.RESHUFFLE,
        SubjectKind.ORDER,
        order.id,
        [order.container_id],
    )
    WorkOrder.objects.filter(pk=order.id).update(current_job_id=reshuffle.id)
    expire(reshuffle)

    result = services.apply_job(reshuffle.id, order.id)

    assert result is not None
    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB
    stored = job_row(reshuffle)
    assert stored.applied_at is not None
    assert stored.apply_result["outcome"] == "SUPERSEDED_JOB"
    assert view(order.id).status == OrderStatus.PLANNING


def test_applying_an_open_job_is_a_value_error():
    order, job = with_job(1)

    with pytest.raises(ValueError, match="chưa áp dụng được"):
        apply(order, job)


# ---------------------------------------------------------------------------
# Bỏ cuộc sau khi áp dụng lỗi quá số lần (retro Epic 5 A4): `give_up_job`,
# `give_up_vessel_plan_job`.
# ---------------------------------------------------------------------------


def test_give_up_marks_the_job_apply_failed_and_leaves_the_order():
    """ORDER `SINGLE`: chỉ đánh dấu job `APPLY_FAILED`, lệnh giữ `PLANNING` như
    `NO_FEASIBLE_SLOT`; không nhật ký nào."""
    order, job = with_job(1)
    expire(job)
    optimization_services.lease_for_apply([SubjectKind.ORDER], 20)
    before = row(order)
    audit_count = AuditEntry.objects.count()

    result = services.give_up_job(job.id, order.id)

    assert result is not None
    assert result.outcome is services.ApplyOutcome.APPLY_FAILED
    stored = job_row(job)
    assert stored.applied_at is not None
    assert stored.apply_result["outcome"] == "APPLY_FAILED"
    assert stored.apply_result["order_id"] == order.id
    assert stored.apply_lease_until is None
    assert row(order) == before
    assert view(order.id).status == OrderStatus.PLANNING
    assert AuditEntry.objects.count() == audit_count
    # Vòng sau không nhận lại job.
    assert optimization_services.lease_for_apply([SubjectKind.ORDER], 20) == []


def test_give_up_of_an_already_applied_job_writes_nothing():
    """Đua: job đã áp dụng xong trước khi bỏ cuộc khóa: không ghi gì."""
    order, job = with_job(1)
    expire(job)
    apply(order, job)
    stored = row(order)
    applied = job_row(job)

    assert services.give_up_job(job.id, order.id) is None

    again = job_row(job)
    assert (again.applied_at, again.apply_result) == (
        applied.applied_at,
        applied.apply_result,
    )
    assert again.apply_result["outcome"] == "PLACED"
    assert row(order) == stored


def test_give_up_of_a_job_no_longer_current_only_supersedes_it():
    """Job không còn hiện hành của lệnh (có job mới): `SUPERSEDED_JOB`, không phải
    `APPLY_FAILED`; lệnh không đổi."""
    order, job = with_job(1)
    expire(job)
    services.create_placement_job(order.id)
    before = row(order)

    result = services.give_up_job(job.id, order.id)

    assert result is not None
    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB
    assert job_row(job).apply_result["outcome"] == "SUPERSEDED_JOB"
    assert row(order) == before


def test_give_up_of_a_job_of_another_order_is_a_value_error():
    _, job = with_job(1)
    other = planning_order(2)
    expire(job)

    with pytest.raises(ValueError, match="không phải lệnh"):
        services.give_up_job(job.id, other.id)
    assert job_row(job).applied_at is None


def job_row_by_id(job_id: int) -> OptimizationJob:
    return OptimizationJob.objects.get(pk=job_id)


def test_give_up_of_a_reshuffle_job_keeps_buried_and_a_new_job_follows():
    """ORDER `RESHUFFLE`: chỉ đánh dấu job; lệnh giữ `PLANNING` bị chặn `BURIED`;
    phát hành lại thì `_request_reshuffle` tạo job mới (job cũ đã áp dụng)."""
    actor = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    bottom = placed(311, "F5-31-2-1")
    placed(312, "F5-31-2-2")
    order = create(actor, bottom, "F6-12-3-1").order
    outcome = services.release_order(actor, order.id, order.version)
    assert outcome.order.blocked_reason.code is ReasonCode.BURIED
    job_id = WorkOrder.objects.get(pk=order.id).current_job_id
    assert job_id is not None
    reshuffle = job_row_by_id(job_id)
    assert reshuffle.kind == JobKind.RESHUFFLE.value
    OptimizationJob.objects.filter(pk=job_id).update(
        deadline_at=Now() - timedelta(seconds=1),
    )
    optimization_services.expire_overdue_jobs()

    result = services.give_up_job(job_id, order.id)

    assert result is not None
    assert result.outcome is services.ApplyOutcome.APPLY_FAILED
    assert job_row_by_id(job_id).apply_result["outcome"] == "APPLY_FAILED"
    kept = view(order.id)
    assert kept.status == OrderStatus.PLANNING
    assert kept.blocked_reason.code is ReasonCode.BURIED
    assert not WorkOrder.objects.filter(kind="RESHUFFLE").exists()
    services.release_order(actor, order.id, kept.version)
    new_job_id = WorkOrder.objects.get(pk=order.id).current_job_id
    assert new_job_id not in {None, job_id}
    new_job = job_row_by_id(new_job_id)
    assert new_job.kind == JobKind.RESHUFFLE.value
    assert new_job.applied_at is None


def test_give_up_of_a_vessel_plan_job_keeps_the_plan_computing():
    """VESSEL_PLAN: chỉ đánh dấu job `APPLY_FAILED`; kế hoạch giữ `COMPUTING`, lệnh dỡ
    giữ `PLANNING` (Điều độ hủy rồi tạo lại bằng nút có sẵn)."""
    voyage = create_vessel_visit("SONGHAU", "2611W")
    plan = make_plan(voyage, [discharge_box(serial, voyage) for serial in (41, 42)])
    job = expire_job(plan)
    before = [(order.pk, order.status) for order in plan_orders(plan)]

    result = services.give_up_vessel_plan_job(job.pk, plan.pk)

    assert result is not None
    assert result.outcome is services.ApplyOutcome.APPLY_FAILED
    job.refresh_from_db()
    assert job.applied_at is not None
    assert job.apply_result["outcome"] == "APPLY_FAILED"
    assert job.apply_result["plan_id"] == plan.pk
    plan.refresh_from_db()
    assert plan.status == "COMPUTING"
    assert plan.current_job_id == job.pk
    assert [(order.pk, order.status) for order in plan_orders(plan)] == before
    assert all(status == "PLANNING" for _, status in before)
    # Gọi lại: job đã áp dụng, không ghi gì.
    assert services.give_up_vessel_plan_job(job.pk, plan.pk) is None


def test_d3_says_the_plan_gave_up_only_after_the_give_up(admin):
    """Retro Epic 6 B7: `gave_up` cho D3 biết không còn gì chạy."""
    voyage = create_vessel_visit("SONGHAU", "2611W")
    plan = make_plan(voyage, [discharge_box(44, voyage)])
    job = expire_job(plan)
    url = f"/api/vessel-plans/{plan.code}"
    assert admin.get(url).json()["gave_up"] is False

    services.give_up_vessel_plan_job(job.pk, plan.pk)

    body = admin.get(url).json()
    assert (body["status"], body["gave_up"]) == ("COMPUTING", True)
    assert body["fallback_used"] is False
    assert body["cancel_count"] == 1


def test_give_up_of_a_vessel_plan_job_no_longer_current_only_supersedes_it():
    """Kế hoạch không còn `COMPUTING` với job này (đã hủy): `SUPERSEDED_JOB`, kế hoạch
    không đổi."""
    voyage = create_vessel_visit("SONGHAU", "2611W")
    plan = make_plan(voyage, [discharge_box(43, voyage)])
    job = expire_job(plan)
    VesselPlan.objects.filter(pk=plan.pk).update(status="CANCELLED")

    result = services.give_up_vessel_plan_job(job.pk, plan.pk)

    assert result is not None
    assert result.outcome is services.ApplyOutcome.SUPERSEDED_JOB
    job.refresh_from_db()
    assert job.apply_result["outcome"] == "SUPERSEDED_JOB"
    plan.refresh_from_db()
    assert plan.status == "CANCELLED"


# ---------------------------------------------------------------------------
# `_set_target`: gợi ý, phiên bản luật dự phòng, job hiện hành.
# ---------------------------------------------------------------------------


def applied_by_fallback(serial: int) -> tuple[services.WorkOrderView, JobState]:
    order, job = with_job(serial)
    expire(job)
    assert apply(order, job).outcome is services.ApplyOutcome.PLACED
    return view(order.id), job


def test_manual_retarget_drops_the_job_and_the_suggestion():
    order, job = applied_by_fallback(1)
    stored = WorkOrder.objects.get(pk=order.id)
    assert stored.applied_suggestion_id is not None
    assert (stored.fallback_version, stored.current_job_id) == (1, job.id)

    services.retarget_order(SYSTEM, order.id, "F6-2-1-1", order.version, REASON)

    stored.refresh_from_db()
    assert stored.target_source == "MANUAL"
    assert stored.applied_suggestion_id is None
    assert stored.fallback_version is None
    assert stored.current_job_id is None


def test_manual_retarget_to_the_same_slot_still_drops_the_job():
    order, _job = applied_by_fallback(1)

    services.retarget_order(SYSTEM, order.id, str(order.target), order.version, REASON)

    stored = WorkOrder.objects.get(pk=order.id)
    assert stored.target_source == "MANUAL"
    assert (stored.applied_suggestion_id, stored.fallback_version) == (None, None)
    assert stored.current_job_id is None


def _job_fields(order_id: int) -> dict[str, Any]:
    return dict(
        WorkOrder.objects.values(
            "applied_suggestion",
            "fallback_version",
            "current_job_id",
            "target_source",
        ).get(pk=order_id),
    )


def test_same_slot_same_source_keeps_the_job_fields():
    """Lời gọi đồng bộ claim (cùng ô, cùng nguồn, không gợi ý): kể cả nguồn
    `FALLBACK`, các trường gắn với job giữ nguyên; chuyển trạng thái qua cabin
    (`_apply_transition`) cũng vậy."""
    order, job = applied_by_fallback(1)
    before = _job_fields(order.id)
    assert before["current_job_id"] == job.id

    _set_with(order.id, str(order.target), TargetSource.FALLBACK)
    assert _job_fields(order.id) == before

    assert start(order).status is OrderStatus.IN_PROGRESS
    assert _job_fields(order.id) == before


def test_move_event_of_a_fallback_target_records_the_fallback_version():
    """Lệnh chuyển ô có ô đích từ luật dự phòng: sự kiện `MOVE` lúc hoàn thành ghi
    nguồn `FALLBACK` kèm phiên bản luật (AD-10)."""
    order = create(SYSTEM, placed(1, "F5-31-1-1"), None).order
    job = services.create_placement_job(order.id)
    expire(job)
    assert apply(order, job).source is FALLBACK

    complete(start(view(order.id)))

    event = OperationEvent.objects.filter(kind="MOVE").latest("pk")
    assert (event.order_id, event.suggestion_source, event.fallback_version) == (
        order.id,
        "FALLBACK",
        "1",
    )


def test_cancelling_drops_the_current_job():
    order, _job = applied_by_fallback(1)

    services.cancel_order(SYSTEM, order.id, order.version, REASON)

    stored = WorkOrder.objects.get(pk=order.id)
    assert stored.status == "CANCELLED"
    assert stored.current_job_id is None


def _set_with(
    order_id: int,
    slot: str,
    source: TargetSource,
    suggestion: Suggestion | None = None,
) -> None:
    def write() -> None:
        locked = services._lock_order(order_id, [S(slot)])  # noqa: SLF001
        services._set_target(locked, S(slot), source, suggestion)  # noqa: SLF001

    run(write)


def test_suggestion_of_another_container_is_refused():
    order, job = with_job(1)
    other, other_job = with_job(2)
    foreign = precompute(other, other_job)
    before = row(order)

    with pytest.raises(ValueError, match="không phải của lệnh"):
        _set_with(order.id, str(foreign.slot), TargetSource.FALLBACK, foreign)
    assert row(order) == before
    assert job.id != other_job.id


def test_suggestion_must_match_the_slot_and_the_source():
    order, job = with_job(1)
    own = precompute(order, job)
    before = row(order)

    with pytest.raises(ValueError, match="chỉ ô"):
        _set_with(order.id, "F6-9-1-1", TargetSource.FALLBACK, own)
    with pytest.raises(ValueError, match="nguồn FALLBACK"):
        _set_with(order.id, str(own.slot), TargetSource.SUGGESTION, own)
    assert row(order) == before


def test_fallback_source_needs_a_suggestion():
    order = planning_order(1)
    before = row(order)

    with pytest.raises(ValueError, match="FALLBACK"):
        _set_with(order.id, "F1-1-1-1", TargetSource.FALLBACK)
    assert row(order) == before


def test_suggestion_writes_the_applied_suggestion_and_its_version():
    order, job = with_job(1)
    own = precompute(order, job)

    _set_with(order.id, str(own.slot), TargetSource.FALLBACK, own)

    stored = WorkOrder.objects.get(pk=order.id)
    assert stored.applied_suggestion_id == own.id
    assert stored.fallback_version == 1
    assert stored.target_source == "FALLBACK"
    assert stored.current_job_id == job.id
