"""I/O Matrix story 5.7 phần A: gate-in xe lấy hàng.

`POST /api/gate/truck-visits/{code}/gate-in` với lượt `IMPORT_PICKUP` (`confirm_gate_in`
→ `_confirm_pickup`), `GET` cùng đường dẫn, đường dữ kiện (`complete_pickup` ở bước 4
của `update_container_facts_core`: G5 đổi cờ hải quan / gỡ cảnh báo, G6 import cờ hải
quan) và "Xe đang chờ".

Bãi có 24 block mặc định và một RTG phụ trách mọi block, 8 làn chuẩn (như
`test_gate_in.py`). Container nhập đặt vào ô của block nhập F7 bằng `yard.place` thật
(`operations.tests.orders.placed`, có claim `OCCUPIED`); Khách hàng đăng ký lấy hàng và
GATE duyệt qua API thật; ảnh tải lên qua API thật. Bất biến claim-lệnh (AD-6) kiểm sau
mọi test.
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import IntegrityError
from django.db import transaction
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.services import shift_clock
from mis.common.tests.import_helpers import commit
from mis.common.tests.import_helpers import get_import
from mis.common.tests.import_helpers import run_worker
from mis.common.tests.import_helpers import upload
from mis.common.tests.import_helpers import xlsx_bytes
from mis.containers.models import Container
from mis.containers.rules.visit import CustomsStatus
from mis.containers.tests.factories import create_alert
from mis.gate import services as gate_services
from mis.gate.models import GatePhoto
from mis.gate.models import GateTransaction
from mis.gate.models import LaneAttempt
from mis.gate.models import TruckVisit
from mis.gate.rules import gate_in as gate_in_rules
from mis.gate.rules import plates
from mis.gate.rules.facts import SetCustoms
from mis.gate.tests.test_api import customer
from mis.gate.tests.test_api import logged_in
from mis.gate.tests.test_api import pickup_body
from mis.gate.tests.test_api import post
from mis.gate.tests.test_container_facts import customs
from mis.gate.tests.test_container_facts import resolve
from mis.gate.tests.test_gate_in import _settings
from mis.gate.tests.test_gate_in import _yard
from mis.gate.tests.test_gate_in import body as drop_body
from mis.gate.tests.test_gate_in import confirm
from mis.gate.tests.test_gate_in import drop_code
from mis.gate.tests.test_gate_in import entries
from mis.gate.tests.test_gate_in import gate_at
from mis.gate.tests.test_gate_in import ok
from mis.gate.tests.test_gate_in import photo
from mis.gate.tests.test_gate_in import refused
from mis.gate.tests.test_gate_in import url
from mis.gate.tests.test_gate_in import visit
from mis.gate.tests.test_gate_in import written
from mis.gate.tests.test_lane_hold import dismiss
from mis.gate.tests.test_truck_visits import approved_code
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes
from mis.operations import services as operations_services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.rules.work_order import TargetSource
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import run
from mis.optimization.models import OptimizationJob
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from django.test import Client

    from mis.identity.models import User

pytestmark = pytest.mark.django_db

SLOT = "F7-10-1-1"
PLATE = "51c-123.45"
PLATE_STORED = "51C-123.45"
DRIVER = "  Vương   Minh Triết "
DRIVER_STORED = "Vương Minh Triết"
REASON = "Đã có tờ khai thông quan"
WAITING_URL = "/api/gate/lane-attempts/waiting"
# Loại lấy hàng → (hướng hàng của container, ô mặc định trong khu đúng hướng).
PICKUP_KINDS = {
    "IMPORT_PICKUP": ("IMPORT", SLOT),
    "EMPTY_PICKUP": ("EMPTY", "F11-10-1-1"),
}


@pytest.fixture(autouse=True)
def _gate_yard(settings):
    _settings(settings)
    _yard()
    yield
    assert_claims_match_orders()


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def pickup_code(
    serial: int = 1,
    slot: str | None = None,
    kind: str = "IMPORT_PICKUP",
    **values: Any,
) -> tuple[str, Container]:
    """Container (nhập ở F7 cho `IMPORT_PICKUP`, rỗng ở F11 cho `EMPTY_PICKUP`) đặt ở ô
    `slot` (mặc định chưa thông quan), Khách hàng đăng ký lấy hàng, GATE duyệt; trả (mã
    `LX-`, container)."""
    direction, default_slot = PICKUP_KINDS[kind]
    box = placed(serial, slot or default_slot, direction=direction, **values)
    client, _ = customer()
    response = post(client, pickup_body(kind=kind, container_number=box.number))
    assert response.status_code == HTTPStatus.OK, response.json()
    return approved_code(response.json()["id"]), box


def pickup_body_of(photo_ids: list[int], **overrides: Any) -> dict[str, Any]:
    return {
        "plate_no": PLATE,
        "driver_name": DRIVER,
        "photo_ids": photo_ids,
        **overrides,
    }


def confirmed_pickup(
    code: str,
    lane: str = "IN-1",
) -> tuple[Client, dict[str, Any]]:
    client = gate_at(lane)
    payload = ok(confirm(client, code, pickup_body_of([photo(client, code)])))
    return client, payload


def yard_outs(box: Container) -> list[WorkOrder]:
    return list(
        WorkOrder.objects.filter(container=box, kind="YARD_OUT").order_by("pk"),
    )


def held_attempts(code: str) -> list[LaneAttempt]:
    return list(
        LaneAttempt.objects.filter(truck_visit__code=code, kind="HELD").order_by("pk"),
    )


def gate_user() -> tuple[Client, User]:
    user = UserFactory.create(role=Role.GATE)
    return logged_in(user), user


def held_code(serial: int = 1, **values: Any) -> tuple[str, Container]:
    """Một lượt lấy hàng đã xác nhận gate-in mà container chưa thông quan (`HELD`)."""
    code, box = pickup_code(serial, **values)
    _, payload = confirmed_pickup(code)
    assert payload["stage"] == "HELD"
    return code, box


def assert_gated_in(code: str, box: Container) -> WorkOrder:
    """Lượt `GATED_IN` có giờ vào cổng, đúng một lệnh lấy ra (lệnh cổng của lượt), mọi
    lần thử `HELD` đã `RESOLVED`; trả lệnh."""
    current = visit(code)
    [order] = yard_outs(box)
    assert current.status == "GATED_IN"
    assert current.gated_in_at is not None
    assert current.gate_order_id == order.pk
    assert order.origin == "GATE"
    assert order.gated_in_at == current.gated_in_at
    assert {attempt.status for attempt in held_attempts(code)} <= {"RESOLVED"}
    return order


def assert_still_held(code: str, box: Container) -> None:
    current = visit(code)
    assert current.status == "APPROVED"
    assert current.gate_order_id is None
    assert yard_outs(box) == []
    assert [attempt.status for attempt in held_attempts(code)] == ["OPEN"]


def assert_completed_by_system_for(code: str, user: User) -> None:
    [entry] = entries("GATE_IN_COMPLETE")
    assert entry.object_code == code
    assert (entry.actor_kind, entry.actor_id, entry.on_behalf_of) == (
        "SYSTEM",
        None,
        user.pk,
    )
    assert entry.after["status"] == "GATED_IN"
    assert entry.after["outcome"] == "GATED_IN"


def no_personal_data() -> None:
    for entry in AuditEntry.objects.all():
        text = f"{entry.before} {entry.after} {entry.reason}"
        assert PLATE_STORED not in text
        assert DRIVER_STORED not in text


# ---------------------------------------------------------------------------
# Xác nhận gate-in lấy hàng.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", list(PICKUP_KINDS))
def test_io_eligible_pickup_gates_in_with_a_released_yard_out_order(kind):
    code, box = pickup_code(kind=kind, customs_status="CLEARED")
    slot = PICKUP_KINDS[kind][1]
    client = gate_at("IN-2")
    photo_id = photo(client, code)

    payload = ok(confirm(client, code, pickup_body_of([photo_id])))

    order = assert_gated_in(code, box)
    assert order.status == "RELEASED"
    assert payload["status"] == "GATED_IN"
    assert payload["stage"] == "PLACED"
    assert payload["kind"] == kind
    assert payload["order_code"] == order.code
    assert payload["slot"] == {
        "code": slot,
        "block_code": slot.split("-")[0],
        "bay": 10,
        "row": 1,
        "tier": 1,
    }
    assert payload["source"] is None
    assert payload["rtg_code"] == "RTG-01"
    assert payload["lane_in"] == "IN-2"
    assert payload["gated_in_at"] is not None
    current = visit(code)
    assert (current.lane_in, current.plate_no, current.driver_name) == (
        "IN-2",
        PLATE_STORED,
        DRIVER_STORED,
    )
    assert current.seal_observed == ""
    assert GatePhoto.objects.get(pk=photo_id).confirmed_at is not None
    event = OperationEvent.objects.filter(kind="GATE_IN").get(container_id=box.pk)
    assert (event.cause, event.order_id, event.order_kind) == (
        "ORDER",
        order.pk,
        "YARD_OUT",
    )
    assert event.equipment_id == order.rtg_id
    assert event.suggestion_source == ""
    [entry] = entries("GATE_IN_CONFIRM")
    assert entry.actor_kind == "USER"
    assert entry.before == {"status": "APPROVED"}
    assert entry.after["status"] == "GATED_IN"
    assert entry.after["outcome"] == "GATED_IN"
    assert entry.after["order_id"] == order.pk
    assert entry.after["photo_ids"] == [photo_id]
    assert held_attempts(code) == []
    # Trạng thái cho G2 đọc lại cùng kết quả.
    assert ok(client.get(url(code))) == payload
    no_personal_data()


def test_io_pickup_ignores_container_number_seal_and_override_reason():
    code, box = pickup_code(customs_status="CLEARED")
    client = gate_at()
    data = pickup_body_of(
        [photo(client, code)],
        container_number="KHÁC 123",
        seal_no="ZZ-1",
        seal_override_reason="",
    )

    payload = ok(confirm(client, code, data))

    assert payload["stage"] == "PLACED"
    assert visit(code).seal_observed == ""
    assert_gated_in(code, box)


def test_io_pickup_still_cleans_plate_and_driver():
    code, _ = pickup_code(customs_status="CLEARED")
    client = gate_at()
    data = pickup_body_of([photo(client, code)], plate_no="  ", driver_name="")
    before = written()

    payload = refused(confirm(client, code, data), ErrorCode.VALIDATION_ERROR)

    assert set(payload["fields"]) == {"plate_no", "driver_name"}
    assert written() == before


def test_io_buried_container_gates_in_with_an_order_waiting_for_a_reshuffle():
    code, box = pickup_code(customs_status="CLEARED")
    placed(2, "F7-10-1-2", direction="IMPORT")

    _, payload = confirmed_pickup(code)

    order = assert_gated_in(code, box)
    assert order.status == "PLANNING"
    assert order.blocked_reason["code"] == "BURIED"
    job = OptimizationJob.objects.get(pk=order.current_job_id)
    assert (job.kind, job.subject_kind, job.subject_id) == (
        "RESHUFFLE",
        "ORDER",
        order.pk,
    )
    assert payload["stage"] == "PLACED"
    assert payload["order_code"] == order.code
    assert payload["rtg_code"] is None
    event = OperationEvent.objects.filter(kind="GATE_IN").get(container_id=box.pk)
    assert event.equipment_id is None


@pytest.mark.parametrize("kind", list(PICKUP_KINDS))
def test_io_not_cleared_container_holds_the_truck_at_the_lane(kind):
    code, box = pickup_code(kind=kind)
    client = gate_at("IN-3")
    photo_id = photo(client, code)

    payload = ok(confirm(client, code, pickup_body_of([photo_id])))

    assert payload["status"] == "APPROVED"
    assert payload["stage"] == "HELD"
    assert payload["kind"] == kind
    assert payload["order_code"] is None
    assert payload["slot"] is None
    assert payload["lane_in"] == "IN-3"
    assert_still_held(code, box)
    [attempt] = held_attempts(code)
    assert attempt.lane == "IN-3"
    current = visit(code)
    assert (current.lane_in, current.plate_no, current.driver_name) == (
        "IN-3",
        PLATE_STORED,
        DRIVER_STORED,
    )
    assert GatePhoto.objects.get(pk=photo_id).confirmed_at is not None
    assert WorkOrder.objects.count() == 0
    [entry] = entries("GATE_IN_CONFIRM")
    assert entry.after["status"] == "APPROVED"
    assert entry.after["outcome"] == "HELD"
    assert entry.after["order_id"] is None
    assert ok(client.get(url(code)))["stage"] == "HELD"
    no_personal_data()


def test_io_confirming_again_while_held_keeps_one_held_attempt():
    code, box = held_code()
    client = gate_at()

    payload = ok(confirm(client, code, pickup_body_of([photo(client, code)])))

    assert payload["stage"] == "HELD"
    assert_still_held(code, box)
    assert len(entries("GATE_IN_CONFIRM")) == 2


def test_confirming_again_once_cleared_gates_in():
    """Xác nhận lại khi đã `HELD` đánh giá lại điều kiện giao."""
    code, box = held_code()
    Container.objects.filter(pk=box.pk).update(customs_status="CLEARED")
    client = gate_at()

    payload = ok(confirm(client, code, pickup_body_of([photo(client, code)])))

    assert payload["stage"] == "PLACED"
    assert_gated_in(code, box)


def test_io_container_with_another_order_is_container_has_order():
    code, box = pickup_code(customs_status="CLEARED")
    operations_services.create_order(
        SYSTEM,
        OrderKind.TRANSFER,
        box.pk,
        OrderOrigin.DISPATCHER,
        S("F7-20-1-1"),
        TargetSource.MANUAL,
    )
    client = gate_at()
    data = pickup_body_of([photo(client, code)])
    before = written()

    refused(confirm(client, code, data), ErrorCode.CONTAINER_HAS_ORDER)

    assert written() == before
    assert visit(code).status == "APPROVED"
    assert GatePhoto.objects.filter(confirmed_at__isnull=False).count() == 0


def test_dispatcher_yard_out_is_not_reused_and_is_container_has_order():
    """Lệnh `YARD_OUT` do Điều độ tạo (`origin` không phải GATE) không được dùng lại làm
    lệnh lấy ra của lượt: 409 `CONTAINER_HAS_ORDER`, không ghi gì."""
    code, box = pickup_code(customs_status="CLEARED")
    operations_services.create_order(
        SYSTEM,
        OrderKind.YARD_OUT,
        box.pk,
        OrderOrigin.DISPATCHER,
    )
    client = gate_at()
    data = pickup_body_of([photo(client, code)])
    before = written()

    refused(confirm(client, code, data), ErrorCode.CONTAINER_HAS_ORDER)

    assert written() == before
    assert visit(code).status == "APPROVED"


def test_container_no_longer_in_a_slot_is_invalid_transition():
    """Container đã đủ điều kiện mà không còn ô `OCCUPIED` (vd. đã nhấc khỏi bãi bằng
    tay): lỗi của `ensure_pickup_order` đi qua nguyên, không ghi gì."""
    code, box = pickup_code(customs_status="CLEARED")
    SlotClaim.objects.filter(container=box).delete()
    client = gate_at()
    data = pickup_body_of([photo(client, code)])
    before = written()

    refused(confirm(client, code, data), ErrorCode.INVALID_TRANSITION)

    assert written() == before


@pytest.mark.parametrize("lane", [None, "OUT-1"], ids=["no-lane", "out-lane"])
def test_pickup_at_a_wrong_lane_is_lane_required(lane):
    code, _ = pickup_code(customs_status="CLEARED")
    client = gate_at(lane)
    data = pickup_body_of([photo(client, code)])
    before = written()

    refused(confirm(client, code, data), ErrorCode.GATE_LANE_REQUIRED)

    assert written() == before


def test_gated_in_pickup_is_not_open_any_more():
    code, _ = pickup_code(customs_status="CLEARED")
    client, _ = confirmed_pickup(code)
    data = pickup_body_of([GatePhoto.objects.get(truck_visit__code=code).pk])

    refused(confirm(client, code, data), ErrorCode.TRUCK_VISIT_NOT_OPEN)

    assert WorkOrder.objects.filter(kind="YARD_OUT").count() == 1


# ---------------------------------------------------------------------------
# Hạ hàng: số container nay không bắt buộc ở schema.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, "", "   "], ids=["missing", "empty", "blank"])
def test_io_drop_without_a_container_number_is_a_validation_error(value):
    code = drop_code()
    client = gate_at()
    data = drop_body([photo(client, code)])
    if value is None:
        del data["container_number"]
    else:
        data["container_number"] = value
    before = written()

    payload = refused(confirm(client, code, data), ErrorCode.VALIDATION_ERROR)

    assert "container_number" in payload["fields"]
    assert written() == before


# ---------------------------------------------------------------------------
# Đường dữ kiện: G5, G6 làm container đủ điều kiện giao.
# ---------------------------------------------------------------------------


def test_io_clearing_customs_at_g5_gates_the_held_truck_in():
    code, box = held_code()
    client, user = gate_user()

    response = customs(client, box.pk, {"status": "CLEARED", "reason": REASON})

    assert response.status_code == HTTPStatus.OK, response.content
    order = assert_gated_in(code, box)
    assert order.status == "RELEASED"
    assert_completed_by_system_for(code, user)
    [update] = entries("CONTAINER_CUSTOMS_UPDATE")
    assert (update.actor_kind, update.actor_id) == ("USER", user.pk)
    assert update.after == {"customs_status": "CLEARED"}
    [created] = entries("WORK_ORDER_CREATE")
    assert (created.actor_kind, created.on_behalf_of) == ("SYSTEM", user.pk)
    event = OperationEvent.objects.filter(kind="GATE_IN").get(container_id=box.pk)
    assert (event.actor_kind, event.order_kind) == ("SYSTEM", "YARD_OUT")
    assert ok(gate_at().get(url(code)))["stage"] == "PLACED"
    no_personal_data()


def test_io_resolving_the_last_alert_at_g5_gates_the_held_truck_in():
    code, box = pickup_code(customs_status="CLEARED")
    alert = create_alert(box, "SEAL_MISMATCH")
    _, payload = confirmed_pickup(code)
    assert payload["stage"] == "HELD"
    client, user = gate_user()

    response = resolve(client, box.pk, alert.pk, {"reason": REASON})

    assert response.status_code == HTTPStatus.OK, response.content
    assert_gated_in(code, box)
    assert_completed_by_system_for(code, user)


def test_io_importing_a_cleared_flag_at_g6_gates_the_held_truck_in():
    code, box = held_code()
    client, user = gate_user()
    response = upload(
        client,
        "CUSTOMS_STATUS",
        "co-hai-quan.xlsx",
        xlsx_bytes([["Số container", "Cờ hải quan"], [box.number, "Đủ"]]),
    )
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert run_worker() == 1
    import_id = response.json()["id"]
    assert commit(client, import_id).status_code == HTTPStatus.ACCEPTED
    assert run_worker() == 1

    assert get_import(client, import_id)["phase"] == "COMMITTED"
    assert_gated_in(code, box)
    assert_completed_by_system_for(code, user)
    [update] = entries("CONTAINER_CUSTOMS_UPDATE")
    assert (update.actor_kind, update.on_behalf_of) == ("SYSTEM", user.pk)


def test_io_running_again_writes_nothing_more():
    code, box = held_code()
    client, _ = gate_user()
    customs(client, box.pk, {"status": "CLEARED", "reason": REASON})
    assert_gated_in(code, box)
    before = written()

    run(lambda: gate_services.complete_pickup(SYSTEM, box.pk))
    # Đổi dữ kiện lần nữa (vẫn đủ điều kiện giao): không lệnh thứ hai.
    alert = create_alert(box, "SEAL_MISMATCH")
    resolve(client, box.pk, alert.pk, {"reason": REASON})

    assert len(yard_outs(box)) == 1
    assert len(entries("GATE_IN_COMPLETE")) == 1
    assert written()["orders"] == before["orders"]


def test_io_an_error_on_the_facts_path_keeps_the_truck_held():
    code, box = held_code()
    operations_services.create_order(
        SYSTEM,
        OrderKind.TRANSFER,
        box.pk,
        OrderOrigin.DISPATCHER,
        S("F7-20-1-1"),
        TargetSource.MANUAL,
    )
    client, _ = gate_user()

    response = customs(client, box.pk, {"status": "CLEARED", "reason": REASON})

    assert response.status_code == HTTPStatus.OK, response.content
    box.refresh_from_db()
    assert box.customs_status == "CLEARED"
    assert_still_held(code, box)
    assert entries("GATE_IN_COMPLETE") == []
    assert len(entries("CONTAINER_CUSTOMS_UPDATE")) == 1


def test_io_a_dismissed_held_attempt_is_not_gated_in():
    code, box = held_code()
    [attempt] = held_attempts(code)
    assert dismiss(gate_at(), attempt.pk).status_code == HTTPStatus.OK
    client, _ = gate_user()

    customs(client, box.pk, {"status": "CLEARED", "reason": REASON})

    assert visit(code).status == "APPROVED"
    assert yard_outs(box) == []
    assert entries("GATE_IN_COMPLETE") == []


def test_still_not_eligible_does_nothing():
    """Đổi dữ kiện mà container vẫn chưa đủ điều kiện giao (còn cảnh báo mở)."""
    code, box = pickup_code()
    create_alert(box, "SEAL_MISMATCH")
    confirmed_pickup(code)
    client, _ = gate_user()

    customs(client, box.pk, {"status": "CLEARED", "reason": REASON})

    assert_still_held(code, box)


def test_a_visit_being_confirmed_is_skipped_not_waited_for():
    """Lượt đang bị khóa (lần xác nhận khác đang giữ) thì `SKIP LOCKED` bỏ qua: không
    chờ, không lệnh."""
    code, box = held_code()
    Container.objects.filter(pk=box.pk).update(customs_status="CLEARED")
    calls: list[int] = []
    real = TruckVisit.objects.select_for_update

    def skip_everything(**kwargs):
        calls.append(1)
        assert kwargs == {"skip_locked": True}
        return real(**kwargs).none()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(TruckVisit.objects, "select_for_update", skip_everything)
        run(lambda: gate_services.complete_pickup(SYSTEM, box.pk))

    assert calls == [1]
    assert_still_held(code, box)


# ---------------------------------------------------------------------------
# Một lệnh lấy ra cho mỗi container (ràng buộc CSDL và kiểm trong code).
# ---------------------------------------------------------------------------


def test_ensure_pickup_order_returns_the_existing_order():
    box = placed(1, SLOT, direction="IMPORT", customs_status="CLEARED")
    actor = user_actor(UserFactory.create(role=Role.GATE))

    first = run(lambda: operations_services.ensure_pickup_order(actor, box.pk))
    audit = AuditEntry.objects.count()
    second = run(lambda: operations_services.ensure_pickup_order(actor, box.pk))

    assert first.created is True
    assert (second.order_id, second.order_code, second.created) == (
        first.order_id,
        first.order_code,
        False,
    )
    assert AuditEntry.objects.count() == audit
    assert len(yard_outs(box)) == 1


def test_the_database_refuses_a_second_open_yard_out():
    box = placed(1, SLOT, direction="IMPORT", customs_status="CLEARED")
    actor = user_actor(UserFactory.create(role=Role.GATE))
    order = run(lambda: operations_services.ensure_pickup_order(actor, box.pk))
    existing = WorkOrder.objects.get(pk=order.order_id)

    with pytest.raises(IntegrityError), transaction.atomic():
        WorkOrder.objects.create(
            code="L-999999",
            kind="YARD_OUT",
            container=box,
            status="PLANNING",
            origin="GATE",
        )

    # Lệnh đã kết thúc thì không tính.
    WorkOrder.objects.filter(pk=existing.pk).update(status="CANCELLED")
    WorkOrder.objects.create(
        code="L-999998",
        kind="YARD_OUT",
        container=box,
        status="CANCELLED",
        origin="GATE",
    )


def test_two_fact_changes_in_a_row_make_one_yard_out():
    """Hai lần đổi dữ kiện liên tiếp, lần nào container cũng đủ điều kiện giao: đúng
    một lệnh lấy ra (lần sau không còn lượt `HELD`, và `ensure_pickup_order` trả lệnh
    cũ)."""
    code, box = pickup_code(customs_status="CLEARED")
    first = create_alert(box, "SEAL_MISMATCH")
    second = create_alert(box, "VGM_EXCEEDED")
    confirmed_pickup(code)
    client, _ = gate_user()

    for alert in (first, second):
        response = resolve(client, box.pk, alert.pk, {"reason": REASON})
        assert response.status_code == HTTPStatus.OK, response.content
    customs(client, box.pk, {"status": "NOT_CLEARED", "reason": REASON})
    customs(client, box.pk, {"status": "CLEARED", "reason": REASON})

    assert_gated_in(code, box)
    assert len(entries("GATE_IN_COMPLETE")) == 1


# ---------------------------------------------------------------------------
# "Xe đang chờ": dòng HELD vừa đổi sang thành công.
# ---------------------------------------------------------------------------


def test_io_waiting_list_shows_a_just_resolved_held_row_for_ten_minutes():
    code, box = held_code()
    other, _ = held_code(2, slot="F7-11-1-1")
    client, _ = gate_user()
    customs(client, box.pk, {"status": "CLEARED", "reason": REASON})
    order = assert_gated_in(code, box)
    waiting = gate_at("IN-1")

    items = ok(waiting.get(WAITING_URL))["items"]

    assert [(item["truck_visit_code"], item["status"]) for item in items] == [
        (code, "RESOLVED"),
        (other, "OPEN"),
    ]
    resolved, still_open = items
    assert resolved["order_code"] == order.code
    assert resolved["kind"] == "HELD"
    assert resolved["closed_at"] is not None
    assert still_open["order_code"] is None

    LaneAttempt.objects.filter(truck_visit__code=code).update(
        closed_at=timezone.now() - timedelta(minutes=11),
    )

    items = ok(waiting.get(WAITING_URL))["items"]
    assert [item["truck_visit_code"] for item in items] == [other]


def test_waiting_list_of_another_lane_does_not_show_the_resolved_row():
    code, box = held_code()
    client, _ = gate_user()
    customs(client, box.pk, {"status": "CLEARED", "reason": REASON})
    assert_gated_in(code, box)

    assert ok(gate_at("IN-2").get(WAITING_URL))["items"] == []


def test_confirming_again_at_another_lane_moves_the_held_row_there():
    code, box = held_code()
    client = gate_at("IN-2")

    payload = ok(confirm(client, code, pickup_body_of([photo(client, code)])))

    assert payload["stage"] == "HELD"
    [attempt] = held_attempts(code)
    assert (attempt.lane, attempt.status) == ("IN-2", "OPEN")
    assert visit(code).lane_in == "IN-2"
    assert ok(gate_at("IN-1").get(WAITING_URL))["items"] == []
    [item] = ok(gate_at("IN-2").get(WAITING_URL))["items"]
    assert (item["truck_visit_code"], item["status"]) == (code, "OPEN")

    customs(gate_user()[0], box.pk, {"status": "CLEARED", "reason": REASON})

    assert_gated_in(code, box)
    assert ok(gate_at("IN-1").get(WAITING_URL))["items"] == []
    [item] = ok(gate_at("IN-2").get(WAITING_URL))["items"]
    assert (item["truck_visit_code"], item["status"]) == (code, "RESOLVED")


# ---------------------------------------------------------------------------
# Retro Epic 5 A1: dòng HELD của ca trước không được tự cho vào cổng.
# ---------------------------------------------------------------------------


def push_held_to_last_shift(code: str) -> None:
    """Đẩy dòng `HELD` `OPEN` của lượt về trước đầu ca hiện tại (xe bị giữ ca trước)."""
    since = gate_in_rules.waiting_since(timezone.now(), shift_clock())
    LaneAttempt.objects.filter(truck_visit__code=code, kind="HELD").update(
        created_at=since - timedelta(minutes=1),
    )


def test_io_held_in_this_shift_is_gated_in():
    code, box = held_code()
    client, user = gate_user()

    customs(client, box.pk, {"status": "CLEARED", "reason": REASON})

    assert_gated_in(code, box)
    assert_completed_by_system_for(code, user)


def test_io_held_in_the_last_shift_is_not_gated_in():
    """Xe bị giữ ca trước có thể đã bỏ về: container được thông quan thì lượt vẫn
    `APPROVED`, không lệnh, không nhật ký, dòng vẫn `OPEN` (còn ở "Cần xử lý" D1)."""
    code, box = held_code()
    push_held_to_last_shift(code)
    client, _ = gate_user()

    customs(client, box.pk, {"status": "CLEARED", "reason": REASON})

    assert_still_held(code, box)
    assert entries("GATE_IN_COMPLETE") == []


def test_io_only_the_visit_held_in_this_shift_is_gated_in():
    """Hai lượt cùng container: lượt giữ ca trước (giao dịch đổi loại để đăng ký được
    lượt thứ hai) và lượt giữ ca này. Chỉ lượt ca này vào cổng."""
    old, box = held_code()
    push_held_to_last_shift(old)
    GateTransaction.objects.filter(truck_visit__code=old).update(kind="EMPTY_PICKUP")
    customer_client, _ = customer()
    response = post(customer_client, pickup_body(container_number=box.number))
    assert response.status_code == HTTPStatus.OK, response.json()
    current = approved_code(response.json()["id"])
    _, payload = confirmed_pickup(current)
    assert payload["stage"] == "HELD"
    client, _ = gate_user()

    customs(client, box.pk, {"status": "CLEARED", "reason": REASON})

    assert_gated_in(current, box)
    [entry] = entries("GATE_IN_COMPLETE")
    assert entry.object_code == current
    assert visit(old).status == "APPROVED"
    assert [attempt.status for attempt in held_attempts(old)] == ["OPEN"]


def test_io_confirming_again_in_a_later_shift_replaces_the_held_row():
    """GATE xác nhận lại lượt có `HELD` `OPEN` ca trước, container vẫn chưa đủ điều
    kiện: dòng cũ `DISMISSED` (có `closed_at`), dòng `HELD` mới ở làn hiện tại, xe hiện
    ở "Xe đang chờ"; thông quan sau đó thì vào cổng."""
    code, box = held_code()
    push_held_to_last_shift(code)
    client = gate_at("IN-2")
    assert ok(client.get(WAITING_URL))["items"] == []

    payload = ok(confirm(client, code, pickup_body_of([photo(client, code)])))

    assert payload["stage"] == "HELD"
    old, new = held_attempts(code)
    assert (old.status, old.lane) == ("DISMISSED", "IN-1")
    assert old.closed_at is not None
    assert (new.status, new.lane) == ("OPEN", "IN-2")
    [entry] = entries("LANE_ATTEMPT_DISMISS")
    assert (entry.object_type, entry.object_code) == ("TruckVisit", code)
    assert entry.after == {
        "lane_attempt_id": old.pk,
        "kind": "HELD",
        "lane": "IN-1",
    }
    [item] = ok(client.get(WAITING_URL))["items"]
    assert (item["id"], item["truck_visit_code"]) == (new.pk, code)

    customs(gate_user()[0], box.pk, {"status": "CLEARED", "reason": REASON})

    current = visit(code)
    assert current.status == "GATED_IN"
    assert [attempt.status for attempt in held_attempts(code)] == [
        "DISMISSED",
        "RESOLVED",
    ]


def test_dispatcher_dismisses_an_old_held_row():
    """Điều độ/Quản trị bỏ dòng `HELD` của ca trước từ D1: `DISMISSED`, nhật ký ghi
    Điều độ; Quản lý thì 403."""
    code, _ = held_code()
    push_held_to_last_shift(code)
    [attempt] = held_attempts(code)
    refused(
        dismiss(logged_in(UserFactory.create(role=Role.MANAGER)), attempt.pk),
        ErrorCode.PERMISSION_DENIED,
    )
    dispatcher = UserFactory.create(role=Role.DISPATCHER_ADMIN)

    payload = ok(dismiss(logged_in(dispatcher), attempt.pk))

    assert payload["status"] == "DISMISSED"
    [entry] = entries("LANE_ATTEMPT_DISMISS")
    assert (entry.actor_id, entry.object_code) == (dispatcher.pk, code)
    assert entry.after["kind"] == "HELD"


# ---------------------------------------------------------------------------
# Đồng thời (PostgreSQL thật, hai luồng): xác nhận lại và đổi dữ kiện cùng lúc.
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_reconfirm_and_clearing_gate_in_once_without_deadlock():
    """Xác nhận lại lượt `HELD` (khóa lượt → block → Container) chạy cùng lúc với G5
    thông quan (khóa block → Container → lượt `SKIP LOCKED`): không deadlock, không lỗi
    thoát ra, đúng một lệnh lấy ra, lượt `GATED_IN`, lần thử `HELD` `RESOLVED`."""
    code, box = held_code()
    photo_ids = list(
        GatePhoto.objects.filter(truck_visit__code=code).values_list("pk", flat=True),
    )
    lane = next(item for item in gate_services.list_lanes() if item.code == "IN-1")
    gate_actor = user_actor(UserFactory.create(role=Role.GATE))
    other_gate = user_actor(UserFactory.create(role=Role.GATE))
    calls = [
        lambda: gate_services.confirm_gate_in(
            gate_actor,
            code,
            lane,
            gate_services.GateInConfirmation(
                container_number=None,
                seal_no=None,
                plate_no=PLATE,
                driver_name=DRIVER,
                photo_ids=photo_ids,
            ),
            plates.UNAVAILABLE,
        ),
        lambda: gate_services.update_container_facts(
            other_gate,
            box.pk,
            SetCustoms(status=CustomsStatus.CLEARED),
            reason=REASON,
        ),
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert errors == []
    assert len(successes) == len(calls)
    assert_gated_in(code, box)
    assert [attempt.status for attempt in held_attempts(code)] == ["RESOLVED"]
