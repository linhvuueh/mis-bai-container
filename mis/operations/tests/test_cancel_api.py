"""I/O Matrix story 4.8 phần A: hủy lệnh (`POST /api/work-orders/{id}/cancel`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định; RTG-07
phụ trách F5. Lệnh A (F5-31-1-1 → F5-26-1-1) có lệnh B tựa lên ô giữ chỗ của nó
(F5-32-1-1 → F5-26-1-2). Giờ máy chủ đóng băng ở 10:00 ngày 30/11/2026. Bất biến
claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.operations.models import OrderDependency
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import CANCEL_GATED_IN
from mis.operations.rules.work_order import DependencyCause
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import client_of
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import operator_on
from mis.operations.tests.incidents import post
from mis.operations.tests.incidents import refused
from mis.operations.tests.incidents import retarget
from mis.operations.tests.incidents import transfer
from mis.operations.tests.incidents import written
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import SUSPENDED
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import leaving_of
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import view

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db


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
def actor(db) -> Actor:
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


@pytest.fixture
def admin() -> Client:
    return client_of(Role.DISPATCHER_ADMIN)


@pytest.fixture
def chain(actor, rtg) -> tuple[WorkOrderView, WorkOrderView]:
    first = transfer(actor, 1, "F5-31-1-1", "F5-26-1-1")
    second = transfer(actor, 2, "F5-32-1-1", "F5-26-1-2")
    return first, second


def cancel(
    client: Client,
    order: WorkOrderView,
    *,
    reason: str | None = "Tàu đổi kế hoạch",
    version: int | None = None,
    key: str | None = None,
):
    body = {
        "version": order.version if version is None else version,
        "reason": reason,
    }
    return post(client, f"/api/work-orders/{order.id}/cancel", body, key)


def reasons_of(order_id: int) -> list[tuple[str, int | None]]:
    return [(item.code.value, item.root) for item in view(order_id).suspend_reasons]


def test_io_cancel_releases_the_claim_and_the_leaving_mark(admin, chain):
    first, second = chain
    box = WorkOrder.objects.get(pk=first.id).container
    assert leaving_of(box) == first.id
    key = "0f1e2d3c-4b5a-4968-8776-655443322110"

    body = ok(cancel(admin, first, key=key))

    after = view(first.id)
    assert after.status.value == "CANCELLED"
    assert body["status"] == "CANCELLED"
    assert body["version"] == after.version
    assert body["target_change"] is None
    # Claim RESERVED nhả; đánh dấu lấy đi gỡ (container giữ nguyên chỗ cũ).
    assert reserved_at("F5-26-1-1") is None
    assert leaving_of(box) is None
    assert_claims_match_orders()
    # B tựa lên ô giữ chỗ của A: mất chỗ tựa (HC-2).
    assert view(second.id).status is SUSPENDED
    assert reasons_of(second.id) == [("HC_2", second.id)]
    entry = AuditEntry.objects.get(object_id=first.id, action="WORK_ORDER_CANCEL")
    assert entry.reason == "Tàu đổi kế hoạch"
    assert entry.before["status"] == "RELEASED"
    assert entry.after["status"] == "CANCELLED"
    # Gửi lại cùng key: đúng phản hồi lần đầu, không ghi lần hai.
    before = written()
    assert cancel(admin, first, key=key).json() == body
    assert written() == before


def test_cancel_lifts_cascade_of_dependents(admin, actor, chain):
    first, _ = chain
    other = transfer(actor, 3, "F5-33-1-1", "F5-28-1-1")
    OrderDependency.objects.create(
        order_id=other.id,
        depends_on_id=first.id,
        cause=DependencyCause.RESHUFFLE.value,
    )
    paused = move_to(actor, first, SUSPENDED)
    assert reasons_of(other.id) == [("CASCADE", first.id)]

    ok(cancel(admin, paused))

    assert view(other.id).status is RELEASED
    assert reasons_of(other.id) == []


def test_cancel_clears_an_unacknowledged_target_change(admin, chain):
    first, _ = chain
    ok(retarget(admin, first, "F5-30-1-1"))
    changed = view(first.id)
    assert changed.target_change is not None

    body = ok(cancel(admin, changed))

    assert body["target_change"] is None
    assert view(first.id).target_change is None
    assert WorkOrder.objects.get(pk=first.id).target_change is None
    assert reserved_at("F5-30-1-1") is None


def test_cancel_an_in_progress_order(admin, chain, rtg):
    first, _ = chain
    operator, _ = operator_on(rtg)
    guard = {"target_version": first.target_version, "rtg_id": first.rtg_id}
    ok(post(operator, f"/api/work-orders/{first.id}/start", guard))

    ok(cancel(admin, view(first.id)))

    assert view(first.id).status.value == "CANCELLED"
    assert reserved_at("F5-26-1-1") is None


def test_io_done_order_is_409(admin, chain, rtg):
    first, _ = chain
    operator, _ = operator_on(rtg)
    guard = {"target_version": first.target_version, "rtg_id": first.rtg_id}
    ok(post(operator, f"/api/work-orders/{first.id}/start", guard))
    ok(post(operator, f"/api/work-orders/{first.id}/complete", guard))
    done = view(first.id)
    before = written()

    refused(cancel(admin, done), ErrorCode.INVALID_TRANSITION)
    # Đã hủy rồi: cũng 409.
    second = chain[1]
    ok(cancel(admin, view(second.id)))
    refused(cancel(admin, view(second.id)), ErrorCode.INVALID_TRANSITION)

    assert written()["orders"][0] == before["orders"][0]


def test_missing_reason_is_422_and_stale_version_is_409(admin, chain):
    first, _ = chain
    before = written()

    refused(cancel(admin, first, reason=None), ErrorCode.REASON_REQUIRED)
    refused(cancel(admin, first, version=first.version - 1), ErrorCode.STALE_VERSION)

    assert written() == before


def test_missing_order_is_404(admin):
    refused(
        post(admin, "/api/work-orders/999999999/cancel", {"version": 1, "reason": "x"}),
        ErrorCode.NOT_FOUND,
    )


@pytest.mark.parametrize("role", [Role.RTG_OPERATOR, Role.MANAGER, Role.GATE])
def test_io_other_roles_are_denied(chain, role):
    first, _ = chain
    before = written()

    refused(cancel(client_of(role), first), ErrorCode.PERMISSION_DENIED)

    assert written() == before


# ---------------------------------------------------------------------------
# Retro Epic 5 A2: lệnh cổng của xe đã vào cổng không hủy được.
# ---------------------------------------------------------------------------


def as_gate_order(order: WorkOrderView, *, gated_in: bool) -> WorkOrderView:
    """Đổi lệnh thử thành lệnh cổng (`origin=GATE`), đã vào cổng hay chưa."""
    WorkOrder.objects.filter(pk=order.id).update(
        origin=OrderOrigin.GATE.value,
        gated_in_at=NOW if gated_in else None,
    )
    return view(order.id)


def test_io_a_gated_in_gate_order_is_not_cancelled(admin, chain):
    first = as_gate_order(chain[0], gated_in=True)
    before = written()

    body = refused(cancel(admin, first), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == CANCEL_GATED_IN
    assert written() == before


def test_a_gate_order_not_gated_in_yet_is_cancelled(admin, chain):
    first = as_gate_order(chain[0], gated_in=False)

    body = ok(cancel(admin, first))

    assert body["status"] == "CANCELLED"

