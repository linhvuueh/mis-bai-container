"""Lớp services của `audit` (AD-2, AD-10, AD-28).

- `record()`: cách duy nhất ghi nhật ký kiểm toán, gọi từ hàm lõi của service khác
  trong transaction của `@entrypoint`.
- `list_entries()`: đọc nhật ký, phân trang keyset, cho `GET /api/audit-entries`.
- `record_event()` (story 2.5): cách duy nhất ghi sổ thao tác vị trí
  (OperationEvent), `yard.services` gọi (đổi vị trí) và `gate.services` gọi (mốc cổng
  GATE_IN, story 5.4 phần A; GATE_OUT, story 5.8 phần A), trong transaction của
  `@entrypoint`.
- `last_position_events()` (story 2.8): sự kiện PLACE/MOVE gần nhất tới một ô của
  từng lượt container, cho panel ô của mặt cắt bay (`reporting`). Chỉ đọc.
- `events_for_containers()` (story 2.9): mọi sự kiện vị trí của các lượt container,
  cho vòng đời ở tra cứu container (`reporting`). Chỉ đọc.
- `position_events_between()`, `first_place_times()`, `position_events_before()`
  (story 8.1): sự kiện vị trí trong khoảng (kèm cờ bị bù), PLACE đầu tiên của từng
  lượt, sự kiện trước một thời điểm (để gộp tồn bãi), cho KPI của `reporting`. Chỉ
  đọc.
- `list_position_events()` (story 8.3 phần A): sự kiện vị trí trong khoảng, lọc
  block/lượt, phân trang keyset, kèm cờ bị bù, cho nhật ký tác nghiệp của báo cáo S2
  (`reporting`). Chỉ đọc.
- `visit_ids_in_yard()`, `history_events()` (story 8.5 phần A): các lượt nằm bãi trong
  một khoảng (keyset theo id lượt, lọc block/lượt) và sự kiện của chúng trước một mốc,
  cho dữ liệu lịch sử AI (`reporting`). Chỉ đọc.
- `event_cut()`, `position_events_through()`, `replay_events()`,
  `has_simulated_events()` (story 8.6 phần B): mốc cắt theo `id` tại một thời điểm,
  sự kiện vị trí tới một mốc cắt (ảnh chụp tồn bãi), sự kiện theo khoảng `id` (không
  có tác nhân) và dấu có dữ liệu giả lập, cho replay của Unity (`reporting`). Chỉ đọc.
- `latest_order_event()`, `get_undoable_event()`, `touched_after()` (story 4.11 phần
  A): sự kiện gốc của một lệnh kèm cờ bị bù, và "đã có sự kiện nào chạm lượt hay chồng
  sau sự kiện gốc", cho hoàn tác (`operations`, `yard`). Chỉ đọc.
- `latest_entry()` (story 5.11 phần A): nhật ký mới nhất của một hành động trên một
  đối tượng (người đã xác nhận gate-in), cho hoàn tác gate-in (`gate`). Chỉ đọc.

`audit` chỉ import `common` (AD-4).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from django.db.models import Exists
from django.db.models import Max
from django.db.models import OuterRef
from django.db.models import Q
from django.db.models import Subquery

from mis.audit.models import SOURCE_SLOT
from mis.audit.models import TARGET_SLOT
from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.audit.rules import entries
from mis.audit.rules import events
from mis.audit.rules import filters as filters_rules
from mis.common.actors import ActorKind
from mis.common.correlation import current_correlation_id
from mis.common.entrypoint import require_transaction
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import Page
from mis.common.pagination import decode_cursor
from mis.common.pagination import keyset_page

if TYPE_CHECKING:
    from collections.abc import Collection
    from collections.abc import Iterable
    from collections.abc import Mapping
    from datetime import datetime
    from uuid import UUID

    from django.db.models import QuerySet

    from mis.audit.rules.events import EventCause
    from mis.audit.rules.events import EventKind
    from mis.audit.rules.events import EventOrder
    from mis.audit.rules.events import EventSlot
    from mis.audit.rules.events import YardExit
    from mis.common.actors import Actor
    from mis.common.rules.slot import Slot


def record(  # noqa: PLR0913 (đủ các phần của một bản ghi AD-10, gọi bằng tên)
    actor: Actor,
    *,
    action: str,
    object_type: str,
    object_id: int,
    object_code: str,
    before: Mapping[str, Any] | None = None,
    after: Mapping[str, Any] | None = None,
    reason: str = "",
) -> None:
    """Ghi một bản ghi nhật ký kiểm toán cho một thực thể bị đổi.

    Phải chạy trong transaction của một lời gọi `@entrypoint` (assert), để thay đổi
    và nhật ký cùng commit hoặc cùng rollback; `correlation_id` lấy từ lời gọi đó.
    `before`/`after` chỉ chứa trạng thái, cờ, mã, id. Mọi chỗ sai (khóa cấm như mật
    khẩu hay dữ liệu cá nhân, giá trị JSON không mã hóa được, `action` sai dạng
    ENTITY_VERB, chuỗi dài quá cột, tác nhân thiếu `label` hoặc id không khớp loại;
    xem `audit/rules/entries.py`) đều ném ValueError (lỗi lập trình) trước INSERT và
    không ghi gì.

    `object_code` là mã lúc ghi. Tên đăng nhập được dùng làm `object_code` của tài
    khoản (định danh, không phải dữ liệu cá nhân); module sau không dùng biển số hay
    tên tài xế làm `object_code`.
    """
    correlation_id = _require_entrypoint("record")
    problems = entries.check_entry(
        actor_kind=actor.kind,
        actor_id=actor.id,
        label=actor.label,
        action=action,
        object_type=object_type,
        object_code=object_code,
        before=before,
        after=after,
        reason=reason,
    )
    label = entries.actor_label(actor.kind, actor.label)
    # Thiếu label thì `problems` đã có câu báo lỗi.
    if problems or label is None:
        raise ValueError(" ".join(problems))
    AuditEntry.objects.create(
        actor_kind=actor.kind,
        actor_id=actor.id,
        actor_label=label,
        on_behalf_of=actor.on_behalf_of,
        action=action,
        object_type=object_type,
        object_id=object_id,
        object_code=object_code,
        before=before,
        after=after,
        reason=reason,
        correlation_id=correlation_id,
    )


def _require_entrypoint(name: str) -> UUID:
    """`correlation_id` của lời gọi `@entrypoint` đang chạy, ngoài đó AssertionError."""
    require_transaction()
    correlation_id = current_correlation_id()
    if correlation_id is None:
        msg = (
            f"audit.services.{name}() phải chạy trong một lời gọi @entrypoint (để có "
            "correlation_id), không trong transaction.atomic tự mở."
        )
        raise AssertionError(msg)
    return correlation_id


def _slot_columns(prefix: str, value: EventSlot | None) -> dict[str, Any]:
    slot_fields = SOURCE_SLOT if prefix == "src_" else TARGET_SLOT
    return {
        f"{prefix}block_id": value.block_id if value is not None else None,
        f"{prefix}block_code": value.slot.block_code if value is not None else "",
        **slot_fields.values(value.slot if value is not None else None),
    }


def record_event(  # noqa: PLR0913 (đủ các phần của một sự kiện AD-10, gọi bằng tên)
    actor: Actor,
    *,
    kind: EventKind,
    cause: EventCause,
    container_id: int,
    container_number: str,
    source: EventSlot | None = None,
    target: EventSlot | None = None,
    exit_via: YardExit | None = None,
    order: EventOrder | None = None,
    reverses_id: int | None = None,
) -> int:
    """Ghi một sự kiện vị trí (OperationEvent) và trả id của nó.

    Cách duy nhất ghi sổ thao tác vị trí. Loại đổi vị trí (PLACE/MOVE/REMOVE) chỉ
    `yard.services` gọi; mốc cổng (GATE_IN, GATE_OUT) chỉ `gate.services` gọi.
    Luôn trong transaction của một lời gọi `@entrypoint` (assert, như `record()`): sự
    kiện và claim (hoặc trạng thái lượt xe) cùng commit hoặc cùng rollback,
    `correlation_id` lấy từ lời gọi đó. Sự kiện sai hình dạng (ô
    nguồn/đích theo `kind`, `exit_via`, `order` khi `cause = ORDER`, `reverses_id`
    khi và chỉ khi `cause = UNDO`, mã có chữ tự do;
    xem `audit/rules/events.py`) là ValueError trước INSERT, không ghi gì.
    """
    correlation_id = _require_entrypoint("record_event")
    problems = events.check_event(
        kind=kind,
        cause=cause,
        container_number=container_number,
        source=source,
        target=target,
        exit_via=exit_via,
        order=order,
        actor_kind=actor.kind,
        actor_id=actor.id,
        reverses_id=reverses_id,
    )
    if problems:
        raise ValueError(" ".join(problems))
    event = OperationEvent.objects.create(
        kind=kind.value,
        cause=cause.value,
        container_id=container_id,
        container_number=container_number,
        **_slot_columns("src_", source),
        **_slot_columns("dst_", target),
        exit_via=exit_via.value if exit_via is not None else "",
        order_id=order.order_id if order is not None else None,
        order_kind=order.order_kind if order is not None else "",
        equipment_id=order.equipment_id if order is not None else None,
        suggestion_source=(order.suggestion_source or "") if order is not None else "",
        fallback_version=(order.fallback_version or "") if order is not None else "",
        reverses_id=reverses_id,
        actor_kind=actor.kind.value,
        actor_id=actor.id,
        on_behalf_of=actor.on_behalf_of,
        correlation_id=correlation_id,
    )
    return event.pk


@dataclass(frozen=True, slots=True)
class EntryFilters:
    """Bộ lọc của danh sách nhật ký; trường None là không lọc theo trường đó."""

    actor_kind: ActorKind | None = None
    actor_id: int | None = None
    object_type: str | None = None
    object_id: int | None = None
    # Từ thời điểm này (gồm cả nó) đến trước `to` (không gồm `to`).
    from_: datetime | None = None
    to: datetime | None = None


def list_entries(
    filters: EntryFilters,
    *,
    cursor: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> Page[AuditEntry]:
    """Nhật ký mới nhất trước, keyset theo (occurred_at, id). Chỉ đọc, không cần
    transaction.

    DomainError 422 `VALIDATION_ERROR` khi cursor sai hoặc bộ lọc mơ hồ (`actor_id`
    thiếu `actor_kind`, `object_id` thiếu `object_type`, `from` không trước `to`;
    xem `audit/rules/filters.py`).

    `occurred_at` là lúc transaction ghi bắt đầu, không phải lúc commit: một bản ghi
    commit muộn có thể xếp dưới các dòng đã đọc. Vì vậy `from` hay cursor không dùng
    được làm mốc để chỉ tải phần mới (làm mới tăng dần); muốn làm mới thì đọc lại từ
    trang đầu.
    """
    problems = filters_rules.check_filters(
        actor_kind=filters.actor_kind,
        actor_id=filters.actor_id,
        object_type=filters.object_type,
        object_id=filters.object_id,
        from_=filters.from_,
        to=filters.to,
    )
    if problems:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=problems)
    queryset = AuditEntry.objects.all()
    if filters.actor_kind is not None:
        queryset = queryset.filter(actor_kind=filters.actor_kind)
    if filters.actor_id is not None:
        queryset = queryset.filter(actor_id=filters.actor_id)
    if filters.object_type is not None:
        queryset = queryset.filter(object_type=filters.object_type)
    if filters.object_id is not None:
        queryset = queryset.filter(object_id=filters.object_id)
    if filters.from_ is not None:
        queryset = queryset.filter(occurred_at__gte=filters.from_)
    if filters.to is not None:
        queryset = queryset.filter(occurred_at__lt=filters.to)
    return keyset_page(queryset, cursor=cursor, limit=limit)


@dataclass(frozen=True, slots=True)
class PositionEvent:
    """Sự kiện gần nhất đưa một lượt container tới một ô (PLACE hoặc MOVE)."""

    id: int
    kind: EventKind
    cause: EventCause
    # Nguồn gợi ý ô (vd. `OPTIMIZER`); None khi không có (seed, import, sửa tay).
    suggestion_source: str | None
    occurred_at: datetime


def last_position_events(
    pairs: Iterable[tuple[int, EventSlot]],
) -> dict[tuple[int, EventSlot], PositionEvent]:
    """Với mỗi `(id lượt container, ô)`, sự kiện PLACE/MOVE có `id` lớn nhất đưa lượt
    đó tới đúng ô đó (cùng id block, bay, row, tier). Cặp không có sự kiện nào thì
    không có khóa. Một câu SQL (`DISTINCT ON`) dù bao nhiêu cặp; không có cặp nào thì
    không truy vấn. Chỉ đọc, không cần transaction.

    Sắp theo `id`, không theo `occurred_at` (`now()` lúc transaction bắt đầu, nhiều sự
    kiện có thể cùng thời điểm).
    """
    wanted = set(pairs)
    if not wanted:
        return {}
    condition = Q()
    for container_id, slot in wanted:
        condition |= Q(
            container_id=container_id,
            dst_block_id=slot.block_id,
            **TARGET_SLOT.lookup(slot.slot),
        )
    keys = ("container_id", "dst_block_id", *TARGET_SLOT.columns)
    rows = (
        OperationEvent.objects.filter(
            condition,
            kind__in=[events.EventKind.PLACE.value, events.EventKind.MOVE.value],
        )
        .order_by(*keys, "-id")
        .distinct(*keys)
        .values_list(*keys, "id", "kind", "cause", "suggestion_source", "occurred_at")
    )
    # Khóa so khớp là id block và ba cột ô (mã block của `Slot` không tham gia), dựng
    # theo đúng thứ tự cột `keys` của câu SQL.
    asked: dict[tuple[int, ...], list[tuple[int, EventSlot]]] = {}
    for container_id, slot in wanted:
        columns = {
            "container_id": container_id,
            "dst_block_id": slot.block_id,
            **TARGET_SLOT.lookup(slot.slot),
        }
        key = tuple(columns[name] for name in keys)
        asked.setdefault(key, []).append((container_id, slot))
    result: dict[tuple[int, EventSlot], PositionEvent] = {}
    for *key, event_id, kind, cause, suggestion_source, occurred_at in rows:
        event = PositionEvent(
            id=event_id,
            kind=events.EventKind(kind),
            cause=events.EventCause(cause),
            suggestion_source=suggestion_source or None,
            occurred_at=occurred_at,
        )
        for pair in asked.get(tuple(key), []):
            result[pair] = event
    return result


@dataclass(frozen=True, slots=True)
class ContainerEvent:
    """Một sự kiện vị trí trong vòng đời một lượt container (story 2.9). Không có tác
    nhân hay dữ liệu cá nhân: chỉ loại, nguồn, ô, nơi rời bãi, nguồn gợi ý ô, sự kiện bị
    hoàn tác, thời điểm."""

    id: int
    kind: EventKind
    cause: EventCause
    # Ô nguồn (MOVE, REMOVE) và ô đích (PLACE, MOVE); không có thì None.
    src: Slot | None
    dst: Slot | None
    # Chỉ REMOVE.
    exit_via: YardExit | None
    suggestion_source: str | None
    reverses_id: int | None
    occurred_at: datetime


def events_for_containers(
    container_ids: Iterable[int],
) -> dict[int, list[ContainerEvent]]:
    """Mọi OperationEvent của các lượt container theo id lượt, mỗi lượt theo `id` tăng
    dần (thứ tự ghi; `occurred_at` có thể trùng nhau). Lượt không có sự kiện nào thì
    không có khóa. Một câu SQL dù bao nhiêu lượt, bao nhiêu sự kiện; không có id nào
    thì không truy vấn. Chỉ đọc, không cần transaction."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    rows = (
        OperationEvent.objects.filter(container_id__in=ids)
        .order_by("container_id", "id")
        .values(
            "id",
            "container_id",
            "kind",
            "cause",
            "src_block_code",
            *SOURCE_SLOT.columns,
            "dst_block_code",
            *TARGET_SLOT.columns,
            "exit_via",
            "suggestion_source",
            "reverses_id",
            "occurred_at",
        )
    )
    result: dict[int, list[ContainerEvent]] = {}
    for row in rows:
        result.setdefault(row["container_id"], []).append(
            ContainerEvent(
                id=row["id"],
                kind=events.EventKind(row["kind"]),
                cause=events.EventCause(row["cause"]),
                src=SOURCE_SLOT.to_slot(row, row["src_block_code"]),
                dst=TARGET_SLOT.to_slot(row, row["dst_block_code"]),
                exit_via=events.YardExit(row["exit_via"]) if row["exit_via"] else None,
                suggestion_source=row["suggestion_source"] or None,
                reverses_id=row["reverses_id"],
                occurred_at=row["occurred_at"],
            ),
        )
    return result


