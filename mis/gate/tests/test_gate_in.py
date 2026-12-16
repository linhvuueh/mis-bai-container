"""I/O Matrix story 5.4 phần A: gate-in xe hạ hàng.

`POST /api/gate/truck-visits/{code}/gate-in` (`confirm_gate_in`), `GET` cùng đường dẫn
(`get_gate_in_status`), và áp dụng job `GATE_ORDER` qua `worker-realtime`
(`gate.services.complete_gate_in`, đăng ký qua `operations`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi có 24 block mặc định và một
RTG phụ trách mọi block, ghi thẳng bằng ORM; 8 làn chuẩn. Giao dịch hạ hàng xuất do
Khách hàng đăng ký và GATE duyệt qua API thật; ảnh tải lên qua API thật. Áp dụng job
chạy một vòng `worker-realtime` thật (`realtime.Loop.cycle`) sau khi đặt hạn job về quá
khứ. Bất biến claim-lệnh (AD-6) kiểm sau mọi test. Test NFR-11 (thời gian thật, không
bộ tối ưu) ở cuối, chạy với `transaction=True`.
"""

from __future__ import annotations

import itertools
import json
import time
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.models.functions import Now
from django.forms.models import model_to_dict

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.models import Block
from mis.catalog.models import Lane
from mis.catalog.rules.lane import STANDARD_LANES
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import SYSTEM
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.errors import ERROR_STATUS
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.gate import services as gate_services
from mis.gate.models import GatePhoto
from mis.gate.models import LaneAttempt
from mis.gate.models import TruckVisit
from mis.gate.rules import plates
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_api import customer
from mis.gate.tests.test_api import export_body
from mis.gate.tests.test_api import open_visit
from mis.gate.tests.test_api import post
from mis.gate.tests.test_api import today
from mis.gate.tests.test_photo_rules import camera_jpeg
from mis.gate.tests.test_truck_visits import approved_code
from mis.identity.tests.factories import UserFactory
from mis.operations import services as operations_services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view
from mis.optimization import realtime
from mis.optimization import services as optimization_services
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules.job import SubjectKind
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

CONTAINER = "tcxu 075954 3"  # TCXU0759543, như `export_body`
PLATE = "51c-123.45"
PLATE_STORED = "51C-123.45"
DRIVER = "  Lê   Tấn Dũng "
DRIVER_STORED = "Lê Tấn Dũng"
SEAL_TYPED = " sl-01 "
SEAL_STORED = "SL-01"
STATUS_FIELDS = {
    "code",
    "kind",
    "status",
    "stage",
    "lane_in",
    "order_code",
    "slot",
    "source",
    "rtg_code",
    "gated_in_at",
}
NOT_GATE = (Role.CUSTOMER, Role.MANAGER, Role.RTG_OPERATOR, Role.DISPATCHER_ADMIN)
# Số chuyến khác nhau cho mỗi giao dịch (tên tàu + số chuyến là duy nhất).
VOYAGES = itertools.count(1)


def _settings(settings) -> None:
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 30
    settings.MIS_GATE_PHOTO_MAX_BYTES = 10 * 1024 * 1024
    settings.MIS_GATE_PHOTO_MAX_EDGE_PX = 1600
    settings.MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS = 24
    settings.MIS_JOB_DEADLINE_SINGLE_SECONDS = 5


def _yard() -> None:
    """24 block mặc định, một RTG phụ trách mọi block, 8 làn chuẩn."""
    create_default_blocks()
    codes = tuple(Block.objects.values_list("code", flat=True))
    create_equipment("RTG-01", blocks=codes)
    Lane.objects.bulk_create(
        Lane(code=spec.code, direction=spec.direction.value) for spec in STANDARD_LANES
    )


@pytest.fixture(autouse=True)
def _gate_yard(request, settings):
    _settings(settings)
    if "transactional_db" in request.fixturenames:
        # Test NFR-11 tự dựng dữ liệu (CSDL thật, không bọc transaction).
        yield
        return
    _yard()
    yield
    assert_claims_match_orders()


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def drop_code(**overrides: Any) -> str:
    """Khách hàng đăng ký hạ hàng xuất (lượt EXPECTED), GATE duyệt; trả mã `LX-`."""
    client, _ = customer()
    vessel_visit = open_visit(voyage_no=f"{next(VOYAGES):03d}N")
    response = post(client, export_body(vessel_visit, **overrides))
    assert response.status_code == HTTPStatus.OK, response.json()
    return approved_code(response.json()["id"])


def gate_at(lane: str | None = "IN-1") -> Client:
    """Một GATE đã đăng nhập, đang chọn làn `lane` (None: chưa chọn làn)."""
    client = client_for(Role.GATE)
    if lane is not None:
        response = client.post(
            "/api/gate/lane",
            data={"lane_code": lane},
            content_type="application/json",
        )
        assert response.status_code == HTTPStatus.OK, response.json()
    return client


