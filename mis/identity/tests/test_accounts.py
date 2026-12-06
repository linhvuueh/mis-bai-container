"""I/O Matrix story 1.7 phần A: API tài khoản (`/api/accounts`).

Mỗi dòng của I/O Matrix có ít nhất một test (đánh dấu bằng tiêu đề mục). Gọi qua
`django.test.Client` (chuỗi middleware thật) bằng phiên của một Điều độ/Quản trị.
Các ca đồng thời chạy thật trên PostgreSQL: `django_db(transaction=True)`, hai luồng
(mỗi luồng một kết nối), chờ nhau bằng `threading.Barrier`, gọi vỏ `@entrypoint`.
"""

from __future__ import annotations

import contextlib
import json
import threading
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import IntegrityError
from django.db import connections
from django.test import Client

from mis.audit.models import AuditEntry
from mis.common.actors import user_actor
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.identity import services
from mis.identity.models import Company
from mis.identity.models import User
from mis.identity.rules import accounts
from mis.identity.rules import passwords
from mis.identity.rules.accounts import AccountChanges
from mis.identity.rules.accounts import CompanyChanges
from mis.identity.rules.accounts import CompanyData
from mis.identity.rules.accounts import NewAccount
from mis.identity.schemas import MAX_OFFSET
from mis.identity.tests.factories import CompanyFactory
from mis.identity.tests.factories import UserFactory

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.django_db

URL = "/api/accounts"
LOGIN_URL = "/api/_allauth/browser/v1/auth/login"
NEW_PASSWORD = "Mat-khau-moi-cua-cong"  # noqa: S105

# Thông điệp do spec quy định (chép nguyên văn).
USERNAME_TAKEN = "Tên đăng nhập đã có. Chọn tên khác."
TAX_CODE_TAKEN = "Mã số thuế đã có ở một doanh nghiệp khác."
ROLE_KIND_CHANGE = "Không đổi được giữa Khách hàng và nhân viên. Tạo tài khoản mới."
LAST_ACTIVE_ADMIN = (
    "Đây là Điều độ/Quản trị cuối cùng còn hoạt động. Không đổi được vai trò."
)

STAFF_BODY = {"username": "minh.cong", "role": "GATE", "name": "Nguyễn Quang Minh"}
COMPANY_BODY = {
    "name": "Công ty Vận tải Minh Long",
    "tax_code": "0101234567",
    "contact_person": "Nguyễn Mai Linh",
    "contact_phone": "0912 345 678",
}
CUSTOMER_BODY = {"username": "minhlong", "role": "CUSTOMER", "company": COMPANY_BODY}


@pytest.fixture
def dispatcher() -> User:
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def admin(dispatcher) -> Client:
    client = Client()
    client.force_login(dispatcher)
    return client


def create(client: Client, body: dict[str, Any]):
    return client.post(URL, data=body, content_type="application/json")


def patch(client: Client, account_id: int, body: dict[str, Any]):
    return client.patch(
        f"{URL}/{account_id}",
        data=body,
        content_type="application/json",
    )


def assert_validation(response, fields: dict[str, list[str]]) -> None:
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.json()
    assert response.json() == {
        "code": "VALIDATION_ERROR",
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": fields,
    }


def assert_conflict(response, code: str, message: str) -> None:
    assert response.status_code == HTTPStatus.CONFLICT, response.json()
    assert response.json() == {"code": code, "message": message, "fields": {}}


def audit_json() -> str:
    return json.dumps(list(AuditEntry.objects.values()), default=str)


# ---------------------------------------------------------------------------
# Danh sách.
# ---------------------------------------------------------------------------


def test_list_returns_items_and_count_sorted_by_username(admin, dispatcher):
    UserFactory.create(username="c.gate", role=Role.GATE)
    UserFactory.create(username="a.manager", role=Role.MANAGER)

    response = admin.get(URL)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["count"] == 3  # noqa: PLR2004
    assert [item["username"] for item in body["items"]] == [
        "a.manager",
        "c.gate",
        "dieu.do",
    ]


def test_list_item_has_the_spec_fields(admin, dispatcher):
    company = CompanyFactory.create(
        name="Minh Long",
        tax_code="0101234567-001",
        contact_person="Nguyễn Mai Linh",
        contact_phone="0912345678",
    )
    customer = UserFactory.create(
        username="minhlong",
        name="Minh Long",
        role=Role.CUSTOMER,
        company=company,
    )

    items = {item["username"]: item for item in admin.get(URL).json()["items"]}

    assert items["minhlong"] == {
        "id": customer.pk,
        "username": "minhlong",
        "name": "Minh Long",
        "role": "CUSTOMER",
        "company": {
            "name": "Minh Long",
            "tax_code": "0101234567-001",
            "contact_person": "Nguyễn Mai Linh",
            "contact_phone": "0912345678",
        },
        "status": "ACTIVE",
        "last_login": None,
        "version": 1,
        "is_last_active_admin": False,
    }
    # Người gọi: Điều độ/Quản trị duy nhất còn hoạt động, đã đăng nhập (force_login).
    me = items["dieu.do"]
    assert me["company"] is None
    assert me["last_login"] is not None
    assert me["is_last_active_admin"] is True


