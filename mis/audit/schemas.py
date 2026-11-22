"""Schema vào/ra của API `audit` (JSON snake_case, enum chữ HOA).

Nghĩa của trường ghi trong `description` để OpenAPI và client sinh ra mang theo.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from ninja import Field
from ninja import Schema
from pydantic import AwareDatetime
from pydantic import field_validator

from mis.common.actors import ActorKind
from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import MAX_LIMIT


class AuditEntryQuery(Schema):
    """Tham số query của `GET /api/audit-entries`: trang và bộ lọc (AND với nhau).

    Tham số để trống (`cursor=`, `object_type=`...) coi như không gửi.
    """

    cursor: str | None = Field(
        None,
        description="`next_cursor` của trang trước; bỏ trống để lấy trang đầu.",
    )
    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    actor_kind: ActorKind | None = Field(None, description="Loại tác nhân.")
    actor_id: int | None = Field(
        None,
        description="Id tác nhân; phải gửi kèm `actor_kind`.",
    )
    object_type: str | None = Field(
        None,
        description="Loại đối tượng (tên model, vd. `User`).",
    )
    object_id: int | None = Field(
        None,
        description="Id đối tượng; phải gửi kèm `object_type`.",
    )
    from_: AwareDatetime | None = Field(
        None,
        alias="from",
        description="Từ thời điểm này, gồm cả nó (ISO-8601 có múi giờ).",
    )
    to: AwareDatetime | None = Field(
        None,
        description=(
            "Đến trước thời điểm này, không gồm nó (ISO-8601 có múi giờ); phải sau "
            "`from`."
        ),
    )

    @field_validator(
        "cursor",
        "actor_kind",
        "actor_id",
        "object_type",
        "object_id",
        "from_",
        "to",
        mode="before",
    )
    @classmethod
    def blank_is_absent(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value


class AuditEntryOut(Schema):
    id: int
    occurred_at: datetime = Field(
        description=(
            "Lúc transaction ghi bắt đầu (`now()` của CSDL), không phải lúc commit."
        ),
    )
    actor_kind: ActorKind
    actor_id: int | None = Field(description="Id tác nhân; null với SYSTEM.")
    actor_label: str = Field(
        description=(
            "Tên đăng nhập (hoặc tên khóa API) của tác nhân lúc ghi; SYSTEM là "
            '"Hệ thống".'
        ),
    )
    on_behalf_of: int | None = Field(
        description="Id User mà tác nhân làm thay (vd. worker SYSTEM); null nếu không.",
    )
    action: str = Field(
        description="Hành động dạng ENTITY_VERB chữ HOA, vd. USER_CREATE.",
    )
    object_type: str = Field(description="Loại đối tượng bị đổi (tên model, vd. User).")
    object_id: int
    object_code: str = Field(
        description=(
            "Mã nghiệp vụ của đối tượng lúc ghi (vd. tên đăng nhập), giữ nguyên dù "
            "đối tượng đổi mã sau đó."
        ),
    )
    before: dict[str, Any] | None = Field(
        description="Giá trị trước; null nếu không có.",
    )
    after: dict[str, Any] | None = Field(description="Giá trị sau; null nếu không có.")
    reason: str = Field(description="Lý do; chuỗi rỗng nếu thao tác không cần lý do.")
    correlation_id: UUID = Field(
        description="Chung cho mọi bản ghi của một lời gọi thao tác.",
    )


class AuditEntryPageOut(Schema):
    """Một trang nhật ký, mới nhất trước."""

    items: list[AuditEntryOut]
    next_cursor: str | None = Field(
        description="Truyền lại làm `cursor` để lấy trang sau; null khi đã hết.",
    )
