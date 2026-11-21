"""Vai trò tài khoản (FR-22).

Python thuần, không import django, để `rules/` của mọi module dùng được. Mỗi tài khoản
có đúng một vai trò; bảng User lưu giá trị chữ HOA, giao diện hiện nhãn tiếng Việt.
"""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    CUSTOMER = "CUSTOMER"
    GATE = "GATE"
    RTG_OPERATOR = "RTG_OPERATOR"
    DISPATCHER_ADMIN = "DISPATCHER_ADMIN"
    MANAGER = "MANAGER"

    @property
    def label(self) -> str:
        return ROLE_LABELS[self]

    @classmethod
    def choices(cls) -> list[tuple[str, str]]:
        """Cặp (giá trị, nhãn) theo thứ tự khai báo, dùng cho `choices` của field."""
        return [(role.value, role.label) for role in cls]


ROLE_LABELS: dict[Role, str] = {
    Role.CUSTOMER: "Khách hàng",
    Role.GATE: "GATE",
    Role.RTG_OPERATOR: "Lái RTG",
    Role.DISPATCHER_ADMIN: "Điều độ/Quản trị",
    Role.MANAGER: "Quản lý",
}
