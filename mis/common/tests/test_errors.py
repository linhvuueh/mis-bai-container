"""Lỗi chung của API Ninja: `{code, message, fields}` cho 401, DomainError, lỗi schema
và HttpError.

Test dựng một NinjaAPI tạm với route giả (cần đăng nhập, ném DomainError, nhận body
schema) và gắn cùng handler qua `register_error_handlers`, để không phụ thuộc endpoint
thật. Enum mã lỗi được so với bảng "Danh mục `code`" của spine.
"""

from __future__ import annotations

import json
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.test import Client
from django.test import RequestFactory
from ninja import NinjaAPI
from ninja import Schema
from ninja.errors import AuthenticationError
from ninja.errors import HttpError
from ninja.errors import ValidationError
from ninja.security import SessionAuth
from ninja.testing import TestClient

from config.api import api as internal_api
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ERROR_STATUS
from mis.common.errors import NINJA_CSRF_FAILED
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.errors import error_body
from mis.common.errors import register_error_handlers
from mis.common.errors import validation_fields
from mis.identity.tests.factories import UserFactory

if TYPE_CHECKING:
    from mis.identity.models import User

NOT_AUTHENTICATED_BODY = {
    "code": "NOT_AUTHENTICATED",
    "message": "Bạn chưa đăng nhập. Đăng nhập để tiếp tục.",
    "fields": {},
}

temp_api = NinjaAPI(urls_namespace="test-common-errors", auth=SessionAuth())
register_error_handlers(temp_api)


@temp_api.get("/can-dang-nhap")
def needs_login(request):
    return {"ok": True}


client = TestClient(temp_api)


def test_anonymous_request_gets_common_401_body():
    response = client.get("/can-dang-nhap")

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == NOT_AUTHENTICATED_BODY


@pytest.mark.django_db
def test_authenticated_request_passes(user: User):
    response = client.get("/can-dang-nhap", user=user)

    assert response.status_code == HTTPStatus.OK


def test_internal_api_registers_the_handler():
    handler = internal_api._lookup_exception_handler(AuthenticationError())  # noqa: SLF001
    assert handler is not None

    response = handler(RequestFactory().get("/api/x"), AuthenticationError())

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response["Content-Type"].startswith("application/json")
    assert json.loads(response.content) == NOT_AUTHENTICATED_BODY


def test_error_body_shape():
    assert error_body(ErrorCode.NOT_AUTHENTICATED) == NOT_AUTHENTICATED_BODY
    assert error_body(
        ErrorCode.NOT_AUTHENTICATED,
        message="Khác",
        fields={"username": ["Bắt buộc."]},
    ) == {
        "code": "NOT_AUTHENTICATED",
        "message": "Khác",
        "fields": {"username": ["Bắt buộc."]},
    }


