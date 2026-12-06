"""I/O Matrix story 3.1 phần A: `POST /api/gate-transactions`
(`create_gate_transaction`), `GET /api/gate-transactions` (`list_gate_transactions`)
và `GET /api/gate-transactions/{id}` (`get_gate_transaction`); story 3.2 phần D: người
xử lý (`decided_by`, ẩn với Khách hàng), lọc `mine`, thứ tự `-decided_at`.

Mỗi dòng I/O Matrix có test ở đây (luật hình thức có thêm test thuần ở
`test_transaction_rules.py`). Gọi qua `django.test.Client` (chuỗi middleware thật). Ca
đồng thời chạy thật trên PostgreSQL: `django_db(transaction=True)`, hai luồng (mỗi
luồng một kết nối), gọi vỏ `@entrypoint`.
"""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_vessel_visit
from mis.catalog.tests.factories import schedule_with_cutoff
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.gate import services
from mis.gate.models import GateTransaction
from mis.gate.rules import transaction as rules
from mis.gate.rules.transaction import NewTransaction
from mis.gate.rules.transaction import TransactionKind
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes

if TYPE_CHECKING:
    from mis.catalog.models import VesselVisit
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

URL = "/api/gate-transactions"
NUMBER = container_number(75954)  # TCXU0759543
TRANSACTION_OPEN_MESSAGE = ERROR_MESSAGES[ErrorCode.TRANSACTION_OPEN]
ITEM_FIELDS = {
    "code",
    "decided_at",
    "decided_by",
    "container_condition",
    "id",
    "kind",
    "status",
    "company",
    "container_number",
    "container_number_display",
    "cargo_kind",
    "vessel_visit",
    "booking_no",
    "declaration_no",
    "document_no",
    "vgm_kg",
    "imdg_class",
    "set_temperature_c",
    "seal_no",
    "line",
    "expected_date",
    "truck_visit_code",
    "reject_reason",
    "created_at",
    "visit",
}
READERS = (Role.CUSTOMER, Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER)
STAFF_READERS = (Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER)


@pytest.fixture(autouse=True)
def _limits(settings):
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 30


def today() -> str:
    return rules.vietnam_date(timezone.now()).isoformat()


def open_visit(hours: float = 22, voyage_no: str = "245N") -> VesselVisit:
    """Chuyến còn `hours` giờ tới cut-off (âm là đã quá)."""
    cutoff = timezone.now() + timedelta(hours=hours)
    return create_vessel_visit("MSC ANNA", voyage_no, **schedule_with_cutoff(cutoff))


def logged_in(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def customer() -> tuple[Client, User]:
    user = UserFactory.create(role=Role.CUSTOMER)
    return logged_in(user), user


def client_for(role: Role) -> Client:
    return logged_in(UserFactory.create(role=role))


def export_body(visit: VesselVisit, **overrides: Any) -> dict[str, Any]:
    return {
        "kind": "EXPORT_DROP",
        "container_number": "tcxu 075954 3",
        "cargo_kind": "GP",
        "vessel_visit_id": visit.pk,
        "booking_no": "BK-001",
        "declaration_no": "TK-123",
        "vgm_kg": 24_000,
        "seal_no": "SL-01",
        "expected_date": today(),
        **overrides,
    }


def pickup_body(**overrides: Any) -> dict[str, Any]:
    return {
        "kind": "IMPORT_PICKUP",
        "container_number": NUMBER,
        "document_no": "DO-1",
        "expected_date": today(),
        **overrides,
    }


def post(client: Client, body: dict[str, Any], key: str | None = None):
    return client.post(
        URL,
        data=body,
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def rejected_fields() -> dict[str, Any]:
    """Trường của giao dịch đã từ chối, khớp ràng buộc trạng thái/quyết của CSDL (để ghi
    thẳng bằng ORM trong test)."""
    return {
        "status": "REJECTED",
        "reject_reason": "Sai chứng từ",
        "decided_at": timezone.now(),
        "decided_by": UserFactory.create(role=Role.GATE),
    }


def assert_nothing_written() -> None:
    assert GateTransaction.objects.count() == 0
    assert AuditEntry.objects.filter(action="GATE_TRANSACTION_CREATE").count() == 0


def assert_field_error(response, fields: dict[str, list[str]]) -> None:
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["fields"] == fields


def assert_form_error(response, message: str) -> None:
    """Kiểm tự động không đạt: 422 chỉ `message`, không `fields`."""
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        "code": "VALIDATION_ERROR",
        "message": message,
        "fields": {},
    }


# ---------------------------------------------------------------------------
# Tạo: hạ hàng xuất.
# ---------------------------------------------------------------------------


def test_valid_export_drop_is_pending_with_a_new_expected_visit():
    client, user = customer()
    visit = open_visit()

    response = post(client, export_body(visit))

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert set(body) == ITEM_FIELDS
    assert body["status"] == "PENDING"
    assert body["kind"] == "EXPORT_DROP"
    assert body["company"] == {"id": user.company.pk, "name": user.company.name}
    assert body["container_number"] == NUMBER
    assert body["container_number_display"] == "TCXU 075954 3"
    assert body["vessel_visit"] == {"id": visit.pk, "label": "MSC ANNA / 245N"}
    assert body["truck_visit_code"] is None
    assert body["document_no"] is None

    row = GateTransaction.objects.get()
    assert row.visit_created is True
    assert row.created_by_id == user.pk
    container = Container.objects.get()
    assert (container.stage, container.direction) == ("EXPECTED", "EXPORT")
    assert (container.vgm_kg, container.seal_no) == (24_000, "SL-01")
    assert container.vessel_visit_id == visit.pk
    assert row.container_id == container.pk

    entry = AuditEntry.objects.get(action="GATE_TRANSACTION_CREATE")
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "GateTransaction",
        row.pk,
        NUMBER,
    )
    assert entry.actor_id == user.pk
    assert entry.after["company_id"] == user.company.pk
    assert entry.after["container_id"] == container.pk
    assert entry.after["visit_created"] is True
    assert not any(key.endswith("_name") for key in entry.after)


