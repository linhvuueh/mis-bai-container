"""Luật tài khoản (FR-22, FR-23, AD-17; story 1.7).

- Kiểm dữ liệu tạo và sửa tài khoản, trả lỗi theo tên trường của API; trường của
  doanh nghiệp lồng dưới `company.` (cùng cách gọi tên với lỗi schema của Ninja).
  Việc trùng tên đăng nhập hay mã số thuế cần CSDL, nên services kiểm.
- Trạng thái hiển thị của tài khoản, "Điều độ/Quản trị cuối cùng còn hoạt động".
- Giá trị `before`/`after` của nhật ký: chỉ vai trò, tên doanh nghiệp (khóa `company`),
  mã số thuế, cờ phải đổi mật khẩu, `is_active`; họ tên, người liên hệ, số điện thoại
  chỉ ghi tên trường trong `changed_personal_fields`.
- Lý do của khóa, mở khóa (story 1.8): bắt buộc, tối đa 500 ký tự.
- Đặt lại mật khẩu khẩn cấp (story 1.9): chỉ Điều độ/Quản trị đang mở khóa.

Với Khách hàng, `name` của tài khoản luôn là tên doanh nghiệp. Mỗi tài khoản Khách hàng
có doanh nghiệp riêng; không đổi được giữa Khách hàng và nhân viên.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import replace
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any

from mis.common.roles import Role

if TYPE_CHECKING:
    from collections.abc import Mapping

# Tên trường của API.
USERNAME = "username"
NAME = "name"
ROLE = "role"
COMPANY = "company"
COMPANY_NAME = "company.name"
TAX_CODE = "company.tax_code"
CONTACT_PERSON = "company.contact_person"
CONTACT_PHONE = "company.contact_phone"

# Khớp độ dài cột của model (`identity/models.py`).
NAME_MAX_LENGTH = 255
COMPANY_NAME_MAX_LENGTH = 255
CONTACT_PERSON_MAX_LENGTH = 255
CONTACT_PHONE_MAX_LENGTH = 32

# 3 đến 30 ký tự: chữ thường không dấu, số, `.`, `_`, `-`; bắt đầu bằng chữ.
USERNAME_PATTERN = re.compile(r"[a-z][a-z0-9._-]{2,29}")
# 10 chữ số, hoặc 10 chữ số + `-` + 3 chữ số.
TAX_CODE_PATTERN = re.compile(r"[0-9]{10}(?:-[0-9]{3})?")
# Chỉ chữ số, khoảng trắng, `+`, `.`; có 9 đến 15 chữ số.
CONTACT_PHONE_PATTERN = re.compile(r"[0-9 +.]+")
CONTACT_PHONE_MIN_DIGITS = 9
CONTACT_PHONE_MAX_DIGITS = 15

REQUIRED = "Bắt buộc nhập."
TOO_LONG = "Tối đa {max_length} ký tự."
NUL = "\x00"
INVALID_CHARACTER = "Có ký tự không hợp lệ."
USERNAME_INVALID = (
    "Tên đăng nhập dài 3 đến 30 ký tự, chỉ gồm chữ thường không dấu, số, dấu chấm, "
    "gạch dưới, gạch ngang, và bắt đầu bằng chữ."
)
USERNAME_TAKEN = "Tên đăng nhập đã có. Chọn tên khác."
TAX_CODE_INVALID = (
    "Mã số thuế gồm 10 chữ số, hoặc 10 chữ số, dấu gạch ngang và 3 chữ số."
)
TAX_CODE_TAKEN = "Mã số thuế đã có ở một doanh nghiệp khác."
CONTACT_PHONE_INVALID = (
    "Số điện thoại chỉ gồm chữ số, khoảng trắng, dấu + và dấu chấm, có 9 đến 15 chữ số."
)
COMPANY_REQUIRED = "Tài khoản Khách hàng cần thông tin doanh nghiệp."
COMPANY_NOT_ALLOWED = "Chỉ tài khoản Khách hàng có thông tin doanh nghiệp."
NAME_NOT_ALLOWED = (
    "Tên của tài khoản Khách hàng là tên doanh nghiệp. Sửa ở tên doanh nghiệp."
)
ROLE_KIND_CHANGE = "Không đổi được giữa Khách hàng và nhân viên. Tạo tài khoản mới."

# Nhật ký: khóa liệt kê tên các trường cá nhân đã đổi (không ghi giá trị).
CHANGED_PERSONAL_FIELDS = "changed_personal_fields"
# Tên trường cá nhân ghi vào `changed_personal_fields`.
PERSONAL_NAME = "name"
PERSONAL_CONTACT_PERSON = "contact_person"
PERSONAL_CONTACT_PHONE = "contact_phone"


class AccountStatus(StrEnum):
    ACTIVE = "ACTIVE"
    PENDING_PASSWORD_CHANGE = "PENDING_PASSWORD_CHANGE"  # noqa: S105 (tên trạng thái)
    LOCKED = "LOCKED"


@dataclass(frozen=True, slots=True)
class CompanyData:
    """Thông tin doanh nghiệp đủ bốn trường (tạo tài khoản, đọc tài khoản)."""

    name: str
    tax_code: str
    contact_person: str
    contact_phone: str


@dataclass(frozen=True, slots=True)
class CompanyChanges:
    """Các trường doanh nghiệp muốn sửa; None là giữ nguyên."""

    name: str | None = None
    tax_code: str | None = None
    contact_person: str | None = None
    contact_phone: str | None = None


@dataclass(frozen=True, slots=True)
class NewAccount:
    """Dữ liệu tạo tài khoản: nhân viên có `name`; Khách hàng có `company`."""

    username: str
    role: Role
    name: str | None = None
    company: CompanyData | None = None


@dataclass(frozen=True, slots=True)
class AccountChanges:
    """Dữ liệu sửa tài khoản; trường None là giữ nguyên. Không có tên đăng nhập."""

    version: int
    name: str | None = None
    role: Role | None = None
    company: CompanyChanges | None = None


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    """Phần sửa được của một tài khoản, để so trước/sau."""

    name: str
    role: Role
    company: CompanyData | None


def _strip(value: str | None) -> str | None:
    return None if value is None else value.strip()


def normalize_company(company: CompanyData) -> CompanyData:
    """Bỏ khoảng trắng đầu/cuối của mọi trường."""
    return CompanyData(
        name=company.name.strip(),
        tax_code=company.tax_code.strip(),
        contact_person=company.contact_person.strip(),
        contact_phone=company.contact_phone.strip(),
    )


def normalize_new_account(new: NewAccount) -> NewAccount:
    """Bỏ khoảng trắng đầu/cuối của họ tên và các trường doanh nghiệp. Tên đăng nhập
    giữ nguyên để luật tên đăng nhập kiểm đúng chuỗi được gửi."""
    return replace(
        new,
        name=_strip(new.name),
        company=None if new.company is None else normalize_company(new.company),
    )


def normalize_changes(changes: AccountChanges) -> AccountChanges:
    company = changes.company
    return replace(
        changes,
        name=_strip(changes.name),
        company=None
        if company is None
        else CompanyChanges(
            name=_strip(company.name),
            tax_code=_strip(company.tax_code),
            contact_person=_strip(company.contact_person),
            contact_phone=_strip(company.contact_phone),
        ),
    )


def check_username(username: str) -> list[str]:
    return [] if USERNAME_PATTERN.fullmatch(username) else [USERNAME_INVALID]


def check_text(value: str, *, max_length: int) -> list[str]:
    """Chuỗi bắt buộc (đã bỏ khoảng trắng đầu/cuối), tối đa `max_length` ký tự, không
    có ký tự NUL (PostgreSQL không lưu được)."""
    if not value:
        return [REQUIRED]
    if NUL in value:
        return [INVALID_CHARACTER]
    if len(value) > max_length:
        return [TOO_LONG.format(max_length=max_length)]
    return []


def check_tax_code(tax_code: str) -> list[str]:
    if not tax_code:
        return [REQUIRED]
    return [] if TAX_CODE_PATTERN.fullmatch(tax_code) else [TAX_CODE_INVALID]


def check_contact_phone(phone: str) -> list[str]:
    if not phone:
        return [REQUIRED]
    digits = sum(char.isdigit() for char in phone)
    if (
        len(phone) > CONTACT_PHONE_MAX_LENGTH
        or not CONTACT_PHONE_PATTERN.fullmatch(phone)
        or not CONTACT_PHONE_MIN_DIGITS <= digits <= CONTACT_PHONE_MAX_DIGITS
    ):
        return [CONTACT_PHONE_INVALID]
    return []


def _company_field_errors(
    *,
    name: str | None,
    tax_code: str | None,
    contact_person: str | None,
    contact_phone: str | None,
) -> dict[str, list[str]]:
    """Lỗi của các trường doanh nghiệp được gửi (None là không gửi, không kiểm)."""
    checks = (
        (
            COMPANY_NAME,
            name,
            lambda v: check_text(v, max_length=COMPANY_NAME_MAX_LENGTH),
        ),
        (TAX_CODE, tax_code, check_tax_code),
        (
            CONTACT_PERSON,
            contact_person,
            lambda v: check_text(v, max_length=CONTACT_PERSON_MAX_LENGTH),
        ),
        (CONTACT_PHONE, contact_phone, check_contact_phone),
    )
    errors: dict[str, list[str]] = {}
    for field, value, check in checks:
        if value is None:
            continue
        if problems := check(value):
            errors[field] = problems
    return errors


def check_new_account(new: NewAccount) -> dict[str, list[str]]:
    """Lỗi theo trường của dữ liệu tạo tài khoản (đã chuẩn hóa); rỗng là hợp lệ.

    Khách hàng: bắt buộc `company`; `name` nếu gửi phải trùng tên doanh nghiệp.
    Nhân viên: bắt buộc `name`; không có `company`.
    """
    errors: dict[str, list[str]] = {}
    if problems := check_username(new.username):
        errors[USERNAME] = problems
    if new.role == Role.CUSTOMER:
        if new.company is None:
            errors[COMPANY] = [COMPANY_REQUIRED]
        else:
            errors.update(
                _company_field_errors(
                    name=new.company.name,
                    tax_code=new.company.tax_code,
                    contact_person=new.company.contact_person,
                    contact_phone=new.company.contact_phone,
                ),
            )
            if new.name and new.name != new.company.name:
                errors[NAME] = [NAME_NOT_ALLOWED]
    else:
        if problems := check_text(new.name or "", max_length=NAME_MAX_LENGTH):
            errors[NAME] = problems
        if new.company is not None:
            errors[COMPANY] = [COMPANY_NOT_ALLOWED]
    return errors


def check_account_changes(
    current: AccountSnapshot,
    changes: AccountChanges,
) -> dict[str, list[str]]:
    """Lỗi theo trường của dữ liệu sửa (đã chuẩn hóa); chỉ kiểm trường được gửi.

    Không đổi được giữa Khách hàng và nhân viên (đổi giữa các vai trò nhân viên thì
    được). Khách hàng: `name` nếu gửi phải trùng tên doanh nghiệp sau khi sửa.
    Nhân viên: không có `company`.
    """
    errors: dict[str, list[str]] = {}
    is_customer = current.role == Role.CUSTOMER
    if changes.role is not None and (changes.role == Role.CUSTOMER) != is_customer:
        errors[ROLE] = [ROLE_KIND_CHANGE]
    if is_customer:
        company = changes.company or CompanyChanges()
        errors.update(
            _company_field_errors(
                name=company.name,
                tax_code=company.tax_code,
                contact_person=company.contact_person,
                contact_phone=company.contact_phone,
            ),
        )
        resulting_company_name = (
            company.name
            if company.name is not None
            else (current.company.name if current.company is not None else "")
        )
        if changes.name and changes.name != resulting_company_name:
            errors[NAME] = [NAME_NOT_ALLOWED]
    else:
        if changes.name is not None and (
            problems := check_text(changes.name, max_length=NAME_MAX_LENGTH)
        ):
            errors[NAME] = problems
        if changes.company is not None:
            errors[COMPANY] = [COMPANY_NOT_ALLOWED]
    return errors


def apply_changes(current: AccountSnapshot, changes: AccountChanges) -> AccountSnapshot:
    """Tài khoản sau khi sửa (dữ liệu đã qua `check_account_changes`).

    Khách hàng: `name` chỉ đổi theo khi tên doanh nghiệp đổi.
    """
    role = changes.role if changes.role is not None else current.role
    if current.company is None:
        name = changes.name if changes.name is not None else current.name
        return AccountSnapshot(name=name, role=role, company=None)
    company_changes = changes.company or CompanyChanges()
    company = CompanyData(
        name=_pick(company_changes.name, current.company.name),
        tax_code=_pick(company_changes.tax_code, current.company.tax_code),
        contact_person=_pick(
            company_changes.contact_person,
            current.company.contact_person,
        ),
        contact_phone=_pick(
            company_changes.contact_phone,
            current.company.contact_phone,
        ),
    )
    name = company.name if company.name != current.company.name else current.name
    return AccountSnapshot(name=name, role=role, company=company)


def _pick(new: str | None, old: str) -> str:
    return old if new is None else new


def account_status(*, is_active: bool, must_change_password: bool) -> AccountStatus:
    """Bị khóa (`is_active` sai) trước; còn cờ phải đổi mật khẩu; còn lại đang hoạt
    động."""
    if not is_active:
        return AccountStatus.LOCKED
    if must_change_password:
        return AccountStatus.PENDING_PASSWORD_CHANGE
    return AccountStatus.ACTIVE


def is_last_active_admin(
    *,
    role: Role,
    is_active: bool,
    active_admin_count: int,
) -> bool:
    """Tài khoản là Điều độ/Quản trị duy nhất còn `is_active` (AD-17). Tài khoản còn cờ
    phải đổi mật khẩu vẫn tính là còn hoạt động."""
    return role == Role.DISPATCHER_ADMIN and is_active and active_admin_count == 1


def demotes_admin(current_role: Role, new_role: Role) -> bool:
    """Đổi một Điều độ/Quản trị sang vai trò khác: phải kiểm quản trị cuối cùng."""
    return current_role == Role.DISPATCHER_ADMIN and new_role != Role.DISPATCHER_ADMIN


# ---------------------------------------------------------------------------
# Khóa, mở khóa, đặt lại mật khẩu (FR-23, AD-17; story 1.8).
# ---------------------------------------------------------------------------

REASON = "reason"
# Bằng độ dài cột `AuditEntry.reason`.
REASON_MAX_LENGTH = 500
LOCK_LAST_ACTIVE_ADMIN = (
    "Không khóa được: đây là tài khoản Điều độ/Quản trị cuối cùng còn hoạt động."
)
RESET_OWN_LAST_ACTIVE_ADMIN = (
    "Không tự đặt lại mật khẩu được: đây là tài khoản Điều độ/Quản trị cuối cùng còn "
    "hoạt động."
)


def normalize_reason(reason: str | None) -> str:
    """Lý do bỏ khoảng trắng đầu/cuối; không gửi thì chuỗi rỗng."""
    return (reason or "").strip()


def check_reason(reason: str) -> list[str]:
    """Lỗi của một lý do đã chuẩn hóa và không rỗng (lý do rỗng là `REASON_REQUIRED`,
    services kiểm trước): tối đa `REASON_MAX_LENGTH` ký tự, không có ký tự NUL."""
    if NUL in reason:
        return [INVALID_CHARACTER]
    if len(reason) > REASON_MAX_LENGTH:
        return [TOO_LONG.format(max_length=REASON_MAX_LENGTH)]
    return []


def locks_admin(role: Role) -> bool:
    """Khóa một Điều độ/Quản trị (đang hoạt động): phải kiểm quản trị cuối cùng."""
    return role == Role.DISPATCHER_ADMIN


def resets_own_admin_password(
    *,
    actor_id: int | None,
    account_id: int,
    role: Role,
) -> bool:
    """Một Điều độ/Quản trị tự đặt lại mật khẩu của chính mình: phải kiểm quản trị cuối
    cùng (mất phản hồi thì không còn ai đăng nhập được)."""
    return actor_id == account_id and role == Role.DISPATCHER_ADMIN


# ---------------------------------------------------------------------------
# Đặt lại mật khẩu khẩn cấp bằng lệnh `manage.py emergency_reset_password` (FR-23;
# story 1.9). Không có API.
# ---------------------------------------------------------------------------

EMERGENCY_RESET_NOT_FOUND = "Không có tài khoản '{username}'. Không đổi gì."
EMERGENCY_RESET_NOT_ADMIN = (
    "Tài khoản '{username}' không phải Điều độ/Quản trị. Lệnh đặt lại khẩn cấp chỉ "
    "dành cho Điều độ/Quản trị; tài khoản khác do Điều độ/Quản trị đặt lại trên màn "
    "Tài khoản. Không đổi gì."
)
EMERGENCY_RESET_LOCKED = (
    "Tài khoản '{username}' đang bị khóa. Lệnh không mở khóa tài khoản; chọn một "
    "Điều độ/Quản trị khác đang mở khóa. Không đổi gì."
)
EMERGENCY_RESET_AMBIGUOUS = (
    "Có nhiều tài khoản tên '{username}' khi không phân biệt hoa thường. Ghi đúng chữ "
    "hoa, chữ thường của tài khoản cần đặt lại. Không đổi gì."
)
# `reason` của nhật ký `USER_PASSWORD_RESET` do lệnh khẩn cấp ghi, để phân biệt với
# đặt lại trên màn Tài khoản (không có lý do).
EMERGENCY_RESET_REASON = "Đặt lại khẩn cấp bằng lệnh emergency_reset_password"

# Tài khoản gốc và tài khoản dữ liệu mẫu (lệnh `ensure_root_admin`, `seed_demo`).
ROOT_USERNAME_VAR = "MIS_ROOT_USERNAME"
ROOT_PASSWORD_VAR = "MIS_ROOT_PASSWORD"  # noqa: S105 (tên biến, không phải mật khẩu)
# Tên của tài khoản gốc: mọi tài khoản nhân viên đều có tên (tạo ở D11 bắt buộc `name`);
# tài khoản gốc không qua form nên lấy tên mặc định này, sửa được ở D11.
ROOT_NAME = "Mina"
SEED_ACCOUNT_INVALID = "Không tạo được tài khoản mẫu '{username}'."
SEED_USERNAME_TAKEN = (
    "Không tạo được tài khoản mẫu '{username}': tên đăng nhập này đã có, thường là "
    "tài khoản gốc đặt bằng MIS_ROOT_USERNAME. Tên tài khoản mẫu cố định, nên đổi "
    "MIS_ROOT_USERNAME sang tên khác rồi chạy seed_demo trên một CSDL mới."
)
SEED_ROOT_MISSING = (
    "CSDL chưa có tài khoản Điều độ/Quản trị gốc nên seed_demo tạo nó trước, nhưng "
    "thiếu biến môi trường {names}."
)


def missing_root_variables(environ: Mapping[str, str]) -> list[str]:
    """Tên các biến của tài khoản gốc còn thiếu trong `environ`; chỉ có khoảng trắng
    cũng tính là thiếu."""
    return [
        name
        for name in (ROOT_USERNAME_VAR, ROOT_PASSWORD_VAR)
        if not environ.get(name, "").strip()
    ]


def active_audit(*, is_active: bool) -> dict[str, Any]:
    """`before`/`after` của nhật ký `USER_LOCK`, `USER_UNLOCK`: chỉ `is_active`."""
    return {"is_active": is_active}


def password_reset_audit(*, must_change_password: bool) -> dict[str, Any]:
    """`after` của nhật ký `USER_PASSWORD_RESET`: chỉ cờ phải đổi mật khẩu, không mật
    khẩu."""
    return {"must_change_password": must_change_password}


def creation_audit(
    *,
    role: Role,
    company: CompanyData | None,
    must_change_password: bool,
) -> dict[str, Any]:
    """`after` của nhật ký `USER_CREATE`. Không có họ tên, người liên hệ, số điện thoại
    (chỉ tên trường), không mật khẩu."""
    after: dict[str, Any] = {"role": role.value}
    if company is not None:
        after["company"] = company.name
        after["tax_code"] = company.tax_code
    after["must_change_password"] = must_change_password
    after[CHANGED_PERSONAL_FIELDS] = (
        [PERSONAL_CONTACT_PERSON, PERSONAL_CONTACT_PHONE]
        if company is not None
        else [PERSONAL_NAME]
    )
    return after


def update_audit(
    before: AccountSnapshot,
    after: AccountSnapshot,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(`before`, `after`) của nhật ký `USER_UPDATE`: chỉ các khóa đã đổi.

    Họ tên của nhân viên, người liên hệ, số điện thoại chỉ ghi tên trường trong
    `changed_personal_fields` của `after`. Tên của tài khoản Khách hàng là tên doanh
    nghiệp, đã ghi ở khóa `company`.
    """
    old: dict[str, Any] = {}
    new: dict[str, Any] = {}
    if before.role != after.role:
        old["role"], new["role"] = before.role.value, after.role.value
    personal: list[str] = []
    if before.company is None or after.company is None:
        if before.name != after.name:
            personal.append(PERSONAL_NAME)
    else:
        if before.company.name != after.company.name:
            old["company"], new["company"] = before.company.name, after.company.name
        if before.company.tax_code != after.company.tax_code:
            old["tax_code"] = before.company.tax_code
            new["tax_code"] = after.company.tax_code
        if before.company.contact_person != after.company.contact_person:
            personal.append(PERSONAL_CONTACT_PERSON)
        if before.company.contact_phone != after.company.contact_phone:
            personal.append(PERSONAL_CONTACT_PHONE)
    if personal:
        new[CHANGED_PERSONAL_FIELDS] = personal
    return old, new
