"""I/O Matrix story 5.10 phần A: lượt xe D6 cho Điều độ/Quản trị và Quản lý.

`GET /api/truck-visits/monitor` (`list_truck_visits_monitor`) và
`GET /api/truck-visits/{code}/monitor` (`get_truck_visit_monitor`): danh sách không có
dữ liệu cá nhân; chi tiết che biển số, ẩn tên tài xế và ảnh với Quản lý; Điều độ/Quản
trị nhận đầy đủ và lần mở không phải poll ghi nhật ký `TRUCK_VISIT_VIEW_FULL`.

Lượt xe tạo bằng API duyệt thật của GATE, ảnh bằng API tải ảnh thật; trạng thái, biển
số, tên tài xế và ảnh đã xác nhận ghi thẳng bằng ORM (như `set_status` của
`test_photos.py`).
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.common.roles import Role
from mis.gate import services
from mis.gate.models import GatePhoto
from mis.gate.models import LaneAttempt
from mis.gate.models import TruckVisit
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_approve_reject import import_pickup
from mis.gate.tests.test_photos import gate_client
from mis.gate.tests.test_photos import set_status
from mis.gate.tests.test_photos import uploaded
from mis.gate.tests.test_photos import visit_code
from mis.gate.tests.test_truck_visits import VISIT_FIELDS
from mis.gate.tests.test_truck_visits import approved_code

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

LIST_URL = "/api/truck-visits/monitor"
PLATE = "51C-123.45"
PLATE_MASKED = "51C-***.45"
DRIVER = "Lê Tấn Dũng"
SEAL = "SL-77"
DETAIL_EXTRA_FIELDS = {
    "closed_at",
    "close_reason",
    "plate_no",
    "plate_masked",
    "driver_name",
    "photos",
    "personal_data_hidden",
    "lane_attempts",
}
ITEM_FIELDS = {
    "code",
    "status",
    "kind",
    "container_number",
    "container_number_display",
    "company_name",
    "lane_in",
    "lane_out",
    "gated_in_at",
    "gated_out_at",
    "waiting",
}
ATTEMPT_FIELDS = {
    "id",
    "kind",
    "status",
    "lane",
    "lane_label",
    "lane_direction",
    "created_at",
    "closed_at",
}
POLL = {"X-MIS-Poll": "1"}


@pytest.fixture(autouse=True)
def _limits(settings):
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 30
    settings.MIS_GATE_PHOTO_MAX_BYTES = 10 * 1024 * 1024
    settings.MIS_GATE_PHOTO_MAX_EDGE_PX = 1600


def detail_url(code: str) -> str:
    return f"/api/truck-visits/{code}/monitor"


def personal_visit(serial: int = 1) -> tuple[str, list[int], int]:
    """Lượt GATED_IN có biển số, tên tài xế, seal nhập, 2 ảnh đã xác nhận và 1 ảnh
    nháp; trả (mã, id ảnh đã xác nhận, id ảnh nháp)."""
    code = visit_code(serial)
    client = gate_client()
    photo_ids = [uploaded(client, code)["id"] for _ in range(3)]
    set_status(code, "GATED_IN")
    GatePhoto.objects.filter(pk__in=photo_ids[:2]).update(confirmed_at=timezone.now())
    TruckVisit.objects.filter(code=code).update(
        plate_no=PLATE,
        driver_name=DRIVER,
        seal_observed=SEAL,
    )
    return code, photo_ids[:2], photo_ids[2]


def open_attempt(code: str, *, lane: str = "IN-1", kind: str = "HELD") -> LaneAttempt:
    return LaneAttempt.objects.create(
        truck_visit=TruckVisit.objects.get(code=code),
        lane=lane,
        kind=kind,
        status="OPEN",
    )


def view_full_entries() -> list[AuditEntry]:
    return list(
        AuditEntry.objects.filter(
            action=services.ACTION_TRUCK_VISIT_VIEW_FULL,
        ).order_by("pk"),
    )


def ok(response) -> dict:
    assert response.status_code == HTTPStatus.OK, response.json()
    return response.json()


# ---------------------------------------------------------------------------
# Chi tiết.
# ---------------------------------------------------------------------------


def test_io_dispatcher_sees_everything_and_one_view_full_entry_is_written():
    code, confirmed, _draft = personal_visit()
    resolved = open_attempt(code, kind="NO_FEASIBLE_SLOT")
    LaneAttempt.objects.filter(pk=resolved.pk).update(
        status="RESOLVED",
        closed_at=timezone.now(),
    )
    waiting = open_attempt(code, lane="OUT-2", kind="PICKUP_NOT_DONE")
    user_client = client_for(Role.DISPATCHER_ADMIN)

    body = ok(user_client.get(detail_url(code)))

    assert set(body) == VISIT_FIELDS | DETAIL_EXTRA_FIELDS
    assert body["code"] == code
    assert body["status"] == "GATED_IN"
    assert body["plate_no"] == PLATE
    assert body["plate_masked"] is False
    assert body["driver_name"] == DRIVER
    assert body["personal_data_hidden"] is False
    # Chỉ ảnh đã xác nhận, cũ nhất trước; không ảnh nháp.
    assert [photo["id"] for photo in body["photos"]] == confirmed
    assert all(
        set(photo) == {"id", "source", "captured_at"} for photo in body["photos"]
    )
    # Mọi lần thử, mới nhất trước.
    assert [attempt["id"] for attempt in body["lane_attempts"]] == [
        waiting.pk,
        resolved.pk,
    ]
    first = body["lane_attempts"][0]
    assert set(first) == ATTEMPT_FIELDS
    assert first["kind"] == "PICKUP_NOT_DONE"
    assert first["status"] == "OPEN"
    assert first["lane"] == "OUT-2"
    assert first["lane_label"] == "Làn OUT 2"
    assert first["lane_direction"] == "OUT"
    assert first["closed_at"] is None
    assert body["lane_attempts"][1]["closed_at"] is not None
    # Cùng dạng với K3 (`get_truck_visit`) ở các trường chung.
    common = ok(user_client.get(f"/api/truck-visits/{code}"))
    assert {key: body[key] for key in VISIT_FIELDS} == common

    [entry] = view_full_entries()
    assert entry.object_type == "TruckVisit"
    assert entry.object_code == code
    assert entry.object_id == TruckVisit.objects.get(code=code).pk
    assert entry.after == {"fields": ["plate_no", "driver_name", "photos"]}
    assert entry.before is None
    text = str(entry.after)
    assert PLATE not in text
    assert DRIVER not in text


def test_io_each_open_writes_one_entry_but_polling_writes_none():
    code, _, _ = personal_visit()
    user_client = client_for(Role.DISPATCHER_ADMIN)

    polled = ok(user_client.get(detail_url(code), headers=POLL))

    assert polled["plate_no"] == PLATE
    assert polled["driver_name"] == DRIVER
    assert len(polled["photos"]) == 2  # noqa: PLR2004
    assert view_full_entries() == []

    ok(user_client.get(detail_url(code)))
    ok(user_client.get(detail_url(code), headers=POLL))
    ok(user_client.get(detail_url(code)))

    assert len(view_full_entries()) == 2  # noqa: PLR2004


def test_io_manager_gets_masked_data_and_no_entry():
    code, _, _ = personal_visit()
    open_attempt(code)

    body = ok(client_for(Role.MANAGER).get(detail_url(code)))

    assert set(body) == VISIT_FIELDS | DETAIL_EXTRA_FIELDS
    assert body["plate_no"] == PLATE_MASKED
    assert body["plate_masked"] is True
    assert body["driver_name"] is None
    assert body["photos"] is None
    assert body["personal_data_hidden"] is True
    assert len(body["lane_attempts"]) == 1
    assert PLATE not in str(body)
    assert DRIVER not in str(body)
    assert view_full_entries() == []
    assert not AuditEntry.objects.filter(object_type="TruckVisit").exists()


def test_visit_without_personal_data_yet_has_nulls():
    """Lượt vừa duyệt: chưa có biển số, tên tài xế, ảnh, lần thử."""
    code = visit_code()

    full = ok(client_for(Role.DISPATCHER_ADMIN).get(detail_url(code)))
    masked = ok(client_for(Role.MANAGER).get(detail_url(code)))

    assert (full["plate_no"], full["plate_masked"], full["driver_name"]) == (
        None,
        False,
        None,
    )
    assert full["photos"] == []
    assert full["lane_attempts"] == []
    assert (masked["plate_no"], masked["plate_masked"]) == (None, False)
    assert masked["personal_data_hidden"] is True
    # Không trả trường cá nhân nào: không ghi nhật ký "xem đầy đủ".
    assert view_full_entries() == []


def test_view_full_entry_lists_only_the_fields_returned():
    """Lượt chỉ có biển số (chưa tên tài xế, chưa ảnh xác nhận; ảnh nháp không tính):
    nhật ký chỉ nêu `plate_no`."""
    code = visit_code()
    uploaded(gate_client(), code)
    TruckVisit.objects.filter(code=code).update(plate_no=PLATE)

    body = ok(client_for(Role.DISPATCHER_ADMIN).get(detail_url(code)))

    assert (body["plate_no"], body["driver_name"], body["photos"]) == (PLATE, None, [])
    [entry] = view_full_entries()
    assert entry.after == {"fields": ["plate_no"]}


def test_io_unknown_code_is_not_found():
    visit_code()  # Có lượt thật: 404 dưới đây không do bảng trống.

    response = client_for(Role.DISPATCHER_ADMIN).get(detail_url("LX-999999"))

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"
    assert view_full_entries() == []


@pytest.mark.parametrize(
    "variant",
    [
        pytest.param(str.lower, id="lowercase"),
        pytest.param(lambda code: f"  {code.lower()} ", id="spaces"),
    ],
)
def test_code_is_trimmed_and_case_insensitive(variant):
    code = visit_code()

    body = ok(client_for(Role.MANAGER).get(detail_url(variant(code))))

    assert body["code"] == code


@pytest.mark.parametrize(
    "role",
    [Role.GATE, Role.CUSTOMER, Role.RTG_OPERATOR],
    ids=str,
)
def test_io_other_roles_are_refused(role: Role):
    code, _, _ = personal_visit()
    user_client = client_for(role)

    responses = [user_client.get(detail_url(code)), user_client.get(LIST_URL)]

    for response in responses:
        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == "PERMISSION_DENIED"
    assert view_full_entries() == []


def test_customer_truck_visit_still_has_no_personal_data():
    """K3 không đổi: `get_truck_visit` không có biển số, tên tài xế."""
    customer, transaction_id = import_pickup(5)
    code = approved_code(transaction_id)
    TruckVisit.objects.filter(code=code).update(plate_no=PLATE, driver_name=DRIVER)

    body = ok(customer.get(f"/api/truck-visits/{code}"))
    refused = customer.get(detail_url(code))

    assert set(body) == VISIT_FIELDS
    assert PLATE not in str(body)
    assert DRIVER not in str(body)
    assert refused.status_code == HTTPStatus.FORBIDDEN


# ---------------------------------------------------------------------------
# Danh sách.
# ---------------------------------------------------------------------------


def list_page(client: Client, query: str = "") -> dict:
    return ok(client.get(f"{LIST_URL}{query}"))


@pytest.mark.parametrize("role", [Role.DISPATCHER_ADMIN, Role.MANAGER], ids=str)
def test_io_list_is_newest_first_with_waiting_and_no_personal_data(role: Role):
    first, _, _ = personal_visit(1)
    second = visit_code(2)
    third, _, _ = personal_visit(3)
    open_attempt(second)
    closed = open_attempt(third, kind="NO_FEASIBLE_SLOT")
    LaneAttempt.objects.filter(pk=closed.pk).update(
        status="DISMISSED",
        closed_at=timezone.now(),
    )

    page = list_page(client_for(role))

    assert page["count"] == 3  # noqa: PLR2004
    assert [item["code"] for item in page["items"]] == [third, second, first]
    assert [item["waiting"] for item in page["items"]] == [False, True, False]
    assert all(set(item) == ITEM_FIELDS for item in page["items"])
    newest = page["items"][0]
    assert newest["status"] == "GATED_IN"
    assert newest["kind"] == "IMPORT_PICKUP"
    assert newest["lane_in"] == {"code": "IN-1", "label": "Làn IN 1"}
    assert newest["lane_out"] is None
    assert newest["gated_in_at"] is not None
    assert newest["gated_out_at"] is None
    assert newest["company_name"]
    assert " " in newest["container_number_display"]
    assert page["items"][1]["lane_in"] is None
    assert PLATE not in str(page)
    assert DRIVER not in str(page)
    assert not AuditEntry.objects.filter(object_type="TruckVisit").exists()


def test_io_list_filters_by_status_and_pages():
    gated, _, _ = personal_visit(1)
    approved = visit_code(2)
    out = visit_code(3)
    set_status(out, "GATED_OUT")
    user_client = client_for(Role.DISPATCHER_ADMIN)

    only_gated = list_page(user_client, "?status=GATED_IN")
    second_page = list_page(user_client, "?limit=1&offset=1")

    assert [item["code"] for item in only_gated["items"]] == [gated]
    assert only_gated["count"] == 1
    assert [item["code"] for item in second_page["items"]] == [approved]
    assert second_page["count"] == 3  # noqa: PLR2004
    gated_out = list_page(user_client, "?status=GATED_OUT")["items"][0]
    assert gated_out["lane_out"] == {"code": "OUT-1", "label": "Làn OUT 1"}
    assert gated_out["gated_out_at"] is not None


@pytest.mark.parametrize(
    "query",
    ["?status=DONE", "?limit=0", "?limit=201", "?offset=-1"],
)
def test_io_bad_query_is_422(query: str):
    response = client_for(Role.DISPATCHER_ADMIN).get(f"{LIST_URL}{query}")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY


def query_count(client: Client, path: str) -> int:
    with CaptureQueriesContext(connection) as queries:
        response = client.get(path)
    assert response.status_code == HTTPStatus.OK
    return len(queries)


def test_list_queries_do_not_grow_with_rows():
    user_client = client_for(Role.DISPATCHER_ADMIN)
    personal_visit(1)
    user_client.get(LIST_URL)  # Làm nóng phiên.
    one = query_count(user_client, LIST_URL)
    for serial in (2, 3, 4):
        code = visit_code(serial)
        open_attempt(code)

    assert len(list_page(user_client)["items"]) == 4  # noqa: PLR2004
    assert query_count(user_client, LIST_URL) == one
