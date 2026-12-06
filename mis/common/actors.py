"""Tác nhân của một thao tác (AD-28): ai gọi service.

Python thuần, không import django. Service ghi dữ liệu nhận `actor` làm tham số đầu và
truyền nguyên xuống; `audit.services.record()` ghi tác nhân này vào nhật ký kiểm toán.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class ActorKind(StrEnum):
    USER = "USER"
    API_KEY = "API_KEY"
    SYSTEM = "SYSTEM"


@dataclass(frozen=True, slots=True)
class Actor:
    kind: ActorKind
    # id của User hoặc khóa API; tác nhân SYSTEM (lệnh quản trị, khởi động) không có id.
    id: int | None = None
    # Tên đăng nhập (hoặc tên khóa API) lúc thao tác, ghi vào cột "Ai" của nhật ký để
    # khỏi tra lại `identity`. Tác nhân SYSTEM không cần (nhật ký ghi "Hệ thống").
    label: str | None = None
    # id User mà tác nhân này làm thay (vd. bước của worker chạy bằng SYSTEM thay mặt
    # người kích hoạt, AD-28).
    on_behalf_of: int | None = None


SYSTEM = Actor(kind=ActorKind.SYSTEM)


def user_actor(user: Any) -> Actor:
    """Tác nhân USER của lớp api, dựng từ `request.user` đã đăng nhập.

    Đọc `pk` và `get_username()` theo kiểu duck typing (`common` không import
    `identity`).
    """
    return Actor(kind=ActorKind.USER, id=user.pk, label=user.get_username())


def api_key_actor(resolved: Any) -> Actor:
    """Tác nhân API_KEY của API ngoài (story 7.1), dựng từ `request.auth` (một
    `mis.common.ext.ResolvedApiKey`): id của key, nhãn là phạm vi (`optimizer`, `ai`,
    `unity`). Mọi ghi từ API ngoài dùng tác nhân này.

    Đọc `id` và `scope` theo kiểu duck typing để module này vẫn không import django.
    """
    return Actor(kind=ActorKind.API_KEY, id=resolved.id, label=str(resolved.scope))
