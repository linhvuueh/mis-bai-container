"""I/O Matrix story 4.7 phần A: danh sách "Cần xử lý"
(`GET /api/work-orders/attention`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định; RTG-07
phụ trách F5; F6 chưa có RTG. Giờ máy chủ đóng băng ở 10:00 ngày 30/11/2026.
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.rules.slot import Slot
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.rules.work_order import TargetSource
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import client_of
from mis.operations.tests.incidents import incident
from mis.operations.tests.incidents import ok
from mis.operations.tests.incidents import operator_on
from mis.operations.tests.incidents import refused
from mis.operations.tests.incidents import transfer
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import placed

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.operations.tests.helpers import Clock

pytestmark = pytest.mark.django_db

ATTENTION = "/api/work-orders/attention"


@pytest.fixture(autouse=True)
def clock(db, settings, monkeypatch) -> Clock:
    settings.MIS_MAX_VGM_KG = 30_480
    clock = freeze(monkeypatch, NOW)
    create_default_blocks()
    yield clock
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


@entrypoint
def run[R](call: Callable[[], R]) -> R:
    return call()


def blocked_order(actor: Actor, serial: int, source: str, target: str):
    """Lệnh dời container chưa phát hành, bị chặn lúc phát hành vì ô đích lơ lửng
    (HC-2: tier 2 trên ô trống)."""
    order = create(actor, placed(serial, source), target).order
    outcome = services.release_order(actor, order.id, order.version)
    assert outcome.released is False
    assert outcome.order.blocked_reason is not None
    return outcome.order


def test_io_three_items_in_group_order_with_actions(admin, actor, rtg, clock):
    # Bị chặn và chưa có RTG tạo trước, lệnh tạm dừng tạo sau cùng: thứ tự nhóm vẫn
    # thắng thứ tự thời gian.
    no_rtg = transfer(actor, 3, "F6-31-1-1", "F6-24-1-1")
    clock.now += timedelta(minutes=1)
    blocked = blocked_order(actor, 4, "F5-33-1-1", "F5-35-1-2")
    clock.now += timedelta(minutes=1)
    first = transfer(actor, 1, "F5-31-1-1", "F5-24-1-1")
    second = transfer(actor, 2, "F5-32-1-1", "F5-24-1-2")
    client, _ = operator_on(rtg)
    ok(incident(client, first, "SLOT_TAKEN"))

    body = ok(admin.get(ATTENTION))

    assert body["count"] == 3  # noqa: PLR2004
    summary = [
        (item["order"]["code"], item["kind"], item["action"], item["cascade_count"])
        for item in body["items"]
    ]
    assert summary == [
        (first.code, "SUSPENDED", "CHOOSE_SLOT", 1),
        (blocked.code, "BLOCKED", "OPEN_QUEUE", 0),
        (no_rtg.code, "NO_RTG", "OPEN_QUEUE", 0),
    ]
    # Lệnh chỉ dừng theo lệnh khác (CASCADE) không thành mục riêng.
    assert second.code not in {item["order"]["code"] for item in body["items"]}
    suspended, blocked_item, no_rtg_item = body["items"]
    assert suspended["reason"] == "Ô đích đã có container."
    assert blocked_item["reason"].startswith("Vi phạm HC-2")
    assert no_rtg_item["reason"] == "Lệnh chưa có RTG."
    order = suspended["order"]
    assert order == {
        "id": first.id,
        "code": first.code,
        "kind": "TRANSFER",
        "kind_label": "Dời container",
        "status": "SUSPENDED",
        "status_label": "Tạm dừng",
        "container": order["container"],
        "source": {
            "code": "F5-31-1-1",
            "block_code": "F5",
            "bay": 31,
            "row": 1,
            "tier": 1,
        },
        "target": {
            "code": "F5-24-1-1",
            "block_code": "F5",
            "bay": 24,
            "row": 1,
            "tier": 1,
        },
        "rtg_code": "RTG-07",
        "version": first.version + 1,
        "target_version": first.target_version,
    }
    assert no_rtg_item["order"]["rtg_code"] is None


def test_io_rtg_operator_and_gate_cannot_read_attention(rtg):
    client, _ = operator_on(rtg)

    refused(client.get(ATTENTION), ErrorCode.PERMISSION_DENIED)
    refused(client_of(Role.GATE).get(ATTENTION), ErrorCode.PERMISSION_DENIED)


def test_manager_reads_attention():
    assert ok(client_of(Role.MANAGER).get(ATTENTION)) == {"count": 0, "items": []}


def test_newer_item_first_within_a_group(admin, actor, clock):
    older = transfer(actor, 1, "F6-31-1-1", "F6-24-1-1")
    clock.now += timedelta(minutes=5)
    newer = transfer(actor, 2, "F6-32-1-1", "F6-25-1-1")

    body = ok(admin.get(ATTENTION))

    assert [item["order"]["code"] for item in body["items"]] == [
        newer.code,
        older.code,
    ]


def test_held_and_buried_open_the_map(admin, actor, rtg):
    client, _ = operator_on(rtg)
    wrong = transfer(actor, 1, "F5-31-1-1", "F5-24-1-1")
    ok(incident(client, wrong, "WRONG_POSITION"))

    (item,) = ok(admin.get(ATTENTION))["items"]

    assert (item["kind"], item["action"]) == ("SUSPENDED", "OPEN_MAP")
    assert item["reason"] == "Container không đúng vị trí."


def test_io_hc_suspension_from_on_facts_changed_offers_choose_slot(admin):
    """Lệnh YARD_IN giữ ô F1 bị `on_facts_changed` tạm dừng HC-5 (container thành
    reefer, F1 không phải khu reefer): hiện ở "Cần xử lý" với Chọn ô mới."""
    box = create_container(container_number(21), vgm_kg=20_000)
    order = services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.DISPATCHER,
        Slot.parse("F1-9-1-1"),
        TargetSource.MANUAL,
    ).order
    assert services.release_order(SYSTEM, order.id, order.version).released
    Container.objects.filter(pk=box.pk).update(kind="RF")

    def react() -> None:
        services.lock_container_facts(box.pk)
        services.on_facts_changed(box.pk)

    run(react)

    (item,) = ok(admin.get(ATTENTION))["items"]
    assert item["order"]["id"] == order.id
    assert item["order"]["source"] is None
    assert (item["kind"], item["action"]) == ("SUSPENDED", "CHOOSE_SLOT")
    assert item["reason"].startswith("Vi phạm HC-5")


def _queries(client: Client) -> int:
    with CaptureQueriesContext(connection) as captured:
        response = client.get(ATTENTION)
    assert response.status_code == HTTPStatus.OK
    return len(captured.captured_queries)


def _mix(actor: Actor, operator: Client, bay: int) -> None:
    """Một lệnh tạm dừng vì sự cố kèm một lệnh phụ thuộc, một lệnh bị chặn, một lệnh
    chưa có RTG, từ bay `bay`."""
    paused = transfer(actor, bay, f"F5-{bay}-1-1", f"F5-{bay + 1}-1-1")
    transfer(actor, bay + 1, f"F5-{bay + 2}-1-1", f"F5-{bay + 1}-1-2")
    ok(incident(operator, paused))
    blocked_order(actor, bay + 2, f"F4-{bay}-1-1", f"F4-{bay + 1}-1-2")
    transfer(actor, bay + 3, f"F6-{bay}-1-1", f"F6-{bay + 1}-1-1")


def test_query_count_does_not_grow_with_items(admin, actor, rtg):
    client, _ = operator_on(rtg)
    _mix(actor, client, 1)
    assert ok(admin.get(ATTENTION))["count"] == 3  # noqa: PLR2004
    small = _queries(admin)
    for bay in range(5, 37, 4):
        _mix(actor, client, bay)
    body = ok(admin.get(ATTENTION))
    assert body["count"] == 27  # noqa: PLR2004
    assert {item["kind"] for item in body["items"]} == {
        "SUSPENDED",
        "BLOCKED",
        "NO_RTG",
    }

    assert _queries(admin) == small
