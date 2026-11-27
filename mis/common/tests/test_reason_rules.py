"""`common.rules.reason` (story 3.2): chuẩn hóa và kiểm lý do, cùng câu và giới hạn với
lý do khóa tài khoản của `identity` (story 1.8)."""

from __future__ import annotations

import pytest

from mis.audit.rules.entries import REASON_MAX_LENGTH as AUDIT_REASON_MAX_LENGTH
from mis.common.rules import reason as rules
from mis.identity.rules import accounts as account_rules


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ""),
        ("", ""),
        ("   \t\n", ""),
        ("  Sai số container  ", "Sai số container"),
    ],
)
def test_normalize_strips_and_turns_missing_into_empty(raw, expected):
    assert rules.normalize_reason(raw) == expected


def test_a_reason_up_to_the_limit_is_accepted():
    assert rules.check_reason("x" * rules.REASON_MAX_LENGTH) == []
    assert rules.check_reason("Chứng từ không khớp") == []


def test_too_long_reason():
    assert rules.check_reason("x" * (rules.REASON_MAX_LENGTH + 1)) == [
        "Tối đa 500 ký tự.",
    ]


def test_nul_character_is_refused():
    assert rules.check_reason("Sai\x00lý do") == ["Có ký tự không hợp lệ."]


@pytest.mark.parametrize(
    "reason",
    ["", "Sai chứng từ", "x" * 501, "a\x00b", "  có khoảng trắng  "],
)
def test_same_rule_as_identity(reason: str):
    assert rules.REASON == account_rules.REASON
    assert rules.REASON_MAX_LENGTH == account_rules.REASON_MAX_LENGTH
    assert rules.REASON_MAX_LENGTH == AUDIT_REASON_MAX_LENGTH
    assert rules.normalize_reason(reason) == account_rules.normalize_reason(reason)
    normalized = rules.normalize_reason(reason)
    if normalized:
        assert rules.check_reason(normalized) == account_rules.check_reason(normalized)
