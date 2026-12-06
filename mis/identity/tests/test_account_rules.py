"""Luật thuần của tài khoản (story 1.7): định dạng, trạng thái, quản trị cuối cùng,
giá trị nhật ký, mật khẩu tạm. Không cần CSDL."""

from __future__ import annotations

import pytest

from mis.audit.rules.entries import forbidden_paths
from mis.common.roles import Role
from mis.identity.rules import accounts
from mis.identity.rules import passwords
from mis.identity.rules.accounts import AccountChanges
from mis.identity.rules.accounts import AccountSnapshot
from mis.identity.rules.accounts import AccountStatus
from mis.identity.rules.accounts import CompanyChanges
from mis.identity.rules.accounts import CompanyData
from mis.identity.rules.accounts import NewAccount

COMPANY = CompanyData(
    name="Công ty Vận tải Minh Long",
    tax_code="0101234567",
    contact_person="Nguyễn Mai Linh",
    contact_phone="0912 345 678",
)
STAFF = AccountSnapshot(name="Nguyễn Quang Minh", role=Role.GATE, company=None)
CUSTOMER = AccountSnapshot(name=COMPANY.name, role=Role.CUSTOMER, company=COMPANY)


# ---------------------------------------------------------------------------
# Tên đăng nhập, mã số thuế, số điện thoại.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "username",
    ["abc", "an.nguyen", "cong_1", "rtg-02", "a" * 30, "milo.quanly"],
)
def test_valid_usernames(username):
    assert accounts.check_username(username) == []


@pytest.mark.parametrize(
    "username",
    [
        "ab",  # quá ngắn
        "a" * 31,  # quá dài
        "1an",  # không bắt đầu bằng chữ
        ".an",
        "An",  # chữ hoa
        "nguyễn",  # có dấu
        "an nguyen",  # khoảng trắng
        "an@cong",
        " an",
        "an\n",
        "",
    ],
)
def test_invalid_usernames(username):
    assert accounts.check_username(username) == [accounts.USERNAME_INVALID]


@pytest.mark.parametrize("tax_code", ["0101234567", "0101234567-001"])
def test_valid_tax_codes(tax_code):
    assert accounts.check_tax_code(tax_code) == []


@pytest.mark.parametrize(
    "tax_code",
    [
        "010123456",
        "01012345678",
        "0101234567-01",
        "0101234567-0011",
        "01012345a7",
        "0101234567 001",
        "0101234567-",
        "٠١٠١٢٣٤٥٦٧",
    ],
)
def test_invalid_tax_codes(tax_code):
    assert accounts.check_tax_code(tax_code) == [accounts.TAX_CODE_INVALID]


def test_empty_tax_code_is_required():
    assert accounts.check_tax_code("") == [accounts.REQUIRED]


@pytest.mark.parametrize(
    "phone",
    [
        "0912345678",
        "0912 345 678",
        "+84 912 345 678",
        "091.234.5678",
        "123456789",
        "123456789012345",
    ],
)
def test_valid_contact_phones(phone):
    assert accounts.check_contact_phone(phone) == []


@pytest.mark.parametrize(
    "phone",
    [
        "12345678",  # 8 chữ số
        "1234567890123456",  # 16 chữ số
        "0912-345-678",  # gạch ngang
        "(091) 2345678",
        "0912345678a",
        "+84 " + " " * 30 + "912345678",  # dài quá cột
    ],
)
def test_invalid_contact_phones(phone):
    assert accounts.check_contact_phone(phone) == [accounts.CONTACT_PHONE_INVALID]


def test_text_is_required_and_bounded():
    assert accounts.check_text("", max_length=5) == [accounts.REQUIRED]
    assert accounts.check_text("abcde", max_length=5) == []
    assert accounts.check_text("abcdef", max_length=5) == ["Tối đa 5 ký tự."]


def test_text_with_a_nul_character_is_invalid():
    """PostgreSQL không lưu được ký tự NUL: từ chối ở luật (422), không để ra 500."""
    assert accounts.check_text("Minh\x00", max_length=255) == [
        accounts.INVALID_CHARACTER,
    ]


