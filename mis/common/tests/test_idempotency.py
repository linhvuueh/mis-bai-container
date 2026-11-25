"""Idempotency trong `@entrypoint` (AD-26, story 1.8 phần A).

Thao tác giả là một hàm `@entrypoint` ghi một User (bảng có sẵn) mỗi lần chạy, để đếm
được thao tác đã chạy mấy lần và thấy lần chạy bị rollback không để lại gì. Phần gọi qua
API thật (header `Idempotency-Key`, khóa tài khoản) ở
`mis/identity/tests/test_account_actions.py`.

Ca đồng thời chạy thật trên PostgreSQL: `django_db(transaction=True)`, hai luồng (mỗi
luồng một kết nối).
"""

from __future__ import annotations

import contextlib
import threading
from datetime import timedelta
from http import HTTPStatus
from typing import Any
from uuid import UUID
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.db import connections
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from ninja import Schema

from mis.common.api import idempotency
from mis.common.auth import OPERATION_ID_ATTR
from mis.common.entrypoint import DEADLOCK_DETECTED
from mis.common.entrypoint import LOCK_NOT_AVAILABLE
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.idempotency import Idempotency
from mis.common.idempotency import IdempotentRequest
from mis.common.idempotency import Reply
from mis.common.models import IdempotencyRecord
from mis.common.roles import Role
from mis.common.rules import idempotency as rules

pytestmark = pytest.mark.django_db

User = get_user_model()

ROUTE = "/api/thu/1/lam"
TABLE = IdempotencyRecord._meta.db_table  # noqa: SLF001


class Operation:
    """Thao tác giả: mỗi lần chạy ghi User `lan-<n>`, trả số lần đã chạy. Có thể từ chối
    (DomainError) hoặc gặp lỗi khóa bận/deadlock ở `failures` lần đầu."""

    def __init__(
        self,
        *,
        refuse: bool = False,
        failures: int = 0,
        code: str = "",
    ) -> None:
        self.calls = 0
        self.refuse = refuse
        self.failures = failures
        self.code = code

    def run(self, label: str) -> dict[str, Any]:
        self.calls += 1
        User.objects.create(username=f"lan-{self.calls}", role=Role.GATE)
        if self.refuse:
            raise DomainError(ErrorCode.INVALID_TRANSITION)
        if self.calls <= self.failures:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DO $$ BEGIN RAISE EXCEPTION 'loi thu' "
                    f"USING ERRCODE = '{self.code}'; END $$;",
                )
        return {"label": label, "calls": self.calls}


def make(  # noqa: PLR0913 (mỗi phần của Idempotency một tham số, gọi bằng tên)
    *,
    user_id: int = 1,
    route: str = ROUTE,
    key: UUID | None = None,
    body_hash: str = "hash-a",
    replay_body: Any = None,
    status: int = HTTPStatus.OK,
) -> Idempotency[dict[str, Any]]:
    return Idempotency(
        request=IdempotentRequest(
            user_id=user_id,
            route=route,
            key=key or UUID(int=1),
            request_hash=body_hash,
        ),
        body=lambda result: {"ket_qua": result},
        replay_body=replay_body,
        status=status,
    )


def written() -> list[str]:
    return list(
        User.objects.filter(username__startswith="lan-").values_list(
            "username",
            flat=True,
        ),
    )


# ---------------------------------------------------------------------------
# Luật thuần: băm yêu cầu, hạn 24 giờ.
# ---------------------------------------------------------------------------


def test_request_hash_ignores_key_order_and_spacing():
    first = rules.request_hash("post", ROUTE, {"a": 1, "b": "Lý do"})
    second = rules.request_hash("POST", ROUTE, {"b": "Lý do", "a": 1})

    assert first == second
    assert len(first) == 64  # noqa: PLR2004 (SHA-256 hex)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", ROUTE, {"a": 1}),
        ("POST", "/api/thu/2/lam", {"a": 1}),
        ("POST", ROUTE, {"a": 2}),
        ("POST", ROUTE, {"a": 1, "b": None}),
        ("POST", ROUTE, None),
    ],
    ids=["method", "duong-dan", "gia-tri", "them-khoa", "khong-body"],
)
def test_request_hash_changes_with_method_path_or_body(method, path, body):
    assert rules.request_hash(method, path, body) != rules.request_hash(
        "POST",
        ROUTE,
        {"a": 1},
    )


