"""`@entrypoint` (AD-28): lồng nhau, correlation_id, thử lại khi khóa bận/deadlock.

Lỗi khóa bận (55P03) và deadlock (40P01) được tạo thật ở PostgreSQL bằng
`RAISE EXCEPTION ... USING ERRCODE`, nên đi qua đúng đường psycopg -> Django như khi
chạy thật. Bộ ghi của mỗi lần chạy là một User (bảng có sẵn), để thấy lần chạy bị
rollback không để lại gì.

Test chạy trong atomic bọc test của pytest-django: `@entrypoint` coi đó là ngoài
transaction và mở savepoint (xem `in_transaction`).
"""

from __future__ import annotations

from http import HTTPStatus

import pytest
from django.contrib.auth import get_user_model
from django.db import DatabaseError
from django.db import connection
from django.db import transaction

from mis.common.correlation import current_correlation_id
from mis.common.entrypoint import DEADLOCK_DETECTED
from mis.common.entrypoint import LOCK_NOT_AVAILABLE
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import in_transaction
from mis.common.entrypoint import require_transaction
from mis.common.entrypoint import sqlstate
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role

pytestmark = pytest.mark.django_db

User = get_user_model()


def raise_sqlstate(code: str) -> None:
    """Lỗi CSDL thật mang SQLSTATE `code`."""
    with connection.cursor() as cursor:
        cursor.execute(
            f"DO $$ BEGIN RAISE EXCEPTION 'loi thu' USING ERRCODE = '{code}'; END $$;",
        )


def write_user(username: str) -> None:
    User.objects.create(username=username, role=Role.GATE)


class Flaky:
    """Hàm service giả: mỗi lần chạy ghi một User, `failures` lần đầu gặp `code`."""

    def __init__(self, code: str, failures: int) -> None:
        self.code = code
        self.failures = failures
        self.correlation_ids: list[object] = []

    @property
    def calls(self) -> int:
        return len(self.correlation_ids)

    def run(self) -> str:
        self.correlation_ids.append(current_correlation_id())
        write_user(f"lan-{self.calls}")
        if self.calls <= self.failures:
            raise_sqlstate(self.code)
        return "xong"


# ---------------------------------------------------------------------------
# Lồng nhau.
# ---------------------------------------------------------------------------


@entrypoint
def inner_operation() -> str:
    return "trong"


@entrypoint
def outer_operation() -> str:
    write_user("ngoai")
    return inner_operation()


def test_entrypoint_inside_entrypoint_is_an_assertion_error():
    with pytest.raises(AssertionError, match="inner_operation"):
        outer_operation()

    # Lỗi làm rollback cả vỏ ngoài.
    assert not User.objects.filter(username="ngoai").exists()


def test_entrypoint_inside_atomic_is_an_assertion_error():
    with (
        pytest.raises(AssertionError, match="đã ở trong transaction"),
        transaction.atomic(),
    ):
        inner_operation()


def test_entrypoint_at_the_top_runs_in_a_transaction():
    @entrypoint
    def check() -> bool:
        return in_transaction()

    assert not in_transaction()
    assert check() is True
    assert not in_transaction()


def test_require_transaction_outside_a_transaction_is_an_assertion_error():
    with pytest.raises(AssertionError, match="@entrypoint"):
        require_transaction()


def test_require_transaction_passes_inside_entrypoint():
    @entrypoint
    def core_caller() -> str:
        require_transaction()
        return "ok"

    assert core_caller() == "ok"


# ---------------------------------------------------------------------------
# correlation_id.
# ---------------------------------------------------------------------------


def test_each_call_gets_a_new_correlation_id_and_it_is_reset_after():
    seen = []

    @entrypoint
    def remember() -> None:
        seen.append(current_correlation_id())

    assert current_correlation_id() is None
    remember()
    remember()

    assert None not in seen
    assert seen[0] != seen[1]
    assert current_correlation_id() is None


def test_correlation_id_is_reset_after_an_error():
    @entrypoint
    def fail() -> None:
        raise DomainError(ErrorCode.NOT_FOUND)

    with pytest.raises(DomainError):
        fail()

    assert current_correlation_id() is None