# Bảng "Danh mục `code`" trong spine (quy ước nhất quán), đúng thứ tự.
SPINE_CODES = [
    "NOT_AUTHENTICATED",
    "SESSION_EXPIRED",
    "PASSWORD_CHANGE_REQUIRED",
    "PERMISSION_DENIED",
    "NOT_FOUND",
    "VALIDATION_ERROR",
    "REASON_REQUIRED",
    "HC_VIOLATION",
    "SLOT_TAKEN",
    "INVALID_TRANSITION",
    "STALE_VERSION",
    "TARGET_CHANGED",
    "CONTAINER_HELD",
    "VISIT_CONFLICT",
    "NO_FEASIBLE_SLOT",
    "JOB_EXPIRED",
    "JOB_TOKEN_INVALID",
    "JOB_PAYLOAD_MISMATCH",
    "UNDO_NOT_ALLOWED",
    "BLOCKS_BUSY",
    "CONFLICT_RETRY",
    "IDEMPOTENCY_MISMATCH",
    "RATE_LIMITED",
    "ACCOUNT_LOCKED",
]
# Mã thêm sau spine, đứng sau các mã của spine (chú thích cuối enum `ErrorCode`).
ADDED_AFTER_SPINE = [
    "CSRF_FAILED",  # story 1.4 phần B
    "LAST_ACTIVE_ADMIN",  # story 1.7 phần A
    "TASK_LEASE_EXPIRED",  # story 2.10 phần A
    "TASK_HANDLER_FAILED",  # story 2.10 phần A
    "TASK_KIND_UNKNOWN",  # story 2.10 phần A
    "IMPORT_TEMPLATE_MISMATCH",  # story 2.10 phần B
    "IMPORT_TOO_LARGE",  # story 2.10 phần B
    "IMPORT_NOT_READY",  # story 2.10 phần B
    "IMPORT_NO_VALID_ROWS",  # story 2.10 phần B
    "IMPORT_ABORTED",  # story 2.10 phần B
    "TRANSACTION_OPEN",  # story 3.1 phần A
    "SHIFT_TAKEN",  # story 4.1 phần A
    "CONTAINER_HAS_ORDER",  # story 4.2 phần A
    "CONTAINER_BURIED",  # story 4.3 phần A
    "ORDER_BLOCKED",  # story 4.3 phần A
    "ORDER_WAITING",  # story 4.5 phần A
    "TARGET_NOT_ACKED",  # story 4.8 phần A
    "TRUCK_VISIT_NOT_OPEN",  # story 5.3 phần A
    "PHOTO_CONFIRMED",  # story 5.3 phần A
    "INVALID_IMAGE",  # story 5.3 phần A
    "PHOTO_TOO_LARGE",  # story 5.3 phần A
    "GATE_IN_MISMATCH",  # story 5.4 phần A
    "PHOTO_REQUIRED",  # story 5.4 phần A
    "GATE_LANE_REQUIRED",  # story 5.4 phần A
    "GATE_IN_NOT_STARTED",  # story 5.4 phần A
    "NO_MISMATCH",  # story 5.5 phần A
    "LANE_ATTEMPT_CLOSED",  # story 5.5 phần A
    "GATE_OUT_MISMATCH",  # story 5.8 phần A
    "PICKUP_NOT_DONE",  # story 5.8 phần A
    "PLATE_NOT_VERIFIED",  # AI đọc biển số trên ảnh cổng
    "REPORT_NO_DATA",  # story 8.3 phần B
]
# Spine, dòng "Dạng lỗi": chỉ dùng các mã HTTP này. Thêm 400 (story 5.3 phần A, theo
# spec): file tải lên không phải ảnh đọc được hoặc quá dung lượng (INVALID_IMAGE,
# PHOTO_TOO_LARGE).
ALLOWED_STATUSES = {400, 401, 403, 404, 409, 422, 429}


def test_error_code_enum_is_exactly_the_spine_catalogue():
    assert [code.value for code in ErrorCode] == SPINE_CODES + ADDED_AFTER_SPINE
    assert len(SPINE_CODES) == 24  # noqa: PLR2004
    assert len(ErrorCode) == 55  # noqa: PLR2004


@pytest.mark.parametrize("code", list(ErrorCode), ids=str)
def test_every_code_has_a_vietnamese_message_and_an_allowed_status(code: ErrorCode):
    message = ERROR_MESSAGES[code]
    assert message.strip()
    assert message.endswith(".")
    assert ERROR_STATUS[code] in ALLOWED_STATUSES


