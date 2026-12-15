"""I/O Matrix story 3.2 phần A: `POST /api/gate-transactions/{id}/approve`
(`approve_gate_transaction`) và `POST /api/gate-transactions/{id}/reject`
(`reject_gate_transaction`), cùng các trường mới của dữ liệu giao dịch (`code`,
`decided_at`, `truck_visit_code`, `container_condition`, `ordering`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Ca đồng thời chạy thật trên
PostgreSQL: `django_db(transaction=True)`, hai luồng (mỗi luồng một kết nối), gọi vỏ
`@entrypoint`.
"""

from __future__ import annotations

import re
from datetime import datetime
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
from mis.common.actors import user_actor
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.rules import eligibility as eligibility_rules
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.gate import services
from mis.gate.models import GateTransaction
from mis.gate.models import TruckVisit
from mis.gate.tests.test_api import URL
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_api import customer
from mis.gate.tests.test_api import export_body
from mis.gate.tests.test_api import logged_in
from mis.gate.tests.test_api import open_visit
from mis.gate.tests.test_api import pickup_body
from mis.gate.tests.test_api import post
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes
from mis.operations.rules.work_order import OrderKind
from mis.operations.tests.orders import create as create_order

if TYPE_CHECKING:
    from django.test import Client

    from mis.identity.models import User

pytestmark = pytest.mark.django_db

GD_CODE = re.compile(r"GD-\d{6,}")
LX_CODE = re.compile(r"LX-\d{6,}")
REASON = "Chứng từ không khớp với container"
REASON_REQUIRED_MESSAGE = ERROR_MESSAGES[ErrorCode.REASON_REQUIRED]
NOT_GATE = (Role.CUSTOMER, Role.RTG_OPERATOR, Role.DISPATCHER_ADMIN, Role.MANAGER)


@pytest.fixture(autouse=True)
def _limits(settings):
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 30