def test_list_status_of_each_account(admin):
    UserFactory.create(username="hoat-dong", role=Role.GATE)
    UserFactory.create(username="cho-doi", role=Role.GATE, must_change_password=True)
    UserFactory.create(
        username="bi-khoa",
        role=Role.GATE,
        must_change_password=True,
        is_active=False,
    )

    items = {item["username"]: item for item in admin.get(URL).json()["items"]}

    assert items["hoat-dong"]["status"] == "ACTIVE"
    assert items["cho-doi"]["status"] == "PENDING_PASSWORD_CHANGE"
    assert items["bi-khoa"]["status"] == "LOCKED"


def test_is_last_active_admin_counts_flagged_admins_but_not_locked_ones(admin):
    UserFactory.create(
        username="khoa",
        role=Role.DISPATCHER_ADMIN,
        is_active=False,
    )

    items = {item["username"]: item for item in admin.get(URL).json()["items"]}
    assert items["dieu.do"]["is_last_active_admin"] is True
    assert items["khoa"]["is_last_active_admin"] is False

    UserFactory.create(
        username="moi",
        role=Role.DISPATCHER_ADMIN,
        must_change_password=True,
    )

    items = {item["username"]: item for item in admin.get(URL).json()["items"]}
    assert items["dieu.do"]["is_last_active_admin"] is False
    assert items["moi"]["is_last_active_admin"] is False


def test_list_pagination_with_limit_and_offset(admin):
    for index in range(5):
        UserFactory.create(username=f"u{index}", role=Role.GATE)

    first = admin.get(URL, {"limit": 2}).json()
    second = admin.get(URL, {"limit": 2, "offset": 2}).json()
    last = admin.get(URL, {"limit": 2, "offset": 6}).json()

    assert [item["username"] for item in first["items"]] == ["dieu.do", "u0"]
    assert [item["username"] for item in second["items"]] == ["u1", "u2"]
    assert last["items"] == []
    assert first["count"] == second["count"] == last["count"] == 6  # noqa: PLR2004


def test_list_default_limit_is_50(admin):
    for index in range(55):
        UserFactory.create(username=f"u{index:02d}", role=Role.GATE)

    body = admin.get(URL).json()

    assert len(body["items"]) == 50  # noqa: PLR2004
    assert body["count"] == 56  # noqa: PLR2004


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": 201}, "limit"),
        ({"offset": -1}, "offset"),
        # Vượt bigint của PostgreSQL: 422, không 500.
        ({"offset": 99999999999999999999}, "offset"),
        ({"offset": MAX_OFFSET + 1}, "offset"),
        ({"limit": "x"}, "limit"),
    ],
)
def test_list_bad_paging_is_422(admin, params, field):
    response = admin.get(URL, params)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert list(response.json()["fields"]) == [field]


def test_list_limit_200_is_allowed(admin):
    assert admin.get(URL, {"limit": 200}).status_code == HTTPStatus.OK


def test_list_largest_offset_is_an_empty_page(admin):
    response = admin.get(URL, {"limit": 200, "offset": MAX_OFFSET})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["items"] == []


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role is not Role.DISPATCHER_ADMIN],
    ids=str,
)
def test_other_roles_are_denied_every_account_operation(role, dispatcher):
    client = Client()
    client.force_login(UserFactory.create(role=role))
    path = f"{URL}/{dispatcher.pk}"

    responses = [
        client.get(URL),
        client.get(path),
        create(client, STAFF_BODY),
        patch(client, dispatcher.pk, {"version": 1, "name": "X"}),
    ]

    for response in responses:
        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == "PERMISSION_DENIED"
    assert not User.objects.filter(username=STAFF_BODY["username"]).exists()
    assert not AuditEntry.objects.exists()


def test_anonymous_is_401(dispatcher):
    response = Client().get(URL)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json()["code"] == "NOT_AUTHENTICATED"


# ---------------------------------------------------------------------------
# Xem một tài khoản.
# ---------------------------------------------------------------------------


def test_get_one_account(admin, dispatcher):
    response = admin.get(f"{URL}/{dispatcher.pk}")

    assert response.status_code == HTTPStatus.OK
    assert response.json()["username"] == "dieu.do"
    assert response.json()["is_last_active_admin"] is True


def test_get_missing_account_is_404(admin):
    response = admin.get(f"{URL}/999999")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"


# ---------------------------------------------------------------------------
# Tạo nhân viên.
# ---------------------------------------------------------------------------


