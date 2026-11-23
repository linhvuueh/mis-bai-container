"""Xóa các chuyến tàu test e2e (tên tàu bắt đầu `E2E `) khỏi CSDL local. Chỉ dùng ở local.

API không có lệnh xóa chuyến (FR-01; hủy chuyến thuộc Epic 6), mà test e2e của D4 chạy trên
CSDL dev thật và thêm chuyến `E2E …` mỗi lần chạy. `scripts/check.sh e2e` gọi lệnh này trước
Playwright (cạnh `reset_e2e_equipment`) và sau Playwright (kể cả khi test fail), để CSDL dev
không giữ chuyến rác.

Chưa có bảng nào trỏ tới chuyến (lệnh, kế hoạch tàu thuộc Epic 6), nên xóa thẳng. Lệnh dev
ghi thẳng bằng ORM của `catalog` như dữ liệu seed, không qua `operations.services` và không
ghi nhật ký kiểm toán; bản ghi nhật ký cũ của các chuyến này giữ nguyên.

Lệnh từ chối khi DEBUG=False (production, settings test) và khi đó không xóa gì.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction

from mis.catalog.models import VesselVisit
from mis.catalog.rules.vessel_visit import visit_code

# Tiền tố tên tàu của chuyến do test e2e tạo (tên tàu lưu chữ hoa, khoảng trắng đã gộp, nên
# so đúng "E2E" kèm một dấu cách).
E2E_PREFIX = "E2E "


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

        with transaction.atomic():
            visits = VesselVisit.objects.filter(vessel_name__startswith=E2E_PREFIX)
            codes = sorted(
                visit_code(vessel_name, voyage_no)
                for vessel_name, voyage_no in visits.values_list(
                    "vessel_name",
                    "voyage_no",
                )
            )
            visits.delete()

        if not codes:
            self.stdout.write(f"Không có chuyến {E2E_PREFIX.strip()} … nào để xóa.")
            return
        self.stdout.write(
            self.style.SUCCESS(
                f"Đã xóa {len(codes)} chuyến e2e ({', '.join(codes)}).",
            ),
        )