def approve(client: Client, transaction_id: int, key: str | None = None):
    return client.post(
        f"{URL}/{transaction_id}/approve",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def reject(
    client: Client,
    transaction_id: int,
    body: dict[str, Any] | str | None = None,
    key: str | None = None,
):
    """`body` None thì không gửi body (body rỗng thật, như fetch không có body); chuỗi
    thì gửi nguyên (vd. "null")."""
    headers = {"Idempotency-Key": key or str(uuid4())}
    if body is None:
        body = ""
    return client.post(
        f"{URL}/{transaction_id}/reject",
        data=body,
        content_type="application/json",
        headers=headers,
    )


def export_drop(client: Client | None = None) -> tuple[Client, int]:
    """Customer hạ hàng xuất (tạo lượt EXPECTED); trả (client, id)."""
    if client is None:
        client, _ = customer()
    response = post(client, export_body(open_visit()))
    assert response.status_code == HTTPStatus.OK, response.json()
    return client, response.json()["id"]


def import_pickup(
    serial: int = 1,
    client: Client | None = None,
    **container: Any,
) -> tuple[Client, int]:
    """Customer lấy hàng nhập một container đang IN_YARD; trả (client, id)."""
    if client is None:
        client, _ = customer()
    number = container_number(serial)
    create_container(number, stage="IN_YARD", direction="IMPORT", **container)
    response = post(client, pickup_body(container_number=number))
    assert response.status_code == HTTPStatus.OK, response.json()
    return client, response.json()["id"]


def gate() -> tuple[Client, User]:
    user = UserFactory.create(role=Role.GATE)
    return logged_in(user), user


def decision_entries(action: str) -> list[AuditEntry]:
    return list(AuditEntry.objects.filter(action=action).order_by("pk"))


def number(code: str) -> int:
    return int(code.split("-", 1)[1])


# ---------------------------------------------------------------------------
# Duyệt.
# ---------------------------------------------------------------------------


def test_approve_issues_both_codes_creates_a_truck_visit_and_an_audit_entry():
    _, transaction_id = export_drop()
    client, gate_user = gate()

    response = approve(client, transaction_id)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["status"] == "APPROVED"
    assert GD_CODE.fullmatch(body["code"])
    assert LX_CODE.fullmatch(body["truck_visit_code"])
    assert body["decided_at"] is not None
    assert body["reject_reason"] is None
    row = GateTransaction.objects.get(pk=transaction_id)
    assert row.decided_by_id == gate_user.pk
    assert row.code == body["code"]
    visit = TruckVisit.objects.get()
    assert (visit.transaction_id, visit.code, visit.status) == (
        transaction_id,
        body["truck_visit_code"],
        "APPROVED",
    )
    [entry] = decision_entries("GATE_TRANSACTION_APPROVE")
    assert entry.object_type == "GateTransaction"
    assert entry.object_id == transaction_id
    assert entry.actor_id == gate_user.pk
    assert entry.before == {"status": "PENDING"}
    assert entry.after == {
        "status": "APPROVED",
        "code": body["code"],
        "truck_visit_code": body["truck_visit_code"],
        "truck_visit_status": "APPROVED",
    }
    # Đọc lại qua chi tiết thấy cùng dữ liệu.
    assert client.get(f"{URL}/{transaction_id}").json() == body


def test_approve_a_held_container_is_allowed_and_shows_the_hold():
    _, transaction_id = import_pickup(customs_status="NOT_CLEARED")
    client, _ = gate()

    response = approve(client, transaction_id)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["status"] == "APPROVED"
    assert body["container_condition"] == {
        "customs_status": "NOT_CLEARED",
        "held": True,
        "held_reasons": [
            {"code": "NOT_CLEARED", "message": eligibility_rules.NOT_CLEARED},
        ],
    }


def test_eligible_container_is_not_held():
    _, transaction_id = import_pickup(customs_status="CLEARED")

    body = client_for(Role.GATE).get(f"{URL}/{transaction_id}").json()

    assert body["container_condition"] == {
        "customs_status": "CLEARED",
        "held": False,
        "held_reasons": [],
    }
    assert body["code"] is None
    assert body["truck_visit_code"] is None
    assert body["decided_at"] is None


@pytest.mark.parametrize("decided", ["APPROVED", "REJECTED"])
def test_deciding_again_is_409_and_changes_nothing(decided: str):
    _, transaction_id = export_drop()
    client, _ = gate()
    first = (
        approve(client, transaction_id)
        if decided == "APPROVED"
        else reject(client, transaction_id, {"reason": REASON})
    )
    assert first.status_code == HTTPStatus.OK
    before = GateTransaction.objects.values().get(pk=transaction_id)
    audit_count = AuditEntry.objects.count()

    responses = [
        approve(client, transaction_id),
        reject(client, transaction_id, {"reason": REASON}),
    ]

    for response in responses:
        assert response.status_code == HTTPStatus.CONFLICT
        assert response.json()["code"] == "INVALID_TRANSITION"
    assert GateTransaction.objects.values().get(pk=transaction_id) == before
    assert AuditEntry.objects.count() == audit_count
    assert TruckVisit.objects.count() == (1 if decided == "APPROVED" else 0)


def test_same_key_replays_the_approval_without_new_codes():
    _, transaction_id = export_drop()
    client, _ = gate()
    key = str(uuid4())

    first = approve(client, transaction_id, key)
    second = approve(client, transaction_id, key)

    assert first.status_code == second.status_code == HTTPStatus.OK
    assert first.json() == second.json()
    assert TruckVisit.objects.count() == 1
    assert len(decision_entries("GATE_TRANSACTION_APPROVE")) == 1


def test_same_key_with_another_reason_is_422_idempotency_mismatch():
    _, transaction_id = export_drop()
    client, _ = gate()
    key = str(uuid4())
    reject(client, transaction_id, {"reason": REASON}, key)

    response = reject(client, transaction_id, {"reason": "Lý do khác"}, key)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "IDEMPOTENCY_MISMATCH"
    assert GateTransaction.objects.get(pk=transaction_id).reject_reason == REASON
    [entry] = decision_entries("GATE_TRANSACTION_REJECT")
    assert entry.reason == REASON


def test_same_key_replays_the_rejection():
    _, transaction_id = export_drop()
    client, _ = gate()
    key = str(uuid4())

    first = reject(client, transaction_id, {"reason": REASON}, key)
    second = reject(client, transaction_id, {"reason": REASON}, key)

    assert first.status_code == second.status_code == HTTPStatus.OK
    assert first.json() == second.json()
    assert len(decision_entries("GATE_TRANSACTION_REJECT")) == 1


def test_consecutive_approvals_get_increasing_distinct_codes():
    customer_client, _ = customer()
    _, first_id = import_pickup(1, customer_client)
    _, second_id = import_pickup(2, customer_client)
    client, _ = gate()

    first = approve(client, first_id).json()
    second = approve(client, second_id).json()

    assert number(second["code"]) > number(first["code"])
    assert number(second["truck_visit_code"]) > number(first["truck_visit_code"])
    assert first["code"] != second["code"]
    assert first["truck_visit_code"] != second["truck_visit_code"]


# ---------------------------------------------------------------------------
# Từ chối.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(None, id="khong-body"),
        pytest.param("null", id="body-null"),
        pytest.param({}, id="thieu-reason"),
        pytest.param({"reason": None}, id="reason-null"),
        pytest.param({"reason": ""}, id="rong"),
        pytest.param({"reason": "   \n\t "}, id="khoang-trang"),
    ],
)
def test_reject_without_a_reason_is_422_reason_required(body):
    _, transaction_id = export_drop()

    response = reject(client_for(Role.GATE), transaction_id, body)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "REASON_REQUIRED"
    assert response.json()["fields"] == {"reason": [REASON_REQUIRED_MESSAGE]}
    assert GateTransaction.objects.get(pk=transaction_id).status == "PENDING"
    assert Container.objects.get().stage == "EXPECTED"
    assert not decision_entries("GATE_TRANSACTION_REJECT")