def test_create_staff_returns_201_with_a_temporary_password(admin):
    response = create(admin, STAFF_BODY)

    assert response.status_code == HTTPStatus.CREATED
    body = response.json()
    password = body.pop("temporary_password")
    user = User.objects.get(username="minh.cong")
    assert body == {
        "id": user.pk,
        "username": "minh.cong",
        "name": "Nguyễn Quang Minh",
        "role": "GATE",
        "company": None,
        "status": "PENDING_PASSWORD_CHANGE",
        "last_login": None,
        "version": 1,
        "is_last_active_admin": False,
    }
    assert len(password) == passwords.TEMPORARY_PASSWORD_LENGTH
    assert user.must_change_password is True
    assert user.company is None
    # Chỉ lưu băm.
    assert password not in user.password
    assert user.check_password(password)


def test_new_account_logs_in_with_the_temporary_password(admin):
    password = create(admin, STAFF_BODY).json()["temporary_password"]

    response = Client().post(
        LOGIN_URL,
        data={"username": "minh.cong", "password": password},
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.OK


def test_create_writes_one_user_create_entry_by_the_caller(admin, dispatcher):
    body = create(admin, STAFF_BODY).json()

    entry = AuditEntry.objects.get()
    assert entry.action == "USER_CREATE"
    assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
        "USER",
        dispatcher.pk,
        "dieu.do",
    )
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "User",
        body["id"],
        "minh.cong",
    )
    assert entry.before is None
    assert entry.after == {
        "role": "GATE",
        "must_change_password": True,
        "changed_personal_fields": ["name"],
    }


def test_create_entry_has_no_password_nor_name(admin):
    body = create(admin, STAFF_BODY).json()

    stored = audit_json()
    user = User.objects.get(pk=body["id"])
    for secret in (body["temporary_password"], user.password, "Nguyễn Quang Minh"):
        assert secret not in stored


def test_temporary_password_is_not_in_get(admin):
    body = create(admin, STAFF_BODY).json()

    detail = admin.get(f"{URL}/{body['id']}")
    listing = admin.get(URL)

    assert "temporary_password" not in detail.json()
    assert body["temporary_password"] not in detail.content.decode()
    assert all("temporary_password" not in item for item in listing.json()["items"])
    assert body["temporary_password"] not in listing.content.decode()


def test_create_strips_surrounding_spaces_of_the_name(admin):
    response = create(admin, {**STAFF_BODY, "name": "  Nguyễn Quang Minh  "})

    assert response.json()["name"] == "Nguyễn Quang Minh"


# ---------------------------------------------------------------------------
# Tạo khách hàng.
# ---------------------------------------------------------------------------


def test_create_customer_creates_the_company_and_names_the_account_after_it(admin):
    response = create(admin, CUSTOMER_BODY)

    assert response.status_code == HTTPStatus.CREATED
    body = response.json()
    assert body["name"] == COMPANY_BODY["name"]
    assert body["role"] == "CUSTOMER"
    assert body["company"] == COMPANY_BODY
    user = User.objects.select_related("company").get(username="minhlong")
    assert user.name == COMPANY_BODY["name"]
    assert user.company is not None
    assert user.company.tax_code == "0101234567"
    assert user.must_change_password is True


def test_create_customer_entry_has_company_tax_code_and_personal_field_names(admin):
    create(admin, CUSTOMER_BODY)

    entry = AuditEntry.objects.get()
    assert entry.action == "USER_CREATE"
    assert entry.after == {
        "role": "CUSTOMER",
        "company": "Công ty Vận tải Minh Long",
        "tax_code": "0101234567",
        "must_change_password": True,
        "changed_personal_fields": ["contact_person", "contact_phone"],
    }
    stored = audit_json()
    assert COMPANY_BODY["contact_person"] not in stored
    assert COMPANY_BODY["contact_phone"] not in stored


# ---------------------------------------------------------------------------
# Trùng.
# ---------------------------------------------------------------------------


def test_duplicate_username_is_422_and_nothing_is_created(admin):
    UserFactory.create(username="minhlong", role=Role.GATE)

    response = create(admin, CUSTOMER_BODY)

    assert_validation(response, {"username": [USERNAME_TAKEN]})
    assert not Company.objects.exists()
    assert not AuditEntry.objects.exists()


def test_duplicate_tax_code_is_422_and_nothing_is_created(admin):
    CompanyFactory.create(tax_code="0101234567")

    response = create(admin, CUSTOMER_BODY)

    assert_validation(response, {"company.tax_code": [TAX_CODE_TAKEN]})
    assert not User.objects.filter(username="minhlong").exists()
    assert Company.objects.count() == 1
    assert not AuditEntry.objects.exists()


def test_duplicate_username_ignores_case(admin):
    """allauth tìm tài khoản lúc đăng nhập không phân biệt hoa thường: `quantri` không
    được tạo khi đã có `QuanTri`."""
    UserFactory.create(username="QuanTri", role=Role.DISPATCHER_ADMIN)

    response = create(admin, {**STAFF_BODY, "username": "quantri"})

    assert_validation(response, {"username": [USERNAME_TAKEN]})
    assert not User.objects.filter(username="quantri").exists()


