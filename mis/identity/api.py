"""Lớp api của `identity`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

from django.contrib.auth import logout
from django.contrib.auth import update_session_auth_hash
from ninja import Query
from ninja import Router
from ninja import Status

from mis.common.actors import user_actor
from mis.common.api import IdempotencyKeyHeader
from mis.common.api import idempotency
from mis.identity import services
from mis.identity.rules.accounts import AccountChanges
from mis.identity.rules.accounts import CompanyChanges
from mis.identity.rules.accounts import CompanyData
from mis.identity.rules.accounts import NewAccount
from mis.identity.schemas import AccountCreatedOut
from mis.identity.schemas import AccountCreateIn
from mis.identity.schemas import AccountIdPath
from mis.identity.schemas import AccountListQuery
from mis.identity.schemas import AccountOut
from mis.identity.schemas import AccountPageOut
from mis.identity.schemas import AccountPasswordResetOut
from mis.identity.schemas import AccountReasonIn
from mis.identity.schemas import AccountUpdateIn
from mis.identity.schemas import ApiKeyIdPath
from mis.identity.schemas import ApiKeyIssuedOut
from mis.identity.schemas import ApiKeyIssueIn
from mis.identity.schemas import ApiKeyOut
from mis.identity.schemas import InitialPasswordIn

if TYPE_CHECKING:
    from mis.common.idempotency import Reply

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


# ---------------------------------------------------------------------------
# Khóa, mở khóa, đặt lại mật khẩu (FR-23; story 1.8). Bắt buộc header
# `Idempotency-Key` (AD-26): gửi lại cùng key, cùng body thì nhận lại đúng phản hồi đã
# lưu, thao tác không chạy lần hai.
# ---------------------------------------------------------------------------


def _account_body(account: services.AccountView) -> dict[str, Any]:
    """Body JSON của `AccountOut` (lưu được vào CSDL cho lần gửi lại)."""
    return AccountOut.model_validate(account).model_dump(mode="json")


def _reset_body(account: services.PasswordResetAccount) -> dict[str, Any]:
    return {
        **_account_body(account),
        "temporary_password": account.temporary_password,
        "replayed": False,
    }


def _reset_replay_body(account: services.PasswordResetAccount) -> dict[str, Any]:
    """Phản hồi lưu cho lần gửi lại: không có mật khẩu tạm (CSDL chỉ giữ bản băm)."""
    return {**_account_body(account), "temporary_password": None, "replayed": True}


def _logout_if_own_account(request, account_id: int, reply: Reply) -> None:
    """Tự khóa hay tự đặt lại mật khẩu: service vừa xóa mọi phiên của chính người gọi,
    nên đăng xuất luôn phiên của request này (xóa cookie), không để cuối request lưu lại
    một phiên đã bị xóa."""
    if not reply.replayed and request.user.pk == account_id:
        logout(request)


@router.post(
    "/accounts/{account_id}/lock",
    response=AccountOut,
    operation_id="lock_account",
    tags=["accounts"],
)
def lock_account(
    request,
    account_id: AccountIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: AccountReasonIn | None = None,
):
    """Khóa tài khoản (kèm lý do): người đó bị đăng xuất ngay và không đăng nhập được
    tới khi mở khóa.

    Thiếu lý do: 422 REASON_REQUIRED. Đã khóa: 409 INVALID_TRANSITION. Điều độ/Quản trị
    cuối cùng còn hoạt động: 409 LAST_ACTIVE_ADMIN. Không có tài khoản: 404.
    """
    reply = services.lock_account.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=account_id,
            body=_account_body,
        ),
        user_actor(request.user),
        account_id,
        None if payload is None else payload.reason,
    )
    _logout_if_own_account(request, account_id, reply)
    return Status(reply.status, reply.body)


@router.post(
    "/accounts/{account_id}/unlock",
    response=AccountOut,
    operation_id="unlock_account",
    tags=["accounts"],
)
def unlock_account(
    request,
    account_id: AccountIdPath,
    idempotency_key: IdempotencyKeyHeader,
    payload: AccountReasonIn | None = None,
):
    """Mở khóa tài khoản (kèm lý do): về đúng trạng thái trước khi khóa.

    Thiếu lý do: 422 REASON_REQUIRED. Chưa khóa: 409 INVALID_TRANSITION. Không có tài
    khoản: 404.
    """
    reply = services.unlock_account.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=account_id,
            body=_account_body,
        ),
        user_actor(request.user),
        account_id,
        None if payload is None else payload.reason,
    )
    return Status(reply.status, reply.body)


@router.post(
    "/accounts/{account_id}/reset-password",
    response=AccountPasswordResetOut,
    operation_id="reset_account_password",
    tags=["accounts"],
)
def reset_account_password(
    request,
    account_id: AccountIdPath,
    idempotency_key: IdempotencyKeyHeader,
):
    """Đặt lại mật khẩu (không cần lý do): trả mật khẩu tạm mới đúng một lần, bật cờ
    phải đổi mật khẩu, đăng xuất người đó ngay. Làm được cả khi tài khoản đang khóa
    (không mở khóa). Điều độ/Quản trị cuối cùng còn hoạt động tự đặt lại của chính mình:
    409 LAST_ACTIVE_ADMIN. Không có tài khoản: 404.
    """
    reply = services.reset_account_password.idempotent(
        idempotency(
            request,
            idempotency_key,
            None,
            target=account_id,
            body=_reset_body,
            replay_body=_reset_replay_body,
        ),
        user_actor(request.user),
        account_id,
    )
    _logout_if_own_account(request, account_id, reply)
    return Status(reply.status, reply.body)


# ---------------------------------------------------------------------------
# API key cho hệ thống ngoài (FR-28; story 7.1). Chỉ Điều độ/Quản trị (ma trận quyền).
# Cấp và thu hồi bắt buộc header `Idempotency-Key` (AD-26).
# ---------------------------------------------------------------------------

# `target` của Idempotency-Key khi cấp key: chưa có id key.
NEW_API_KEY_TARGET = 0


def _api_key_body(api_key: services.ApiKeyView) -> dict[str, Any]:
    """Body JSON của `ApiKeyOut` (lưu được vào CSDL cho lần gửi lại)."""
    return ApiKeyOut.model_validate(api_key).model_dump(mode="json")


def _issued_body(api_key: services.IssuedApiKey) -> dict[str, Any]:
    return {**_api_key_body(api_key), "key": api_key.key, "replayed": False}


def _issued_replay_body(api_key: services.IssuedApiKey) -> dict[str, Any]:
    """Phản hồi lưu cho lần gửi lại: không có chuỗi key (CSDL chỉ giữ bản băm)."""
    return {**_api_key_body(api_key), "key": None, "replayed": True}


@router.get(
    "/api-keys",
    response=list[ApiKeyOut],
    operation_id="list_api_keys",
    tags=["api-keys"],
)
def list_api_keys(request):
    """Mọi API key (cả đã thu hồi), mới cấp trước. Không có chuỗi key."""
    return services.list_api_keys()


@router.post(
    "/api-keys",
    response={HTTPStatus.CREATED: ApiKeyIssuedOut},
    operation_id="issue_api_key",
    tags=["api-keys"],
)
def issue_api_key(
    request,
    idempotency_key: IdempotencyKeyHeader,
    payload: ApiKeyIssueIn,
):
    """Cấp key cho một hệ thống (optimizer, ai, unity); trả 201 kèm chuỗi key đúng một
    lần. Phạm vi đã có key đang hoạt động: 409 INVALID_TRANSITION (thu hồi key hiện tại
    trước). Gửi lại cùng Idempotency-Key: phản hồi đã lưu, `key` null."""
    reply = services.issue_api_key.idempotent(
        idempotency(
            request,
            idempotency_key,
            payload,
            target=NEW_API_KEY_TARGET,
            body=_issued_body,
            replay_body=_issued_replay_body,
            status=HTTPStatus.CREATED,
        ),
        user_actor(request.user),
        payload.scope,
    )
    return Status(reply.status, reply.body)


@router.post(
    "/api-keys/{api_key_id}/revoke",
    response=ApiKeyOut,
    operation_id="revoke_api_key",
    tags=["api-keys"],
)
def revoke_api_key(
    request,
    api_key_id: ApiKeyIdPath,
    idempotency_key: IdempotencyKeyHeader,
):
    """Thu hồi key: request API ngoài kế tiếp dùng key này nhận 401. Đã thu hồi: 409
    INVALID_TRANSITION. Không có key: 404."""
    reply = services.revoke_api_key.idempotent(
        idempotency(
            request,
            idempotency_key,
            None,
            target=api_key_id,
            body=_api_key_body,
        ),
        user_actor(request.user),
        api_key_id,
    )
    return Status(reply.status, reply.body)