@pytest.mark.parametrize(
    ("reason", "message"),
    [
        ("x" * 501, "Tối đa 500 ký tự."),
        ("Sai\x00lý do", "Có ký tự không hợp lệ."),
    ],
)
def test_reject_with_a_wrong_reason_is_422_on_reason(reason: str, message: str):
    _, transaction_id = export_drop()

    response = reject(client_for(Role.GATE), transaction_id, {"reason": reason})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["fields"] == {"reason": [message]}
    assert GateTransaction.objects.get(pk=transaction_id).status == "PENDING"


def test_reason_is_checked_before_looking_up_the_transaction():
    response = reject(client_for(Role.GATE), 999_999_999, {"reason": " "})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "REASON_REQUIRED"


def test_reject_voids_the_visit_the_transaction_created():
    _, transaction_id = export_drop()
    client, gate_user = gate()

    response = reject(client, transaction_id, {"reason": f"  {REASON}  "})

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["status"] == "REJECTED"
    assert body["reject_reason"] == REASON
    assert body["code"] is None
    assert body["truck_visit_code"] is None
    assert body["decided_at"] is not None
    row = GateTransaction.objects.get(pk=transaction_id)
    assert row.decided_by_id == gate_user.pk
    assert Container.objects.get().stage == "VOID"
    assert not TruckVisit.objects.exists()
    [entry] = decision_entries("GATE_TRANSACTION_REJECT")
    assert entry.reason == REASON
    assert entry.before == {"status": "PENDING"}
    assert entry.after == {
        "status": "REJECTED",
        "container_id": row.container_id,
        "visit_voided": True,
    }


def test_reject_keeps_a_reused_visit():
    create_container(container_number(75954), stage="EXPECTED", direction="EXPORT")
    _, transaction_id = export_drop()
    assert GateTransaction.objects.get(pk=transaction_id).visit_created is False

    response = reject(client_for(Role.GATE), transaction_id, {"reason": REASON})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == "REJECTED"
    assert Container.objects.get().stage == "EXPECTED"
    [entry] = decision_entries("GATE_TRANSACTION_REJECT")
    assert entry.after["visit_voided"] is False


def test_reject_keeps_a_created_visit_that_still_has_a_discharge_order():
    """Retro Epic 6 B5: lượt còn lệnh dỡ tàu chưa kết thúc thì không `VOID`."""
    _, transaction_id = export_drop()
    row = GateTransaction.objects.get(pk=transaction_id)
    assert row.visit_created is True
    create_order(
        user_actor(UserFactory.create()),
        row.container,
        None,
        OrderKind.DISCHARGE,
    )

    response = reject(client_for(Role.GATE), transaction_id, {"reason": REASON})

    assert response.status_code == HTTPStatus.OK
    assert Container.objects.get().stage == "EXPECTED"
    [entry] = decision_entries("GATE_TRANSACTION_REJECT")
    assert entry.after["visit_voided"] is False


def test_reject_keeps_a_created_visit_that_has_another_open_transaction():
    customer_client, user = customer()
    _, transaction_id = export_drop(customer_client)
    row = GateTransaction.objects.get(pk=transaction_id)
    GateTransaction.objects.create(
        company=user.company,
        created_by=user,
        container=row.container,
        kind="EMPTY_PICKUP",
        cargo_kind="GP",
        document_no="LTR-1",
        expected_date=row.expected_date,
    )

    response = reject(client_for(Role.GATE), transaction_id, {"reason": REASON})

    assert response.status_code == HTTPStatus.OK
    assert Container.objects.get().stage == "EXPECTED"


