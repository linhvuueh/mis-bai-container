"""Lớp services của `identity` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM, ghi nhật ký kiểm toán.

Mỗi thao tác ghi có một hàm lõi (`..._core`: kiểm đang ở trong transaction, không tự
mở) và một vỏ `@entrypoint` mỏng cùng tên thao tác; lớp api và lệnh `manage.py` gọi
vỏ, service điều phối gọi hàm lõi. Hàm chỉ đọc (`list_accounts`, `get_account`) không
cần transaction.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import field
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any

from allauth.core.internal import ratelimit as allauth_ratelimit
from django.conf import settings
from django.contrib.sites.models import Site
from django.core.cache import cache
from django.db import IntegrityError
from django.db import transaction
from django.db.models import Q

from mis.audit import services as audit_services
from mis.common import clock
from mis.common import services as common_services
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.entrypoint import sqlstate
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.ext import ResolvedApiKey
from mis.common.locks import LockNamespace
from mis.common.locks import advisory_xact_lock
from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import MAX_LIMIT
from mis.common.roles import Role
from mis.common.scopes import ExtScope
from mis.identity.models import API_KEY_ONE_ACTIVE_PER_SCOPE
from mis.identity.models import ApiKey
from mis.identity.models import Company
from mis.identity.models import User
from mis.identity.rules import accounts as account_rules
from mis.identity.rules import api_keys as api_key_rules
from mis.identity.rules import passwords

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Iterator
    from collections.abc import Sequence
    from datetime import datetime

    from mis.common.actors import Actor

# Nhật ký kiểm toán của tài khoản (AD-10): `object_type` là User, `object_code` là tên
# đăng nhập. `before`/`after` chỉ có vai trò, cờ, tên doanh nghiệp và mã số thuế; không
# mật khẩu, không họ tên, email, người liên hệ hay số điện thoại (chỉ tên trường, xem
# `identity/rules/accounts.py`).
AUDIT_OBJECT_USER = "User"
ACTION_USER_CREATE = "USER_CREATE"
ACTION_USER_UPDATE = "USER_UPDATE"
ACTION_USER_INITIAL_PASSWORD_SET = "USER_INITIAL_PASSWORD_SET"  # noqa: S105 (tên action)
ACTION_USER_LOCK = "USER_LOCK"
ACTION_USER_UNLOCK = "USER_UNLOCK"
ACTION_USER_PASSWORD_RESET = "USER_PASSWORD_RESET"  # noqa: S105 (tên action)

# SQLSTATE unique_violation và tên ràng buộc duy nhất -> lỗi theo trường của API: hai
# yêu cầu đồng thời cùng qua bước kiểm trùng thì yêu cầu ghi sau gặp lỗi này.
UNIQUE_VIOLATION = "23505"
DUPLICATE_FIELDS: dict[str, tuple[str, str]] = {
    "identity_user_username_key": (
        account_rules.USERNAME,
        account_rules.USERNAME_TAKEN,
    ),
    "identity_company_tax_code_unique": (
        account_rules.TAX_CODE,
        account_rules.TAX_CODE_TAKEN,
    ),
}

# Khóa advisory của tập Điều độ/Quản trị (AD-17): `(ADMIN_SET, 0)`.
ADMIN_SET_KEY = 0


@dataclass(frozen=True, slots=True)
class AccountSummary:
    """Thông tin tài khoản cho module khác đọc (AD-4: không đọc ORM của identity)."""

    username: str
    display_name: str
    role: Role
    must_change_password: bool


@dataclass(frozen=True, slots=True)
class UserBrief:
    """Tên và vai trò của một tài khoản theo id, cho module khác đọc (AD-4; vd. phân
    công ca của `operations`, story 4.1)."""

    id: int
    username: str
    display_name: str
    role: Role


@dataclass(frozen=True, slots=True)
class AccountSpec:
    """Một tài khoản cần tạo lại (lệnh dev `reset_e2e_accounts`)."""

    username: str
    role: Role
    must_change_password: bool


@dataclass(frozen=True, slots=True)
class AccountView:
    """Một tài khoản trên màn Tài khoản (D11), cho API tài khoản."""

    id: int
    username: str
    name: str
    role: Role
    company: account_rules.CompanyData | None
    status: account_rules.AccountStatus
    last_login: datetime | None
    version: int
    is_last_active_admin: bool


@dataclass(frozen=True, slots=True)
class CreatedAccount(AccountView):
    """Tài khoản vừa tạo, kèm mật khẩu tạm (chỉ có ở kết quả tạo, không lưu)."""

    # Không vào repr, để mật khẩu tạm không lọt vào log hay traceback.
    temporary_password: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class PasswordResetAccount(AccountView):
    """Tài khoản vừa đặt lại mật khẩu, kèm mật khẩu tạm mới (chỉ có ở kết quả này)."""

    # Không vào repr, để mật khẩu tạm không lọt vào log hay traceback.
    temporary_password: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class AccountPage:
    items: list[AccountView]
    # Tổng số tài khoản, không chỉ trang này.
    count: int


def display_name(user: User) -> str:
    """Tên hiển thị: tên người dùng, chưa có tên thì tên đăng nhập."""
    return user.name or user.username


def account_summary(user: User) -> AccountSummary:
    """Chỉ đọc từ user đã nạp (request.user), không truy vấn thêm."""
    return AccountSummary(
        username=user.username,
        display_name=display_name(user),
        role=Role(user.role),
        must_change_password=user.must_change_password,
    )


def user_briefs(user_ids: Iterable[int]) -> dict[int, UserBrief]:
    """Tên đăng nhập, tên hiển thị và vai trò của các tài khoản theo id; id không có
    thì không có trong kết quả. Chỉ đọc (kể cả tài khoản đang khóa)."""
    users = User.objects.filter(pk__in=set(user_ids)).only(
        "pk",
        "username",
        "name",
        "role",
    )
    return {
        user.pk: UserBrief(
            id=user.pk,
            username=user.username,
            display_name=display_name(user),
            role=Role(user.role),
        )
        for user in users
    }


def user_brief(user_id: int | None) -> UserBrief | None:
    """Như `user_briefs` cho một tài khoản; None khi không có (hay `user_id` None, tác
    nhân SYSTEM). Chỉ đọc."""
    if user_id is None:
        return None
    return user_briefs([user_id]).get(user_id)


def ensure_root_admin_core(actor: Actor, username: str, password: str) -> bool:
    """Tạo tài khoản Điều độ/Quản trị gốc nếu hệ thống chưa có Điều độ/Quản trị nào.

    Trả True khi vừa tạo. Tài khoản gốc được nhận biết bằng "đã có DISPATCHER_ADMIN",
    không theo tên đăng nhập: đổi biến môi trường sau này không sinh thêm quản trị,
    cũng không đổi mật khẩu của tài khoản đã có (FR-23).

    `actor` là tác nhân SYSTEM của lệnh khởi động. Khi tạo, ghi nhật ký `USER_CREATE`
    với `after` là vai trò và cờ phải đổi mật khẩu (không mật khẩu).
    """
    require_transaction()
    if User.objects.filter(role=Role.DISPATCHER_ADMIN).exists():
        return False
    user = User(
        username=username,
        name=account_rules.ROOT_NAME,
        role=Role.DISPATCHER_ADMIN,
        must_change_password=True,
    )
    user.set_password(password)
    user.save()
    audit_services.record(
        actor,
        action=ACTION_USER_CREATE,
        object_type=AUDIT_OBJECT_USER,
        object_id=user.pk,
        object_code=user.username,
        after={
            "role": Role(user.role).value,
            "must_change_password": user.must_change_password,
        },
    )
    return True


@entrypoint
def ensure_root_admin(actor: Actor, username: str, password: str) -> bool:
    """Vỏ `@entrypoint` của `ensure_root_admin_core` (lệnh `ensure_root_admin`)."""
    return ensure_root_admin_core(actor, username, password)


def set_initial_password_core(
    actor: Actor,
    new_password: str,
    new_password_confirm: str,
) -> User:
    """Đặt mật khẩu mới ở lần đăng nhập đầu cho chính tài khoản `actor` (FR-23).

    Chỉ nhận khi cờ `must_change_password` đang bật (403 PERMISSION_DENIED nếu không).
    Không hỏi lại mật khẩu tạm: cờ bật nghĩa là phiên này vừa đăng nhập bằng chính mật
    khẩu tạm. Sai luật thì 422 VALIDATION_ERROR kèm lỗi theo trường. Lưu xong cờ tắt và
    mọi phiên khác của tài khoản hết hiệu lực (hash phiên đổi theo mật khẩu); lớp api
    giữ phiên hiện tại bằng `update_session_auth_hash` với user trả về.

    Khóa dòng user để hai lần gửi đồng thời không cùng qua kiểm cờ. Lưu xong thì ghi
    nhật ký `USER_INITIAL_PASSWORD_SET` (tác nhân là chính người đó; `before`/`after`
    chỉ có cờ). Bị từ chối (403, 422) thì không ghi gì.
    """
    require_transaction()
    user = User.objects.select_for_update().get(pk=actor.id)
    if not user.must_change_password:
        raise DomainError(ErrorCode.PERMISSION_DENIED)
    errors = passwords.check_new_password(
        new_password,
        new_password_confirm,
        min_length=settings.PASSWORD_MIN_LENGTH,
        same_as_temporary=user.check_password(new_password),
    )
    if errors:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    user.set_password(new_password)
    user.must_change_password = False
    user.save(update_fields=["password", "must_change_password"])
    audit_services.record(
        actor,
        action=ACTION_USER_INITIAL_PASSWORD_SET,
        object_type=AUDIT_OBJECT_USER,
        object_id=user.pk,
        object_code=user.username,
        before={"must_change_password": True},
        after={"must_change_password": False},
    )
    return user


@entrypoint
def set_initial_password(
    actor: Actor,
    new_password: str,
    new_password_confirm: str,
) -> User:
    """Vỏ `@entrypoint` của `set_initial_password_core` (POST /api/password/initial)."""
    return set_initial_password_core(actor, new_password, new_password_confirm)


def recreate_accounts_core(
    actor: Actor,
    accounts: Sequence[AccountSpec],
    password: str,
) -> None:
    """Đưa các tài khoản theo tên đăng nhập về trạng thái ban đầu, cùng một mật khẩu.

    Chỉ dùng cho dữ liệu test local: từ chối (không đổi gì) khi DEBUG=False, kể cả khi
    được gọi không qua lệnh `reset_e2e_accounts`. Tài khoản đã có thì sửa tại chỗ (không
    xóa): lịch sử của nó (API key, giao dịch cổng, ảnh cổng, ...) trỏ tới user bằng
    PROTECT. Tên hiển thị là tên đăng nhập (tên riêng để trống), tài khoản đang hoạt
    động. Tài khoản Khách hàng có một doanh nghiệp giả lập riêng (giữ doanh nghiệp cũ,
    ghi lại thông tin giả lập); tài khoản khác không có doanh nghiệp. Không ghi nhật ký
    kiểm toán (chỉ dùng ở dev).
    """
    require_transaction()
    if not settings.DEBUG:
        msg = "recreate_accounts chỉ chạy khi DEBUG=True (môi trường local)."
        raise RuntimeError(msg)
    existing = {
        user.username: user
        for user in User.objects.select_for_update().filter(
            username__in=[a.username for a in accounts],
        )
    }
    for index, account in enumerate(accounts, start=1):
        user = existing.get(account.username) or User(username=account.username)
        old_company_id = user.company_id
        company = None
        if account.role == Role.CUSTOMER:
            company = user.company if old_company_id is not None else Company()
            company.name = f"Doanh nghiệp giả lập {account.username}"
            company.tax_code = f"9999999999-{index:03d}"
            company.contact_person = "Người liên hệ giả lập"
            company.contact_phone = "0900000000"
            company.save()
        user.name = ""
        user.role = account.role
        user.company = company
        user.must_change_password = account.must_change_password
        user.is_active = True
        user.set_password(password)
        if user.pk is not None:
            user.version += 1
        user.save()
        if old_company_id is not None and company is None:
            Company.objects.filter(pk=old_company_id).delete()


@entrypoint
def recreate_accounts(
    actor: Actor,
    accounts: Sequence[AccountSpec],
    password: str,
) -> None:
    """Vỏ `@entrypoint` của `recreate_accounts_core` (lệnh `reset_e2e_accounts`).

    `accounts` là `Sequence`: `@entrypoint` có thể chạy lại hàm với cùng tham số.
    """
    recreate_accounts_core(actor, accounts, password)


# ---------------------------------------------------------------------------
# API tài khoản (FR-22, FR-23; story 1.7): danh sách, xem, tạo, sửa.
# ---------------------------------------------------------------------------


def _company_data(company: Company | None) -> account_rules.CompanyData | None:
    if company is None:
        return None
    return account_rules.CompanyData(
        name=company.name,
        tax_code=company.tax_code,
        contact_person=company.contact_person,
        contact_phone=company.contact_phone,
    )


def _snapshot(user: User) -> account_rules.AccountSnapshot:
    return account_rules.AccountSnapshot(
        name=user.name,
        role=Role(user.role),
        company=_company_data(user.company),
    )


def _active_admin_count() -> int:
    """Số Điều độ/Quản trị còn `is_active` (kể cả tài khoản còn cờ đổi mật khẩu)."""
    return User.objects.filter(role=Role.DISPATCHER_ADMIN, is_active=True).count()


def _view_fields(user: User, active_admin_count: int) -> dict[str, Any]:
    """Các trường của `AccountView`; `user.company` phải đã nạp (select_related)."""
    role = Role(user.role)
    return {
        "id": user.pk,
        "username": user.username,
        "name": user.name,
        "role": role,
        "company": _company_data(user.company),
        "status": account_rules.account_status(
            is_active=user.is_active,
            must_change_password=user.must_change_password,
        ),
        "last_login": user.last_login,
        "version": user.version,
        "is_last_active_admin": account_rules.is_last_active_admin(
            role=role,
            is_active=user.is_active,
            active_admin_count=active_admin_count,
        ),
    }


def _view(user: User, active_admin_count: int) -> AccountView:
    return AccountView(**_view_fields(user, active_admin_count))


def _duplicate_error(error: IntegrityError) -> DomainError | None:
    """Lỗi trùng do yêu cầu đồng thời -> 422 theo trường; lỗi khác thì None."""
    if sqlstate(error) != UNIQUE_VIOLATION:
        return None
    diag = getattr(error.__cause__, "diag", None)
    duplicate = DUPLICATE_FIELDS.get(getattr(diag, "constraint_name", None) or "")
    if duplicate is None:
        return None
    name, message = duplicate
    return DomainError(ErrorCode.VALIDATION_ERROR, fields={name: [message]})


@contextmanager
def _duplicates_as_field_errors() -> Iterator[None]:
    """Ghi trong một savepoint; trùng tên đăng nhập hay mã số thuế do yêu cầu đồng thời
    (đã qua bước kiểm trùng) thành DomainError 422 theo trường, không thành 500."""
    try:
        with transaction.atomic():
            yield
    except IntegrityError as error:
        duplicate = _duplicate_error(error)
        if duplicate is None:
            raise
        raise duplicate from error


def _tax_code_taken(tax_code: str, *, except_company_id: int | None = None) -> bool:
    companies = Company.objects.filter(tax_code=tax_code)
    if except_company_id is not None:
        companies = companies.exclude(pk=except_company_id)
    return companies.exists()


def _refuse_if_last_active_admin(user: User, message: str | None = None) -> None:
    """Trước khi đổi vai trò hay khóa một Điều độ/Quản trị (AD-17): lấy khóa
    `(ADMIN_SET, 0)` (đứng cuối thứ tự khóa) rồi đếm lại trong transaction; không còn
    Điều độ/Quản trị nào khác `is_active` thì 409 `LAST_ACTIVE_ADMIN` (câu `message`,
    mặc định là câu của mã). Tài khoản còn cờ đổi mật khẩu vẫn tính là còn hoạt
    động."""
    advisory_xact_lock(LockNamespace.ADMIN_SET, ADMIN_SET_KEY)
    other_active_admins = (
        User.objects.filter(role=Role.DISPATCHER_ADMIN, is_active=True)
        .exclude(pk=user.pk)
        .count()
    )
    if other_active_admins == 0:
        raise DomainError(ErrorCode.LAST_ACTIVE_ADMIN, message=message)


def list_accounts(*, limit: int = DEFAULT_LIMIT, offset: int = 0) -> AccountPage:
    """Mọi tài khoản, sắp theo tên đăng nhập, phân trang `limit`/`offset`. Chỉ đọc.

    `limit` (1..MAX_LIMIT) và `offset` (>= 0) đã được schema kiểm; giá trị ngoài khoảng
    là lỗi lập trình.
    """
    if not 1 <= limit <= MAX_LIMIT or offset < 0:
        msg = f"limit phải trong 1..{MAX_LIMIT} và offset >= 0, nhận {limit}, {offset}."
        raise ValueError(msg)
    queryset = User.objects.select_related("company").order_by("username")
    active_admin_count = _active_admin_count()
    return AccountPage(
        items=[
            _view(user, active_admin_count)
            for user in queryset[offset : offset + limit]
        ],
        count=queryset.count(),
    )


def get_account(account_id: int) -> AccountView:
    """Một tài khoản; không có thì DomainError 404 `NOT_FOUND`. Chỉ đọc."""
    user = User.objects.select_related("company").filter(pk=account_id).first()
    if user is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return _view(user, _active_admin_count())


def actor_of_username(username: str) -> Actor | None:
    """Tác nhân USER của tài khoản `username` (tên đăng nhập đúng như đã lưu), hoặc None
    nếu không có. Chỉ đọc. Dữ liệu mẫu của module khác dùng để ghi thay một tài khoản
    demo (vd. giao dịch cổng của `milu`, `gate.seed`)."""
    user = User.objects.filter(username=username).first()
    if user is None:
        return None
    return user_actor(user)


def company_id_of(user_id: int | None) -> int | None:
    """Id doanh nghiệp của tài khoản `user_id`: chỉ tài khoản Khách hàng có (CSDL giữ
    "Khách hàng khi và chỉ khi có doanh nghiệp"); nhân viên, tài khoản không tồn tại hay
    `user_id` None (tác nhân SYSTEM) thì None. Chỉ đọc.

    Module khác lọc phạm vi "(r)" của Khách hàng theo id này (vd. giao dịch cổng của
    `gate.services`), vì `Actor` không mang doanh nghiệp.
    """
    if user_id is None:
        return None
    return User.objects.filter(pk=user_id).values_list("company_id", flat=True).first()


def _checked_new_account(new: account_rules.NewAccount) -> account_rules.NewAccount:
    """Dữ liệu tạo tài khoản đã chuẩn hóa và đã kiểm: luật của `account_rules`, trùng
    tên đăng nhập, trùng mã số thuế. Sai thì 422 `VALIDATION_ERROR` theo trường."""
    new = account_rules.normalize_new_account(new)
    errors = account_rules.check_new_account(new)
    # Không phân biệt hoa thường: allauth tìm tài khoản lúc đăng nhập bằng `iexact`, nên
    # `quantri` mới tạo không được trùng `QuanTri` có sẵn (tài khoản gốc, admin).
    if (
        account_rules.USERNAME not in errors
        and User.objects.filter(username__iexact=new.username).exists()
    ):
        errors[account_rules.USERNAME] = [account_rules.USERNAME_TAKEN]
    if (
        new.company is not None
        and account_rules.TAX_CODE not in errors
        and _tax_code_taken(new.company.tax_code)
    ):
        errors[account_rules.TAX_CODE] = [account_rules.TAX_CODE_TAKEN]
    if errors:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)
    return new


def _insert_account(
    new: account_rules.NewAccount,
    *,
    password: str | None,
    must_change_password: bool,
) -> User:
    """Ghi doanh nghiệp (Khách hàng) và user từ dữ liệu đã qua `_checked_new_account`.
    Khách hàng: `name` của tài khoản là tên doanh nghiệp. `password` None: mật khẩu
    không dùng được (`set_unusable_password`, không đăng nhập được)."""
    with _duplicates_as_field_errors():
        company = None
        if new.company is not None:
            company = Company.objects.create(
                name=new.company.name,
                tax_code=new.company.tax_code,
                contact_person=new.company.contact_person,
                contact_phone=new.company.contact_phone,
            )
        user = User(
            username=new.username,
            name=company.name if company is not None else new.name or "",
            role=new.role,
            company=company,
            must_change_password=must_change_password,
        )
        if password is None:
            user.set_unusable_password()
        else:
            user.set_password(password)
        user.save()
    return user


def _record_user_create(
    actor: Actor,
    user: User,
    new: account_rules.NewAccount,
    *,
    reason: str = "",
) -> None:
    """Nhật ký `USER_CREATE` của tài khoản vừa tạo (không mật khẩu, không dữ liệu cá
    nhân: xem `account_rules.creation_audit`)."""
    audit_services.record(
        actor,
        action=ACTION_USER_CREATE,
        object_type=AUDIT_OBJECT_USER,
        object_id=user.pk,
        object_code=user.username,
        after=account_rules.creation_audit(
            role=new.role,
            company=new.company,
            must_change_password=user.must_change_password,
        ),
        reason=reason,
    )


def create_account_core(actor: Actor, new: account_rules.NewAccount) -> CreatedAccount:
    """Tạo tài khoản nhân viên hoặc Khách hàng (kèm doanh nghiệp riêng), mang cờ phải
    đổi mật khẩu và một mật khẩu tạm mới sinh (FR-23).

    Mật khẩu tạm chỉ trả trong kết quả, chỉ lưu băm, không ghi log hay nhật ký. Khách
    hàng: `name` của tài khoản là tên doanh nghiệp. Dữ liệu sai hoặc trùng (kể cả trùng
    do hai yêu cầu đồng thời) là 422 `VALIDATION_ERROR` theo trường và không tạo gì.
    Ghi nhật ký `USER_CREATE` (tác nhân là người gọi).
    """
    require_transaction()
    new = _checked_new_account(new)
    temporary_password = passwords.generate_temporary_password(
        min_length=settings.PASSWORD_MIN_LENGTH,
    )
    user = _insert_account(
        new,
        password=temporary_password,
        must_change_password=True,
    )
    _record_user_create(actor, user, new)
    return CreatedAccount(
        **_view_fields(user, _active_admin_count()),
        temporary_password=temporary_password,
    )


@entrypoint
def create_account(actor: Actor, new: account_rules.NewAccount) -> CreatedAccount:
    """Vỏ `@entrypoint` của `create_account_core` (POST /api/accounts)."""
    return create_account_core(actor, new)


def update_account_core(
    actor: Actor,
    account_id: int,
    changes: account_rules.AccountChanges,
) -> AccountView:
    """Sửa họ tên, vai trò, thông tin doanh nghiệp của một tài khoản. Không cần lý do.

    Thứ tự từ chối (không ghi gì): không có tài khoản thì 404 `NOT_FOUND`; `version`
    khác bản hiện tại thì 409 `STALE_VERSION`; dữ liệu sai, trùng mã số thuế hoặc đổi
    giữa Khách hàng và nhân viên thì 422 `VALIDATION_ERROR` theo trường; hạ vai trò
    Điều độ/Quản trị cuối cùng còn hoạt động thì 409 `LAST_ACTIVE_ADMIN`.

    Không có gì thay đổi: trả tài khoản như cũ, `version` giữ nguyên, không ghi nhật
    ký. Có thay đổi: `version` + 1 và ghi `USER_UPDATE` chỉ với các khóa đã đổi.

    Khóa dòng user trước (sửa đồng thời cùng tài khoản đi lần lượt, bản sau thấy
    `version` mới), khóa `(ADMIN_SET, 0)` sau cùng (AD-17) rồi mới đếm lại Điều độ/Quản
    trị còn hoạt động, nên hai yêu cầu hạ hai quản trị cuối cùng chỉ một yêu cầu qua.
    """
    require_transaction()
    user = (
        User.objects.select_for_update(of=("self",))
        .select_related("company")
        .filter(pk=account_id)
        .first()
    )
    if user is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if user.version != changes.version:
        raise DomainError(ErrorCode.STALE_VERSION)

    changes = account_rules.normalize_changes(changes)
    current = _snapshot(user)
    errors = account_rules.check_account_changes(current, changes)
    new_tax_code = changes.company.tax_code if changes.company is not None else None
    if (
        new_tax_code is not None
        and user.company is not None
        and account_rules.TAX_CODE not in errors
        and _tax_code_taken(new_tax_code, except_company_id=user.company.pk)
    ):
        errors[account_rules.TAX_CODE] = [account_rules.TAX_CODE_TAKEN]
    if errors:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=errors)

    updated = account_rules.apply_changes(current, changes)
    if updated == current:
        return _view(user, _active_admin_count())
    if account_rules.demotes_admin(current.role, updated.role):
        _refuse_if_last_active_admin(user)

    user.name = updated.name
    user.role = updated.role
    user.version += 1
    with _duplicates_as_field_errors():
        if user.company is not None and updated.company is not None:
            user.company.name = updated.company.name
            user.company.tax_code = updated.company.tax_code
            user.company.contact_person = updated.company.contact_person
            user.company.contact_phone = updated.company.contact_phone
            user.company.save()
        user.save(update_fields=["name", "role", "version"])

    before, after = account_rules.update_audit(current, updated)
    audit_services.record(
        actor,
        action=ACTION_USER_UPDATE,
        object_type=AUDIT_OBJECT_USER,
        object_id=user.pk,
        object_code=user.username,
        before=before or None,
        after=after,
    )
    return _view(user, _active_admin_count())


@entrypoint
def update_account(
    actor: Actor,
    account_id: int,
    changes: account_rules.AccountChanges,
) -> AccountView:
    """Vỏ `@entrypoint` của `update_account_core` (PATCH /api/accounts/{id})."""
    return update_account_core(actor, account_id, changes)


# ---------------------------------------------------------------------------
# Khóa, mở khóa, đặt lại mật khẩu (FR-23, AD-17; story 1.8). Lớp api gọi vỏ kèm
# `Idempotency-Key` (`vỏ.idempotent(...)`, AD-26); hàm lõi không biết tới idempotency.
# ---------------------------------------------------------------------------


def _clean_reason(reason: str | None) -> str:
    """Lý do đã chuẩn hóa. Thiếu, rỗng hay chỉ có khoảng trắng: 422 `REASON_REQUIRED`;
    quá 500 ký tự hay có ký tự NUL: 422 `VALIDATION_ERROR` ở trường `reason`."""
    reason = account_rules.normalize_reason(reason)
    if not reason:
        raise DomainError(
            ErrorCode.REASON_REQUIRED,
            fields={account_rules.REASON: [ERROR_MESSAGES[ErrorCode.REASON_REQUIRED]]},
        )
    if errors := account_rules.check_reason(reason):
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={account_rules.REASON: errors},
        )
    return reason


# Hành động allauth đếm lần đăng nhập sai (ACCOUNT_RATE_LIMITS, NFR-15).
LOGIN_FAILED_ACTION = "login_failed"


def _clear_login_failures(username: str) -> None:
    """Xóa bộ đếm đăng nhập sai theo tên đăng nhập (các mức `.../key` của allauth
    `login_failed`); mức theo IP giữ nguyên. Khóa cache tính đúng như allauth
    (`DefaultAccountAdapter._get_login_attempts_cache_key`: "<domain site>:<tên đăng
    nhập chữ thường>"), cùng cách `adapters.login_lock_minutes` đọc."""
    key = f"{Site.objects.get_current().domain}:{username.lower()}"
    for rate in allauth_ratelimit.get_rates(
        app="allauth.account",
        action=LOGIN_FAILED_ACTION,
    ):
        if rate.per != "key":
            continue
        cache.delete(
            allauth_ratelimit.get_cache_key(
                None,  # type: ignore[arg-type] (mức theo key không đọc request)
                app="allauth.account",
                action=LOGIN_FAILED_ACTION,
                rate=rate,
                key=key,
            ),
        )


def _lock_account_row(account_id: int) -> User:
    """Khóa dòng user (kèm doanh nghiệp đã nạp); không có thì 404 `NOT_FOUND`."""
    user = (
        User.objects.select_for_update(of=("self",))
        .select_related("company")
        .filter(pk=account_id)
        .first()
    )
    if user is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    return user


def lock_account_core(actor: Actor, account_id: int, reason: str | None) -> AccountView:
    """Khóa tài khoản: `is_active` sai, giữ nguyên cờ phải đổi mật khẩu; hủy mọi phiên
    đang mở của tài khoản (request tiếp theo của người đó là 401).

    Thứ tự từ chối (không ghi gì): thiếu lý do thì 422 `REASON_REQUIRED`, lý do quá dài
    thì 422 `VALIDATION_ERROR` ở `reason`; không có tài khoản thì 404; đã khóa thì 409
    `INVALID_TRANSITION`; Điều độ/Quản trị cuối cùng còn hoạt động thì 409
    `LAST_ACTIVE_ADMIN`.

    Khóa dòng user trước, khóa `(ADMIN_SET, 0)` sau cùng (AD-17) rồi mới đếm lại, nên
    hai yêu cầu đồng thời khóa hai quản trị cuối cùng chỉ một yêu cầu qua. Thành công
    thì `version` + 1 và ghi `USER_LOCK` kèm lý do.
    """
    require_transaction()
    reason = _clean_reason(reason)
    user = _lock_account_row(account_id)
    if not user.is_active:
        raise DomainError(ErrorCode.INVALID_TRANSITION)
    if account_rules.locks_admin(Role(user.role)):
        _refuse_if_last_active_admin(user, account_rules.LOCK_LAST_ACTIVE_ADMIN)

    user.is_active = False
    user.version += 1
    user.save(update_fields=["is_active", "version"])
    # Xóa dòng phiên sau khóa ADMIN_SET vẫn không tạo vòng chờ: dòng phiên chỉ bị chính
    # request của phiên đó ghi, bằng một câu lệnh ngắn không chờ khóa nào khác.
    common_services.end_user_sessions(user.pk)
    audit_services.record(
        actor,
        action=ACTION_USER_LOCK,
        object_type=AUDIT_OBJECT_USER,
        object_id=user.pk,
        object_code=user.username,
        before=account_rules.active_audit(is_active=True),
        after=account_rules.active_audit(is_active=False),
        reason=reason,
    )
    return _view(user, _active_admin_count())


@entrypoint
def lock_account(actor: Actor, account_id: int, reason: str | None) -> AccountView:
    """Vỏ `@entrypoint` của `lock_account_core` (POST /api/accounts/{id}/lock)."""
    return lock_account_core(actor, account_id, reason)


def unlock_account_core(
    actor: Actor,
    account_id: int,
    reason: str | None,
) -> AccountView:
    """Mở khóa: `is_active` đúng, tức về đúng trạng thái trước khi khóa (còn cờ phải đổi
    mật khẩu thì vẫn "Chờ đổi mật khẩu"). Phiên nào còn lại của tài khoản bị xóa, phải
    đăng nhập lại.

    Thứ tự từ chối (không ghi gì): lý do như `lock_account_core`; không có tài khoản
    thì 404; chưa khóa thì 409 `INVALID_TRANSITION`. Thành công thì `version` + 1 và
    ghi `USER_UNLOCK` kèm lý do.
    """
    require_transaction()
    reason = _clean_reason(reason)
    user = _lock_account_row(account_id)
    if user.is_active:
        raise DomainError(ErrorCode.INVALID_TRANSITION)

    # Xóa cả phiên tạo đúng lúc đang khóa (lần đăng nhập đã xác thực trước khi khóa
    # commit, lưu phiên sau lần xóa của khóa), để mở khóa không làm phiên nào sống lại.
    common_services.end_user_sessions(user.pk)
    user.is_active = True
    user.version += 1
    user.save(update_fields=["is_active", "version"])
    audit_services.record(
        actor,
        action=ACTION_USER_UNLOCK,
        object_type=AUDIT_OBJECT_USER,
        object_id=user.pk,
        object_code=user.username,
        before=account_rules.active_audit(is_active=False),
        after=account_rules.active_audit(is_active=True),
        reason=reason,
    )
    return _view(user, _active_admin_count())


@entrypoint
def unlock_account(actor: Actor, account_id: int, reason: str | None) -> AccountView:
    """Vỏ `@entrypoint` của `unlock_account_core` (POST /api/accounts/{id}/unlock)."""
    return unlock_account_core(actor, account_id, reason)


def reset_account_password_core(
    actor: Actor,
    account_id: int,
    reason: str = "",
) -> PasswordResetAccount:
    """Đặt lại mật khẩu: sinh mật khẩu tạm mới (cùng luật lúc tạo), bật cờ phải đổi mật
    khẩu, hủy mọi phiên đang mở; mật khẩu cũ hết hiệu lực. Không cần lý do: API không
    gửi `reason`; lệnh đặt lại khẩn cấp truyền lý do cố định để ghi vào nhật ký.

    Làm được cả khi tài khoản đang khóa, và không mở khóa. Không có tài khoản thì 404.
    Điều độ/Quản trị cuối cùng còn hoạt động tự đặt lại của chính mình thì 409
    `LAST_ACTIVE_ADMIN` (mất phản hồi thì không còn ai đăng nhập được); kiểm theo cùng
    thứ tự khóa: dòng user, rồi `(ADMIN_SET, 0)`, rồi đếm lại. Quản trị khác vẫn tự
    đặt lại được.

    Mật khẩu tạm chỉ trả trong kết quả, chỉ lưu băm. Thành công thì `version` + 1, ghi
    `USER_PASSWORD_RESET` (`after` chỉ có cờ, không mật khẩu), và sau khi commit xóa bộ
    đếm đăng nhập sai theo tên đăng nhập, để người đang bị khóa tạm vì nhập sai nhiều
    lần đăng nhập được ngay bằng mật khẩu tạm.
    """
    require_transaction()
    user = _lock_account_row(account_id)
    if account_rules.resets_own_admin_password(
        actor_id=actor.id,
        account_id=user.pk,
        role=Role(user.role),
    ):
        _refuse_if_last_active_admin(user, account_rules.RESET_OWN_LAST_ACTIVE_ADMIN)
    temporary_password = passwords.generate_temporary_password(
        min_length=settings.PASSWORD_MIN_LENGTH,
    )
    user.set_password(temporary_password)
    user.must_change_password = True
    user.version += 1
    user.save(update_fields=["password", "must_change_password", "version"])
    common_services.end_user_sessions(user.pk)
    audit_services.record(
        actor,
        action=ACTION_USER_PASSWORD_RESET,
        object_type=AUDIT_OBJECT_USER,
        object_id=user.pk,
        object_code=user.username,
        after=account_rules.password_reset_audit(
            must_change_password=user.must_change_password,
        ),
        reason=reason,
    )
    username = user.username
    transaction.on_commit(lambda: _clear_login_failures(username))
    return PasswordResetAccount(
        **_view_fields(user, _active_admin_count()),
        temporary_password=temporary_password,
    )


@entrypoint
def reset_account_password(actor: Actor, account_id: int) -> PasswordResetAccount:
    """Vỏ `@entrypoint` của `reset_account_password_core`
    (POST /api/accounts/{id}/reset-password)."""
    return reset_account_password_core(actor, account_id)


# ---------------------------------------------------------------------------
# Dữ liệu mẫu (lệnh `manage.py seed_demo`, story 1.9). Phần dữ liệu của `identity`
# nằm ở `identity/seed.py`; lệnh gom các phần rồi ghi trong một `@entrypoint`
# (`common.services.seed_demo`).
# ---------------------------------------------------------------------------

# Số tên đăng nhập nêu trong thông báo "CSDL đã có dữ liệu".
SEED_LISTED_USERNAMES = 5


def has_dispatcher_admin() -> bool:
    """Đã có ít nhất một Điều độ/Quản trị: điều kiện `ensure_root_admin_core` dùng để
    bỏ qua việc tạo tài khoản gốc. Chỉ đọc."""
    return User.objects.filter(role=Role.DISPATCHER_ADMIN).exists()


def seed_existing_data() -> list[str]:
    """Dữ liệu của `identity` đã có, mỗi mục một câu; rỗng là chưa có gì ngoài tài khoản
    gốc. Đếm mọi tài khoản ngoài tài khoản gốc, và mọi doanh nghiệp. Chỉ đọc.

    Tài khoản gốc ở đây là Điều độ/Quản trị có id nhỏ nhất. `ensure_root_admin_core`
    không đánh dấu tài khoản gốc, chỉ bỏ qua khi đã có Điều độ/Quản trị nào đó; trên
    CSDL mới, Điều độ/Quản trị đầu tiên chính là tài khoản gốc nó tạo. Nhật ký kiểm
    toán không được xét.
    """
    root_id = (
        User.objects.filter(role=Role.DISPATCHER_ADMIN)
        .order_by("pk")
        .values_list("pk", flat=True)
        .first()
    )
    others = User.objects.all()
    if root_id is not None:
        others = others.exclude(pk=root_id)
    found: list[str] = []
    if other_count := others.count():
        names = list(
            others.order_by("username").values_list("username", flat=True)[
                :SEED_LISTED_USERNAMES
            ],
        )
        more = ", …" if other_count > len(names) else ""
        found.append(
            f"{other_count} tài khoản ngoài tài khoản gốc ({', '.join(names)}{more})",
        )
    if company_count := Company.objects.count():
        found.append(f"{company_count} doanh nghiệp")
    return found


def create_seed_account_core(
    actor: Actor,
    new: account_rules.NewAccount,
    *,
    password: str,
    reason: str,
) -> AccountView:
    """Tạo một tài khoản dữ liệu mẫu: cùng luật và cùng nhật ký `USER_CREATE` như
    `create_account_core`, nhưng mật khẩu cho trước và không bật cờ phải đổi mật khẩu
    (tài khoản demo được miễn cờ, quyết định 17/11/2026). Nhật ký ghi `reason`, không
    chứa mật khẩu. Mật khẩu chỉ lưu băm.

    Dữ liệu sai hoặc trùng (cả trùng do ghi đồng thời) thì 422 `VALIDATION_ERROR`,
    message nêu tài khoản mẫu nào. Trùng tên đăng nhập (thường với tài khoản gốc) thì
    message nêu cách sửa (đổi MIS_ROOT_USERNAME) và không kèm lỗi theo trường; lỗi khác
    giữ lỗi theo trường. Transaction của lệnh rollback nên không còn tài khoản mẫu nào.
    """
    require_transaction()
    try:
        checked = _checked_new_account(new)
        user = _insert_account(checked, password=password, must_change_password=False)
    except DomainError as error:
        username_errors = error.fields.get(account_rules.USERNAME, [])
        if account_rules.USERNAME_TAKEN in username_errors:
            raise DomainError(
                error.code,
                message=account_rules.SEED_USERNAME_TAKEN.format(username=new.username),
            ) from error
        raise DomainError(
            error.code,
            message=account_rules.SEED_ACCOUNT_INVALID.format(username=new.username),
            fields=error.fields,
        ) from error
    _record_user_create(actor, user, checked, reason=reason)
    return _view(user, _active_admin_count())


def create_simulated_account_core(
    actor: Actor,
    new: account_rules.NewAccount,
    *,
    reason: str,
) -> AccountView:
    """Tạo một tài khoản giả lập cho lệnh nạp lịch sử (story 8.7 phần B; vd. Lái RTG
    được phân công ca trong lịch sử): cùng luật và cùng nhật ký `USER_CREATE` như
    `create_account_core` (nhật ký ghi `reason`), nhưng mật khẩu không dùng được
    (`set_unusable_password`: không ai đăng nhập được bằng tài khoản này) và không bật
    cờ phải đổi mật khẩu. Dữ liệu sai hoặc trùng: 422 `VALIDATION_ERROR` theo trường,
    không tạo gì."""
    require_transaction()
    checked = _checked_new_account(new)
    user = _insert_account(checked, password=None, must_change_password=False)
    _record_user_create(actor, user, checked, reason=reason)
    return _view(user, _active_admin_count())


@entrypoint
def create_simulated_account(
    actor: Actor,
    new: account_rules.NewAccount,
    *,
    reason: str,
) -> AccountView:
    """Vỏ `@entrypoint` của `create_simulated_account_core` (lệnh nạp lịch sử)."""
    return create_simulated_account_core(actor, new, reason=reason)


# ---------------------------------------------------------------------------
# Đặt lại mật khẩu khẩn cấp (FR-23; story 1.9): chỉ bằng lệnh `manage.py
# emergency_reset_password`, không có API.
# ---------------------------------------------------------------------------


def emergency_reset_password_core(actor: Actor, username: str) -> PasswordResetAccount:
    """Lối cứu khi không còn Điều độ/Quản trị nào đăng nhập được: đặt lại mật khẩu của
    một Điều độ/Quản trị đang mở khóa.

    Tìm tên đăng nhập không phân biệt hoa thường, như lúc đăng nhập và lúc kiểm trùng.
    Tên trùng nhau khi bỏ hoa thường chỉ có thể do ghi không qua services (admin,
    createsuperuser): khi đó lấy tài khoản ghi đúng chữ, không có thì từ chối.

    Thứ tự từ chối (không đổi gì): không có tài khoản thì 404 `NOT_FOUND`; nhiều tài
    khoản khớp thì 422 `VALIDATION_ERROR`; không phải Điều độ/Quản trị thì 422
    `VALIDATION_ERROR`; đang khóa thì 409 `INVALID_TRANSITION` (lệnh không tự mở khóa).
    Message nêu tên đăng nhập.

    Còn lại làm đúng như `reset_account_password_core`: mật khẩu tạm mới, bật cờ phải
    đổi mật khẩu, hủy mọi phiên, ghi `USER_PASSWORD_RESET` (tác nhân là `actor`, lý do
    `EMERGENCY_RESET_REASON`), xóa bộ đếm khóa tạm sau commit. Lệnh gọi với tác nhân
    SYSTEM (không có id), nên luật "quản trị cuối tự đặt lại" không áp: đặt lại được cả
    Điều độ/Quản trị cuối cùng.
    """
    require_transaction()
    matches = list(
        User.objects.select_for_update(of=("self",))
        .filter(username__iexact=username)
        .order_by("pk")[:2],
    )
    if len(matches) > 1:
        matches = [user for user in matches if user.username == username]
        if len(matches) != 1:
            raise DomainError(
                ErrorCode.VALIDATION_ERROR,
                message=account_rules.EMERGENCY_RESET_AMBIGUOUS.format(
                    username=username,
                ),
            )
    user = matches[0] if matches else None
    if user is None:
        raise DomainError(
            ErrorCode.NOT_FOUND,
            message=account_rules.EMERGENCY_RESET_NOT_FOUND.format(username=username),
        )
    if Role(user.role) != Role.DISPATCHER_ADMIN:
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            message=account_rules.EMERGENCY_RESET_NOT_ADMIN.format(
                username=user.username,
            ),
        )
    if not user.is_active:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            message=account_rules.EMERGENCY_RESET_LOCKED.format(username=user.username),
        )
    return reset_account_password_core(
        actor,
        user.pk,
        reason=account_rules.EMERGENCY_RESET_REASON,
    )


