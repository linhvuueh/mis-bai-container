"""I/O Matrix story 4.11 phần A: hoàn tác "Hoàn thành" ở cabin
(`POST /api/work-orders/{id}/undo`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định ghi
thẳng bằng ORM; RTG-07 phụ trách F5. Lệnh dời container tạo và phát hành qua
`operations.services`, Bắt đầu/Hoàn thành/Hoàn tác qua API cabin.

Đồng hồ: giờ Python (`clock.now()`) đóng băng; giờ CSDL `mis_now()` (giờ bắt đầu
transaction, đứng yên cả test vì test chạy trong một transaction) dời bằng setting
`mis.sim_now` của phiên. `at()` đặt cả hai cùng lúc, để `occurred_at` của "Hoàn thành"
và `changed_at` của các lần ghi sau tách nhau như ngoài đời. Bất biến claim-lệnh (AD-6)
kiểm sau mọi test.
"""

from __future__ import annotations

from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.db import connection
from django.test import Client

from mis.audit.models import SOURCE_SLOT
from mis.audit.models import TARGET_SLOT
from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import ERROR_STATUS
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.permissions import PERMISSIONS
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import OrderDependency
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import DependencyCause
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.helpers import vn
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import row
from mis.operations.tests.orders import view
from mis.reporting import services as reporting_services
from mis.reporting.rules.kpi import KpiFilter
from mis.yard import services as yard_services
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from mis.catalog.models import Equipment
    from mis.common.actors import Actor
    from mis.identity.models import User
    from mis.operations.services import WorkOrderView
    from mis.operations.tests.helpers import Clock

pytestmark = pytest.mark.django_db

NOW = vn(29, 10, 0)
WINDOW = 300


