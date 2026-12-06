"""Phạm vi của API key cho hệ thống ngoài (AD-16, FR-28).

Python thuần, không import django, để `rules/` của mọi module dùng được (như
`mis/common/roles.py`). Mỗi key đúng một phạm vi; mỗi operation của API ngoài
(`/api/ext/v1`) thuộc đúng một phạm vi (`mis/common/ext.py`).
"""

from __future__ import annotations

from enum import StrEnum


class ExtScope(StrEnum):
    OPTIMIZER = "optimizer"
    AI = "ai"
    UNITY = "unity"

    @property
    def label(self) -> str:
        return EXT_SCOPE_LABELS[self]

    @classmethod
    def choices(cls) -> list[tuple[str, str]]:
        """Cặp (giá trị, nhãn) theo thứ tự khai báo, dùng cho `choices` của field."""
        return [(scope.value, scope.label) for scope in cls]


EXT_SCOPE_LABELS: dict[ExtScope, str] = {
    ExtScope.OPTIMIZER: "Bộ tối ưu MIP",
    ExtScope.AI: "AI",
    ExtScope.UNITY: "Unity",
}

# Các phạm vi theo thứ tự khai báo.
EXT_SCOPES: tuple[str, ...] = tuple(scope.value for scope in ExtScope)
