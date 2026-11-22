"""Tạo lại (xóa rồi tạo) các tài khoản cố định cho test e2e. Chỉ dùng ở local.

Bước đặt mật khẩu mới làm đổi trạng thái tài khoản (cờ tắt, mật khẩu đổi), nên mỗi lần
chạy e2e phải bắt đầu lại từ đầu; `scripts/check.sh e2e` gọi lệnh này trước Playwright.
Tài khoản gốc không được dùng cho e2e, vì CSDL local được dùng lại qua nhiều lần chạy.

Lệnh từ chối khi DEBUG=False (production, settings test), thiếu MIS_E2E_PASSWORD hoặc
biến này ngắn hơn PASSWORD_MIN_LENGTH, và khi đó không xóa hay tạo gì.
"""

from __future__ import annotations

import os

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from mis.common.actors import SYSTEM
from mis.common.roles import Role
from mis.identity import services

PASSWORD_VAR = "MIS_E2E_PASSWORD"  # noqa: S105 (tên biến, không phải mật khẩu)

E2E_ACCOUNTS = (
    # Không có cờ: đăng nhập là vào thẳng màn đầu của vai trò. Đủ 5 vai trò để e2e kiểm
    # màn đầu và khung giao diện của từng vai trò (story 1.4); e2e-vao-thang là GATE.
    services.AccountSpec(
        username="e2e-vao-thang",
        role=Role.GATE,
        must_change_password=False,
    ),
    services.AccountSpec(
        username="e2e-khach-hang",
        role=Role.CUSTOMER,
        must_change_password=False,
    ),
    services.AccountSpec(
        username="e2e-rtg",
        role=Role.RTG_OPERATOR,
        must_change_password=False,
    ),
    services.AccountSpec(
        username="e2e-dieu-do",
        role=Role.DISPATCHER_ADMIN,
        must_change_password=False,
    ),
    services.AccountSpec(
        username="e2e-quan-ly",
        role=Role.MANAGER,
        must_change_password=False,
    ),
    # Có cờ: đăng nhập là sang bước "Đặt mật khẩu mới".
    services.AccountSpec(
        username="e2e-doi-mat-khau",
        role=Role.MANAGER,
        must_change_password=True,
    ),
)


class Command(BaseCommand):
    help = (
        "Xóa rồi tạo lại các tài khoản e2e (e2e-vao-thang, e2e-khach-hang, e2e-rtg, "
        "e2e-dieu-do, e2e-quan-ly, e2e-doi-mat-khau) với mật khẩu MIS_E2E_PASSWORD. "
        "Chỉ chạy khi DEBUG=True."
    )

    def handle(self, *args, **options):
        if not settings.DEBUG:
            msg = (
                "Lệnh reset_e2e_accounts chỉ chạy khi DEBUG=True (môi trường local). "
                "Không tạo tài khoản nào."
            )
            raise CommandError(msg)
        password = os.environ.get(PASSWORD_VAR, "")
        if not password.strip():
            msg = f"Thiếu biến môi trường {PASSWORD_VAR}"
            raise CommandError(msg)
        # e2e dùng chính mật khẩu này để thử ca "trùng mật khẩu tạm" ở máy chủ; ngắn hơn
        # mức tối thiểu thì trình duyệt chặn trước và test không tới được máy chủ.
        if len(password) < settings.PASSWORD_MIN_LENGTH:
            msg = (
                f"{PASSWORD_VAR} cần ít nhất {settings.PASSWORD_MIN_LENGTH} ký tự "
                "(PASSWORD_MIN_LENGTH). Không tạo tài khoản nào."
            )
            raise CommandError(msg)

        services.recreate_accounts(SYSTEM, E2E_ACCOUNTS, password)
        names = ", ".join(account.username for account in E2E_ACCOUNTS)
        self.stdout.write(self.style.SUCCESS(f"Đã tạo lại tài khoản e2e: {names}."))