@entrypoint
def emergency_reset_password(actor: Actor, username: str) -> PasswordResetAccount:
    """Vỏ `@entrypoint` của `emergency_reset_password_core` (lệnh
    `emergency_reset_password`)."""
    return emergency_reset_password_core(actor, username)


# ---------------------------------------------------------------------------
# API key cho hệ thống ngoài (AD-16, FR-28; story 7.1). Cấp và thu hồi chỉ Điều độ/Quản
# trị (ma trận quyền). Chuỗi key chỉ có trong kết quả cấp, không lưu, không ghi log hay
# nhật ký; CSDL và nhật ký không có cả digest.
# ---------------------------------------------------------------------------

AUDIT_OBJECT_API_KEY = "ApiKey"
ACTION_API_KEY_ISSUE = "API_KEY_ISSUE"
ACTION_API_KEY_REVOKE = "API_KEY_REVOKE"
# Khóa advisory của việc cấp key: `(API_KEY_ISSUE, 0)`.
API_KEY_ISSUE_KEY = 0
# `last_used_at` của một key được ghi tối đa một lần trong chừng này giây.
API_KEY_LAST_USED_INTERVAL = timedelta(seconds=60)


@dataclass(frozen=True, slots=True)
class ApiKeyCreator:
    id: int
    username: str