def test_status_of_codes_this_story_uses():
    assert ERROR_STATUS[ErrorCode.NOT_AUTHENTICATED] == HTTPStatus.UNAUTHORIZED
    assert ERROR_STATUS[ErrorCode.PASSWORD_CHANGE_REQUIRED] == HTTPStatus.FORBIDDEN
    assert ERROR_STATUS[ErrorCode.PERMISSION_DENIED] == HTTPStatus.FORBIDDEN
    assert ERROR_STATUS[ErrorCode.CSRF_FAILED] == HTTPStatus.FORBIDDEN
    assert ERROR_STATUS[ErrorCode.VALIDATION_ERROR] == HTTPStatus.UNPROCESSABLE_ENTITY
    assert ERROR_STATUS[ErrorCode.STALE_VERSION] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.LAST_ACTIVE_ADMIN] == HTTPStatus.CONFLICT
    assert (
        ERROR_STATUS[ErrorCode.IMPORT_TEMPLATE_MISMATCH]
        == HTTPStatus.UNPROCESSABLE_ENTITY
    )
    assert ERROR_STATUS[ErrorCode.IMPORT_TOO_LARGE] == HTTPStatus.UNPROCESSABLE_ENTITY
    assert ERROR_STATUS[ErrorCode.IMPORT_NOT_READY] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.IMPORT_NO_VALID_ROWS] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.IMPORT_ABORTED] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.TRANSACTION_OPEN] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.SHIFT_TAKEN] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.CONTAINER_HAS_ORDER] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.CONTAINER_BURIED] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.ORDER_BLOCKED] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.ORDER_WAITING] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.TARGET_NOT_ACKED] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.TRUCK_VISIT_NOT_OPEN] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.PHOTO_CONFIRMED] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.INVALID_IMAGE] == HTTPStatus.BAD_REQUEST
    assert ERROR_STATUS[ErrorCode.PHOTO_TOO_LARGE] == HTTPStatus.BAD_REQUEST
    assert ERROR_STATUS[ErrorCode.GATE_IN_MISMATCH] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.PHOTO_REQUIRED] == HTTPStatus.UNPROCESSABLE_ENTITY
    assert ERROR_STATUS[ErrorCode.GATE_LANE_REQUIRED] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.GATE_IN_NOT_STARTED] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.NO_MISMATCH] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.LANE_ATTEMPT_CLOSED] == HTTPStatus.CONFLICT
    assert ERROR_STATUS[ErrorCode.PLATE_NOT_VERIFIED] == HTTPStatus.CONFLICT


class EchoIn(Schema):
    name: str
    count: int


@temp_api.post("/tu-choi")
def refuse(request, payload: EchoIn):
    if payload.name == "trung":
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={"name": ["Tên đã có."]},
        )
    if payload.name == "khoa":
        raise DomainError(ErrorCode.SLOT_TAKEN, message="Ô F5-31-2-1 vừa được gán.")
    if payload.name == "hc":
        raise DomainError(
            ErrorCode.HC_VIOLATION,
            message="Không đặt được container.",
            hc_violations=HC_VIOLATIONS,
        )
    raise DomainError(ErrorCode.PERMISSION_DENIED)


HC_VIOLATIONS = [
    {"code": "HC-2", "message": "Vi phạm HC-2: ô dưới F7-1-1-1 đang trống."},
    {"code": "HC-4", "message": "Vi phạm HC-4: block F7 là khu nhập."},
]


def test_error_body_has_hc_violations_only_when_there_are_some():
    assert "hc_violations" not in error_body(ErrorCode.HC_VIOLATION)
    assert "hc_violations" not in error_body(ErrorCode.HC_VIOLATION, hc_violations=[])
    assert "hc_violations" not in DomainError(ErrorCode.SLOT_TAKEN).body()
    assert DomainError(ErrorCode.SLOT_TAKEN).hc_violations == []
    assert error_body(ErrorCode.HC_VIOLATION, hc_violations=HC_VIOLATIONS) == {
        "code": "HC_VIOLATION",
        "message": ERROR_MESSAGES[ErrorCode.HC_VIOLATION],
        "fields": {},
        "hc_violations": HC_VIOLATIONS,
    }


@pytest.mark.django_db
def test_domain_error_returns_hc_violations_in_order(user: User):
    response = client.post("/tu-choi", json={"name": "hc", "count": 1}, user=user)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "HC_VIOLATION",
        "message": "Không đặt được container.",
        "fields": {},
        "hc_violations": HC_VIOLATIONS,
    }


@pytest.mark.django_db
def test_domain_error_returns_common_body_with_default_message_and_status(user: User):
    response = client.post("/tu-choi", json={"name": "a", "count": 1}, user=user)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json() == {
        "code": "PERMISSION_DENIED",
        "message": ERROR_MESSAGES[ErrorCode.PERMISSION_DENIED],
        "fields": {},
    }


@pytest.mark.django_db
def test_domain_error_keeps_custom_message_and_fields(user: User):
    conflict = client.post("/tu-choi", json={"name": "khoa", "count": 1}, user=user)
    invalid = client.post("/tu-choi", json={"name": "trung", "count": 1}, user=user)

    assert conflict.status_code == HTTPStatus.CONFLICT
    assert conflict.json() == {
        "code": "SLOT_TAKEN",
        "message": "Ô F5-31-2-1 vừa được gán.",
        "fields": {},
    }
    assert invalid.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert invalid.json() == {
        "code": "VALIDATION_ERROR",
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": {"name": ["Tên đã có."]},
    }


