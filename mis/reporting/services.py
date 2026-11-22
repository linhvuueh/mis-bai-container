"""Lớp services của `reporting` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from mis.common.permissions import permissions_for
from mis.identity import services as identity_services

if TYPE_CHECKING:
    from mis.common.roles import Role
    from mis.identity.models import User


@dataclass(frozen=True, slots=True)
class Me:
    """Người dùng đang đăng nhập, cho GET /api/me (AD-15, AD-18).

    `reporting` gộp dữ liệu của nhiều module; hiện có phần của `identity` và
    `permissions` sinh từ ma trận quyền của `common`. Story 1.7 thêm doanh nghiệp;
    Epic 4, 5 thêm phân công ca và làn đang chọn.
    """

    username: str
    display_name: str
    role: Role
    role_label: str
    must_change_password: bool
    # operation_id (sắp xếp) vai trò được gọi, không gồm API công khai.
    permissions: list[str]


def get_me(user: User) -> Me:
    """Chỉ đọc, qua hàm truy vấn công khai của `identity` (AD-4)."""
    account = identity_services.account_summary(user)
    return Me(
        username=account.username,
        display_name=account.display_name,
        role=account.role,
        role_label=account.role.label,
        must_change_password=account.must_change_password,
        permissions=permissions_for(account.role),
    )
