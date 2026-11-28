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
   `reset_e2e_accounts` xóa tài khoản. Xóa TruckVisit của các giao dịch đó (story 3.2;
   TruckVisit trỏ tới giao dịch bằng PROTECT), rồi chính các giao dịch.
2. Xóa lượt container mà các giao dịch đó tạo ra (`visit_created`) nếu lượt còn
   `EXPECTED` hoặc đã `VOID` (giao dịch bị GATE từ chối, story 3.2), chưa có
   OperationEvent (chưa từng vào bãi; nhật ký vị trí không xóa được), không có
   SlotClaim, không có WorkOrder (PROTECT, story 4.3) và không còn giao dịch nào khác
   (của doanh nghiệp không phải e2e). Lượt bị giữ lại được nêu số kèm lý do. Alert của
   lượt bị xóa theo (CASCADE).

Ghi thẳng bằng ORM như các lệnh dọn e2e khác, không ghi nhật ký kiểm toán; nhật ký cũ
giữ nguyên. `gate` không được import `yard` (import-linter, AD-4), nên bảng SlotClaim
đọc qua `apps.get_model` (chỉ lệnh dev này cần); bảng WorkOrder cũng đọc cùng cách.

Lệnh từ chối khi DEBUG=False (production, settings test) và khi đó không xóa gì.
"""

from __future__ import annotations

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.db.models import Q

from mis.audit.models import OperationEvent
from mis.containers.models import Container
from mis.gate.models import GateTransaction
from mis.gate.models import TruckVisit
from mis.identity.management.commands.reset_e2e_accounts import E2E_ACCOUNTS

# Mã số thuế của doanh nghiệp giả lập do `reset_e2e_accounts` tạo (`9999999999-NNN`).
E2E_TAX_CODE_PREFIX = "9999999999-"
# Tài khoản e2e cố định (so đúng tên, không theo tiền tố).
E2E_USERNAMES = frozenset(account.username for account in E2E_ACCOUNTS)
# Giai đoạn của lượt do giao dịch e2e tạo mà lệnh được xóa: chưa vào bãi, hoặc đã hủy
# khi giao dịch bị từ chối.
REMOVABLE_STAGES = frozenset({"EXPECTED", "VOID"})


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

        with transaction.atomic():
            rows = list(
                GateTransaction.objects.select_for_update(of=("self",))
                .filter(
                    Q(company__tax_code__startswith=E2E_TAX_CODE_PREFIX)
                    | Q(decided_by__username__in=E2E_USERNAMES),
                )
                .values_list("pk", "container_id", "visit_created"),
            )
            ids = [pk for pk, _, _ in rows]
            TruckVisit.objects.filter(transaction_id__in=ids).delete()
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

        self._report(len(rows), sorted(numbers[pk] for pk in doomed), kept, numbers)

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