def photo(client: Client, code: str) -> int:
    response = client.post(
        f"/api/gate/truck-visits/{code}/photos",
        data={
            "source": "CAMERA",
            "file": SimpleUploadedFile(
                "anh.jpg",
                camera_jpeg((800, 600)),
                "image/jpeg",
            ),
        },
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == HTTPStatus.CREATED, response.json()
    return response.json()["id"]


def body(photo_ids: list[int], **overrides: Any) -> dict[str, Any]:
    return {
        "container_number": CONTAINER,
        "seal_no": SEAL_TYPED,
        "plate_no": PLATE,
        "driver_name": DRIVER,
        "photo_ids": photo_ids,
        **overrides,
    }


def url(code: str) -> str:
    return f"/api/gate/truck-visits/{code}/gate-in"


def confirm(client: Client, code: str, data: dict[str, Any], key: str | None = None):
    return client.post(
        url(code),
        data=data,
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def ok(response) -> dict[str, Any]:
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def refused(response, code: ErrorCode) -> dict[str, Any]:
    assert response.status_code == ERROR_STATUS[code], response.content
    payload = response.json()
    assert payload["code"] == code.value, payload
    return payload


def confirmed(number: str = CONTAINER) -> tuple[Client, str, dict[str, Any]]:
    """Một lượt hạ hàng (container `number`) đã xác nhận gate-in ở IN-1; trả (GATE,
    mã lượt, phản hồi)."""
    code = drop_code(container_number=number)
    client = gate_at()
    data = body([photo(client, code)], container_number=number)
    return client, code, ok(confirm(client, code, data))


def visit(code: str) -> TruckVisit:
    return TruckVisit.objects.get(code=code)


def gate_order(code: str) -> WorkOrder:
    current = visit(code)
    assert current.gate_order_id is not None
    return WorkOrder.objects.get(pk=current.gate_order_id)


def job_of(order: WorkOrder) -> OptimizationJob:
    assert order.current_job_id is not None
    return OptimizationJob.objects.get(pk=order.current_job_id)


def overdue(order: WorkOrder) -> None:
    OptimizationJob.objects.filter(pk=order.current_job_id).update(
        deadline_at=Now() - timedelta(seconds=1),
    )


def cycle() -> realtime.Cycle:
    return realtime.Loop("worker-realtime", "worker-realtime@test:1:abc").cycle()


def apply_now(code: str) -> realtime.Cycle:
    """Job của lệnh cổng quá hạn (không bộ tối ưu), rồi một vòng worker-realtime."""
    overdue(gate_order(code))
    result = cycle()
    assert result.step_errors == 0
    assert result.failed == []
    return result


def written() -> dict[str, Any]:
    """Mọi thứ xác nhận gate-in có thể ghi (để so "không ghi gì")."""
    return {
        "visits": list(TruckVisit.objects.order_by("pk").values()),
        "photos": list(GatePhoto.objects.order_by("pk").values()),
        "attempts": LaneAttempt.objects.count(),
        "orders": WorkOrder.objects.count(),
        "jobs": OptimizationJob.objects.count(),
        "audit": AuditEntry.objects.count(),
    }


def entries(action: str) -> list[AuditEntry]:
    return list(AuditEntry.objects.filter(action=action).order_by("pk"))


# ---------------------------------------------------------------------------
# Xác nhận đúng, gửi lại.
# ---------------------------------------------------------------------------


def test_io_confirm_creates_a_pending_visit_a_gate_order_and_a_job():
    code = drop_code()
    client = gate_at("IN-2")
    photo_id = photo(client, code)

    response = confirm(client, code, body([photo_id]))

    payload = ok(response)
    assert set(payload) == STATUS_FIELDS
    assert payload["stage"] == "WAITING_OPTIMIZER"
    assert payload["status"] == "GATE_IN_PENDING"
    assert payload["lane_in"] == "IN-2"
    assert payload["slot"] is None
    assert payload["gated_in_at"] is None
    current = visit(code)
    assert current.status == "GATE_IN_PENDING"
    assert current.lane_in == "IN-2"
    assert (current.plate_no, current.driver_name, current.seal_observed) == (
        PLATE_STORED,
        DRIVER_STORED,
        SEAL_STORED,
    )
    order = gate_order(code)
    assert payload["order_code"] == order.code
    assert (order.kind, order.status, order.origin) == ("YARD_IN", "PLANNING", "GATE")
    assert order.container_id == current.transaction.container_id
    job = job_of(order)
    assert (job.kind, job.subject_kind, job.subject_id) == (
        "SINGLE",
        "GATE_ORDER",
        order.pk,
    )
    assert job.status == "NEW"
    assert GatePhoto.objects.get(pk=photo_id).confirmed_at is not None
    [entry] = entries("GATE_IN_CONFIRM")
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "TruckVisit",
        current.pk,
        code,
    )
    assert entry.before == {"status": "APPROVED"}
    assert entry.after == {
        "status": "GATE_IN_PENDING",
        "transaction_id": current.transaction_id,
        "container_id": order.container_id,
        "lane": "IN-2",
        "photo_ids": [photo_id],
        "photo_check": "UNAVAILABLE",
        "order_id": order.pk,
        "job_id": job.pk,
    }


def test_io_same_key_replays_with_one_order_and_one_job():
    code = drop_code()
    client = gate_at()
    data = body([photo(client, code)])
    key = str(uuid4())

    first = ok(confirm(client, code, data, key=key))
    second = ok(confirm(client, code, data, key=key))

    assert second == first
    assert WorkOrder.objects.count() == 1
    assert OptimizationJob.objects.count() == 1
    assert len(entries("GATE_IN_CONFIRM")) == 1


def test_resending_with_another_case_of_the_code_replays():
    """Mã lượt trên đường dẫn so theo dạng chuẩn (hoa thường, khoảng trắng): gửi lại
    cùng key với `lx-…` vẫn là cùng yêu cầu, không phải IDEMPOTENCY_MISMATCH."""
    code = drop_code()
    client = gate_at()
    data = body([photo(client, code)])
    key = str(uuid4())

    first = ok(confirm(client, code, data, key=key))
    second = ok(confirm(client, f"%20{code.lower()}%20", data, key=key))

    assert second == first
    assert WorkOrder.objects.count() == 1
    assert len(entries("GATE_IN_CONFIRM")) == 1


def test_same_key_with_another_body_is_an_idempotency_mismatch():
    code = drop_code()
    client = gate_at()
    data = body([photo(client, code)])
    key = str(uuid4())
    ok(confirm(client, code, data, key=key))
    before = written()

    refused(
        confirm(client, code, {**data, "plate_no": "51C-999.99"}, key=key),
        ErrorCode.IDEMPOTENCY_MISMATCH,
    )

    assert written() == before


def test_duplicate_photo_ids_are_merged():
    code = drop_code()
    client = gate_at()
    photo_id = photo(client, code)

    ok(confirm(client, code, body([photo_id, photo_id])))

    [entry] = entries("GATE_IN_CONFIRM")
    assert entry.after["photo_ids"] == [photo_id]
    assert GatePhoto.objects.get(pk=photo_id).confirmed_at is not None


def test_a_confirmed_photo_can_no_longer_be_deleted():
    client, code, _ = confirmed()
    photo_id = GatePhoto.objects.get(truck_visit__code=code).pk

    response = client.delete(f"/api/gate/photos/{photo_id}")

    refused(response, ErrorCode.PHOTO_CONFIRMED)


# ---------------------------------------------------------------------------
# Bị từ chối: không ghi gì.
# ---------------------------------------------------------------------------


def test_io_no_photo_or_a_photo_of_another_visit_is_photo_required():
    code = drop_code()
    other = drop_code(container_number=container_number(2), seal_no="SL-02")
    client = gate_at()
    own = photo(client, code)
    foreign = photo(client, other)
    before = written()

    for photo_ids in ([], [foreign], [own, foreign]):
        refused(confirm(client, code, body(photo_ids)), ErrorCode.PHOTO_REQUIRED)

    assert written() == before
    assert GatePhoto.objects.filter(confirmed_at__isnull=False).count() == 0


@pytest.mark.parametrize(
    ("overrides", "fields"),
    [
        ({"container_number": container_number(2)}, ["container_number"]),
        ({"seal_no": "SL-99"}, ["seal_no"]),
        ({"seal_no": ""}, ["seal_no"]),
        ({"seal_no": None}, ["seal_no"]),
        (
            {"container_number": "MSCU 000000 0", "seal_no": "X"},
            ["container_number", "seal_no"],
        ),
    ],
    ids=["container", "seal", "seal-empty", "seal-missing", "both"],
)
def test_io_container_or_seal_mismatch_names_the_fields(overrides, fields):
    code = drop_code()
    client = gate_at()
    data = body([photo(client, code)], **overrides)
    before = written()

    payload = refused(confirm(client, code, data), ErrorCode.GATE_IN_MISMATCH)

    assert sorted(payload["fields"]) == sorted(fields)
    assert written() == before


def empty_drop_code(number: str) -> str:
    """Khách hàng đăng ký hạ rỗng (không khai seal), GATE duyệt; trả mã `LX-`."""
    client, _ = customer()
    response = post(
        client,
        {
            "kind": "EMPTY_DROP",
            "container_number": number,
            "cargo_kind": "GP",
            "document_no": "LTR-1",
            "expected_date": today(),
        },
    )
    assert response.status_code == HTTPStatus.OK, response.json()
    return approved_code(response.json()["id"])


def test_empty_drop_without_a_declared_seal_needs_an_empty_seal():
    number = container_number(3)
    code = empty_drop_code(number)
    client = gate_at()
    photo_id = photo(client, code)

    refused(
        confirm(client, code, body([photo_id], container_number=number)),
        ErrorCode.GATE_IN_MISMATCH,
    )
    data = body([photo_id], container_number=number, seal_no="  ")
    payload = ok(confirm(client, code, data))

    assert payload["stage"] == "WAITING_OPTIMIZER"
    assert visit(code).seal_observed == ""
    apply_now(code)
    assert ok(client.get(url(code)))["stage"] == "PLACED"


@pytest.mark.parametrize("lane", [None, "OUT-1"], ids=["no-lane", "out-lane"])
def test_io_wrong_lane_is_lane_required(lane):
    code = drop_code()
    client = gate_at(lane)
    data = body([photo(client, code)])
    before = written()

    refused(confirm(client, code, data), ErrorCode.GATE_LANE_REQUIRED)

    assert written() == before


# Lượt lấy hàng nay xác nhận gate-in được (story 5.7 phần A): `test_gate_in_pickup.py`.


def test_io_a_pending_or_gated_in_visit_is_not_open():
    client, code, _ = confirmed()
    data = body([GatePhoto.objects.get(truck_visit__code=code).pk])

    refused(confirm(client, code, data), ErrorCode.TRUCK_VISIT_NOT_OPEN)
    apply_now(code)
    assert visit(code).status == "GATED_IN"
    refused(confirm(client, code, data), ErrorCode.TRUCK_VISIT_NOT_OPEN)

    assert WorkOrder.objects.count() == 1


def test_container_with_an_active_order_is_container_has_order():
    code = drop_code()
    client = gate_at()
    data = body([photo(client, code)])
    container_id = visit(code).transaction.container_id
    operations_services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        container_id,
        OrderOrigin.DISPATCHER,
    )
    before = written()

    refused(confirm(client, code, data), ErrorCode.CONTAINER_HAS_ORDER)

    assert written() == before
    assert visit(code).status == "APPROVED"
    assert GatePhoto.objects.filter(confirmed_at__isnull=False).count() == 0