def test_reject_a_pickup_keeps_the_in_yard_visit():
    _, transaction_id = import_pickup()

    response = reject(client_for(Role.GATE), transaction_id, {"reason": REASON})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == "REJECTED"
    assert Container.objects.get().stage == "IN_YARD"


def test_rejected_drop_can_be_registered_again():
    """Lượt cũ đã VOID: đăng ký lại tạo lượt EXPECTED mới."""
    customer_client, _ = customer()
    _, transaction_id = export_drop(customer_client)
    reject(client_for(Role.GATE), transaction_id, {"reason": REASON})

    response = post(customer_client, export_body(open_visit(voyage_no="246N")))

    assert response.status_code == HTTPStatus.OK
    assert sorted(Container.objects.values_list("stage", flat=True)) == [
        "EXPECTED",
        "VOID",
    ]


# ---------------------------------------------------------------------------
# Không có giao dịch, sai vai trò.
# ---------------------------------------------------------------------------


def test_missing_transaction_is_404():
    client = client_for(Role.GATE)

    approved = approve(client, 999_999_999)
    rejected = reject(client, 999_999_999, {"reason": REASON})

    assert approved.status_code == rejected.status_code == HTTPStatus.NOT_FOUND
    assert approved.json()["code"] == rejected.json()["code"] == "NOT_FOUND"


@pytest.mark.parametrize("role", NOT_GATE, ids=str)
def test_only_gate_decides(role: Role):
    _, transaction_id = export_drop()
    client = client_for(role)

    approved = approve(client, transaction_id)
    rejected = reject(client, transaction_id, {"reason": REASON})

    for response in (approved, rejected):
        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == "PERMISSION_DENIED"
    assert GateTransaction.objects.get(pk=transaction_id).status == "PENDING"
    assert not TruckVisit.objects.exists()


def test_missing_idempotency_key_is_422():
    _, transaction_id = export_drop()
    client = client_for(Role.GATE)

    response = client.post(f"{URL}/{transaction_id}/approve")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert "Idempotency-Key" in response.json()["fields"]
    assert GateTransaction.objects.get(pk=transaction_id).status == "PENDING"


# ---------------------------------------------------------------------------
# Đồng thời.
# ---------------------------------------------------------------------------


def _pending_transaction_id() -> int:
    return export_drop()[1]


