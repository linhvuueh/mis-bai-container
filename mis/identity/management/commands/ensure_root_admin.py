"""Tạo tài khoản Điều độ/Quản trị gốc từ biến môi trường (FR-23).

compose/local/django/start chạy lệnh này mỗi lần container `django` khởi động. Biến
môi trường luôn bắt buộc, kể cả khi đã có quản trị: thiếu biến thì lệnh dừng với mã
khác 0 và container dừng theo, thay vì bỏ qua im lặng.
"""

from __future__ import annotations

import os

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from mis.common.actors import SYSTEM
from mis.identity import services
from mis.identity.rules import accounts as account_rules

USERNAME_VAR = account_rules.ROOT_USERNAME_VAR
PASSWORD_VAR = account_rules.ROOT_PASSWORD_VAR


class Command(BaseCommand):
    help = (
        "Tạo tài khoản Điều độ/Quản trị gốc từ MIS_ROOT_USERNAME và MIS_ROOT_PASSWORD "
        "nếu hệ thống chưa có Điều độ/Quản trị nào."
    )

    def handle(self, *args, **options):
        values = {
            name: os.environ.get(name, "") for name in (USERNAME_VAR, PASSWORD_VAR)
        }
        # Chỉ khoảng trắng cũng coi là thiếu; mật khẩu giữ nguyên như đã đặt.
        missing = account_rules.missing_root_variables(os.environ)
        if missing:
            msg = f"Thiếu biến môi trường {', '.join(missing)}"
            raise CommandError(msg)

        username = values[USERNAME_VAR].strip()
        created = services.ensure_root_admin(
            SYSTEM,
            username=username,
            password=values[PASSWORD_VAR],
        )
        if created:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Đã tạo tài khoản gốc '{username}' (Điều độ/Quản trị). "
                    "Phải đổi mật khẩu ở lần đăng nhập đầu.",
                ),
            )
        else:
            self.stdout.write(
                "Đã có tài khoản Điều độ/Quản trị, không tạo tài khoản gốc.",
            )