# ---------------------------------------------------------------------------
# Đọc cho KPI của `reporting` (Epic 8; story 8.1). Chỉ đọc, không cần transaction
# (bên gọi cần các câu khớp nhau thì chạy trong một snapshot).
# ---------------------------------------------------------------------------

_POSITION_KIND_VALUES = (
    events.EventKind.PLACE.value,
    events.EventKind.MOVE.value,
    events.EventKind.REMOVE.value,
)


@dataclass(frozen=True, slots=True)
class RangeEvent:
    """Một sự kiện vị trí trong khoảng thời gian, cho KPI.

    - `block_code`: block của sự kiện: ô đích với PLACE/MOVE, ô nguồn với REMOVE;
    - `order_kind`: loại lệnh (chỉ khi `cause = ORDER`), không có thì None;
    - `reversed`: đã bị bù (có sự kiện UNDO trỏ tới nó qua `reverses_id`).
    """

    id: int
    occurred_at: datetime
    kind: EventKind
    cause: EventCause
    container_id: int
    block_code: str
    order_kind: str | None
    equipment_id: int | None
    reversed: bool


def position_events_between(
    start: datetime,
    end: datetime,
    *,
    kinds: Iterable[EventKind] | None = None,
    causes: Iterable[EventCause] | None = None,
    container_ids: Iterable[int] | None = None,
) -> list[RangeEvent]:
    """Sự kiện vị trí (PLACE/MOVE/REMOVE) có `start <= occurred_at < end`, theo `id`
    tăng dần, kèm cờ bị bù (một câu SQL, `EXISTS` trên `reverses_id`).

    - `kinds`: chỉ các loại vị trí này (None là cả ba; mốc cổng không bao giờ có);
    - `causes`: chỉ các nguồn này (None là mọi nguồn);
    - `container_ids`: chỉ các lượt này (None là mọi lượt; rỗng thì không truy vấn).
    """
    wanted_kinds = (
        _POSITION_KIND_VALUES
        if kinds is None
        else tuple(kind.value for kind in kinds if kind.value in _POSITION_KIND_VALUES)
    )
    ids = None if container_ids is None else sorted(set(container_ids))
    if not wanted_kinds or ids == []:
        return []
    queryset = OperationEvent.objects.filter(
        kind__in=wanted_kinds,
        occurred_at__gte=start,
        occurred_at__lt=end,
    )
    if causes is not None:
        queryset = queryset.filter(cause__in=[cause.value for cause in causes])
    if ids is not None:
        queryset = queryset.filter(container_id__in=ids)
    rows = (
        queryset.annotate(is_reversed=_reversed())
        .order_by("id")
        .values_list(
            "id",
            "occurred_at",
            "kind",
            "cause",
            "container_id",
            "src_block_code",
            "dst_block_code",
            "order_kind",
            "equipment_id",
            "is_reversed",
        )
    )
    return [
        RangeEvent(
            id=event_id,
            occurred_at=occurred_at,
            kind=events.EventKind(kind),
            cause=events.EventCause(cause),
            container_id=container_id,
            block_code=src_code if kind == events.EventKind.REMOVE else dst_code,
            order_kind=order_kind or None,
            equipment_id=equipment_id,
            reversed=is_reversed,
        )
        for (
            event_id,
            occurred_at,
            kind,
            cause,
            container_id,
            src_code,
            dst_code,
            order_kind,
            equipment_id,
            is_reversed,
        ) in rows
    ]