def test_record_expires_only_after_24_hours():
    now = timezone.now()

    assert not rules.is_expired(now - timedelta(hours=24), now)
    assert rules.is_expired(now - timedelta(hours=24, seconds=1), now)


def test_only_2xx_responses_can_be_stored():
    with pytest.raises(ValueError, match="2xx"):
        make(status=HTTPStatus.CONFLICT)


def test_builder_uses_the_operation_and_parsed_id_not_the_raw_path():
    """`route` là operation_id + id đã phân tích: cùng key viết id khác (`007`) vẫn là
    một key; `request_hash` băm method + route + body đã qua schema."""

    class Body(Schema):
        reason: str | None = None

    request = RequestFactory().post("/api/thu/007/lam")
    request.user = User(pk=7)
    setattr(request, OPERATION_ID_ATTR, "thu_lam")
    key = uuid4()

    built = idempotency(request, key, Body(reason="x"), target=7, body=lambda r: r)
    without_body = idempotency(request, key, None, target=7, body=lambda r: r)

    assert built.request == IdempotentRequest(
        user_id=7,
        route="thu_lam/7",
        key=key,
        request_hash=rules.request_hash("POST", "thu_lam/7", {"reason": "x"}),
    )
    assert without_body.request.request_hash == rules.request_hash(
        "POST",
        "thu_lam/7",
        None,
    )


def test_builder_needs_the_operation_id_of_the_permission_matrix():
    request = RequestFactory().post(ROUTE)
    request.user = User(pk=7)

    with pytest.raises(AssertionError, match="operation_id"):
        idempotency(request, uuid4(), None, target=1, body=lambda r: r)


def test_reply_repr_hides_the_body():
    """Body có thể chứa mật khẩu tạm: không lọt vào log, traceback, output pytest."""
    reply = Reply(status=HTTPStatus.OK, body={"temporary_password": "Bi-mat-123"})

    assert "Bi-mat-123" not in repr(reply)
    assert "temporary_password" not in repr(reply)


# ---------------------------------------------------------------------------
# Lần đầu, gửi lại, khác nội dung.
# ---------------------------------------------------------------------------


def test_first_call_runs_and_stores_the_response():
    operation = Operation()

    reply = entrypoint(operation.run).idempotent(make(), "mot")

    assert (reply.status, reply.body, reply.replayed) == (
        HTTPStatus.OK,
        {"ket_qua": {"label": "mot", "calls": 1}},
        False,
    )
    record = IdempotencyRecord.objects.get()
    assert (record.user_id, record.route, record.key, record.request_hash) == (
        1,
        ROUTE,
        UUID(int=1),
        "hash-a",
    )
    assert record.response_status == HTTPStatus.OK
    assert record.response_body == reply.body


def test_same_key_same_hash_returns_the_stored_response_without_running():
    operation = Operation()
    shell = entrypoint(operation.run)
    first = shell.idempotent(make(), "mot")

    again = shell.idempotent(make(), "hai")

    assert again.replayed is True
    assert (again.status, again.body) == (first.status, first.body)
    assert operation.calls == 1
    assert written() == ["lan-1"]
    assert IdempotencyRecord.objects.count() == 1


def test_same_key_different_hash_is_422_and_does_not_run():
    operation = Operation()
    shell = entrypoint(operation.run)
    shell.idempotent(make(), "mot")

    with pytest.raises(DomainError) as excinfo:
        shell.idempotent(make(body_hash="hash-b"), "mot")

    assert excinfo.value.code == ErrorCode.IDEMPOTENCY_MISMATCH
    assert excinfo.value.status == HTTPStatus.UNPROCESSABLE_ENTITY
    assert operation.calls == 1
    assert IdempotencyRecord.objects.get().request_hash == "hash-a"


def test_replay_body_is_stored_instead_of_the_live_body():
    """Phản hồi có bí mật lưu bản đã bỏ bí mật: lần đầu nhận body đủ, lần gửi lại nhận
    bản đã lưu."""
    operation = Operation()
    shell = entrypoint(operation.run)
    idem = make(replay_body=lambda result: {"ket_qua": None, "gui_lai": True})

    first = shell.idempotent(idem, "mot")
    again = shell.idempotent(idem, "mot")

    assert first.body == {"ket_qua": {"label": "mot", "calls": 1}}
    assert again.body == {"ket_qua": None, "gui_lai": True}
    assert IdempotencyRecord.objects.get().response_body == again.body