def test_nul_character_is_refused_in_every_text_field_of_an_account():
    staff = NewAccount(username="minh.cong", role=Role.GATE, name="Quang\x00Minh")
    customer = NewAccount(
        username="minhlong",
        role=Role.CUSTOMER,
        company=CompanyData(
            name="Minh\x00Long",
            tax_code=COMPANY.tax_code,
            contact_person="Mai\x00Linh",
            contact_phone=COMPANY.contact_phone,
        ),
    )
    changes = AccountChanges(version=1, name="Tên\x00mới")

    assert accounts.check_new_account(staff) == {
        "name": [accounts.INVALID_CHARACTER],
    }
    assert accounts.check_new_account(customer) == {
        "company.name": [accounts.INVALID_CHARACTER],
        "company.contact_person": [accounts.INVALID_CHARACTER],
    }
    assert accounts.check_account_changes(STAFF, changes) == {
        "name": [accounts.INVALID_CHARACTER],
    }


# ---------------------------------------------------------------------------
# Tạo tài khoản.
# ---------------------------------------------------------------------------


def test_valid_staff_and_customer():
    staff = NewAccount(username="minh.nguyen", role=Role.GATE, name="Nguyễn Quang Minh")
    customer = NewAccount(username="minhlong", role=Role.CUSTOMER, company=COMPANY)

    assert accounts.check_new_account(staff) == {}
    assert accounts.check_new_account(customer) == {}


def test_staff_needs_a_name_and_no_company():
    new = NewAccount(username="an", role=Role.MANAGER, company=COMPANY)

    assert accounts.check_new_account(new) == {
        "username": [accounts.USERNAME_INVALID],
        "name": [accounts.REQUIRED],
        "company": [accounts.COMPANY_NOT_ALLOWED],
    }


def test_customer_needs_a_company():
    new = NewAccount(username="minhlong", role=Role.CUSTOMER)

    assert accounts.check_new_account(new) == {
        "company": [accounts.COMPANY_REQUIRED],
    }


def test_customer_company_fields_are_checked_under_company():
    new = NewAccount(
        username="minhlong",
        role=Role.CUSTOMER,
        company=CompanyData(
            name="",
            tax_code="123",
            contact_person="x" * 256,
            contact_phone="12",
        ),
    )

    assert accounts.check_new_account(new) == {
        "company.name": [accounts.REQUIRED],
        "company.tax_code": [accounts.TAX_CODE_INVALID],
        "company.contact_person": ["Tối đa 255 ký tự."],
        "company.contact_phone": [accounts.CONTACT_PHONE_INVALID],
    }


def test_customer_name_must_be_the_company_name():
    other = NewAccount(
        username="minhlong",
        role=Role.CUSTOMER,
        name="Tên khác",
        company=COMPANY,
    )
    same = NewAccount(
        username="minhlong",
        role=Role.CUSTOMER,
        name=COMPANY.name,
        company=COMPANY,
    )

    assert accounts.check_new_account(other) == {"name": [accounts.NAME_NOT_ALLOWED]}
    assert accounts.check_new_account(same) == {}


def test_normalize_strips_text_but_not_the_username():
    new = NewAccount(
        username=" an ",
        role=Role.GATE,
        name="  Nguyễn Quang Minh ",
        company=CompanyData(" A ", " 0101234567 ", " B ", " 0912345678 "),
    )

    normalized = accounts.normalize_new_account(new)

    assert normalized.username == " an "
    assert normalized.name == "Nguyễn Quang Minh"
    assert normalized.company == CompanyData("A", "0101234567", "B", "0912345678")


# ---------------------------------------------------------------------------
# Sửa tài khoản.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "role"),
    [(STAFF, Role.CUSTOMER), (CUSTOMER, Role.GATE), (CUSTOMER, Role.DISPATCHER_ADMIN)],
)
def test_role_cannot_change_between_customer_and_staff(current, role):
    errors = accounts.check_account_changes(
        current,
        AccountChanges(version=1, role=role),
    )

    assert errors == {"role": [accounts.ROLE_KIND_CHANGE]}


