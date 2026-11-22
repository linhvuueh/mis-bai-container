"""Lớp services của `identity` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import transaction

from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.identity.models import User
from mis.identity.rules import passwords

if TYPE_CHECKING:
    from collections.abc import Iterable

    from mis.common.actors import Actor


@dataclass(frozen=True, slots=True)
class AccountSummary:
    """Thông tin tài khoản cho module khác đọc (AD-4: không đọc ORM của identity)."""

    username: str
    display_name: str
    role: Role
    must_change_password: bool


@dataclass(frozen=True, slots=True)
class AccountSpec:
    """Một tài khoản cần tạo lại (lệnh dev `reset_e2e_accounts`)."""

    username: str
    role: Role
    must_change_password: bool


def display_name(user: User) -> str:
    """Tên hiển thị: tên người dùng, chưa có tên thì tên đăng nhập."""
    return user.name or user.username


def account_summary(user: User) -> AccountSummary:
    """Chỉ đọc từ user đã nạp (request.user), không truy vấn thêm."""
    return AccountSummary(
        username=user.username,
        display_name=display_name(user),
        role=Role(user.role),
        must_change_password=user.must_change_password,
    )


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


def set_initial_password(
    actor: Actor,
    new_password: str,
    new_password_confirm: str,
) -> User:
    """Đặt mật khẩu mới ở lần đăng nhập đầu cho chính tài khoản `actor` (FR-23).

    Chỉ nhận khi cờ `must_change_password` đang bật (403 PERMISSION_DENIED nếu không).
    Không hỏi lại mật khẩu tạm: cờ bật nghĩa là phiên này vừa đăng nhập bằng chính mật
    khẩu tạm. Sai luật thì 422 VALIDATION_ERROR kèm lỗi theo trường. Lưu xong cờ tắt và
    mọi phiên khác của tài khoản hết hiệu lực (hash phiên đổi theo mật khẩu); lớp api
    giữ phiên hiện tại bằng `update_session_auth_hash` với user trả về.

    Khóa dòng user để hai lần gửi đồng thời không cùng qua kiểm cờ. Story 1.6 thay
    `transaction.atomic` bằng `@entrypoint` và ghi nhật ký kiểm toán.
    """
    with transaction.atomic():
        user = User.objects.select_for_update().get(pk=actor.id)
        if not user.must_change_password:
            raise DomainError(ErrorCode.PERMISSION_DENIED)
        errors = passwords.check_new_password(
            new_password,
            new_password_confirm,
            min_length=settings.PASSWORD_MIN_LENGTH,
            same_as_temporary=user.check_password(new_password),
        )
        if errors:
            raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
        user.set_password(new_password)
        user.must_change_password = False
        user.save(update_fields=["password", "must_change_password"])
    return user


def recreate_accounts(
    actor: Actor,
    accounts: Iterable[AccountSpec],
    password: str,
) -> None:
    """Xóa rồi tạo lại các tài khoản theo tên đăng nhập, cùng một mật khẩu.

    Chỉ dùng cho dữ liệu test local: xóa hẳn user, nên từ chối (không xóa gì) khi
    DEBUG=False, kể cả khi được gọi không qua lệnh `reset_e2e_accounts`. Tài khoản tạo
    mới không có tên riêng, nên tên hiển thị là tên đăng nhập.
    """
    if not settings.DEBUG:
        msg = "recreate_accounts chỉ chạy khi DEBUG=True (môi trường local)."
        raise RuntimeError(msg)
    accounts = list(accounts)
    with transaction.atomic():
        User.objects.filter(username__in=[a.username for a in accounts]).delete()
        for account in accounts:
            user = User(
                username=account.username,
                role=account.role,
                must_change_password=account.must_change_password,
            )
            user.set_password(password)
            user.save()
