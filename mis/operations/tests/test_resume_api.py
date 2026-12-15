"""API "Tiếp tục lệnh" ở Hàng đợi (retro Epic 6 B4): `POST /api/work-orders/{id}/resume`
gỡ sự cố "Khác" mà Lái RTG đã báo, và trường `resumable` của hàng đợi.

Gọi qua `django.test.Client` (chuỗi middleware thật). RTG-07 phụ trách F5. Bất biến
claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.operations import services
from mis.operations.models import OrderDependency
from mis.operations.rules.work_order import NOT_RESUMABLE
from mis.operations.rules.work_order import DependencyCause
from mis.operations.rules.work_order import OrderKind
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import client_of
from mis.operations.tests.incidents import incident
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import operator_on
from mis.operations.tests.incidents import post
from mis.operations.tests.incidents import refused
from mis.operations.tests.incidents import transfer
from mis.operations.tests.incidents import written
from mis.operations.tests.orders import HELD_REASON
from mis.operations.tests.orders import SUSPENDED
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import view

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db

REASON = "Đã dọn vật cản"


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def rtg() -> Equipment:
    return create_equipment("RTG-07", blocks=("F5",))


@pytest.fixture
def actor(dispatcher) -> Actor:
    return user_actor(dispatcher)


@pytest.fixture
def admin() -> Client:
    return client_of(Role.DISPATCHER_ADMIN)


@pytest.fixture
def cabin(rtg) -> Client:
    return operator_on(rtg)[0]


def released_load(actor: Actor) -> WorkOrderView:
    """Lệnh xếp tàu đã phát hành: loại lệnh không có ô đích trong bãi."""
    box = placed(1, "F5-31-1-1", customs_status="CLEARED")
    created = create(actor, box, None, OrderKind.LOAD).order
    outcome = services.release_order(actor, created.id, created.version)
    assert outcome.released, outcome.order.blocked_reason
    return outcome.order


def resume(
    client: Client,
    order: WorkOrderView,
    *,
    reason: str | None = REASON,
    version: int | None = None,
    key: str | None = None,
):
    body = {
        "version": order.version if version is None else version,
        "reason": reason,
    }
    return post(client, f"/api/work-orders/{order.id}/resume", body, key)


def queue_item(client: Client, order: WorkOrderView) -> dict:
    body = ok(client.get("/api/work-orders/queue"))
    return next(item for item in body["items"] if item["id"] == order.id)


def test_resume_a_load_after_the_other_incident(admin, actor, cabin, rtg):
    order = released_load(actor)
    assert queue_item(admin, order)["resumable"] is False
    ok(incident(cabin, order, "OTHER", "Kẹt khóa gù"))
    paused = view(order.id)
    assert paused.status is SUSPENDED
    assert queue_item(admin, order)["resumable"] is True
    key = "0f1e2d3c-4b5a-4968-8776-655443322110"

    body = ok(resume(admin, paused, key=key))

    assert (body["status"], body["version"]) == ("RELEASED", view(order.id).version)
    assert queue_item(admin, order)["resumable"] is False
    entry = AuditEntry.objects.get(object_id=order.id, action="WORK_ORDER_RESUME")
    assert entry.reason == REASON
    assert entry.before["status"] == "SUSPENDED"
    assert entry.after["status"] == "RELEASED"
    # Gửi lại cùng key: đúng phản hồi lần đầu, không ghi lần hai.
    before = written()
    assert resume(admin, paused, key=key).json() == body
    assert written() == before


def test_resume_returns_to_in_progress_and_frees_dependents(admin, actor, cabin, rtg):
    """Sự cố lúc đang làm: về Đang làm, ô đích còn giữ, lệnh dừng theo chạy tiếp."""
    order = transfer(actor, 1, "F5-31-1-1", "F5-41-1-1")
    other = transfer(actor, 2, "F5-33-1-1", "F5-43-1-1")
    OrderDependency.objects.create(
        order_id=other.id,
        depends_on_id=order.id,
        cause=DependencyCause.RESHUFFLE.value,
    )
    guard = {"target_version": order.target_version, "rtg_id": order.rtg_id}
    ok(post(cabin, f"/api/work-orders/{order.id}/start", guard))
    ok(incident(cabin, view(order.id), "OTHER", "Mưa lớn"))
    assert view(other.id).status is SUSPENDED

    ok(resume(admin, view(order.id)))

    assert view(order.id).status.value == "IN_PROGRESS"
    assert view(other.id).status.value == "RELEASED"
    assert reserved_at("F5-41-1-1") is not None


def test_resume_keeps_the_order_suspended_for_another_reason(admin, actor, cabin, rtg):
    order = released_load(actor)
    ok(incident(cabin, order, "OTHER", "Kẹt khóa gù"))
    suspend([order.id], HELD_REASON)

    body = ok(resume(admin, view(order.id)))

    assert body["status"] == "SUSPENDED"
    assert [item.code.value for item in view(order.id).suspend_reasons] == ["HELD"]
    assert queue_item(admin, order)["resumable"] is False


@pytest.mark.parametrize("case", ["released", "held", "slot_taken"])
def test_only_the_other_incident_can_be_resumed(admin, actor, cabin, rtg, case):
    """Lệnh không tạm dừng, tạm dừng vì bị giữ, hay vì ô đích có container: có cách gỡ
    riêng, nút này từ chối."""
    order = transfer(actor, 1, "F5-31-1-1", "F5-41-1-1")
    if case == "held":
        suspend([order.id], HELD_REASON)
    if case == "slot_taken":
        ok(incident(cabin, order, "SLOT_TAKEN"))
    before = written()

    body = refused(resume(admin, view(order.id)), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == NOT_RESUMABLE
    assert written() == before


def test_resume_refusals_write_nothing(admin, actor, cabin, rtg):
    order = released_load(actor)
    ok(incident(cabin, order, "OTHER", "Kẹt khóa gù"))
    paused = view(order.id)
    before = written()

    refused(resume(admin, paused, reason="  "), ErrorCode.REASON_REQUIRED)
    refused(resume(admin, paused, version=order.version), ErrorCode.STALE_VERSION)
    for client in (cabin, client_of(Role.MANAGER), client_of(Role.GATE)):
        assert resume(client, paused).status_code == HTTPStatus.FORBIDDEN
    missing = post(
        admin,
        "/api/work-orders/999999999/resume",
        {"version": 1, "reason": REASON},
    )
    assert missing.status_code == HTTPStatus.NOT_FOUND

    assert written() == before
    assert view(order.id).status is SUSPENDED
