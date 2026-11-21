"""Tác nhân của một thao tác (AD-28): ai gọi service.

Python thuần, không import django. Service ghi dữ liệu nhận `actor` làm tham số đầu;
story 1.6 dùng nó để ghi nhật ký kiểm toán.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ActorKind(StrEnum):
    USER = "USER"
    API_KEY = "API_KEY"
    SYSTEM = "SYSTEM"


@dataclass(frozen=True, slots=True)
class Actor:
    kind: ActorKind
    # id của User hoặc khóa API; tác nhân SYSTEM (lệnh quản trị, khởi động) không có id.
    id: int | None = None


SYSTEM = Actor(kind=ActorKind.SYSTEM)