def test_unknown_visit_is_not_found():
    client = gate_at()

    response = confirm(client, "LX-999999", body([1]))

    refused(response, ErrorCode.NOT_FOUND)


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"plate_no": "   "}, "plate_no"),
        ({"plate_no": "X" * 16}, "plate_no"),
        ({"driver_name": ""}, "driver_name"),
        ({"driver_name": "Tấn\x00Dũng"}, "driver_name"),
        ({"container_number": " "}, "container_number"),
    ],
)
def test_bad_entry_is_a_validation_error_on_its_field(overrides, field):
    code = drop_code()
    client = gate_at()
    data = body([photo(client, code)], **overrides)
    before = written()

    payload = refused(confirm(client, code, data), ErrorCode.VALIDATION_ERROR)

    assert field in payload["fields"]
    assert written() == before


@pytest.mark.parametrize("role", NOT_GATE, ids=str)
def test_io_only_gate_confirms(role):
    code = drop_code()
    gate = gate_at()
    data = body([photo(gate, code)])
    before = written()

    response = confirm(client_for(role), code, data)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert written() == before


# ---------------------------------------------------------------------------
# Áp dụng job GATE_ORDER.
# ---------------------------------------------------------------------------


def test_io_applied_with_a_slot_gates_the_visit_in():
    client, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)

    result = apply_now(code)

    assert job.pk in result.applied
    current = visit(code)
    assert current.status == "GATED_IN"
    assert current.gated_in_at is not None
    order.refresh_from_db()
    assert order.status == "RELEASED"
    assert order.target_source == "FALLBACK"
    assert order.target_block_id is not None
    assert order.rtg_id is not None
    assert order.gated_in_at == current.gated_in_at
    assert current.gate_order_id == order.pk
    [event] = OperationEvent.objects.filter(kind="GATE_IN")
    assert (event.cause, event.container_id, event.order_id) == (
        "ORDER",
        order.container_id,
        order.pk,
    )
    assert (event.order_kind, event.equipment_id) == ("YARD_IN", order.rtg_id)
    assert event.suggestion_source == "FALLBACK"
    assert event.fallback_version == "1"
    assert event.dst_block_code == ""
    assert event.actor_kind == "SYSTEM"
    [entry] = entries("GATE_IN_COMPLETE")
    assert entry.actor_kind == "SYSTEM"
    assert entry.object_code == code
    assert entry.after["status"] == "GATED_IN"
    assert entry.after["order_id"] == order.pk
    assert entry.after["source"] == "FALLBACK"
    # Trạng thái cho G2: đã có ô.
    payload = ok(client.get(url(code)))
    target = view(order.pk).target
    assert target is not None
    assert payload["stage"] == "PLACED"
    assert payload["slot"] == {
        "code": target.code,
        "block_code": target.block_code,
        "bay": target.bay,
        "row": target.row,
        "tier": target.tier,
    }
    assert payload["source"] == "FALLBACK"
    assert payload["rtg_code"] == "RTG-01"
    assert payload["order_code"] == order.code
    assert payload["gated_in_at"] is not None


