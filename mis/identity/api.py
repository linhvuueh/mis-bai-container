"""Lớp api của `identity`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from http import HTTPStatus

from django.contrib.auth import update_session_auth_hash
from ninja import Query
from ninja import Router
from ninja import Status

from mis.common.actors import user_actor
from mis.identity import services
from mis.identity.rules.accounts import AccountChanges
from mis.identity.rules.accounts import CompanyChanges
from mis.identity.rules.accounts import CompanyData
from mis.identity.rules.accounts import NewAccount
from mis.identity.schemas import AccountCreatedOut
from mis.identity.schemas import AccountCreateIn
from mis.identity.schemas import AccountListQuery
from mis.identity.schemas import AccountOut
from mis.identity.schemas import AccountPageOut
from mis.identity.schemas import AccountUpdateIn
from mis.identity.schemas import InitialPasswordIn

router = Router(tags=["password"])


@router.post(
    "/password/initial",
    response={HTTPStatus.NO_CONTENT: None},
    operation_id="set_initial_password",
)
def set_initial_password(request, payload: InitialPasswordIn):
    """Đặt mật khẩu mới ở lần đăng nhập đầu (chỉ khi tài khoản còn cờ phải đổi).

    Lưu xong thì cờ tắt; phiên này vẫn dùng được, các phiên khác của tài khoản bị hủy.
    """
    user = services.set_initial_password(
        user_actor(request.user),
        new_password=payload.new_password,
        new_password_confirm=payload.new_password_confirm,
    )
    # Hash phiên đổi theo mật khẩu: ghi hash mới vào phiên này để không bị đăng xuất.
    update_session_auth_hash(request, user)
    return Status(HTTPStatus.NO_CONTENT, None)


# ---------------------------------------------------------------------------
# Tài khoản (FR-22, FR-23; story 1.7). Chỉ Điều độ/Quản trị (ma trận quyền).
# ---------------------------------------------------------------------------


@router.get(
    "/accounts",
    response=AccountPageOut,
    operation_id="list_accounts",
    tags=["accounts"],
)
def list_accounts(request, query: Query[AccountListQuery]):
    """Danh sách tài khoản, sắp theo tên đăng nhập, phân trang `limit`/`offset`."""
    return services.list_accounts(limit=query.limit, offset=query.offset)


@router.get(
    "/accounts/{account_id}",
    response=AccountOut,
    operation_id="get_account",
    tags=["accounts"],
)
def get_account(request, account_id: int):
    """Một tài khoản; không có thì 404 NOT_FOUND."""
    return services.get_account(account_id)


@router.post(
    "/accounts",
    response={HTTPStatus.CREATED: AccountCreatedOut},
    operation_id="create_account",
    tags=["accounts"],
)
def create_account(request, payload: AccountCreateIn):
    """Tạo tài khoản (mang cờ phải đổi mật khẩu); trả mật khẩu tạm đúng một lần.

    Dữ liệu sai hoặc trùng (tên đăng nhập, mã số thuế) là 422 VALIDATION_ERROR theo
    trường.
    """
    company = payload.company
    new = NewAccount(
        username=payload.username,
        role=payload.role,
        name=payload.name,
        company=None
        if company is None
        else CompanyData(
            name=company.name,
            tax_code=company.tax_code,
            contact_person=company.contact_person,
            contact_phone=company.contact_phone,
        ),
    )
    created = services.create_account(user_actor(request.user), new)
    return Status(HTTPStatus.CREATED, created)


@router.patch(
    "/accounts/{account_id}",
    response=AccountOut,
    operation_id="update_account",
    tags=["accounts"],
)
def update_account(request, account_id: int, payload: AccountUpdateIn):
    """Sửa họ tên, vai trò, thông tin doanh nghiệp (kèm `version`); không cần lý do.

    `version` cũ: 409 STALE_VERSION. Hạ vai trò Điều độ/Quản trị cuối cùng còn hoạt
    động: 409 LAST_ACTIVE_ADMIN. Không có gì thay đổi: 200, `version` giữ nguyên.
    """
    company = payload.company
    changes = AccountChanges(
        version=payload.version,
        name=payload.name,
        role=payload.role,
        company=None
        if company is None
        else CompanyChanges(
            name=company.name,
            tax_code=company.tax_code,
            contact_person=company.contact_person,
            contact_phone=company.contact_phone,
        ),
    )
    return services.update_account(user_actor(request.user), account_id, changes)