def test_created_transaction_reads_back_with_every_declared_field():
    client, _ = customer()
    visit = open_visit()
    created = post(
        client,
        export_body(visit, cargo_kind="RF", set_temperature_c=-18.5),
    ).json()

    detail = client.get(f"{URL}/{created['id']}")

    assert detail.status_code == HTTPStatus.OK
    body = detail.json()
    assert body == created
    assert {
        name: body[name]
        for name in (
            "cargo_kind",
            "booking_no",
            "declaration_no",
            "vgm_kg",
            "set_temperature_c",
            "seal_no",
            "expected_date",
            "status",
            "truck_visit_code",
            "reject_reason",
        )
    } == {
        "cargo_kind": "RF",
        "booking_no": "BK-001",
        "declaration_no": "TK-123",
        "vgm_kg": 24_000,
        "set_temperature_c": -18.5,
        "seal_no": "SL-01",
        "expected_date": today(),
        "status": "PENDING",
        "truck_visit_code": None,
        "reject_reason": None,
    }


def test_export_drop_reuses_an_expected_export_visit():
    existing = create_container(NUMBER, stage="EXPECTED", direction="EXPORT")
    client, _ = customer()

    response = post(client, export_body(open_visit()))

    assert response.status_code == HTTPStatus.OK
    row = GateTransaction.objects.get()
    assert row.visit_created is False
    assert row.container_id == existing.pk
    assert Container.objects.count() == 1


def test_company_comes_from_the_logged_in_customer_not_the_body():
    client, user = customer()
    other = UserFactory.create(role=Role.CUSTOMER)

    response = post(
        client,
        export_body(
            open_visit(),
            company_id=other.company.pk,
            company=other.company.pk,
        ),
    )

    assert response.status_code == HTTPStatus.OK
    assert GateTransaction.objects.get().company_id == user.company.pk


# ---------------------------------------------------------------------------
# Kiểm hình thức: 422 kèm `fields`, không ghi gì.
# ---------------------------------------------------------------------------


def test_wrong_check_digit_is_422_on_container_number():
    client, _ = customer()

    response = post(client, export_body(open_visit(), container_number="TCXU0759548"))

    assert_field_error(
        response,
        {
            "container_number": [
                "Sai chữ số kiểm tra (ISO 6346). Kiểm lại từng ký tự của số container.",
            ],
        },
    )
    assert_nothing_written()
    assert Container.objects.count() == 0


def test_dg_without_imdg_class_is_422_on_imdg_class():
    client, _ = customer()

    response = post(client, export_body(open_visit(), cargo_kind="DG", imdg_class=""))

    assert_field_error(response, {"imdg_class": ["Hàng DG phải có lớp IMDG."]})
    assert_nothing_written()


def test_vgm_over_the_limit_is_422_on_vgm_kg():
    client, _ = customer()

    response = post(client, export_body(open_visit(), vgm_kg=31_720))

    assert_field_error(
        response,
        {"vgm_kg": ["VGM vượt 1.240 kg (khai 31.720 kg, giới hạn 30.480 kg)"]},
    )
    assert_nothing_written()
    assert Container.objects.count() == 0


