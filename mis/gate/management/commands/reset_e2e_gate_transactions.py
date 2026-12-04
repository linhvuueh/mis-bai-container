"""Xóa các giao dịch cổng do test e2e tạo khỏi CSDL local. Chỉ dùng ở local.

Test e2e của K1/K2 (`frontend/e2e/giao-dich.spec.ts`) đăng nhập `e2e-khach-hang` và
đăng ký giao dịch thật, mà API không có lệnh xóa giao dịch. GateTransaction trỏ tới
doanh nghiệp, người đăng ký và lượt container bằng PROTECT, nên còn giao dịch thì các
lệnh dọn e2e khác vướng: `reset_e2e_accounts` (xóa và tạo lại tài khoản, doanh nghiệp
e2e), `reset_e2e_created_accounts`, `reset_e2e_containers`. `scripts/check.sh e2e` gọi
lệnh này đầu tiên (trước `reset_e2e_accounts`) và ở bước dọn sau Playwright (trước
`reset_e2e_containers`, kể cả khi test fail).

1. Giao dịch e2e là giao dịch của doanh nghiệp e2e (mã số thuế bắt đầu `9999999999-`,
   do `identity.services.recreate_accounts` đặt) hoặc do một tài khoản e2e cố định
   (`reset_e2e_accounts.E2E_ACCOUNTS`, vd. GATE `e2e-vao-thang`) duyệt hay từ chối:
   `decided_by` là PROTECT, nên giao dịch (kể cả của Milu) mà e2e đã quyết sẽ chặn
   `reset_e2e_accounts` xóa tài khoản. Với lượt xe (TruckVisit) của các giao dịch đó:
   xóa ảnh gate (story 5.3; GatePhoto trỏ tới lượt và người tải lên bằng PROTECT; file
   trong kho riêng xóa sau commit), lần thử ở làn (LaneAttempt, story 5.4) và cảnh
   báo MIS mở ở làn cho các lượt đó (Alert có `data.source = "LANE"` và
   `data.truck_visit` là mã lượt, story 5.5; cả đã gỡ: `resolved_by` PROTECT tới GATE
   e2e, và lượt container có thể được giữ lại ở bước 2); xóa
   TruckVisit (story 3.2; trỏ tới giao dịch bằng PROTECT); rồi dọn lệnh cổng của các
   lượt đó ở mọi trạng thái (`PLANNING`, `RELEASED`, `IN_PROGRESS`, `DONE`, `CANCELLED`)
   đúng như `reset_e2e_work_orders` (`delete_orders_core`: khóa dòng lệnh, đọc lại
   `version` trong khóa, hủy lệnh còn hoạt động qua `cancel_order_core` với tác nhân
   SYSTEM và lý do "Dọn dữ liệu e2e", có nhật ký `WORK_ORDER_CANCEL`, nhả claim
   `RESERVED`; gỡ cạnh phụ thuộc; xóa lệnh); cuối cùng xóa chính các giao dịch.
2. Xóa lượt container mà các giao dịch đó tạo ra (`visit_created`) nếu lượt còn
   `EXPECTED` hoặc đã `VOID` (giao dịch bị GATE từ chối, story 3.2), chưa có
   OperationEvent (chưa từng vào bãi; nhật ký vị trí không xóa được), không có
   SlotClaim, không có WorkOrder (PROTECT, story 4.3) và không còn giao dịch nào khác
   (của doanh nghiệp không phải e2e). Lượt bị giữ lại được nêu số kèm lý do. Alert của
   lượt bị xóa theo (CASCADE).

Ghi thẳng bằng ORM như các lệnh dọn e2e khác, không ghi nhật ký kiểm toán (trừ lần hủy
lệnh cổng qua `operations`); nhật ký cũ giữ nguyên. Chạy trong một lời gọi `@entrypoint`
(cần cho lần hủy lệnh). `gate` không được import `yard` (import-linter, AD-4), nên bảng
SlotClaim đọc qua `apps.get_model` (chỉ lệnh dev này cần); bảng WorkOrder cũng đọc
cùng cách.

Lệnh từ chối khi DEBUG=False (production, settings test) và khi đó không xóa gì.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from django.apps import apps
from django.conf import settings
from django.core.files.storage import storages
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.db.models import Q

from mis.audit.models import OperationEvent
from mis.common.entrypoint import entrypoint
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.gate.models import GatePhoto
from mis.gate.models import GateTransaction
from mis.gate.models import LaneAttempt
from mis.gate.models import TruckVisit
from mis.gate.rules.gate_in import LANE_ALERT_SOURCE
from mis.identity.management.commands.reset_e2e_accounts import E2E_ACCOUNTS
from mis.operations.management.commands.reset_e2e_work_orders import delete_orders_core

logger = logging.getLogger(__name__)

# Mã số thuế của doanh nghiệp giả lập do `reset_e2e_accounts` tạo (`9999999999-NNN`).
E2E_TAX_CODE_PREFIX = "9999999999-"
# Tài khoản e2e cố định (so đúng tên, không theo tiền tố).
E2E_USERNAMES = frozenset(account.username for account in E2E_ACCOUNTS)
# Giai đoạn của lượt do giao dịch e2e tạo mà lệnh được xóa: chưa vào bãi, hoặc đã hủy
# khi giao dịch bị từ chối.
REMOVABLE_STAGES = frozenset({"EXPECTED", "VOID"})
# Kho file riêng của ảnh gate (`gate.services.PRIVATE_STORAGE`).
PRIVATE_STORAGE = "private"


@dataclass(frozen=True, slots=True)
class Cleared:
    """Kết quả dọn: số giao dịch đã xóa, lượt container đã xóa (id), lượt giữ lại kèm
    lý do, số container theo id."""

    deleted: int
    doomed: list[int]
    kept: dict[int, list[str]]
    numbers: dict[int, str]


def _remove_file_on_commit(storage_name: str) -> None:
    def remove() -> None:
        try:
            storages[PRIVATE_STORAGE].delete(storage_name)
        except OSError:
            logger.exception("Không xóa được file ảnh gate %s.", storage_name)

    transaction.on_commit(remove)


def _clear_truck_visits(transaction_ids: list[int], container_ids: set[int]) -> None:
    """Ảnh gate, lần thử ở làn, lượt xe của các giao dịch, rồi lệnh cổng của các lượt
    và mọi lệnh cổng (`origin = GATE`) cũ của container của các giao dịch (vd. lệnh đã
    hủy vì không còn ô trước một lần xác nhận lại) (đã khóa dòng giao dịch; khóa lượt
    rồi lệnh, đúng thứ tự khóa toàn cục). Xóa lượt
    trước lệnh: lượt `GATE_IN_PENDING` phải còn `gate_order` (CheckConstraint), nên
    không để SET_NULL của khóa ngoại chạm vào nó."""
    visits = list(
        TruckVisit.objects.select_for_update()
        .filter(transaction_id__in=transaction_ids)
        .order_by("pk")
        .values_list("pk", "gate_order_id", "code"),
    )
    visit_ids = [pk for pk, _, _ in visits]
    photos = GatePhoto.objects.filter(truck_visit_id__in=visit_ids)
    names = list(photos.values_list("storage_name", flat=True))
    photos.delete()
    for name in names:
        _remove_file_on_commit(name)
    LaneAttempt.objects.filter(truck_visit_id__in=visit_ids).delete()
    Alert.objects.filter(
        container_id__in=container_ids,
        data__source=LANE_ALERT_SOURCE,
        data__truck_visit__in=[code for _, _, code in visits],
    ).delete()
    TruckVisit.objects.filter(pk__in=visit_ids).delete()
    order_ids = sorted({order for _, order, _ in visits if order is not None})
    if order_ids or container_ids:
        delete_orders_core(
            Q(pk__in=order_ids) | Q(origin="GATE", container_id__in=container_ids),
        )


@entrypoint
def clear_e2e_gate_transactions() -> Cleared:
    """Bước 1-2 của docstring module trong một transaction."""
    rows = list(
        GateTransaction.objects.select_for_update(of=("self",))
        .filter(
            Q(company__tax_code__startswith=E2E_TAX_CODE_PREFIX)
            | Q(decided_by__username__in=E2E_USERNAMES),
        )
        .values_list("pk", "container_id", "visit_created"),
    )
    ids = [pk for pk, _, _ in rows]
    _clear_truck_visits(ids, {container_id for _, container_id, _ in rows})
    GateTransaction.objects.filter(pk__in=ids).delete()
    created = {container_id for _, container_id, made in rows if made}
    visits = dict(
        Container.objects.select_for_update()
        .filter(pk__in=created)
        .values_list("pk", "stage"),
    )
    numbers = dict(
        Container.objects.filter(pk__in=visits).values_list("pk", "number"),
    )
    kept = _kept_reasons(visits)
    doomed = [pk for pk in visits if pk not in kept]
    Container.objects.filter(pk__in=doomed).delete()
    return Cleared(deleted=len(rows), doomed=doomed, kept=kept, numbers=numbers)


class Command(BaseCommand):
    help = (
        "Xóa giao dịch cổng của doanh nghiệp e2e (mã số thuế bắt đầu "
        f"'{E2E_TAX_CODE_PREFIX}') hoặc do tài khoản e2e duyệt/từ chối, lượt xe của "
        "chúng và lượt EXPECTED hoặc VOID do các giao dịch đó tạo. Chỉ chạy khi "
        "DEBUG=True."
    )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            msg = (
                "Lệnh reset_e2e_gate_transactions chỉ chạy khi DEBUG=True (môi trường "
                "local). Không xóa giao dịch nào."
            )
            raise CommandError(msg)

        cleared = clear_e2e_gate_transactions()
        numbers = cleared.numbers
        self._report(
            cleared.deleted,
            sorted(numbers[pk] for pk in cleared.doomed),
            cleared.kept,
            numbers,
        )

    def _report(
        self,
        deleted: int,
        removed: list[str],
        kept: dict[int, list[str]],
        numbers: dict[int, str],
    ) -> None:
        if kept:
            reasons = [
                f"{numbers[pk]} ({', '.join(kept[pk])})"
                for pk in sorted(kept, key=numbers.__getitem__)
            ]
            self.stdout.write(
                self.style.WARNING(
                    f"Giữ lại {len(kept)} lượt container do giao dịch e2e tạo: "
                    f"{', '.join(reasons)}.",
                ),
            )
        if deleted == 0:
            self.stdout.write("Không có giao dịch e2e nào để xóa.")
            return
        message = f"Đã xóa {deleted} giao dịch e2e"
        if removed:
            message += f" và {len(removed)} lượt container ({', '.join(removed)})"
        self.stdout.write(self.style.SUCCESS(f"{message}."))


def _kept_reasons(visits: dict[int, str]) -> dict[int, list[str]]:
    """Lượt (id -> giai đoạn) phải giữ lại, kèm lý do: không còn EXPECTED (và không
    VOID), đã có OperationEvent, đang có SlotClaim, còn giao dịch khác, đã có lệnh tác
    nghiệp (WorkOrder trỏ tới lượt bằng PROTECT, story 4.3; kể cả lệnh đã kết thúc)."""
    slot_claim = apps.get_model("yard", "SlotClaim")
    work_order = apps.get_model("operations", "WorkOrder")
    checks = (
        ("đã có OperationEvent", OperationEvent.objects),
        ("đang có SlotClaim", slot_claim.objects),
        ("còn giao dịch khác", GateTransaction.objects),
        ("đã có lệnh tác nghiệp", work_order.objects),
    )
    reasons: dict[int, list[str]] = {
        pk: ["không còn EXPECTED"]
        for pk, stage in visits.items()
        if stage not in REMOVABLE_STAGES
    }
    for reason, manager in checks:
        for pk in set(
            manager.filter(container_id__in=visits).values_list(
                "container_id",
                flat=True,
            ),
        ):
            reasons.setdefault(pk, []).append(reason)
    return reasons
