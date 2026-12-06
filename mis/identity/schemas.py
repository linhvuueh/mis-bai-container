"""Schema vào/ra của API `identity` (JSON snake_case, enum chữ HOA).

Nghĩa của trường ghi trong `description` để OpenAPI và client sinh ra mang theo. Luật
định dạng (tên đăng nhập, mã số thuế, số điện thoại, độ dài) kiểm ở
`identity/rules/accounts.py`, lỗi theo trường dạng `company.tax_code`.
"""

from datetime import datetime

from ninja import Field
from ninja import P
from ninja import PathEx
from ninja import Schema

from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import MAX_LIMIT
from mis.common.roles import Role
from mis.common.scopes import ExtScope
from mis.identity.rules.accounts import AccountStatus
from mis.identity.rules.api_keys import ApiKeyStatus

MAX_OFFSET = 2**63 - 1 - MAX_LIMIT

# Id tài khoản trong đường dẫn của khóa, mở khóa, đặt lại: số dương vừa bigint của
# PostgreSQL. Ngoài khoảng thì 422 (không 500), nên `route` của Idempotency-Key luôn
# ngắn.
MAX_ACCOUNT_ID = 2**63 - 1
AccountIdPath = PathEx[int, P(ge=1, le=MAX_ACCOUNT_ID)]
# Id API key trong đường dẫn của thu hồi (story 7.1): cùng khoảng.
ApiKeyIdPath = PathEx[int, P(ge=1, le=MAX_ACCOUNT_ID)]


class InitialPasswordIn(Schema):
    """Bước "Đặt mật khẩu mới" ở lần đăng nhập đầu: hai ô, không hỏi mật khẩu tạm."""

    new_password: str
    new_password_confirm: str


# ---------------------------------------------------------------------------
# Tài khoản (story 1.7).
# ---------------------------------------------------------------------------


class CompanyIn(Schema):
    """Doanh nghiệp của tài khoản Khách hàng; bốn trường đều bắt buộc."""

    name: str = Field(description="Tên doanh nghiệp; cũng là tên của tài khoản.")
    tax_code: str = Field(
        description=(
            "Mã số thuế: 10 chữ số, hoặc 10 chữ số + `-` + 3 chữ số; duy nhất."
        ),
    )
    contact_person: str = Field(description="Người liên hệ.")
    contact_phone: str = Field(
        description=(
            "Số điện thoại liên hệ: chỉ chữ số, khoảng trắng, `+`, `.`; có 9 đến 15 "
            "chữ số."
        ),
    )


class CompanyPatchIn(Schema):
    """Các trường doanh nghiệp muốn sửa; bỏ qua (hoặc null) là giữ nguyên."""

    name: str | None = None
    tax_code: str | None = None
    contact_person: str | None = None
    contact_phone: str | None = None


class AccountCreateIn(Schema):
    username: str = Field(
        description=(
            "Tên đăng nhập: 3 đến 30 ký tự, chữ thường không dấu, số, `.`, `_`, `-`, "
            "bắt đầu bằng chữ; duy nhất; không sửa được sau khi tạo."
        ),
    )
    role: Role
    name: str | None = Field(
        None,
        description=(
            "Họ tên, bắt buộc với nhân viên. Khách hàng không gửi: tên tài khoản là "
            "tên doanh nghiệp."
        ),
    )
    company: CompanyIn | None = Field(
        None,
        description="Bắt buộc với Khách hàng (`role` CUSTOMER); nhân viên không gửi.",
    )


class AccountUpdateIn(Schema):
    """Sửa tài khoản: chỉ gửi trường muốn đổi. Không sửa được tên đăng nhập."""

    version: int = Field(
        description=(
            "`version` đọc được lần trước; khác bản hiện tại thì 409 STALE_VERSION."
        ),
    )
    name: str | None = Field(
        None,
        description="Họ tên của nhân viên. Tên của Khách hàng sửa ở `company.name`.",
    )
    role: Role | None = Field(
        None,
        description=(
            "Đổi được giữa các vai trò nhân viên; không đổi được giữa Khách hàng và "
            "nhân viên."
        ),
    )
    company: CompanyPatchIn | None = Field(
        None,
        description="Chỉ với tài khoản Khách hàng.",
    )


class AccountListQuery(Schema):
    """Tham số query của `GET /api/accounts`."""

    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    # Cận trên: `offset + limit` phải vừa bigint của PostgreSQL (vượt thì 422, không
    # 500).
    offset: int = Field(0, ge=0, le=MAX_OFFSET)


class CompanyOut(Schema):
    name: str
    tax_code: str
    contact_person: str
    contact_phone: str