def test_field_of_another_kind_is_422_on_that_field():
    create_container(NUMBER, stage="IN_YARD", direction="IMPORT")
    client, _ = customer()

    response = post(client, pickup_body(booking_no="BK-1"))

    assert_field_error(response, {"booking_no": ["Không dùng cho loại giao dịch này."]})
    assert_nothing_written()


def test_expected_date_in_the_past_is_422_on_expected_date():
    create_container(NUMBER, stage="IN_YARD", direction="IMPORT")
    client, _ = customer()
    yesterday = (rules.vietnam_date(timezone.now()) - timedelta(days=1)).isoformat()

    response = post(client, pickup_body(expected_date=yesterday))

    assert_field_error(response, {"expected_date": [rules.EXPECTED_DATE_PAST]})
    assert_nothing_written()


def test_wrong_kind_is_422_from_the_schema():
    client, _ = customer()

    response = post(client, {"kind": "SOMETHING"})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert set(response.json()["fields"]) == {"kind"}
    assert_nothing_written()


# ---------------------------------------------------------------------------
# Kiểm tự động: 422 chỉ `message` (ngày sau cut-off là lỗi ở ô), không ghi gì.
# ---------------------------------------------------------------------------


def test_past_cutoff_is_422_with_only_a_message():
    client, _ = customer()
    visit = open_visit(hours=-1)

    response = post(client, export_body(visit))

    message = response.json()["message"]
    assert_form_error(response, message)
    assert message.startswith("Chuyến MSC ANNA / 245N đã quá cut-off (")
    assert_nothing_written()
    assert Container.objects.count() == 0


def test_cancelled_vessel_visit_is_422_with_only_a_message():
    """Story 6.6 phần B: chuyến đã hủy bị từ chối trước cả cut-off (chuyến này còn đã
    quá cut-off nhưng câu báo là "đã hủy")."""
    client, _ = customer()
    visit = open_visit(hours=-1)
    type(visit).objects.filter(pk=visit.pk).update(cancelled_at=timezone.now())

    response = post(client, export_body(visit))

    assert_form_error(response, "Chuyến MSC ANNA / 245N đã hủy.")
    assert_nothing_written()
    assert Container.objects.count() == 0


def test_unknown_vessel_visit_is_422_with_only_a_message():
    client, _ = customer()
    visit = open_visit()

    response = post(client, export_body(visit, vessel_visit_id=visit.pk + 1000))

    assert_form_error(response, "Không có chuyến tàu này.")
    assert_nothing_written()


def test_expected_date_after_the_cutoff_day_is_422_on_expected_date():
    client, _ = customer()
    visit = open_visit(hours=1)
    cutoff_day = rules.vietnam_date(visit.cutoff)
    later = (cutoff_day + timedelta(days=1)).isoformat()

    response = post(client, export_body(visit, expected_date=later))

    assert_field_error(
        response,
        {
            "expected_date": [
                (
                    "Ngày dự kiến không được sau ngày cut-off của chuyến "
                    f"({cutoff_day.strftime('%d/%m/%Y')})."
                ),
            ],
        },
    )
    assert_nothing_written()


@pytest.mark.parametrize("stage", [None, "EXPECTED"])
def test_pickup_of_a_container_not_in_the_yard_is_422_with_only_a_message(
    stage: str | None,
):
    if stage is not None:
        create_container(NUMBER, stage=stage, direction="IMPORT")
    client, _ = customer()

    response = post(client, pickup_body())

    assert_form_error(response, "Container TCXU 075954 3 không có trong bãi.")
    assert_nothing_written()


@pytest.mark.parametrize(
    ("kind", "direction", "message"),
    [
        ("IMPORT_PICKUP", "EXPORT", "Container TCXU 075954 3 không phải hàng nhập."),
        (
            "EMPTY_PICKUP",
            "IMPORT",
            "Container TCXU 075954 3 không phải container rỗng.",
        ),
    ],
)
def test_pickup_of_the_wrong_direction_is_422_with_only_a_message(
    kind: str,
    direction: str,
    message: str,
):
    create_container(NUMBER, stage="IN_YARD", direction=direction)
    client, _ = customer()

    response = post(client, pickup_body(kind=kind))

    assert_form_error(response, message)
    assert_nothing_written()


# ---------------------------------------------------------------------------
# Lấy hàng, hạ rỗng hợp lệ.
# ---------------------------------------------------------------------------


