"""Hàm trợ giúp cho test API thiết bị (story 2.2) và phân công ca (story 4.1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING
from typing import Any
from zoneinfo import ZoneInfo

from django.test import Client
from django.utils import timezone

from mis.catalog.models import Block
from mis.catalog.models import Equipment
from mis.identity.tests.factories import UserFactory
from mis.operations.models import ShiftAssignment

if TYPE_CHECKING:
    from datetime import date

    import pytest

    from mis.common.roles import Role
    from mis.identity.models import User

URL = "/api/equipment"


def client_for(role: Role) -> Client:
    """Phiên của một người dùng mới mang vai trò `role`."""
    client = Client()
    client.force_login(UserFactory.create(role=role))
    return client


def send(client: Client, method: str, path: str, body: Any, **headers: str):
    """Gọi API thiết bị với body JSON."""
    return getattr(client, method)(
        f"{URL}{path}",
        data=body,
        content_type="application/json",
        headers=headers,
    )


def equipment_state() -> list[dict[str, Any]]:
    """Mọi dòng Equipment (để so "không đổi gì")."""
    return [dict(row) for row in Equipment.objects.order_by("pk").values()]


def block_rtg_state() -> dict[str, tuple[str | None, int]]:
    """Mã block -> (mã RTG phụ trách, `rtg_version`)."""
    return {
        code: (rtg_code, rtg_version)
        for code, rtg_code, rtg_version in Block.objects.values_list(
            "code",
            "rtg__code",
            "rtg_version",
        )
    }


def blocks_of(code: str) -> list[str]:
    """Mã các block thiết bị `code` phụ trách, theo id block."""
    return list(
        Block.objects.filter(rtg__code=code)
        .order_by("pk")
        .values_list("code", flat=True),
    )


# ---------------------------------------------------------------------------
# Phân công ca (story 4.1 phần A).
# ---------------------------------------------------------------------------

VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")


def vn(day: int, hour: int, minute: int = 0) -> datetime:
    """Giờ Việt Nam trong tháng 11/2026."""
    return datetime(2026, 11, day, hour, minute, tzinfo=VIETNAM)


@dataclass
class Clock:
    """Giờ máy chủ giả: `timezone.now()` trả `now` (đặt trước khi đăng nhập, để mốc
    hoạt động của phiên cùng giờ)."""

    now: datetime


def freeze(monkeypatch: pytest.MonkeyPatch, now: datetime) -> Clock:
    clock = Clock(now)
    monkeypatch.setattr(timezone, "now", lambda: clock.now)
    return clock


def make_assignment(
    rtg: Equipment,
    user: User,
    day: date,
    shift: str = "DAY",
) -> ShiftAssignment:
    """Một phân công ghi thẳng bằng ORM (không nhật ký). Test lệnh gán gọi API thật."""
    return ShiftAssignment.objects.create(rtg=rtg, user=user, date=day, shift=shift)
