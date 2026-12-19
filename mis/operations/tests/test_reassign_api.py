"""I/O Matrix story 4.8 phần A: "Chuyển RTG" (`POST /api/work-orders/{id}/reassign`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định; RTG-07
phụ trách F5, RTG-09 không phụ trách block nào (Điều độ gán tay). Giờ máy chủ đóng băng
ở 10:00 ngày 30/11/2026. Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

import pytest

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import WorkOrder
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import client_of
from mis.operations.tests.incidents import incident
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import operator_on
from mis.operations.tests.incidents import post
from mis.operations.tests.incidents import refused
from mis.operations.tests.incidents import retarget
from mis.operations.tests.incidents import transfer
from mis.operations.tests.incidents import written
from mis.operations.tests.orders import SUSPENDED
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import view

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db

CABIN = "/api/cabin/orders"


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def rtg07() -> Equipment:
    return create_equipment("RTG-07", blocks=("F5",))


@pytest.fixture
def rtg09() -> Equipment:
    return create_equipment("RTG-09")


@pytest.fixture
def actor(db) -> Actor:
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


@pytest.fixture
def admin() -> Client:
    return client_of(Role.DISPATCHER_ADMIN)


@pytest.fixture
def order(actor, rtg07) -> WorkOrderView:
    """Một lệnh dời container đã phát hành của RTG-07 (RTG theo block nguồn F5)."""
    return transfer(actor, 1, "F5-31-1-1", "F5-29-1-1")


def reassign(  # noqa: PLR0913 (tham số của một lời gọi API, gọi bằng tên)
    client: Client,
    order: WorkOrderView,
    rtg: Equipment | int,
    *,
    reason: str | None = "RTG-07 quá tải",
    version: int | None = None,
    key: str | None = None,
):
    body: dict[str, Any] = {
        "rtg_id": rtg if isinstance(rtg, int) else rtg.pk,
        "version": order.version if version is None else version,
        "reason": reason,
    }
    return post(client, f"/api/work-orders/{order.id}/reassign", body, key)


def cabin_codes(client: Client) -> list[str]:
    body = ok(client.get(CABIN))
    current = [] if body["current"] is None else [body["current"]["code"]]
    return current + [item["code"] for item in body["next"]]


def test_io_reassign_moves_the_order_to_the_new_rtg(admin, order, rtg07, rtg09):
    on_07, _ = operator_on(rtg07)
    on_09, _ = operator_on(rtg09)
    assert cabin_codes(on_07) == [order.code]
    key = "6d1f0a2b-3c4d-4e5f-8a9b-0c1d2e3f4a5b"

    body = ok(reassign(admin, order, rtg09, key=key))

    after = view(order.id)
    assert after.rtg_id == rtg09.pk
    assert after.rtg_pinned is True
    assert after.version == order.version + 1
    assert after.status is order.status
    assert after.target_version == order.target_version
    assert body["rtg_code"] == "RTG-09"
    assert body["version"] == after.version
    assert body["target_change"] is None
    # Cabin RTG-09 thấy lệnh, cabin RTG-07 thì không.
    assert cabin_codes(on_09) == [order.code]
    assert cabin_codes(on_07) == []
    # Hàng đợi trả `rtg_pinned`.
    queue = ok(admin.get("/api/work-orders/queue"))
    assert [(item["code"], item["rtg_pinned"]) for item in queue["items"]] == [
        (order.code, True),
    ]
    entry = AuditEntry.objects.get(object_id=order.id, action="WORK_ORDER_REASSIGN")
    assert entry.reason == "RTG-07 quá tải"
    assert entry.before["rtg_id"] == rtg07.pk
    assert entry.before["rtg_pinned"] is False
    assert entry.after["rtg_id"] == rtg09.pk
    assert entry.after["rtg_pinned"] is True
    # Gửi lại cùng key: đúng phản hồi lần đầu, không ghi lần hai.
    before = written()
    assert reassign(admin, order, rtg09, key=key).json() == body
    assert written() == before


def test_reassign_a_suspended_order_keeps_it_suspended(admin, actor, order, rtg09):
    paused = move_to(actor, order, SUSPENDED)

    ok(reassign(admin, paused, rtg09))

    after = view(order.id)
    assert after.status is SUSPENDED
    assert after.rtg_id == rtg09.pk


def test_reassign_an_unreleased_order_pins_the_rtg_through_release(
    admin,
    actor,
    rtg07,
    rtg09,
):
    planned = create(actor, placed(2, "F5-32-1-1"), "F5-30-1-1").order

    ok(reassign(admin, planned, rtg09))

    released = services.release_order(actor, planned.id, view(planned.id).version)
    assert released.released
    assert released.order.rtg_id == rtg09.pk


def test_io_in_progress_order_is_409(admin, order, rtg07, rtg09):
    on_07, _ = operator_on(rtg07)
    guard = {"target_version": order.target_version, "rtg_id": order.rtg_id}
    ok(post(on_07, f"/api/work-orders/{order.id}/start", guard))
    running = view(order.id)
    before = written()

    body = refused(reassign(admin, running, rtg09), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == "Lệnh đang ở trạng thái Đang làm; không chuyển RTG được."
    assert written() == before


def test_order_suspended_while_in_progress_is_409(admin, order, rtg07, rtg09):
    """Lệnh đã bắt đầu rồi bị báo sự cố (`suspended_from = IN_PROGRESS`): container có
    thể đang trên RTG cũ, nên lệnh giữ RTG như lệnh đang làm."""
    on_07, _ = operator_on(rtg07)
    guard = {"target_version": order.target_version, "rtg_id": order.rtg_id}
    ok(post(on_07, f"/api/work-orders/{order.id}/start", guard))
    ok(incident(on_07, view(order.id), "OTHER", note="Cẩu kẹt"))
    paused = view(order.id)
    assert paused.status is SUSPENDED
    assert paused.suspended_from is not None
    assert paused.suspended_from.value == "IN_PROGRESS"
    before = written()

    body = refused(reassign(admin, paused, rtg09), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == (
        "Lệnh tạm dừng khi đang làm (container có thể đang trên RTG); không chuyển "
        "RTG được."
    )
    assert written() == before


def test_reassign_clears_an_unacknowledged_target_change(admin, order, rtg09):
    """Lái RTG mới chưa từng biết ô cũ: không hiện "Ô đích đổi" cho họ."""
    ok(retarget(admin, order, "F5-33-1-1"))
    changed = view(order.id)
    assert changed.target_change is not None

    body = ok(reassign(admin, changed, rtg09))

    assert body["target_change"] is None
    assert WorkOrder.objects.get(pk=order.id).target_change is None
    entry = AuditEntry.objects.get(object_id=order.id, action="WORK_ORDER_REASSIGN")
    assert entry.before["target_change"]["from"] == "F5-29-1-1"
    assert entry.after["target_change"] is None


def test_cancelled_order_is_409(admin, actor, order, rtg09):
    services.cancel_order(actor, order.id, order.version, "Thử")

    refused(reassign(admin, view(order.id), rtg09), ErrorCode.INVALID_TRANSITION)


def test_io_rtg_in_maintenance_is_409(admin, order):
    broken = create_equipment("RTG-11", status="MAINTENANCE")
    before = written()

    body = refused(reassign(admin, order, broken), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == "RTG-11 không hoạt động."
    assert written() == before


def test_same_rtg_is_409(admin, order, rtg07):
    body = refused(reassign(admin, order, rtg07), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == "Lệnh đã ở RTG-07."


def test_missing_or_non_rtg_equipment_is_422_at_rtg_id(admin, order):
    sts = create_equipment("QC15", kind="STS")
    before = written()

    missing = refused(reassign(admin, order, 999_999), ErrorCode.VALIDATION_ERROR)
    not_rtg = refused(reassign(admin, order, sts), ErrorCode.VALIDATION_ERROR)

    assert missing["fields"] == {"rtg_id": ["Không có RTG này."]}
    assert not_rtg["fields"] == {"rtg_id": ["QC15 không phải RTG."]}
    assert written() == before


def test_missing_reason_is_422_and_stale_version_is_409(admin, order, rtg09):
    before = written()

    refused(reassign(admin, order, rtg09, reason=" "), ErrorCode.REASON_REQUIRED)
    refused(
        reassign(admin, order, rtg09, version=order.version - 1),
        ErrorCode.STALE_VERSION,
    )

    assert written() == before


def test_missing_order_is_404(admin, rtg09):
    body = {"rtg_id": rtg09.pk, "version": 1, "reason": "x"}

    refused(
        post(admin, "/api/work-orders/999999999/reassign", body),
        ErrorCode.NOT_FOUND,
    )


@pytest.mark.parametrize("role", [Role.RTG_OPERATOR, Role.MANAGER, Role.GATE])
def test_io_other_roles_are_denied(order, rtg09, role):
    before = written()

    refused(reassign(client_of(role), order, rtg09), ErrorCode.PERMISSION_DENIED)

    assert written() == before
