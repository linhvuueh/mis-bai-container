"""Ghi idempotent bằng `Idempotency-Key` (AD-26, story 1.8).

Chỉ `@entrypoint` (`mis/common/entrypoint.py`) chạy phần này, trong transaction của nó;
service bên trong không chạm `IdempotencyRecord`. Phần HTTP (kiểu header, hàm dựng
`Idempotency` từ request) nằm ở lớp api: `mis/common/api.py`. Lớp api:
1. khai header bằng `IdempotencyKeyHeader` (thiếu hoặc không phải UUID: 422
   `VALIDATION_ERROR` ở trường `Idempotency-Key`);
2. dựng `Idempotency` bằng `idempotency(request, key, payload, target=..., body=...)`:
   người gửi, thao tác + id đối tượng, key, `request_hash`, cách tuần tự hóa DTO;
3. gọi vỏ `services.<thao_tác>.idempotent(idem, *tham_số)`, nhận `Reply` (mã HTTP và
   body JSON) rồi trả nguyên.

Trong transaction (`run_idempotent`):
- câu lệnh đầu tiên là `INSERT … ON CONFLICT DO NOTHING`, trước mọi kiểm khác. Trùng
  một bản ghi chưa commit (yêu cầu cùng key đang chạy) thì chính câu INSERT này chờ
  transaction kia kết thúc;
- trùng key thì đọc bản ghi bằng `SELECT … FOR UPDATE`: cùng `request_hash` thì trả lại
  mã và body đã lưu, không chạy thao tác lần hai; khác `request_hash` thì 422
  `IDEMPOTENCY_MISMATCH`; bản ghi quá 24 giờ thì coi như key mới và yêu cầu này giành
  lại bản ghi (khóa dòng giữ cho hai yêu cầu cùng giành lại một bản ghi quá hạn đi lần
  lượt);
- thao tác xong thì lưu phản hồi (luôn 2xx) cùng transaction. `DomainError` làm
  rollback cả bản ghi, nên lần gửi lại chạy lại từ đầu.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

from django.db import connection
from django.db import models

from mis.common import clock
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.models import IdempotencyRecord
from mis.common.rules import idempotency as rules

if TYPE_CHECKING:
    from collections.abc import Callable
    from uuid import UUID


@dataclass(frozen=True, slots=True)
class IdempotentRequest:
    """Một yêu cầu mang `Idempotency-Key`: (người gửi, route, key) là duy nhất. `route`
    là thao tác + id đối tượng (vd. `lock_account/12`), không phải đường dẫn thô."""

    user_id: int
    route: str
    key: UUID
    request_hash: str


@dataclass(frozen=True, slots=True)
class Reply:
    """Phản hồi của một lời gọi idempotent, lớp api trả nguyên."""

    status: int
    # Không vào repr: body có thể chứa mật khẩu tạm (đặt lại mật khẩu), không để lọt
    # vào log, traceback hay trang lỗi.
    body: Any = field(repr=False)
    # Phản hồi đã lưu từ lần gửi trước (thao tác không chạy lần này).
    replayed: bool = False


@dataclass(frozen=True, slots=True)
class Idempotency[R]:
    """Phần lớp api đưa cho `@entrypoint`: yêu cầu và cách tuần tự hóa DTO `R`."""

    request: IdempotentRequest
    # Body JSON trả cho lần chạy này.
    body: Callable[[R], Any]
    # Body JSON lưu để trả cho lần gửi lại; None là giống `body`. Phản hồi có bí mật
    # (mật khẩu tạm) truyền bản đã bỏ bí mật, để CSDL không giữ bí mật đó.
    replay_body: Callable[[R], Any] | None = None
    # Mã HTTP khi thao tác thành công (luôn 2xx: chỉ phản hồi 2xx được lưu).
    status: int = HTTPStatus.OK

    def __post_init__(self) -> None:
        if not rules.is_success(self.status):
            msg = f"Chỉ lưu phản hồi 2xx cho Idempotency-Key, nhận {self.status}."
            raise ValueError(msg)


def run_idempotent[R](idempotency: Idempotency[R], call: Callable[[], R]) -> Reply:
    """Chạy `call` đúng một lần cho mỗi key. Chỉ `@entrypoint` gọi, trong transaction
    vừa mở (chưa chạy câu lệnh nào khác)."""
    request = idempotency.request
    stored = _claim(request)
    if stored is not None:
        return stored
    result = call()
    body = idempotency.body(result)
    replay_body = (
        body if idempotency.replay_body is None else idempotency.replay_body(result)
    )
    _records(request).update(
        response_status=idempotency.status,
        response_body=replay_body,
    )
    return Reply(status=idempotency.status, body=body)


def _records(request: IdempotentRequest) -> models.QuerySet[IdempotencyRecord]:
    return IdempotencyRecord.objects.filter(
        user_id=request.user_id,
        route=request.route,
        key=request.key,
    )


def _insert(request: IdempotentRequest) -> bool:
    """Giành key: True khi vừa thêm bản ghi. Trùng một bản ghi chưa commit thì
    PostgreSQL chờ transaction kia kết thúc rồi mới trả lời."""
    # Tên bảng lấy từ model (không từ dữ liệu người gửi); giá trị đi qua tham số.
    table = connection.ops.quote_name(IdempotencyRecord._meta.db_table)  # noqa: SLF001
    sql = (
        f"INSERT INTO {table} (user_id, route, key, request_hash, created_at) "  # noqa: S608
        "VALUES (%s, %s, %s, %s, mis_now()) "
        "ON CONFLICT (user_id, route, key) DO NOTHING RETURNING id"
    )
    with connection.cursor() as cursor:
        cursor.execute(
            sql,
            [request.user_id, request.route, request.key, request.request_hash],
        )
        return cursor.fetchone() is not None


def _claim(request: IdempotentRequest) -> Reply | None:
    """None: yêu cầu này giữ key và chạy thao tác. Reply: phản hồi đã lưu (gửi lại)."""
    # Lần hai chỉ xảy ra khi bản ghi trùng bị xóa giữa INSERT và SELECT (dọn bảng).
    for _ in range(2):
        if _insert(request):
            return None
        record = _records(request).select_for_update().first()
        if record is not None:
            break
    else:
        msg = "Không giành được cũng không đọc được bản ghi Idempotency-Key."
        raise RuntimeError(msg)
    if rules.is_expired(record.created_at, clock.now()):
        # Quá 24 giờ: coi như key mới, yêu cầu này giành lại bản ghi (đang khóa dòng,
        # nên yêu cầu khác cùng key chờ tới khi yêu cầu này commit hoặc rollback).
        _records(request).update(
            request_hash=request.request_hash,
            response_status=None,
            response_body=None,
            created_at=models.Func(
                function="mis_now",
                output_field=models.DateTimeField(),
            ),
        )
        return None
    if record.request_hash != request.request_hash:
        raise DomainError(ErrorCode.IDEMPOTENCY_MISMATCH)
    if record.response_status is None:
        # Bản ghi đã commit luôn có phản hồi (lưu cùng transaction với thao tác).
        msg = f"Bản ghi Idempotency-Key {record.pk} đã commit mà chưa có phản hồi."
        raise AssertionError(msg)
    return Reply(
        status=record.response_status,
        body=record.response_body,
        replayed=True,
    )
