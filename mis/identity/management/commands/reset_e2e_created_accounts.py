"""Xóa các tài khoản do test e2e tạo ra trong CSDL local. Chỉ dùng ở local.

Test e2e của màn Tài khoản (`frontend/e2e/tai-khoan.spec.ts`, `khoa-tai-khoan.spec.ts`)
đăng nhập bằng một tài khoản e2e cố định và tạo tài khoản nhân viên lẫn Khách hàng
(kèm doanh nghiệp) với tên đăng nhập ngẫu nhiên, mà API không có lệnh xóa tài khoản.
`scripts/check.sh e2e` gọi lệnh này trước và sau Playwright (kể cả khi test fail).

Nhận diện bằng nhật ký, không bằng dạng tên đăng nhập: tài khoản bị xóa là tài khoản
có AuditEntry `USER_CREATE` (đối tượng User) mà tác nhân là một người dùng có tên đúng
bằng một trong các tài khoản e2e cố định (`reset_e2e_accounts.E2E_ACCOUNTS`). So đúng
tên chứ không theo tiền tố, nên tài khoản người thật đặt tên bắt đầu bằng `e2e-` không
bị coi là tác nhân e2e. Giữ nguyên:
- các tài khoản e2e cố định (`reset_e2e_accounts` tạo bằng tác nhân hệ thống);
- mọi tài khoản do người thật tạo (vd. `quantri`, `dieudo001`).

Doanh nghiệp riêng của tài khoản Khách hàng (OneToOne) xóa ngay sau tài khoản. Tài
khoản bị dữ liệu khác giữ lại (PROTECT, vd. `Alert.resolved_by`) thì bỏ qua và báo tên.
Mỗi tài khoản xóa trong một transaction riêng, nên một tài khoản bị giữ lại không làm
hỏng cả lần dọn. Lệnh dev ghi thẳng bằng ORM, không ghi nhật ký; nhật ký cũ giữ nguyên.

Lệnh từ chối khi DEBUG=False (production, settings test) và khi đó không xóa gì.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.db.models import ProtectedError

from mis.audit.models import AuditEntry
from mis.common.actors import ActorKind
from mis.identity.management.commands.reset_e2e_accounts import E2E_ACCOUNTS
from mis.identity.models import Company
from mis.identity.models import User
from mis.identity.services import ACTION_USER_CREATE
from mis.identity.services import AUDIT_OBJECT_USER

E2E_USERNAMES = frozenset(account.username for account in E2E_ACCOUNTS)


def e2e_created_accounts():
    """Các tài khoản còn tồn tại do một tài khoản e2e cố định tạo (theo nhật ký), theo
    id. Lọc bằng truy vấn con trong CSDL, không nạp nhật ký vào Python."""
    created_ids = AuditEntry.objects.filter(
        action=ACTION_USER_CREATE,
        object_type=AUDIT_OBJECT_USER,
        actor_kind=ActorKind.USER.value,
        actor_label__in=E2E_USERNAMES,
    ).values("object_id")
    return (
        User.objects.filter(pk__in=created_ids)
        .exclude(username__in=E2E_USERNAMES)
        .order_by("pk")
    )


class Command(BaseCommand):
    help = (
        "Xóa các tài khoản (nhân viên và Khách hàng, kèm doanh nghiệp) do tài khoản "
        "e2e cố định tạo, theo nhật ký USER_CREATE. Chỉ chạy khi DEBUG=True."
    )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            msg = (
                "Lệnh reset_e2e_created_accounts chỉ chạy khi DEBUG=True (môi trường "
                "local). Không xóa tài khoản nào."
            )
            raise CommandError(msg)

        deleted: list[str] = []
        kept: list[str] = []
        for user in e2e_created_accounts():
            company_id = user.company_id
            try:
                with transaction.atomic():
                    user.delete()
                    if company_id is not None:
                        Company.objects.filter(pk=company_id).delete()
            except ProtectedError:
                kept.append(user.username)
                continue
            deleted.append(user.username)

        if kept:
            self.stdout.write(
                self.style.WARNING(
                    f"Giữ lại {len(kept)} tài khoản do e2e tạo (còn dữ liệu trỏ tới): "
                    f"{', '.join(kept)}.",
                ),
            )
        if not deleted:
            self.stdout.write("Không có tài khoản do e2e tạo nào để xóa.")
            return
        self.stdout.write(
            self.style.SUCCESS(
                f"Đã xóa {len(deleted)} tài khoản do e2e tạo ({', '.join(deleted)}).",
            ),
        )