def test_both_duplicates_are_reported_together(admin):
    UserFactory.create(username="minhlong", role=Role.GATE)
    CompanyFactory.create(tax_code="0101234567")

    response = create(admin, CUSTOMER_BODY)

    assert_validation(
        response,
        {"username": [USERNAME_TAKEN], "company.tax_code": [TAX_CODE_TAKEN]},
    )


# ---------------------------------------------------------------------------
# Sai định dạng.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        (
            {**STAFF_BODY, "username": "Minh Cong"},
            {"username": [accounts.USERNAME_INVALID]},
        ),
        (
            {**CUSTOMER_BODY, "company": {**COMPANY_BODY, "tax_code": "01012345"}},
            {"company.tax_code": [accounts.TAX_CODE_INVALID]},
        ),
        (
            {**CUSTOMER_BODY, "company": {**COMPANY_BODY, "contact_phone": "0912-345"}},
            {"company.contact_phone": [accounts.CONTACT_PHONE_INVALID]},
        ),
        (
            {**STAFF_BODY, "company": COMPANY_BODY},
            {"company": [accounts.COMPANY_NOT_ALLOWED]},
        ),
        (
            {"username": "minhlong", "role": "CUSTOMER"},
            {"company": [accounts.COMPANY_REQUIRED]},
        ),
        (
            {"username": "minh.cong", "role": "GATE"},
            {"name": ["Bắt buộc nhập."]},
        ),
        (
            {**STAFF_BODY, "name": "   "},
            {"name": ["Bắt buộc nhập."]},
        ),
        (
            {**CUSTOMER_BODY, "company": {**COMPANY_BODY, "name": " "}},
            {"company.name": ["Bắt buộc nhập."]},
        ),
    ],
    ids=[
        "ten-dang-nhap",
        "ma-so-thue",
        "so-dien-thoai",
        "nhan-vien-kem-doanh-nghiep",
        "khach-hang-thieu-doanh-nghiep",
        "nhan-vien-thieu-ho-ten",
        "ho-ten-chi-khoang-trang",
        "ten-doanh-nghiep-rong",
    ],
)
def test_invalid_data_is_422_by_field_and_nothing_is_created(admin, body, fields):
    users_before = User.objects.count()

    response = create(admin, body)

    assert_validation(response, fields)
    assert User.objects.count() == users_before
    assert not Company.objects.exists()
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"username": "minh.cong", "name": "Minh"}, {"role": ["Bắt buộc nhập."]}),
        (
            {**STAFF_BODY, "role": "ADMIN"},
            {"role": ["Giá trị không nằm trong danh sách cho phép."]},
        ),
        (
            {**CUSTOMER_BODY, "company": {"name": "Minh Long"}},
            {
                "company.tax_code": ["Bắt buộc nhập."],
                "company.contact_person": ["Bắt buộc nhập."],
                "company.contact_phone": ["Bắt buộc nhập."],
            },
        ),
    ],
    ids=["thieu-vai-tro", "vai-tro-la", "doanh-nghiep-thieu-truong"],
)
def test_schema_errors_are_422_by_field(admin, body, fields):
    assert_validation(create(admin, body), fields)


# ---------------------------------------------------------------------------
# Sửa.
# ---------------------------------------------------------------------------


def test_update_staff_name_and_role_bumps_version_and_logs_changed_keys(
    admin,
    dispatcher,
):
    staff = UserFactory.create(username="minh.cong", name="Nguyễn Quang Minh", role=Role.GATE)

    response = patch(
        admin,
        staff.pk,
        {"version": 1, "name": "Nguyễn Bá Hoàng", "role": "RTG_OPERATOR"},
    )

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert (body["name"], body["role"], body["version"]) == (
        "Nguyễn Bá Hoàng",
        "RTG_OPERATOR",
        2,
    )
    staff.refresh_from_db()
    assert (staff.name, staff.role, staff.version) == (
        "Nguyễn Bá Hoàng",
        "RTG_OPERATOR",
        2,
    )
    entry = AuditEntry.objects.get()
    assert entry.action == "USER_UPDATE"
    assert (entry.actor_id, entry.actor_label) == (dispatcher.pk, "dieu.do")
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "User",
        staff.pk,
        "minh.cong",
    )
    assert entry.before == {"role": "GATE"}
    assert entry.after == {"role": "RTG_OPERATOR", "changed_personal_fields": ["name"]}
    assert "Nguyễn Quang Minh" not in audit_json()
    assert "Nguyễn Bá Hoàng" not in audit_json()


