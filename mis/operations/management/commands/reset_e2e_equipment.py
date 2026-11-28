"""Xóa các thiết bị test e2e (mã bắt đầu `E2E-`) khỏi CSDL local. Chỉ dùng ở local.

API không có lệnh xóa thiết bị (FR-03), mà test e2e của D10 chạy trên CSDL dev thật và
thêm thiết bị `E2E-…` mỗi lần chạy. `scripts/check.sh e2e` gọi lệnh này trước Playwright
(cạnh `reset_e2e_accounts`) và sau Playwright (kể cả khi test fail), để CSDL dev không
giữ thiết bị rác.

Trong một transaction: bỏ gán các block thiết bị đó đang phụ trách (`Block.rtg` là
PROTECT; `rtg_version` của block tăng như mọi lần đổi RTG phụ trách), gỡ thiết bị khỏi
lệnh tác nghiệp đang giao cho nó (`WorkOrder.rtg` là PROTECT, story 4.3: `rtg = NULL`,
`rtg_pinned = False`, lệnh giữ nguyên), rồi xóa thiết bị.
Lệnh dev ghi thẳng bằng ORM của `catalog` như dữ liệu seed, không qua
`operations.services` và không ghi nhật ký kiểm toán; bản ghi nhật ký cũ của các thiết
bị này giữ nguyên.

Lệnh từ chối khi DEBUG=False (production, settings test) và khi đó không xóa gì.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.db.models import F

from mis.catalog.models import Block
from mis.catalog.models import Equipment
from mis.operations.models import WorkOrder

# Tiền tố mã của thiết bị do test e2e tạo (mã lưu chữ hoa, nên so đúng chữ hoa).
E2E_PREFIX = "E2E-"


class Command(BaseCommand):
    help = (
        f"Xóa các thiết bị có mã bắt đầu {E2E_PREFIX} (do test e2e tạo), bỏ gán block "
        "của chúng trước. Chỉ chạy khi DEBUG=True."
    )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            msg = (
                "Lệnh reset_e2e_equipment chỉ chạy khi DEBUG=True (môi trường local). "
                "Không xóa thiết bị nào."
            )
            raise CommandError(msg)

        with transaction.atomic():
            # Khóa dòng Equipment trước, rồi mới ghi Block (thứ tự khóa AD-28).
            rows = list(
                Equipment.objects.select_for_update()
                .filter(code__startswith=E2E_PREFIX)
                .order_by("pk")
                .values_list("pk", "code"),
            )
            ids = [pk for pk, _ in rows]
            codes = sorted(code for _, code in rows)
            unassigned = Block.objects.filter(rtg_id__in=ids).update(
                rtg=None,
                rtg_version=F("rtg_version") + 1,
            )
            # `WorkOrder.rtg` là PROTECT (story 4.3): lệnh được giao cho thiết bị e2e
            # mất RTG và bỏ gán tay (như khi không có RTG phụ trách block), không xóa
            # lệnh.
            released = WorkOrder.objects.filter(rtg_id__in=ids).update(
                rtg=None,
                rtg_pinned=False,
            )
            Equipment.objects.filter(pk__in=ids).delete()

        if not codes:
            self.stdout.write(f"Không có thiết bị {E2E_PREFIX}… nào để xóa.")
            return
        message = (
            f"Đã xóa {len(codes)} thiết bị e2e ({', '.join(codes)}), bỏ gán "
            f"{unassigned} block"
        )
        if released:
            message += f", gỡ RTG khỏi {released} lệnh tác nghiệp"
        self.stdout.write(self.style.SUCCESS(f"{message}."))