@pytest.mark.parametrize(
    "other",
    [{"user_id": 2}, {"route": "/api/thu/2/lam"}, {"key": UUID(int=2)}],
    ids=["nguoi-khac", "duong-dan-khac", "key-khac"],
)
def test_key_is_scoped_by_user_route_and_key(other):
    operation = Operation()
    shell = entrypoint(operation.run)
    shell.idempotent(make(), "mot")

    reply = shell.idempotent(make(body_hash="hash-b", **other), "hai")

    assert reply.replayed is False
    assert operation.calls == 2  # noqa: PLR2004
    assert IdempotencyRecord.objects.count() == 2  # noqa: PLR2004


def test_plain_call_has_no_idempotency():
    operation = Operation()
    shell = entrypoint(operation.run)

    assert shell("mot") == {"label": "mot", "calls": 1}
    assert shell("mot") == {"label": "mot", "calls": 2}
    assert not IdempotencyRecord.objects.exists()


def test_insert_is_the_first_statement_of_the_transaction():
    operation = Operation()

    with CaptureQueriesContext(connection) as queries:
        entrypoint(operation.run).idempotent(make(), "mot")

    # Trong test, @entrypoint mở savepoint thay cho transaction (xem in_transaction).
    statements = [
        query["sql"]
        for query in queries.captured_queries
        if not query["sql"].upper().startswith(("SAVEPOINT", "RELEASE SAVEPOINT"))
    ]
    assert statements[0].startswith(f'INSERT INTO "{TABLE}"')
    assert "ON CONFLICT (user_id, route, key) DO NOTHING" in statements[0]


# ---------------------------------------------------------------------------
# Lỗi nghiệp vụ, thử lại khi khóa bận/deadlock.
# ---------------------------------------------------------------------------


def test_domain_error_leaves_no_record_and_the_same_key_runs_again():
    refusing = Operation(refuse=True)
    with pytest.raises(DomainError):
        entrypoint(refusing.run).idempotent(make(), "mot")

    assert not IdempotencyRecord.objects.exists()

    operation = Operation()
    reply = entrypoint(operation.run).idempotent(make(), "mot")

    assert reply.replayed is False
    assert operation.calls == 1
    assert IdempotencyRecord.objects.count() == 1


@pytest.mark.parametrize("code", [LOCK_NOT_AVAILABLE, DEADLOCK_DETECTED])
def test_retry_after_a_lock_error_claims_the_key_again(code):
    operation = Operation(failures=1, code=code)

    with CaptureQueriesContext(connection) as queries:
        reply = entrypoint(operation.run).idempotent(make(), "mot")

    assert reply.replayed is False
    assert reply.body == {"ket_qua": {"label": "mot", "calls": 2}}
    assert operation.calls == 2  # noqa: PLR2004
    assert written() == ["lan-2"]
    assert IdempotencyRecord.objects.count() == 1
    inserts = [
        query
        for query in queries.captured_queries
        if query["sql"].startswith(f'INSERT INTO "{TABLE}"')
    ]
    assert len(inserts) == 2  # noqa: PLR2004


def test_lock_error_twice_leaves_no_record():
    operation = Operation(failures=2, code=DEADLOCK_DETECTED)

    with pytest.raises(DomainError) as excinfo:
        entrypoint(operation.run).idempotent(make(), "mot")

    assert excinfo.value.code == ErrorCode.CONFLICT_RETRY
    assert not IdempotencyRecord.objects.exists()


# ---------------------------------------------------------------------------
# Quá 24 giờ.
# ---------------------------------------------------------------------------


def age_records(delta: timedelta) -> None:
    IdempotencyRecord.objects.update(created_at=timezone.now() - delta)


def test_record_older_than_24_hours_counts_as_a_new_key():
    operation = Operation()
    shell = entrypoint(operation.run)
    shell.idempotent(make(), "mot")
    age_records(timedelta(hours=24, minutes=1))

    reply = shell.idempotent(make(), "hai")

    assert reply.replayed is False
    assert reply.body == {"ket_qua": {"label": "hai", "calls": 2}}
    record = IdempotencyRecord.objects.get()
    assert record.response_body == reply.body
    assert timezone.now() - record.created_at < timedelta(minutes=1)


def test_expired_record_with_a_different_body_is_not_a_mismatch():
    operation = Operation()
    shell = entrypoint(operation.run)
    shell.idempotent(make(), "mot")
    age_records(timedelta(days=2))

    reply = shell.idempotent(make(body_hash="hash-b"), "hai")

    assert reply.replayed is False
    assert IdempotencyRecord.objects.get().request_hash == "hash-b"