def test_update_only_the_name_logs_only_the_field_name(admin):
    staff = UserFactory.create(username="minh.cong", name="Nguyễn Quang Minh", role=Role.GATE)

    patch(admin, staff.pk, {"version": 1, "name": "Nguyễn Bá Hoàng"})

    entry = AuditEntry.objects.get()
    assert entry.before is None
    assert entry.after == {"changed_personal_fields": ["name"]}


def test_update_customer_company_bumps_version_and_renames_the_account(admin):
    customer_id = create(admin, CUSTOMER_BODY).json()["id"]

    response = patch(
        admin,
        customer_id,
        {
            "version": 1,
            "company": {
                "name": "Công ty Minh Long Mới",
                "tax_code": "0101234567-001",
                "contact_phone": "0987 654 321",
            },
        },
    )

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["version"] == 2  # noqa: PLR2004
    assert body["name"] == "Công ty Minh Long Mới"
    assert body["company"] == {
        "name": "Công ty Minh Long Mới",
        "tax_code": "0101234567-001",
        "contact_person": "Nguyễn Mai Linh",
        "contact_phone": "0987 654 321",
    }
    entry = AuditEntry.objects.get(action="USER_UPDATE")
    assert entry.before == {
        "company": "Công ty Vận tải Minh Long",
        "tax_code": "0101234567",
    }
    assert entry.after == {
        "company": "Công ty Minh Long Mới",
        "tax_code": "0101234567-001",
        "changed_personal_fields": ["contact_phone"],
    }
    assert "0987 654 321" not in audit_json()


def test_update_only_company_contact_still_bumps_version(admin):
    customer_id = create(admin, CUSTOMER_BODY).json()["id"]

    response = patch(
        admin,
        customer_id,
        {"version": 1, "company": {"contact_person": "Lê Thế Mạnh"}},
    )

    assert response.json()["version"] == 2  # noqa: PLR2004
    entry = AuditEntry.objects.get(action="USER_UPDATE")
    assert entry.before is None
    assert entry.after == {"changed_personal_fields": ["contact_person"]}
    assert "Lê Thế Mạnh" not in audit_json()


def test_update_to_a_taken_tax_code_is_422(admin):
    CompanyFactory.create(tax_code="0109999999")
    customer_id = create(admin, CUSTOMER_BODY).json()["id"]

    response = patch(
        admin,
        customer_id,
        {"version": 1, "company": {"tax_code": "0109999999"}},
    )

    assert_validation(response, {"company.tax_code": [TAX_CODE_TAKEN]})
    assert User.objects.get(pk=customer_id).version == 1


def test_update_invalid_company_field_is_422(admin):
    customer_id = create(admin, CUSTOMER_BODY).json()["id"]

    response = patch(
        admin,
        customer_id,
        {"version": 1, "company": {"contact_phone": "abc"}},
    )

    assert_validation(
        response,
        {"company.contact_phone": [accounts.CONTACT_PHONE_INVALID]},
    )


def test_update_cannot_change_the_username(admin):
    staff = UserFactory.create(username="minh.cong", name="Minh", role=Role.GATE)

    response = patch(admin, staff.pk, {"version": 1, "username": "khac"})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["username"] == "minh.cong"
    staff.refresh_from_db()
    assert staff.username == "minh.cong"
    assert staff.version == 1


def test_update_staff_with_company_is_422(admin):
    staff = UserFactory.create(username="minh.cong", name="Minh", role=Role.GATE)

    response = patch(admin, staff.pk, {"version": 1, "company": {"name": "X"}})

    assert_validation(response, {"company": [accounts.COMPANY_NOT_ALLOWED]})


def test_update_requires_version(admin):
    staff = UserFactory.create(username="minh.cong", name="Minh", role=Role.GATE)

    response = patch(admin, staff.pk, {"name": "B"})

    assert_validation(response, {"version": ["Bắt buộc nhập."]})


def test_update_missing_account_is_404(admin):
    response = patch(admin, 999999, {"version": 1, "name": "B"})

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"


# ---------------------------------------------------------------------------
# Không đổi gì.
# ---------------------------------------------------------------------------


def test_patch_with_the_same_values_keeps_version_and_logs_nothing(admin):
    staff = UserFactory.create(username="minh.cong", name="Nguyễn Quang Minh", role=Role.GATE)

    response = patch(
        admin,
        staff.pk,
        {"version": 1, "name": " Nguyễn Quang Minh ", "role": "GATE"},
    )

    assert response.status_code == HTTPStatus.OK
    assert response.json()["version"] == 1
    staff.refresh_from_db()
    assert staff.version == 1
    assert not AuditEntry.objects.exists()


def test_patch_customer_with_the_same_values_keeps_version(admin):
    customer_id = create(admin, CUSTOMER_BODY).json()["id"]

    response = patch(
        admin,
        customer_id,
        {
            "version": 1,
            "role": "CUSTOMER",
            "name": COMPANY_BODY["name"],
            "company": COMPANY_BODY,
        },
    )

    assert response.status_code == HTTPStatus.OK
    assert response.json()["version"] == 1
    assert not AuditEntry.objects.filter(action="USER_UPDATE").exists()


