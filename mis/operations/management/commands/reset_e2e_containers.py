"""Xóa các container test e2e của D8 (số bắt đầu `EZIU`) khỏi CSDL local. Chỉ dùng ở
local.

Test e2e của import container (`frontend/e2e/import.spec.ts`, story 2.11 phần A) nhập
lượt `EXPECTED` mang mã chủ `EZI` vào CSDL dev thật mỗi lần chạy, mà API không có lệnh
xóa lượt. `scripts/check.sh e2e` gọi lệnh này trước và sau Playwright (kể cả khi test
fail), trước `reset_e2e_vessel_visits` vì Container trỏ tới chuyến bằng PROTECT.

Chỉ xóa lượt còn `EXPECTED` và chưa có OperationEvent nào (chưa từng vào bãi; nhật ký
vị trí không xóa được nên lượt đã có sự kiện giữ nguyên), không có SlotClaim; lượt bị
giữ lại được nêu số kèm lý do (gợi ý khi lệnh dọn chuyến sau đó gặp PROTECT). Alert của
lượt bị xóa theo (CASCADE). Lệnh dev ghi thẳng bằng ORM như dữ liệu seed, không qua
`containers.services` và không ghi nhật ký kiểm toán; bản ghi nhật ký cũ giữ nguyên.

Lệnh từ chối khi DEBUG=False (production, settings test) và khi đó không xóa gì.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction

from mis.audit.models import OperationEvent
from mis.containers.models import Container
from mis.yard.models import SlotClaim

# Tiền tố số container do test e2e của D8 tạo (mã chủ `EZI`, loại `U`; số lưu liền,
# chữ hoa). Khác `EZE` của `seed_e2e_containers`.
E2E_PREFIX = "EZIU"
EXPECTED = "EXPECTED"


class Command(BaseCommand):
    help = (
        f"Xóa các container số '{E2E_PREFIX}…' còn EXPECTED, chưa có OperationEvent "
        "(do test e2e import tạo). Chỉ chạy khi DEBUG=True."
    )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            msg = (
                "Lệnh reset_e2e_containers chỉ chạy khi DEBUG=True (môi trường local). "
                "Không xóa container nào."
            )
            raise CommandError(msg)

        with transaction.atomic():
            candidates = dict(
                Container.objects.select_for_update()
                .filter(number__startswith=E2E_PREFIX, stage=EXPECTED)
                .values_list("pk", "number"),
            )
            with_events = set(
                OperationEvent.objects.filter(
                    container_id__in=candidates,
                ).values_list("container_id", flat=True),
            )
            with_claims = set(
                SlotClaim.objects.filter(container_id__in=candidates).values_list(
                    "container_id",
                    flat=True,
                ),
            )
            kept = with_events | with_claims
            doomed = [pk for pk in candidates if pk not in kept]
            Container.objects.filter(pk__in=doomed).delete()
            numbers = sorted(candidates[pk] for pk in doomed)

        if kept:
            reasons = [
                f"{candidates[pk]} "
                f"({_kept_reason(pk in with_events, pk in with_claims)})"
                for pk in sorted(kept, key=candidates.__getitem__)
            ]
            self.stdout.write(
                self.style.WARNING(
                    f"Giữ lại {len(kept)} container e2e: {', '.join(reasons)}. Chuyến "
                    "mà các lượt này trỏ tới sẽ không xóa được (PROTECT).",
                ),
            )
        if not numbers:
            self.stdout.write(f"Không có container {E2E_PREFIX} … nào để xóa.")
            return
        self.stdout.write(
            self.style.SUCCESS(
                f"Đã xóa {len(numbers)} container e2e ({', '.join(numbers)}).",
            ),
        )


def _kept_reason(has_events: bool, has_claims: bool) -> str:  # noqa: FBT001
    """Lý do giữ lại một lượt, cho dòng báo của lệnh."""
    reasons = []
    if has_events:
        reasons.append("đã có OperationEvent")
    if has_claims:
        reasons.append("đang có SlotClaim")
    return ", ".join(reasons)