def test_io_no_feasible_slot_cancels_the_order_and_opens_a_lane_attempt(settings):
    client, code, _ = confirmed()
    order = gate_order(code)
    # VGM 24 000 kg vượt giới hạn mới (HC-8): không còn ô nào.
    settings.MIS_MAX_VGM_KG = 20_000

    apply_now(code)

    order.refresh_from_db()
    assert order.status == "CANCELLED"
    assert order.current_job_id is None
    current = visit(code)
    assert current.status == "APPROVED"
    assert current.gate_order_id is None
    assert current.gated_in_at is None
    [attempt] = LaneAttempt.objects.filter(truck_visit=current)
    assert (attempt.kind, attempt.status, attempt.lane) == (
        "NO_FEASIBLE_SLOT",
        "OPEN",
        "IN-1",
    )
    assert attempt.closed_at is None
    [cancel] = AuditEntry.objects.filter(
        action="WORK_ORDER_CANCEL",
        object_id=order.pk,
    )
    assert cancel.actor_kind == "SYSTEM"
    assert cancel.reason == "Không còn ô hợp lệ cho container."
    assert cancel.after["reason_code"] == "NO_FEASIBLE_SLOT"
    [entry] = entries("GATE_IN_NO_FEASIBLE_SLOT")
    assert entry.actor_kind == "SYSTEM"
    assert entry.after["lane_attempt"] == "NO_FEASIBLE_SLOT"
    assert not OperationEvent.objects.filter(kind="GATE_IN").exists()
    payload = ok(client.get(url(code)))
    assert payload["stage"] == "NO_FEASIBLE_SLOT"
    assert payload["status"] == "APPROVED"
    assert payload["order_code"] is None


def test_blocked_is_handled_like_no_feasible_slot(monkeypatch):
    client, code, _ = confirmed()
    order = gate_order(code)
    real = operations_services.apply_job_outcome

    def blocked(order_id: int, job_id: int, *, place: bool = True):
        result = real(order_id, job_id, place=place)
        assert result is not None
        return operations_services.JobApplication(
            outcome=operations_services.ApplyOutcome.BLOCKED,
            order_id=result.order_id,
        )

    monkeypatch.setattr(operations_services, "apply_job_outcome", blocked)

    apply_now(code)

    assert WorkOrder.objects.get(pk=order.pk).status == "CANCELLED"
    assert visit(code).status == "APPROVED"
    assert ok(client.get(url(code)))["stage"] == "NO_FEASIBLE_SLOT"


