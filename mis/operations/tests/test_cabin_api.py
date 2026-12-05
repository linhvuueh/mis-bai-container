"""I/O Matrix story 4.5 phần A: API cabin RTG (`GET /api/cabin/orders`,
`POST /api/work-orders/{id}/start`, `POST /api/work-orders/{id}/complete`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định ghi
thẳng bằng ORM; RTG-07 phụ trách F5, RTG-03 phụ trách F4. Container đặt vào ô qua
`yard.services.place`; lệnh dời container tạo và phát hành qua `operations.services`
(RTG theo block nguồn). Giờ máy chủ đóng băng ở 10:00 ngày 29/11/2026 (ca ngày, giờ
Việt Nam). Bất biến claim-lệnh (AD-6) kiểm sau mọi test và sau từng bước của luồng
hoàn thành.
"""

from __future__ import annotations

from datetime import datetime
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.catalog.tests.factories import schedule_with_cutoff
from mis.common.actors import user_actor
from mis.common.errors import ERROR_STATUS
from mis.common.errors import ErrorCode
from mis.common.models import IdempotencyRecord
from mis.common.permissions import PERMISSIONS
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import OrderDependency
from mis.operations.models import ShiftAssignment
from mis.operations.models import WorkOrder
from mis.operations.rules import work_order as work_order_rules
from mis.operations.rules.work_order import CabinGuard
from mis.operations.rules.work_order import CabinOutcome
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.helpers import vn
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import leaving_of
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import row
from mis.operations.tests.orders import view
from mis.yard import services as yard_services
from mis.yard.models import CLAIM_SLOT
from mis.yard.models import SlotClaim
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.identity.models import User
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db

CABIN = "/api/cabin/orders"
NOW = vn(29, 10, 0)
# Số lệnh của RTG-07 trong test đọc cabin; số lệnh kế tiếp hiện dưới lệnh hiện tại.
FIVE = 5
NEXT = 3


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


def login(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def operator_on(rtg: Equipment, shift: str = "DAY") -> tuple[Client, User]:
    """Một Lái RTG có phân công ca `shift` ngày 29/11 trên `rtg`, đã đăng nhập."""
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtg, user, NOW.date(), shift)
    return login(user), user


@pytest.fixture
def operator(rtgs) -> tuple[Client, User]:
    """Lái RTG được gán RTG-07 trong ca ngày hiện tại."""
    return operator_on(rtgs["RTG-07"])


def transfer(actor: Actor, serial: int, source: str, target: str) -> WorkOrderView:
    """Một lệnh dời container đã phát hành (RTG theo block nguồn)."""
    return move_to(
        actor,
        create(actor, placed(serial, source), target).order,
        RELEASED,
    )


def created_at(order: WorkOrderView, moment: datetime) -> None:
    WorkOrder.objects.filter(pk=order.id).update(created_at=moment)


def guard(order: WorkOrderView) -> dict[str, Any]:
    return {"target_version": order.target_version, "rtg_id": order.rtg_id}


