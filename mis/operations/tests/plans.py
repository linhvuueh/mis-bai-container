"""Hàm trợ giúp dựng kế hoạch tàu cho test story 6.2 (áp dụng job `VESSEL_BATCH`, API
D3, mục "Kế hoạch chờ duyệt" của D1).

Kế hoạch dựng qua đúng các hàm lõi mà handler import danh sách dỡ/xếp gọi
(`lock_import_plan_core`, `create_plan_order_core`, `finish_import_plan_core`), không
qua file và worker: lệnh dỡ ở `PLANNING` kèm job `VESSEL_BATCH` hiện hành, lệnh xếp ở
`PENDING_APPROVAL`.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any

from django.db.models.functions import Now

from mis.common.actors import SYSTEM
from mis.common.entrypoint import entrypoint
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.operations import services
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules.vessel_plan import ListKind
from mis.optimization import services as optimization_services
from mis.optimization.models import OptimizationJob
from mis.optimization.rules.job import SuggestionSource

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mis.catalog.models import VesselVisit
    from mis.common.rules.slot import Slot
    from mis.containers.models import Container

REASON = "Import danh sách dỡ từ file ds.xlsx (lần import #1)"
_next_import = iter(range(900_001, 999_999))


def discharge_box(serial: int, voyage: VesselVisit, **values: Any) -> Container:
    """Một lượt hàng nhập GP `EXPECTED` của chuyến `voyage` (dòng của danh sách dỡ)."""
    return create_container(
        container_number(serial, "MSC"),
        **{"direction": "IMPORT", "vgm_kg": 20_000, "vessel_visit": voyage, **values},
    )


@entrypoint
def make_plan(
    voyage: VesselVisit,
    discharge: Sequence[Container],
    load: Sequence[Container] = (),
) -> VesselPlan:
    """Kế hoạch của một lần import: lệnh dỡ cho `discharge`, lệnh xếp cho `load`, theo
    thứ tự truyền vào (thứ tự file), rồi hook kết thúc (job `VESSEL_BATCH` khi có lệnh
    dỡ)."""
    import_id = next(_next_import)
    plan = services.lock_import_plan_core(
        SYSTEM,
        import_id=import_id,
        vessel_visit_id=voyage.pk,
    )
    for kind, boxes in ((ListKind.DISCHARGE, discharge), (ListKind.LOAD, load)):
        for box in boxes:
            services.create_plan_order_core(
                SYSTEM,
                plan,
                kind,
                box.pk,
                import_id=import_id,
                reason=REASON,
            )
    services.finish_import_plan_core(SYSTEM, import_id=import_id, reason=REASON)
    return VesselPlan.objects.get(pk=plan.id)


def plan_job(plan: VesselPlan) -> OptimizationJob:
    plan.refresh_from_db()
    assert plan.current_job_id is not None
    return OptimizationJob.objects.get(pk=plan.current_job_id)


def expire_job(plan: VesselPlan) -> OptimizationJob:
    """Job hiện hành của kế hoạch quá hạn (giờ CSDL) rồi bị đánh dấu `EXPIRED`."""
    job = plan_job(plan)
    OptimizationJob.objects.filter(pk=job.pk).update(
        deadline_at=Now() - timedelta(seconds=1),
    )
    optimization_services.expire_overdue_jobs()
    job.refresh_from_db()
    assert job.status == "EXPIRED"
    return job


def fail_job(plan: VesselPlan) -> OptimizationJob:
    job = plan_job(plan)
    token = optimization_services.claim_job(job.pk).claim_token
    assert token is not None
    optimization_services.fail_job_by_id(job.pk, token)
    job.refresh_from_db()
    return job


def succeed_job(
    plan: VesselPlan,
    mip: dict[int, Slot] | None = None,
) -> OptimizationJob:
    """Bộ tối ưu nhận job, ghi gợi ý MIP (id lượt → ô), rồi nộp đúng hạn."""
    job = plan_job(plan)
    token = optimization_services.claim_job(job.pk).claim_token
    assert token is not None
    for container_id, slot in (mip or {}).items():
        optimization_services.record_suggestion(
            container_id,
            slot,
            SuggestionSource.MIP,
            job_id=job.pk,
        )
    optimization_services.submit_result_by_id(job.pk, token)
    job.refresh_from_db()
    return job


def apply_plan(
    plan: VesselPlan,
    job: OptimizationJob,
) -> services.PlanApplication | None:
    return services.apply_vessel_plan_job(job.pk, plan.pk)


def plan_orders(plan: VesselPlan) -> list[WorkOrder]:
    """Mọi lệnh của kế hoạch theo thứ tự kế hoạch (dòng danh sách)."""
    return list(
        WorkOrder.objects.filter(vessel_plan=plan).order_by(
            "vessel_list_item__id",
            "pk",
        ),
    )
