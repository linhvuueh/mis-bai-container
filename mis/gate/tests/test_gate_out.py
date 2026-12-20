"""I/O Matrix story 5.8 phần A: gate-out, "Cho xe chờ" ở làn OUT, K3.

`GET /api/gate/truck-visits/{code}/gate-out` (`get_gate_out_status`), `POST` cùng đường
dẫn (`confirm_gate_out`), `POST .../gate-out/hold` (`hold_at_gate_out`), "Xe đang chờ"
của làn OUT và block-bay, giờ gate trên danh sách giao dịch / chi tiết lượt (K3).

Bãi, làn, cách đăng ký và duyệt như `test_gate_in.py`/`test_gate_in_pickup.py`: gọi qua
`django.test.Client` (chuỗi middleware thật). Xe lấy hàng vào cổng qua xác nhận gate-in
thật; lệnh lấy ra hoàn thành ở cabin thật (`operations.tests.orders.start`/`complete`).
Xe hạ hàng vào cổng qua xác nhận gate-in rồi một vòng `worker-realtime` thật. Bất biến
claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.common.actors import SYSTEM
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.gate.models import GatePhoto
from mis.gate.models import LaneAttempt
from mis.gate.models import TruckVisit
from mis.gate.rules.transaction import VIETNAM
from mis.gate.tests.test_api import URL as TRANSACTIONS_URL
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_api import customer
from mis.gate.tests.test_api import export_body
from mis.gate.tests.test_api import open_visit
from mis.gate.tests.test_api import pickup_body
from mis.gate.tests.test_api import post
from mis.gate.tests.test_gate_in import PLATE_STORED
from mis.gate.tests.test_gate_in import VOYAGES
from mis.gate.tests.test_gate_in import _settings
from mis.gate.tests.test_gate_in import _yard
from mis.gate.tests.test_gate_in import apply_now
from mis.gate.tests.test_gate_in import body as drop_body
from mis.gate.tests.test_gate_in import confirm
from mis.gate.tests.test_gate_in import entries
from mis.gate.tests.test_gate_in import gate_at
from mis.gate.tests.test_gate_in import ok
from mis.gate.tests.test_gate_in import photo
from mis.gate.tests.test_gate_in import refused
from mis.gate.tests.test_gate_in import visit
from mis.gate.tests.test_gate_in_pickup import PLATE
from mis.gate.tests.test_gate_in_pickup import WAITING_URL
from mis.gate.tests.test_gate_in_pickup import assert_gated_in
from mis.gate.tests.test_gate_in_pickup import confirmed_pickup
from mis.gate.tests.test_gate_in_pickup import pickup_code
from mis.gate.tests.test_truck_visits import approved_code
from mis.operations import services as operations_services
from mis.operations.models import WorkOrder
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import run
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

RESULT_FIELDS = {"code", "status", "kind", "gated_in_at", "gated_out_at", "lane_out"}
STATUS_FIELDS = {
    "code",
    "status",
    "kind",
    "container_number",
    "container_number_display",
    "expected_seal",
    "plate_no_in",
    "gated_in_at",
    "lane_in",
    "gated_out_at",
    "lane_out",
    "deliver_ok",
    "deliver_reasons",
    "order_code",
    "order_done",
    "blocker",
}
HOLD_FIELDS = {"code", "kind", "lane"}
HELD_MESSAGE = "Bị giữ · Container còn cảnh báo mở: Sai seal. Chưa gate-out được."
CONTAINER_SEAL = "SL-77"


@pytest.fixture(autouse=True)
def _gate_yard(settings):
    _settings(settings)
    _yard()
    yield
    assert_claims_match_orders()


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def out_url(code: str) -> str:
    return f"/api/gate/truck-visits/{code}/gate-out"


def gate_out(client: Client, code: str, data: dict[str, Any], key: str | None = None):
    return client.post(
        out_url(code),
        data=data,
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def hold(client: Client, code: str, key: str | None = None):
    return client.post(
        f"{out_url(code)}/hold",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def out_body(
    photo_ids: list[int],
    box: Container | None = None,
    **overrides: Any,
) -> dict[str, Any]:
    """Body gate-out: biển số như lúc gate-in (khác cách viết), ảnh; xe lấy hàng thêm
    số container (viết thường, có khoảng trắng) và seal của container."""
    data: dict[str, Any] = {"plate_no": " 51c-123.45 ", "photo_ids": photo_ids}
    if box is not None:
        data["container_number"] = f" {box.number.lower()} "
        data["seal_no"] = box.seal_no.lower() or None
    return {**data, **overrides}


def pickup_in(
    serial: int = 1,
    slot: str | None = None,
    **values: Any,
) -> tuple[str, Container, WorkOrder]:
    """Xe lấy hàng đã vào cổng (container đã thông quan, không cảnh báo); lệnh lấy ra
    còn `RELEASED`. Trả (mã lượt, container, lệnh)."""
    code, box = pickup_code(
        serial,
        slot=slot,
        customs_status="CLEARED",
        **values,
    )
    confirmed_pickup(code)
    return code, box, assert_gated_in(code, box)


def finish(order: WorkOrder) -> None:
    """Lái RTG bắt đầu rồi hoàn thành lệnh lấy ra: container lên xe (`ON_TRUCK`)."""
    complete(start(view(order.pk)))


def pickup_on_truck(
    serial: int = 1,
    slot: str | None = None,
    **values: Any,
) -> tuple[str, Container, WorkOrder]:
    code, box, order = pickup_in(serial, slot, **values)
    finish(order)
    box.refresh_from_db()
    assert box.stage == "ON_TRUCK"
    return code, box, order


def drop_in(client: Client | None = None, serial: int = 75954) -> tuple[str, WorkOrder]:
    """Xe hạ hàng (container `serial`) của Khách hàng `client` đã vào cổng (một vòng
    worker-realtime giữ ô theo luật dự phòng). Trả (mã lượt, lệnh hạ bãi)."""
    if client is None:
        client, _ = customer()
    number = container_number(serial)
    vessel_visit = open_visit(voyage_no=f"{next(VOYAGES):03d}N")
    response = post(client, export_body(vessel_visit, container_number=number))
    assert response.status_code == HTTPStatus.OK, response.json()
    code = approved_code(response.json()["id"])
    gate = gate_at()
    ok(confirm(gate, code, drop_body([photo(gate, code)], container_number=number)))
    apply_now(code)
    current = visit(code)
    assert current.status == "GATED_IN"
    return code, WorkOrder.objects.get(pk=current.gate_order_id)


def written(box: Container | None = None) -> dict[str, Any]:
    """Mọi thứ gate-out có thể ghi (để so "không ghi gì")."""
    return {
        "visits": list(TruckVisit.objects.order_by("pk").values()),
        "photos": list(GatePhoto.objects.order_by("pk").values()),
        "attempts": list(LaneAttempt.objects.order_by("pk").values()),
        "events": OperationEvent.objects.count(),
        "audit": AuditEntry.objects.count(),
        "stage": None if box is None else Container.objects.get(pk=box.pk).stage,
    }


def waiting(client: Client) -> list[dict[str, Any]]:
    return ok(client.get(WAITING_URL))["items"]


def no_plate_in_logs() -> None:
    for entry in AuditEntry.objects.all():
        assert PLATE_STORED not in f"{entry.before} {entry.after} {entry.reason}"


# ---------------------------------------------------------------------------
# Xác nhận gate-out.
# ---------------------------------------------------------------------------


def test_io_pickup_gate_out_departs_the_container_through_the_gate():
    code, box, order = pickup_on_truck()
    client = gate_at("OUT-1")
    photo_id = photo(client, code)
    gated_in_at = visit(code).gated_in_at

    payload = ok(gate_out(client, code, out_body([photo_id], box)))

    assert set(payload) == RESULT_FIELDS
    current = visit(code)
    assert current.status == "GATED_OUT"
    assert current.gated_out_at is not None
    assert current.lane_out == "OUT-1"
    assert payload["status"] == "GATED_OUT"
    assert payload["kind"] == "IMPORT_PICKUP"
    assert payload["lane_out"] == "OUT-1"
    assert payload["gated_out_at"] is not None
    assert payload["gated_in_at"] is not None
    assert current.gated_in_at == gated_in_at
    box.refresh_from_db()
    assert (box.stage, box.exit_via) == ("DEPARTED", "GATE")
    [event] = OperationEvent.objects.filter(kind="GATE_OUT")
    assert (event.container_id, event.cause, event.order_id, event.order_kind) == (
        box.pk,
        "ORDER",
        order.pk,
        "YARD_OUT",
    )
    assert event.equipment_id == WorkOrder.objects.get(pk=order.pk).rtg_id
    assert event.dst_block_code == event.src_block_code == ""
    [entry] = entries("GATE_OUT_CONFIRM")
    assert entry.actor_kind == "USER"
    assert entry.object_code == code
    assert entry.before == {"status": "GATED_IN"}
    assert entry.after == {
        "status": "GATED_OUT",
        "transaction_id": current.transaction_id,
        "container_id": box.pk,
        "kind": "IMPORT_PICKUP",
        "lane": "OUT-1",
        "photo_ids": [photo_id],
        "photo_check": "UNAVAILABLE",
        "order_id": order.pk,
    }
    assert GatePhoto.objects.get(pk=photo_id).confirmed_at is not None
    no_plate_in_logs()


def test_io_drop_gate_out_leaves_the_container_in_the_yard():
    code, order = drop_in()
    client = gate_at("OUT-2")
    photo_id = photo(client, code)
    container = Container.objects.get(pk=order.container_id)
    events = OperationEvent.objects.count()

    payload = ok(gate_out(client, code, {"plate_no": PLATE, "photo_ids": [photo_id]}))

    assert payload["status"] == "GATED_OUT"
    assert payload["kind"] == "EXPORT_DROP"
    assert payload["lane_out"] == "OUT-2"
    current = visit(code)
    assert (current.status, current.lane_out) == ("GATED_OUT", "OUT-2")
    assert Container.objects.get(pk=container.pk).stage == container.stage
    assert OperationEvent.objects.count() == events
    assert not OperationEvent.objects.filter(kind="GATE_OUT").exists()
    [entry] = entries("GATE_OUT_CONFIRM")
    assert entry.after["order_id"] is None
    assert entry.after["kind"] == "EXPORT_DROP"
    no_plate_in_logs()


def test_io_drop_gate_out_ignores_container_number_and_seal():
    code, _ = drop_in()
    client = gate_at("OUT-1")
    data = out_body(
        [photo(client, code)],
        container_number="KHÁC 1",
        seal_no="ZZ",
    )

    assert ok(gate_out(client, code, data))["status"] == "GATED_OUT"


def test_io_pickup_not_done_is_refused_without_writing():
    code, box, order = pickup_in()
    client = gate_at("OUT-1")
    data = out_body([photo(client, code)], box)
    before = written(box)

    payload = refused(gate_out(client, code, data), ErrorCode.PICKUP_NOT_DONE)

    assert payload["message"] == (
        f"Lệnh lấy ra {order.code} chưa xong. Container chưa được đặt lên xe."
    )
    assert written(box) == before


def test_io_held_container_is_refused_without_writing():
    code, box, _ = pickup_on_truck()
    create_alert(box, "SEAL_MISMATCH")
    client = gate_at("OUT-1")
    data = out_body([photo(client, code)], box)
    before = written(box)

    payload = refused(gate_out(client, code, data), ErrorCode.CONTAINER_HELD)

    assert payload["message"] == HELD_MESSAGE
    assert written(box) == before


def test_io_wrong_plate_is_refused_without_writing():
    code, box, _ = pickup_on_truck()
    client = gate_at("OUT-1")
    data = out_body([photo(client, code)], box, plate_no="51C-999.99")
    before = written(box)

    payload = refused(gate_out(client, code, data), ErrorCode.GATE_OUT_MISMATCH)

    assert set(payload["fields"]) == {"plate_no"}
    assert written(box) == before


def test_io_bad_plate_is_validation_error_without_writing():
    code, box, _ = pickup_on_truck()
    client = gate_at("OUT-1")
    data = out_body([photo(client, code)], box, plate_no="   ")
    before = written(box)

    payload = refused(gate_out(client, code, data), ErrorCode.VALIDATION_ERROR)

    assert set(payload["fields"]) == {"plate_no"}
    assert written(box) == before


@pytest.mark.parametrize(
    ("overrides", "fields"),
    [
        pytest.param(
            {"container_number": container_number(99)},
            {"container_number"},
            id="container",
        ),
        pytest.param({"seal_no": "SL-78"}, {"seal_no"}, id="seal"),
        pytest.param({"seal_no": None}, {"seal_no"}, id="missing-seal"),
        pytest.param(
            {"container_number": container_number(99), "seal_no": "X"},
            {"container_number", "seal_no"},
            id="both",
        ),
    ],
)
def test_io_wrong_container_or_seal_is_refused_without_writing(overrides, fields):
    code, box, _ = pickup_on_truck(seal_no=CONTAINER_SEAL)
    client = gate_at("OUT-1")
    data = out_body([photo(client, code)], box, **overrides)
    before = written(box)

    payload = refused(gate_out(client, code, data), ErrorCode.GATE_OUT_MISMATCH)

    assert set(payload["fields"]) == fields
    assert written(box) == before


def test_io_seal_is_compared_after_normalizing():
    code, box, _ = pickup_on_truck(seal_no=CONTAINER_SEAL)
    client = gate_at("OUT-1")
    data = out_body([photo(client, code)], box, seal_no=" sl - 77 ")

    assert ok(gate_out(client, code, data))["status"] == "GATED_OUT"


def test_io_container_without_seal_accepts_the_typed_seal():
    code, box, _ = pickup_on_truck()
    assert box.seal_no == ""
    client = gate_at("OUT-1")
    data = out_body([photo(client, code)], box, seal_no="ZX-1")

    assert ok(gate_out(client, code, data))["status"] == "GATED_OUT"


def test_io_pickup_requires_the_container_number():
    code, box, _ = pickup_on_truck()
    client = gate_at("OUT-1")
    data = out_body([photo(client, code)], box, container_number=None)
    before = written(box)

    payload = refused(gate_out(client, code, data), ErrorCode.VALIDATION_ERROR)

    assert set(payload["fields"]) == {"container_number"}
    assert written(box) == before


def test_io_only_gate_in_photos_is_photo_required():
    code, box, _ = pickup_on_truck()
    gate_in_photos = list(
        GatePhoto.objects.filter(truck_visit__code=code).values_list("pk", flat=True),
    )
    assert gate_in_photos
    client = gate_at("OUT-1")
    before = written(box)

    responses = [
        gate_out(client, code, out_body(gate_in_photos, box)),
        gate_out(client, code, out_body([], box)),
    ]

    for response in responses:
        refused(response, ErrorCode.PHOTO_REQUIRED)
    assert written(box) == before


def test_io_photo_of_another_visit_is_photo_required():
    code, box, _ = pickup_on_truck()
    other, _, _ = pickup_in(2, slot="F7-12-1-1")
    client = gate_at("OUT-1")
    data = out_body([photo(client, code), photo(client, other)], box)

    refused(gate_out(client, code, data), ErrorCode.PHOTO_REQUIRED)

    assert visit(code).status == "GATED_IN"


def test_io_not_gated_in_is_refused():
    code, _ = pickup_code(customs_status="CLEARED")
    client = gate_at("OUT-1")

    payload = refused(
        gate_out(client, code, out_body([1])),
        ErrorCode.TRUCK_VISIT_NOT_OPEN,
    )
    read = refused(client.get(out_url(code)), ErrorCode.TRUCK_VISIT_NOT_OPEN)

    message = f"{code} chưa gate-in. Xe cần vào làn IN trước."
    assert payload["message"] == read["message"] == message


def test_io_already_gated_out_is_refused_with_the_time():
    code, box, _ = pickup_on_truck()
    client = gate_at("OUT-1")
    ok(gate_out(client, code, out_body([photo(client, code)], box)))
    before = written(box)

    payload = refused(
        gate_out(client, code, out_body([1], box)),
        ErrorCode.TRUCK_VISIT_NOT_OPEN,
    )

    gated_out_at = visit(code).gated_out_at
    assert gated_out_at is not None
    time = gated_out_at.astimezone(VIETNAM).strftime("%H:%M")
    assert payload["message"] == f"{code} đã gate-out lúc {time}."
    assert written(box) == before


@pytest.mark.parametrize("lane", ["IN-1", None])
def test_io_in_lane_or_no_lane_is_refused(lane):
    code, box, _ = pickup_on_truck()
    client = gate_at(lane)

    payload = refused(
        gate_out(client, code, out_body([1], box)),
        ErrorCode.GATE_LANE_REQUIRED,
    )
    held = refused(hold(client, code), ErrorCode.GATE_LANE_REQUIRED)

    assert payload["message"] == held["message"] == "Chọn làn OUT để gate-out."
    assert visit(code).status == "GATED_IN"


def test_io_unknown_visit_is_404():
    client = gate_at("OUT-1")

    refused(gate_out(client, "LX-999999", out_body([1])), ErrorCode.NOT_FOUND)
    refused(client.get(out_url("LX-999999")), ErrorCode.NOT_FOUND)
    refused(hold(client, "LX-999999"), ErrorCode.NOT_FOUND)


def test_io_replay_returns_the_stored_reply_without_writing_again():
    code, box, _ = pickup_on_truck()
    client = gate_at("OUT-1")
    data = out_body([photo(client, code)], box)
    key = str(uuid4())

    first = ok(gate_out(client, code, data, key))
    second = ok(gate_out(client, f" {code.lower()} ", data, key))

    assert second == first
    assert OperationEvent.objects.filter(kind="GATE_OUT").count() == 1
    assert len(entries("GATE_OUT_CONFIRM")) == 1


def test_io_replay_with_another_body_is_idempotency_mismatch():
    code, box, _ = pickup_on_truck()
    client = gate_at("OUT-1")
    photo_id = photo(client, code)
    key = str(uuid4())
    ok(gate_out(client, code, out_body([photo_id], box), key))

    refused(
        gate_out(client, code, out_body([photo_id], box, plate_no="51C-1"), key),
        ErrorCode.IDEMPOTENCY_MISMATCH,
    )


@pytest.mark.parametrize("role", [r for r in Role if r is not Role.GATE])
def test_only_gate_reaches_the_gate_out_endpoints(role):
    code, box, _ = pickup_on_truck()
    client = client_for(role)

    responses = [
        client.get(out_url(code)),
        gate_out(client, code, out_body([1], box)),
        hold(client, code),
    ]

    for response in responses:
        refused(response, ErrorCode.PERMISSION_DENIED)


# ---------------------------------------------------------------------------
# Đọc G4.
# ---------------------------------------------------------------------------


def test_io_read_pickup_with_the_order_not_done():
    code, box, order = pickup_in(seal_no=CONTAINER_SEAL)
    client = gate_at("OUT-1")

    payload = ok(client.get(out_url(f" {code.lower()} ")))

    assert set(payload) == STATUS_FIELDS
    assert payload["code"] == code
    assert payload["status"] == "GATED_IN"
    assert payload["kind"] == "IMPORT_PICKUP"
    assert payload["container_number"] == box.number
    assert payload["expected_seal"] == CONTAINER_SEAL
    assert payload["plate_no_in"] == PLATE_STORED
    assert payload["lane_in"] == "IN-1"
    assert payload["gated_in_at"] is not None
    assert (payload["gated_out_at"], payload["lane_out"]) == (None, None)
    assert (payload["deliver_ok"], payload["deliver_reasons"]) == (True, [])
    assert (payload["order_code"], payload["order_done"]) == (order.code, False)
    assert payload["blocker"] == {
        "code": "PICKUP_NOT_DONE",
        "message": (
            f"Lệnh lấy ra {order.code} chưa xong. Container chưa được đặt lên xe."
        ),
    }


def test_io_read_pickup_held_after_the_order_is_done():
    code, box, _ = pickup_on_truck()
    create_alert(box, "SEAL_MISMATCH")
    client = gate_at("OUT-1")

    payload = ok(client.get(out_url(code)))

    assert payload["order_done"] is True
    assert payload["deliver_ok"] is False
    assert payload["deliver_reasons"] == ["Container còn cảnh báo mở: Sai seal."]
    assert payload["expected_seal"] == ""
    assert payload["blocker"] == {"code": "CONTAINER_HELD", "message": HELD_MESSAGE}


def test_io_read_pickup_ready_and_after_gate_out():
    code, box, _ = pickup_on_truck()
    client = gate_at("OUT-1")

    ready = ok(client.get(out_url(code)))
    ok(gate_out(client, code, out_body([photo(client, code)], box)))
    after = ok(client.get(out_url(code)))

    assert ready["blocker"] is None
    assert ready["order_done"] is True
    assert after["status"] == "GATED_OUT"
    assert after["lane_out"] == "OUT-1"
    assert after["gated_out_at"] is not None
    assert after["blocker"] is None


def test_io_read_drop():
    code, _ = drop_in()
    client = gate_at("OUT-1")

    payload = ok(client.get(out_url(code)))

    assert payload["kind"] == "EXPORT_DROP"
    assert (payload["deliver_ok"], payload["deliver_reasons"]) == (True, [])
    assert (payload["order_code"], payload["order_done"]) == (None, None)
    assert payload["blocker"] is None
    assert payload["plate_no_in"] == PLATE_STORED


def test_reading_writes_nothing():
    code, box, _ = pickup_in()
    client = gate_at("OUT-1")
    before = written(box)

    ok(client.get(out_url(code)))

    assert written(box) == before


# ---------------------------------------------------------------------------
# "Cho xe chờ" ở làn OUT, "Xe đang chờ".
# ---------------------------------------------------------------------------


def test_io_hold_while_the_order_is_not_done():
    code, _, order = pickup_in()
    client = gate_at("OUT-1")

    payload = ok(hold(client, code))

    assert set(payload) == HOLD_FIELDS
    assert payload == {"code": code, "kind": "PICKUP_NOT_DONE", "lane": "OUT-1"}
    [attempt] = LaneAttempt.objects.filter(truck_visit__code=code, status="OPEN")
    assert (attempt.kind, attempt.lane) == ("PICKUP_NOT_DONE", "OUT-1")
    assert visit(code).status == "GATED_IN"
    [item] = waiting(client)
    assert item["id"] == attempt.pk
    assert item["kind"] == "PICKUP_NOT_DONE"
    assert item["status"] == "OPEN"
    assert item["order_code"] == order.code
    assert item["lane_direction"] == "OUT"
    assert item["lane_label"] == "Làn OUT 1"
    [entry] = entries("LANE_ATTEMPT_OPEN")
    assert entry.after == {
        "lane_attempt_id": attempt.pk,
        "kind": "PICKUP_NOT_DONE",
        "lane": "OUT-1",
    }
    # Làn IN không thấy dòng của làn OUT.
    assert waiting(gate_at("IN-1")) == []


def test_io_hold_when_the_container_is_held():
    code, box, _ = pickup_on_truck()
    create_alert(box, "SEAL_MISMATCH")
    client = gate_at("OUT-1")

    payload = ok(hold(client, code))

    assert payload == {"code": code, "kind": "HELD", "lane": "OUT-1"}
    [item] = waiting(client)
    assert (item["kind"], item["lane_direction"], item["order_code"]) == (
        "HELD",
        "OUT",
        None,
    )


def test_io_hold_without_blocker_is_no_mismatch():
    code, box, _ = pickup_on_truck()
    client = gate_at("OUT-1")
    before = written(box)

    payload = refused(hold(client, code), ErrorCode.NO_MISMATCH)

    assert payload["message"] == "Không có gì chặn gate-out. Xác nhận gate-out."
    assert written(box) == before


def test_hold_refuses_a_drop_visit_and_a_visit_not_gated_in():
    drop, _ = drop_in()
    approved, _ = pickup_code(2, slot="F7-12-1-1")
    client = gate_at("OUT-1")

    refused(hold(client, drop), ErrorCode.TRUCK_VISIT_NOT_OPEN)
    refused(hold(client, approved), ErrorCode.TRUCK_VISIT_NOT_OPEN)

    assert not LaneAttempt.objects.filter(lane="OUT-1").exists()


def test_hold_again_keeps_the_row_and_moves_it_to_the_current_lane():
    code, _, _ = pickup_in()
    ok(hold(gate_at("OUT-1"), code))

    payload = ok(hold(gate_at("OUT-2"), code))

    assert payload["lane"] == "OUT-2"
    [attempt] = LaneAttempt.objects.filter(truck_visit__code=code)
    assert (attempt.status, attempt.lane) == ("OPEN", "OUT-2")
    assert len(entries("LANE_ATTEMPT_OPEN")) == 1


def test_hold_after_the_blocker_changes_dismisses_the_stale_row():
    code, box, order = pickup_in()
    client = gate_at("OUT-1")
    assert ok(hold(client, code))["kind"] == "PICKUP_NOT_DONE"
    stale = LaneAttempt.objects.get(truck_visit__code=code)
    finish(order)
    box.refresh_from_db()
    create_alert(box, "SEAL_MISMATCH")

    payload = ok(hold(client, code))

    assert payload["kind"] == "HELD"
    [attempt] = LaneAttempt.objects.filter(truck_visit__code=code, status="OPEN")
    assert attempt.kind == "HELD"
    stale.refresh_from_db()
    assert stale.status == "DISMISSED"
    assert stale.closed_at is not None
    # "Xe đang chờ" chỉ còn một dòng, lý do mới.
    [item] = waiting(client)
    assert (item["id"], item["kind"]) == (attempt.pk, "HELD")


def test_io_gate_out_after_waiting_resolves_the_row_shown_for_ten_minutes():
    code, box, order = pickup_in()
    client = gate_at("OUT-1")
    ok(hold(client, code))
    finish(order)
    box.refresh_from_db()

    ok(gate_out(client, code, out_body([photo(client, code)], box)))

    [attempt] = LaneAttempt.objects.filter(truck_visit__code=code)
    assert attempt.status == "RESOLVED"
    assert attempt.closed_at is not None
    [item] = waiting(client)
    assert (item["id"], item["status"], item["lane_direction"]) == (
        attempt.pk,
        "RESOLVED",
        "OUT",
    )
    assert item["order_code"] == order.code
    LaneAttempt.objects.filter(pk=attempt.pk).update(
        closed_at=timezone.now() - timedelta(minutes=11),
    )
    assert waiting(client) == []


# ---------------------------------------------------------------------------
# K3: block-bay và giờ gate.
# ---------------------------------------------------------------------------


def _block_bay(order: WorkOrder) -> dict[str, Any]:
    order.refresh_from_db()
    assert order.target_block is not None
    return {"block_code": order.target_block.code, "bay": order.target_bay}


def _items(client: Client) -> dict[str | None, dict[str, Any]]:
    response = client.get(TRANSACTIONS_URL)
    assert response.status_code == HTTPStatus.OK, response.content
    return {item["truck_visit_code"]: item for item in response.json()["items"]}


def _list_queries(client: Client) -> int:
    with CaptureQueriesContext(connection) as queries:
        response = client.get(TRANSACTIONS_URL)
    assert response.status_code == HTTPStatus.OK
    return len(queries)


def _customer_pickup(client: Client, serial: int, slot: str) -> tuple[str, Container]:
    """Xe lấy hàng (container đã thông quan ở `slot`) của Khách hàng `client`, đã vào
    cổng."""
    box = placed(serial, slot, direction="IMPORT", customs_status="CLEARED")
    response = post(client, pickup_body(container_number=box.number))
    assert response.status_code == HTTPStatus.OK, response.json()
    code = approved_code(response.json()["id"])
    confirmed_pickup(code)
    return code, box


def test_io_k3_list_shows_block_bay_and_gate_times():
    client, _ = customer()
    drop, drop_order = drop_in(client)
    pickup, pickup_box = _customer_pickup(client, 1, "F7-10-1-1")
    client.get(TRANSACTIONS_URL)  # Nạp phiên lần đầu.
    few = _list_queries(client)
    gone, gone_box = _customer_pickup(client, 2, "F7-12-1-1")
    gone_order = WorkOrder.objects.get(pk=visit(gone).gate_order_id)
    finish(gone_order)
    gone_box.refresh_from_db()
    gate = gate_at("OUT-1")
    ok(gate_out(gate, gone, out_body([photo(gate, gone)], gone_box)))
    drop_in(client, serial=75955)
    _customer_pickup(client, 3, "F7-14-1-1")

    many = _list_queries(client)
    items = _items(client)

    assert many == few
    drop_visit = items[drop]["visit"]
    assert drop_visit["status"] == "GATED_IN"
    assert drop_visit["gated_in_at"] is not None
    assert drop_visit["gated_out_at"] is None
    assert drop_visit["slot"] == _block_bay(drop_order)
    assert items[pickup]["visit"]["slot"] == {"block_code": "F7", "bay": 10}
    gone_visit = items[gone]["visit"]
    assert gone_visit["status"] == "GATED_OUT"
    assert gone_visit["gated_out_at"] is not None
    assert gone_visit["slot"] is None
    assert pickup_box.pk != gone_box.pk
    # Không lộ biển số ra K3.
    assert PLATE_STORED not in str(items)


def test_k3_slot_is_null_when_the_drop_off_order_is_cancelled():
    """K3 không chỉ xe tới ô đích của lệnh hạ bãi đã hủy khi lượt vẫn `GATED_IN` (vd.
    lệnh dọn e2e hay sửa tồn bãi hủy lệnh cổng của xe đã vào cổng)."""
    client, _ = customer()
    drop, drop_order = drop_in(client)
    assert _items(client)[drop]["visit"]["slot"] == _block_bay(drop_order)

    run(
        lambda: operations_services.cancel_order_core(
            SYSTEM,
            drop_order.pk,
            view(drop_order.pk).version,
            "Hủy lệnh cổng",
            cleanup=True,
        ),
    )

    drop_visit = _items(client)[drop]["visit"]
    assert drop_visit["status"] == "GATED_IN"
    assert drop_visit["slot"] is None


def test_k3_slot_is_null_once_the_container_is_on_the_truck_and_before_gate_in():
    client, _ = customer()
    code, _ = _customer_pickup(client, 1, "F7-10-1-1")
    order = WorkOrder.objects.get(pk=visit(code).gate_order_id)
    other = placed_pickup_approved(client)

    finish(order)
    items = _items(client)

    assert items[code]["visit"]["status"] == "GATED_IN"
    assert items[code]["visit"]["slot"] is None
    assert items[other]["visit"] == {
        "status": "APPROVED",
        "gated_in_at": None,
        "gated_out_at": None,
        "slot": None,
    }


def placed_pickup_approved(client: Client) -> str:
    """Xe lấy hàng của Khách hàng `client` đã duyệt, chưa vào cổng."""
    box = placed(5, "F7-16-1-1", direction="IMPORT")
    response = post(client, pickup_body(container_number=box.number))
    assert response.status_code == HTTPStatus.OK, response.json()
    return approved_code(response.json()["id"])


def test_k3_transaction_without_visit_has_null_visit():
    client, _ = customer()
    response = post(client, export_body(open_visit(voyage_no="901N")))
    assert response.status_code == HTTPStatus.OK

    [item] = client.get(TRANSACTIONS_URL).json()["items"]

    assert item["visit"] is None


def test_io_k3_truck_visit_detail_carries_gate_out_and_slot():
    client, _ = customer()
    drop, drop_order = drop_in(client)
    pickup, box = _customer_pickup(client, 1, "F7-10-1-1")
    finish(WorkOrder.objects.get(pk=visit(pickup).gate_order_id))
    box.refresh_from_db()
    gate = gate_at("OUT-3")
    ok(gate_out(gate, pickup, out_body([photo(gate, pickup)], box)))

    drop_body_json = ok(client.get(f"/api/truck-visits/{drop}"))
    pickup_body_json = ok(client.get(f"/api/truck-visits/{pickup}"))

    assert drop_body_json["slot"] == _block_bay(drop_order)
    assert drop_body_json["transaction"]["visit"]["slot"] == drop_body_json["slot"]
    assert (drop_body_json["gated_out_at"], drop_body_json["lane_out"]) == (None, None)
    assert pickup_body_json["status"] == "GATED_OUT"
    assert pickup_body_json["gated_out_at"] is not None
    assert pickup_body_json["lane_out"] == {"code": "OUT-3", "label": "Làn OUT 3"}
    assert pickup_body_json["slot"] is None
    # Doanh nghiệp khác: 404 như cũ.
    other, _ = customer()
    refused(other.get(f"/api/truck-visits/{pickup}"), ErrorCode.NOT_FOUND)