def act(
    client: Client,
    order: WorkOrderView | int,
    action: str,
    body: dict[str, Any] | None = None,
    key: str | None = None,
):
    """POST Bắt đầu (`start`) hoặc Hoàn thành (`complete`) kèm giá trị bảo vệ."""
    order_id = order if isinstance(order, int) else order.id
    if body is None:
        assert not isinstance(order, int)
        body = guard(order)
    return client.post(
        f"/api/work-orders/{order_id}/{action}",
        data=body,
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def ok(response) -> dict[str, Any]:
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def refused(response, code: ErrorCode) -> dict[str, Any]:
    assert response.status_code == ERROR_STATUS[code], response.content
    body = response.json()
    assert body["code"] == code.value, body
    return body


def codes(body: dict[str, Any]) -> tuple[str | None, list[str]]:
    current = body["current"]
    return (
        None if current is None else current["code"],
        [item["code"] for item in body["next"]],
    )


def written() -> dict[str, Any]:
    """Mọi thứ thao tác cabin có thể ghi (để so "không đổi gì")."""
    return {
        "orders": list(WorkOrder.objects.order_by("pk").values()),
        "claims": list(SlotClaim.objects.order_by("pk").values()),
        "events": OperationEvent.objects.count(),
        "audit": AuditEntry.objects.count(),
    }


def started(client: Client, order: WorkOrderView) -> WorkOrderView:
    body = ok(act(client, order, "start"))
    assert body["outcome"] == "STARTED", body
    return view(order.id)


# ---------------------------------------------------------------------------
# Đọc cabin.
# ---------------------------------------------------------------------------


@pytest.fixture
def five(actor, rtgs) -> list[WorkOrderView]:
    """Năm lệnh dời container của RTG-07, tạo 08:00, 08:10, …, 08:40; kèm một lệnh của
    RTG-03 và một lệnh chưa phát hành của F5 (không hiện ở cabin RTG-07)."""
    orders = []
    for index in range(FIVE):
        order = transfer(
            actor,
            index + 1,
            f"F5-{31 + index}-1-1",
            f"F5-{41 + index}-1-1",
        )
        created_at(order, vn(29, 8, 10 * index))
        orders.append(order)
    transfer(actor, 10, "F4-31-1-1", "F4-41-1-1")
    create(actor, placed(11, "F5-60-1-1"), "F5-62-1-1")
    return orders


def test_io_cabin_reads_current_and_three_next_in_queue_order(operator, five):
    client, _ = operator

    body = ok(client.get(CABIN))

    assert body["rtg_code"] == "RTG-07"
    assert body["count"] == FIVE
    assert codes(body) == (five[0].code, [order.code for order in five[1 : 1 + NEXT]])
    first = five[0]
    assert body["current"] == {
        "id": first.id,
        "code": first.code,
        "kind": "TRANSFER",
        "kind_label": "Dời container",
        "status": "RELEASED",
        "status_label": "Đã phát hành",
        "container": body["current"]["container"],
        "source": {
            "code": "F5-31-1-1",
            "block_code": "F5",
            "bay": 31,
            "row": 1,
            "tier": 1,
        },
        "target": {
            "code": "F5-41-1-1",
            "block_code": "F5",
            "bay": 41,
            "row": 1,
            "tier": 1,
        },
        "target_version": first.target_version,
        "rtg_id": first.rtg_id,
        "target_source": "MANUAL",
        "priority_reason": "Tạo lúc 08:00",
        "issue": None,
        "cut_off": None,
        "sts": None,
        "started_by_me": False,
        "version": first.version,
        "target_change": None,
        "reshuffle": None,
        "reshuffled": None,
    }
    assert body["current"]["container"]["number_display"].startswith("TCXU 000001")


def test_io_in_progress_order_is_current_wherever_it_stands(operator, five):
    client, _ = operator
    third = started(client, five[2])

    body = ok(client.get(CABIN))

    assert codes(body) == (third.code, [five[0].code, five[1].code, five[3].code])
    assert body["count"] == FIVE
    assert body["current"]["status"] == "IN_PROGRESS"
    assert body["current"]["status_label"] == "Đang làm"
    assert body["current"]["started_by_me"] is True
    assert body["current"]["version"] == third.version


def test_another_operator_on_the_same_rtg_does_not_see_started_by_me(
    five,
    rtgs,
    monkeypatch,
):
    client, _ = operator_on(rtgs["RTG-07"])
    started(client, five[0])
    # Ca đêm cùng ngày, người khác trên RTG-07 (giờ máy chủ chuyển sang 19:00).
    _, night_user = operator_on(rtgs["RTG-07"], shift="NIGHT")
    freeze(monkeypatch, vn(29, 19))

    result = services.list_cabin_orders(user_actor(night_user))

    assert result.current is not None
    assert result.current.code == five[0].code
    assert result.current.started_by_me is False


def test_io_operator_without_assignment_sees_an_empty_cabin(five):
    client = login(UserFactory.create(role=Role.RTG_OPERATOR))

    assert ok(client.get(CABIN)) == {
        "rtg_code": None,
        "current": None,
        "next": [],
        "count": 0,
    }


def test_operator_of_another_shift_sees_an_empty_cabin(five, rtgs):
    client, _ = operator_on(rtgs["RTG-07"], shift="NIGHT")

    assert ok(client.get(CABIN))["rtg_code"] is None


def test_rtg_without_orders_shows_its_code_and_no_order(rtgs):
    client, _ = operator_on(rtgs["RTG-03"])

    assert ok(client.get(CABIN)) == {
        "rtg_code": "RTG-03",
        "current": None,
        "next": [],
        "count": 0,
    }


def test_load_order_carries_its_cut_off_and_suspended_order_stays_listed(
    operator,
    actor,
    rtgs,
):
    client, _ = operator
    cut_off = vn(29, 14, 20)
    visit = create_vessel_visit(voyage_no="V1", **schedule_with_cutoff(cut_off))
    box = placed(1, "F5-31-1-1", vessel_visit=visit)
    loading = create(actor, box, None, kind=OrderKind.LOAD).order
    # Lệnh xếp tàu đã phát hành (dữ liệu test, ghi thẳng: phát hành LOAD cần đủ điều
    # kiện xếp, ngoài phạm vi test này).
    WorkOrder.objects.filter(pk=loading.id).update(
        status="RELEASED",
        rtg_id=rtgs["RTG-07"].pk,
    )
    paused = transfer(actor, 2, "F5-50-1-1", "F5-52-1-1")
    move_to(actor, paused, OrderStatus.SUSPENDED)

    body = ok(client.get(CABIN))

    assert codes(body) == (loading.code, [paused.code])
    assert datetime.fromisoformat(body["current"]["cut_off"]) == cut_off
    assert body["current"]["priority_reason"] == "Cut-off còn 4 giờ 20 phút"
    assert body["next"][0]["cut_off"] is None
    assert body["next"][0]["status"] == "SUSPENDED"
    assert body["next"][0]["issue"] is not None


def _queries(client: Client) -> int:
    with CaptureQueriesContext(connection) as captured:
        response = client.get(CABIN)
    assert response.status_code == HTTPStatus.OK
    return len(captured.captured_queries)


def _released_load(actor: Actor, rtg: Equipment, serial: int, source: str, cut_off):
    """Một lệnh xếp tàu của RTG `rtg`, chuyến có cut-off `cut_off`, đã phát hành (ghi
    thẳng: phát hành LOAD cần đủ điều kiện xếp, ngoài phạm vi test này)."""
    visit = create_vessel_visit(voyage_no=f"V{serial}", **schedule_with_cutoff(cut_off))
    order = create(
        actor,
        placed(serial, source, vessel_visit=visit),
        None,
        kind=OrderKind.LOAD,
    ).order
    WorkOrder.objects.filter(pk=order.id).update(status="RELEASED", rtg_id=rtg.pk)


def _mix(actor: Actor, rtg: Equipment, bay: int, cut_off) -> None:
    """Ba lệnh của RTG-07 từ bay `bay`: dời container đã phát hành có ô đích vừa đổi
    (`target_change`, story 4.8), dời container tạm dừng (có `issue`), xếp tàu có
    cut-off; cộng một lệnh của RTG-03."""
    released = transfer(actor, bay, f"F5-{bay}-1-1", f"F5-{bay}-2-1")
    services.retarget_order(
        actor,
        released.id,
        f"F5-{bay}-3-1",
        released.version,
        "Đổi ô",
    )
    paused = transfer(actor, bay + 1, f"F5-{bay + 1}-1-1", f"F5-{bay + 1}-2-1")
    move_to(actor, paused, OrderStatus.SUSPENDED)
    _released_load(actor, rtg, bay + 2, f"F5-{bay + 2}-1-1", cut_off)
    transfer(actor, 100 + bay, f"F4-{bay}-1-1", f"F4-{bay}-2-1")


def test_query_count_does_not_grow_with_orders(operator, actor, rtgs):
    """Cả hai cỡ có đủ loại dòng: lệnh Đang làm (`started_by_me`), tạm dừng (`issue`),
    xếp tàu có chuyến (`cut_off`), đã phát hành có ô đích đổi chưa xem
    (`target_change`, story 4.8: tên người đổi lưu sẵn, không truy vấn thêm)."""
    client, _ = operator
    running = started(client, transfer(actor, 1, "F5-70-1-1", "F5-70-2-1"))
    _mix(actor, rtgs["RTG-07"], 3, vn(29, 12))
    body = ok(client.get(CABIN))
    statuses = {body["current"]["status"]} | {item["status"] for item in body["next"]}
    assert body["current"]["code"] == running.code
    assert body["current"]["started_by_me"] is True
    assert statuses == {"IN_PROGRESS", "RELEASED", "SUSPENDED"}
    assert any(item["cut_off"] for item in body["next"])
    assert any(item["issue"] for item in body["next"])
    changed = [item for item in body["next"] if item["target_change"]]
    assert changed
    assert changed[0]["target_change"]["from"].endswith("-2-1")
    small = _queries(client)
    # Thêm lệnh cùng các loại; xếp tàu mới xa cut-off nên không chen lên trước.
    for bay in range(6, 36, 3):
        _mix(actor, rtgs["RTG-07"], bay, vn(30, 12))

    assert ok(client.get(CABIN))["count"] == 1 + 3 * 11
    assert _queries(client) == small


# ---------------------------------------------------------------------------
# Bắt đầu.
# ---------------------------------------------------------------------------


def test_io_start_passes(operator, actor):
    client, user = operator
    order = transfer(actor, 1, "F5-31-2-1", "F5-41-1-1")

    body = ok(act(client, order, "start"))

    assert body["outcome"] == "STARTED"
    assert body["reason"] is None
    assert body["order"]["id"] == order.id
    assert body["order"]["status"] == "IN_PROGRESS"
    assert body["order"]["rtg_code"] == "RTG-07"
    assert body["order"]["version"] == order.version + 1
    saved = row(order)
    assert saved["status"] == "IN_PROGRESS"
    assert saved["started_by_id"] == user.pk
    assert saved["started_at"] == NOW
    assert saved["target_version"] == order.target_version
    # Vẫn giữ ô đích, container vẫn đánh dấu lấy đi.
    assert reserved_at("F5-41-1-1").holder_order_id == order.id
    assert leaving_of(placed_box(order)) == order.id
    entry = AuditEntry.objects.filter(object_id=order.id).latest("pk")
    assert entry.action == "WORK_ORDER_START"
    assert entry.actor_id == user.pk
    assert entry.before["status"] == "RELEASED"
    assert entry.before["started_by"] is None
    assert entry.after["status"] == "IN_PROGRESS"
    assert entry.after["started_by"] == user.pk
    assert entry.after["started_at"] == NOW.isoformat()


def placed_box(order: WorkOrderView) -> Container:
    return Container.objects.get(pk=order.container_id)


def test_io_start_of_a_buried_container_suspends_the_order(operator, actor):
    client, user = operator
    order = transfer(actor, 1, "F5-31-2-1", "F5-41-1-1")
    # Một container vừa được đặt lên trên (ghi thẳng: lần đặt qua `yard` bị HC-2 chặn vì
    # container phía dưới đang chờ rời).
    create_claim(create_container(container_number(2)), "F5-31-2-2")

    body = ok(act(client, order, "start"))

    assert body["outcome"] == "SUSPENDED"
    assert body["reason"] == {"code": "BURIED", "message": "Container đang bị đè"}
    assert body["order"]["status"] == "SUSPENDED"
    saved = row(order)
    assert saved["status"] == "SUSPENDED"
    assert saved["suspended_from"] == "RELEASED"
    assert [reason["code"] for reason in saved["suspend_reasons"]] == ["BURIED"]
    assert saved["started_by_id"] is None
    # Tạm dừng vẫn giữ ô đích.
    assert reserved_at("F5-41-1-1").holder_order_id == order.id
    entry = AuditEntry.objects.filter(object_id=order.id).latest("pk")
    assert entry.action == "WORK_ORDER_SUSPEND"
    assert entry.actor_id == user.pk
    assert not AuditEntry.objects.filter(action="WORK_ORDER_START").exists()


def test_io_start_waits_for_the_order_it_depends_on(operator, actor):
    client, _ = operator
    below = transfer(actor, 1, "F5-31-1-1", "F5-41-1-1")
    above = transfer(actor, 2, "F5-32-1-1", "F5-41-1-2")
    before = written()

    body = refused(act(client, above, "start"), ErrorCode.ORDER_WAITING)

    assert body["message"] == f"Chờ lệnh {below.code} hoàn thành trước."
    assert written() == before

    # Lệnh phía dưới làm xong: lệnh phía trên bắt đầu được.
    below = started(client, below)
    ok(act(client, below, "complete"))
    assert_claims_match_orders()
    assert started(client, above).status is OrderStatus.IN_PROGRESS


@pytest.mark.parametrize("field", ["target_version", "rtg_id"])
@pytest.mark.parametrize("action", ["start", "complete"])
def test_io_changed_target_is_target_changed_and_writes_nothing(
    operator,
    actor,
    rtgs,
    field,
    action,
):
    client, _ = operator
    order = transfer(actor, 1, "F5-31-2-1", "F5-41-1-1")
    if action == "complete":
        order = started(client, order)
    stale = guard(order)
    stale[field] = (
        order.target_version - 1 if field == "target_version" else rtgs["RTG-03"].pk
    )
    before = written()

    refused(act(client, order, action, stale), ErrorCode.TARGET_CHANGED)

    assert written() == before


def test_start_while_the_rtg_works_another_order_is_refused(operator, actor):
    client, _ = operator
    running = started(client, transfer(actor, 1, "F5-31-2-1", "F5-41-1-1"))
    order = transfer(actor, 2, "F5-32-2-1", "F5-42-1-1")
    before = written()

    body = refused(act(client, order, "start"), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == (
        f"RTG-07 đang làm lệnh {running.code}. Hoàn thành lệnh đó trước."
    )
    assert written() == before

    # Lệnh kia xong thì bắt đầu được.
    ok(act(client, running, "complete"))
    assert started(client, order).status is OrderStatus.IN_PROGRESS


def test_cancelled_dependency_no_longer_blocks_start(operator, actor):
    client, _ = operator
    served = transfer(actor, 1, "F5-31-1-1", "F5-41-1-1")
    order = transfer(actor, 2, "F5-32-1-1", "F5-42-1-1")
    # Cạnh RESHUFFLE (Epic 5) ghi thẳng: khác cạnh STACK, nó còn lại sau khi hủy.
    OrderDependency.objects.create(
        order_id=order.id,
        depends_on_id=served.id,
        cause="RESHUFFLE",
    )
    refused(act(client, order, "start"), ErrorCode.ORDER_WAITING)

    services.cancel_order(actor, served.id, view(served.id).version, "Đổi kế hoạch")

    assert OrderDependency.objects.filter(order_id=order.id).exists()
    assert started(client, order).status is OrderStatus.IN_PROGRESS


def test_start_resent_with_the_same_key_returns_the_first_response(operator, actor):
    client, _ = operator
    order = transfer(actor, 1, "F5-31-2-1", "F5-41-1-1")
    key = str(uuid4())
    first = ok(act(client, order, "start", key=key))
    assert first["outcome"] == "STARTED"
    after = written()

    again = act(client, order, "start", key=key)

    assert again.status_code == HTTPStatus.OK
    assert again.json() == first
    assert written() == after


def test_suspended_start_resent_with_the_same_key_returns_the_first_response(
    operator,
    actor,
):
    client, _ = operator
    order = transfer(actor, 1, "F5-31-2-1", "F5-41-1-1")
    above = create_claim(create_container(container_number(2)), "F5-31-2-2")
    key = str(uuid4())
    first = ok(act(client, order, "start", key=key))
    assert first["outcome"] == "SUSPENDED"
    assert first["reason"]["code"] == "BURIED"
    # Container phía trên đã được nhấc đi: lần gửi lại vẫn nhận đúng phản hồi lần đầu.
    above.delete()
    after = written()

    again = act(client, order, "start", key=key)

    assert again.status_code == HTTPStatus.OK
    assert again.json() == first
    assert written() == after


@pytest.mark.parametrize("action", ["start", "complete"])
def test_missing_idempotency_key_is_422(operator, actor, action):
    client, _ = operator
    order = transfer(actor, 1, "F5-31-2-1", "F5-41-1-1")
    if action == "complete":
        order = started(client, order)
    before = written()

    response = client.post(
        f"/api/work-orders/{order.id}/{action}",
        data=guard(order),
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["code"] == ErrorCode.VALIDATION_ERROR.value
    assert "Idempotency-Key" in body["fields"]
    assert written() == before


def test_start_of_an_order_not_released_is_invalid_transition(operator, actor):
    client, _ = operator
    order = started(client, transfer(actor, 1, "F5-31-2-1", "F5-41-1-1"))
    before = written()

    body = refused(act(client, order, "start"), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == (
        "Lệnh đang ở trạng thái Đang làm, không chuyển sang Đang làm được."
    )
    assert written() == before


def test_missing_order_is_not_found(operator):
    client, _ = operator
    body = {"target_version": 1, "rtg_id": 1}

    assert act(client, 999_999_999, "start", body).status_code == HTTPStatus.NOT_FOUND
    assert act(client, 999_999_999, "complete", body).status_code == (
        HTTPStatus.NOT_FOUND
    )


@pytest.mark.parametrize("body", [{}, {"target_version": "1", "rtg_id": 1}])
def test_bad_body_is_422(operator, actor, body):
    client, _ = operator
    order = transfer(actor, 1, "F5-31-2-1", "F5-41-1-1")

    response = act(client, order, "start", body)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert row(order)["status"] == "RELEASED"


# ---------------------------------------------------------------------------
# Hoàn thành.
# ---------------------------------------------------------------------------


def test_io_complete_moves_the_container_and_logs_one_move_event(operator, actor, rtgs):
    client, user = operator
    order = started(client, transfer(actor, 1, "F5-31-2-1", "F5-41-1-1"))
    assert_claims_match_orders()
    events = OperationEvent.objects.count()

    body = ok(act(client, order, "complete"))

    assert body["outcome"] == "DONE"
    assert body["reason"] is None
    assert body["order"]["status"] == "DONE"
    assert body["order"]["target"]["code"] == "F5-41-1-1"
    saved = row(order)
    assert saved["status"] == "DONE"
    assert saved["version"] == order.version + 1
    assert saved["started_by_id"] == user.pk
    # Container ở ô đích, giữ chỗ đã thành chiếm ô.
    claim = SlotClaim.objects.get(container_id=order.container_id)
    assert claim.kind == "OCCUPIED"
    assert CLAIM_SLOT.to_slot(claim, claim.block.code) == S("F5-41-1-1")
    assert claim.leaving_order_id is None
    assert not SlotClaim.objects.filter(kind="RESERVED").exists()
    assert yard_services.occupied_slots([order.container_id]) == {
        order.container_id: S("F5-41-1-1"),
    }
    assert OperationEvent.objects.count() == events + 1
    event = OperationEvent.objects.latest("pk")
    assert (
        event.kind,
        event.cause,
        event.order_id,
        event.order_kind,
        event.equipment_id,
        event.suggestion_source,
        event.src_block_code,
        event.dst_block_code,
        event.actor_id,
    ) == (
        "MOVE",
        "ORDER",
        order.id,
        "TRANSFER",
        rtgs["RTG-07"].pk,
        "MANUAL",
        "F5",
        "F5",
        user.pk,
    )
    entry = AuditEntry.objects.filter(object_id=order.id).latest("pk")
    assert entry.action == "WORK_ORDER_COMPLETE"
    assert entry.before["status"] == "IN_PROGRESS"
    assert entry.after["status"] == "DONE"
    assert_claims_match_orders()
    # Lệnh đã xong không còn ở cabin.
    assert ok(client.get(CABIN))["count"] == 0


def test_io_complete_resent_with_the_same_key_returns_the_first_response(
    operator,
    actor,
):
    client, _ = operator
    order = started(client, transfer(actor, 1, "F5-31-2-1", "F5-41-1-1"))
    key = str(uuid4())
    first = ok(act(client, order, "complete", key=key))
    after = written()

    again = act(client, order, "complete", key=key)

    assert again.status_code == HTTPStatus.OK
    assert again.json() == first
    assert written() == after


def test_io_failure_after_the_move_writes_nothing(operator, actor, monkeypatch):
    client, _ = operator
    order = started(client, transfer(actor, 1, "F5-31-2-1", "F5-41-1-1"))
    before = written()
    real = yard_services.move

    def move_then_fail(*args, **kwargs):
        real(*args, **kwargs)
        msg = "Lỗi giả lập sau yard.move"
        raise RuntimeError(msg)

    monkeypatch.setattr(yard_services, "move", move_then_fail)
    key = str(uuid4())

    with pytest.raises(RuntimeError, match=r"Lỗi giả lập sau yard.move"):
        act(client, order, "complete", key=key)

    # Không còn gì: claim giữ chỗ, container ở ô nguồn đang chờ rời, không sự kiện,
    # trạng thái và nhật ký như cũ, không bản ghi Idempotency-Key.
    assert written() == before
    assert reserved_at("F5-41-1-1").holder_order_id == order.id
    assert yard_services.occupied_slots([order.container_id]) == {
        order.container_id: S("F5-31-2-1"),
    }
    assert row(order)["status"] == "IN_PROGRESS"
    assert not IdempotencyRecord.objects.filter(key=key).exists()
    assert_claims_match_orders()

    # Gửi lại cùng key khi hết lỗi: chạy lại từ đầu và hoàn thành.
    monkeypatch.setattr(yard_services, "move", real)
    assert ok(act(client, order, "complete", key=key))["outcome"] == "DONE"


def test_complete_of_an_order_not_in_progress_is_invalid_transition(operator, actor):
    client, _ = operator
    order = transfer(actor, 1, "F5-31-2-1", "F5-41-1-1")
    before = written()

    body = refused(act(client, order, "complete"), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == (
        "Lệnh đang ở trạng thái Đã phát hành, không chuyển sang Hoàn thành được."
    )
    assert written() == before


def test_reshuffle_completes_at_the_cabin_with_a_move_event(operator, actor, rtgs):
    """Story 5.6: lệnh Đảo chuyển hoàn thành ở cabin qua `yard.move`, sự kiện `MOVE`
    `cause = ORDER`, `order_kind = RESHUFFLE` (đếm được cho KPI)."""
    client, _ = operator
    order = move_to(
        actor,
        create(actor, placed(1, "F5-31-2-1"), "F5-41-1-1", OrderKind.RESHUFFLE).order,
        RELEASED,
    )
    order = started(client, order)

    body = ok(act(client, order, "complete"))

    assert body["outcome"] == "DONE"
    assert row(order)["status"] == "DONE"
    assert yard_services.occupied_slots([order.container_id]) == {
        order.container_id: S("F5-41-1-1"),
    }
    event = OperationEvent.objects.latest("pk")
    assert (event.kind, event.cause, event.order_id, event.order_kind) == (
        "MOVE",
        "ORDER",
        order.id,
        "RESHUFFLE",
    )
    assert event.equipment_id == rtgs["RTG-07"].pk
    assert_claims_match_orders()


def test_unsupported_kind_does_not_complete_at_the_cabin(operator, actor, monkeypatch):
    """Loại ngoài `COMPLETABLE_KINDS`: 409, không ghi gì. Từ story 6.5 mọi loại đều
    hoàn thành được, nên test bỏ Xếp tàu khỏi tập để thử câu 409."""
    monkeypatch.setattr(
        work_order_rules,
        "COMPLETABLE_KINDS",
        work_order_rules.COMPLETABLE_KINDS - {OrderKind.LOAD},
    )
    client, _ = operator
    box = placed(1, "F5-31-2-1", seal_no="SL-01", customs_status="CLEARED")
    order = move_to(actor, create(actor, box, None, OrderKind.LOAD).order, RELEASED)
    order = started(client, order)
    before = written()

    body = refused(act(client, order, "complete"), ErrorCode.INVALID_TRANSITION)

    assert body["message"] == (
        "Lệnh Xếp tàu chưa hoàn thành được ở cabin; hiện chỉ hỗ trợ lệnh Dỡ tàu, "
        "Hạ bãi, Lấy ra, Đảo chuyển và Dời container."
    )
    assert written() == before


def test_io_starter_completes_after_the_shift_changed(actor, rtgs, monkeypatch):
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtgs["RTG-07"], user, NOW.date())
    order = transfer(actor, 1, "F5-31-2-1", "F5-41-1-1")
    order = services.start_order(
        user_actor(user),
        order.id,
        CabinGuard(target_version=order.target_version, rtg_id=order.rtg_id),
    )
    order = view(order.order.id)
    # Hết ca ngày; ca đêm RTG-07 giao cho người khác, người đã bắt đầu không còn phân
    # công nào.
    freeze(monkeypatch, vn(29, 19))
    night = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtgs["RTG-07"], night, NOW.date(), "NIGHT")

    result = services.complete_order(
        user_actor(user),
        order.id,
        CabinGuard(target_version=order.target_version, rtg_id=order.rtg_id),
    )

    assert result.outcome is CabinOutcome.DONE
    assert row(order)["status"] == "DONE"


def test_current_assignment_holder_completes_an_order_someone_else_started(
    actor,
    rtgs,
):
    day, _ = operator_on(rtgs["RTG-07"])
    order = started(day, transfer(actor, 1, "F5-31-2-1", "F5-41-1-1"))
    holder = UserFactory.create(role=Role.RTG_OPERATOR)
    # Bỏ phân công của người bắt đầu, giao RTG-07 cho người khác trong cùng ca.
    ShiftAssignment.objects.filter(rtg=rtgs["RTG-07"]).delete()
    make_assignment(rtgs["RTG-07"], holder, NOW.date())

    assert ok(act(login(holder), order, "complete"))["outcome"] == "DONE"


# ---------------------------------------------------------------------------
# Quyền.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["start", "complete"])
def test_io_operator_of_another_rtg_is_denied(operator, actor, rtgs, action):
    client, _ = operator
    order = transfer(actor, 1, "F5-31-2-1", "F5-41-1-1")
    if action == "complete":
        order = started(client, order)
    other, _ = operator_on(rtgs["RTG-03"])
    stranger = login(UserFactory.create(role=Role.RTG_OPERATOR))
    before = written()

    for client_ in (other, stranger):
        body = refused(act(client_, order, action), ErrorCode.PERMISSION_DENIED)
        assert body["message"] == "Lệnh này không thuộc RTG của bạn trong ca hiện tại."

    assert written() == before


@pytest.mark.parametrize(
    "role",
    [Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.CUSTOMER],
    ids=str,
)
def test_io_other_roles_are_denied(actor, role):
    order = transfer(actor, 1, "F5-31-2-1", "F5-41-1-1")
    client = login(UserFactory.create(role=role))
    before = written()

    for response in (
        client.get(CABIN),
        act(client, order, "start"),
        act(client, order, "complete"),
    ):
        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == ErrorCode.PERMISSION_DENIED.value

    assert written() == before


def test_matrix_rows_are_rtg_operator_only():
    for operation_id in (
        "list_cabin_orders",
        "start_work_order",
        "complete_work_order",
    ):
        assert PERMISSIONS[operation_id] == frozenset({Role.RTG_OPERATOR})
