"""Paginator keyset dùng chung cho các sổ chỉ ghi thêm (spine, bảng "Danh sách").

AuditEntry (và OperationEvent ở Epic 2) không dùng `limit`/`offset`: sổ chỉ tăng, nên
trang theo vị trí bị lệch khi có bản ghi mới. Trang ở đây sắp theo (thời điểm, id)
giảm dần, mới nhất trước. `cursor` là chuỗi mờ mã hóa (thời điểm, id) của dòng cuối
trang trước; trang sau gồm các dòng đứng sau dòng đó. `next_cursor` là None khi hết.
Cursor sai là 422 `VALIDATION_ERROR` ở trường `cursor`.

Thời điểm của sổ là lúc transaction ghi bắt đầu, không phải lúc commit: bản ghi commit
muộn có thể xếp dưới các dòng đã đọc. Cursor (và bộ lọc thời gian) vì vậy chỉ dùng để
lật trang, không dùng làm mốc để chỉ tải phần mới; muốn làm mới thì đọc lại từ trang
đầu.

Dùng: service lọc queryset rồi gọi `keyset_page(queryset, cursor=..., limit=...)`;
schema của API khai `limit` với `DEFAULT_LIMIT`, `MAX_LIMIT` và trả phong bì
`{items, next_cursor}`.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from django.db.models import Model
from django.db.models import Q

from mis.common.errors import DomainError
from mis.common.errors import ErrorCode

if TYPE_CHECKING:
    from django.db.models import QuerySet

DEFAULT_LIMIT = 50
MAX_LIMIT = 200

INVALID_CURSOR = "Con trỏ trang không hợp lệ. Tải lại danh sách từ trang đầu."

# Id lớn nhất của cột bigint: cursor mang id lớn hơn là cursor giả.
_MAX_ID = 2**63 - 1
_SEPARATOR = "|"


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: list[T]
    # Truyền lại làm `cursor` để lấy trang sau; None khi đã hết.
    next_cursor: str | None


def encode_cursor(moment: datetime, row_id: int) -> str:
    """Chuỗi mờ (base64url, không padding) của (thời điểm, id)."""
    raw = f"{moment.isoformat()}{_SEPARATOR}{row_id}".encode()
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _invalid_cursor() -> DomainError:
    return DomainError(ErrorCode.VALIDATION_ERROR, fields={"cursor": [INVALID_CURSOR]})


def decode_cursor(cursor: str) -> tuple[datetime, int]:
    """(thời điểm có múi giờ, id) từ cursor; sai dạng thì DomainError 422."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.b64decode(padded, altchars=b"-_", validate=True).decode()
        moment_text, id_text = raw.split(_SEPARATOR)
        moment = datetime.fromisoformat(moment_text)
        row_id = int(id_text)
    except ValueError as error:
        # Gồm lỗi base64 (binascii.Error), UTF-8, tách chuỗi, giờ và số nguyên.
        raise _invalid_cursor() from error
    if moment.tzinfo is None or not 1 <= row_id <= _MAX_ID:
        raise _invalid_cursor()
    return moment, row_id


def keyset_page[M: Model](
    queryset: QuerySet[M],
    *,
    cursor: str | None,
    limit: int,
    time_field: str = "occurred_at",
) -> Page[M]:
    """Một trang của `queryset`, sắp theo (`time_field`, id) giảm dần.

    `limit` đã được schema kiểm (1..MAX_LIMIT); giá trị ngoài khoảng là lỗi lập trình.
    """
    if not 1 <= limit <= MAX_LIMIT:
        msg = f"limit phải trong 1..{MAX_LIMIT}, nhận {limit}."
        raise ValueError(msg)
    if cursor is not None:
        moment, row_id = decode_cursor(cursor)
        # `time_field <= moment` cho PostgreSQL điều kiện trên index; vế OR chỉ còn
        # tách các dòng cùng thời điểm theo id.
        queryset = queryset.filter(
            Q(**{f"{time_field}__lte": moment})
            & (Q(**{f"{time_field}__lt": moment}) | Q(pk__lt=row_id)),
        )
    rows = list(queryset.order_by(f"-{time_field}", "-pk")[: limit + 1])
    if len(rows) <= limit:
        return Page(items=rows, next_cursor=None)
    rows = rows[:limit]
    last = rows[-1]
    return Page(
        items=rows,
        next_cursor=encode_cursor(getattr(last, time_field), last.pk),
    )
