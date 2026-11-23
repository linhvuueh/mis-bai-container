"""Schema vào/ra của API `identity` (JSON snake_case, enum chữ HOA).

Nghĩa của trường ghi trong `description` để OpenAPI và client sinh ra mang theo. Luật
định dạng (tên đăng nhập, mã số thuế, số điện thoại, độ dài) kiểm ở
`identity/rules/accounts.py`, lỗi theo trường dạng `company.tax_code`.
"""

from datetime import datetime

from ninja import Field
from ninja import Schema

from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import MAX_LIMIT
from mis.common.roles import Role
from mis.identity.rules.accounts import AccountStatus

MAX_OFFSET = 2**63 - 1 - MAX_LIMIT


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
            "Là Điều độ/Quản trị duy nhất còn hoạt động: không đổi được vai trò."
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