def test_import_pickup_attaches_the_in_yard_visit_and_copies_its_kind():
    container = create_container(
        NUMBER,
        stage="IN_YARD",
        direction="IMPORT",
        kind="DG",
        imdg_class="3",
    )
    client, _ = customer()

    response = post(client, pickup_body())

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert (body["kind"], body["cargo_kind"], body["document_no"]) == (
        "IMPORT_PICKUP",
        "DG",
        "DO-1",
    )
    assert body["vessel_visit"] is None
    assert body["imdg_class"] is None
    row = GateTransaction.objects.get()
    assert (row.container_id, row.visit_created) == (container.pk, False)


def test_empty_pickup_of_an_in_yard_empty():
    create_container(NUMBER, stage="IN_YARD", direction="EMPTY")
    client, _ = customer()

    response = post(client, pickup_body(kind="EMPTY_PICKUP", document_no="TR-1"))

    assert response.status_code == HTTPStatus.OK
    assert response.json()["kind"] == "EMPTY_PICKUP"


def test_empty_drop_creates_an_expected_empty_visit():
    client, _ = customer()

    response = post(
        client,
        {
            "kind": "EMPTY_DROP",
            "container_number": NUMBER,
            "cargo_kind": "RF",
            "document_no": "CT-9",
            "line": "MSC",
            "expected_date": today(),
        },
    )

    assert response.status_code == HTTPStatus.OK
    assert response.json()["line"] == "MSC"
    container = Container.objects.get()
    assert (container.stage, container.direction, container.kind) == (
        "EXPECTED",
        "EMPTY",
        "RF",
    )
    assert GateTransaction.objects.get().visit_created is True


# ---------------------------------------------------------------------------
# Xung đột: 409.
# ---------------------------------------------------------------------------


def test_drop_when_the_open_visit_conflicts_is_409_visit_conflict():
    create_container(NUMBER, stage="IN_YARD", direction="EXPORT")
    client, _ = customer()

    response = post(client, export_body(open_visit()))

    assert response.status_code == HTTPStatus.CONFLICT
    body = response.json()
    assert body["code"] == "VISIT_CONFLICT"
    assert body["message"].startswith(
        "Container TCXU 075954 3 đang có một lượt chưa xong",
    )
    assert_nothing_written()


def test_open_transaction_of_the_same_kind_is_409_for_any_company():
    first, _ = customer()
    second, _ = customer()
    visit = open_visit()
    assert post(first, export_body(visit)).status_code == HTTPStatus.OK

    response = post(second, export_body(visit, booking_no="BK-002"))

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "TRANSACTION_OPEN",
        "message": TRANSACTION_OPEN_MESSAGE,
        "fields": {},
    }
    assert GateTransaction.objects.count() == 1
    assert Container.objects.count() == 1


def test_rejected_transaction_does_not_block_a_new_one():
    client, _ = customer()
    visit = open_visit()
    post(client, export_body(visit))
    GateTransaction.objects.update(**rejected_fields())

    response = post(client, export_body(visit))

    assert response.status_code == HTTPStatus.OK
    assert GateTransaction.objects.count() == 2  # noqa: PLR2004


def test_new_visit_rolls_back_when_the_transaction_is_refused(monkeypatch):
    def refuse(container_id: int, kind: TransactionKind) -> None:
        raise DomainError(ErrorCode.TRANSACTION_OPEN)

    monkeypatch.setattr(services, "_refuse_open_transaction", refuse)
    client, _ = customer()

    response = post(client, export_body(open_visit()))

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "TRANSACTION_OPEN"
    assert Container.objects.count() == 0
    assert_nothing_written()


