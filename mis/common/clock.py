"""Đồng hồ hệ thống dùng chung (AD-10; story 8.7 phần A).

Một nguồn giờ cho cả hệ thống:
- Python gọi `clock.now()`. Đây là module duy nhất được gọi `timezone.now()`.
- CSDL gọi hàm SQL `mis_now()` (thay `now()`: giờ bắt đầu transaction) và
  `mis_statement_now()` (thay `statement_timestamp()`: giờ câu lệnh). Hàm
  `mis_simulated()` cho biết phiên có đang mô phỏng không; hai sổ của `audit` lấy cột
  `simulated` từ hàm này. Ba hàm tạo ở migration `common/0008_clock_functions`.

Bình thường không có mô phỏng: `clock.now()` là `timezone.now()`, `mis_now()` là
`now()`, `mis_statement_now()` là `statement_timestamp()`, nên hành vi y như trước.

Chỉ lệnh nạp lịch sử giả lập (story 8.7 phần B) bật mô phỏng:

```python
with clock.simulation(start) as sim:
    for step in steps:
        sim.set(step.at)
        gate_services.register_gate_in(...)   # vỏ @entrypoint
```

Khi mô phỏng, cả giờ Python (contextvar) lẫn giờ CSDL (setting `mis.sim_now` của
phiên) đứng yên ở giờ mô phỏng cho tới lần `set()` sau; `mis_now()` và
`mis_statement_now()` cùng trả giờ đó.

Setting CSDL đặt bằng `set_config('mis.sim_now', …, false)`, ở mức phiên (không
`SET LOCAL`), để các transaction `@entrypoint` nối tiếp cùng thấy. Lưu ý:
- gọi `simulation()` hay `set()` trong một transaction mà transaction đó rollback thì
  setting cũng trở lại giá trị trước đó (hành vi của PostgreSQL). Trong test bọc
  transaction (Django `TestCase`), setting tự mất khi test rollback;
- setting gắn với kết nối CSDL của thread hiện tại: thread khác (kết nối khác) và
  request web không thấy. Kết nối bị đóng rồi mở lại giữa chừng thì mất setting, nên
  lệnh nạp chạy trên một kết nối và không đóng kết nối khi đang mô phỏng.

Giờ mô phỏng không được vượt giờ thật (`ValueError`): mọi chỗ so "đã qua hay chưa"
(ảnh chụp tồn bãi, hạn job) giả định giờ hệ thống không ở tương lai.

Cố ý giữ giờ thật, không theo đồng hồ này: các cửa sổ giới hạn tần suất và khóa đăng
nhập dùng `time.time()` (`common/ext.py`, `identity/adapters.py`). Chúng đo khoảng
thời gian thật giữa các request, không phải giờ nghiệp vụ, nên nằm ngoài test chặn hồi
quy.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC
from typing import TYPE_CHECKING

from django.db import DatabaseError
from django.db import connection
from django.utils import timezone

if TYPE_CHECKING:
    from collections.abc import Iterator
    from datetime import datetime

# Tên setting tùy biến của PostgreSQL mà ba hàm SQL đọc.
SIM_SETTING = "mis.sim_now"

_sim_now: ContextVar[datetime | None] = ContextVar("mis_sim_now", default=None)


def now() -> datetime:
    """Giờ hiện tại, có múi giờ: giờ mô phỏng khi đang mô phỏng, không thì giờ thật."""
    simulated = _sim_now.get()
    return simulated if simulated is not None else timezone.now()


def is_simulating() -> bool:
    """Đang ở trong khối `simulation()` của context hiện tại."""
    return _sim_now.get() is not None


def _require_aware(at: datetime, name: str) -> None:
    if timezone.is_naive(at):
        msg = f"{name} phải có múi giờ: {at!r}."
        raise ValueError(msg)


def _require_not_future(at: datetime, name: str) -> None:
    real = timezone.now()
    if at > real:
        msg = f"{name} không được sau giờ thật: {at.isoformat()} > {real.isoformat()}."
        raise ValueError(msg)


def _set_db(value: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config(%s, %s, false)", [SIM_SETTING, value])


class Simulation:
    """Điều khiển giờ mô phỏng bên trong `simulation()`. Hết hiệu lực khi khối `with`
    thoát: `set`/`now` sau đó là `RuntimeError`, kể cả khi đang có mô phỏng khác."""

    def __init__(self) -> None:
        self._active = True

    def _current(self) -> datetime:
        current = _sim_now.get()
        if not self._active or current is None:
            msg = "Simulation đã kết thúc: chỉ dùng bên trong khối clock.simulation()."
            raise RuntimeError(msg)
        return current

    def set(self, at: datetime) -> None:
        """Dời giờ mô phỏng tới `at` (có múi giờ, không lùi so với giờ mô phỏng hiện
        tại, không sau giờ thật; sai thì `ValueError`). Đặt cả contextvar lẫn setting
        CSDL của phiên."""
        current = self._current()
        _require_aware(at, "at")
        if at < current:
            msg = f"Không lùi giờ mô phỏng: {at.isoformat()} < {current.isoformat()}."
            raise ValueError(msg)
        _require_not_future(at, "at")
        _apply(at)

    @property
    def now(self) -> datetime:
        """Giờ mô phỏng hiện tại."""
        return self._current()


def _apply(at: datetime) -> None:
    moment = at.astimezone(UTC)
    _set_db(moment.isoformat())
    _sim_now.set(moment)


def _reset_db() -> None:
    """Trả setting CSDL về rỗng. Transaction bao ngoài đã hỏng (sẽ rollback) thì bỏ
    qua: rollback tự đưa setting về giá trị trước transaction, như `set_config` đã
    gọi trong transaction đó."""
    if connection.in_atomic_block and connection.needs_rollback:
        return
    try:
        _set_db("")
    except DatabaseError:
        if not connection.in_atomic_block:
            raise


@contextmanager
def simulation(start: datetime) -> Iterator[Simulation]:
    """Bật đồng hồ mô phỏng từ `start` (có múi giờ, không sau giờ thật; sai thì
    `ValueError`).

    Không lồng: gọi khi đang mô phỏng thì `RuntimeError`. Khi thoát (kể cả do lỗi),
    trả setting CSDL về rỗng và xóa contextvar. Xem docstring module về phạm vi của
    setting CSDL (mức phiên, rollback trả lại giá trị cũ)."""
    _require_aware(start, "start")
    _require_not_future(start, "start")
    if is_simulating():
        msg = "clock.simulation() không lồng: đang mô phỏng rồi."
        raise RuntimeError(msg)
    token = _sim_now.set(None)
    handle = Simulation()
    try:
        _apply(start)
        yield handle
    finally:
        handle._active = False  # noqa: SLF001
        try:
            _reset_db()
        finally:
            _sim_now.reset(token)
