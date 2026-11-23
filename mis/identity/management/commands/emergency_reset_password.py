"""Đặt lại mật khẩu khẩn cấp cho một Điều độ/Quản trị (FR-23; story 1.9).

Lối cứu khi không còn Điều độ/Quản trị nào đăng nhập được (quên mật khẩu, tài khoản gốc
đã đổi mật khẩu). Chỉ chạy bằng lệnh này trên máy chủ, không có API:

    docker compose -f docker-compose.local.yml exec django \
        python manage.py emergency_reset_password <tên đăng nhập>

Dùng lại thao tác đặt lại mật khẩu của story 1.8 với tác nhân SYSTEM: sinh mật khẩu tạm
mới, bật cờ phải đổi mật khẩu, hủy mọi phiên, xóa bộ đếm khóa tạm, ghi
`USER_PASSWORD_RESET` kèm lý do "Đặt lại khẩn cấp bằng lệnh emergency_reset_password".
Tên đăng nhập không phân biệt hoa thường (như lúc đăng nhập). Chỉ nhận Điều độ/Quản trị
đang mở khóa; tài khoản không có, không phải Điều độ/Quản trị hay đang khóa thì báo lỗi,
mã thoát khác 0, không đổi gì.

Mật khẩu tạm in đúng một lần ra stdout của lệnh; không ghi vào log hay nhật ký.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from mis.common.actors import SYSTEM
from mis.common.errors import DomainError
from mis.identity import services

USAGE = "Dùng: python manage.py emergency_reset_password <tên đăng nhập>"


class Command(BaseCommand):
    help = (
        "Đặt lại mật khẩu khẩn cấp cho một tài khoản Điều độ/Quản trị đang mở khóa: in "
        "mật khẩu tạm một lần, bật cờ phải đổi mật khẩu, hủy mọi phiên."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "username",
            help="Tên đăng nhập của tài khoản Điều độ/Quản trị cần đặt lại.",
        )

    def handle(self, *args, **options):
        username = options["username"].strip()
        if not username:
            msg = f"Thiếu tên đăng nhập. {USAGE}. Không đổi gì."
            raise CommandError(msg)
        try:
            account = services.emergency_reset_password(SYSTEM, username)
        except DomainError as error:
            raise CommandError(error.message) from error

        self.stdout.write(
            self.style.SUCCESS(
                f"Đã đặt lại mật khẩu của '{account.username}' (Điều độ/Quản trị). "
                "Mọi phiên của tài khoản này đã bị hủy.",
            ),
        )
        self.stdout.write(
            f"Mật khẩu tạm (chỉ hiện một lần): {account.temporary_password}",
        )
        self.stdout.write("Đăng nhập bằng mật khẩu tạm này rồi đặt mật khẩu mới.")
