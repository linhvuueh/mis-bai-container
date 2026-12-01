"""Hàm trợ giúp cho test story 4.7 phần A: báo sự cố, "Cần xử lý", chọn ô mới.

Bãi dùng chung với test cabin: 24 block mặc định ghi thẳng bằng ORM, RTG-07 phụ trách
F5, RTG-03 phụ trách F4 (F6 chưa có RTG). Lệnh dời container tạo và phát hành qua
`operations.services` (RTG theo block nguồn).
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

from django.test import Client

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.common.errors import ERROR_STATUS
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.operations.models import WorkOrder
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.helpers import vn
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from datetime import datetime

    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.common.errors import ErrorCode
    from mis.identity.models import User
    from mis.operations.services import WorkOrderView

NOW = vn(30, 10, 0)


def login(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def client_of(role: Role, **values: Any) -> Client:
    return login(UserFactory.create(role=role, **values))


def operator_on(rtg: Equipment, shift: str = "DAY") -> tuple[Client, User]:
    """Một Lái RTG có phân công ca `shift` ngày 30/11 trên `rtg`, đã đăng nhập."""
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtg, user, NOW.date(), shift)
    return login(user), user


def transfer(actor: Actor, serial: int, source: str, target: str) -> WorkOrderView:
    """Một lệnh dời container đã phát hành (RTG theo block nguồn)."""
    return move_to(
        actor,
        create(actor, placed(serial, source), target).order,
        RELEASED,
    )


def created_at(order: WorkOrderView, moment: datetime) -> None:
    WorkOrder.objects.filter(pk=order.id).update(created_at=moment)


def post(client: Client, path: str, body: dict[str, Any], key: str | None = None):
    return client.post(
        path,
        data=body,
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def incident(
    client: Client,
    order: WorkOrderView,
    kind: str = "SLOT_TAKEN",
    note: str | None = None,
    key: str | None = None,
    **guard: Any,
):
    """POST Báo sự cố kèm giá trị bảo vệ của `order` (ghi đè bằng `guard`)."""
    body = {
        "kind": kind,
        "note": note,
        "target_version": order.target_version,
        "rtg_id": order.rtg_id,
        **guard,
    }
    return post(client, f"/api/work-orders/{order.id}/incident", body, key)


def retarget(  # noqa: PLR0913 (tham số của một lời gọi API, gọi bằng tên)
    client: Client,
    order: WorkOrderView,
    target: str,
    *,
    reason: str | None = "Ô cũ có container lạ",
    key: str | None = None,
    version: int | None = None,
):
    body = {
        "target": target,
        "version": order.version if version is None else version,
        "reason": reason,
    }
    return post(client, f"/api/work-orders/{order.id}/retarget", body, key)


def ok(response) -> dict[str, Any]:
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def refused(response, code: ErrorCode) -> dict[str, Any]:
    assert response.status_code == ERROR_STATUS[code], response.content
    body = response.json()
    assert body["code"] == code.value, body
    return body


def written() -> dict[str, Any]:
    """Mọi thứ các thao tác này có thể ghi (để so "không đổi gì")."""
    return {
        "orders": list(WorkOrder.objects.order_by("pk").values()),
        "claims": list(SlotClaim.objects.order_by("pk").values()),
        "events": OperationEvent.objects.count(),
        "audit": AuditEntry.objects.count(),
    }