def test_record_younger_than_24_hours_is_still_replayed():
    operation = Operation()
    shell = entrypoint(operation.run)
    shell.idempotent(make(), "mot")
    age_records(timedelta(hours=23, minutes=59))

    assert shell.idempotent(make(), "hai").replayed is True
    assert operation.calls == 1


# ---------------------------------------------------------------------------
# Cùng key đồng thời: chạy thật trên PostgreSQL, hai luồng.
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_requests_with_the_same_key_run_the_operation_once():
    """Luồng nào giành được key thì vào thao tác và chờ luồng kia ở Barrier (timeout
    ngắn). Luồng kia đang chờ ở INSERT (trùng bản ghi chưa commit) nên không tới được
    Barrier; Barrier hết giờ, luồng đầu commit, luồng sau nhận phản hồi đã lưu. Không có
    bước giành key thì cả hai cùng vào thao tác: test fail."""
    barrier = threading.Barrier(2)
    start = threading.Barrier(2)
    runs: list[str] = []
    lock = threading.Lock()

    @entrypoint
    def operation(label: str) -> dict[str, Any]:
        with lock:
            runs.append(label)
        User.objects.create(username=f"lan-{label}", role=Role.GATE)
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait(timeout=2)
        return {"label": label}

    results: list[Any] = [None, None]

    def call(index: int) -> None:
        try:
            start.wait(timeout=10)
            results[index] = operation.idempotent(make(), f"luong-{index}")
        except Exception as error:  # noqa: BLE001 (trả về để test kiểm)
            results[index] = error
        finally:
            connections.close_all()

    threads = [threading.Thread(target=call, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not any(thread.is_alive() for thread in threads), "Luồng bị treo."
    assert len(runs) == 1, results
    assert sorted(reply.replayed for reply in results) == [False, True]
    assert results[0].body == results[1].body == {"ket_qua": {"label": runs[0]}}
    assert User.objects.filter(username__startswith="lan-").count() == 1
    assert IdempotencyRecord.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_resends_of_an_expired_key_run_the_operation_once(monkeypatch):
    """Hai lần gửi lại đồng thời của một key đã quá 24 giờ (mục hoãn của 1.8A). Luồng
    nào khóa được bản ghi (`SELECT … FOR UPDATE` trong `_claim`) thì tới `is_expired`
    và chờ luồng kia ở Barrier (timeout ngắn). Luồng kia đang chờ khóa dòng nên không
    tới được Barrier; Barrier hết giờ, luồng đầu giành lại key, chạy thao tác và commit;
    luồng sau thấy bản ghi mới và nhận phản hồi đã lưu. Bỏ khóa dòng thì cả hai cùng
    thấy bản ghi quá hạn và cùng chạy thao tác: test fail."""

    @entrypoint
    def first_send(label: str) -> dict[str, Any]:
        return {"label": label}

    first_send.idempotent(make(), "cu")
    age_records(timedelta(hours=25))

    barrier = threading.Barrier(2)
    start = threading.Barrier(2)
    original = rules.is_expired

    def blocking_is_expired(*args: Any, **kwargs: Any) -> bool:
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait(timeout=2)
        return original(*args, **kwargs)

    monkeypatch.setattr(rules, "is_expired", blocking_is_expired)
    runs: list[str] = []
    lock = threading.Lock()

    @entrypoint
    def operation(label: str) -> dict[str, Any]:
        with lock:
            runs.append(label)
        User.objects.create(username=f"lan-{label}", role=Role.GATE)
        return {"label": label}

    results: list[Any] = [None, None]

    def call(index: int) -> None:
        try:
            start.wait(timeout=10)
            results[index] = operation.idempotent(make(), f"luong-{index}")
        except Exception as error:  # noqa: BLE001 (trả về để test kiểm)
            results[index] = error
        finally:
            connections.close_all()

    threads = [threading.Thread(target=call, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not any(thread.is_alive() for thread in threads), "Luồng bị treo."
    assert len(runs) == 1, results
    assert sorted(reply.replayed for reply in results) == [False, True]
    assert results[0].body == results[1].body == {"ket_qua": {"label": runs[0]}}
    assert User.objects.filter(username__startswith="lan-").count() == 1
    record = IdempotencyRecord.objects.get()
    assert record.response_body == {"ket_qua": {"label": runs[0]}}
    assert timezone.now() - record.created_at < timedelta(minutes=1)
