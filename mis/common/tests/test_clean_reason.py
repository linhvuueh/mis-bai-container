"""`common.services.clean_reason` (story 3.4 phần A, chuyển từ `gate.services`): lý do
bắt buộc của thao tác ghi, lỗi bằng `DomainError` theo trường `reason`."""

from __future__ import annotations

import pytest

from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.rules import reason as reason_rules
from mis.common.services import clean_reason


def test_reason_is_stripped():
    assert clean_reason("  Đã có tờ khai thông quan  ") == "Đã có tờ khai thông quan"


def test_reason_up_to_the_limit_is_kept():
    reason = "x" * reason_rules.REASON_MAX_LENGTH

    assert clean_reason(reason) == reason


@pytest.mark.parametrize("raw", [None, "", "   \t\n"])
def test_missing_or_blank_reason_is_reason_required(raw):
    with pytest.raises(DomainError) as caught:
        clean_reason(raw)

    assert caught.value.code == ErrorCode.REASON_REQUIRED
    assert caught.value.fields == {
        "reason": [ERROR_MESSAGES[ErrorCode.REASON_REQUIRED]],
    }


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("x" * (reason_rules.REASON_MAX_LENGTH + 1), "Tối đa 500 ký tự."),
        ("Sai\x00lý do", "Có ký tự không hợp lệ."),
    ],
)
def test_too_long_or_nul_reason_is_a_validation_error(raw, message):
    with pytest.raises(DomainError) as caught:
        clean_reason(raw)

    assert caught.value.code == ErrorCode.VALIDATION_ERROR
    assert caught.value.fields == {"reason": [message]}