@pytest.mark.django_db
def test_ninja_schema_error_is_422_validation_error_by_field_name(user: User):
    response = client.post("/tu-choi", json={"count": "nhieu"}, user=user)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        "code": "VALIDATION_ERROR",
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": {
            "name": ["Bắt buộc nhập."],
            "count": ["Phải là số nguyên."],
        },
    }


def test_validation_fields_names_and_fallback():
    errors = [
        # Tham số query đơn: (nguồn, tên).
        {"type": "int_parsing", "loc": ("query", "limit"), "msg": "x"},
        # Trường lồng trong body schema.
        {"type": "missing", "loc": ("body", "payload", "items", 0, "name"), "msg": "x"},
        {
            "type": "string_too_short",
            "loc": ("body", "payload", "code"),
            "ctx": {"min_length": 3},
        },
        # Loại lạ dùng câu chung; câu trùng chỉ giữ một.
        {"type": "la", "loc": ("body", "payload", "code"), "msg": "x"},
        {"type": "khac", "loc": ("body", "payload", "code"), "msg": "x"},
        # Lỗi không có loc (vd. phân trang của Ninja) không gắn vào trường nào.
        {"cursor": "Invalid Cursor"},
    ]

    assert validation_fields(errors) == {
        "limit": ["Phải là số nguyên."],
        "items.0.name": ["Bắt buộc nhập."],
        "code": ["Cần ít nhất 3 ký tự.", "Giá trị không hợp lệ."],
    }


def test_internal_api_registers_domain_and_validation_handlers():
    assert internal_api._lookup_exception_handler(  # noqa: SLF001
        DomainError(ErrorCode.NOT_FOUND),
    )
    assert internal_api._lookup_exception_handler(ValidationError([]))  # noqa: SLF001


@temp_api.get("/http-error/{status}", auth=None)
def raise_http_error(request, status: int):
    raise HttpError(status, "Lỗi của Ninja")


@pytest.mark.parametrize(
    ("status", "code", "expected_status"),
    [
        (401, "NOT_AUTHENTICATED", 401),
        (403, "PERMISSION_DENIED", 403),
        (404, "NOT_FOUND", 404),
        (429, "RATE_LIMITED", 429),
        # 4xx khác, gồm 400 (body không đọc được), là sai đầu vào.
        (400, "VALIDATION_ERROR", 422),
        (405, "VALIDATION_ERROR", 422),
    ],
)
def test_ninja_http_error_returns_common_body(status, code, expected_status):
    response = client.get(f"/http-error/{status}")

    assert response.status_code == expected_status
    assert response.json() == {
        "code": code,
        "message": ERROR_MESSAGES[ErrorCode(code)],
        "fields": {},
    }


def test_ninja_csrf_http_error_is_csrf_failed_not_permission_denied():
    """HttpError CSRF của Ninja có mã riêng; 403 khác vẫn là PERMISSION_DENIED."""
    error = HttpError(403, NINJA_CSRF_FAILED)
    handler = internal_api._lookup_exception_handler(error)  # noqa: SLF001
    assert handler is not None

    response = handler(RequestFactory().post("/api/x"), error)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert json.loads(response.content) == {
        "code": "CSRF_FAILED",
        "message": "Phiên không hợp lệ. Tải lại trang rồi thử lại.",
        "fields": {},
    }


@pytest.mark.django_db
def test_csrf_failure_on_a_real_endpoint_returns_common_403():
    browser = Client(enforce_csrf_checks=True)
    browser.force_login(UserFactory.create(must_change_password=True))

    response = browser.post(
        "/api/password/initial",
        data={"new_password": "Mat-khau-moi-123", "new_password_confirm": "x"},
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json() == {
        "code": "CSRF_FAILED",
        "message": ERROR_MESSAGES[ErrorCode.CSRF_FAILED],
        "fields": {},
    }


@pytest.mark.django_db
def test_unparseable_body_on_a_real_endpoint_is_422_validation_error():
    browser = Client()
    browser.force_login(UserFactory.create(must_change_password=True))

    response = browser.post(
        "/api/password/initial",
        data="{khong-phai-json",
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"
