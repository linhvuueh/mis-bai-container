"""I/O Matrix story 4.7 phần A: Báo sự cố (`POST /api/work-orders/{id}/incident`) và
cách cabin chọn lệnh hiện tại sau khi lệnh tạm dừng (`GET /api/cabin/orders`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định; RTG-07
phụ trách F5, RTG-03 phụ trách F4. Giờ máy chủ đóng băng ở 10:00 ngày 30/11/2026 (ca
ngày). Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.models import IdempotencyRecord
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.operations.models import ShiftAssignment
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import NOTE_REQUIRED
from mis.operations.rules.work_order import OrderKind
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import vn
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import client_of
from mis.operations.tests.incidents import created_at
from mis.operations.tests.incidents import incident
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import operator_on
from mis.operations.tests.incidents import post
from mis.operations.tests.incidents import refused
from mis.operations.tests.incidents import transfer
from mis.operations.tests.incidents import written
from mis.operations.tests.orders import SUSPENDED
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import view

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.identity.models import User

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
def rtgs() -> dict[str, Equipment]:
    return {
        "RTG-07": create_equipment("RTG-07", blocks=("F5",)),
        "RTG-03": create_equipment("RTG-03", blocks=("F4",)),
    }


@pytest.fixture
def actor(db) -> Actor:
    return user_actor(
        UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN),
    )


@pytest.fixture
def operator(rtgs) -> tuple[Client, User]:
    """Lái RTG được gán RTG-07 trong ca ngày hiện tại."""
    return operator_on(rtgs["RTG-07"])


@pytest.fixture
def chain(actor, rtgs):
    """Lệnh A (F5-31-1-1 → F5-41-1-1) và lệnh B tựa lên ô giữ chỗ của A (F5-32-1-1 →
    F5-41-1-2, phụ thuộc A), cả hai của RTG-07."""
    first = transfer(actor, 1, "F5-31-1-1", "F5-41-1-1")
    second = transfer(actor, 2, "F5-32-1-1", "F5-41-1-2")
    return first, second


# ---------------------------------------------------------------------------
# Báo sự cố.
# ---------------------------------------------------------------------------


def test_io_incident_suspends_the_order_and_cascades_to_its_dependent(
    operator,
    chain,
):
    client, user = operator
    first, second = chain
    key = "8c1b0f4e-7d55-4f0e-9a51-2a6f4b8a0c11"

    response = incident(client, first, "SLOT_TAKEN", key=key)

    body = ok(response)
    assert body["order"]["id"] == first.id
    assert body["order"]["status"] == "SUSPENDED"
    after = view(first.id)
    assert after.status is SUSPENDED
    assert after.suspended_from is not None
    assert after.suspended_from.value == "RELEASED"
    (reason,) = after.suspend_reasons
    assert reason.code.value == "INCIDENT_SLOT_TAKEN"
    assert reason.root == first.id
    assert dict(reason.params) == {"note": ""}
    dependent = view(second.id)
    assert dependent.status is SUSPENDED
    assert [(item.code.value, item.root) for item in dependent.suspend_reasons] == [
        ("CASCADE", first.id),
    ]
    # Claim giữ chỗ giữ nguyên.
    assert reserved_at("F5-41-1-1") is not None
    entry = AuditEntry.objects.get(object_id=first.id, action="WORK_ORDER_SUSPEND")
    assert entry.actor_id == user.pk
    assert entry.after["suspend_reasons"][0]["code"] == "INCIDENT_SLOT_TAKEN"

    # Gửi lại cùng key: đúng phản hồi lần đầu, không ghi lần hai.
    before = written()
    again = incident(client, first, "SLOT_TAKEN", key=key)
    assert again.status_code == response.status_code
    assert again.json() == body
    assert written() == before
    assert IdempotencyRecord.objects.filter(key=key).count() == 1


def test_other_incident_keeps_its_note(operator, chain):
    client, _ = operator
    first, _ = chain

    ok(incident(client, first, "OTHER", note="  Cẩu kẹt ray  "))

    (reason,) = view(first.id).suspend_reasons
    assert reason.code.value == "INCIDENT_OTHER"
    assert dict(reason.params) == {"note": "Cẩu kẹt ray"}


def test_io_other_incident_without_note_is_422_at_note(operator, chain):
    client, _ = operator
    first, _ = chain
    before = written()

    body = refused(
        incident(client, first, "OTHER", note="  "),
        ErrorCode.VALIDATION_ERROR,
    )

    assert body["fields"] == {"note": [NOTE_REQUIRED]}
    assert written() == before


def test_note_over_500_characters_is_422_for_every_kind(operator, chain):
    client, _ = operator
    first, _ = chain
    before = written()

    body = refused(
        incident(client, first, "WRONG_POSITION", note="x" * 501),
        ErrorCode.VALIDATION_ERROR,
    )

    assert list(body["fields"]) == ["note"]
    assert written() == before


def test_io_operator_of_another_rtg_is_403(chain, rtgs):
    client, _ = operator_on(rtgs["RTG-03"])
    first, _ = chain
    before = written()

    refused(incident(client, first), ErrorCode.PERMISSION_DENIED)

    assert written() == before


def test_operator_who_started_the_order_reports_without_assignment(operator, chain):
    client, user = operator
    first, _ = chain
    ok(post(client, f"/api/work-orders/{first.id}/start", _guard(first)))
    # Phân công của người đó không còn: vẫn báo được vì là người đã bấm Bắt đầu.
    ShiftAssignment.objects.filter(user=user).delete()

    ok(incident(client, view(first.id)))

    after = view(first.id)
    assert after.status is SUSPENDED
    assert after.suspended_from is not None
    assert after.suspended_from.value == "IN_PROGRESS"


def test_io_already_suspended_order_is_409(operator, chain, actor):
    client, _ = operator
    first, _ = chain
    paused = move_to(actor, first, SUSPENDED)
    before = written()

    refused(incident(client, paused), ErrorCode.INVALID_TRANSITION)

    assert written() == before


def test_slot_taken_on_an_outbound_order_is_409(operator, actor, rtgs):
    """Lệnh xếp tàu đưa container ra khỏi bãi, không có ô đích: không báo được "Ô đích
    đã có container" (loại khác vẫn báo được)."""
    client, _ = operator
    loading = create(actor, placed(1, "F5-31-1-1"), None, kind=OrderKind.LOAD).order
    # Đã phát hành (ghi thẳng: phát hành LOAD cần đủ điều kiện xếp, ngoài phạm vi).
    WorkOrder.objects.filter(pk=loading.id).update(
        status="RELEASED",
        rtg_id=rtgs["RTG-07"].pk,
    )
    loading = view(loading.id)
    before = written()

    body = refused(
        incident(client, loading, "SLOT_TAKEN"), ErrorCode.INVALID_TRANSITION,
    )

    assert "Xếp tàu" in body["message"]
    assert written() == before
    ok(incident(client, loading, "WRONG_POSITION"))