# ---------------------------------------------------------------------------
# DomainError đi qua, không ghi gì.
# ---------------------------------------------------------------------------


def test_domain_error_passes_through_and_nothing_is_written():
    calls = []

    @entrypoint
    def refuse() -> None:
        calls.append(1)
        write_user("bi-tu-choi")
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields={"x": ["Sai."]})

    with pytest.raises(DomainError) as excinfo:
        refuse()

    assert excinfo.value.code == ErrorCode.VALIDATION_ERROR
    assert excinfo.value.fields == {"x": ["Sai."]}
    assert calls == [1]
    assert not User.objects.filter(username="bi-tu-choi").exists()


def test_other_errors_roll_back_and_are_not_retried():
    calls = []

    @entrypoint
    def crash() -> None:
        calls.append(1)
        write_user("loi-khac")
        msg = "hỏng"
        raise RuntimeError(msg)

    with pytest.raises(RuntimeError):
        crash()

    assert calls == [1]
    assert not User.objects.filter(username="loi-khac").exists()


# ---------------------------------------------------------------------------
# Thử lại một lần khi khóa bận (55P03) hoặc deadlock (40P01).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("code", [LOCK_NOT_AVAILABLE, DEADLOCK_DETECTED])
def test_lock_error_once_then_success_writes_exactly_one_set(code):
    flaky = Flaky(code, failures=1)

    assert entrypoint(flaky.run)() == "xong"

    assert flaky.calls == 2  # noqa: PLR2004
    # Lần đầu đã rollback: chỉ còn bộ ghi của lần hai.
    written = User.objects.filter(username__startswith="lan-")
    assert list(written.values_list("username", flat=True)) == ["lan-2"]
    # Hai lần chạy là một lời gọi: cùng correlation_id.
    assert flaky.correlation_ids[0] is not None
    assert flaky.correlation_ids[0] == flaky.correlation_ids[1]


@pytest.mark.parametrize("code", [LOCK_NOT_AVAILABLE, DEADLOCK_DETECTED])
def test_lock_error_twice_is_conflict_retry_and_nothing_is_written(code):
    flaky = Flaky(code, failures=2)

    with pytest.raises(DomainError) as excinfo:
        entrypoint(flaky.run)()

    assert excinfo.value.code == ErrorCode.CONFLICT_RETRY
    assert excinfo.value.status == HTTPStatus.CONFLICT
    assert excinfo.value.body() == {
        "code": "CONFLICT_RETRY",
        "message": ERROR_MESSAGES[ErrorCode.CONFLICT_RETRY],
        "fields": {},
    }
    cause = excinfo.value.__cause__
    assert cause is not None
    assert sqlstate(cause) == code
    assert flaky.calls == 2  # noqa: PLR2004
    assert not User.objects.filter(username__startswith="lan-").exists()


def test_other_database_errors_are_not_retried():
    flaky = Flaky("23505", failures=2)  # unique_violation

    with pytest.raises(DatabaseError) as excinfo:
        entrypoint(flaky.run)()

    assert sqlstate(excinfo.value) == "23505"
    assert flaky.calls == 1
    assert not User.objects.filter(username__startswith="lan-").exists()


def test_other_database_error_on_the_retry_propagates_not_conflict_retry():
    codes = [LOCK_NOT_AVAILABLE, "23505"]  # khóa bận, rồi unique_violation
    calls = []

    @entrypoint
    def lock_then_other_error() -> None:
        calls.append(1)
        write_user(f"lan-{len(calls)}")
        raise_sqlstate(codes[len(calls) - 1])

    with pytest.raises(DatabaseError) as excinfo:
        lock_then_other_error()

    assert sqlstate(excinfo.value) == "23505"
    assert len(calls) == 2  # noqa: PLR2004
    assert not User.objects.filter(username__startswith="lan-").exists()


def test_sqlstate_reads_the_psycopg_cause():
    with pytest.raises(DatabaseError) as excinfo, transaction.atomic():
        raise_sqlstate(LOCK_NOT_AVAILABLE)

    assert sqlstate(excinfo.value) == LOCK_NOT_AVAILABLE
    assert sqlstate(RuntimeError("khong phai loi CSDL")) is None
