"""`common.codes` (story 3.2): mã nghiệp vụ `<tiền tố>-<số>` từ sequence PostgreSQL."""

from __future__ import annotations

import re

import pytest
from django.db import connection
from django.db import transaction

from mis.common.codes import CODE_DIGITS
from mis.common.codes import CodePrefix
from mis.common.codes import format_code
from mis.common.codes import next_code
from mis.common.codes import sequence_name

pytestmark = pytest.mark.django_db


def _number(code: str) -> int:
    return int(code.split("-", 1)[1])


def test_format_pads_to_six_digits_and_grows_past_them():
    assert CODE_DIGITS == 6  # noqa: PLR2004
    assert format_code(CodePrefix.GD, 1) == "GD-000001"
    assert format_code(CodePrefix.LX, 123) == "LX-000123"
    assert format_code(CodePrefix.GD, 1_234_567) == "GD-1234567"
    assert format_code(CodePrefix.L, 1) == "L-000001"
    assert format_code(CodePrefix.J, 1) == "J-000001"


def test_every_prefix_has_its_own_sequence():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT relname FROM pg_class WHERE relkind = 'S' AND relname LIKE %s",
            ["common_code_%"],
        )
        sequences = {row[0] for row in cursor.fetchall()}

    assert {sequence_name(prefix) for prefix in CodePrefix} <= sequences


@pytest.mark.parametrize("prefix", list(CodePrefix), ids=str)
def test_next_code_has_the_format_and_increases(prefix: CodePrefix):
    with transaction.atomic():
        codes = [next_code(prefix) for _ in range(3)]

    assert all(re.fullmatch(rf"{prefix}-\d{{6,}}", code) for code in codes)
    numbers = [_number(code) for code in codes]
    assert numbers == sorted(numbers)
    assert len(set(codes)) == len(codes)


def test_prefixes_count_separately():
    with transaction.atomic():
        gd_first = next_code(CodePrefix.GD)
        next_code(CodePrefix.LX)
        next_code(CodePrefix.LX)
        gd_second = next_code(CodePrefix.GD)

    assert _number(gd_second) == _number(gd_first) + 1


def _take_a_code_then_roll_back() -> None:
    with transaction.atomic():
        next_code(CodePrefix.GD)
        raise RuntimeError


def test_numbers_of_a_rolled_back_transaction_are_skipped_not_reused():
    with transaction.atomic():
        before = next_code(CodePrefix.GD)
    with pytest.raises(RuntimeError):
        _take_a_code_then_roll_back()
    with transaction.atomic():
        after = next_code(CodePrefix.GD)

    assert _number(after) == _number(before) + 2


def test_outside_a_transaction_is_a_programming_error():
    with pytest.raises(AssertionError, match="transaction"):
        next_code(CodePrefix.GD)


def test_unknown_prefix_is_refused():
    with pytest.raises(ValueError, match="KH"), transaction.atomic():
        next_code("KH")  # type: ignore[arg-type]
