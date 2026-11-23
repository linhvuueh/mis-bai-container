"""Hàm trợ giúp cho test API thiết bị (story 2.2)."""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

from django.test import Client

from mis.catalog.models import Block
from mis.catalog.models import Equipment
from mis.identity.tests.factories import UserFactory

if TYPE_CHECKING:
    from mis.common.roles import Role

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