def test_patch_with_only_version_changes_nothing(admin):
    staff = UserFactory.create(username="minh.cong", name="Minh", role=Role.GATE)

    response = patch(admin, staff.pk, {"version": 1})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["version"] == 1
    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Sửa trùng lúc (version cũ).
# ---------------------------------------------------------------------------


def test_stale_version_is_409_and_nothing_is_saved(admin):
    staff = UserFactory.create(username="minh.cong", name="Minh", role=Role.GATE)
    first = patch(admin, staff.pk, {"version": 1, "name": "Hoàng"})
    assert first.status_code == HTTPStatus.OK

    response = patch(admin, staff.pk, {"version": 1, "name": "Mạnh"})

    assert_conflict(
        response,
        "STALE_VERSION",
        ERROR_MESSAGES[ErrorCode.STALE_VERSION],
    )
    staff.refresh_from_db()
    assert (staff.name, staff.version) == ("Hoàng", 2)
    assert AuditEntry.objects.count() == 1


# ---------------------------------------------------------------------------
# Đổi loại (Khách hàng <-> nhân viên).
# ---------------------------------------------------------------------------


def test_staff_cannot_become_a_customer(admin):
    staff = UserFactory.create(username="minh.cong", name="Minh", role=Role.GATE)

    response = patch(admin, staff.pk, {"version": 1, "role": "CUSTOMER"})

    assert_validation(response, {"role": [ROLE_KIND_CHANGE]})
    staff.refresh_from_db()
    assert staff.role == Role.GATE


def test_customer_cannot_become_staff(admin):
    customer_id = create(admin, CUSTOMER_BODY).json()["id"]

    response = patch(admin, customer_id, {"version": 1, "role": "MANAGER"})

    assert_validation(response, {"role": [ROLE_KIND_CHANGE]})
    assert User.objects.get(pk=customer_id).role == Role.CUSTOMER


# ---------------------------------------------------------------------------
# Quản trị cuối cùng.
# ---------------------------------------------------------------------------


def test_demoting_the_last_active_admin_is_409(admin, dispatcher):
    response = patch(admin, dispatcher.pk, {"version": 1, "role": "MANAGER"})

    assert_conflict(response, "LAST_ACTIVE_ADMIN", LAST_ACTIVE_ADMIN)
    dispatcher.refresh_from_db()
    assert (dispatcher.role, dispatcher.version) == (Role.DISPATCHER_ADMIN, 1)
    assert not AuditEntry.objects.exists()


def test_a_locked_admin_does_not_count_as_active(admin, dispatcher):
    UserFactory.create(username="khoa", role=Role.DISPATCHER_ADMIN, is_active=False)

    response = patch(admin, dispatcher.pk, {"version": 1, "role": "MANAGER"})

    assert_conflict(response, "LAST_ACTIVE_ADMIN", LAST_ACTIVE_ADMIN)


def test_an_admin_still_changing_password_counts_as_active(admin, dispatcher):
    other = UserFactory.create(
        username="moi",
        role=Role.DISPATCHER_ADMIN,
        must_change_password=True,
    )

    response = patch(admin, dispatcher.pk, {"version": 1, "role": "MANAGER"})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["role"] == "MANAGER"
    assert list(
        User.objects.filter(role=Role.DISPATCHER_ADMIN).values_list("pk", flat=True),
    ) == [other.pk]
    entry = AuditEntry.objects.get()
    assert (entry.before, entry.after) == (
        {"role": "DISPATCHER_ADMIN"},
        {"role": "MANAGER"},
    )


def test_last_admin_can_still_change_their_name(admin, dispatcher):
    response = patch(admin, dispatcher.pk, {"version": 1, "name": "Tên mới"})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["is_last_active_admin"] is True


def test_promoting_to_admin_needs_no_check(admin):
    staff = UserFactory.create(username="minh.cong", name="Minh", role=Role.GATE)

    response = patch(admin, staff.pk, {"version": 1, "role": "DISPATCHER_ADMIN"})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["is_last_active_admin"] is False


# ---------------------------------------------------------------------------
# Đăng nhập lần đầu (và tiêu chí nghiệm thu): tạo tài khoản Cổng, đăng nhập bằng mật
# khẩu tạm, đặt mật khẩu mới -> ACTIVE; nhật ký có USER_CREATE của người tạo.
# ---------------------------------------------------------------------------