def _reversed() -> Exists:
    """Sự kiện đã bị bù: có sự kiện UNDO trỏ tới nó qua `reverses_id`."""
    return Exists(
        OperationEvent.objects.filter(
            cause=events.EventCause.UNDO.value,
            reverses_id=OuterRef("pk"),
        ),
    )


def first_place_times(container_ids: Iterable[int]) -> dict[int, datetime]:
    """`occurred_at` của sự kiện PLACE đầu tiên (theo `id`) của từng lượt, không tính
    PLACE của hoàn tác (`cause = UNDO`) và PLACE đã bị bù. Lượt không có PLACE như vậy
    thì không có khóa. Một câu SQL (`DISTINCT ON`); không có id nào thì không truy
    vấn."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    rows = (
        OperationEvent.objects.filter(
            container_id__in=ids,
            kind=events.EventKind.PLACE.value,
        )
        .exclude(cause=events.EventCause.UNDO.value)
        .exclude(_reversed())
        .order_by("container_id", "id")
        .distinct("container_id")
        .values_list("container_id", "occurred_at")
    )
    return dict(rows)


@dataclass(frozen=True, slots=True)
class SlotEvent:
    """Một sự kiện vị trí kèm ô, để gộp ra tồn bãi (`yard.rules.replay`): PLACE có
    `target`, MOVE có cả hai, REMOVE có `source`."""

    id: int
    occurred_at: datetime
    kind: EventKind
    container_id: int
    source: Slot | None
    target: Slot | None


def position_events_before(at: datetime) -> list[SlotEvent]:
    """Sự kiện vị trí (PLACE/MOVE/REMOVE, mọi nguồn) tới mốc `at`, theo `id` tăng dần.

    Mốc cắt theo `id` (AD-10: gộp theo `id`, `occurred_at` là lúc transaction bắt đầu):
    lấy `id` lớn nhất trong các sự kiện có `occurred_at < at`, rồi mọi sự kiện có `id`
    không lớn hơn. Cắt theo `occurred_at` có thể lấy sự kiện sau mà bỏ sự kiện trước của
    cùng một chuỗi (gộp ra mâu thuẫn). Hai câu SQL."""
    cutoff = OperationEvent.objects.filter(
        kind__in=_POSITION_KIND_VALUES,
        occurred_at__lt=at,
    ).aggregate(cutoff=Max("id"))["cutoff"]
    if cutoff is None:
        return []
    return position_events_through(cutoff)


def position_events_through(cut: int) -> list[SlotEvent]:
    """Sự kiện vị trí (PLACE/MOVE/REMOVE, mọi nguồn) có `id <= cut`, theo `id` tăng
    dần. Một câu SQL; `cut` < 1 thì không truy vấn."""
    if cut < 1:
        return []
    rows = (
        OperationEvent.objects.filter(
            kind__in=_POSITION_KIND_VALUES,
            id__lte=cut,
        )
        .order_by("id")
        .values(
            "id",
            "occurred_at",
            "kind",
            "container_id",
            "src_block_code",
            *SOURCE_SLOT.columns,
            "dst_block_code",
            *TARGET_SLOT.columns,
        )
    )
    return [
        SlotEvent(
            id=row["id"],
            occurred_at=row["occurred_at"],
            kind=events.EventKind(row["kind"]),
            container_id=row["container_id"],
            source=SOURCE_SLOT.to_slot(row, row["src_block_code"]),
            target=TARGET_SLOT.to_slot(row, row["dst_block_code"]),
        )
        for row in rows.iterator()
    ]


# ---------------------------------------------------------------------------
# Nhật ký tác nghiệp của báo cáo S2 (story 8.3 phần A). Chỉ đọc.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LogEvent:
    """Một sự kiện vị trí cho nhật ký tác nghiệp của báo cáo (`reporting`). Không có
    tác nhân hay dữ liệu cá nhân.

    - `src`/`dst`: ô nguồn (MOVE, REMOVE) và ô đích (PLACE, MOVE), không có thì None;
    - `order_id`, `order_kind`, `equipment_id`: chỉ khi `cause = ORDER`;
    - `suggestion_source`: nguồn ô đích của lệnh lúc ghi (mã thô), không có thì None;
    - `reversed`: đã bị bù (có sự kiện khác trỏ tới nó qua `reverses_id`).
    """

    id: int
    occurred_at: datetime
    kind: EventKind
    cause: EventCause
    container_id: int
    container_number: str
    src: Slot | None
    dst: Slot | None
    order_id: int | None
    order_kind: str | None
    equipment_id: int | None
    suggestion_source: str | None
    reversed: bool
    simulated: bool


def _log_event(row: OperationEvent) -> LogEvent:
    return LogEvent(
        id=row.pk,
        occurred_at=row.occurred_at,
        kind=events.EventKind(row.kind),
        cause=events.EventCause(row.cause),
        container_id=row.container_id,
        container_number=row.container_number,
        src=SOURCE_SLOT.to_slot(row, row.src_block_code),
        dst=TARGET_SLOT.to_slot(row, row.dst_block_code),
        order_id=row.order_id,
        order_kind=row.order_kind or None,
        equipment_id=row.equipment_id,
        suggestion_source=row.suggestion_source or None,
        reversed=row.is_reversed,  # type: ignore[attr-defined]
        simulated=row.simulated,
    )


def list_position_events(  # noqa: PLR0913 (bộ lọc và trang, gọi bằng tên)
    *,
    start: datetime,
    end: datetime,
    block_codes: Collection[str] | None = None,
    container_ids: Iterable[int] | None = None,
    cursor: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> Page[LogEvent]:
    """Sự kiện vị trí (PLACE/MOVE/REMOVE, mọi `cause`) có `start <= occurred_at <
    end`, mới nhất trước, keyset theo (occurred_at, id) giảm dần (index
    `audit_event_time_idx`), kèm cờ bị bù.

    - `block_codes`: chỉ sự kiện có block nguồn hoặc block đích thuộc tập (None là
      không lọc; rỗng thì trang rỗng);
    - `container_ids`: chỉ các lượt này (None là không lọc; rỗng thì trang rỗng).

    Một câu SQL (cờ bị bù là `EXISTS` trên `reverses_id`); trang chắc chắn rỗng thì
    không truy vấn. Cursor sai: DomainError 422 `VALIDATION_ERROR` ở `cursor` (kiểm cả
    khi trang chắc chắn rỗng). Chỉ đọc, không cần transaction.
    """
    blocks = None if block_codes is None else sorted(set(block_codes))
    ids = None if container_ids is None else sorted(set(container_ids))
    if blocks == [] or ids == []:
        if cursor is not None:
            decode_cursor(cursor)
        return Page(items=[], next_cursor=None)
    queryset = OperationEvent.objects.filter(
        kind__in=_POSITION_KIND_VALUES,
        occurred_at__gte=start,
        occurred_at__lt=end,
    )
    if blocks is not None:
        queryset = queryset.filter(
            Q(src_block_code__in=blocks) | Q(dst_block_code__in=blocks),
        )
    if ids is not None:
        queryset = queryset.filter(container_id__in=ids)
    page = keyset_page(
        queryset.annotate(is_reversed=_reversed()),
        cursor=cursor,
        limit=limit,
    )
    return Page(
        items=[_log_event(row) for row in page.items],
        next_cursor=page.next_cursor,
    )


# ---------------------------------------------------------------------------
# Dữ liệu lịch sử cho AI (FR-21; story 8.5 phần A). Chỉ đọc, không cần transaction
# (bên gọi chạy trong một snapshot để hai câu khớp nhau).
# ---------------------------------------------------------------------------


def _valid_position_events() -> QuerySet[OperationEvent]:
    """Sự kiện vị trí hợp lệ: PLACE/MOVE/REMOVE, không phải hoàn tác, chưa bị bù."""
    return (
        OperationEvent.objects.filter(kind__in=_POSITION_KIND_VALUES)
        .exclude(cause=events.EventCause.UNDO.value)
        .exclude(_reversed())
    )


def visit_ids_in_yard(  # noqa: PLR0913 (khoảng, bộ lọc và trang, gọi bằng tên)
    *,
    start: datetime,
    cut: datetime,
    block_codes: Collection[str] | None = None,
    container_ids: Iterable[int] | None = None,
    after_id: int | None = None,
    limit: int,
) -> list[int]:
    """Id các lượt (id Container) có thời gian nằm bãi giao `[start, cut)`, tăng dần,
    tối đa `limit`, chỉ id lớn hơn `after_id` (keyset). Một lượt được chọn khi:
    - có PLACE hợp lệ (không phải hoàn tác, chưa bị bù) trước `cut`;
    - không có REMOVE hợp lệ trước hoặc đúng lúc `start` (thời gian nằm bãi
      `[vào, ra)` không giao khoảng nửa mở khi ra đúng lúc `start`);
    - `block_codes` (None là không lọc; rỗng thì không có lượt nào): có một đoạn vị trí
      ở block thuộc tập giao `[start, cut)`. Đoạn mở bởi PLACE/MOVE hợp lệ trước `cut`
      và kết thúc ở sự kiện vị trí hợp lệ kế tiếp (theo `id`) trước `cut`, nếu có;
    - `container_ids` (None là không lọc; rỗng thì không có lượt nào): chỉ các lượt này.
    Một câu SQL; chắc chắn rỗng thì không truy vấn."""
    blocks = None if block_codes is None else sorted(set(block_codes))
    ids = None if container_ids is None else sorted(set(container_ids))
    if blocks == [] or ids == []:
        return []
    removed_before = _valid_position_events().filter(
        kind=events.EventKind.REMOVE.value,
        occurred_at__lte=start,
        container_id=OuterRef("container_id"),
    )
    queryset = (
        _valid_position_events()
        .filter(kind=events.EventKind.PLACE.value, occurred_at__lt=cut)
        .exclude(Exists(removed_before))
    )
    if after_id is not None:
        queryset = queryset.filter(container_id__gt=after_id)
    if ids is not None:
        queryset = queryset.filter(container_id__in=ids)
    if blocks is not None:
        next_at = (
            _valid_position_events()
            .filter(
                container_id=OuterRef("container_id"),
                id__gt=OuterRef("id"),
                occurred_at__lt=cut,
            )
            .order_by("id")
            .values("occurred_at")[:1]
        )
        segments = (
            _valid_position_events()
            .filter(
                kind__in=[events.EventKind.PLACE.value, events.EventKind.MOVE.value],
                occurred_at__lt=cut,
                dst_block_code__in=blocks,
            )
            .annotate(next_at=Subquery(next_at))
            .filter(Q(next_at__isnull=True) | Q(next_at__gt=start))
        )
        queryset = queryset.filter(container_id__in=segments.values("container_id"))
    return list(
        queryset.order_by("container_id")
        .distinct("container_id")
        .values_list("container_id", flat=True)[:limit],
    )


@dataclass(frozen=True, slots=True)
class HistoryEvent:
    """Một sự kiện (mọi loại) của một lượt cho dữ liệu lịch sử AI. Không có tác nhân
    hay dữ liệu cá nhân.

    - `dst`: ô đích (PLACE, MOVE), không có thì None;
    - `exit_via`: chỉ REMOVE;
    - `suggestion_source`, `fallback_version`: mã thô lúc ghi, trống thì None;
    - `reversed`: đã bị bù (có sự kiện UNDO trỏ tới nó qua `reverses_id`).
    """

    id: int
    occurred_at: datetime
    kind: EventKind
    cause: EventCause
    dst: Slot | None
    exit_via: YardExit | None
    suggestion_source: str | None
    fallback_version: str | None
    reversed: bool
    simulated: bool


def history_events(
    container_ids: Iterable[int],
    *,
    before: datetime,
) -> dict[int, list[HistoryEvent]]:
    """Mọi OperationEvent có `occurred_at < before` của các lượt, theo id lượt, mỗi lượt
    theo `id` tăng dần, kèm cờ bị bù. Lượt không có sự kiện thì không có khóa. Một câu
    SQL; không có id nào thì không truy vấn."""
    ids = sorted(set(container_ids))
    if not ids:
        return {}
    rows = (
        OperationEvent.objects.filter(container_id__in=ids, occurred_at__lt=before)
        .annotate(is_reversed=_reversed())
        .order_by("container_id", "id")
        .values(
            "id",
            "container_id",
            "occurred_at",
            "kind",
            "cause",
            "dst_block_code",
            *TARGET_SLOT.columns,
            "exit_via",
            "suggestion_source",
            "fallback_version",
            "is_reversed",
            "simulated",
        )
    )
    result: dict[int, list[HistoryEvent]] = {}
    for row in rows:
        result.setdefault(row["container_id"], []).append(
            HistoryEvent(
                id=row["id"],
                occurred_at=row["occurred_at"],
                kind=events.EventKind(row["kind"]),
                cause=events.EventCause(row["cause"]),
                dst=TARGET_SLOT.to_slot(row, row["dst_block_code"]),
                exit_via=events.YardExit(row["exit_via"]) if row["exit_via"] else None,
                suggestion_source=row["suggestion_source"] or None,
                fallback_version=row["fallback_version"] or None,
                reversed=row["is_reversed"],
                simulated=row["simulated"],
            ),
        )
    return result


# ---------------------------------------------------------------------------
# Replay nhật ký tác nghiệp cho Unity (FR-27; story 8.6 phần B). Chỉ đọc, không cần
# transaction (bên gọi chạy trong một snapshot để các câu khớp nhau).
# ---------------------------------------------------------------------------


def event_cut(at: datetime) -> int:
    """Mốc cắt theo `id` tại `at`: `id` lớn nhất của OperationEvent (mọi loại) có
    `occurred_at < at`; chưa có thì 0. Gộp theo `id` (AD-10): mọi sự kiện có `id`
    không lớn hơn mốc này thuộc về "trước `at`". Một câu SQL (index
    `audit_event_time_idx`)."""
    cut = OperationEvent.objects.filter(occurred_at__lt=at).aggregate(
        cut=Max("id"),
    )["cut"]
    return 0 if cut is None else cut


@dataclass(frozen=True, slots=True)
class ReplayEvent:
    """Một OperationEvent (mọi loại) cho replay của Unity. Không có tác nhân, lời gọi
    hay dữ liệu cá nhân (không đọc các cột `actor_*`, `on_behalf_of`,
    `correlation_id`).

    - `src`/`dst`: ô nguồn (MOVE, REMOVE) và ô đích (PLACE, MOVE), không có thì None;
    - `order_id`, `order_kind`, `equipment_id`: lệnh gây ra thao tác (`cause = ORDER`);
    - `suggestion_source`, `fallback_version`: mã thô lúc ghi, trống thì None;
    - `reverses_id`: sự kiện bị hoàn tác (chỉ `cause = UNDO`);
    - `exit_via`: chỉ REMOVE.
    """

    id: int
    occurred_at: datetime
    kind: EventKind
    cause: EventCause
    container_id: int
    container_number: str
    src: Slot | None
    dst: Slot | None
    order_id: int | None
    order_kind: str | None
    equipment_id: int | None
    suggestion_source: str | None
    fallback_version: str | None
    reverses_id: int | None
    exit_via: YardExit | None
    simulated: bool


def replay_events(*, after_id: int, until_id: int, limit: int) -> list[ReplayEvent]:
    """OperationEvent (mọi loại, kể cả UNDO và sự kiện đã bị bù) có `after_id < id <=
    until_id`, theo `id` tăng dần, tối đa `limit` dòng. Một câu SQL; khoảng rỗng thì
    không truy vấn."""
    if until_id <= after_id or limit < 1:
        return []
    rows = (
        OperationEvent.objects.filter(id__gt=after_id, id__lte=until_id)
        .order_by("id")
        .values(
            "id",
            "occurred_at",
            "kind",
            "cause",
            "container_id",
            "container_number",
            "src_block_code",
            *SOURCE_SLOT.columns,
            "dst_block_code",
            *TARGET_SLOT.columns,
            "order_id",
            "order_kind",
            "equipment_id",
            "suggestion_source",
            "fallback_version",
            "reverses_id",
            "exit_via",
            "simulated",
        )[:limit]
    )
    return [
        ReplayEvent(
            id=row["id"],
            occurred_at=row["occurred_at"],
            kind=events.EventKind(row["kind"]),
            cause=events.EventCause(row["cause"]),
            container_id=row["container_id"],
            container_number=row["container_number"],
            src=SOURCE_SLOT.to_slot(row, row["src_block_code"]),
            dst=TARGET_SLOT.to_slot(row, row["dst_block_code"]),
            order_id=row["order_id"],
            order_kind=row["order_kind"] or None,
            equipment_id=row["equipment_id"],
            suggestion_source=row["suggestion_source"] or None,
            fallback_version=row["fallback_version"] or None,
            reverses_id=row["reverses_id"],
            exit_via=events.YardExit(row["exit_via"]) if row["exit_via"] else None,
            simulated=row["simulated"],
        )
        for row in rows
    ]


def has_simulated_events() -> bool:
    """Sổ có ít nhất một sự kiện giả lập (`simulated`). Một câu SQL `EXISTS`."""
    return OperationEvent.objects.filter(simulated=True).exists()


# ---------------------------------------------------------------------------
# Hoàn tác (story 4.11 phần A, AD-11): sự kiện gốc của lệnh và "đã có ai chạm sau đó".
# Chỉ đọc; `operations` và `yard` gọi trong transaction đã khóa.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class UndoableEvent:
    """Một sự kiện vị trí kèm đủ phần để bù nó: ô nguồn, ô đích (kèm id block), lệnh
    (`order`, None khi không có), tác nhân (`actor_id`), và đã bị bù chưa
    (`reversed`)."""

    id: int
    occurred_at: datetime
    kind: events.EventKind
    cause: events.EventCause
    container_id: int
    source: events.EventSlot | None
    target: events.EventSlot | None
    order: events.EventOrder | None
    actor_id: int | None
    reversed: bool


def _event_slot(
    row: OperationEvent,
    fields: Any,
    block_id: int | None,
    code: str,
) -> events.EventSlot | None:
    slot = fields.to_slot(row, code)
    if slot is None or block_id is None:
        return None
    return events.EventSlot(block_id=block_id, slot=slot)


def _undoable(row: OperationEvent) -> UndoableEvent:
    order = None
    if row.order_id is not None:
        order = events.EventOrder(
            order_id=row.order_id,
            order_kind=row.order_kind,
            equipment_id=row.equipment_id,
            suggestion_source=row.suggestion_source or None,
            fallback_version=row.fallback_version or None,
        )
    return UndoableEvent(
        id=row.pk,
        occurred_at=row.occurred_at,
        kind=events.EventKind(row.kind),
        cause=events.EventCause(row.cause),
        container_id=row.container_id,
        source=_event_slot(row, SOURCE_SLOT, row.src_block_id, row.src_block_code),
        target=_event_slot(row, TARGET_SLOT, row.dst_block_id, row.dst_block_code),
        order=order,
        actor_id=row.actor_id,
        reversed=bool(getattr(row, "is_reversed", False)),
    )


def latest_order_event(
    order_id: int,
    *,
    kind: EventKind,
    cause: EventCause,
) -> UndoableEvent | None:
    """Sự kiện mới nhất (`id` lớn nhất) của lệnh `order_id` có `kind`, `cause` này, kèm
    cờ đã bị bù; None khi không có. Một câu SQL."""
    row = (
        OperationEvent.objects.filter(
            order_id=order_id,
            kind=kind.value,
            cause=cause.value,
        )
        .annotate(is_reversed=_reversed())
        .order_by("-id")
        .first()
    )
    return None if row is None else _undoable(row)


def get_undoable_event(event_id: int) -> UndoableEvent | None:
    """Sự kiện `event_id` kèm cờ đã bị bù; None khi không có. Một câu SQL."""
    row = (
        OperationEvent.objects.filter(pk=event_id)
        .annotate(is_reversed=_reversed())
        .first()
    )
    return None if row is None else _undoable(row)


def touched_after(
    event_id: int,
    *,
    container_id: int,
    stacks: Iterable[tuple[int, int, int]],
) -> bool:
    """Có sự kiện vị trí nào `id > event_id` chạm lượt `container_id`, hoặc có ô nguồn
    hay ô đích thuộc một trong các chồng `stacks` (id block, bay, row). Một câu SQL
    `EXISTS`."""
    touching = Q(container_id=container_id)
    for block_id, bay, row in stacks:
        touching |= Q(src_block_id=block_id, src_bay=bay, src_row=row)
        touching |= Q(dst_block_id=block_id, dst_bay=bay, dst_row=row)
    return OperationEvent.objects.filter(touching, pk__gt=event_id).exists()


@dataclass(frozen=True, slots=True)
class LatestEntry:
    """Nhật ký mới nhất của một hành động trên một đối tượng: tài khoản người dùng đã
    làm (`user_id`, None khi tác nhân không phải người dùng), `after` và thời điểm ghi
    (`occurred_at`, đồng hồ `mis_now()`)."""

    user_id: int | None
    after: Mapping[str, Any] | None
    occurred_at: datetime


def latest_entry(
    *,
    object_type: str,
    object_id: int,
    action: str,
) -> LatestEntry | None:
    """Nhật ký mới nhất (`id` lớn nhất) có `action` trên đối tượng (`object_type`,
    `object_id`); None khi không có. Một câu SQL. Chỉ đọc (story 5.11 phần A)."""
    row = (
        AuditEntry.objects.filter(
            object_type=object_type,
            object_id=object_id,
            action=action,
        )
        .order_by("-id")
        .values_list("actor_kind", "actor_id", "after", "occurred_at")
        .first()
    )
    if row is None:
        return None
    actor_kind, actor_id, after, occurred_at = row
    return LatestEntry(
        user_id=actor_id if actor_kind == ActorKind.USER.value else None,
        after=after,
        occurred_at=occurred_at,
    )
