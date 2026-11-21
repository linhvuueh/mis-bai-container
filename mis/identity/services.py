"""Lớp services của `identity` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction

from mis.common.roles import Role
from mis.identity.models import User

if TYPE_CHECKING:
    from mis.common.actors import Actor


def ensure_root_admin(actor: Actor, username: str, password: str) -> bool:
    """Tạo tài khoản Điều độ/Quản trị gốc nếu hệ thống chưa có Điều độ/Quản trị nào.

    Trả True khi vừa tạo. Tài khoản gốc được nhận biết bằng "đã có DISPATCHER_ADMIN",
    không theo tên đăng nhập: đổi biến môi trường sau này không sinh thêm quản trị,
    cũng không đổi mật khẩu của tài khoản đã có (FR-23).

    `actor` là tác nhân SYSTEM của lệnh khởi động; story 1.6 thay `transaction.atomic`
    bằng `@entrypoint` và ghi nhật ký kiểm toán theo tác nhân này.
    """
    with transaction.atomic():
        if User.objects.filter(role=Role.DISPATCHER_ADMIN).exists():
            return False
        user = User(
            username=username,
            role=Role.DISPATCHER_ADMIN,
            must_change_password=True,
        )
        user.set_password(password)
        user.save()
    return True
