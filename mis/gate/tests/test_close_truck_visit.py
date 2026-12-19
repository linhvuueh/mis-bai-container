"""I/O Matrix retro Epic 5 A5: Điều độ/Quản trị đóng lượt xe kẹt, kèm lý do.

`POST /api/truck-visits/{code}/close` (`close_truck_visit`): lượt chưa ra cổng sang
`CLOSED`, giao dịch sang `CLOSED` (Khách hàng đăng ký lại được); lệnh cổng chưa bắt đầu
bị hủy, container hạ hàng `EXPECTED` do giao dịch tạo thì `VOID`, container lấy hàng đã
lên xe thì rời cảng qua cổng, lần thử ở làn còn mở bị bỏ; G2, G4 báo lượt đã đóng.

Lượt xe dựng qua API thật như `test_gate_in.py`, `test_gate_in_pickup.py`,
`test_gate_out.py` (đăng ký, duyệt, xác nhận gate-in, worker-realtime, cabin). Bất biến
claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.db.models.functions import Now

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.common.actors import SYSTEM
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.tests.factories import create_alert
from mis.gate import services
from mis.gate.models import GatePhoto
from mis.gate.models import GateTransaction
from mis.gate.models import LaneAttempt
from mis.gate.models import TruckVisit
from mis.gate.rules import gate_in as gate_in_rules
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_api import customer
from mis.gate.tests.test_api import logged_in
from mis.gate.tests.test_api import pickup_body
from mis.gate.tests.test_api import post
from mis.gate.tests.test_gate_in import CONTAINER
from mis.gate.tests.test_gate_in import _settings
from mis.gate.tests.test_gate_in import _yard
from mis.gate.tests.test_gate_in import body as drop_body
from mis.gate.tests.test_gate_in import confirm
from mis.gate.tests.test_gate_in import confirmed
from mis.gate.tests.test_gate_in import cycle
from mis.gate.tests.test_gate_in import drop_code
from mis.gate.tests.test_gate_in import gate_at
from mis.gate.tests.test_gate_in import gate_order
from mis.gate.tests.test_gate_in import ok
from mis.gate.tests.test_gate_in import photo
from mis.gate.tests.test_gate_in import refused
from mis.gate.tests.test_gate_in import visit
from mis.gate.tests.test_gate_in_pickup import PLATE_STORED
from mis.gate.tests.test_gate_in_pickup import held_code
from mis.gate.tests.test_gate_in_pickup import pickup_body_of
from mis.gate.tests.test_gate_in_pickup import pickup_code
from mis.gate.tests.test_gate_out import drop_in
from mis.gate.tests.test_gate_out import finish
from mis.gate.tests.test_gate_out import gate_out
from mis.gate.tests.test_gate_out import out_body
from mis.gate.tests.test_gate_out import out_url
from mis.gate.tests.test_gate_out import pickup_in
from mis.gate.tests.test_gate_out import pickup_on_truck
from mis.gate.tests.test_pickup_flow import ABOVE
from mis.gate.tests.test_pickup_flow import apply_reshuffle_job
from mis.gate.tests.test_pickup_flow import buried_pickup_gated_in
from mis.operations import services as operations_services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.tests.orders import HELD_REASON
from mis.optimization.models import OptimizationJob
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import leaving_of
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import run
from mis.operations.tests.orders import start
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import view
from mis.operations.tests.test_reshuffle_chain import chain
from mis.operations.tests.test_reshuffle_chain import source_of
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

REASON = "Xe bỏ về, khách đã báo hủy chuyến"
GATE_IN_STATUS_URL = "/api/gate/truck-visits/{code}/gate-in"


@pytest.fixture(autouse=True)
def _gate_yard(settings):
    _settings(settings)
    _yard()
    yield
    assert_claims_match_orders()


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def close_url(code: str) -> str:
    return f"/api/truck-visits/{code}/close"


def close(
    code: str,
    reason: str | None = REASON,
    *,
    client: Client | None = None,
    key: str | None = None,
):
    client = client or client_for(Role.DISPATCHER_ADMIN)
    return client.post(
        close_url(code),
        data={} if reason is None else {"reason": reason},
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def transaction_of(code: str) -> GateTransaction:
    return GateTransaction.objects.get(truck_visit__code=code)


def stage_of(container_id: int) -> str:
    return Container.objects.get(pk=container_id).stage


def close_entries() -> list[AuditEntry]:
    return list(
        AuditEntry.objects.filter(action=services.ACTION_TRUCK_VISIT_CLOSE).order_by(
            "pk",
        ),
    )


def assert_closed(code: str, payload: dict[str, Any]) -> TruckVisit:
    current = visit(code)
    assert current.status == "CLOSED"
    assert current.closed_at is not None
    assert current.close_reason == REASON
    # Không phải xe ra cổng thật.
    assert (current.lane_out, current.gated_out_at) == ("", None)
    assert transaction_of(code).status == "CLOSED"
    assert payload["status"] == "CLOSED"
    assert payload["transaction"]["status"] == "CLOSED"
    assert payload["close_reason"] == REASON
    assert payload["closed_at"] is not None
    # Phản hồi lưu cho Idempotency-Key: không dữ liệu cá nhân.
    assert payload["personal_data_hidden"] is True
    assert (payload["plate_no"], payload["driver_name"], payload["photos"]) == (
        None,
        None,
        None,
    )
    assert not LaneAttempt.objects.filter(truck_visit=current, status="OPEN").exists()
    return current


def written() -> dict[str, Any]:
    """Mọi thứ đóng lượt có thể ghi (để so "không ghi gì")."""
    return {
        "visits": list(TruckVisit.objects.order_by("pk").values()),
        "transactions": list(
            GateTransaction.objects.order_by("pk").values("pk", "status"),
        ),
        "orders": list(WorkOrder.objects.order_by("pk").values("pk", "status")),
        "containers": list(Container.objects.order_by("pk").values("pk", "stage")),
        "attempts": list(LaneAttempt.objects.order_by("pk").values()),
        "events": OperationEvent.objects.count(),
        "audit": AuditEntry.objects.count(),
    }


# ---------------------------------------------------------------------------
# Đóng lượt theo từng đường kẹt.
# ---------------------------------------------------------------------------


def test_io_held_pickup_closes_and_the_container_can_be_registered_again():
    """A1: lượt lấy hàng `APPROVED` không lệnh (vừa bị giữ ở làn); dòng `HELD` còn mở."""
    code, box = held_code()
    [attempt] = LaneAttempt.objects.filter(truck_visit__code=code)
    assert attempt.status == "OPEN"
    client, _ = customer()
    refused(
        post(client, pickup_body(container_number=box.number)),
        ErrorCode.TRANSACTION_OPEN,
    )

    current = assert_closed(code, ok(close(code)))

    attempt.refresh_from_db()
    assert attempt.status == "DISMISSED"
    assert attempt.closed_at is not None
    assert current.gate_order_id is None
    assert stage_of(box.pk) == "IN_YARD"
    response = post(client, pickup_body(container_number=box.number))
    assert response.status_code == HTTPStatus.OK, response.json()
    assert response.json()["status"] == "PENDING"


def test_io_superseded_drop_cancels_the_order_and_voids_the_expected_container():
    """(d): hạ hàng `GATE_IN_PENDING`, lệnh `YARD_IN` `PLANNING`, container `EXPECTED`
    do giao dịch tạo."""
    _, code, _ = confirmed()
    order = gate_order(code)
    assert order.status == "PLANNING"
    assert order.current_job_id is not None
    job_id = order.current_job_id
    container_id = order.container_id
    assert stage_of(container_id) == "EXPECTED"

    assert_closed(code, ok(close(code)))

    order.refresh_from_db()
    assert order.status == "CANCELLED"
    assert order.current_job_id is None
    assert stage_of(container_id) == "VOID"
    # Job GATE_ORDER còn lại (quá hạn) không cho lượt vào cổng nữa: vòng worker-realtime
    # chỉ đóng job.
    overdue_job(job_id)
    result = cycle()
    assert result.step_errors == 0
    assert visit(code).status == "CLOSED"
    order.refresh_from_db()
    assert order.status == "CANCELLED"


def test_io_approved_drop_without_order_voids_the_expected_container():
    """Hạ hàng `APPROVED` (xe chưa tới cổng, chưa có lệnh): container `EXPECTED` do giao
    dịch tạo thành `VOID`."""
    code = drop_code()
    row = transaction_of(code)
    assert visit(code).gate_order_id is None
    assert stage_of(row.container_id) == "EXPECTED"

    current = assert_closed(code, ok(close(code)))

    assert current.gate_order_id is None
    assert stage_of(row.container_id) == "VOID"
    [entry] = close_entries()
    assert entry.before["order_id"] is None
    assert (entry.before["container_stage"], entry.after["container_stage"]) == (
        "EXPECTED",
        "VOID",
    )


def test_close_keeps_an_expected_container_that_still_has_a_discharge_order():
    """Retro Epic 6 B5: container cũng có lệnh dỡ tàu thì không `VOID` (lệnh đó sẽ không
    hoàn thành được)."""
    code = drop_code()
    row = transaction_of(code)
    discharge = discharge_order(row.container_id)

    assert_closed(code, ok(close(code)))

    assert stage_of(row.container_id) == "EXPECTED"
    discharge.refresh_from_db()
    assert discharge.status == "PLANNING"


def place_in_yard(code: str, slot: str = "F5-35-1-1"):
    """Điều độ ghi nhận container của lượt ở một ô bằng sửa tồn bãi."""
    return client_for(Role.DISPATCHER_ADMIN).post(
        "/api/inventory-corrections",
        data={
            "kind": "PLACE",
            "container_number": transaction_of(code).container.number,
            "slot": slot,
            "expected_slot": None,
            "reason": "Kiểm bãi",
        },
        content_type="application/json",
        headers={"Idempotency-Key": str(uuid4())},
    )


def test_correction_is_refused_while_the_truck_waits_for_a_slot_at_the_lane():
    """Retro Epic 6 B5: hủy lệnh cổng lúc này để lượt xe kẹt `GATE_IN_PENDING`."""
    _, code, _ = confirmed()
    order = gate_order(code)

    body = refused(place_in_yard(code), ErrorCode.INVALID_TRANSITION)

    assert order.code in body["message"]
    order.refresh_from_db()
    assert order.status == "PLANNING"


def test_gate_in_is_refused_when_the_container_is_already_in_the_yard():
    """Lượt đã duyệt, container được ghi nhận trong bãi trước khi xe tới: không tạo lệnh
    hạ bãi (không hoàn thành được)."""
    code = drop_code()
    ok(place_in_yard(code))
    client = gate_at()

    body = refused(
        confirm(client, code, drop_body([photo(client, code)])),
        ErrorCode.TRUCK_VISIT_NOT_OPEN,
    )

    assert "đã được ghi nhận ở trong bãi" in body["message"]
    assert visit(code).status == "APPROVED"
    assert not WorkOrder.objects.exists()


def discharge_order(container_id: int) -> WorkOrder:
    outcome = run(
        lambda: operations_services.create_order_core(
            SYSTEM,
            OrderKind.DISCHARGE,
            container_id,
            OrderOrigin.DISPATCHER,
        ),
    )
    return WorkOrder.objects.get(pk=outcome.order.id)


def overdue_job(job_id: int) -> None:
    OptimizationJob.objects.filter(pk=job_id).update(
        deadline_at=Now() - timedelta(seconds=1),
    )


@pytest.mark.parametrize("how", ["suspended", "buried"])
def test_io_stuck_pickup_order_is_cancelled_and_the_container_stays_in_the_yard(how):
    """(a): `YARD_OUT` `SUSPENDED` (chờ chuỗi đảo, `HELD`); (e): container `BURIED`,
    lệnh còn `PLANNING`."""
    if how == "suspended":
        code, box, order = pickup_in()
        suspend([order.pk], HELD_REASON)
        order.refresh_from_db()
        assert order.status == "SUSPENDED"
    else:
        code, box = pickup_code(customs_status="CLEARED")
        placed(2, "F7-10-1-2", direction="IMPORT")
        client = gate_at()
        ok(confirm(client, code, pickup_body_of([photo(client, code)])))
        order = gate_order(code)
        assert order.status == "PLANNING"
    assert visit(code).status == "GATED_IN"

    assert_closed(code, ok(close(code)))

    order.refresh_from_db()
    assert order.status == "CANCELLED"
    assert stage_of(box.pk) == "IN_YARD"
    [entry] = AuditEntry.objects.filter(
        action="WORK_ORDER_CANCEL",
        object_id=order.pk,
    )
    assert entry.actor_kind == "USER"
    assert entry.reason == REASON


def test_io_close_before_the_reshuffle_job_is_applied_creates_no_chain():
    """CLOSE_BEFORE_APPLY: `YARD_OUT` `PLANNING`/`BURIED`, job `RESHUFFLE` chưa áp
    dụng; đóng lượt rồi một vòng worker-realtime: job chỉ ra `SUPERSEDED_JOB`."""
    code, box, above, order = buried_pickup_gated_in()
    job_id = order.current_job_id

    assert_closed(code, ok(close(code)))

    order.refresh_from_db()
    assert order.status == "CANCELLED"
    assert order.current_job_id is None
    overdue_job(job_id)
    result = cycle()
    assert result.step_errors == 0
    assert job_id in result.applied
    job = OptimizationJob.objects.get(pk=job_id)
    assert job.applied_at is not None
    assert job.apply_result["outcome"] == "SUPERSEDED_JOB"
    assert not WorkOrder.objects.filter(kind="RESHUFFLE").exists()
    assert source_of(above) == ABOVE
    assert stage_of(box.pk) == "IN_YARD"


def test_io_close_after_the_chain_was_created_cancels_the_chain():
    """CLOSE_AFTER_CHAIN: chuỗi đảo đã phát hành, `YARD_OUT` `RELEASED`; đóng lượt hủy
    cả lệnh lấy ra lẫn lệnh đảo chưa làm, container đè vẫn ở ô cũ."""
    code, box, above, order = buried_pickup_gated_in()
    apply_reshuffle_job(code, order)
    [step] = chain(view(order.pk))
    assert step.status.value == "RELEASED"
    assert leaving_of(above) == step.id

    assert_closed(code, ok(close(code)))

    order.refresh_from_db()
    assert order.status == "CANCELLED"
    [cancelled] = chain(view(order.pk))
    assert cancelled.status.value == "CANCELLED"
    assert not SlotClaim.objects.filter(holder_order_id=step.id).exists()
    assert leaving_of(above) is None
    [entry] = AuditEntry.objects.filter(
        action="WORK_ORDER_CANCEL",
        object_id=step.id,
    )
    assert entry.actor_kind == "USER"
    assert order.code in entry.reason
    assert REASON in entry.reason
    assert source_of(above) == ABOVE
    assert stage_of(box.pk) == "IN_YARD"
    assert_claims_match_orders()


def test_io_order_cancelled_before_a2_is_left_as_it_is():
    """(b): `YARD_OUT` đã `CANCELLED` từ trước (đường dọn của e2e bỏ qua `cancel_error`)."""
    code, box, order = pickup_in()
    run(
        lambda: operations_services.cancel_order_core(
            SYSTEM,
            order.pk,
            view(order.pk).version,
            "Hủy trước A2",
            cleanup=True,
        ),
    )
    cancels = AuditEntry.objects.filter(action="WORK_ORDER_CANCEL").count()

    assert_closed(code, ok(close(code)))

    order.refresh_from_db()
    assert order.status == "CANCELLED"
    assert AuditEntry.objects.filter(action="WORK_ORDER_CANCEL").count() == cancels
    assert stage_of(box.pk) == "IN_YARD"
    [entry] = close_entries()
    assert entry.before["order_status"] == entry.after["order_status"] == "CANCELLED"


def test_io_container_on_the_truck_departs_through_the_gate():
    """(c): `YARD_OUT` `DONE`, container `ON_TRUCK` (vd. biển số đã bị xóa theo hạn lưu,
    G4 không so khớp được): container rời cảng như gate-out, lượt không ra cổng."""
    code, box, order = pickup_on_truck()
    TruckVisit.objects.filter(code=code).update(plate_no="")

    assert_closed(code, ok(close(code)))

    box.refresh_from_db()
    assert (box.stage, box.exit_via) == ("DEPARTED", "GATE")
    [event] = OperationEvent.objects.filter(kind="GATE_OUT")
    assert (event.container_id, event.order_id, event.order_kind) == (
        box.pk,
        order.pk,
        "YARD_OUT",
    )
    order.refresh_from_db()
    assert order.status == "DONE"
    [entry] = close_entries()
    assert (entry.before["container_stage"], entry.after["container_stage"]) == (
        "ON_TRUCK",
        "DEPARTED",
    )


def test_held_container_on_the_truck_is_refused_and_nothing_changes():
    """(c) mà container bị giữ (điều kiện giao như gate-out `CONTAINER_HELD`): đóng
    lượt sẽ cho container rời cảng, nên từ chối; Điều độ gỡ giữ trước."""
    code, box, _ = pickup_on_truck()
    create_alert(box, "SEAL_MISMATCH")
    before = written()

    payload = refused(close(code), ErrorCode.INVALID_TRANSITION)

    assert payload["message"] == gate_in_rules.close_held_error(
        code,
        box.number,
        ["Container còn cảnh báo mở: Sai seal."],
    )
    assert "gỡ giữ container trước" in payload["message"]
    assert written() == before
    assert stage_of(box.pk) == "ON_TRUCK"


def test_io_drop_already_stacked_keeps_its_container():
    _, order = drop_in()
    code = TruckVisit.objects.get(gate_order_id=order.pk).code
    finish(order)
    container_id = order.container_id
    assert stage_of(container_id) == "IN_YARD"

    assert_closed(code, ok(close(code)))

    order.refresh_from_db()
    assert order.status == "DONE"
    assert stage_of(container_id) == "IN_YARD"


def test_io_audit_entry_has_the_reason_and_every_state_but_no_personal_data():
    code, box = held_code()
    TruckVisit.objects.filter(code=code).update(plate_no=PLATE_STORED)
    attempt_id = LaneAttempt.objects.get(truck_visit__code=code).pk
    dispatcher = client_for(Role.DISPATCHER_ADMIN)

    ok(close(code, client=dispatcher))

    [entry] = close_entries()
    current = visit(code)
    assert (entry.actor_kind, entry.object_type, entry.object_id, entry.object_code) == (
        "USER",
        "TruckVisit",
        current.pk,
        code,
    )
    assert entry.reason == REASON
    row = transaction_of(code)
    assert entry.before == {
        "status": "APPROVED",
        "transaction_id": row.pk,
        "transaction_status": "APPROVED",
        "container_id": box.pk,
        "container_stage": "IN_YARD",
        "order_id": None,
        "order_status": None,
    }
    assert entry.after == {
        "status": "CLOSED",
        "transaction_id": row.pk,
        "transaction_status": "CLOSED",
        "container_id": box.pk,
        "container_stage": "IN_YARD",
        "order_id": None,
        "order_status": None,
        "dismissed_lane_attempt_ids": [attempt_id],
    }
    for written_entry in AuditEntry.objects.all():
        text = f"{written_entry.before} {written_entry.after} {written_entry.reason}"
        assert PLATE_STORED not in text


def test_same_key_replays_with_one_audit_entry():
    code, _ = held_code()
    key = str(uuid4())
    dispatcher = client_for(Role.DISPATCHER_ADMIN)

    first = ok(close(code, client=dispatcher, key=key))
    second = ok(close(code.lower(), client=dispatcher, key=key))

    assert first == second
    assert len(close_entries()) == 1


# ---------------------------------------------------------------------------
# Từ chối.
# ---------------------------------------------------------------------------


def test_io_order_in_progress_is_refused_and_nothing_changes():
    code, _, order = pickup_in()
    start(view(order.pk))
    before = written()

    payload = refused(close(code), ErrorCode.INVALID_TRANSITION)

    assert order.code in payload["message"]
    assert code in payload["message"]
    assert written() == before


def test_order_suspended_while_in_progress_is_refused():
    code, _, order = pickup_in()
    start(view(order.pk))
    suspend([order.pk], HELD_REASON)
    assert view(order.pk).status.value == "SUSPENDED"
    before = written()

    refused(close(code), ErrorCode.INVALID_TRANSITION)

    assert written() == before


def test_io_finished_visit_is_refused():
    code, box, _ = pickup_on_truck()
    client = gate_at("OUT-1")
    ok(gate_out(client, code, out_body([photo(client, code)], box)))
    before = written()

    payload = refused(close(code), ErrorCode.INVALID_TRANSITION)
    assert payload["message"] == gate_in_rules.CLOSE_FINISHED.format(
        code=code,
        state="đã ra cổng",
    )
    assert written() == before

    other, _ = held_code(2)
    ok(close(other))
    before = written()
    payload = refused(close(other), ErrorCode.INVALID_TRANSITION)
    assert payload["message"] == gate_in_rules.CLOSE_FINISHED.format(
        code=other,
        state="đã đóng",
    )
    assert written() == before


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_io_missing_reason_is_reason_required(reason):
    code, _ = held_code()
    before = written()

    payload = refused(close(code, reason), ErrorCode.REASON_REQUIRED)

    assert "reason" in payload["fields"]
    assert written() == before


def test_too_long_reason_is_a_validation_error():
    code, _ = held_code()
    before = written()

    payload = refused(close(code, "x" * 501), ErrorCode.VALIDATION_ERROR)

    assert "reason" in payload["fields"]
    assert written() == before


def test_unknown_visit_is_not_found():
    refused(close("LX-999999"), ErrorCode.NOT_FOUND)


@pytest.mark.parametrize(
    "role",
    [Role.GATE, Role.MANAGER, Role.CUSTOMER, Role.RTG_OPERATOR],
)
def test_io_only_dispatchers_close(role):
    code, _ = held_code()
    before = written()

    response = close(code, client=client_for(role))

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert written() == before


# ---------------------------------------------------------------------------
# Sau khi đóng: G2, G4, K3.
# ---------------------------------------------------------------------------


def test_io_g2_and_g4_report_a_closed_visit():
    code, _, _ = pickup_in()
    ok(close(code))
    message = gate_in_rules.VISIT_CLOSED.format(code=code)

    gate_in = gate_at()
    photo_ids = list(
        GatePhoto.objects.filter(truck_visit__code=code).values_list("pk", flat=True),
    )
    payload = refused(
        confirm(gate_in, code, pickup_body_of(photo_ids)),
        ErrorCode.TRUCK_VISIT_NOT_OPEN,
    )
    assert payload["message"] == message
    payload = refused(
        gate_in.get(GATE_IN_STATUS_URL.format(code=code)),
        ErrorCode.TRUCK_VISIT_NOT_OPEN,
    )
    assert payload["message"] == message

    gate_out_client = gate_at("OUT-1")
    payload = refused(
        gate_out_client.get(out_url(code)),
        ErrorCode.TRUCK_VISIT_NOT_OPEN,
    )
    assert payload["message"] == message
    payload = refused(
        gate_out(gate_out_client, code, {"plate_no": "51C-123.45", "photo_ids": []}),
        ErrorCode.TRUCK_VISIT_NOT_OPEN,
    )
    assert payload["message"] == message


def test_drop_g2_hold_reports_a_closed_visit():
    code = confirmed()[1]
    ok(close(code))
    client = gate_at()

    payload = refused(
        client.post(
            f"/api/gate/truck-visits/{code}/hold",
            data={"container_number": CONTAINER, "seal_no": "XX-1"},
            content_type="application/json",
            headers={"Idempotency-Key": str(uuid4())},
        ),
        ErrorCode.TRUCK_VISIT_NOT_OPEN,
    )

    assert payload["message"] == gate_in_rules.VISIT_CLOSED.format(code=code)
    data = drop_body([photo_id_of(code)])
    refused(confirm(client, code, data), ErrorCode.TRUCK_VISIT_NOT_OPEN)


def photo_id_of(code: str) -> int:
    return GatePhoto.objects.filter(truck_visit__code=code).values_list(
        "pk",
        flat=True,
    )[0]


def test_customer_sees_closed_without_the_reason():
    code, box = pickup_code()
    client = gate_at()
    ok(confirm(client, code, pickup_body_of([photo(client, code)])))
    ok(close(code))
    owner = transaction_of(code).created_by

    response = logged_in(owner).get(f"/api/truck-visits/{code}")

    assert response.status_code == HTTPStatus.OK, response.json()
    payload = response.json()
    assert payload["status"] == "CLOSED"
    assert payload["transaction"]["status"] == "CLOSED"
    assert payload["transaction"]["visit"]["status"] == "CLOSED"
    assert REASON not in response.content.decode()
    assert stage_of(box.pk) == "IN_YARD"


def test_d6_detail_shows_the_reason_and_the_list_filters_closed():
    code, _ = held_code()
    ok(close(code))
    dispatcher = client_for(Role.DISPATCHER_ADMIN)

    detail = ok(dispatcher.get(f"/api/truck-visits/{code}/monitor"))
    page = ok(dispatcher.get("/api/truck-visits/monitor?status=CLOSED"))

    assert detail["status"] == "CLOSED"
    assert detail["close_reason"] == REASON
    assert detail["closed_at"] is not None
    assert [item["code"] for item in page["items"]] == [code]