@dataclass(frozen=True, slots=True)
class ApiKeyView:
    """Một API key trên màn D12 (không có chuỗi key, không có digest)."""

    id: int
    scope: ExtScope
    prefix: str
    created_at: datetime
    created_by: ApiKeyCreator
    last_used_at: datetime | None
    revoked_at: datetime | None
    status: api_key_rules.ApiKeyStatus


@dataclass(frozen=True, slots=True)
class IssuedApiKey(ApiKeyView):
    """Key vừa cấp, kèm chuỗi key (chỉ có ở kết quả cấp, không lưu)."""

    # Không vào repr, để chuỗi key không lọt vào log hay traceback.
    key: str = field(repr=False)


def _api_key_view_fields(api_key: ApiKey) -> dict[str, Any]:
    return {
        "id": api_key.pk,
        "scope": ExtScope(api_key.scope),
        "prefix": api_key.prefix,
        "created_at": api_key.created_at,
        "created_by": ApiKeyCreator(
            id=api_key.created_by.pk,
            username=api_key.created_by.username,
        ),
        "last_used_at": api_key.last_used_at,
        "revoked_at": api_key.revoked_at,
        "status": api_key_rules.status_of(revoked=api_key.revoked_at is not None),
    }


def _api_key_view(api_key: ApiKey) -> ApiKeyView:
    return ApiKeyView(**_api_key_view_fields(api_key))


