"""I/O Matrix story 4.9 phần A: sửa tồn bãi (`POST /api/inventory-corrections`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định (F5, F6
khu xuất thường; H11 khu reefer xuất); RTG-07 phụ trách F5. Giờ máy chủ đóng băng ở
10:00 ngày 30/11/2026. Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

import pytest

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations.rules import inventory_correction as correction_rules
from mis.operations.rules.inventory_correction import CorrectionKind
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
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import SUSPENDED
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import create
from mis.operations.tests.orders import leaving_of
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import reserved_at
from mis.operations.tests.orders import start
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import view
from mis.yard.models import CLAIM_SLOT
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from django.test import Client

    from mis.catalog.models import Equipment
    from mis.common.actors import Actor

pytestmark = pytest.mark.django_db

REASON = "Kiểm bãi thấy container nằm khác"
PATH = "/api/inventory-corrections"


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


def correct(  # noqa: PLR0913 (các trường của body, gọi bằng tên)
    client: Client,
    kind: str,
    number: str,
    *,
    slot: str | None = None,
    expected: str | None = None,
    reason: str | None = REASON,
    key: str | None = None,
):
    body = {
        "kind": kind,
        "container_number": number,
        "slot": slot,
        "expected_slot": expected,
        "reason": reason,
    }
    return post(client, PATH, body, key)


def slot_of(container: Container) -> str | None:
    claim = (
        SlotClaim.objects.filter(container=container, kind="OCCUPIED")
        .select_related("block")
        .first()
    )
    if claim is None:
        return None
    return str(CLAIM_SLOT.to_slot(claim, claim.block.code))


def reasons_of(order_id: int) -> list[tuple[str, int | None]]:
    return [(item.code.value, item.root) for item in view(order_id).suspend_reasons]


def events_since(count: int) -> list[OperationEvent]:
    return list(OperationEvent.objects.order_by("pk")[count:])


def code(body: dict[str, Any], name: str) -> str | None:
    return None if body[name] is None else body[name]["code"]


# ---------------------------------------------------------------------------
# Dời container.
# ---------------------------------------------------------------------------


def test_io_move_writes_one_correction_event_and_an_audit_entry(admin):
    box = placed(1, "F5-31-1-1")
    events = OperationEvent.objects.count()
    key = "4b0c9d1e-2f3a-4b5c-8d6e-7f8091a2b3c4"

    body = ok(
        correct(
            admin,
            "MOVE",
            box.number,
            slot="F6-12-3-1",
            expected="F5-31-1-1",
            key=key,
        ),
    )

    assert body["kind"] == "MOVE"
    assert body["container_number"] == box.number
    assert code(body, "from") == "F5-31-1-1"
    assert code(body, "to") == "F6-12-3-1"
    assert body["suspended"] == []
    assert body["resumed"] == []
    assert slot_of(box) == "F6-12-3-1"
    [event] = events_since(events)
    assert (event.kind, event.cause) == ("MOVE", "CORRECTION")
    entry = AuditEntry.objects.get(action="INVENTORY_CORRECT")
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "Container",
        box.pk,
        box.number,
    )
    assert entry.before == {"slot": "F5-31-1-1", "stage": "IN_YARD"}
    assert entry.after == {"kind": "MOVE", "slot": "F6-12-3-1", "stage": "IN_YARD"}
    assert entry.reason == REASON
    # Gửi lại cùng key: đúng phản hồi lần đầu, không ghi lần hai.
    before = written()
    assert (
        correct(
            admin,
            "MOVE",
            box.number,
            slot="F6-12-3-1",
            expected="F5-31-1-1",
            key=key,
        ).json()
        == body
    )
    assert written() == before


def test_io_missing_reason_is_422_and_writes_nothing(admin):
    box = placed(1, "F5-31-1-1")
    before = written()

    refused(
        correct(
            admin,
            "MOVE",
            box.number,
            slot="F6-12-3-1",
            expected="F5-31-1-1",
            reason=None,
        ),
        ErrorCode.REASON_REQUIRED,
    )
    refused(
        correct(
            admin,
            "MOVE",
            box.number,
            slot="F6-12-3-1",
            expected="F5-31-1-1",
            reason=" ",
        ),
        ErrorCode.REASON_REQUIRED,
    )

    assert written() == before


def test_io_new_slot_reserved_by_an_order_suspends_it_hc_1(admin, actor, rtg):
    order = transfer(actor, 2, "F5-32-1-1", "F6-12-3-1")
    box = placed(1, "F5-31-1-1")

    body = ok(
        correct(admin, "MOVE", box.number, slot="F6-12-3-1", expected="F5-31-1-1"),
    )

    assert body["suspended"] == [order.code]
    after = view(order.id)
    assert after.status is SUSPENDED
    assert after.target is None
    assert reasons_of(order.id) == [("HC_1", order.id)]
    assert after.suspend_reasons[0].params["message"] == (
        "Ô F6-12-3-1 có container sau khi sửa tồn bãi."
    )
    assert reserved_at("F6-12-3-1") is None
    assert slot_of(box) == "F6-12-3-1"
    assert_claims_match_orders()
    # Hiện ở "Cần xử lý" với hành động Chọn ô mới.
    items = ok(admin.get("/api/work-orders/attention"))["items"]
    [item] = [item for item in items if item["order"]["code"] == order.code]
    assert (item["kind"], item["action"]) == ("SUSPENDED", "CHOOSE_SLOT")
    assert item["reason"] == "Ô F6-12-3-1 có container sau khi sửa tồn bãi."
    assert AuditEntry.objects.filter(
        object_id=order.id,
        action="WORK_ORDER_SUSPEND",
    ).exists()


def test_new_slot_reserved_by_the_containers_own_order(admin, actor, rtg):
    """Kể cả lệnh của chính container: lệnh mất ô đích, Tạm dừng HC-1, và vẫn đánh dấu
    lấy container ở ô mới."""
    order = transfer(actor, 1, "F5-31-1-1", "F5-34-1-1")
    box = view(order.id).container_id

    body = ok(
        correct(
            admin,
            "MOVE",
            container_number(1),
            slot="F5-34-1-1",
            expected="F5-31-1-1",
        ),
    )

    assert body["suspended"] == [order.code]
    after = view(order.id)
    assert after.status is SUSPENDED
    assert after.target is None
    assert reasons_of(order.id) == [("HC_1", order.id)]
    container = Container.objects.get(pk=box)
    assert slot_of(container) == "F5-34-1-1"
    assert leaving_of(container) == order.id


def test_released_reservation_orphans_the_order_resting_on_it(admin, actor, rtg):
    """Lệnh A giữ ô sửa X, lệnh B giữ X tier+1 (tựa lên A): A Tạm dừng HC-1 (mất ô
    đích), B Tạm dừng HC-2 (do lệnh A); cả hai trong `suspended`."""
    first = transfer(actor, 2, "F5-32-1-1", "F5-34-1-1")
    second = transfer(actor, 3, "F5-33-1-1", "F5-34-1-2")
    box = placed(1, "F5-31-1-1")

    body = ok(
        correct(admin, "MOVE", box.number, slot="F5-34-1-1", expected="F5-31-1-1"),
    )

    assert body["suspended"] == [first.code, second.code]
    assert reasons_of(first.id) == [("HC_1", first.id)]
    assert view(first.id).target is None
    assert view(second.id).status is SUSPENDED
    assert reasons_of(second.id) == [("HC_2", second.id)]
    assert view(second.id).suspend_reasons[0].params["message"] == (
        f"Ô giữ chỗ mất chỗ tựa do lệnh {first.code}."
    )


def test_remark_leaving_orphans_the_reservation_above_the_new_slot(admin, actor, rtg):
    """Lệnh dời của chính container giữ ô sửa X, lệnh B giữ X tier+1: sau sửa, lệnh dời
    đánh dấu lấy container ở X (container đang rời không đỡ claim phía trên), nên B
    Tạm dừng HC-2 và có trong `suspended`. Ở bãi nhất quán, ô giữ chỗ trên X chỉ có thể
    tựa lên claim giữ chỗ ở X, nên B cũng là `orphaned` của bước nhả ô: hai đường cho
    cùng một lý do (cùng mã, cùng gốc)."""
    own = transfer(actor, 1, "F5-31-1-1", "F5-34-1-1")
    above = transfer(actor, 2, "F5-32-1-1", "F5-34-1-2")
    box = Container.objects.get(pk=own.container_id)

    body = ok(
        correct(admin, "MOVE", box.number, slot="F5-34-1-1", expected="F5-31-1-1"),
    )

    assert body["suspended"] == [own.code, above.code]
    assert leaving_of(box) == own.id
    assert slot_of(box) == "F5-34-1-1"
    assert view(above.id).status is SUSPENDED
    assert reasons_of(above.id) == [("HC_2", above.id)]


def test_io_old_slot_supporting_a_reservation_suspends_it_hc_2(admin, actor, rtg):
    box = placed(1, "F5-31-1-1")
    above = transfer(actor, 2, "F5-32-1-1", "F5-31-1-2")

    body = ok(
        correct(admin, "MOVE", box.number, slot="F5-37-1-1", expected="F5-31-1-1"),
    )

    assert body["suspended"] == [above.code]
    assert view(above.id).status is SUSPENDED
    assert reasons_of(above.id) == [("HC_2", above.id)]
    assert view(above.id).suspend_reasons[0].params["message"] == (
        f"Ô giữ chỗ mất chỗ tựa do sửa tồn bãi container {box.number}."
    )


def test_io_order_suspended_for_wrong_position_resumes(admin, actor, rtg):
    order = transfer(actor, 1, "F5-31-1-1", "F5-34-1-1")
    operator, _ = operator_on(rtg)
    ok(incident(operator, order, "WRONG_POSITION"))
    assert view(order.id).status is SUSPENDED
    box = Container.objects.get(pk=order.container_id)

    body = ok(
        correct(admin, "MOVE", box.number, slot="F5-36-1-1", expected="F5-31-1-1"),
    )

    assert body["resumed"] == [order.code]
    assert body["suspended"] == []
    after = view(order.id)
    assert after.status is RELEASED
    assert reasons_of(order.id) == []
    assert slot_of(box) == "F5-36-1-1"
    assert leaving_of(box) == order.id
    assert reserved_at("F5-34-1-1").holder_order_id == order.id
    assert AuditEntry.objects.filter(
        object_id=order.id,
        action="WORK_ORDER_UNSUSPEND",
    ).exists()


def test_move_keeps_the_leaving_mark_of_a_released_order(admin, actor, rtg):
    order = transfer(actor, 1, "F5-31-1-1", "F5-34-1-1")
    box = Container.objects.get(pk=order.container_id)

    body = ok(
        correct(admin, "MOVE", box.number, slot="F5-36-1-1", expected="F5-31-1-1"),
    )

    assert body["resumed"] == []
    assert view(order.id).status is RELEASED
    assert leaving_of(box) == order.id


def test_io_hc_violation_is_409_and_writes_nothing_even_step_one(admin, actor, rtg):
    holder = transfer(actor, 2, "F5-32-1-1", "F6-12-3-1")
    reefer = placed(1, "H11-5-1-1", kind="RF", set_temperature_c=-18)
    before = written()

    body = refused(
        correct(admin, "MOVE", reefer.number, slot="F6-12-3-1", expected="H11-5-1-1"),
        ErrorCode.HC_VIOLATION,
    )

    assert {
        "code": "HC-5",
        "message": "Vi phạm HC-5: block F6 không phải khu reefer.",
    } in body["hc_violations"]
    assert written() == before
    assert view(holder.id).status is RELEASED
    assert reserved_at("F6-12-3-1").holder_order_id == holder.id


def test_io_stale_expected_slot_is_409(admin):
    box = placed(1, "F5-31-1-1")
    before = written()

    body = refused(
        correct(admin, "MOVE", box.number, slot="F6-12-3-1", expected="F5-31-1-2"),
        ErrorCode.STALE_VERSION,
    )
    assert body["message"] == (
        f"Container {box.number} không còn ở F5-31-1-2. Tải lại ô."
    )
    refused(
        correct(admin, "REMOVE", box.number, expected="F5-31-1-2"),
        ErrorCode.STALE_VERSION,
    )
    # Container chưa vào bãi: không ở ô nào.
    expected = create_container(container_number(5))
    refused(
        correct(admin, "MOVE", expected.number, slot="F6-12-3-1", expected="F5-31-1-1"),
        ErrorCode.STALE_VERSION,
    )

    assert written() == before


def test_io_order_in_progress_is_409(admin, actor, rtg):
    order = transfer(actor, 1, "F5-31-1-1", "F5-34-1-1")
    operator, _ = operator_on(rtg)
    guard = {"target_version": order.target_version, "rtg_id": order.rtg_id}
    ok(post(operator, f"/api/work-orders/{order.id}/start", guard))
    before = written()

    body = refused(
        correct(
            admin,
            "MOVE",
            container_number(1),
            slot="F5-36-1-1",
            expected="F5-31-1-1",
        ),
        ErrorCode.INVALID_TRANSITION,
    )

    assert body["message"] == (
        f"Container đang được lệnh {order.code} làm. Báo sự cố hoặc hủy lệnh trước."
    )
    assert written() == before


# ---------------------------------------------------------------------------
# Ghi nhận.
# ---------------------------------------------------------------------------


def test_io_place_a_container_already_in_the_yard_moves_it(admin):
    box = placed(1, "F5-31-1-1")
    events = OperationEvent.objects.count()

    body = ok(correct(admin, "PLACE", box.number, slot="F5-33-1-1"))

    assert (code(body, "from"), code(body, "to")) == ("F5-31-1-1", "F5-33-1-1")
    [event] = events_since(events)
    assert (event.kind, event.cause) == ("MOVE", "CORRECTION")
    assert slot_of(box) == "F5-33-1-1"
    # Đúng ô hiện tại: 422 ở `slot`, không ghi gì.
    before = written()
    body = refused(
        correct(admin, "PLACE", box.number, slot="F5-33-1-1"),
        ErrorCode.VALIDATION_ERROR,
    )
    assert body["fields"]["slot"] == [f"Container {box.number} đang ở ô F5-33-1-1."]
    assert written() == before


def test_io_place_an_expected_container_puts_it_in_the_yard(admin):
    box = create_container(container_number(5))
    events = OperationEvent.objects.count()

    body = ok(correct(admin, "PLACE", "  " + box.number.lower(), slot="F5-35-1-1"))

    assert (code(body, "from"), code(body, "to")) == (None, "F5-35-1-1")
    assert body["container_number"] == box.number
    [event] = events_since(events)
    assert (event.kind, event.cause) == ("PLACE", "CORRECTION")
    box.refresh_from_db()
    assert box.stage == "IN_YARD"
    assert slot_of(box) == "F5-35-1-1"
    entry = AuditEntry.objects.get(action="INVENTORY_CORRECT")
    assert entry.before == {"slot": None, "stage": "EXPECTED"}
    assert entry.after == {"kind": "PLACE", "slot": "F5-35-1-1", "stage": "IN_YARD"}


def test_place_an_expected_container_into_a_reserved_slot(admin, actor, rtg):
    holder = transfer(actor, 2, "F5-32-1-1", "F5-35-1-1")
    box = create_container(container_number(5))
    events = OperationEvent.objects.count()

    body = ok(correct(admin, "PLACE", box.number, slot="F5-35-1-1"))

    assert body["suspended"] == [holder.code]
    [event] = events_since(events)
    assert (event.kind, event.cause) == ("PLACE", "CORRECTION")
    assert view(holder.id).status is SUSPENDED
    assert view(holder.id).target is None
    assert reasons_of(holder.id) == [("HC_1", holder.id)]
    assert slot_of(box) == "F5-35-1-1"


@pytest.mark.parametrize("kind", [OrderKind.DISCHARGE, OrderKind.YARD_IN])
@pytest.mark.parametrize("slot", ["F5-35-1-1", "F5-37-1-1"])
def test_placing_an_expected_container_cancels_its_entry_order(
    admin, actor, rtg, kind, slot,
):
    """Retro Epic 6 B5: lệnh đưa container vào bãi bị hủy, kể cả khi ghi nhận ở chính ô
    đích của lệnh; lệnh cùng ô đích không còn gì để tạm dừng."""
    box = create_container(container_number(5), vgm_kg=20_000)
    order = move_to(actor, create(actor, box, "F5-35-1-1", kind).order, RELEASED)

    body = ok(correct(admin, "PLACE", box.number, slot=slot))

    assert body["cancelled"] == [order.code]
    assert (body["suspended"], body["resumed"]) == ([], [])
    assert view(order.id).status.value == "CANCELLED"
    assert view(order.id).suspend_reasons == ()
    assert reserved_at("F5-35-1-1") is None
    assert slot_of(box) == slot
    entry = AuditEntry.objects.get(action="WORK_ORDER_CANCEL")
    assert entry.object_code == order.code
    assert entry.reason == f"Sửa tồn bãi: container đã ở trong bãi. {REASON}"


def test_an_order_above_a_cancelled_entry_order_is_suspended_hc_2(admin, actor, rtg):
    box = create_container(container_number(5), vgm_kg=20_000)
    entry = move_to(
        actor, create(actor, box, "F5-35-1-1", OrderKind.DISCHARGE).order, RELEASED,
    )
    above = transfer(actor, 2, "F5-32-1-1", "F5-35-1-2")

    body = ok(correct(admin, "PLACE", box.number, slot="F5-37-1-1"))

    assert body["cancelled"] == [entry.code]
    assert body["suspended"] == [above.code]
    assert view(above.id).status is SUSPENDED
    assert [name for name, _ in reasons_of(above.id)] == ["HC_2"]


def test_an_entry_order_suspended_while_in_progress_is_cancelled(admin, actor, rtg):
    """Lái RTG báo sự cố giữa chừng rồi Điều độ ghi nhận container đã ở trong bãi."""
    box = create_container(container_number(5), vgm_kg=20_000)
    order = move_to(
        actor,
        create(actor, box, "F5-35-1-1", OrderKind.DISCHARGE).order,
        RELEASED,
    )
    start(order)
    suspend([order.id], HELD_REASON)
    assert view(order.id).suspended_from.value == "IN_PROGRESS"

    body = ok(correct(admin, "PLACE", box.number, slot="F5-37-1-1"))

    assert body["cancelled"] == [order.code]
    assert view(order.id).status.value == "CANCELLED"


def test_a_refused_placement_keeps_the_entry_order(admin, actor, rtg):
    """Ô lơ lửng: 409, lệnh không bị hủy."""
    box = create_container(container_number(5), vgm_kg=20_000)
    order = move_to(
        actor, create(actor, box, "F5-35-1-1", OrderKind.DISCHARGE).order, RELEASED,
    )
    before = written()

    refused(
        correct(admin, "PLACE", box.number, slot="F5-37-1-3"),
        ErrorCode.HC_VIOLATION,
    )

    assert view(order.id).status is RELEASED
    assert written() == before


@pytest.mark.parametrize("stage", [None, "DEPARTED", "ON_TRUCK"])
def test_io_place_without_an_open_visit_is_422(admin, stage):
    number = container_number(7)
    if stage == "DEPARTED":
        create_container(number, stage="DEPARTED", exit_via="GATE")
    elif stage == "ON_TRUCK":
        create_container(number, stage="ON_TRUCK")
    before = written()

    body = refused(
        correct(admin, "PLACE", number, slot="F5-35-1-1"),
        ErrorCode.VALIDATION_ERROR,
    )

    assert body["fields"]["container_number"] == [
        f"Container {number} chưa có trong hệ thống. Đăng ký qua import trước.",
    ]
    assert written() == before


# ---------------------------------------------------------------------------
# Gỡ khỏi bãi.
# ---------------------------------------------------------------------------


def test_io_remove_empties_the_slot_and_the_visit_departs_via_gate(admin):
    box = placed(1, "F5-31-1-1")
    events = OperationEvent.objects.count()

    body = ok(correct(admin, "REMOVE", box.number, expected="F5-31-1-1"))

    assert (code(body, "from"), code(body, "to")) == ("F5-31-1-1", None)
    [event] = events_since(events)
    assert (event.kind, event.cause, event.exit_via) == (
        "REMOVE",
        "CORRECTION",
        "TRUCK",
    )
    assert slot_of(box) is None
    box.refresh_from_db()
    assert (box.stage, box.exit_via) == ("DEPARTED", "GATE")
    entry = AuditEntry.objects.get(action="INVENTORY_CORRECT")
    assert entry.before == {"slot": "F5-31-1-1", "stage": "IN_YARD"}
    assert entry.after == {"kind": "REMOVE", "slot": None, "stage": "DEPARTED"}


def test_remove_orphans_the_reservation_above_hc_2(admin, actor, rtg):
    box = placed(1, "F5-31-1-1")
    above = transfer(actor, 2, "F5-32-1-1", "F5-31-1-2")

    body = ok(correct(admin, "REMOVE", box.number, expected="F5-31-1-1"))

    assert body["suspended"] == [above.code]
    assert view(above.id).status is SUSPENDED
    assert reasons_of(above.id) == [("HC_2", above.id)]
    assert view(above.id).suspend_reasons[0].params["message"] == (
        f"Ô giữ chỗ mất chỗ tựa do sửa tồn bãi container {box.number}."
    )


def test_io_remove_with_a_released_order_is_409(admin, actor, rtg):
    order = transfer(actor, 1, "F5-31-1-1", "F5-34-1-1")
    before = written()

    body = refused(
        correct(admin, "REMOVE", container_number(1), expected="F5-31-1-1"),
        ErrorCode.INVALID_TRANSITION,
    )

    assert body["message"] == f"Container còn lệnh {order.code}. Hủy lệnh trước."
    assert written() == before


# ---------------------------------------------------------------------------
# Kiểm đầu vào, vai trò, D7.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "slot", "expected", "field"),
    [
        ("MOVE", "F6-12-3-1", None, "expected_slot"),
        ("MOVE", None, "F5-31-1-1", "slot"),
        ("MOVE", "F5-31-1-1", "F5-31-1-1", "slot"),
        ("MOVE", "F5-31", "F5-31-1-1", "slot"),
        ("MOVE", "Z9-1-1-1", "F5-31-1-1", "slot"),
        ("PLACE", "F6-12-3-1", "F5-31-1-1", "expected_slot"),
        ("PLACE", None, None, "slot"),
        ("REMOVE", "F6-12-3-1", "F5-31-1-1", "slot"),
        ("REMOVE", None, "F5-31", "expected_slot"),
    ],
)
def test_wrong_fields_for_the_kind_are_422_at_the_field(
    admin,
    kind,
    slot,
    expected,
    field,
):
    box = placed(1, "F5-31-1-1")
    before = written()

    body = refused(
        correct(admin, kind, box.number, slot=slot, expected=expected),
        ErrorCode.VALIDATION_ERROR,
    )

    assert field in body["fields"], body
    assert written() == before


def test_bad_container_number_is_422(admin):
    body = refused(
        correct(admin, "PLACE", "TCXU0759540", slot="F5-35-1-1"),
        ErrorCode.VALIDATION_ERROR,
    )

    assert "container_number" in body["fields"]


@pytest.mark.parametrize("role", [Role.MANAGER, Role.GATE, Role.RTG_OPERATOR])
def test_io_other_roles_are_denied(role):
    box = placed(1, "F5-31-1-1")
    before = written()

    refused(
        correct(
            client_of(role),
            "MOVE",
            box.number,
            slot="F6-12-3-1",
            expected="F5-31-1-1",
        ),
        ErrorCode.PERMISSION_DENIED,
    )

    assert written() == before


def test_d7_lifecycle_shows_the_correction(admin):
    box = placed(1, "F5-31-1-1")
    ok(correct(admin, "MOVE", box.number, slot="F6-12-3-1", expected="F5-31-1-1"))

    [visit] = ok(admin.get(f"/api/containers/{box.number}"))["visits"]

    assert [(event["kind"], event["cause"]) for event in visit["events"]] == [
        ("PLACE", "SEED"),
        ("MOVE", "CORRECTION"),
    ]
    assert visit["slot"]["code"] == "F6-12-3-1"


# ---------------------------------------------------------------------------
# Luật thuần (`operations.rules.inventory_correction`).
# ---------------------------------------------------------------------------


def test_the_entry_cancel_reason_fits_the_audit_field():
    assert len(correction_rules.entry_cancel_reason("x" * 500)) == 500  # noqa: PLR2004


def test_field_errors_follow_the_kind():
    move = CorrectionKind.MOVE
    assert (
        correction_rules.field_errors(move, {"slot": "a", "expected_slot": "b"}) == {}
    )
    assert (
        correction_rules.field_errors(
            CorrectionKind.PLACE,
            {"slot": "a", "expected_slot": None},
        )
        == {}
    )
    assert correction_rules.field_errors(
        CorrectionKind.REMOVE,
        {"slot": "a", "expected_slot": "  "},
    ) == {
        "slot": ["Không gửi trường này khi sửa kiểu REMOVE."],
        "expected_slot": ["Cần trường này khi sửa kiểu REMOVE."],
    }
    # Trường không dùng mà rỗng hay chỉ khoảng trắng: coi như không gửi.
    assert (
        correction_rules.field_errors(
            CorrectionKind.REMOVE,
            {"slot": "  ", "expected_slot": "b"},
        )
        == {}
    )
    assert (
        correction_rules.field_errors(
            CorrectionKind.PLACE,
            {"slot": "a", "expected_slot": ""},
        )
        == {}
    )