def test_io_confirming_again_after_no_feasible_slot(settings):
    client, code, _ = confirmed()
    first = gate_order(code)
    settings.MIS_MAX_VGM_KG = 20_000
    apply_now(code)
    settings.MIS_MAX_VGM_KG = 30_480
    photo_id = GatePhoto.objects.get(truck_visit__code=code).pk

    payload = ok(confirm(client, code, body([photo_id])))

    assert payload["stage"] == "WAITING_OPTIMIZER"
    second = gate_order(code)
    assert second.pk != first.pk
    assert job_of(second).pk != first.current_job_id
    # Lần thử cũ đóng lại ngay khi xác nhận lại; giữ được ô thì vẫn RESOLVED.
    [attempt] = LaneAttempt.objects.filter(truck_visit__code=code)
    assert attempt.status == "RESOLVED"
    assert attempt.closed_at is not None
    apply_now(code)
    assert visit(code).status == "GATED_IN"
    assert LaneAttempt.objects.get(pk=attempt.pk).status == "RESOLVED"
    assert ok(client.get(url(code)))["stage"] == "PLACED"


def test_io_a_superseded_job_does_not_change_the_visit():
    _, code, _ = confirmed()
    order = gate_order(code)
    old_job = job_of(order)
    # Job mới cho cùng lệnh: job cũ không còn hiện hành.
    new_job = operations_services.create_placement_job(
        order.pk,
        SubjectKind.GATE_ORDER,
    )
    OptimizationJob.objects.filter(pk=new_job.id).update(
        deadline_at=Now() + timedelta(minutes=10),
    )
    OptimizationJob.objects.filter(pk=old_job.pk).update(
        deadline_at=Now() - timedelta(seconds=1),
    )

    result = cycle()

    assert old_job.pk in result.applied
    old_job.refresh_from_db()
    assert old_job.apply_result["outcome"] == "SUPERSEDED_JOB"
    assert visit(code).status == "GATE_IN_PENDING"
    assert WorkOrder.objects.get(pk=order.pk).status == "PLANNING"


def test_io_applying_when_the_visit_is_no_longer_pending_changes_nothing():
    _, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)
    overdue(order)
    # Lượt đã rời GATE_IN_PENDING (vd. thao tác khác): áp dụng không đổi lượt.
    TruckVisit.objects.filter(code=code).update(status="APPROVED")

    applied = _complete(job.pk, order.pk)

    # Không giữ ô, không phát hành lệnh; job đóng là SUPERSEDED_JOB (worker không nhận
    # lại mãi); lượt không đổi.
    assert applied is not None
    assert applied.outcome is operations_services.ApplyOutcome.SUPERSEDED_JOB
    order.refresh_from_db()
    assert order.status == "PLANNING"
    assert order.target_block_id is None
    assert not SlotClaim.objects.filter(container_id=order.container_id).exists()
    closed = job_of(order)
    assert closed.applied_at is not None
    assert closed.apply_result["outcome"] == "SUPERSEDED_JOB"
    assert visit(code).status == "APPROVED"
    assert not entries("GATE_IN_COMPLETE")
    assert not OperationEvent.objects.filter(kind="GATE_IN").exists()
    # Worker không nhận lại job; gọi lại: job đã áp dụng, không làm gì.
    assert job.pk not in cycle().applied
    assert _complete(job.pk, order.pk) is None
    assert WorkOrder.objects.get(pk=order.pk).status == "PLANNING"


# ---------------------------------------------------------------------------
# Áp dụng lỗi mãi: bỏ cuộc sau MIS_JOB_APPLY_MAX_ATTEMPTS lần (retro Epic 5 A4).
# ---------------------------------------------------------------------------

WAITING_URL = "/api/gate/lane-attempts/waiting"


def test_io_a_job_failing_every_time_is_given_up_like_no_feasible_slot(
    settings,
    monkeypatch,
):
    """Lượt `GATE_IN_PENDING`, job lỗi mãi (N = 3): lần 3 bỏ cuộc: job `APPLY_FAILED`,
    MIS hủy lệnh, lượt về `APPROVED`, `LaneAttempt` `NO_FEASIBLE_SLOT`; G2 ra stage
    `NO_FEASIBLE_SLOT` và lượt hiện trong "Xe đang chờ"."""
    settings.MIS_JOB_APPLY_MAX_ATTEMPTS = 3
    client, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)

    def broken(*args: object, **kwargs: object) -> None:
        msg = "áp dụng hỏng"
        raise RuntimeError(msg)

    monkeypatch.setattr(operations_services, "apply_job_outcome", broken)
    overdue(order)

    for attempt in (1, 2, 3):
        result = cycle()
        assert result.failed == [job.pk]
        if attempt < 3:  # noqa: PLR2004
            assert result.gave_up == []
            assert visit(code).status == "GATE_IN_PENDING"
            assert ok(client.get(url(code)))["stage"] == "FALLBACK"
            OptimizationJob.objects.filter(pk=job.pk).update(
                apply_lease_until=Now() - timedelta(seconds=1),
            )
    assert result.gave_up == [job.pk]

    job.refresh_from_db()
    assert job.applied_at is not None
    assert job.apply_result["outcome"] == "APPLY_FAILED"
    order.refresh_from_db()
    assert order.status == "CANCELLED"
    current = visit(code)
    assert current.status == "APPROVED"
    assert current.gate_order_id is None
    [attempt_row] = LaneAttempt.objects.filter(truck_visit=current)
    assert (attempt_row.kind, attempt_row.status, attempt_row.lane) == (
        "NO_FEASIBLE_SLOT",
        "OPEN",
        "IN-1",
    )
    [entry] = entries("GATE_IN_NO_FEASIBLE_SLOT")
    assert entry.actor_kind == "SYSTEM"
    assert entry.after["outcome"] == "APPLY_FAILED"
    [cancel] = AuditEntry.objects.filter(
        action="WORK_ORDER_CANCEL",
        object_id=order.pk,
    )
    assert cancel.actor_kind == "SYSTEM"
    payload = ok(client.get(url(code)))
    assert payload["stage"] == "NO_FEASIBLE_SLOT"
    assert payload["status"] == "APPROVED"
    items = ok(client.get(WAITING_URL))["items"]
    assert [(item["truck_visit_code"], item["kind"]) for item in items] == [
        (code, "NO_FEASIBLE_SLOT"),
    ]
    # Vòng sau không nhận lại job.
    OptimizationJob.objects.filter(pk=job.pk).update(
        apply_lease_until=Now() - timedelta(seconds=1),
    )
    after = cycle()
    assert after.failed == []
    assert after.gave_up == []