def list_api_keys() -> list[ApiKeyView]:
    """Mọi API key (cả đã thu hồi), mới cấp trước. Chỉ đọc."""
    keys = ApiKey.objects.select_related("created_by").order_by("-created_at", "-pk")
    return [_api_key_view(api_key) for api_key in keys]


def issue_api_key_core(actor: Actor, scope: ExtScope) -> IssuedApiKey:
    """Cấp key mới cho phạm vi `scope`; trả chuỗi key đúng một lần.

    Lấy khóa `(API_KEY_ISSUE, 0)` rồi mới kiểm, nên hai lần cấp đồng thời đi lần lượt.
    Phạm vi đã có key chưa thu hồi thì 409 `INVALID_TRANSITION` (không ghi gì); ràng
    buộc duy nhất của CSDL quy về cùng lỗi. Thành công thì ghi `API_KEY_ISSUE` (phạm vi,
    prefix, trạng thái; không chuỗi key, không digest).
    """
    require_transaction()
    scope = ExtScope(scope)
    advisory_xact_lock(LockNamespace.API_KEY_ISSUE, API_KEY_ISSUE_KEY)
    taken = DomainError(
        ErrorCode.INVALID_TRANSITION,
        message=api_key_rules.scope_taken_message(scope),
    )
    if ApiKey.objects.filter(scope=scope, revoked_at__isnull=True).exists():
        raise taken
    key = api_key_rules.generate_key()
    try:
        with transaction.atomic():
            api_key = ApiKey.objects.create(
                scope=scope,
                prefix=api_key_rules.public_prefix(key),
                digest=api_key_rules.digest(key),
                created_by_id=actor.id,
            )
    except IntegrityError as error:
        diag = getattr(error.__cause__, "diag", None)
        constraint = getattr(diag, "constraint_name", None)
        if (
            sqlstate(error) == UNIQUE_VIOLATION
            and constraint == API_KEY_ONE_ACTIVE_PER_SCOPE
        ):
            raise taken from error
        raise
    audit_services.record(
        actor,
        action=ACTION_API_KEY_ISSUE,
        object_type=AUDIT_OBJECT_API_KEY,
        object_id=api_key.pk,
        object_code=api_key.prefix,
        after=api_key_rules.audit_values(
            scope,
            api_key.prefix,
            api_key_rules.ApiKeyStatus.ACTIVE,
        ),
    )
    api_key = ApiKey.objects.select_related("created_by").get(pk=api_key.pk)
    return IssuedApiKey(**_api_key_view_fields(api_key), key=key)


