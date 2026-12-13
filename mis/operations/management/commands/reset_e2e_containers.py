"""Dọn các container test e2e của D8 khỏi CSDL local. Chỉ dùng ở local.

Test e2e của D8 (`frontend/e2e/import.spec.ts`) ghi vào CSDL dev thật mỗi lần chạy, mà
API không có lệnh xóa lượt hay nhấc container. `scripts/check.sh e2e` gọi lệnh này
trước và sau Playwright (kể cả khi test fail), trước `reset_e2e_vessel_visits` vì
Container trỏ tới chuyến bằng PROTECT.

1. Import container (story 2.11 phần A, số bắt đầu `EZIU`): xóa lượt còn `EXPECTED`,
   chưa có OperationEvent nào (chưa từng vào bãi; nhật ký vị trí không xóa được nên lượt
   đã có sự kiện giữ nguyên), không có SlotClaim (kể cả claim `RESERVED` của lệnh) và
   không có WorkOrder (PROTECT, story 4.2); lượt bị giữ lại được nêu số kèm lý
   do (gợi ý khi lệnh dọn chuyến sau đó gặp PROTECT). Alert của lượt bị xóa theo
   (CASCADE). Ghi thẳng bằng ORM như dữ liệu seed, không ghi nhật ký kiểm toán.
2. Import tồn bãi (story 2.11 phần B, số bắt đầu `EZYU`): lượt đang `IN_YARD` được nhấc
   khỏi bãi qua `yard.services.remove(exit_via=TRUCK, cause=CORRECTION)` (OperationEvent
   REMOVE, tác nhân SYSTEM; tier cao trước để không vi phạm HC-2), rồi chuyển
   `DEPARTED` qua cổng (`containers.services.set_stage`), nên vùng ô dành riêng cho
   test trống lại. Mỗi lượt một savepoint: lượt không nhấc được được nêu số kèm câu lỗi,
   các lượt khác vẫn được dọn. Lượt không bị xóa (OperationEvent không xóa được): mỗi
   lần chạy e2e để lại các lượt `DEPARTED` (test dùng sê-ri ngẫu nhiên) cùng sự kiện
   PLACE/REMOVE của chúng; chấp nhận được với CSDL dev.

Hai phần chạy độc lập: phần 2 lỗi bất ngờ thì phần 1 vẫn chạy, rồi lệnh mới báo lỗi.

Lệnh từ chối khi DEBUG=False (production, settings test) và khi đó không đổi gì.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction

from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import YardExit
from mis.common.actors import SYSTEM
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.containers import services as containers_services
from mis.containers.models import Container
from mis.containers.rules.visit import ExitVia
from mis.containers.rules.visit import Stage
from mis.operations.management.e2e import IMPORT_PREFIX
from mis.operations.management.e2e import INVENTORY_PREFIX
from mis.operations.models import WorkOrder
from mis.optimization.models import PlacementSuggestion
from mis.yard import services as yard_services
from mis.yard.models import SlotClaim

# Tiền tố số container do test e2e của D8 tạo (loại `U`; số lưu liền, chữ hoa): `EZI`
# cho import container, `EZY` cho import tồn bãi. Khác `EZE` của `seed_e2e_containers`.
E2E_PREFIX = IMPORT_PREFIX
E2E_YARD_PREFIX = INVENTORY_PREFIX
EXPECTED = "EXPECTED"


@dataclass(frozen=True, slots=True)
class YardCleanup:
    """Kết quả dọn bãi e2e: số đã nhấc (theo thứ tự nhấc), và số không nhấc được kèm
    câu lỗi."""

    lifted: list[str]
    failed: list[tuple[str, str]]


@entrypoint
def clear_e2e_yard() -> YardCleanup:
    """Nhấc mọi lượt `EZYU…` đang `IN_YARD` khỏi bãi rồi cho rời cảng qua cổng. Mỗi lượt
    một savepoint: lượt bị từ chối (`DomainError`, vd. HC-2 khi phía trên có container
    khác) giữ nguyên, các lượt khác vẫn được dọn."""
    ids = dict(
        Container.objects.filter(
            number__startswith=E2E_YARD_PREFIX,
            stage=Stage.IN_YARD.value,
        ).values_list("pk", "number"),
    )
    slots = yard_services.occupied_slots(ids)
    # Tier cao trước: nhấc container còn container phía trên là HC-2.
    order = sorted(
        slots,
        key=lambda pk: (-slots[pk].tier, slots[pk].block_code, slots[pk].bay),
    )
    lifted: list[str] = []
    failed: list[tuple[str, str]] = []
    for pk in order:
        try:
            with transaction.atomic():
                yard_services.remove(
                    SYSTEM,
                    container_id=pk,
                    exit_via=YardExit.TRUCK,
                    cause=EventCause.CORRECTION,
                )
                containers_services.set_stage(
                    pk,
                    Stage.DEPARTED,
                    exit_via=ExitVia.GATE,
                )
        except DomainError as error:
            failed.append((ids[pk], error.message))
            continue
        lifted.append(ids[pk])
    return YardCleanup(lifted=lifted, failed=failed)


class Command(BaseCommand):
    help = (
        f"Xóa các container số '{E2E_PREFIX}…' còn EXPECTED, chưa có OperationEvent; "
        f"nhấc khỏi bãi các container '{E2E_YARD_PREFIX}…' (do test e2e import tạo). "
        "Chỉ chạy khi DEBUG=True."
    )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            msg = (
                "Lệnh reset_e2e_containers chỉ chạy khi DEBUG=True (môi trường local). "
                "Không xóa container nào."
            )
            raise CommandError(msg)

        # Hai phần chạy độc lập: dọn bãi lỗi vẫn xóa lượt EZIU (lệnh dọn chuyến chạy
        # ngay sau cần điều đó, vì PROTECT), rồi mới báo lỗi.
        yard_error: Exception | None = None
        try:
            self._clear_yard()
        except Exception as error:  # noqa: BLE001 (báo sau khi đã chạy phần xóa)
            yard_error = error
        self._delete_expected()
        if yard_error is not None:
            msg = (
                f"Không dọn được container {E2E_YARD_PREFIX} … trong bãi: {yard_error}"
            )
            raise CommandError(msg) from yard_error

    def _clear_yard(self) -> None:
        cleanup = clear_e2e_yard()
        if cleanup.failed:
            reasons = [f"{number} ({message})" for number, message in cleanup.failed]
            self.stdout.write(
                self.style.WARNING(
                    f"Không nhấc được {len(cleanup.failed)} container e2e khỏi bãi: "
                    f"{', '.join(reasons)}.",
                ),
            )
        if cleanup.lifted:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Đã nhấc {len(cleanup.lifted)} container e2e khỏi bãi "
                    f"({', '.join(sorted(cleanup.lifted))}).",
                ),
            )
        elif not cleanup.failed:
            self.stdout.write(f"Không có container {E2E_YARD_PREFIX} … nào trong bãi.")

    def _delete_expected(self) -> None:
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
            # WorkOrder trỏ tới Container bằng PROTECT (story 4.2): lượt có lệnh, kể cả
            # lệnh đã kết thúc, giữ lại.
            with_orders = set(
                WorkOrder.objects.filter(container_id__in=candidates).values_list(
                    "container_id",
                    flat=True,
                ),
            )
            kept = with_events | with_claims | with_orders
            doomed = [pk for pk in candidates if pk not in kept]
            # Gợi ý vị trí trỏ tới Container bằng PROTECT (story 5.2): lượt bị xóa không có lệnh,
            # nên không lệnh nào dùng gợi ý của nó; xóa gợi ý trước.
            PlacementSuggestion.objects.filter(container_id__in=doomed).delete()
            Container.objects.filter(pk__in=doomed).delete()
            numbers = sorted(candidates[pk] for pk in doomed)

        if kept:
            reasons = [
                f"{candidates[pk]} "
                "("
                + _kept_reason(pk in with_events, pk in with_claims, pk in with_orders)
                + ")"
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


def _kept_reason(has_events: bool, has_claims: bool, has_orders: bool) -> str:  # noqa: FBT001
    """Lý do giữ lại một lượt, cho dòng báo của lệnh."""
    reasons = []
    if has_events:
        reasons.append("đã có OperationEvent")
    if has_claims:
        reasons.append("đang có SlotClaim")
    if has_orders:
        reasons.append("đã có lệnh tác nghiệp")
    return ", ".join(reasons)
