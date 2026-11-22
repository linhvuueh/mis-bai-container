"""Cursor của paginator keyset dùng chung (mis/common/pagination.py).

Phân trang trên CSDL thật (nhiều trang, cùng thời điểm, lọc) được kiểm qua
`GET /api/audit-entries` ở mis/audit/tests/test_api.py.
"""

from __future__ import annotations

import base64
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from datetime import timezone

import pytest

from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.pagination import INVALID_CURSOR
from mis.common.pagination import decode_cursor
from mis.common.pagination import encode_cursor
from mis.common.pagination import keyset_page


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def test_cursor_round_trip_keeps_microseconds_and_timezone():
    moment = datetime(2026, 11, 23, 8, 30, 15, 123456, tzinfo=UTC)
    vietnam = datetime(2026, 11, 23, 15, 30, tzinfo=timezone(timedelta(hours=7)))

    assert decode_cursor(encode_cursor(moment, 42)) == (moment, 42)
    assert decode_cursor(encode_cursor(vietnam, 1)) == (vietnam, 1)


def test_cursor_is_opaque_url_safe_text():
    cursor = encode_cursor(datetime(2026, 11, 23, tzinfo=UTC), 7)

    assert "|" not in cursor
    assert "=" not in cursor
    assert set(cursor) <= set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_",
    )


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "khong-phai-cursor!",
        "Zm9v",  # "foo": thiếu phần id
        b64("2026-11-23T08:00:00+00:00"),  # thiếu id
        b64("2026-11-23T08:00:00|5"),  # giờ không có múi giờ
        b64("hom-qua|5"),
        b64("2026-11-23T08:00:00+00:00|muoi"),
        b64("2026-11-23T08:00:00+00:00|0"),
        b64("2026-11-23T08:00:00+00:00|-3"),
        b64(f"2026-11-23T08:00:00+00:00|{2**63}"),  # quá bigint
        b64("2026-11-23T08:00:00+00:00|5|6"),
        "ấấấ",  # không phải ASCII
    ],
)
def test_invalid_cursor_is_422_validation_error_on_the_cursor_field(cursor):
    with pytest.raises(DomainError) as excinfo:
        decode_cursor(cursor)

    assert excinfo.value.code == ErrorCode.VALIDATION_ERROR
    assert excinfo.value.fields == {"cursor": [INVALID_CURSOR]}


@pytest.mark.parametrize("limit", [0, -1, 201])
def test_limit_outside_range_is_a_programming_error(limit):
    """Schema của API đã kiểm `limit`; gọi service với giá trị ngoài khoảng là lỗi."""
    with pytest.raises(ValueError, match="limit"):
        keyset_page(None, cursor=None, limit=limit)  # type: ignore[arg-type]