@entrypoint
def issue_api_key(actor: Actor, scope: ExtScope) -> IssuedApiKey:
    """Vỏ `@entrypoint` của `issue_api_key_core` (POST /api/api-keys)."""
    return issue_api_key_core(actor, scope)


def revoke_api_key_core(actor: Actor, key_id: int) -> ApiKeyView:
    """Thu hồi key: request ngoài kế tiếp dùng key này nhận 401 (`resolve_api_key` không
    cache). Khóa dòng key; không có thì 404, đã thu hồi thì 409 `INVALID_TRANSITION`.
    Thành công thì ghi `API_KEY_REVOKE` (trạng thái ACTIVE -> REVOKED)."""
    require_transaction()
    api_key = (
        ApiKey.objects.select_for_update(of=("self",))
        .select_related("created_by")
        .filter(pk=key_id)
        .first()
    )
    if api_key is None:
        raise DomainError(ErrorCode.NOT_FOUND)
    if api_key.revoked_at is not None:
        raise DomainError(
            ErrorCode.INVALID_TRANSITION,
            message=api_key_rules.already_revoked_message(api_key.prefix),
        )
    api_key.revoked_at = clock.now()
    api_key.revoked_by_id = actor.id
    api_key.save(update_fields=["revoked_at", "revoked_by"])
    audit_services.record(
        actor,
        action=ACTION_API_KEY_REVOKE,
        object_type=AUDIT_OBJECT_API_KEY,
        object_id=api_key.pk,
        object_code=api_key.prefix,
        before=api_key_rules.audit_values(
            api_key.scope,
            api_key.prefix,
            api_key_rules.ApiKeyStatus.ACTIVE,
        ),
        after=api_key_rules.audit_values(
            api_key.scope,
            api_key.prefix,
            api_key_rules.ApiKeyStatus.REVOKED,
        ),
    )
    return _api_key_view(api_key)