def test_changed_target_version_is_409_target_changed(operator, chain):
    client, _ = operator
    first, _ = chain
    before = written()

    refused(
        incident(client, first, target_version=first.target_version + 1),
        ErrorCode.TARGET_CHANGED,
    )

    assert written() == before


def test_dispatcher_cannot_report_an_incident(chain):
    first, _ = chain

    refused(
        incident(client_of(Role.DISPATCHER_ADMIN), first),
        ErrorCode.PERMISSION_DENIED,
    )


def test_missing_order_is_404(operator, chain):
    client, _ = operator
    first, _ = chain
    body = {"kind": "SLOT_TAKEN", "target_version": 1, "rtg_id": first.rtg_id}

    refused(
        post(client, "/api/work-orders/999999999/incident", body),
        ErrorCode.NOT_FOUND,
    )


# ---------------------------------------------------------------------------
# Cabin sau sự cố.
# ---------------------------------------------------------------------------


def _guard(order) -> dict[str, int]:
    return {"target_version": order.target_version, "rtg_id": order.rtg_id}


def _codes(body) -> tuple[str | None, list[str]]:
    current = body["current"]
    return (
        None if current is None else current["code"],
        [item["code"] for item in body["next"]],
    )


@pytest.fixture
def two_independent(actor, rtgs):
    """Hai lệnh độc lập của RTG-07, tạo 08:00 và 08:10."""
    first = transfer(actor, 1, "F5-31-1-1", "F5-41-1-1")
    second = transfer(actor, 2, "F5-32-1-1", "F5-42-1-1")
    created_at(first, vn(30, 8))
    created_at(second, vn(30, 8, 10))
    return first, second


def test_io_cabin_moves_the_next_independent_order_up(operator, two_independent):
    client, _ = operator
    first, second = two_independent
    ok(incident(client, first))

    body = ok(client.get(CABIN))

    assert _codes(body) == (second.code, [first.code])
    assert body["count"] == 2  # noqa: PLR2004
    assert body["current"]["status"] == "RELEASED"
    assert body["next"][0]["status"] == "SUSPENDED"
    assert body["next"][0]["issue"] == "Ô đích đã có container."


def test_io_order_suspended_while_in_progress_stays_current(operator, two_independent):
    client, _ = operator
    first, second = two_independent
    ok(post(client, f"/api/work-orders/{second.id}/start", _guard(second)))
    ok(incident(client, view(second.id), "WRONG_POSITION"))

    body = ok(client.get(CABIN))

    assert _codes(body) == (second.code, [first.code])
    assert body["current"]["status"] == "SUSPENDED"


def test_cabin_with_every_order_suspended_shows_the_first(operator, two_independent):
    client, _ = operator
    first, second = two_independent
    ok(incident(client, first))
    ok(incident(client, second))

    body = ok(client.get(CABIN))

    assert _codes(body) == (first.code, [second.code])