class Time:
    """Giờ Python và giờ CSDL của test, dời cùng nhau."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    def at(self, moment: datetime) -> datetime:
        self.clock.now = moment
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT set_config('mis.sim_now', %s, false)",
                [moment.isoformat()],
            )
        return moment

    def later(self, seconds: float) -> datetime:
        return self.at(self.clock.now + timedelta(seconds=seconds))


@pytest.fixture(autouse=True)
def time(db, settings, monkeypatch) -> Time:
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_UNDO_WINDOW_SECONDS = WINDOW
    clock = Time(freeze(monkeypatch, NOW))
    clock.at(NOW)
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


def login(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def operator_on(rtg: Equipment, shift: str = "DAY") -> tuple[Client, User]:
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtg, user, NOW.date(), shift)
    return login(user), user


@pytest.fixture
def operator(rtg) -> tuple[Client, User]:
    return operator_on(rtg)


def guard(order: WorkOrderView) -> dict[str, Any]:
    return {"target_version": order.target_version, "rtg_id": order.rtg_id}


def post(client: Client, order: WorkOrderView, action: str, key: str | None = None):
    body = None if action == "undo" else guard(order)
    return client.post(
        f"/api/work-orders/{order.id}/{action}",
        data=body if body is not None else {},
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def ok(response) -> dict[str, Any]:
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def refused(response, code: ErrorCode = ErrorCode.UNDO_NOT_ALLOWED) -> str:
    assert response.status_code == ERROR_STATUS[code], response.content
    body = response.json()
    assert body["code"] == code.value, body
    return body["message"]


def written() -> dict[str, Any]:
    return {
        "orders": list(WorkOrder.objects.order_by("pk").values()),
        "claims": list(SlotClaim.objects.order_by("pk").values()),
        "events": OperationEvent.objects.count(),
        "audit": AuditEntry.objects.count(),
    }


def released(
    actor: Actor,
    serial: int,
    source: str,
    target: str,
    kind: OrderKind = OrderKind.TRANSFER,
) -> WorkOrderView:
    return move_to(
        actor,
        create(actor, placed(serial, source), target, kind).order,
        RELEASED,
    )


def done(client: Client, order: WorkOrderView) -> WorkOrderView:
    """Bắt đầu rồi Hoàn thành qua API cabin (ở giờ hiện tại của test)."""
    assert ok(post(client, order, "start"))["outcome"] == "STARTED"
    order = view(order.id)
    assert ok(post(client, order, "complete"))["outcome"] == "DONE"
    return view(order.id)


def slot_of(order: WorkOrderView) -> str:
    return str(yard_services.occupied_slots([order.container_id])[order.container_id])


# ---------------------------------------------------------------------------
# Hoàn tác đạt.
# ---------------------------------------------------------------------------


def test_io_undo_passes_and_restores_the_order_as_before_complete(
    operator,
    actor,
    rtg,
    time,
):
    client, user = operator
    order = released(actor, 1, "F5-31-2-1", "F5-26-1-1")
    assert ok(post(client, order, "start"))["outcome"] == "STARTED"
    started = view(order.id)
    before_complete = row(started)
    assert ok(post(client, started, "complete"))["outcome"] == "DONE"
    original = OperationEvent.objects.latest("pk")
    finished = view(order.id)
    time.later(10)

    body = ok(post(client, finished, "undo"))

    assert set(body) == {"order"}
    assert body["order"]["status"] == "IN_PROGRESS"
    assert body["order"]["target"]["code"] == "F5-26-1-1"
    saved = row(finished)
    assert saved["status"] == "IN_PROGRESS"
    assert saved["version"] == finished.version + 1
    # Ô đích, phiên bản ô đích, người và lúc bắt đầu như trước khi hoàn thành.
    for field in (
        "target_block_id",
        "target_bay",
        "target_row",
        "target_tier",
        "target_version",
        "target_source",
        "started_by_id",
        "started_at",
        "rtg_id",
    ):
        assert saved[field] == before_complete[field], field
    # Container về ô nguồn, ô nguồn đánh dấu lệnh lấy đi, ô đích giữ chỗ lại.
    assert slot_of(finished) == "F5-31-2-1"
    claim = SlotClaim.objects.get(container_id=order.container_id, kind="OCCUPIED")
    assert claim.leaving_order_id == order.id
    reserved = reserved_at("F5-26-1-1")
    assert reserved is not None
    assert reserved.holder_order_id == order.id
    assert (
        SlotClaim.objects.filter(holder_order_id=order.id, kind="RESERVED").count() == 1
    )
    # Một sự kiện bù trỏ sự kiện gốc; sự kiện gốc giữ nguyên.
    event = OperationEvent.objects.latest("pk")
    assert event.pk == original.pk + 1
    assert (
        event.kind,
        event.cause,
        event.reverses_id,
        event.order_id,
        event.order_kind,
        event.equipment_id,
        event.suggestion_source,
        event.actor_id,
        str(SOURCE_SLOT.to_slot(event, event.src_block_code)),
        str(TARGET_SLOT.to_slot(event, event.dst_block_code)),
    ) == (
        "MOVE",
        "UNDO",
        original.pk,
        order.id,
        "TRANSFER",
        rtg.pk,
        "MANUAL",
        user.pk,
        "F5-26-1-1",
        "F5-31-2-1",
    )
    assert OperationEvent.objects.get(pk=original.pk).cause == "ORDER"
    entry = AuditEntry.objects.filter(object_id=order.id).latest("pk")
    assert entry.action == "WORK_ORDER_UNDO"
    assert entry.actor_id == user.pk
    assert entry.before["status"] == "DONE"
    assert entry.after["status"] == "IN_PROGRESS"
    assert entry.after["reverses_id"] == original.pk
    assert entry.after["target_version"] == before_complete["target_version"]
    # Lệnh quay lại cabin là lệnh hiện tại.
    cabin = ok(client.get("/api/cabin/orders"))
    assert cabin["current"]["code"] == order.code
    assert cabin["current"]["status"] == "IN_PROGRESS"


def test_io_complete_again_with_the_old_target_version_after_undo(
    operator,
    actor,
    time,
):
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(5)
    ok(post(client, order, "undo"))
    again = view(order.id)
    assert again.target_version == order.target_version

    body = ok(post(client, again, "complete"))

    assert body["outcome"] == "DONE"
    assert slot_of(order) == "F5-26-1-1"
    claim = SlotClaim.objects.get(container_id=order.container_id, kind="OCCUPIED")
    assert claim.leaving_order_id is None


def test_io_complete_undo_complete_undo_reverses_the_latest_complete(
    operator,
    actor,
    time,
):
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(5)
    ok(post(client, order, "undo"))
    time.later(5)
    ok(post(client, view(order.id), "complete"))
    second = OperationEvent.objects.latest("pk")
    time.later(5)

    ok(post(client, view(order.id), "undo"))

    undo_events = OperationEvent.objects.filter(cause="UNDO").order_by("pk")
    assert [event.reverses_id for event in undo_events][-1] == second.pk
    assert undo_events.count() == 2  # noqa: PLR2004
    assert len({event.reverses_id for event in undo_events}) == 2  # noqa: PLR2004
    assert row(order)["status"] == "IN_PROGRESS"
    assert slot_of(order) == "F5-31-2-1"


def test_reshuffle_is_undone_like_a_transfer(operator, actor, time):
    client, _ = operator
    order = done(
        client,
        released(actor, 1, "F5-31-2-1", "F5-26-1-1", OrderKind.RESHUFFLE),
    )
    time.later(3)

    body = ok(post(client, order, "undo"))

    assert body["order"]["status"] == "IN_PROGRESS"
    assert slot_of(order) == "F5-31-2-1"
    assert OperationEvent.objects.latest("pk").order_kind == "RESHUFFLE"


def test_io_resent_with_the_same_key_returns_the_first_response(operator, actor, time):
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(10)
    key = str(uuid4())
    first = ok(post(client, order, "undo", key=key))
    after = written()

    again = post(client, order, "undo", key=key)

    assert again.status_code == HTTPStatus.OK
    assert again.json() == first
    assert written() == after


def test_undo_body_is_ignored(operator, actor, time):
    """Không cần body; gửi `{}` hay không gửi gì đều như nhau."""
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(1)

    response = client.post(
        f"/api/work-orders/{order.id}/undo",
        headers={"Idempotency-Key": str(uuid4())},
    )

    assert ok(response)["order"]["status"] == "IN_PROGRESS"


# ---------------------------------------------------------------------------
# Từ chối: 409 UNDO_NOT_ALLOWED, lệnh giữ DONE, không ghi gì.
# ---------------------------------------------------------------------------


def assert_refused(client: Client, order: WorkOrderView, message: str) -> None:
    before = written()
    key = str(uuid4())
    assert refused(post(client, order, "undo", key=key)) == message
    assert written() == before
    assert row(order)["status"] == "DONE"
    # Gửi lại cùng key: vẫn 409 như lần đầu, không ghi gì.
    assert refused(post(client, order, "undo", key=key)) == message
    assert written() == before


def test_io_window_passed(operator, actor, time):
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(WINDOW)
    assert ok(post(client, order, "undo"))["order"]["status"] == "IN_PROGRESS"

    time.later(1)
    ok(post(client, view(order.id), "complete"))
    time.later(WINDOW + 1)

    assert_refused(client, view(order.id), "Đã quá thời gian hoàn tác.")


def test_io_another_operator_of_the_same_rtg_is_refused(operator, actor, rtg, time):
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    night, _ = operator_on(rtg, "NIGHT")
    time.later(10)

    assert_refused(night, order, "Chỉ người đã hoàn thành lệnh mới hoàn tác được.")


def test_io_target_stack_changed_after(operator, actor, time):
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(5)
    # Lệnh khác hoàn thành vào ô ngay trên ô đích.
    other = done(client, released(actor, 2, "F5-33-1-1", "F5-26-1-2"))
    time.later(5)

    assert_refused(
        client,
        order,
        f"Đã có thao tác khác với container {placed_number(order)}, hoặc ở chồng "
        "F5-31-2 hay F5-26-1, sau khi hoàn thành; không hoàn tác được.",
    )
    assert other.status is OrderStatus.DONE


def placed_number(order: WorkOrderView) -> str:
    return (
        WorkOrder.objects.select_related("container").get(pk=order.id).container.number
    )


def test_io_source_stack_changed_after(operator, actor, time):
    """Container dưới ô nguồn bị dời khỏi chồng nguồn sau khi hoàn thành."""
    client, _ = operator
    below = placed(2, "F5-31-2-1")
    order = done(client, released(actor, 1, "F5-31-2-2", "F5-26-1-1"))
    time.later(5)
    done(client, move_to(actor, create(actor, below, "F5-30-1-1").order, RELEASED))
    time.later(5)

    message = refused(post(client, order, "undo"))
    assert message.startswith("Đã có thao tác khác")
    assert row(order)["status"] == "DONE"


def test_io_new_order_for_the_container_after(operator, actor, time):
    """Lệnh mới cho container (đánh dấu lấy đi, giữ chỗ ở chồng khác): không sự kiện,
    chỉ claim đổi."""
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(5)
    box = WorkOrder.objects.get(pk=order.id).container
    create(actor, box, "F5-35-1-1")
    time.later(5)

    assert_refused(
        client,
        order,
        "Chồng F5-31-2 hoặc F5-26-1 đã đổi (giữ chỗ, đánh dấu lấy đi) sau khi hoàn "
        "thành; không hoàn tác được.",
    )


def test_io_new_reservation_at_the_source_after(operator, actor, time):
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(5)
    released(actor, 2, "F5-33-1-1", "F5-31-2-1")
    time.later(5)

    message = refused(post(client, order, "undo"))
    assert message.startswith("Chồng F5-31-2 hoặc F5-26-1 đã đổi")
    assert row(order)["status"] == "DONE"


def test_io_reservation_resting_on_the_target(operator, actor, time):
    """Lệnh khác giữ ô ngay trên ô đích từ trước khi hoàn thành (cạnh STACK): dời
    container đi sẽ để giữ chỗ đó lơ lửng."""
    client, _ = operator
    order = released(actor, 1, "F5-31-2-1", "F5-26-1-1")
    above = released(actor, 2, "F5-33-1-1", "F5-26-1-2")
    order = done(client, order)
    time.later(5)

    assert_refused(
        client,
        order,
        "Ô phía trên F5-26-1-1 đã có container hoặc được giữ chỗ; không hoàn tác được.",
    )
    assert reserved_at("F5-26-1-2").holder_order_id == above.id


def test_io_order_waiting_on_it_already_started(operator, actor, time):
    """Lệnh đảo chuyển đã xong và lệnh nó phục vụ đã bắt đầu."""
    client, _ = operator
    reshuffle = done(
        client,
        released(actor, 1, "F5-31-2-1", "F5-26-1-1", OrderKind.RESHUFFLE),
    )
    served = released(actor, 2, "F5-33-1-1", "F5-30-1-1")
    OrderDependency.objects.create(
        order_id=served.id,
        depends_on_id=reshuffle.id,
        cause=DependencyCause.RESHUFFLE.value,
    )
    assert ok(post(client, served, "start"))["outcome"] == "STARTED"
    time.later(5)

    assert_refused(
        client,
        reshuffle,
        f"Lệnh {served.code} chờ lệnh này đã bắt đầu; không hoàn tác được.",
    )


def test_io_rtg_already_started_another_order(operator, actor, rtg, time):
    """Sau "Hoàn thành" lái RTG đã "Bắt đầu" lệnh khác: một RTG chỉ một lệnh đang làm."""
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    other = released(actor, 2, "F5-33-1-1", "F5-30-1-1")
    assert ok(post(client, other, "start"))["outcome"] == "STARTED"
    time.later(5)

    assert_refused(
        client,
        order,
        f"{rtg.code} đang làm lệnh {other.code}; không hoàn tác được.",
    )
    assert row(other)["status"] == "IN_PROGRESS"


@pytest.mark.parametrize("code", [ErrorCode.HC_VIOLATION, ErrorCode.SLOT_TAKEN])
def test_old_target_not_reserved_again_rolls_back_the_compensating_move(
    operator,
    actor,
    time,
    monkeypatch,
    code,
):
    """Giữ lại ô đích cũ không đạt: 409 `UNDO_NOT_ALLOWED`, `MOVE` bù cũng bị bỏ."""
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(5)
    message = "Ô F5-26-1-1 không giữ được."

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise DomainError(code, message)

    monkeypatch.setattr(yard_services, "reserve", refuse)

    assert_refused(client, order, message)
    assert slot_of(order) == "F5-26-1-1"


def test_order_waiting_on_it_but_not_started_does_not_block(operator, actor, time):
    client, _ = operator
    reshuffle = done(
        client,
        released(actor, 1, "F5-31-2-1", "F5-26-1-1", OrderKind.RESHUFFLE),
    )
    served = released(actor, 2, "F5-33-1-1", "F5-30-1-1")
    OrderDependency.objects.create(
        order_id=served.id,
        depends_on_id=reshuffle.id,
        cause=DependencyCause.RESHUFFLE.value,
    )
    time.later(5)

    ok(post(client, reshuffle, "undo"))

    # Lệnh đảo lại Đang làm: cạnh phụ thuộc còn, lệnh được phục vụ chưa bắt đầu được.
    assert OrderDependency.objects.filter(
        order_id=served.id,
        depends_on_id=reshuffle.id,
    ).exists()
    message = refused(post(client, served, "start"), ErrorCode.INVALID_TRANSITION)
    assert (
        message == f"RTG-07 đang làm lệnh {reshuffle.code}. Hoàn thành lệnh đó trước."
    )


@pytest.mark.parametrize(
    "kind",
    [OrderKind.YARD_IN, OrderKind.YARD_OUT, OrderKind.DISCHARGE, OrderKind.LOAD],
    ids=str,
)
def test_io_other_kinds_are_not_undone(operator, actor, time, kind):
    """Lệnh hoàn thành bằng PLACE/REMOVE không hoàn tác ở v1 (loại lệnh kiểm trước sự
    kiện gốc: đổi loại bằng ORM là đủ)."""
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    WorkOrder.objects.filter(pk=order.id).update(kind=kind.value)
    time.later(5)

    assert_refused(client, order, "Loại lệnh này không hoàn tác được ở cabin.")


def test_io_order_not_done_or_already_undone(operator, actor, time):
    client, _ = operator
    pending = released(actor, 2, "F5-33-1-1", "F5-30-1-1")
    before = written()
    assert refused(post(client, pending, "undo")) == (
        "Lệnh đang ở trạng thái Đã phát hành; chỉ hoàn tác được lệnh vừa Hoàn thành."
    )
    assert written() == before

    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(5)
    ok(post(client, order, "undo"))
    after = written()

    assert refused(post(client, order, "undo")) == (
        "Lệnh đang ở trạng thái Đang làm; chỉ hoàn tác được lệnh vừa Hoàn thành."
    )
    assert written() == after


def test_missing_order_is_not_found(operator):
    client, _ = operator
    response = client.post(
        "/api/work-orders/999999999/undo",
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == HTTPStatus.NOT_FOUND


def test_missing_idempotency_key_is_422(operator, actor, time):
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    before = written()

    response = client.post(f"/api/work-orders/{order.id}/undo")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert written() == before


@pytest.mark.parametrize(
    "role",
    [Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.CUSTOMER],
    ids=str,
)
def test_io_other_roles_are_denied(operator, actor, time, role):
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    other = login(UserFactory.create(role=role))
    before = written()

    response = post(other, order, "undo")

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == ErrorCode.PERMISSION_DENIED.value
    assert written() == before


def test_matrix_row_is_rtg_operator_only():
    assert PERMISSIONS["undo_work_order"] == frozenset({Role.RTG_OPERATOR})


def test_undo_service_refuses_a_system_actor(operator, actor, time):
    """Tác nhân không phải người (SYSTEM) không phải người đã hoàn thành."""
    client, _ = operator
    order = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(1)

    with pytest.raises(DomainError) as caught:
        services.undo_order(SYSTEM, order.id)

    assert caught.value.code is ErrorCode.UNDO_NOT_ALLOWED


# ---------------------------------------------------------------------------
# KPI (story 8.1) với cặp sự kiện gốc + bù thật.
# ---------------------------------------------------------------------------


def test_kpi_does_not_count_the_undone_pair(operator, actor, time):
    client, _ = operator
    kept = done(client, released(actor, 2, "F5-33-1-1", "F5-30-1-1"))
    undone = done(client, released(actor, 1, "F5-31-2-1", "F5-26-1-1"))
    time.later(5)
    ok(post(client, undone, "undo"))
    kpi_filter = KpiFilter(start=NOW - timedelta(hours=1), end=NOW + timedelta(hours=1))

    lifts = reporting_services._lifts(  # noqa: SLF001
        kpi_filter,
        reporting_services._scope(kpi_filter),  # noqa: SLF001
    )

    assert [lift.order_kind for lift in lifts] == ["TRANSFER"]
    assert reporting_services.reshuffle_rate_kpi(kpi_filter).sample_size == 1
    assert (
        sum(bucket.count for bucket in reporting_services.hourly_moves(kpi_filter)) == 1
    )
    assert kept.status is OrderStatus.DONE