def test_io_giving_up_when_the_visit_is_no_longer_pending_only_marks_the_job():
    _, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)
    overdue(order)
    optimization_services.expire_overdue_jobs()
    TruckVisit.objects.filter(code=code).update(status="APPROVED")
    before = written()

    result = gate_services.give_up_gate_in(job.pk, order.pk)

    assert result is not None
    assert result.outcome is operations_services.ApplyOutcome.APPLY_FAILED
    job.refresh_from_db()
    assert job.applied_at is not None
    assert job.apply_result["outcome"] == "APPLY_FAILED"
    assert WorkOrder.objects.get(pk=order.pk).status == "PLANNING"
    assert written() == before
    assert not entries("GATE_IN_NO_FEASIBLE_SLOT")


def test_giving_up_a_stale_job_of_a_live_gate_order_leaves_the_visit_pending():
    """Job cũ của lệnh cổng còn sống (lệnh đã có job mới): `SUPERSEDED_JOB`, lệnh
    không bị hủy, lượt vẫn `GATE_IN_PENDING`."""
    _, code, _ = confirmed()
    order = gate_order(code)
    old_job = job_of(order)
    operations_services.create_placement_job(order.pk, SubjectKind.GATE_ORDER)
    OptimizationJob.objects.filter(pk=old_job.pk).update(
        deadline_at=Now() - timedelta(seconds=1),
    )
    optimization_services.expire_overdue_jobs()

    result = gate_services.give_up_gate_in(old_job.pk, order.pk)

    assert result is not None
    assert result.outcome is operations_services.ApplyOutcome.SUPERSEDED_JOB
    old_job.refresh_from_db()
    assert old_job.apply_result["outcome"] == "SUPERSEDED_JOB"
    assert WorkOrder.objects.get(pk=order.pk).status == "PLANNING"
    assert visit(code).status == "GATE_IN_PENDING"
    assert visit(code).gate_order_id == order.pk
    assert not LaneAttempt.objects.filter(truck_visit__code=code).exists()
    assert not entries("GATE_IN_NO_FEASIBLE_SLOT")


def test_giving_up_when_the_gate_order_already_ended_closes_the_job():
    """Lệnh cổng đã kết thúc mà lượt còn `GATE_IN_PENDING`: không lỗi, job đóng
    (`SUPERSEDED_JOB`), không hủy lệnh lần nữa."""
    _, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)
    overdue(order)
    optimization_services.expire_overdue_jobs()
    WorkOrder.objects.filter(pk=order.pk).update(status="CANCELLED")

    result = gate_services.give_up_gate_in(job.pk, order.pk)

    assert result is not None
    assert result.outcome is operations_services.ApplyOutcome.SUPERSEDED_JOB
    job.refresh_from_db()
    assert job.applied_at is not None
    assert visit(code).status == "GATE_IN_PENDING"
    assert not entries("GATE_IN_NO_FEASIBLE_SLOT")


def test_giving_up_an_already_applied_gate_job_writes_nothing():
    """Đua: job đã áp dụng xong (lượt đã vào cổng) trước khi bỏ cuộc khóa."""
    _, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)
    apply_now(code)
    assert visit(code).status == "GATED_IN"
    job.refresh_from_db()
    applied = (job.applied_at, job.apply_result)
    before = written()

    assert gate_services.give_up_gate_in(job.pk, order.pk) is None

    job.refresh_from_db()
    assert (job.applied_at, job.apply_result) == applied
    assert written() == before
    assert visit(code).status == "GATED_IN"


def _complete(job_id: int, order_id: int):
    optimization_services.expire_overdue_jobs()
    return gate_services.complete_gate_in(job_id, order_id)


# ---------------------------------------------------------------------------
# Trạng thái cho G2.
# ---------------------------------------------------------------------------


def test_io_stage_waits_then_falls_back():
    client, code, _ = confirmed()
    order = gate_order(code)

    assert ok(client.get(url(code)))["stage"] == "WAITING_OPTIMIZER"
    # Job quá hạn (chưa áp dụng): đang dùng luật dự phòng.
    overdue(order)
    optimization_services.expire_overdue_jobs()
    assert job_of(order).status == "EXPIRED"
    assert ok(client.get(url(code)))["stage"] == "FALLBACK"