@pytest.mark.parametrize("role", [r for r in Role if r is not Role.CUSTOMER])
def test_role_can_change_between_staff_roles(role):
    assert (
        accounts.check_account_changes(STAFF, AccountChanges(version=1, role=role))
        == {}
    )


def test_staff_changes_cannot_carry_a_company_and_need_a_non_empty_name():
    changes = AccountChanges(version=1, name="", company=CompanyChanges(name="X"))

    assert accounts.check_account_changes(STAFF, changes) == {
        "name": [accounts.REQUIRED],
        "company": [accounts.COMPANY_NOT_ALLOWED],
    }


def test_customer_changes_only_check_sent_company_fields():
    changes = AccountChanges(
        version=1,
        company=CompanyChanges(tax_code="sai", contact_phone="0912345678"),
    )

    assert accounts.check_account_changes(CUSTOMER, changes) == {
        "company.tax_code": [accounts.TAX_CODE_INVALID],
    }


def test_customer_name_in_changes_must_match_the_resulting_company_name():
    renamed = CompanyChanges(name="Tên mới")

    assert (
        accounts.check_account_changes(
            CUSTOMER,
            AccountChanges(version=1, name="Tên mới", company=renamed),
        )
        == {}
    )
    assert (
        accounts.check_account_changes(
            CUSTOMER,
            AccountChanges(version=1, name=COMPANY.name),
        )
        == {}
    )
    assert accounts.check_account_changes(
        CUSTOMER,
        AccountChanges(version=1, name="Khác"),
    ) == {"name": [accounts.NAME_NOT_ALLOWED]}


def test_apply_changes_to_staff():
    updated = accounts.apply_changes(
        STAFF,
        AccountChanges(version=1, name="Tên mới", role=Role.MANAGER),
    )

    assert updated == AccountSnapshot(name="Tên mới", role=Role.MANAGER, company=None)


def test_apply_changes_to_customer_name_follows_company_name():
    updated = accounts.apply_changes(
        CUSTOMER,
        AccountChanges(version=1, company=CompanyChanges(name="Tên mới")),
    )

    assert updated.name == "Tên mới"
    assert updated.company == CompanyData(
        name="Tên mới",
        tax_code=COMPANY.tax_code,
        contact_person=COMPANY.contact_person,
        contact_phone=COMPANY.contact_phone,
    )


def test_apply_same_values_is_no_change():
    changes = AccountChanges(
        version=1,
        role=Role.CUSTOMER,
        name=COMPANY.name,
        company=CompanyChanges(tax_code=COMPANY.tax_code),
    )

    assert accounts.apply_changes(CUSTOMER, changes) == CUSTOMER


def test_customer_without_own_name_keeps_it_when_company_name_is_unchanged():
    """Tài khoản cũ có tên khác tên doanh nghiệp (vd. tài khoản e2e): sửa trường khác
    không coi là đổi tên."""
    current = AccountSnapshot(name="", role=Role.CUSTOMER, company=COMPANY)

    updated = accounts.apply_changes(
        current,
        AccountChanges(version=1, company=CompanyChanges(contact_person="Người mới")),
    )

    assert updated.name == ""


# ---------------------------------------------------------------------------
# Trạng thái, quản trị cuối cùng.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("is_active", "must_change_password", "status"),
    [
        (True, False, AccountStatus.ACTIVE),
        (True, True, AccountStatus.PENDING_PASSWORD_CHANGE),
        (False, True, AccountStatus.LOCKED),
        (False, False, AccountStatus.LOCKED),
    ],
)
def test_account_status(is_active, must_change_password, status):
    assert (
        accounts.account_status(
            is_active=is_active,
            must_change_password=must_change_password,
        )
        is status
    )