def test_new_account_sets_its_password_and_becomes_active(admin, dispatcher):
    created = create(admin, STAFF_BODY).json()
    account = Client()

    login = account.post(
        LOGIN_URL,
        data={"username": "minh.cong", "password": created["temporary_password"]},
        content_type="application/json",
    )
    assert login.status_code == HTTPStatus.OK
    pending = admin.get(f"{URL}/{created['id']}").json()
    assert pending["status"] == "PENDING_PASSWORD_CHANGE"
    assert pending["last_login"] is not None
    # Đăng nhập không làm tăng version.
    assert pending["version"] == 1

    saved = account.post(
        "/api/password/initial",
        data={"new_password": NEW_PASSWORD, "new_password_confirm": NEW_PASSWORD},
        content_type="application/json",
    )
    assert saved.status_code == HTTPStatus.NO_CONTENT

    detail = admin.get(f"{URL}/{created['id']}").json()
    assert detail["status"] == "ACTIVE"
    entries = admin.get(
        "/api/audit-entries",
        {"object_type": "User", "object_id": created["id"]},
    ).json()["items"]
    creates = [entry for entry in entries if entry["action"] == "USER_CREATE"]
    assert len(creates) == 1
    assert (creates[0]["actor_kind"], creates[0]["actor_id"]) == ("USER", dispatcher.pk)
    assert creates[0]["actor_label"] == "dieu.do"


# ---------------------------------------------------------------------------
# Đồng thời: chạy thật trên PostgreSQL, hai luồng, mỗi luồng một kết nối.
# ---------------------------------------------------------------------------


def run_together(*calls: Callable[[], Any]) -> list[Any]:
    """Chạy các lời gọi trong các luồng riêng, bắt đầu cùng lúc (Barrier). Trả kết quả
    hoặc exception của từng lời gọi, theo thứ tự."""
    barrier = threading.Barrier(len(calls))
    results: list[Any] = [None] * len(calls)

    def run(index: int, call: Callable[[], Any]) -> None:
        try:
            barrier.wait(timeout=10)
            results[index] = call()
        except Exception as error:  # noqa: BLE001 (trả về để test kiểm)
            results[index] = error
        finally:
            connections.close_all()

    threads = [
        threading.Thread(target=run, args=(index, call))
        for index, call in enumerate(calls)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads), "Luồng bị treo."
    return results


@pytest.fixture
def meet_after_checks(monkeypatch):
    """Hai yêu cầu tạo cùng đi qua bước kiểm trùng rồi mới ghi: sinh mật khẩu tạm (ngay
    sau bước kiểm trùng) chờ cả hai luồng tới, để yêu cầu ghi sau gặp ràng buộc duy nhất
    của CSDL thay vì bị bước kiểm trùng chặn trước."""
    barrier = threading.Barrier(2)
    original = passwords.generate_temporary_password

    def generate(*, min_length: int) -> str:
        barrier.wait(timeout=10)
        return original(min_length=min_length)

    monkeypatch.setattr(passwords, "generate_temporary_password", generate)


def company(tax_code: str) -> CompanyData:
    return CompanyData(
        name=f"Doanh nghiệp {tax_code}",
        tax_code=tax_code,
        contact_person="Nguyễn Mai Linh",
        contact_phone="0912345678",
    )