def test_precomputed_fallback_does_not_switch_the_stage_while_the_job_is_open():
    """Story 7.3 phần A: worker tính sẵn gợi ý dự phòng ngay sau khi tạo job, nhưng job
    còn hạn thì G2 vẫn chờ bộ tối ưu (`WAITING_OPTIMIZER → PLACED` không qua
    `FALLBACK` khi bộ tối ưu trả đúng hạn)."""
    client, code, _ = confirmed()
    order = gate_order(code)
    OptimizationJob.objects.filter(pk=order.current_job_id).update(
        deadline_at=Now() + timedelta(minutes=10),
    )

    result = cycle()

    assert order.current_job_id in result.precomputed
    assert PlacementSuggestion.objects.filter(job_id=order.current_job_id).exists()
    assert job_of(order).status == "NEW"
    assert ok(client.get(url(code)))["stage"] == "WAITING_OPTIMIZER"


OPTIMIZER = Actor(kind=ActorKind.API_KEY, id=1, label="optimizer")


def _submit_mip(job: OptimizationJob, slot: str) -> None:
    """Bộ tối ưu nhận job rồi nộp đúng hạn một đề xuất (story 7.3 phần A)."""
    claimed = optimization_services.claim_next_job(OPTIMIZER, ["SINGLE"])
    assert claimed is not None
    assert claimed.code == job.code
    [place] = claimed.payload["request"]["place"]
    outcome = optimization_services.submit_result(
        OPTIMIZER,
        job.code,
        claimed.claim_token,
        {"placements": [{"container_number": place["container_number"], "slot": slot}]},
    )
    assert outcome.late is False
    assert outcome.evaluation is not None
    assert outcome.evaluation["rejected"] == []


def test_io_optimizer_in_time_goes_from_waiting_to_placed_without_fallback():
    """Story 7.3 phần A: bộ tối ưu trả đúng hạn thì G2 đi `WAITING_OPTIMIZER →
    PLACED` (nguồn MIP), kể cả khi worker đã tính sẵn gợi ý dự phòng."""
    client, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)
    OptimizationJob.objects.filter(pk=job.pk).update(
        deadline_at=Now() + timedelta(minutes=10),
    )
    stages = [ok(client.get(url(code)))["stage"]]
    assert job.pk in cycle().precomputed
    stages.append(ok(client.get(url(code)))["stage"])
    fallback = PlacementSuggestion.objects.select_related("block").get(
        job_id=job.pk,
        source="FALLBACK",
    )
    slot = f"{fallback.block.code}-{fallback.bay}-{fallback.row}-{fallback.tier}"

    _submit_mip(job, slot)
    stages.append(ok(client.get(url(code)))["stage"])
    assert job.pk in cycle().applied
    payload = ok(client.get(url(code)))
    stages.append(payload["stage"])

    assert stages == [
        "WAITING_OPTIMIZER",
        "WAITING_OPTIMIZER",
        "WAITING_OPTIMIZER",
        "PLACED",
    ]
    assert payload["source"] == "MIP"
    assert payload["slot"]["code"] == slot
    assert visit(code).status == "GATED_IN"


def test_stage_falls_back_once_the_job_succeeded_without_a_mip_for_the_container():
    client, code, _ = confirmed()
    order = gate_order(code)
    job = job_of(order)
    claimed = optimization_services.claim_next_job(OPTIMIZER)
    assert claimed is not None

    optimization_services.submit_result(
        OPTIMIZER,
        job.code,
        claimed.claim_token,
        {"placements": []},
    )

    assert job_of(order).status == "SUCCEEDED"
    assert ok(client.get(url(code)))["stage"] == "FALLBACK"


def test_io_status_of_a_visit_never_confirmed_is_gate_in_not_started():
    code = drop_code()

    refused(gate_at().get(url(code)), ErrorCode.GATE_IN_NOT_STARTED)
    refused(gate_at().get(url("LX-999999")), ErrorCode.NOT_FOUND)


@pytest.mark.parametrize("role", [Role.GATE, Role.DISPATCHER_ADMIN], ids=str)
def test_gate_and_dispatcher_read_the_status(role):
    _, code, _ = confirmed()

    payload = ok(client_for(role).get(url(code.lower())))

    assert payload["code"] == code


@pytest.mark.parametrize(
    "role",
    [Role.CUSTOMER, Role.MANAGER, Role.RTG_OPERATOR],
    ids=str,
)
def test_others_cannot_read_the_status(role):
    _, code, _ = confirmed()

    assert client_for(role).get(url(code)).status_code == HTTPStatus.FORBIDDEN


# ---------------------------------------------------------------------------
# Cabin hoàn thành lệnh cổng; dữ liệu cá nhân.
# ---------------------------------------------------------------------------


def test_the_gate_order_completes_at_the_cabin_into_the_yard():
    _, code, _ = confirmed()
    apply_now(code)
    order = gate_order(code)

    done = complete(start(view(order.pk)))

    assert done.status.value == "DONE"
    container = Container.objects.get(pk=order.container_id)
    assert container.stage == "IN_YARD"
    kinds = list(
        OperationEvent.objects.filter(container_id=container.pk)
        .order_by("pk")
        .values_list("kind", flat=True),
    )
    assert kinds == ["GATE_IN", "PLACE"]


