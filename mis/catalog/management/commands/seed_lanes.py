"""Tạo các làn cổng chuẩn còn thiếu (story 5.1 phần A).

v1 không có API sửa làn. CSDL mới có làn qua `seed_demo` (phần
`catalog.seed.DEMO_LANES`); CSDL đã có dữ liệu từ trước (CSDL dev, CSDL e2e và CI không
chạy `seed_demo`) thì tạo làn bằng lệnh này. `scripts/check.sh e2e` gọi lệnh này trước
Playwright, cạnh `seed_e2e_containers`.

Chạy lại được: làn đã có (theo mã) thì bỏ qua, không sửa, không xóa; chỉ tạo làn còn
thiếu trong 8 làn `IN-1`…`IN-4`, `OUT-1`…`OUT-4`, mỗi làn mới một nhật ký `LANE_CREATE`
(tác nhân SYSTEM), rồi in số làn vừa tạo. Làn là dữ liệu nền cần có ở mọi môi trường,
nên lệnh không đòi DEBUG=True.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from mis.catalog import services
from mis.common.actors import SYSTEM
from mis.common.errors import DomainError


class Command(BaseCommand):
    help = (
        "Tạo các làn cổng còn thiếu trong 8 làn IN-1…IN-4, OUT-1…OUT-4; làn đã có thì "
        "bỏ qua. Chạy lại được."
    )

    def handle(self, *args, **options):
        try:
            created = services.ensure_standard_lanes(SYSTEM)
        except DomainError as error:
            msg = f"Không tạo được làn cổng: {error.message} Không ghi gì."
            raise CommandError(msg) from error

        if not created:
            self.stdout.write("Đã có đủ làn cổng, đã tạo 0 làn mới.")
            return
        self.stdout.write(
            self.style.SUCCESS(
                f"Đã tạo {len(created)} làn cổng mới: {', '.join(created)}.",
            ),
        )
