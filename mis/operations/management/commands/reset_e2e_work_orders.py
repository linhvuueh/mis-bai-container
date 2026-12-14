"""Xóa các lệnh tác nghiệp của container e2e khỏi CSDL local. Chỉ dùng ở local.

Test e2e (story 4.3 phần B trở đi) tạo lệnh dời container thật trên CSDL dev, mà API
không có lệnh xóa lệnh. WorkOrder trỏ tới Container và Equipment bằng PROTECT, giữ
claim `RESERVED` ở ô đích và đánh dấu `leaving_order_id` trên claim nguồn (hai cột số
trơn, không phải khóa ngoại), nên còn lệnh thì các lệnh dọn e2e khác vướng hoặc để lại
claim mồ côi. `scripts/check.sh e2e` gọi lệnh này đầu bước E2E 1/3, trước các lệnh dọn
khác.

Lệnh e2e là lệnh (mọi trạng thái) của lượt container có số bắt đầu bằng một tiền tố e2e
(`mis.operations.management.e2e.CONTAINER_PREFIXES`, dùng chung với các lệnh đặt và dọn
e2e). Trong một transaction:
1. khóa dòng các lệnh e2e (id tăng), rồi hủy từng lệnh còn hoạt động qua
   `services.cancel_order_core` (tác nhân SYSTEM, lý do `CANCEL_REASON`, `cleanup=True`:
   lệnh cổng của xe đã vào cổng cũng hủy được, retro Epic 5 A2): lõi nhả claim
   `RESERVED`, gỡ đánh dấu lấy đi, tạm dừng `HC_2` lệnh khác đang tựa lên ô giữ chỗ và
   gỡ các mục `CASCADE` lan từ lệnh e2e, như mọi lần hủy (có nhật ký
   `WORK_ORDER_CANCEL`). Lõi cũng hủy các lệnh `RESHUFFLE` chưa bắt đầu đang phục vụ
   lệnh e2e (`_cancel_serving_chain`, retro Epic 5 A5), mỗi lệnh một nhật ký
   `WORK_ORDER_CANCEL` riêng; lệnh đảo của container không phải e2e chỉ bị hủy, không
   bị xóa ở bước 3;
2. xóa `OrderDependency` còn chạm các lệnh đó, dòng danh sách dỡ/xếp (`VesselListItem`,
   story 6.1) của chúng, và gỡ `serves` của lệnh trỏ tới chúng (các khóa ngoại PROTECT;
   kế hoạch tàu giữ nguyên, `reset_e2e_vessel_visits` xóa kế hoạch của chuyến e2e);
3. xóa lệnh (ghi thẳng ORM của `operations`; nhật ký cũ của các lệnh giữ nguyên).
Không ghi OperationEvent (container không dời).

Lệnh từ chối khi DEBUG=False (production, settings test) và khi đó không xóa gì.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db.models import Q

from mis.common.actors import SYSTEM
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.operations import services
from mis.operations.management.e2e import CONTAINER_PREFIXES
from mis.operations.models import OrderDependency
from mis.operations.models import VesselListItem
from mis.operations.models import WorkOrder
from mis.operations.rules import work_order as order_rules

# Lý do ghi vào nhật ký khi hủy lệnh e2e còn hoạt động.
CANCEL_REASON = "Dọn dữ liệu e2e"


def _e2e_containers() -> Q:
    condition = Q()
    for prefix in CONTAINER_PREFIXES:
        condition |= Q(container__number__startswith=prefix)
    return condition


@entrypoint
def clear_e2e_work_orders() -> list[str]:
    """Hủy rồi xóa mọi lệnh của lượt container e2e; trả mã các lệnh đã xóa, sắp tăng."""
    return delete_orders_core(_e2e_containers())


def delete_orders_core(condition: Q) -> list[str]:
    """Bước 1-3 của docstring module cho các lệnh khớp `condition` (mọi trạng thái;
    hàm lõi, bên gọi mở transaction; `reset_e2e_gate_transactions` dùng cho lệnh cổng
    của lượt xe e2e, sau khi đã khóa và xóa lượt). Trả mã các lệnh đã xóa, sắp tăng."""
    require_transaction()
    rows = list(
        WorkOrder.objects.select_for_update(of=("self",))
        .filter(condition)
        .order_by("pk")
        .values_list("pk", "code"),
    )
    if not rows:
        return []
    ids = [pk for pk, _ in rows]
    active = [status.value for status in order_rules.ACTIVE]
    for pk in ids:
        # Đọc lại: hủy lệnh trước có thể đã tạm dừng lệnh này (`version` tăng).
        current = (
            WorkOrder.objects.filter(pk=pk, status__in=active)
            .values_list("version", flat=True)
            .first()
        )
        if current is not None:
            # `cleanup`: lệnh cổng của xe đã vào cổng cũng hủy được (retro Epic 5 A2).
            services.cancel_order_core(
                SYSTEM,
                pk,
                current,
                CANCEL_REASON,
                cleanup=True,
            )
    OrderDependency.objects.filter(
        Q(order_id__in=ids) | Q(depends_on_id__in=ids),
    ).delete()
    VesselListItem.objects.filter(work_order_id__in=ids).delete()
    WorkOrder.objects.filter(serves_id__in=ids).update(serves=None)
    WorkOrder.objects.filter(pk__in=ids).delete()
    return sorted(code for _, code in rows)


class Command(BaseCommand):
    help = (
        "Xóa lệnh tác nghiệp của container e2e (số bắt đầu "
        f"{', '.join(CONTAINER_PREFIXES)}): hủy lệnh còn hoạt động (nhả claim giữ chỗ, "
        "gỡ đánh dấu lấy đi), gỡ cạnh phụ thuộc rồi xóa lệnh. Chỉ chạy khi DEBUG=True."
    )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            msg = (
                "Lệnh reset_e2e_work_orders chỉ chạy khi DEBUG=True (môi trường "
                "local). Không xóa lệnh nào."
            )
            raise CommandError(msg)

        codes = clear_e2e_work_orders()
        if not codes:
            self.stdout.write("Không có lệnh tác nghiệp e2e nào để xóa.")
            return
        self.stdout.write(
            self.style.SUCCESS(
                f"Đã xóa {len(codes)} lệnh tác nghiệp e2e ({', '.join(codes)}).",
            ),
        )