def test_personal_data_never_reaches_the_audit_log_or_the_event_log(settings):
    """Mọi AuditEntry ghi từ lúc xác nhận (seal khai lúc đăng ký giao dịch nằm ở nhật
    ký đăng ký, trước đó) và mọi OperationEvent."""
    numbers = (CONTAINER, container_number(2))
    code, other = (drop_code(container_number=number) for number in numbers)
    client = gate_at()
    data = [
        body([photo(client, visit_code)], container_number=number)
        for visit_code, number in zip((code, other), numbers, strict=True)
    ]
    before = AuditEntry.objects.order_by("-pk").values_list("pk", flat=True).first()
    for visit_code, payload in zip((code, other), data, strict=True):
        ok(confirm(client, visit_code, payload))
    # Một lượt giữ được ô, lượt kia không còn ô (VGM vượt giới hạn mới, HC-8).
    apply_now(code)
    settings.MIS_MAX_VGM_KG = 20_000
    apply_now(other)
    assert visit(other).status == "APPROVED"

    dumps = [
        json.dumps(model_to_dict(entry), default=str, ensure_ascii=False)
        for entry in AuditEntry.objects.filter(pk__gt=before or 0)
    ] + [
        json.dumps(model_to_dict(event), default=str, ensure_ascii=False)
        for event in OperationEvent.objects.all()
    ]

    assert dumps
    for text in dumps:
        for secret in (PLATE_STORED, PLATE, DRIVER_STORED, "Tấn Dũng", SEAL_STORED):
            assert secret not in text, text


# ---------------------------------------------------------------------------
# lock_timeout.
# ---------------------------------------------------------------------------


def _lock_timeout() -> str:
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('lock_timeout')")
        (value,) = cursor.fetchone()
    return value


@entrypoint
def _confirm_reading_lock_timeout(actor: Actor, code: str, photo_id: int) -> str:
    """Xác nhận gate-in qua hàm lõi trong một transaction `@entrypoint`, rồi đọc
    lock_timeout ngay trong transaction đó."""
    gate_services.confirm_gate_in_core(
        actor,
        code,
        gate_services.select_lane({}, "IN-1"),
        gate_services.GateInConfirmation(
            container_number=CONTAINER,
            seal_no=SEAL_TYPED,
            plate_no=PLATE,
            driver_name=DRIVER,
            photo_ids=[photo_id],
        ),
        plates.UNAVAILABLE,
    )
    return _lock_timeout()


@pytest.mark.django_db(transaction=True)
def test_confirm_sets_lock_timeout_for_its_own_transaction_only(
    transactional_db,
    settings,
):
    """`SET LOCAL`: trong transaction của lần xác nhận lock_timeout là
    MIS_GATE_IN_LOCK_TIMEOUT_MS; transaction kết thúc thì về giá trị mặc định."""
    _yard()
    settings.MIS_GATE_IN_LOCK_TIMEOUT_MS = 1500
    code = drop_code()
    client = gate_at()
    photo_id = photo(client, code)
    default = _lock_timeout()
    actor = user_actor(UserFactory.create(role=Role.GATE))

    inside = _confirm_reading_lock_timeout(actor, code, photo_id)
    after = _lock_timeout()

    assert inside == "1500ms"
    assert default != inside
    assert after == default
    assert visit(code).status == "GATE_IN_PENDING"


@pytest.mark.parametrize("value", [0, -1, True, "2000", 1.5])
def test_a_bad_lock_timeout_setting_is_improperly_configured(settings, value):
    code = drop_code()
    client = gate_at()
    photo_id = photo(client, code)
    settings.MIS_GATE_IN_LOCK_TIMEOUT_MS = value
    before = written()

    with pytest.raises(ImproperlyConfigured, match="MIS_GATE_IN_LOCK_TIMEOUT_MS"):
        gate_services.gate_in_lock_timeout_ms()
    with pytest.raises(ImproperlyConfigured, match="MIS_GATE_IN_LOCK_TIMEOUT_MS"):
        gate_services.confirm_gate_in(
            user_actor(UserFactory.create(role=Role.GATE)),
            code,
            gate_services.select_lane({}, "IN-1"),
            gate_services.GateInConfirmation(
                container_number=CONTAINER,
                seal_no=SEAL_TYPED,
                plate_no=PLATE,
                driver_name=DRIVER,
                photo_ids=[photo_id],
            ),
            plates.UNAVAILABLE,
        )

    assert written() == before


# ---------------------------------------------------------------------------
# NFR-11: từ xác nhận tới PLACED ≤ 8 giây khi không bật bộ tối ưu.
# ---------------------------------------------------------------------------

NFR_11_SECONDS = 8


@pytest.mark.django_db(transaction=True)
def test_nfr_11_placed_within_8_seconds_by_fallback(transactional_db, settings):
    """Hạn job thật (MIS_JOB_DEADLINE_SINGLE_SECONDS = 5), không ai nhận job; vòng
    `worker-realtime` chạy trong tiến trình test mỗi MIS_REALTIME_POLL_SECONDS giây."""
    _yard()
    settings.MIS_REALTIME_POLL_SECONDS = 1
    code = drop_code()
    client = gate_at()
    data = body([photo(client, code)])
    loop = realtime.Loop("worker-realtime", "worker-realtime@test:1:nfr")

    started = time.monotonic()
    assert ok(confirm(client, code, data))["stage"] == "WAITING_OPTIMIZER"
    payload = ok(client.get(url(code)))
    while payload["stage"] != "PLACED" and time.monotonic() - started < 2 * (
        NFR_11_SECONDS
    ):
        loop.cycle()
        payload = ok(client.get(url(code)))
        if payload["stage"] != "PLACED":
            time.sleep(settings.MIS_REALTIME_POLL_SECONDS)
    elapsed = time.monotonic() - started

    assert payload["stage"] == "PLACED", payload
    assert elapsed <= NFR_11_SECONDS
    assert payload["source"] == "FALLBACK"