@entrypoint
def revoke_api_key(actor: Actor, key_id: int) -> ApiKeyView:
    """Vỏ `@entrypoint` của `revoke_api_key_core` (POST /api/api-keys/{id}/revoke)."""
    return revoke_api_key_core(actor, key_id)


def resolve_api_key(raw: str) -> ResolvedApiKey | None:
    """Key của một request API ngoài (`ApiKeyAuth`, `config/api_ext.py`).

    Sai định dạng, không có hay đã thu hồi thì None (401). Không cache: thu hồi có hiệu
    lực ngay ở request kế tiếp. Không chạy trong `@entrypoint`: chỉ đọc, cộng một UPDATE
    có điều kiện ghi `last_used_at` tối đa mỗi 60 giây cho mỗi key (không phải thay đổi
    nghiệp vụ, không ghi nhật ký).
    """
    if not api_key_rules.is_well_formed(raw):
        return None
    digest = api_key_rules.digest(raw)
    row = (
        ApiKey.objects.filter(digest=digest)
        .values("id", "scope", "prefix", "revoked_at", "last_used_at")
        .first()
    )
    # Key có 256 bit ngẫu nhiên: tra thẳng digest của nó (có index), không cần so chậm.
    if row is None or row["revoked_at"] is not None:
        return None
    now = clock.now()
    stale_before = now - API_KEY_LAST_USED_INTERVAL
    last_used_at = row["last_used_at"]
    if last_used_at is None or last_used_at < stale_before:
        # Điều kiện lặp lại trong UPDATE: nhiều request cùng lúc chỉ một câu ghi được.
        ApiKey.objects.filter(pk=row["id"]).filter(
            Q(last_used_at__isnull=True) | Q(last_used_at__lt=stale_before),
        ).update(last_used_at=now)
    return ResolvedApiKey(id=row["id"], scope=row["scope"], prefix=row["prefix"])
