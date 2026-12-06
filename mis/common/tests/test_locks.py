"""`common.locks.advisory_xact_lock` (AD-17): khóa advisory theo transaction.

Kết nối thứ hai (một luồng khác, mỗi luồng một kết nối của Django) thử lấy cùng khóa
bằng `pg_try_advisory_lock` để thấy khóa đang bị giữ hay đã nhả.
"""

from __future__ import annotations

import threading

import pytest
from django.db import connection
from django.db import connections

from mis.common.entrypoint import entrypoint
from mis.common.locks import LockNamespace
from mis.common.locks import advisory_xact_lock

pytestmark = pytest.mark.django_db


def other_connection_can_take(namespace: int, key: int) -> bool:
    """Một kết nối khác lấy được khóa `(namespace, key)` không (lấy được thì nhả
    ngay)."""
    result: list[bool] = []

    def run() -> None:
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_try_advisory_lock(%s::int4, %s::int4)",
                    [namespace, key],
                )
                taken = cursor.fetchone()[0]
                if taken:
                    cursor.execute(
                        "SELECT pg_advisory_unlock(%s::int4, %s::int4)",
                        [namespace, key],
                    )
                result.append(taken)
        finally:
            connections.close_all()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(timeout=10)
    assert result, "Luồng kiểm khóa không chạy xong."
    return result[0]


def test_namespace_numbers_are_stable_and_unique():
    """Số của namespace là một phần của khóa trong PostgreSQL: không đổi số đã dùng,
    không hai tên một số (bí danh có trong `__members__` nhưng không có khi duyệt
    enum)."""
    assert {namespace.name: int(namespace) for namespace in LockNamespace} == {
        "ADMIN_SET": 1,
        "BLOCK": 2,
        "RTG_ASSIGNMENT": 3,
        "API_KEY_ISSUE": 4,
    }
    assert len(LockNamespace.__members__) == len(LockNamespace)


def test_outside_a_transaction_is_an_assertion_error():
    with pytest.raises(AssertionError, match="@entrypoint"):
        advisory_xact_lock(LockNamespace.ADMIN_SET, 0)


@pytest.mark.parametrize("key", [-(2**31) - 1, 2**31])
def test_key_outside_int4_is_a_value_error(key):
    @entrypoint
    def lock() -> None:
        advisory_xact_lock(LockNamespace.ADMIN_SET, key)

    with pytest.raises(ValueError, match="int4"):
        lock()


def test_lock_is_held_until_the_transaction_ends():
    seen_inside: list[bool] = []

    @entrypoint
    def lock() -> None:
        advisory_xact_lock(LockNamespace.ADMIN_SET, 7)
        seen_inside.append(other_connection_can_take(LockNamespace.ADMIN_SET, 7))
        # Khóa khác (key khác) vẫn lấy được.
        seen_inside.append(other_connection_can_take(LockNamespace.ADMIN_SET, 8))

    lock()

    assert seen_inside == [False, True]


@pytest.mark.django_db(transaction=True)
def test_lock_is_released_at_commit_and_at_rollback():
    @entrypoint
    def lock(*, fail: bool) -> None:
        advisory_xact_lock(LockNamespace.ADMIN_SET, 9)
        if fail:
            msg = "rollback"
            raise RuntimeError(msg)

    lock(fail=False)
    assert other_connection_can_take(LockNamespace.ADMIN_SET, 9)

    with pytest.raises(RuntimeError):
        lock(fail=True)
    assert other_connection_can_take(LockNamespace.ADMIN_SET, 9)