def test_unique_constraint_is_the_last_guard(monkeypatch):
    """Bỏ bước kiểm trước khi ghi: unique một phần của CSDL vẫn chặn, trả 409 (không
    500), lượt container giữ nguyên."""
    client, _ = customer()
    visit = open_visit()
    post(client, export_body(visit))
    monkeypatch.setattr(services, "_refuse_open_transaction", lambda *_: None)

    response = post(client, export_body(visit))

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "TRANSACTION_OPEN"
    assert GateTransaction.objects.count() == 1
    assert Container.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_creates_of_one_container_one_wins_other_is_409():
    first = UserFactory.create(role=Role.CUSTOMER)
    second = UserFactory.create(role=Role.CUSTOMER)
    visit = open_visit()
    new = NewTransaction(
        kind=TransactionKind.EXPORT_DROP,
        container_number=NUMBER,
        cargo_kind="GP",
        vessel_visit_id=visit.pk,
        booking_no="BK-001",
        declaration_no="TK-123",
        vgm_kg=24_000,
        seal_no="SL-01",
        expected_date=rules.vietnam_date(timezone.now()),
    )
    calls = [
        lambda user=user: services.create_transaction(user_actor(user), new)
        for user in (first, second)
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert [error.code for error in errors] == [ErrorCode.TRANSACTION_OPEN]
    assert GateTransaction.objects.count() == 1
    assert Container.objects.count() == 1
    assert AuditEntry.objects.filter(action="GATE_TRANSACTION_CREATE").count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_pickups_of_one_container_one_wins_other_is_409():
    create_container(NUMBER, stage="IN_YARD", direction="IMPORT")
    users = [UserFactory.create(role=Role.CUSTOMER) for _ in range(2)]
    new = NewTransaction(
        kind=TransactionKind.IMPORT_PICKUP,
        container_number=NUMBER,
        document_no="DO-1",
        expected_date=rules.vietnam_date(timezone.now()),
    )
    calls = [
        lambda user=user: services.create_transaction(user_actor(user), new)
        for user in users
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert [error.code for error in errors] == [ErrorCode.TRANSACTION_OPEN]
    assert GateTransaction.objects.count() == 1


# ---------------------------------------------------------------------------
# Idempotency-Key.
# ---------------------------------------------------------------------------


def test_same_key_and_body_creates_one_transaction_and_one_audit_entry():
    client, _ = customer()
    body = export_body(open_visit())
    key = str(uuid4())

    first = post(client, body, key)
    second = post(client, body, key)

    assert first.status_code == second.status_code == HTTPStatus.OK
    assert first.json() == second.json()
    assert GateTransaction.objects.count() == 1
    assert AuditEntry.objects.filter(action="GATE_TRANSACTION_CREATE").count() == 1


def test_same_key_with_another_body_is_422_idempotency_mismatch():
    client, _ = customer()
    visit = open_visit()
    key = str(uuid4())
    post(client, export_body(visit), key)

    response = post(client, export_body(visit, booking_no="BK-999"), key)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "IDEMPOTENCY_MISMATCH"
    assert GateTransaction.objects.count() == 1


def test_missing_idempotency_key_is_422():
    client, _ = customer()

    response = client.post(
        URL,
        data=export_body(open_visit()),
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert "Idempotency-Key" in response.json()["fields"]
    assert_nothing_written()


# ---------------------------------------------------------------------------
# Quyền và cách ly doanh nghiệp.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role is not Role.CUSTOMER],
    ids=str,
)
def test_only_customers_create(role: Role):
    response = post(client_for(role), export_body(open_visit()))

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"
    assert_nothing_written()


def test_rtg_operator_cannot_read():
    client = client_for(Role.RTG_OPERATOR)

    assert client.get(URL).status_code == HTTPStatus.FORBIDDEN
    assert client.get(f"{URL}/1").status_code == HTTPStatus.FORBIDDEN


def make_transactions() -> tuple[tuple[Client, User, int], tuple[Client, User, int]]:
    """Customer A hạ hàng xuất, Customer B lấy hàng nhập; trả (client, user, id)."""
    client_a, user_a = customer()
    client_b, user_b = customer()
    a_id = post(client_a, export_body(open_visit())).json()["id"]
    other = container_number(1)
    create_container(other, stage="IN_YARD", direction="IMPORT")
    b_id = post(client_b, pickup_body(container_number=other)).json()["id"]
    return (client_a, user_a, a_id), (client_b, user_b, b_id)


def test_customer_cannot_open_another_companys_transaction():
    (client_a, _, a_id), (client_b, _, b_id) = make_transactions()

    foreign = client_b.get(f"{URL}/{a_id}")
    missing = client_b.get(f"{URL}/999999999")

    assert foreign.status_code == missing.status_code == HTTPStatus.NOT_FOUND
    assert foreign.json() == missing.json()
    assert client_a.get(f"{URL}/{a_id}").status_code == HTTPStatus.OK
    assert client_b.get(f"{URL}/{b_id}").status_code == HTTPStatus.OK


def test_customer_lists_only_its_own_company():
    (client_a, _, a_id), (client_b, user_b, b_id) = make_transactions()

    body_a = client_a.get(URL).json()
    body_b = client_b.get(URL).json()

    assert [item["id"] for item in body_a["items"]] == [a_id]
    assert body_a["count"] == 1
    assert [item["id"] for item in body_b["items"]] == [b_id]
    assert body_b["items"][0]["company"]["id"] == user_b.company.pk


@pytest.mark.parametrize("role", STAFF_READERS, ids=str)
def test_staff_see_every_company(role: Role):
    (_, _, a_id), (_, _, b_id) = make_transactions()
    client = client_for(role)

    body = client.get(URL).json()

    assert [item["id"] for item in body["items"]] == [b_id, a_id]
    assert body["count"] == 2  # noqa: PLR2004
    assert client.get(f"{URL}/{a_id}").status_code == HTTPStatus.OK
    assert set(body["items"][0]) == ITEM_FIELDS


# ---------------------------------------------------------------------------
# Danh sách: lọc, phân trang, lỗi.
# ---------------------------------------------------------------------------


def test_list_filters_by_status_and_pages_newest_first():
    (_, _, a_id), (_, _, b_id) = make_transactions()
    GateTransaction.objects.filter(pk=a_id).update(**rejected_fields())
    client = client_for(Role.GATE)

    pending = client.get(URL, {"status": "PENDING"}).json()
    both = client.get(f"{URL}?status=PENDING&status=REJECTED").json()
    page = client.get(URL, {"limit": 1, "offset": 1}).json()

    assert [item["id"] for item in pending["items"]] == [b_id]
    assert pending["count"] == 1
    assert [item["id"] for item in both["items"]] == [b_id, a_id]
    assert [item["id"] for item in page["items"]] == [a_id]
    assert page["count"] == 2  # noqa: PLR2004


def test_empty_list():
    response = client_for(Role.MANAGER).get(URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"items": [], "count": 0}


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ({"status": "DONE"}, "status"),
        ({"limit": 0}, "limit"),
        ({"limit": 201}, "limit"),
        ({"offset": -1}, "offset"),
        ({"ordering": "abc"}, "ordering"),
        ({"mine": "maybe"}, "mine"),
    ],
)
def test_wrong_filter_is_422_on_that_field(query: dict[str, Any], field: str):
    response = client_for(Role.GATE).get(URL, query)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert set(response.json()["fields"]) == {field}