def test_is_last_active_admin():
    def last(role=Role.DISPATCHER_ADMIN, *, is_active=True, count=1):
        return accounts.is_last_active_admin(
            role=role,
            is_active=is_active,
            active_admin_count=count,
        )

    assert last()
    assert not last(count=2)
    assert not last(is_active=False)
    assert not last(Role.MANAGER)


def test_demotes_admin():
    assert accounts.demotes_admin(Role.DISPATCHER_ADMIN, Role.MANAGER)
    assert not accounts.demotes_admin(Role.DISPATCHER_ADMIN, Role.DISPATCHER_ADMIN)
    assert not accounts.demotes_admin(Role.MANAGER, Role.DISPATCHER_ADMIN)


# ---------------------------------------------------------------------------
# Giá trị nhật ký.
# ---------------------------------------------------------------------------


def test_creation_audit_of_staff_has_only_the_name_field_name():
    after = accounts.creation_audit(
        role=Role.GATE,
        company=None,
        must_change_password=True,
    )

    assert after == {
        "role": "GATE",
        "must_change_password": True,
        "changed_personal_fields": ["name"],
    }


def test_creation_audit_of_customer():
    after = accounts.creation_audit(
        role=Role.CUSTOMER,
        company=COMPANY,
        must_change_password=True,
    )

    assert after == {
        "role": "CUSTOMER",
        "company": COMPANY.name,
        "tax_code": COMPANY.tax_code,
        "must_change_password": True,
        "changed_personal_fields": ["contact_person", "contact_phone"],
    }
    assert COMPANY.contact_person not in str(after)
    assert COMPANY.contact_phone not in str(after)


def test_update_audit_has_only_changed_keys():
    staff_after = AccountSnapshot(name="Tên mới", role=Role.MANAGER, company=None)
    customer_after = AccountSnapshot(
        name="Tên mới",
        role=Role.CUSTOMER,
        company=CompanyData("Tên mới", "0101234567-001", "Người mới", "0912345678"),
    )

    assert accounts.update_audit(STAFF, staff_after) == (
        {"role": "GATE"},
        {"role": "MANAGER", "changed_personal_fields": ["name"]},
    )
    assert accounts.update_audit(CUSTOMER, customer_after) == (
        {"company": COMPANY.name, "tax_code": COMPANY.tax_code},
        {
            "company": "Tên mới",
            "tax_code": "0101234567-001",
            "changed_personal_fields": ["contact_person", "contact_phone"],
        },
    )
    assert accounts.update_audit(STAFF, STAFF) == ({}, {})


def test_audit_values_pass_the_audit_forbidden_key_rules():
    """Khóa của nhật ký không bị luật khóa cấm của audit chặn (`company`, không phải
    `company_name`)."""
    created = accounts.creation_audit(
        role=Role.CUSTOMER,
        company=COMPANY,
        must_change_password=True,
    )
    before, after = accounts.update_audit(
        CUSTOMER,
        AccountSnapshot(
            name="X",
            role=Role.CUSTOMER,
            company=CompanyData("X", "0101234567-001", "Y", "0912345679"),
        ),
    )

    assert forbidden_paths(created, "after") == []
    assert forbidden_paths(before, "before") == []
    assert forbidden_paths(after, "after") == []


# ---------------------------------------------------------------------------
# Mật khẩu tạm.
# ---------------------------------------------------------------------------


def test_temporary_password_has_twelve_unambiguous_characters():
    for _ in range(200):
        password = passwords.generate_temporary_password(min_length=10)

        assert len(password) == passwords.TEMPORARY_PASSWORD_LENGTH
        assert set(password) <= set(passwords.TEMPORARY_PASSWORD_ALPHABET)
        assert not set(password) & set("0O1lI")


def test_temporary_password_is_at_least_the_minimum_length():
    password = passwords.generate_temporary_password(min_length=20)

    assert len(password) == 20  # noqa: PLR2004


def test_temporary_passwords_differ():
    generated = {
        passwords.generate_temporary_password(min_length=10) for _ in range(50)
    }

    assert len(generated) == 50  # noqa: PLR2004
