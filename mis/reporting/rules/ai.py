"""Dữ liệu lịch sử cho AI (FR-21, AD-15; story 8.5 phần A): dựng một lượt container
từ sổ OperationEvent.

Python thuần (AD-2): `reporting.services.ai_container_visits` nạp sự kiện của các lượt
qua `audit.services.history_events` rồi truyền giá trị thuần vào `visit_history`.

Một lượt dựng từ các sự kiện **hợp lệ** có `occurred_at < cut`, theo `id` tăng dần
(AD-10: gộp theo `id`, `occurred_at` chỉ để lọc và hiển thị). Hợp lệ là sự kiện vị trí
không có `cause = UNDO` và chưa bị hoàn tác, như các KPI dùng:
- `yard_in_at`: PLACE hợp lệ đầu tiên (cùng nghĩa với `audit.first_place_times`);
- `positions`: mỗi PLACE/MOVE hợp lệ mở một đoạn ở ô đích, đoạn trước kết thúc lúc
  đoạn sau bắt đầu; REMOVE hợp lệ đóng đoạn đang mở và cho `yard_out_at`, `exit`;
  đoạn còn mở tại `cut` có `to` None; PLACE/MOVE không có ô đích thì bỏ qua (không
  đóng đoạn đang mở). Gộp theo `id` nên giờ có thể lệch thứ tự: `to` được kẹp không
  trước `from_`;
- `dwell_hours`: `yard_out_at - yard_in_at` theo giờ, làm tròn 0,01 (nửa lên, bằng số
  nguyên như KPI dwell), không âm; chưa ra thì None;
- `simulated`: có ít nhất một sự kiện (mọi loại, kể cả đã bị hoàn tác) mang cờ giả lập.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import replace
from typing import TYPE_CHECKING

from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import YardExit
from mis.operations.rules.work_order import TargetSource
from mis.reporting.rules.kpi import MICROSECONDS_PER_HOUR
from mis.reporting.rules.kpi import microseconds

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

# Làm tròn `dwell_hours` tới 0,01 giờ.
_HUNDREDTHS = 100


@dataclass(frozen=True, slots=True)
class VisitEvent:
    """Một sự kiện của lượt (mọi loại), đã nạp từ sổ.

    - `slot`: mã ô đích `BLOCK-bay-row-tier` (PLACE, MOVE), không có thì None;
    - `exit_via`: chỉ REMOVE;
    - `suggestion_source`, `fallback_version`: mã thô lúc ghi, trống thì None;
    - `reversed`: đã bị bù bằng một sự kiện hoàn tác.
    """

    id: int
    occurred_at: datetime
    kind: EventKind
    cause: EventCause
    slot: str | None
    exit_via: YardExit | None
    suggestion_source: str | None
    fallback_version: str | None
    reversed: bool
    simulated: bool


@dataclass(frozen=True, slots=True)
class Position:
    """Một đoạn vị trí của lượt: ô `slot` từ `from_` tới `to` (None khi còn nằm ở ô đó
    tại mốc cắt), kèm nguồn thao tác và nguồn gợi ý ô của sự kiện mở đoạn."""

    slot: str
    from_: datetime
    to: datetime | None
    cause: EventCause
    suggestion_source: TargetSource | None
    fallback_version: str | None


@dataclass(frozen=True, slots=True)
class VisitHistory:
    """Phần lịch sử của một lượt: vào/ra bãi, dwell, đoạn vị trí, cờ giả lập."""

    yard_in_at: datetime | None
    yard_out_at: datetime | None
    exit: YardExit | None
    dwell_hours: float | None
    simulated: bool
    positions: list[Position]


def target_source(value: str | None) -> TargetSource | None:
    """`TargetSource` của mã lưu trong sổ; trống hay mã lạ thì None."""
    if not value:
        return None
    try:
        return TargetSource(value)
    except ValueError:
        return None


def dwell_hours(yard_in_at: datetime, yard_out_at: datetime) -> float:
    """`yard_out_at - yard_in_at` theo giờ, làm tròn 0,01 nửa lên bằng số nguyên (cùng
    phép trừ với KPI dwell: micro giây của khoảng); âm (giờ ghi lệch thứ tự `id`) thì
    0."""
    micros = max(microseconds(yard_out_at - yard_in_at), 0)
    unit = MICROSECONDS_PER_HOUR
    hundredths = (2 * _HUNDREDTHS * micros + unit) // (2 * unit)
    return hundredths / _HUNDREDTHS


def is_valid(event: VisitEvent) -> bool:
    """Sự kiện vị trí hợp lệ: PLACE/MOVE/REMOVE, không phải hoàn tác, chưa bị bù."""
    return (
        event.kind in {EventKind.PLACE, EventKind.MOVE, EventKind.REMOVE}
        and event.cause is not EventCause.UNDO
        and not event.reversed
    )


def visit_history(events: Iterable[VisitEvent], cut: datetime) -> VisitHistory:
    """Lịch sử của một lượt từ `events` (mọi sự kiện của lượt, bất kỳ thứ tự): chỉ dùng
    sự kiện có `occurred_at < cut`, sắp theo `id`. Xem docstring module."""
    ordered = sorted(
        (event for event in events if event.occurred_at < cut),
        key=lambda event: event.id,
    )
    simulated = any(event.simulated for event in ordered)
    yard_in_at: datetime | None = None
    yard_out_at: datetime | None = None
    exit_via: YardExit | None = None
    positions: list[Position] = []
    open_index: int | None = None
    for event in (event for event in ordered if is_valid(event)):
        if event.kind is EventKind.PLACE and yard_in_at is None:
            # Như `audit.first_place_times`: PLACE hợp lệ đầu tiên, có ô hay không.
            yard_in_at = event.occurred_at
        if event.kind is EventKind.REMOVE:
            if open_index is not None:
                positions[open_index] = _close(positions[open_index], event.occurred_at)
                open_index = None
            yard_out_at, exit_via = event.occurred_at, event.exit_via
            continue
        if event.slot is None:
            # Không có ô đích: không mở đoạn, không đóng đoạn đang mở.
            continue
        if open_index is not None:
            positions[open_index] = _close(positions[open_index], event.occurred_at)
        # Đặt lại sau một lần ra (không xảy ra với một lượt): trạng thái cuối thắng.
        yard_out_at, exit_via = None, None
        positions.append(
            Position(
                slot=event.slot,
                from_=event.occurred_at,
                to=None,
                cause=event.cause,
                suggestion_source=target_source(event.suggestion_source),
                fallback_version=event.fallback_version or None,
            ),
        )
        open_index = len(positions) - 1
    return VisitHistory(
        yard_in_at=yard_in_at,
        yard_out_at=yard_out_at,
        exit=exit_via,
        dwell_hours=None
        if yard_in_at is None or yard_out_at is None
        else dwell_hours(yard_in_at, yard_out_at),
        simulated=simulated,
        positions=positions,
    )


def _close(position: Position, at: datetime) -> Position:
    """Đóng đoạn lúc `at`; gộp theo `id` nên `at` có thể sớm hơn `from_` (giờ ghi là lúc
    transaction bắt đầu): kẹp `to` không trước `from_`."""
    return replace(position, to=max(at, position.from_))