@pytest.mark.parametrize("path", ["0", "abc", str(2**63)])
def test_wrong_id_on_the_path_is_422(path: str):
    response = client_for(Role.GATE).get(f"{URL}/{path}")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


@pytest.mark.parametrize("role", READERS, ids=str)
def test_every_reader_gets_the_list(role: Role):
    assert client_for(role).get(URL).status_code == HTTPStatus.OK


def test_list_sorts_by_created_at_before_id():
    (_, _, a_id), (_, _, b_id) = make_transactions()
    now = timezone.now()
    # Id lớn hơn (B) là giao dịch cũ hơn: thứ tự phải theo `created_at`, không theo id.
    GateTransaction.objects.filter(pk=a_id).update(created_at=now)
    GateTransaction.objects.filter(pk=b_id).update(created_at=now - timedelta(hours=1))

    body = client_for(Role.GATE).get(URL).json()

    assert b_id > a_id
    assert [item["id"] for item in body["items"]] == [a_id, b_id]


# ---------------------------------------------------------------------------
# Ngưỡng đọc từ setting.
# ---------------------------------------------------------------------------


def test_max_days_ahead_is_read_from_the_setting(settings):
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 1
    create_container(NUMBER, stage="IN_YARD", direction="IMPORT")
    client, _ = customer()
    local_today = rules.vietnam_date(timezone.now())
    too_far = (local_today + timedelta(days=2)).isoformat()
    last = (local_today + timedelta(days=1)).strftime("%d/%m/%Y")

    response = post(client, pickup_body(expected_date=too_far))

    assert_field_error(
        response,
        {
            "expected_date": [
                f"Ngày dự kiến tối đa 1 ngày kể từ hôm nay (đến hết {last}).",
            ],
        },
    )
    assert_nothing_written()


def test_max_vgm_is_read_from_the_setting(settings):
    settings.MIS_MAX_VGM_KG = 20_000
    client, _ = customer()

    response = post(client, export_body(open_visit(), vgm_kg=24_000))

    assert_field_error(
        response,
        {"vgm_kg": ["VGM vượt 4.000 kg (khai 24.000 kg, giới hạn 20.000 kg)"]},
    )
    assert_nothing_written()
    assert Container.objects.count() == 0