def split_outcomes(results: list[Any]) -> tuple[list[Any], list[DomainError]]:
    successes = [r for r in results if not isinstance(r, Exception)]
    errors = [r for r in results if isinstance(r, Exception)]
    assert all(isinstance(e, DomainError) for e in errors), errors
    return successes, errors  # type: ignore[return-value]


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("meet_after_checks")
def test_concurrent_creates_with_the_same_username_one_wins_other_is_422():
    actor = user_actor(UserFactory.create(username="dieu.do"))
    calls = [
        lambda tax=tax: services.create_account(
            actor,
            NewAccount(username="trung", role=Role.CUSTOMER, company=company(tax)),
        )
        for tax in ("0101111111", "0102222222")
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert len(errors) == 1
    assert errors[0].code == ErrorCode.VALIDATION_ERROR
    assert errors[0].fields == {"username": [USERNAME_TAKEN]}
    # 422 đến từ ràng buộc duy nhất của CSDL, không từ bước kiểm trùng.
    assert isinstance(errors[0].__cause__, IntegrityError)
    assert User.objects.filter(username="trung").count() == 1
    # Doanh nghiệp của yêu cầu thua đã rollback cùng nó.
    assert Company.objects.count() == 1
    assert AuditEntry.objects.filter(action="USER_CREATE").count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("meet_after_checks")
def test_concurrent_creates_with_the_same_tax_code_one_wins_other_is_422():
    actor = user_actor(UserFactory.create(username="dieu.do"))
    calls = [
        lambda username=username: services.create_account(
            actor,
            NewAccount(
                username=username,
                role=Role.CUSTOMER,
                company=company("0103333333"),
            ),
        )
        for username in ("khach.mot", "khach.hai")
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert len(errors) == 1
    assert errors[0].fields == {"company.tax_code": [TAX_CODE_TAKEN]}
    assert isinstance(errors[0].__cause__, IntegrityError)
    assert Company.objects.filter(tax_code="0103333333").count() == 1
    assert User.objects.filter(role=Role.CUSTOMER).count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_demotion_of_the_last_two_admins_only_one_succeeds(monkeypatch):
    """Hai Điều độ/Quản trị cuối cùng hạ vai trò của nhau cùng lúc. Cả hai đã khóa dòng
    của mình và đứng trước khóa `(ADMIN_SET, 0)` rồi mới đi tiếp (Barrier), nên nếu
    không có khóa advisory thì cả hai cùng đếm thấy còn một quản trị và cùng qua."""
    first = UserFactory.create(username="quan.tri.1", role=Role.DISPATCHER_ADMIN)
    second = UserFactory.create(username="quan.tri.2", role=Role.DISPATCHER_ADMIN)
    barrier = threading.Barrier(2)
    real_lock = services.advisory_xact_lock

    def lock_after_both_arrive(namespace, key) -> None:
        barrier.wait(timeout=10)
        real_lock(namespace, key)

    monkeypatch.setattr(services, "advisory_xact_lock", lock_after_both_arrive)

    def demote(actor_user: User, target: User) -> Callable[[], Any]:
        return lambda: services.update_account(
            user_actor(actor_user),
            target.pk,
            AccountChanges(version=1, role=Role.MANAGER),
        )

    successes, errors = split_outcomes(
        run_together(demote(second, first), demote(first, second)),
    )

    assert len(successes) == 1
    assert len(errors) == 1
    assert errors[0].code == ErrorCode.LAST_ACTIVE_ADMIN
    assert errors[0].message == LAST_ACTIVE_ADMIN
    assert User.objects.filter(role=Role.DISPATCHER_ADMIN, is_active=True).count() == 1
    assert AuditEntry.objects.filter(action="USER_UPDATE").count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_updates_of_one_account_with_the_same_version_one_is_stale(
    monkeypatch,
):
    """Hai lần sửa cùng một tài khoản, cùng `version=1`. Bước ngay sau kiểm `version`
    chờ luồng kia (Barrier, timeout ngắn). Có khóa dòng (`select_for_update`) thì luồng
    sau còn chờ khóa, không tới được Barrier; Barrier hết giờ, luồng đầu ghi và commit,
    luồng sau thấy `version` 2 và nhận STALE_VERSION. Bỏ khóa dòng thì cả hai cùng đọc
    `version` 1, cùng qua Barrier, cùng ghi: test fail."""
    actor = user_actor(UserFactory.create(username="dieu.do"))
    staff = UserFactory.create(username="minh.cong", name="Minh", role=Role.GATE)
    barrier = threading.Barrier(2)
    original = accounts.normalize_changes

    def normalize_after_both_read(changes: AccountChanges) -> AccountChanges:
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait(timeout=2)
        return original(changes)

    monkeypatch.setattr(accounts, "normalize_changes", normalize_after_both_read)
    calls = [
        lambda name=name: services.update_account(
            actor,
            staff.pk,
            AccountChanges(version=1, name=name),
        )
        for name in ("Hoàng", "Mạnh")
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert len(errors) == 1
    assert errors[0].code == ErrorCode.STALE_VERSION
    staff.refresh_from_db()
    assert staff.version == 2  # noqa: PLR2004
    assert staff.name == successes[0].name
    assert AuditEntry.objects.filter(action="USER_UPDATE").count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_updates_to_the_same_new_tax_code_one_wins_other_is_422(
    monkeypatch,
):
    """Hai Khách hàng cùng đổi sang một mã số thuế mới. Cả hai đi qua bước kiểm trùng
    rồi mới ghi (Barrier), nên yêu cầu ghi sau gặp ràng buộc duy nhất của CSDL."""
    actor = user_actor(UserFactory.create(username="dieu.do"))
    customers = [
        UserFactory.create(username=username, role=Role.CUSTOMER)
        for username in ("khach.mot", "khach.hai")
    ]
    barrier = threading.Barrier(2)
    original = accounts.apply_changes

    def apply_after_both_checked(
        current: accounts.AccountSnapshot,
        changes: AccountChanges,
    ) -> accounts.AccountSnapshot:
        barrier.wait(timeout=10)
        return original(current, changes)

    monkeypatch.setattr(accounts, "apply_changes", apply_after_both_checked)
    calls = [
        lambda customer=customer: services.update_account(
            actor,
            customer.pk,
            AccountChanges(version=1, company=CompanyChanges(tax_code="0104444444")),
        )
        for customer in customers
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert len(errors) == 1
    assert errors[0].fields == {"company.tax_code": [TAX_CODE_TAKEN]}
    assert isinstance(errors[0].__cause__, IntegrityError)
    assert Company.objects.filter(tax_code="0104444444").count() == 1
    assert sorted(
        User.objects.filter(role=Role.CUSTOMER).values_list("version", flat=True),
    ) == [1, 2]
    assert AuditEntry.objects.filter(action="USER_UPDATE").count() == 1
