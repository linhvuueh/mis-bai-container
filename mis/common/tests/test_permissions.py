"""I/O Matrix story 1.4: ma trận quyền theo `operation_id` (AD-18, NFR-07).

- Ma trận khớp OpenAPI nội bộ: mỗi operation có đúng một dòng, không có dòng thừa.
- NinjaAPI tạm, gắn cùng `PermissionAuth`, decorator ma trận và handler lỗi như API
  thật: một operation chỉ cho GATE, một operation thiếu dòng, một operation công
  khai; gọi bằng phiên của từng vai trò trong 5 vai trò và khi chưa đăng nhập.
- API thật: gọi mọi operation bằng phiên của cả 5 vai trò, qua chuỗi middleware thật;
  kết quả khớp ma trận.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.test import Client
from ninja import NinjaAPI
from ninja import Schema
from ninja.errors import ConfigError
from ninja.security import SessionAuth
from ninja.testing import TestAsyncClient
from ninja.testing import TestClient

from config.api import api as internal_api
from mis.common.auth import PermissionAuth
from mis.common.auth import register_permission_matrix
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.errors import register_error_handlers
from mis.common.permissions import ALL_ROLES
from mis.common.permissions import PERMISSIONS
from mis.common.permissions import PUBLIC
from mis.common.permissions import allowed
from mis.common.permissions import is_public
from mis.common.permissions import permissions_for
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory

PERMISSION_DENIED_BODY = {
    "code": "PERMISSION_DENIED",
    "message": ERROR_MESSAGES[ErrorCode.PERMISSION_DENIED],
    "fields": {},
}
NOT_AUTHENTICATED_BODY = {
    "code": "NOT_AUTHENTICATED",
    "message": ERROR_MESSAGES[ErrorCode.NOT_AUTHENTICATED],
    "fields": {},
}


def assert_denied(response) -> None:
    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json() == PERMISSION_DENIED_BODY


def assert_not_authenticated(response) -> None:
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == NOT_AUTHENTICATED_BODY


def expected_permissions(role: Role) -> list[str]:
    """Đọc thẳng từ `PERMISSIONS`: dòng không công khai có vai trò này, sắp xếp."""
    return sorted(
        operation_id
        for operation_id, rule in PERMISSIONS.items()
        if rule is not PUBLIC and role in rule
    )


# ---------------------------------------------------------------------------
# Ma trận khớp OpenAPI nội bộ.
# ---------------------------------------------------------------------------


def operation_ids(schema: dict[str, Any]) -> list[str]:
    return [
        operation["operationId"]
        for path_item in schema["paths"].values()
        for operation in path_item.values()
    ]


def check_matrix_matches(schema: dict[str, Any]) -> None:
    """Mỗi operation của schema có đúng một dòng ma trận; không có dòng thừa."""
    ids = operation_ids(schema)
    duplicates = sorted(
        {operation_id for operation_id in ids if ids.count(operation_id) > 1},
    )
    missing = sorted(set(ids) - set(PERMISSIONS))
    extra = sorted(set(PERMISSIONS) - set(ids))
    assert not duplicates, (
        "Nhiều operation dùng chung operation_id (mỗi operation cần một dòng riêng): "
        + ", ".join(duplicates)
    )
    assert not missing, (
        "Operation chưa có dòng trong ma trận quyền; thêm dòng theo PRD §6 vào "
        "mis/common/permissions.py: " + ", ".join(missing)
    )
    assert not extra, (
        "Ma trận quyền còn dòng của operation không có trong API nội bộ; xóa dòng ở "
        "mis/common/permissions.py: " + ", ".join(extra)
    )


def test_every_internal_operation_has_exactly_one_matrix_row():
    check_matrix_matches(internal_api.get_openapi_schema())


def test_check_names_a_row_left_for_a_removed_operation(monkeypatch):
    monkeypatch.setitem(PERMISSIONS, "list_da_xoa", ALL_ROLES)

    with pytest.raises(AssertionError, match="list_da_xoa"):
        check_matrix_matches(internal_api.get_openapi_schema())


def test_current_rows():
    assert dict(PERMISSIONS) == {
        "get_meta": PUBLIC,
        "get_health": PUBLIC,
        "get_me": ALL_ROLES,
        "set_initial_password": ALL_ROLES,
        "get_session": ALL_ROLES,
        "extend_session": ALL_ROLES,
        "list_audit_entries": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
        "list_accounts": frozenset({Role.DISPATCHER_ADMIN}),
        "get_account": frozenset({Role.DISPATCHER_ADMIN}),
        "create_account": frozenset({Role.DISPATCHER_ADMIN}),
        "update_account": frozenset({Role.DISPATCHER_ADMIN}),
        "lock_account": frozenset({Role.DISPATCHER_ADMIN}),
        "unlock_account": frozenset({Role.DISPATCHER_ADMIN}),
        "reset_account_password": frozenset({Role.DISPATCHER_ADMIN}),
        "list_api_keys": frozenset({Role.DISPATCHER_ADMIN}),
        "issue_api_key": frozenset({Role.DISPATCHER_ADMIN}),
        "revoke_api_key": frozenset({Role.DISPATCHER_ADMIN}),
        "list_blocks": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
        "load_default_blocks": frozenset({Role.DISPATCHER_ADMIN}),
        "update_block_layout": frozenset({Role.DISPATCHER_ADMIN}),
        "list_equipment": frozenset(
            {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.RTG_OPERATOR},
        ),
        "get_equipment": frozenset(
            {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.RTG_OPERATOR},
        ),
        "create_equipment": frozenset({Role.DISPATCHER_ADMIN}),
        "update_equipment": frozenset({Role.DISPATCHER_ADMIN}),
        "set_equipment_status": frozenset({Role.DISPATCHER_ADMIN}),
        "assign_rtg_blocks": frozenset({Role.DISPATCHER_ADMIN}),
        "list_vessel_visits": frozenset(
            {Role.CUSTOMER, Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER},
        ),
        "create_vessel_visit": frozenset({Role.DISPATCHER_ADMIN}),
        "update_vessel_visit": frozenset({Role.DISPATCHER_ADMIN}),
        "get_yard_overview": frozenset(
            {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.RTG_OPERATOR},
        ),
        "get_yard_block": frozenset(
            {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.RTG_OPERATOR},
        ),
        "get_yard_bay": frozenset(
            {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.RTG_OPERATOR},
        ),
        "list_containers": frozenset(
            {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE},
        ),
        "get_container": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE}),
        "list_import_kinds": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
        "download_import_template": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
        "start_import": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
        "get_import": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
        "commit_import": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
        "download_import_errors": frozenset({Role.DISPATCHER_ADMIN, Role.GATE}),
        "create_gate_transaction": frozenset({Role.CUSTOMER}),
        "list_gate_transactions": frozenset(
            {Role.CUSTOMER, Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER},
        ),
        "get_gate_transaction": frozenset(
            {Role.CUSTOMER, Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER},
        ),
        "approve_gate_transaction": frozenset({Role.GATE}),
        "reject_gate_transaction": frozenset({Role.GATE}),
        "get_truck_visit": frozenset(
            {Role.CUSTOMER, Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER},
        ),
        "set_customs_status": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
        "resolve_container_alert": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
        "list_shift_assignments": frozenset(
            {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.RTG_OPERATOR},
        ),
        "assign_shift": frozenset({Role.DISPATCHER_ADMIN}),
        "remove_shift_assignment": frozenset({Role.DISPATCHER_ADMIN}),
        "list_transfer_slots": frozenset({Role.DISPATCHER_ADMIN}),
        "check_transfer_slot": frozenset({Role.DISPATCHER_ADMIN}),
        "create_transfer": frozenset({Role.DISPATCHER_ADMIN}),
        "list_work_order_queue": frozenset(
            {Role.DISPATCHER_ADMIN, Role.MANAGER, Role.GATE, Role.RTG_OPERATOR},
        ),
        "list_cabin_orders": frozenset({Role.RTG_OPERATOR}),
        "start_work_order": frozenset({Role.RTG_OPERATOR}),
        "complete_work_order": frozenset({Role.RTG_OPERATOR}),
        "undo_work_order": frozenset({Role.RTG_OPERATOR}),
        "report_incident": frozenset({Role.RTG_OPERATOR}),
        "list_attention": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
        "list_target_slots": frozenset({Role.DISPATCHER_ADMIN}),
        "check_target_slot": frozenset({Role.DISPATCHER_ADMIN}),
        "retarget_work_order": frozenset({Role.DISPATCHER_ADMIN}),
        "reassign_work_order": frozenset({Role.DISPATCHER_ADMIN}),
        "cancel_work_order": frozenset({Role.DISPATCHER_ADMIN}),
        "resume_work_order": frozenset({Role.DISPATCHER_ADMIN}),
        "ack_target_change": frozenset({Role.RTG_OPERATOR}),
        "correct_inventory": frozenset({Role.DISPATCHER_ADMIN}),
        "select_gate_lane": frozenset({Role.GATE}),
        "list_gate_lanes": frozenset({Role.GATE}),
        "upload_gate_photo": frozenset({Role.GATE}),
        "delete_gate_photo": frozenset({Role.GATE}),
        "check_gate_plate": frozenset({Role.GATE}),
        "list_gate_photos": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
        "download_gate_photo": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
        "confirm_gate_in": frozenset({Role.GATE}),
        "get_gate_in_status": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
        "hold_at_lane": frozenset({Role.GATE}),
        "list_waiting_lane_attempts": frozenset({Role.GATE}),
        "dismiss_lane_attempt": frozenset({Role.GATE, Role.DISPATCHER_ADMIN}),
        "list_lane_and_alert_attention": frozenset(
            {Role.DISPATCHER_ADMIN, Role.MANAGER},
        ),
        "get_gate_out_status": frozenset({Role.GATE}),
        "confirm_gate_out": frozenset({Role.GATE}),
        "hold_at_gate_out": frozenset({Role.GATE}),
        "list_truck_visits_monitor": frozenset(
            {Role.DISPATCHER_ADMIN, Role.MANAGER},
        ),
        "get_truck_visit_monitor": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
        "close_truck_visit": frozenset({Role.DISPATCHER_ADMIN}),
        "undo_gate_in": frozenset({Role.GATE}),
        "list_vessel_plans": frozenset({Role.DISPATCHER_ADMIN}),
        "get_vessel_plan": frozenset({Role.DISPATCHER_ADMIN}),
        "list_plan_item_slots": frozenset({Role.DISPATCHER_ADMIN}),
        "check_plan_item_slot": frozenset({Role.DISPATCHER_ADMIN}),
        "retarget_vessel_plan_item": frozenset({Role.DISPATCHER_ADMIN}),
        "recompute_vessel_plan": frozenset({Role.DISPATCHER_ADMIN}),
        "cancel_vessel_plan": frozenset({Role.DISPATCHER_ADMIN}),
        "approve_vessel_plan": frozenset({Role.DISPATCHER_ADMIN}),
        "get_vessel_visit_cancel_impact": frozenset({Role.DISPATCHER_ADMIN}),
        "cancel_vessel_visit": frozenset({Role.DISPATCHER_ADMIN}),
        "get_reports_dashboard": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
        "get_reports_kpi": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
        "list_report_events": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
        "start_report_export": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
        "get_report_export": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
        "download_report_export": frozenset({Role.DISPATCHER_ADMIN, Role.MANAGER}),
        "start_ai_history_export": frozenset({Role.DISPATCHER_ADMIN}),
    }
    assert frozenset(Role) == ALL_ROLES


def test_every_row_is_public_or_a_non_empty_set_of_roles():
    for operation_id, rule in PERMISSIONS.items():
        if rule is PUBLIC:
            continue
        assert isinstance(rule, frozenset), operation_id
        assert rule, operation_id
        assert all(isinstance(role, Role) for role in rule), operation_id


# ---------------------------------------------------------------------------
# Hàm tra ma trận (Python thuần).
# ---------------------------------------------------------------------------


def test_allowed_reads_the_row(monkeypatch):
    monkeypatch.setitem(PERMISSIONS, "chi_cong", frozenset({Role.GATE}))
    monkeypatch.setitem(PERMISSIONS, "cong_khai", PUBLIC)

    assert allowed("chi_cong", Role.GATE)
    # Vai trò đọc từ user là chuỗi chữ HOA.
    assert allowed("chi_cong", "GATE")
    assert not allowed("chi_cong", Role.MANAGER)
    assert not allowed("chi_cong", None)
    assert not allowed("chi_cong", "KHONG_CO")
    # Dòng công khai: mọi vai trò.
    assert allowed("cong_khai", Role.CUSTOMER)
    assert allowed("cong_khai", None)
    assert is_public("cong_khai")
    assert not is_public("chi_cong")


@pytest.mark.parametrize("role", [*Role, None], ids=str)
def test_operation_without_a_row_is_never_allowed(role):
    assert not allowed("khong_co_dong", role)
    assert not is_public("khong_co_dong")


def test_permissions_for_lists_sorted_non_public_rows_of_the_role(monkeypatch):
    monkeypatch.setitem(PERMISSIONS, "a_chi_cong", frozenset({Role.GATE}))
    monkeypatch.setitem(PERMISSIONS, "b_cong_khai", PUBLIC)

    gate = permissions_for(Role.GATE)
    manager = permissions_for("MANAGER")

    assert gate == expected_permissions(Role.GATE)
    assert manager == expected_permissions(Role.MANAGER)
    assert "a_chi_cong" in gate
    assert "a_chi_cong" not in manager
    assert "b_cong_khai" not in gate + manager
    assert permissions_for(None) == []
    assert permissions_for("KHONG_CO") == []


# ---------------------------------------------------------------------------
# NinjaAPI tạm, gắn ma trận giống API thật.
# ---------------------------------------------------------------------------

temp_api = NinjaAPI(urls_namespace="test-common-permissions", auth=PermissionAuth())
register_error_handlers(temp_api)
register_permission_matrix(temp_api)


class NoteIn(Schema):
    note: str


@temp_api.get("/chi-cong", operation_id="test_chi_cong")
def gate_only(request):
    return {"ok": True}


@temp_api.post("/chi-cong/ghi", operation_id="test_chi_cong_ghi")
def gate_only_write(request, payload: NoteIn):
    return {"ok": True}


@temp_api.get("/thieu-dong", operation_id="test_thieu_dong")
def missing_row(request):
    return {"ok": True}


@temp_api.get("/cong-khai", operation_id="test_cong_khai")
def public(request):
    return {"ok": True}


@temp_api.get("/chi-cong/bat-dong-bo", operation_id="test_chi_cong_async")
async def gate_only_async(request):
    return {"ok": True}


temp_client = TestClient(temp_api)
temp_async_client = TestAsyncClient(temp_api)


@pytest.fixture
def temp_rows(monkeypatch) -> None:
    """Dòng ma trận cho operation của API tạm (test_thieu_dong cố ý không có dòng)."""
    monkeypatch.setitem(PERMISSIONS, "test_chi_cong", frozenset({Role.GATE}))
    monkeypatch.setitem(PERMISSIONS, "test_chi_cong_ghi", frozenset({Role.GATE}))
    monkeypatch.setitem(PERMISSIONS, "test_chi_cong_async", frozenset({Role.GATE}))
    monkeypatch.setitem(PERMISSIONS, "test_cong_khai", PUBLIC)


@pytest.mark.django_db
@pytest.mark.usefixtures("temp_rows")
@pytest.mark.parametrize("role", list(Role), ids=str)
def test_only_the_listed_role_passes(role: Role):
    response = temp_client.get("/chi-cong", user=UserFactory.create(role=role))

    if role is Role.GATE:
        assert response.status_code == HTTPStatus.OK
    else:
        assert_denied(response)


@pytest.mark.django_db
@pytest.mark.usefixtures("temp_rows")
@pytest.mark.parametrize("role", list(Role), ids=str)
def test_operation_without_a_row_is_403_for_every_role(role: Role):
    assert_denied(temp_client.get("/thieu-dong", user=UserFactory.create(role=role)))


@pytest.mark.django_db
@pytest.mark.usefixtures("temp_rows")
@pytest.mark.parametrize("role", list(Role), ids=str)
def test_public_operation_passes_for_every_role(role: Role):
    response = temp_client.get("/cong-khai", user=UserFactory.create(role=role))

    assert response.status_code == HTTPStatus.OK


@pytest.mark.usefixtures("temp_rows")
@pytest.mark.parametrize("path", ["/chi-cong", "/thieu-dong"])
def test_anonymous_is_401_not_403(path: str):
    assert_not_authenticated(temp_client.get(path))


@pytest.mark.usefixtures("temp_rows")
def test_anonymous_can_call_a_public_operation():
    assert temp_client.get("/cong-khai").status_code == HTTPStatus.OK


@pytest.mark.django_db
@pytest.mark.usefixtures("temp_rows")
def test_matrix_is_checked_before_the_body_schema():
    """Vai trò không có quyền nhận 403, không phải lỗi 422 của body."""
    manager = temp_client.post(
        "/chi-cong/ghi",
        json={},
        user=UserFactory.create(role=Role.MANAGER),
    )
    gate = temp_client.post(
        "/chi-cong/ghi",
        json={},
        user=UserFactory.create(role=Role.GATE),
    )
    anonymous = temp_client.post("/chi-cong/ghi", json={})

    assert_denied(manager)
    assert gate.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert_not_authenticated(anonymous)


@pytest.mark.django_db
@pytest.mark.usefixtures("temp_rows")
def test_async_operation_is_checked_too():
    get = async_to_sync(temp_async_client.get)
    path = "/chi-cong/bat-dong-bo"

    gate = get(path, user=UserFactory.create(role=Role.GATE))
    manager = get(path, user=UserFactory.create(role=Role.MANAGER))
    anonymous = get(path)

    assert gate.status_code == HTTPStatus.OK
    assert_denied(manager)
    assert_not_authenticated(anonymous)


def test_check_names_a_new_operation_without_a_row():
    """Operation mới thêm vào router mà chưa có dòng: test lệch OpenAPI nêu tên nó."""
    with pytest.raises(AssertionError, match="test_thieu_dong"):
        check_matrix_matches(temp_api.get_openapi_schema(path_prefix=""))


@pytest.mark.django_db
@pytest.mark.usefixtures("temp_rows")
def test_without_the_decorator_every_call_is_denied():
    """Quên `register_permission_matrix`: không biết operation nào nên từ chối hết,
    kể cả operation có dòng công khai."""
    bare_api = NinjaAPI(
        urls_namespace="test-common-permissions-bare",
        auth=PermissionAuth(),
    )
    register_error_handlers(bare_api)

    @bare_api.get("/cong-khai", operation_id="test_cong_khai")
    def bare_public(request):
        return {"ok": True}

    response = TestClient(bare_api).get("/cong-khai", user=UserFactory.create())

    assert_denied(response)


def test_endpoint_overriding_auth_is_a_config_error():
    """Endpoint tự đặt `auth=None` (hay auth khác) là lách ma trận: lỗi lúc sinh URL."""
    api = NinjaAPI(
        urls_namespace="test-common-permissions-auth-none",
        auth=PermissionAuth(),
    )
    register_permission_matrix(api)

    @api.get("/lach", operation_id="test_lach", auth=None)
    def bypass(request):
        return {"ok": True}

    with pytest.raises(ConfigError, match="test_lach"):
        api.get_openapi_schema(path_prefix="")


def test_endpoint_with_its_own_permission_auth_is_a_config_error():
    """`auth=PermissionAuth(csrf=False)` ở endpoint bỏ kiểm CSRF: lỗi cấu hình."""
    api = NinjaAPI(
        urls_namespace="test-common-permissions-no-csrf",
        auth=PermissionAuth(),
    )
    register_permission_matrix(api)

    @api.post(
        "/khong-csrf",
        operation_id="test_khong_csrf",
        auth=PermissionAuth(csrf=False),
    )
    def no_csrf(request):
        return {"ok": True}

    with pytest.raises(ConfigError, match="test_khong_csrf"):
        api.get_openapi_schema(path_prefix="")


def test_api_without_permission_auth_is_a_config_error():
    api = NinjaAPI(urls_namespace="test-common-permissions-session", auth=SessionAuth())
    register_permission_matrix(api)

    @api.get("/phien", operation_id="test_phien")
    def session_only(request):
        return {"ok": True}

    with pytest.raises(ConfigError, match="test_phien"):
        api.get_openapi_schema(path_prefix="")


def test_endpoint_without_operation_id_is_a_config_error():
    """Không dùng id mặc định của Ninja (đường dẫn module + tên hàm) làm khóa quyền."""
    api = NinjaAPI(
        urls_namespace="test-common-permissions-no-id",
        auth=PermissionAuth(),
    )
    register_permission_matrix(api)

    @api.get("/khong-id")
    def without_operation_id(request):
        return {"ok": True}

    with pytest.raises(ConfigError, match="without_operation_id"):
        api.get_openapi_schema(path_prefix="")


def test_public_row_on_a_write_method_is_a_config_error(monkeypatch):
    """Dòng công khai không kiểm CSRF, nên chỉ được cho GET/HEAD/OPTIONS."""
    monkeypatch.setitem(PERMISSIONS, "test_ghi_cong_khai", PUBLIC)
    api = NinjaAPI(
        urls_namespace="test-common-permissions-public-post",
        auth=PermissionAuth(),
    )
    register_permission_matrix(api)

    @api.post("/ghi-cong-khai", operation_id="test_ghi_cong_khai")
    def public_write(request):
        return {"ok": True}

    with pytest.raises(ConfigError, match="test_ghi_cong_khai"):
        api.get_openapi_schema(path_prefix="")


# ---------------------------------------------------------------------------
# API thật, qua chuỗi middleware thật (Client của Django).
# ---------------------------------------------------------------------------

# Cách gọi từng operation của API thật và mã HTTP khi ma trận cho qua. Lệnh ghi gửi body
# sai schema: 422 nghĩa là đã qua ma trận (ma trận kiểm trước schema) mà không ghi gì.
REAL_CALLS: dict[str, tuple[str, str, dict | None, HTTPStatus]] = {
    "get_meta": ("get", "/api/meta", None, HTTPStatus.OK),
    # CSDL test không có heartbeat nào: worker-tasks coi như chết, 503 (chỉ đọc).
    "get_health": ("get", "/api/health", None, HTTPStatus.SERVICE_UNAVAILABLE),
    "get_me": ("get", "/api/me", None, HTTPStatus.OK),
    "set_initial_password": (
        "post",
        "/api/password/initial",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "get_session": ("get", "/api/session", None, HTTPStatus.OK),
    "extend_session": ("post", "/api/session/extend", None, HTTPStatus.OK),
    "list_audit_entries": ("get", "/api/audit-entries", None, HTTPStatus.OK),
    "list_accounts": ("get", "/api/accounts", None, HTTPStatus.OK),
    # Tài khoản không tồn tại: 404 nghĩa là đã qua ma trận.
    "get_account": ("get", "/api/accounts/999999999", None, HTTPStatus.NOT_FOUND),
    "create_account": ("post", "/api/accounts", {}, HTTPStatus.UNPROCESSABLE_ENTITY),
    "update_account": (
        "patch",
        "/api/accounts/999999999",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Không gửi Idempotency-Key: 422 ở header, không ghi gì.
    "lock_account": (
        "post",
        "/api/accounts/999999999/lock",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "unlock_account": (
        "post",
        "/api/accounts/999999999/unlock",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "reset_account_password": (
        "post",
        "/api/accounts/999999999/reset-password",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # API key (story 7.1 phần A). Chưa có key: danh sách rỗng (chỉ đọc).
    "list_api_keys": ("get", "/api/api-keys", None, HTTPStatus.OK),
    # Không gửi Idempotency-Key: 422 ở header, không cấp, không thu hồi gì.
    "issue_api_key": ("post", "/api/api-keys", {}, HTTPStatus.UNPROCESSABLE_ENTITY),
    "revoke_api_key": (
        "post",
        "/api/api-keys/999999999/revoke",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Bãi chưa có block: danh sách rỗng.
    "list_blocks": ("get", "/api/blocks", None, HTTPStatus.OK),
    # Không gửi Idempotency-Key: 422 ở header, không nạp gì.
    "load_default_blocks": (
        "post",
        "/api/blocks/load-defaults",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Thiếu `layout_version`: 422, không sửa gì.
    "update_block_layout": (
        "patch",
        "/api/blocks/F1",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Chưa có thiết bị: danh sách rỗng.
    "list_equipment": ("get", "/api/equipment", None, HTTPStatus.OK),
    # Chưa có thiết bị: 404 (chỉ đọc).
    "get_equipment": ("get", "/api/equipment/RTG-07", None, HTTPStatus.NOT_FOUND),
    # Thiếu mã và loại: 422, không thêm gì.
    "create_equipment": ("post", "/api/equipment", {}, HTTPStatus.UNPROCESSABLE_ENTITY),
    # Thiếu `version`: 422, không sửa gì.
    "update_equipment": (
        "patch",
        "/api/equipment/RTG-07",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Không gửi Idempotency-Key: 422 ở header, không đổi gì.
    "set_equipment_status": (
        "post",
        "/api/equipment/RTG-07/status",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Thiếu `version` và `blocks`: 422, không gán gì.
    "assign_rtg_blocks": (
        "put",
        "/api/equipment/RTG-07/blocks",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Chưa có chuyến: danh sách rỗng.
    "list_vessel_visits": ("get", "/api/vessel-visits", None, HTTPStatus.OK),
    # Thiếu mọi trường: 422, không thêm gì.
    "create_vessel_visit": (
        "post",
        "/api/vessel-visits",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Thiếu `version`: 422, không sửa gì.
    "update_vessel_visit": (
        "patch",
        "/api/vessel-visits/999999999",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Bãi chưa có block: không có gì để đếm, vẫn 200 (chỉ đọc).
    "get_yard_overview": ("get", "/api/yard/overview", None, HTTPStatus.OK),
    # Bãi chưa có block: block F5 không tồn tại, 404 (chỉ đọc).
    "get_yard_block": ("get", "/api/yard/blocks/F5", None, HTTPStatus.NOT_FOUND),
    "get_yard_bay": (
        "get",
        "/api/yard/blocks/F5/bays/31",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    # Chưa có container: danh sách rỗng, 200 (chỉ đọc).
    "list_containers": ("get", "/api/containers", None, HTTPStatus.OK),
    # Số hợp lệ chưa từng vào cảng: 404 (chỉ đọc).
    "get_container": (
        "get",
        "/api/containers/TCXU0759543",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    # Import (story 2.10 phần B). Handler CUSTOMS_STATUS đăng ký ở `gate` (story 3.5):
    # loại Điều độ/Quản trị và GATE cùng dùng được, nên cả hai nhận 200.
    "list_import_kinds": ("get", "/api/imports/kinds", None, HTTPStatus.OK),
    "download_import_template": (
        "get",
        "/api/imports/templates/CUSTOMS_STATUS",
        None,
        HTTPStatus.OK,
    ),
    # Body JSON thay vì multipart: thiếu `kind` và `file`, 422, không xếp việc gì.
    "start_import": ("post", "/api/imports", {}, HTTPStatus.UNPROCESSABLE_ENTITY),
    # Không có lần import: 404 (chỉ đọc).
    "get_import": ("get", "/api/imports/999999999", None, HTTPStatus.NOT_FOUND),
    # Không gửi Idempotency-Key: 422 ở header, không xếp việc gì.
    "commit_import": (
        "post",
        "/api/imports/999999999/commit",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "download_import_errors": (
        "get",
        "/api/imports/999999999/errors",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    # Giao dịch cổng (story 3.1 phần A). Không gửi Idempotency-Key: 422, không ghi gì.
    "create_gate_transaction": (
        "post",
        "/api/gate-transactions",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Chưa có giao dịch: danh sách rỗng, 200 (chỉ đọc).
    "list_gate_transactions": ("get", "/api/gate-transactions", None, HTTPStatus.OK),
    # Không có giao dịch: 404 (chỉ đọc).
    "get_gate_transaction": (
        "get",
        "/api/gate-transactions/999999999",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    # Duyệt, từ chối (story 3.2 phần A). Không gửi Idempotency-Key: 422, không đổi gì.
    "approve_gate_transaction": (
        "post",
        "/api/gate-transactions/999999999/approve",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "reject_gate_transaction": (
        "post",
        "/api/gate-transactions/999999999/reject",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Lượt xe theo mã (story 3.3). Không có lượt: 404 (chỉ đọc).
    "get_truck_visit": (
        "get",
        "/api/truck-visits/LX-999999",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    # Cờ hải quan, gỡ cảnh báo (story 3.4 phần A). Không gửi Idempotency-Key: 422, không
    # đổi gì.
    "set_customs_status": (
        "post",
        "/api/containers/999999999/customs-status",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "resolve_container_alert": (
        "post",
        "/api/containers/999999999/alerts/999999999/resolve",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Phân công ca (story 4.1 phần A). Chưa có phân công: danh sách rỗng (chỉ đọc).
    "list_shift_assignments": ("get", "/api/shift-assignments", None, HTTPStatus.OK),
    # Không gửi Idempotency-Key, thiếu mọi trường: 422, không ghi gì.
    "assign_shift": (
        "post",
        "/api/shift-assignments",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "remove_shift_assignment": (
        "post",
        "/api/shift-assignments/999999999/remove",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Bộ chọn ô của lệnh dời container (story 4.3 phần A). Không có lượt: 404 (chỉ đọc).
    "list_transfer_slots": (
        "get",
        "/api/work-orders/transfer-slots?container_id=999999999&block=F5&bay=31",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    "check_transfer_slot": (
        "get",
        "/api/work-orders/transfer-slots/check?container_id=999999999&slot=F5-31-1-1",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    # Không gửi Idempotency-Key, thiếu mọi trường: 422, không tạo lệnh nào.
    "create_transfer": (
        "post",
        "/api/work-orders/transfers",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Hàng đợi tác nghiệp (story 4.4 phần A). Chưa có lệnh: danh sách rỗng (chỉ đọc).
    "list_work_order_queue": ("get", "/api/work-orders/queue", None, HTTPStatus.OK),
    # Cabin RTG (story 4.5 phần A). Chưa được gán RTG: màn rỗng (chỉ đọc).
    "list_cabin_orders": ("get", "/api/cabin/orders", None, HTTPStatus.OK),
    # Không gửi Idempotency-Key, thiếu mọi trường: 422, không đổi lệnh nào.
    "start_work_order": (
        "post",
        "/api/work-orders/999999999/start",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "complete_work_order": (
        "post",
        "/api/work-orders/999999999/complete",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Hoàn tác (story 4.11 phần A). Không gửi Idempotency-Key: 422, không ghi gì.
    "undo_work_order": (
        "post",
        "/api/work-orders/999999999/undo",
        None,
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Báo sự cố, "Cần xử lý", chọn ô mới (story 4.7 phần A). Không gửi Idempotency-Key,
    # thiếu mọi trường: 422, không đổi lệnh nào.
    "report_incident": (
        "post",
        "/api/work-orders/999999999/incident",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Chưa có lệnh: danh sách rỗng (chỉ đọc).
    "list_attention": ("get", "/api/work-orders/attention", None, HTTPStatus.OK),
    # Không có lệnh: 404 (chỉ đọc).
    "list_target_slots": (
        "get",
        "/api/work-orders/999999999/target-slots?block=F5&bay=31",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    "check_target_slot": (
        "get",
        "/api/work-orders/999999999/target-slots/check?slot=F5-31-1-1",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    "retarget_work_order": (
        "post",
        "/api/work-orders/999999999/retarget",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Chuyển RTG, hủy lệnh, "Đã xem" (story 4.8 phần A). Không gửi Idempotency-Key,
    # thiếu mọi trường: 422, không đổi lệnh nào.
    "reassign_work_order": (
        "post",
        "/api/work-orders/999999999/reassign",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "cancel_work_order": (
        "post",
        "/api/work-orders/999999999/cancel",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # "Tiếp tục lệnh" (retro Epic 6 B4).
    "resume_work_order": (
        "post",
        "/api/work-orders/999999999/resume",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "ack_target_change": (
        "post",
        "/api/work-orders/999999999/ack-target",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Sửa tồn bãi (story 4.9 phần A). Không gửi Idempotency-Key, thiếu mọi trường: 422,
    # không ghi gì.
    "correct_inventory": (
        "post",
        "/api/inventory-corrections",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Danh sách làn cổng (story 5.1 phần A): CSDL test chưa có làn, rỗng, 200 (chỉ đọc).
    "list_gate_lanes": ("get", "/api/gate/lanes", None, HTTPStatus.OK),
    # Chọn làn cổng (story 5.1 phần A). Thiếu `lane_code`: 422, phiên không đổi.
    "select_gate_lane": (
        "post",
        "/api/gate/lane",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Ảnh gate (story 5.3 phần A). Tải lên thiếu file, `source`, Idempotency-Key: 422,
    # không ghi gì. Liệt kê, tải file, xóa với lượt/ảnh không có: 404.
    "upload_gate_photo": (
        "post",
        "/api/gate/truck-visits/LX-999999/photos",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "list_gate_photos": (
        "get",
        "/api/gate/truck-visits/LX-999999/photos",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    "download_gate_photo": (
        "get",
        "/api/gate/photos/999999999/file",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    "delete_gate_photo": (
        "delete",
        "/api/gate/photos/999999999",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    # So biển số trên ảnh: thiếu mọi trường là 422, chỉ đọc.
    "check_gate_plate": (
        "post",
        "/api/gate/truck-visits/LX-999999/plate-check",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Gate-in (story 5.4 phần A). Xác nhận thiếu Idempotency-Key và mọi trường: 422,
    # không ghi gì. Trạng thái của lượt không có: 404 (chỉ đọc).
    "confirm_gate_in": (
        "post",
        "/api/gate/truck-visits/LX-999999/gate-in",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "get_gate_in_status": (
        "get",
        "/api/gate/truck-visits/LX-999999/gate-in",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    # Lỗi ở làn cổng (story 5.5 phần A). "Cho xe chờ", "Bỏ khỏi danh sách" thiếu
    # Idempotency-Key (và mọi trường): 422, không ghi gì. "Xe đang chờ" khi phiên chưa
    # chọn làn: 409 (chỉ đọc). Mục làn và cảnh báo của D1: 200 (chỉ đọc).
    "hold_at_lane": (
        "post",
        "/api/gate/truck-visits/LX-999999/hold",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "list_waiting_lane_attempts": (
        "get",
        "/api/gate/lane-attempts/waiting",
        None,
        HTTPStatus.CONFLICT,
    ),
    "dismiss_lane_attempt": (
        "post",
        "/api/gate/lane-attempts/999999999/dismiss",
        None,
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "list_lane_and_alert_attention": (
        "get",
        "/api/attention/lane-and-alerts",
        None,
        HTTPStatus.OK,
    ),
    # Gate-out (story 5.8 phần A). Dữ liệu G4 của lượt không có: 404 (chỉ đọc). Xác
    # nhận gate-out, "Cho xe chờ" ở làn OUT thiếu Idempotency-Key (và mọi trường): 422,
    # không ghi gì.
    "get_gate_out_status": (
        "get",
        "/api/gate/truck-visits/LX-999999/gate-out",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    "confirm_gate_out": (
        "post",
        "/api/gate/truck-visits/LX-999999/gate-out",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "hold_at_gate_out": (
        "post",
        "/api/gate/truck-visits/LX-999999/gate-out/hold",
        None,
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Lượt xe D6 (story 5.10 phần A). Danh sách: 200 (chỉ đọc). Chi tiết của lượt không
    # có: 404, không ghi nhật ký.
    "list_truck_visits_monitor": (
        "get",
        "/api/truck-visits/monitor",
        None,
        HTTPStatus.OK,
    ),
    "get_truck_visit_monitor": (
        "get",
        "/api/truck-visits/LX-999999/monitor",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    # Đóng lượt xe kẹt (retro Epic 5 A5). Không gửi Idempotency-Key: 422, không đổi gì.
    "close_truck_visit": (
        "post",
        "/api/truck-visits/LX-999999/close",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Hoàn tác gate-in (story 5.11 phần A). Không gửi Idempotency-Key: 422, không
    # đổi gì.
    "undo_gate_in": (
        "post",
        "/api/truck-visits/LX-999999/undo",
        None,
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Kế hoạch tàu D3 (story 6.2 phần A). Danh sách: 200 (chỉ đọc). Chi tiết của mã
    # không có: 404.
    "list_vessel_plans": ("get", "/api/vessel-plans", None, HTTPStatus.OK),
    "get_vessel_plan": (
        "get",
        "/api/vessel-plans/KH-999999",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    # Sửa dòng, tính lại, hủy kế hoạch (story 6.3 phần A). Bộ chọn ô của mã không có:
    # 404 (chỉ đọc). POST không gửi Idempotency-Key: 422, không ghi gì.
    "list_plan_item_slots": (
        "get",
        "/api/vessel-plans/KH-999999/items/999999999/target-slots?block=F5&bay=31",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    "check_plan_item_slot": (
        "get",
        (
            "/api/vessel-plans/KH-999999/items/999999999/target-slots/check"
            "?slot=F5-31-1-1"
        ),
        None,
        HTTPStatus.NOT_FOUND,
    ),
    "retarget_vessel_plan_item": (
        "post",
        "/api/vessel-plans/KH-999999/items/999999999/retarget",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "recompute_vessel_plan": (
        "post",
        "/api/vessel-plans/KH-999999/recompute",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "cancel_vessel_plan": (
        "post",
        "/api/vessel-plans/KH-999999/cancel",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Duyệt kế hoạch (story 6.4 phần A): không gửi Idempotency-Key: 422, không ghi gì.
    "approve_vessel_plan": (
        "post",
        "/api/vessel-plans/KH-999999/approve",
        None,
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Hủy chuyến (story 6.6 phần B): xem trước chuyến không có: 404 (chỉ đọc). POST
    # không gửi Idempotency-Key (và không lý do): 422, không ghi gì.
    "get_vessel_visit_cancel_impact": (
        "get",
        "/api/vessel-visits/999999999/cancel-impact",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    "cancel_vessel_visit": (
        "post",
        "/api/vessel-visits/999999999/cancel",
        {"version": 1},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "get_reports_dashboard": ("get", "/api/reports/dashboard", None, HTTPStatus.OK),
    "get_reports_kpi": (
        "get",
        "/api/reports/kpi?start=2026-11-10T00:00:00Z&end=2026-11-11T00:00:00Z",
        None,
        HTTPStatus.OK,
    ),
    "list_report_events": (
        "get",
        "/api/reports/events?start=2026-11-10T00:00:00Z&end=2026-11-11T00:00:00Z",
        None,
        HTTPStatus.OK,
    ),
    # Xuất báo cáo (story 8.3 phần B): POST không gửi Idempotency-Key: 422, không xếp
    # việc. Việc không có: 404 (chỉ đọc).
    "start_report_export": (
        "post",
        "/api/reports/exports",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    # Xuất CSV cho AI (story 8.5 phần B): như trên, thiếu Idempotency-Key là 422.
    "start_ai_history_export": (
        "post",
        "/api/reports/ai-exports",
        {},
        HTTPStatus.UNPROCESSABLE_ENTITY,
    ),
    "get_report_export": (
        "get",
        "/api/reports/exports/999999999",
        None,
        HTTPStatus.NOT_FOUND,
    ),
    "download_report_export": (
        "get",
        "/api/reports/exports/999999999/file",
        None,
        HTTPStatus.NOT_FOUND,
    ),
}


def call_real(client: Client, operation_id: str):
    method, path, body, _ = REAL_CALLS[operation_id]
    if body is None:
        return getattr(client, method)(path)
    return getattr(client, method)(path, data=body, content_type="application/json")


def test_real_calls_cover_every_matrix_row():
    assert set(REAL_CALLS) == set(PERMISSIONS), (
        "Thêm cách gọi operation mới vào REAL_CALLS để test gọi nó bằng phiên của cả 5 "
        "vai trò (NFR-07)."
    )


@pytest.mark.django_db
@pytest.mark.parametrize("role", list(Role), ids=str)
@pytest.mark.parametrize("operation_id", sorted(REAL_CALLS))
def test_real_api_follows_the_matrix_for_each_role(
    client: Client,
    operation_id: str,
    role: Role,
):
    client.force_login(UserFactory.create(role=role))

    response = call_real(client, operation_id)

    if allowed(operation_id, role):
        assert response.status_code == REAL_CALLS[operation_id][3]
    else:
        assert_denied(response)


@pytest.mark.django_db
@pytest.mark.parametrize("operation_id", sorted(REAL_CALLS))
def test_real_api_anonymous(client: Client, operation_id: str):
    response = call_real(client, operation_id)

    if is_public(operation_id):
        assert response.status_code == REAL_CALLS[operation_id][3]
    else:
        assert_not_authenticated(response)


@pytest.mark.django_db
def test_anonymous_write_without_csrf_is_401_but_logged_in_is_403():
    """Chưa đăng nhập thì 401 trước khi kiểm CSRF; đã đăng nhập, thiếu CSRF thì 403
    `CSRF_FAILED` (không phải PERMISSION_DENIED)."""
    body = {"new_password": "Mat-khau-moi-123", "new_password_confirm": "x"}
    anonymous = Client(enforce_csrf_checks=True)
    logged_in = Client(enforce_csrf_checks=True)
    logged_in.force_login(UserFactory.create(must_change_password=True))

    anonymous_response = anonymous.post(
        "/api/password/initial",
        data=body,
        content_type="application/json",
    )
    logged_in_response = logged_in.post(
        "/api/password/initial",
        data=body,
        content_type="application/json",
    )

    assert_not_authenticated(anonymous_response)
    assert logged_in_response.status_code == HTTPStatus.FORBIDDEN
    assert logged_in_response.json() == {
        "code": "CSRF_FAILED",
        "message": ERROR_MESSAGES[ErrorCode.CSRF_FAILED],
        "fields": {},
    }