# ---------------------------------------------------------------------------
# Chốt chặn cuối ở services: tác nhân không có doanh nghiệp.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "actor",
    [
        pytest.param(lambda: user_actor(UserFactory.create(role=Role.GATE)), id="GATE"),
        pytest.param(lambda: SYSTEM, id="SYSTEM"),
    ],
)
def test_actor_without_a_company_cannot_create(actor):
    visit = open_visit()
    new = NewTransaction(
        kind=TransactionKind.EXPORT_DROP,
        container_number=NUMBER,
        cargo_kind="GP",
        vessel_visit_id=visit.pk,
        booking_no="BK-001",
        declaration_no="TK-123",
        vgm_kg=24_000,
        seal_no="SL-01",
        expected_date=rules.vietnam_date(timezone.now()),
    )

    with pytest.raises(DomainError) as caught:
        services.create_transaction(actor(), new)

    assert caught.value.code == ErrorCode.PERMISSION_DENIED
    assert_nothing_written()
    assert Container.objects.count() == 0


# ---------------------------------------------------------------------------
# Đã xử lý (story 3.2 phần D): người xử lý, "của tôi", mới xử lý trước.
# ---------------------------------------------------------------------------


def gate_user(name: str = "Bùi Minh Hải") -> tuple[Client, User]:
    user = UserFactory.create(role=Role.GATE, name=name)
    return logged_in(user), user


def decide(client: Client, transaction_id: int, *, reason: str | None = None) -> None:
    """GATE duyệt (`reason` None) hoặc từ chối giao dịch qua API thật."""
    headers = {"Idempotency-Key": str(uuid4())}
    if reason is None:
        response = client.post(f"{URL}/{transaction_id}/approve", headers=headers)
    else:
        response = client.post(
            f"{URL}/{transaction_id}/reject",
            data={"reason": reason},
            content_type="application/json",
            headers=headers,
        )
    assert response.status_code == HTTPStatus.OK, response.json()


def pickups(count: int) -> tuple[Client, list[int]]:
    """Một Khách hàng lấy hàng nhập `count` container đang IN_YARD; trả (client, id)."""
    client, _ = customer()
    ids = []
    for serial in range(1, count + 1):
        number = container_number(serial)
        create_container(number, stage="IN_YARD", direction="IMPORT")
        response = post(client, pickup_body(container_number=number))
        assert response.status_code == HTTPStatus.OK, response.json()
        ids.append(response.json()["id"])
    return client, ids


def test_staff_see_who_decided():
    _, (approved_id, rejected_id, pending_id) = pickups(3)
    client_a, user_a = gate_user("Bùi Minh Hải")
    client_b, user_b = gate_user("")
    decide(client_a, approved_id)
    decide(client_b, rejected_id, reason="Sai chứng từ")

    items = {
        item["id"]: item for item in client_for(Role.MANAGER).get(URL).json()["items"]
    }

    assert items[approved_id]["decided_by"] == {"id": user_a.pk, "label": "Bùi Minh Hải"}
    # Chưa có tên thì tên đăng nhập (`display_name`).
    assert items[rejected_id]["decided_by"] == {
        "id": user_b.pk,
        "label": user_b.username,
    }
    assert items[pending_id]["decided_by"] is None
    detail = client_a.get(f"{URL}/{approved_id}").json()
    assert detail["decided_by"] == {"id": user_a.pk, "label": "Bùi Minh Hải"}


def test_customer_never_sees_who_decided():
    customer_client, (approved_id, rejected_id) = pickups(2)
    client, _ = gate_user()
    decide(client, approved_id)
    decide(client, rejected_id, reason="Sai chứng từ")

    listed = customer_client.get(URL).json()["items"]
    detail = customer_client.get(f"{URL}/{approved_id}").json()

    assert {item["status"] for item in listed} == {"APPROVED", "REJECTED"}
    assert all(item["decided_by"] is None for item in listed)
    assert detail["status"] == "APPROVED"
    assert detail["decided_by"] is None


def test_mine_lists_only_what_the_caller_decided():
    _, (a_first, b_only, a_second, pending_id) = pickups(4)
    client_a, user_a = gate_user("GATE A")
    client_b, _ = gate_user("GATE B")
    decide(client_a, a_first)
    decide(client_b, b_only, reason="Sai chứng từ")
    decide(client_a, a_second, reason="Thiếu lệnh giao hàng")

    mine = client_a.get(URL, {"mine": "true"}).json()
    every = client_a.get(URL, {"mine": "false"}).json()

    assert sorted(item["id"] for item in mine["items"]) == sorted([a_first, a_second])
    assert mine["count"] == 2  # noqa: PLR2004
    assert all(item["decided_by"]["id"] == user_a.pk for item in mine["items"])
    assert every["count"] == 4  # noqa: PLR2004
    assert pending_id in [item["id"] for item in every["items"]]
    assert client_for(Role.GATE).get(URL, {"mine": "true"}).json() == {
        "items": [],
        "count": 0,
    }