@pytest.mark.django_db(transaction=True)
def test_concurrent_approve_and_reject_one_wins_other_is_409():
    transaction_id = _pending_transaction_id()
    gates = [user_actor(UserFactory.create(role=Role.GATE)) for _ in range(2)]
    calls = [
        lambda: services.approve_transaction(gates[0], transaction_id),
        lambda: services.reject_transaction(gates[1], transaction_id, REASON),
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert [error.code for error in errors] == [ErrorCode.INVALID_TRANSITION]
    row = GateTransaction.objects.get(pk=transaction_id)
    assert row.status == successes[0].status
    assert TruckVisit.objects.count() == (1 if row.status == "APPROVED" else 0)
    assert (
        AuditEntry.objects.filter(
            action__in=["GATE_TRANSACTION_APPROVE", "GATE_TRANSACTION_REJECT"],
        ).count()
        == 1
    )


@pytest.mark.django_db(transaction=True)
def test_concurrent_approvals_one_wins_other_is_409():
    transaction_id = _pending_transaction_id()
    gates = [user_actor(UserFactory.create(role=Role.GATE)) for _ in range(2)]
    calls = [
        lambda actor=actor: services.approve_transaction(actor, transaction_id)
        for actor in gates
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert [error.code for error in errors] == [ErrorCode.INVALID_TRANSITION]
    assert TruckVisit.objects.count() == 1


# ---------------------------------------------------------------------------
# Dữ liệu giao dịch: cách ly, thứ tự.
# ---------------------------------------------------------------------------


def test_customer_sees_its_approved_transaction_other_company_does_not():
    client_a, transaction_id = export_drop()
    client_b, _ = customer()
    approve(client_for(Role.GATE), transaction_id)

    items_a = client_a.get(URL).json()["items"]
    body_b = client_b.get(URL).json()

    assert [(item["id"], item["status"]) for item in items_a] == [
        (transaction_id, "APPROVED"),
    ]
    assert LX_CODE.fullmatch(items_a[0]["truck_visit_code"])
    assert body_b == {"items": [], "count": 0}
    assert client_b.get(f"{URL}/{transaction_id}").status_code == HTTPStatus.NOT_FOUND


def test_customer_reads_the_reason_and_time_of_its_rejection():
    client_a, transaction_id = export_drop()
    reject(client_for(Role.GATE), transaction_id, {"reason": REASON})
    decided_at = GateTransaction.objects.get(pk=transaction_id).decided_at

    detail = client_a.get(f"{URL}/{transaction_id}").json()
    [item] = client_a.get(URL).json()["items"]

    for body in (detail, item):
        assert body["status"] == "REJECTED"
        assert body["reject_reason"] == REASON
        # JSON giữ tới mili giây.
        read = datetime.fromisoformat(body["decided_at"])
        assert abs(read - decided_at) < timedelta(milliseconds=1)


def test_list_orders_oldest_first_on_request():
    customer_client, _ = customer()
    _, older = import_pickup(1, customer_client)
    _, newer = import_pickup(2, customer_client)
    now = timezone.now()
    GateTransaction.objects.filter(pk=older).update(created_at=now - timedelta(hours=1))
    GateTransaction.objects.filter(pk=newer).update(created_at=now)
    client = client_for(Role.GATE)

    oldest_first = client.get(URL, {"ordering": "created_at"}).json()["items"]
    newest_first = client.get(URL, {"ordering": "-created_at"}).json()["items"]
    default = client.get(URL).json()["items"]

    assert [item["id"] for item in oldest_first] == [older, newer]
    assert [item["id"] for item in newest_first] == [newer, older]
    assert default == newest_first


def test_oldest_first_follows_created_at_not_id():
    """Id lớn hơn mà `created_at` sớm hơn: thứ tự theo `created_at`, không theo id."""
    customer_client, _ = customer()
    _, first_id = import_pickup(1, customer_client)
    _, second_id = import_pickup(2, customer_client)
    now = timezone.now()
    GateTransaction.objects.filter(pk=first_id).update(created_at=now)
    GateTransaction.objects.filter(pk=second_id).update(
        created_at=now - timedelta(hours=1),
    )

    items = client_for(Role.GATE).get(URL, {"ordering": "created_at"}).json()["items"]

    assert second_id > first_id
    assert [item["id"] for item in items] == [second_id, first_id]


def test_oldest_first_breaks_equal_created_at_by_ascending_id():
    customer_client, _ = customer()
    ids = [import_pickup(serial, customer_client)[1] for serial in (1, 2, 3)]
    GateTransaction.objects.update(created_at=timezone.now())

    items = client_for(Role.GATE).get(URL, {"ordering": "created_at"}).json()["items"]

    assert [item["id"] for item in items] == sorted(ids)


def test_wrong_ordering_is_422():
    response = client_for(Role.GATE).get(URL, {"ordering": "id"})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert set(response.json()["fields"]) == {"ordering"}


def _list_queries(client: Client) -> int:
    with CaptureQueriesContext(connection) as queries:
        response = client.get(URL)
    assert response.status_code == HTTPStatus.OK
    return len(queries)


def test_list_reads_container_conditions_in_one_batch():
    """Số câu SQL không tăng theo số dòng (`panel_facts` đọc theo lô, mã lượt xe qua
    join `truck_visit`), kể cả khi có dòng đã duyệt."""
    customer_client, _ = customer()
    _, first_id = import_pickup(1, customer_client)
    client, _ = gate()
    approve(client, first_id)
    client.get(URL)  # Nạp phiên lần đầu.
    one_row = _list_queries(client)
    for serial in range(2, 6):
        _, transaction_id = import_pickup(serial, customer_client)
        if serial % 2 == 0:
            approve(client, transaction_id)

    five_rows = _list_queries(client)

    assert five_rows == one_row
    body = client.get(URL).json()
    assert body["count"] == 5  # noqa: PLR2004
    assert all(item["container_condition"]["held"] for item in body["items"])
    approved = [item for item in body["items"] if item["status"] == "APPROVED"]
    assert len(approved) == 3  # noqa: PLR2004
    assert all(LX_CODE.fullmatch(item["truck_visit_code"]) for item in approved)
