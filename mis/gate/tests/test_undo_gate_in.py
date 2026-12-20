"""I/O Matrix story 5.11 phần A: GATE hoàn tác "Xác nhận gate-in".

`POST /api/truck-visits/{code}/undo` (`undo_gate_in`): người vừa xác nhận gate-in,
trong `MIS_UNDO_WINDOW_SECONDS`, khi lệnh cổng chưa bắt đầu: lệnh cổng (và lệnh đảo chưa
bắt đầu phục vụ nó) bị hủy, claim nhả; OperationEvent `GATE_IN` bù (`cause = UNDO`,
`reverses_id`); lượt `GATED_IN → APPROVED` như chưa vào cổng; nhật ký `GATE_IN_UNDO`.
Mọi trường hợp từ chối: 409 `UNDO_NOT_ALLOWED`, không ghi gì.

Lượt xe dựng qua API thật như `test_close_truck_visit.py`. Bất biến claim-lệnh (AD-6)
kiểm sau mọi test.
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.db.models import F

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.gate import services
from mis.gate.models import GatePhoto
from mis.gate.models import LaneAttempt
from mis.gate.models import TruckVisit
from mis.gate.rules import gate_in as gate_in_rules
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_api import logged_in
from mis.gate.tests.test_container_facts import customs
from mis.gate.tests.test_gate_in import _settings
from mis.gate.tests.test_gate_in import _yard
from mis.gate.tests.test_gate_in import apply_now
from mis.gate.tests.test_gate_in import body as drop_body
from mis.gate.tests.test_gate_in import confirm
from mis.gate.tests.test_gate_in import confirmed
from mis.gate.tests.test_gate_in import drop_code
from mis.gate.tests.test_gate_in import gate_at
from mis.gate.tests.test_gate_in import ok
from mis.gate.tests.test_gate_in import photo
from mis.gate.tests.test_gate_in import refused
from mis.gate.tests.test_gate_in import visit
from mis.gate.tests.test_gate_in_pickup import REASON as CUSTOMS_REASON
from mis.gate.tests.test_gate_in_pickup import assert_gated_in
from mis.gate.tests.test_gate_in_pickup import gate_user
from mis.gate.tests.test_gate_in_pickup import held_code
from mis.gate.tests.test_gate_in_pickup import pickup_body_of
from mis.gate.tests.test_gate_out import drop_in
from mis.gate.tests.test_gate_out import finish
from mis.gate.tests.test_gate_out import gate_out
from mis.gate.tests.test_gate_out import out_body
from mis.gate.tests.test_gate_out import pickup_in
from mis.gate.tests.test_gate_out import pickup_on_truck
from mis.gate.tests.test_pickup_flow import ABOVE
from mis.gate.tests.test_pickup_flow import apply_reshuffle_job
from mis.gate.tests.test_pickup_flow import buried_pickup_gated_in
from mis.identity.models import User
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import GATE_UNDO_CANCEL_REASON
from mis.operations.rules.work_order import OrderStatus
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import leaving_of
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view
from mis.operations.tests.test_reshuffle_chain import chain
from mis.operations.tests.test_reshuffle_chain import source_of
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

UNDO_ACTION = "GATE_IN_UNDO"


@pytest.fixture(autouse=True)
def _gate_yard(settings):
    _settings(settings)
    _yard()
    yield
    assert_claims_match_orders()


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def undo_url(code: str) -> str:
    return f"/api/truck-visits/{code}/undo"


def undo(code: str, client: Client | None = None, key: str | None = None):
    client = client or confirmer(code)
    return client.post(
        undo_url(code),
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def confirmer_user(code: str) -> User:
    """Người đã bấm "Xác nhận gate-in" lần mới nhất của lượt."""
    entry = (
        AuditEntry.objects.filter(
            action=services.ACTION_GATE_IN_CONFIRM,
            object_code=code,
        )
        .order_by("-pk")
        .first()
    )
    assert entry is not None
    assert entry.actor_kind == "USER"
    return User.objects.get(pk=entry.actor_id)


def confirmer(code: str, lane: str | None = None) -> Client:
    """Phiên của người đã xác nhận gate-in (chọn làn `lane` nếu có)."""
    client = logged_in(confirmer_user(code))
    if lane is not None:
        ok(
            client.post(
                "/api/gate/lane",
                data={"lane_code": lane},
                content_type="application/json",
            ),
        )
    return client


def original_event(order_id: int) -> OperationEvent:
    return OperationEvent.objects.get(kind="GATE_IN", cause="ORDER", order_id=order_id)


def undo_events() -> list[OperationEvent]:
    return list(OperationEvent.objects.filter(cause="UNDO").order_by("pk"))


def undo_entries() -> list[AuditEntry]:
    return list(AuditEntry.objects.filter(action=UNDO_ACTION).order_by("pk"))


def written() -> dict[str, Any]:
    """Mọi thứ hoàn tác có thể ghi (để so "không ghi gì")."""
    return {
        "visits": list(TruckVisit.objects.order_by("pk").values()),
        "orders": list(
            WorkOrder.objects.order_by("pk").values(
                "pk",
                "status",
                "version",
                "current_job_id",
            ),
        ),
        "claims": list(SlotClaim.objects.order_by("pk").values()),
        "containers": list(Container.objects.order_by("pk").values("pk", "stage")),
        "attempts": list(LaneAttempt.objects.order_by("pk").values()),
        "photos": list(GatePhoto.objects.order_by("pk").values()),
        "events": OperationEvent.objects.count(),
        "audit": AuditEntry.objects.count(),
    }


def assert_undone(code: str, order: WorkOrder, payload: dict[str, Any]) -> None:
    """Lượt về `APPROVED` như chưa vào cổng; lệnh cổng `CANCELLED`, không còn claim
    giữ chỗ; sự kiện gốc còn nguyên và có đúng một sự kiện bù trỏ về nó; nhật ký."""
    current = visit(code)
    assert current.status == "APPROVED"
    assert (current.gate_order_id, current.gated_in_at, current.lane_in) == (
        None,
        None,
        "",
    )
    assert (current.plate_no, current.driver_name, current.seal_observed) == (
        "",
        "",
        "",
    )
    assert payload["status"] == "APPROVED"
    assert payload["gated_in_at"] is None
    assert payload["lane_in"] is None
    assert payload["slot"] is None
    order.refresh_from_db()
    assert order.status == "CANCELLED"
    assert order.current_job_id is None
    assert not SlotClaim.objects.filter(holder_order_id=order.pk).exists()
    assert not SlotClaim.objects.filter(leaving_order_id=order.pk).exists()
    original = original_event(order.pk)
    [compensation] = OperationEvent.objects.filter(reverses_id=original.pk)
    user = confirmer_user(code)
    assert (
        compensation.kind,
        compensation.cause,
        compensation.container_id,
        compensation.order_id,
        compensation.order_kind,
        compensation.equipment_id,
        compensation.actor_id,
    ) == (
        "GATE_IN",
        "UNDO",
        original.container_id,
        order.pk,
        original.order_kind,
        original.equipment_id,
        user.pk,
    )
    entry = undo_entries()[-1]
    assert (entry.actor_kind, entry.actor_id, entry.object_code) == (
        "USER",
        user.pk,
        code,
    )
    assert entry.before["status"] == "GATED_IN"
    assert entry.after["status"] == "APPROVED"
    assert entry.after["order_id"] == order.pk
    assert entry.after["order_code"] == order.code
    assert entry.after["order_status"] == "CANCELLED"
    assert entry.after["reverses_id"] == original.pk
    assert entry.after["undo_event_id"] == compensation.pk
    cancel = AuditEntry.objects.get(action="WORK_ORDER_CANCEL", object_id=order.pk)
    assert (cancel.actor_id, cancel.reason) == (user.pk, GATE_UNDO_CANCEL_REASON)


# ---------------------------------------------------------------------------
# Hoàn tác đạt.
# ---------------------------------------------------------------------------


def test_io_drop_off_undo_cancels_the_gate_order_and_reopens_the_visit():
    code, order = drop_in()
    assert order.status == "RELEASED"
    assert SlotClaim.objects.filter(holder_order_id=order.pk, kind="RESERVED").exists()
    container_id = order.container_id
    stage = Container.objects.get(pk=container_id).stage
    photos = list(GatePhoto.objects.filter(truck_visit__code=code).values())
    attempts = list(LaneAttempt.objects.filter(truck_visit__code=code).values())
    gated = visit(code)

    assert_undone(code, order, ok(undo(code)))

    # Nhật ký giữ giờ vào cổng và làn vào mà hoàn tác xóa khỏi lượt.
    [entry] = undo_entries()
    assert entry.before["gated_in_at"] == gated.gated_in_at.isoformat()
    assert entry.before["lane_in"] == gated.lane_in == "IN-1"

    # Không đổi: giai đoạn container, lần thử ở làn đã đóng. Ảnh chỉ bỏ xác nhận
    # (`confirmed_at` rỗng), mọi trường khác giữ nguyên.
    assert Container.objects.get(pk=container_id).stage == stage
    assert photos
    assert all(row["confirmed_at"] is not None for row in photos)
    assert list(GatePhoto.objects.filter(truck_visit__code=code).values()) == [
        {**row, "confirmed_at": None} for row in photos
    ]
    assert list(LaneAttempt.objects.filter(truck_visit__code=code).values()) == attempts
    # G2 coi lượt như chưa từng xác nhận gate-in.
    refused(
        gate_at().get(f"/api/gate/truck-visits/{code}/gate-in"),
        ErrorCode.GATE_IN_NOT_STARTED,
    )


def test_io_get_truck_visit_shows_the_visit_approved_again():
    code, _ = drop_in()
    ok(undo(code))

    payload = ok(gate_at().get(f"/api/truck-visits/{code}"))

    assert payload["status"] == "APPROVED"
    assert payload["gated_in_at"] is None
    assert payload["lane_in"] is None
    assert payload["slot"] is None
    assert payload["transaction"]["visit"]["slot"] is None


def test_io_pickup_undo_clears_the_leaving_mark():
    code, box, order = pickup_in()
    assert order.status == "RELEASED"
    assert leaving_of(box) == order.pk

    assert_undone(code, order, ok(undo(code)))

    assert leaving_of(box) is None
    box.refresh_from_db()
    assert box.stage == "IN_YARD"


def test_io_buried_pickup_before_the_reshuffle_job_is_applied():
    """`YARD_OUT` `PLANNING`/`BURIED`, chưa có chuỗi đảo: lệnh hủy, job còn lại chỉ ra
    `SUPERSEDED_JOB`, không tạo lệnh đảo."""
    code, box, above, order = buried_pickup_gated_in()

    assert_undone(code, order, ok(undo(code)))

    assert not WorkOrder.objects.filter(kind="RESHUFFLE").exists()
    assert source_of(above) == ABOVE
    assert leaving_of(box) is None


def test_io_buried_pickup_cancels_the_reshuffle_chain_not_yet_started():
    code, box, above, order = buried_pickup_gated_in()
    apply_reshuffle_job(code, order)
    [step] = chain(view(order.pk))
    assert step.status.value == "RELEASED"
    assert leaving_of(above) == step.id

    assert_undone(code, order, ok(undo(code)))

    [cancelled] = chain(view(order.pk))
    assert cancelled.status.value == "CANCELLED"
    assert not SlotClaim.objects.filter(holder_order_id=step.id).exists()
    assert leaving_of(above) is None
    assert source_of(above) == ABOVE
    assert leaving_of(box) is None


def test_io_same_key_replays_the_first_response():
    code, _ = drop_in()
    client = confirmer(code)
    key = str(uuid4())

    first = ok(undo(code, client, key))
    events = OperationEvent.objects.count()
    second = ok(undo(code.lower(), client, key))

    assert first == second
    assert len(undo_entries()) == 1
    assert OperationEvent.objects.count() == events


def test_same_key_for_another_visit_is_an_idempotency_mismatch():
    """Một key thuộc về một lượt: cùng GATE dùng lại key cho lượt khác (cũng do mình
    xác nhận) là 422, lượt đó không đổi."""
    code, _ = drop_in()
    client = confirmer(code, lane="IN-1")
    number = container_number(75955)
    other = drop_code(container_number=number)
    data = drop_body([photo(client, other)], container_number=number)
    ok(confirm(client, other, data))
    apply_now(other)
    assert visit(other).status == "GATED_IN"
    key = str(uuid4())
    ok(undo(code, client, key))
    before = written()

    refused(undo(other, client, key), ErrorCode.IDEMPOTENCY_MISMATCH)

    assert visit(other).status == "GATED_IN"
    assert written() == before


def test_io_after_undo_the_photos_can_be_deleted_and_retaken():
    """Sau hoàn tác, ảnh của lần xác nhận trở lại là bản nháp: G2 xóa được (không còn
    409 `PHOTO_CONFIRMED`), và lần xác nhận lại gắn chính thức ảnh còn lại."""
    code, order = drop_in()
    ok(undo(code))
    client = confirmer(code, lane="IN-1")
    photo_ids = list(
        GatePhoto.objects.filter(truck_visit__code=code)
        .order_by("pk")
        .values_list("pk", flat=True),
    )
    assert photo_ids
    assert not GatePhoto.objects.filter(
        pk__in=photo_ids,
        confirmed_at__isnull=False,
    ).exists()

    removed = photo_ids[0]
    response = client.delete(f"/api/gate/photos/{removed}")
    assert response.status_code == HTTPStatus.NO_CONTENT, response.content
    assert not GatePhoto.objects.filter(pk=removed).exists()

    kept = photo_ids[1:] or [photo(client, code)]
    number = Container.objects.get(pk=order.container_id).number
    ok(confirm(client, code, drop_body(kept, container_number=number)))
    assert not GatePhoto.objects.filter(
        pk__in=kept,
        confirmed_at__isnull=True,
    ).exists()


def test_io_pickup_confirming_again_after_undo_creates_a_new_pickup_order():
    code, box, first_order = pickup_in()
    ok(undo(code))
    client = confirmer(code, lane="IN-1")
    photo_ids = list(
        GatePhoto.objects.filter(truck_visit__code=code).values_list("pk", flat=True),
    )

    payload = ok(confirm(client, code, pickup_body_of(photo_ids)))

    assert payload["status"] == "GATED_IN"
    current = visit(code)
    assert current.status == "GATED_IN"
    second_order = WorkOrder.objects.get(pk=current.gate_order_id)
    assert second_order.pk != first_order.pk
    assert (second_order.kind, second_order.status) == ("YARD_OUT", "RELEASED")
    assert leaving_of(box) == second_order.pk
    first_order.refresh_from_db()
    assert first_order.status == "CANCELLED"


def test_io_confirming_again_after_undo_and_undoing_again():
    """Hoàn tác rồi xác nhận lại (dùng lại ảnh đã xác nhận): gate-in như lần đầu với
    lệnh mới; hoàn tác lần 2 bù đúng `GATE_IN` mới nhất."""
    code, first_order = drop_in()
    ok(undo(code))
    client = confirmer(code, lane="IN-1")
    photo_ids = list(
        GatePhoto.objects.filter(truck_visit__code=code).values_list("pk", flat=True),
    )
    number = Container.objects.get(pk=first_order.container_id).number

    payload = ok(confirm(client, code, drop_body(photo_ids, container_number=number)))
    assert payload["status"] == "GATE_IN_PENDING"
    apply_now(code)
    current = visit(code)
    assert current.status == "GATED_IN"
    second_order = WorkOrder.objects.get(pk=current.gate_order_id)
    assert second_order.pk != first_order.pk
    assert second_order.status == "RELEASED"

    assert_undone(code, second_order, ok(undo(code, client)))

    first_original = original_event(first_order.pk)
    second_original = original_event(second_order.pk)
    assert [event.reverses_id for event in undo_events()] == [
        first_original.pk,
        second_original.pk,
    ]


def test_io_audit_and_events_carry_no_personal_data():
    code, _ = drop_in()
    plate = visit(code).plate_no
    driver = visit(code).driver_name
    assert plate
    assert driver

    ok(undo(code))

    for entry in AuditEntry.objects.filter(action=UNDO_ACTION):
        text = f"{entry.before} {entry.after} {entry.reason}"
        assert plate not in text
        assert driver not in text


# ---------------------------------------------------------------------------
# Từ chối: 409 UNDO_NOT_ALLOWED, không ghi gì.
# ---------------------------------------------------------------------------


def assert_refused(
    code: str,
    message: str | None = None,
    client: Client | None = None,
) -> None:
    before = written()
    payload = refused(undo(code, client), ErrorCode.UNDO_NOT_ALLOWED)
    if message is not None:
        assert payload["message"] == message
    assert written() == before


def test_io_reshuffle_serving_the_pickup_already_started_is_refused():
    code, _, _, order = buried_pickup_gated_in()
    apply_reshuffle_job(code, order)
    [step] = chain(view(order.pk))
    start(step)

    assert_refused(
        code,
        f"Lệnh đảo {step.code} phục vụ lệnh cổng đã bắt đầu; không hoàn tác gate-in "
        "được.",
    )
    assert visit(code).status == "GATED_IN"


def test_reshuffle_serving_the_pickup_already_done_is_refused():
    code, _, _, order = buried_pickup_gated_in()
    apply_reshuffle_job(code, order)
    [step] = chain(view(order.pk))
    complete(start(step))

    assert_refused(code)


@pytest.mark.parametrize("how", ["started", "done"])
def test_io_gate_order_already_started_is_refused(how):
    code, order = drop_in()
    started = start(view(order.pk))
    if how == "done":
        complete(started)

    status = OrderStatus.IN_PROGRESS if how == "started" else OrderStatus.DONE
    assert_refused(
        code,
        f"Lệnh {order.code} đang ở trạng thái {status.label}; chỉ hoàn tác gate-in "
        "được khi lệnh cổng chưa bắt đầu.",
    )


def test_io_window_passed_is_refused(settings):
    code, _ = drop_in()
    TruckVisit.objects.filter(code=code).update(
        gated_in_at=F("gated_in_at")
        - timedelta(seconds=settings.MIS_UNDO_WINDOW_SECONDS + 1),
    )

    assert_refused(code, gate_in_rules.UNDO_WINDOW_PASSED)


def test_io_another_gate_user_is_refused():
    code, _ = drop_in()

    assert_refused(code, gate_in_rules.UNDO_NOT_CONFIRMER, client_for(Role.GATE))


def test_io_pickup_gated_in_later_by_the_system_is_refused():
    """Lượt lấy hàng chờ ở làn rồi MIS cho vào cổng khi container thông quan (không qua
    G3): kể cả người đã xác nhận cũng không hoàn tác được."""
    code, box = held_code()
    gate_client, _ = gate_user()
    ok(customs(gate_client, box.pk, {"status": "CLEARED", "reason": CUSTOMS_REASON}))
    assert_gated_in(code, box)

    assert_refused(code, gate_in_rules.UNDO_NOT_CONFIRMER)


def test_io_approved_visit_is_refused():
    code, _ = held_code()

    assert_refused(
        code,
        gate_in_rules.UNDO_NOT_GATED_IN.format(code=code, state="chưa vào cổng"),
    )


def test_io_pending_visit_is_refused():
    client, code, _ = confirmed()
    assert visit(code).status == "GATE_IN_PENDING"

    assert_refused(
        code,
        gate_in_rules.UNDO_NOT_GATED_IN.format(
            code=code,
            state="đang chờ ô, chưa vào cổng",
        ),
        client,
    )


def test_io_gated_out_visit_is_refused():
    code, box, _ = pickup_on_truck()
    client = gate_at("OUT-1")
    ok(gate_out(client, code, out_body([photo(client, code)], box)))

    assert_refused(
        code,
        gate_in_rules.UNDO_NOT_GATED_IN.format(code=code, state="đã ra cổng"),
    )


def test_io_closed_visit_is_refused():
    code, _, _ = pickup_in()
    ok(
        client_for(Role.DISPATCHER_ADMIN).post(
            f"/api/truck-visits/{code}/close",
            data={"reason": "Xe bỏ về"},
            content_type="application/json",
            headers={"Idempotency-Key": str(uuid4())},
        ),
    )

    assert_refused(
        code,
        gate_in_rules.UNDO_NOT_GATED_IN.format(code=code, state="đã đóng"),
    )


def test_io_already_undone_with_a_new_key_is_refused():
    code, _ = drop_in()
    client = confirmer(code)
    ok(undo(code, client))

    assert_refused(
        code,
        gate_in_rules.UNDO_NOT_GATED_IN.format(code=code, state="chưa vào cổng"),
        client,
    )


def test_drop_order_finished_before_the_undo_keeps_the_visit():
    """Lệnh hạ bãi đã xong (container đã vào bãi): lượt giữ `GATED_IN`."""
    code, order = drop_in()
    finish(order)

    assert_refused(code)
    assert visit(code).status == "GATED_IN"


@pytest.mark.parametrize(
    "role",
    [Role.DISPATCHER_ADMIN, Role.MANAGER, Role.CUSTOMER, Role.RTG_OPERATOR],
)
def test_io_only_gate_undoes(role):
    code, _ = drop_in()
    before = written()

    response = undo(code, client_for(role))

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert written() == before


def test_io_unknown_visit_is_not_found():
    refused(undo("LX-999999", gate_at()), ErrorCode.NOT_FOUND)


def test_missing_idempotency_key_is_a_validation_error():
    code, _ = drop_in()
    before = written()

    response = confirmer(code).post(undo_url(code), content_type="application/json")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert written() == before