def test_mine_for_an_actor_without_an_id_is_empty():
    _, (transaction_id,) = pickups(1)
    client, _ = gate_user()
    decide(client, transaction_id)

    page = services.list_transactions(SYSTEM, mine=True, limit=10)

    assert page.items == []
    assert page.count == 0


def test_newest_decision_first_and_undecided_last():
    _, (old, pending_low, new, pending_high) = pickups(4)
    client, _ = gate_user()
    decide(client, old)
    decide(client, new, reason="Sai chứng từ")
    now = timezone.now()
    # Id lớn hơn được quyết trước: thứ tự theo `decided_at`, không theo id hay
    # `created_at`.
    GateTransaction.objects.filter(pk=new).update(decided_at=now)
    GateTransaction.objects.filter(pk=old).update(decided_at=now - timedelta(hours=1))

    body = client.get(URL, {"ordering": "-decided_at"}).json()
    decided = client.get(
        f"{URL}?status=APPROVED&status=REJECTED&ordering=-decided_at",
    ).json()

    assert [item["id"] for item in body["items"]] == [
        new,
        old,
        pending_high,
        pending_low,
    ]
    assert [item["id"] for item in decided["items"]] == [new, old]


def test_same_decision_time_falls_back_to_id_descending():
    _, ids = pickups(3)
    client, _ = gate_user()
    for transaction_id in ids:
        decide(client, transaction_id)
    GateTransaction.objects.update(decided_at=timezone.now())

    body = client.get(URL, {"ordering": "-decided_at"}).json()

    assert [item["id"] for item in body["items"]] == sorted(ids, reverse=True)


def _list_queries(client: Client, query: dict[str, Any]) -> int:
    with CaptureQueriesContext(connection) as queries:
        response = client.get(URL, query)
    assert response.status_code == HTTPStatus.OK
    return len(queries)


def test_deciders_are_read_in_one_batch():
    """Người xử lý đọc qua join của câu trang: số câu SQL không tăng theo số dòng hay số
    người xử lý khác nhau."""
    query = {"status": ["APPROVED", "REJECTED"], "ordering": "-decided_at"}
    _, ids = pickups(5)
    reader, _ = gate_user()
    decide(gate_user("GATE 1")[0], ids[0])
    reader.get(URL, query)  # Nạp phiên lần đầu.
    one_row = _list_queries(reader, query)
    for index, transaction_id in enumerate(ids[1:], start=2):
        decide(gate_user(f"GATE {index}")[0], transaction_id)

    five_rows = _list_queries(reader, query)

    assert five_rows == one_row
    items = reader.get(URL, query).json()["items"]
    assert {item["decided_by"]["label"] for item in items} == {
        f"GATE {index}" for index in range(1, 6)
    }


def test_approve_and_reject_responses_carry_the_calling_gate():
    _, (approved_id, rejected_id) = pickups(2)
    client, user = gate_user("Bùi Minh Hải")
    headers = {"Idempotency-Key": str(uuid4())}

    approved = client.post(f"{URL}/{approved_id}/approve", headers=headers)
    rejected = client.post(
        f"{URL}/{rejected_id}/reject",
        data={"reason": "Sai chứng từ"},
        content_type="application/json",
        headers={"Idempotency-Key": str(uuid4())},
    )

    expected = {"id": user.pk, "label": "Bùi Minh Hải"}
    assert approved.status_code == rejected.status_code == HTTPStatus.OK
    assert approved.json()["decided_by"] == expected
    assert rejected.json()["decided_by"] == expected


def test_customer_mine_is_an_empty_page():
    customer_client, (transaction_id,) = pickups(1)
    decide(gate_user()[0], transaction_id)

    body = customer_client.get(URL, {"mine": "true"}).json()

    assert body == {"items": [], "count": 0}
    assert customer_client.get(URL).json()["count"] == 1


def test_offset_paging_by_decision_time_neither_repeats_nor_skips():
    _, ids = pickups(5)
    client, _ = gate_user()
    for transaction_id in ids:
        decide(client, transaction_id)
    # Cùng `decided_at`: thứ tự giữa các trang chỉ còn `id` quyết định.
    GateTransaction.objects.update(decided_at=timezone.now())
    query = {"ordering": "-decided_at", "limit": 2}

    pages = [
        client.get(URL, {**query, "offset": offset}).json() for offset in (0, 2, 4)
    ]

    seen = [item["id"] for page in pages for item in page["items"]]
    assert seen == sorted(ids, reverse=True)
    assert all(page["count"] == 5 for page in pages)  # noqa: PLR2004