class AccountOut(Schema):
    id: int
    username: str
    name: str = Field(
        description=(
            "Họ tên (Khách hàng: tên doanh nghiệp); chuỗi rỗng nếu tài khoản chưa có "
            "tên."
        ),
    )
    role: Role
    company: CompanyOut | None = Field(
        description="Doanh nghiệp của tài khoản Khách hàng; null với nhân viên.",
    )
    status: AccountStatus = Field(
        description=(
            "LOCKED nếu bị khóa; PENDING_PASSWORD_CHANGE nếu chưa đặt mật khẩu mới; "
            "còn lại ACTIVE."
        ),
    )
    last_login: datetime | None = Field(
        description="Lần đăng nhập cuối; null nếu chưa đăng nhập lần nào.",
    )
    version: int = Field(description="Gửi lại khi sửa (PATCH).")
    is_last_active_admin: bool = Field(
        description=(
            "Là Điều độ/Quản trị duy nhất còn hoạt động: không đổi được vai trò, không "
            "khóa được, và không tự đặt lại mật khẩu của chính mình được."
        ),
    )


class AccountCreatedOut(AccountOut):
    temporary_password: str = Field(
        description=(
            "Mật khẩu tạm, chỉ có ở phản hồi này (không lưu, không lấy lại được). "
            "Đăng nhập lần đầu phải đặt mật khẩu mới."
        ),
    )


class AccountPageOut(Schema):
    """Một trang tài khoản, sắp theo tên đăng nhập."""

    items: list[AccountOut]
    count: int = Field(description="Tổng số tài khoản (mọi trang).")


# ---------------------------------------------------------------------------
# Khóa, mở khóa, đặt lại mật khẩu (story 1.8).
# ---------------------------------------------------------------------------


class AccountReasonIn(Schema):
    """Body của khóa và mở khóa tài khoản. Không gửi body (hoặc body null) cũng là thiếu
    lý do: 422 REASON_REQUIRED."""

    # Không đặt ràng buộc ở schema: thiếu hay rỗng là 422 REASON_REQUIRED, quá dài là
    # 422 VALIDATION_ERROR ở `reason`, cả hai do services kiểm, sau bước giành
    # Idempotency-Key.
    reason: str | None = Field(
        None,
        description=(
            "Lý do, bắt buộc, tối đa 500 ký tự (bỏ khoảng trắng đầu/cuối); thiếu hoặc "
            "rỗng thì 422 REASON_REQUIRED. Ghi vào nhật ký kiểm toán."
        ),
    )


class AccountPasswordResetOut(AccountOut):
    temporary_password: str | None = Field(
        description=(
            "Mật khẩu tạm mới, chỉ có ở phản hồi đầu tiên (không lưu, không lấy lại "
            "được). Phản hồi gửi lại cùng Idempotency-Key có null: đặt lại lần nữa để "
            "có mật khẩu mới."
        ),
    )
    replayed: bool = Field(
        description=(
            "true nếu đây là phản hồi đã lưu của một lần gửi trước cùng "
            "Idempotency-Key (không đặt lại lần nữa)."
        ),
    )


# ---------------------------------------------------------------------------
# API key cho hệ thống ngoài (story 7.1).
# ---------------------------------------------------------------------------


class ApiKeyIssueIn(Schema):
    scope: ExtScope = Field(
        description=(
            "Hệ thống được cấp key: optimizer (bộ tối ưu MIP), ai, unity. Mỗi phạm vi "
            "tối đa một key đang hoạt động."
        ),
    )


class ApiKeyCreatorOut(Schema):
    id: int
    username: str


class ApiKeyOut(Schema):
    id: int
    scope: ExtScope
    prefix: str = Field(
        description="12 ký tự đầu của chuỗi key (`mis_…`), để nhận diện key.",
    )
    created_at: datetime
    created_by: ApiKeyCreatorOut = Field(description="Người cấp key.")
    last_used_at: datetime | None = Field(
        description=(
            "Lần cuối key được dùng gọi API ngoài (cập nhật tối đa mỗi 60 giây); null "
            "nếu chưa dùng."
        ),
    )
    revoked_at: datetime | None = Field(description="Thời điểm thu hồi; null nếu chưa.")
    status: ApiKeyStatus = Field(description="ACTIVE hoặc REVOKED (đã thu hồi).")


class ApiKeyIssuedOut(ApiKeyOut):
    key: str | None = Field(
        description=(
            "Chuỗi key, chỉ có ở phản hồi đầu tiên (máy chủ chỉ lưu bản băm, không lấy "
            "lại được). Phản hồi gửi lại cùng Idempotency-Key có null. Hệ thống ngoài "
            "gửi key trong header `Authorization: Bearer <key>`."
        ),
    )
    replayed: bool = Field(
        description=(
            "true nếu đây là phản hồi đã lưu của một lần gửi trước cùng "
            "Idempotency-Key (không cấp key lần nữa)."
        ),
    )
