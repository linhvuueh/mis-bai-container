"""Xóa các chuyến tàu test e2e (tên tàu bắt đầu `E2E `) khỏi CSDL local. Chỉ dùng ở local.

API không có lệnh xóa chuyến (FR-01; hủy chuyến thuộc Epic 6), mà test e2e của D4 chạy trên
CSDL dev thật và thêm chuyến `E2E …` mỗi lần chạy. `scripts/check.sh e2e` gọi lệnh này trước
Playwright (cạnh `reset_e2e_equipment`) và sau Playwright (kể cả khi test fail), để CSDL dev
không giữ chuyến rác.

Kế hoạch tàu (story 6.1) trỏ tới chuyến bằng PROTECT: trong một transaction, trước
khi xóa chuyến, lệnh hủy rồi xóa các lệnh của kế hoạch thuộc chuyến e2e (cùng cách
với `reset_e2e_work_orders`: hủy qua `cancel_order_core`, có nhật ký
`WORK_ORDER_CANCEL`; xóa kèm dòng danh sách dỡ/xếp của lệnh), xóa dòng danh sách còn
lại của chuyến, xóa job tối ưu của kế hoạch (`OptimizationJob` chủ thể
`VESSEL_PLAN`, id trơn), rồi xóa kế hoạch. Container cũng trỏ tới chuyến bằng
PROTECT, mà lượt do import danh sách dỡ/xếp tạo được `reset_e2e_containers` giữ lại
khi còn lệnh: sau khi xóa lệnh, cùng transaction, lệnh xóa lượt của chuyến còn
`EXPECTED`, chưa có OperationEvent, SlotClaim, WorkOrder hay PlacementSuggestion
(PROTECT), và gỡ chuyến (`vessel_visit = NULL`) khỏi mọi lượt khác còn trỏ tới
chuyến (dữ liệu dev). Chuyến ghi thẳng bằng ORM của `catalog` như dữ liệu seed,
không qua `operations.services` và không ghi nhật ký kiểm toán; bản ghi nhật ký cũ
của các chuyến này giữ nguyên.

Lệnh từ chối khi DEBUG=False (production, settings test) và khi đó không xóa gì.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db.models import Q

from mis.audit.models import OperationEvent
from mis.catalog.models import VesselVisit
from mis.catalog.rules.vessel_visit import visit_code
from mis.common.entrypoint import entrypoint
from mis.containers.models import Container
from mis.operations.management.commands.reset_e2e_work_orders import delete_orders_core
from mis.operations.models import VesselListItem
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules.job import SubjectKind
from mis.yard.models import SlotClaim

# Tiền tố tên tàu của chuyến do test e2e tạo (tên tàu lưu chữ hoa, khoảng trắng đã gộp, nên
# so đúng "E2E" kèm một dấu cách).
E2E_PREFIX = "E2E "
EXPECTED = "EXPECTED"


@entrypoint
def clear_e2e_vessel_visits() -> list[str]:
    """Xóa kế hoạch tàu (kèm lệnh, dòng danh sách và job), gỡ container khỏi chuyến,
    rồi xóa các chuyến e2e; trả mã các chuyến đã xóa, sắp tăng."""
    visits = VesselVisit.objects.filter(vessel_name__startswith=E2E_PREFIX)
    ids = list(visits.values_list("pk", flat=True))
    if ids:
        delete_orders_core(Q(vessel_plan__vessel_visit_id__in=ids))
        VesselListItem.objects.filter(vessel_visit_id__in=ids).delete()
        plans = VesselPlan.objects.filter(vessel_visit_id__in=ids)
        jobs = OptimizationJob.objects.filter(
            subject_kind=SubjectKind.VESSEL_PLAN.value,
            subject_id__in=list(plans.values_list("pk", flat=True)),
        )
        # Gợi ý của job trỏ tới job bằng PROTECT; lệnh dùng gợi ý đã xóa ở trên.
        PlacementSuggestion.objects.filter(job__in=jobs).delete()
        jobs.delete()
        plans.delete()
        _release_containers(ids)
    codes = sorted(
        visit_code(vessel_name, voyage_no)
        for vessel_name, voyage_no in visits.values_list("vessel_name", "voyage_no")
    )
    visits.delete()
    return codes


def _release_containers(visit_ids: list[int]) -> None:
    """Xóa lượt của các chuyến còn `EXPECTED` mà không còn bản ghi nào trỏ tới
    (PROTECT), rồi gỡ chuyến khỏi các lượt còn lại."""
    boxes = Container.objects.select_for_update().filter(
        vessel_visit_id__in=visit_ids,
    )
    ids = list(boxes.order_by("pk").values_list("pk", flat=True))
    if not ids:
        return
    kept = (
        set(
            OperationEvent.objects.filter(container_id__in=ids).values_list(
                "container_id",
                flat=True,
            ),
        )
        | set(
            SlotClaim.objects.filter(container_id__in=ids).values_list(
                "container_id",
                flat=True,
            ),
        )
        | set(
            WorkOrder.objects.filter(container_id__in=ids).values_list(
                "container_id",
                flat=True,
            ),
        )
        | set(
            PlacementSuggestion.objects.filter(container_id__in=ids).values_list(
                "container_id",
                flat=True,
            ),
        )
    )
    Container.objects.filter(pk__in=ids, stage=EXPECTED).exclude(pk__in=kept).delete()
    Container.objects.filter(vessel_visit_id__in=visit_ids).update(vessel_visit=None)


class Command(BaseCommand):
    help = (
        f"Xóa các chuyến có tên tàu bắt đầu '{E2E_PREFIX}' (do test e2e tạo). Chỉ chạy "
        "khi DEBUG=True."
    )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            msg = (
                "Lệnh reset_e2e_vessel_visits chỉ chạy khi DEBUG=True (môi trường local). "
                "Không xóa chuyến nào."
            )
            raise CommandError(msg)

        codes = clear_e2e_vessel_visits()

        if not codes:
            self.stdout.write(f"Không có chuyến {E2E_PREFIX.strip()} … nào để xóa.")
            return
        self.stdout.write(
            self.style.SUCCESS(
                f"Đã xóa {len(codes)} chuyến e2e ({', '.join(codes)}).",
            ),
        )
