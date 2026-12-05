"""Luật của một OperationEvent: sổ thao tác vị trí (AD-10; story 2.5).

Mỗi lần đổi vị trí container (đặt, dời, nhấc) ghi đúng một sự kiện, trong cùng
transaction với claim. Gộp mọi sự kiện từ bãi rỗng phải ra đúng tập claim `OCCUPIED`
hiện có (`yard.rules.replay.occupancy`). Sổ chỉ ghi thêm, nên dữ liệu sai lọt vào là kẹt
vĩnh viễn: `check_event` liệt kê mọi chỗ sai, `audit.services.record_event()` từ chối
ghi (ValueError, lỗi lập trình) khi danh sách không rỗng, trước INSERT.

Hình dạng theo `kind` (CSDL giữ lại cùng luật):
- PLACE: chỉ ô đích; MOVE: ô nguồn và ô đích; REMOVE: chỉ ô nguồn, có `exit_via`.
- Mốc cổng (`MILESTONE_KINDS`, story 5.4 phần A): GATE_IN và GATE_OUT (story 5.8 phần
  A) ghi lúc container qua cổng vào/ra, không đổi vị trí: không có ô nào, không có
  `exit_via`. GATE_OUT chỉ ghi cho container rời cảng trên xe lấy hàng. Gộp sự
  kiện ra claim (`yard.rules.replay.occupancy`) bỏ qua các loại này.
- `cause = ORDER`: có `order_id`, `order_kind`, và `equipment_id` (trừ mốc cổng: lệnh
  cổng có thể chưa có RTG).
- `cause = UNDO` khi và chỉ khi có `reverses_id` (sự kiện bị hoàn tác).

Sổ không chứa dữ liệu cá nhân: không có cột chữ tự do. `order_kind`,
`suggestion_source`, `fallback_version` chỉ nhận mã dạng `TOKEN_PATTERN` (chữ hoa, số,
`_`, `.`, `-`), nên không chở được tên người, biển số hay câu chữ.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from mis.common.actors import ActorKind

if TYPE_CHECKING:
    from mis.common.rules.slot import Slot


class EventKind(StrEnum):
    """Loại thao tác vị trí."""

    PLACE = "PLACE"
    MOVE = "MOVE"
    REMOVE = "REMOVE"
    GATE_IN = "GATE_IN"
    GATE_OUT = "GATE_OUT"


# Loại đổi vị trí (gộp ra claim) và loại mốc cổng (không có ô; story 5.4 phần A,
# GATE_OUT story 5.8 phần A).
POSITION_KINDS: frozenset[EventKind] = frozenset(
    {EventKind.PLACE, EventKind.MOVE, EventKind.REMOVE},
)
MILESTONE_KINDS: frozenset[EventKind] = frozenset(
    {EventKind.GATE_IN, EventKind.GATE_OUT},
)


class EventCause(StrEnum):
    """Nguồn của thao tác: lệnh (Epic 4-6), import tồn bãi, sửa tồn bãi, hoàn tác, dữ
    liệu mẫu."""

    ORDER = "ORDER"
    IMPORT = "IMPORT"
    CORRECTION = "CORRECTION"
    UNDO = "UNDO"
    SEED = "SEED"


class YardExit(StrEnum):
    """Nơi container rời bãi khi nhấc (REMOVE): lên tàu, hoặc lên xe ra cổng."""

    VESSEL = "VESSEL"
    TRUCK = "TRUCK"


# Độ dài cột (test so với model).
CONTAINER_NUMBER_LENGTH = 11
BLOCK_CODE_MAX_LENGTH = 3
TOKEN_MAX_LENGTH = 32
TOKEN_PATTERN = re.compile(r"[A-Z0-9][A-Z0-9_.\-]*")
CONTAINER_NUMBER_PATTERN = re.compile(r"[A-Z]{3}[UJZ][0-9]{7}")


@dataclass(frozen=True, slots=True)
class EventSlot:
    """Một ô của sự kiện: id block (trơn, không khóa ngoại) và ô (mang mã block)."""

    block_id: int
    slot: Slot


@dataclass(frozen=True, slots=True)
class EventOrder:
    """Lệnh gây ra thao tác (bắt buộc khi `cause = ORDER`; Epic 4 truyền vào).

    - `order_kind`: loại lệnh dạng mã (vd. `YARD_IN`, `VESSEL_LOAD`).
    - `equipment_id`: thiết bị thực hiện (id trơn); chỉ mốc cổng được để None.
    - `suggestion_source`: nguồn gợi ý ô (vd. `OPTIMIZER`, `FALLBACK`, `MANUAL`).
    - `fallback_version`: phiên bản luật dự phòng đã gợi ý ô (vd. `1`).
    """

    order_id: int
    order_kind: str
    equipment_id: int | None
    suggestion_source: str | None = None
    fallback_version: str | None = None


def _shape_problems(
    kind: EventKind,
    source: EventSlot | None,
    target: EventSlot | None,
    exit_via: YardExit | None,
) -> list[str]:
    needs_source = kind in {EventKind.MOVE, EventKind.REMOVE}
    needs_target = kind in {EventKind.PLACE, EventKind.MOVE}
    problems: list[str] = []
    if needs_source != (source is not None):
        problems.append(
            f"{kind} {'phải có' if needs_source else 'không có'} ô nguồn.",
        )
    if needs_target != (target is not None):
        problems.append(
            f"{kind} {'phải có' if needs_target else 'không có'} ô đích.",
        )
    if (kind == EventKind.REMOVE) != (exit_via is not None):
        problems.append("Chỉ REMOVE có exit_via, và REMOVE phải có exit_via.")
    if source is not None and target is not None and source.slot == target.slot:
        problems.append(f"Ô nguồn trùng ô đích {source.slot}.")
    for name, value in (("ô nguồn", source), ("ô đích", target)):
        if value is not None and value.block_id <= 0:
            problems.append(f"block_id của {name} phải là số dương.")
    return problems


def _token_problems(name: str, value: str | None) -> list[str]:
    if value is None:
        return []
    if len(value) > TOKEN_MAX_LENGTH:
        return [f"{name} dài {len(value)} ký tự, tối đa {TOKEN_MAX_LENGTH}."]
    if not TOKEN_PATTERN.fullmatch(value):
        return [
            (
                f"{name} '{value}' phải là mã (chữ hoa, số, _ . -), không chứa "
                "chữ tự do (sổ không có dữ liệu cá nhân)."
            ),
        ]
    return []


def _order_problems(
    kind: EventKind,
    cause: EventCause,
    order: EventOrder | None,
) -> list[str]:
    if order is None:
        if cause == EventCause.ORDER:
            return ["cause ORDER phải có order (order_id, order_kind, equipment_id)."]
        return []
    problems = _token_problems("order_kind", order.order_kind)
    if not order.order_kind:
        problems.append("order_kind không được rỗng.")
    if order.equipment_id is None and kind not in MILESTONE_KINDS:
        problems.append(f"{kind} có lệnh phải có equipment_id.")
    problems.extend(_token_problems("suggestion_source", order.suggestion_source))
    problems.extend(_token_problems("fallback_version", order.fallback_version))
    return problems


def _actor_problems(actor_kind: ActorKind, actor_id: int | None) -> list[str]:
    if actor_kind is ActorKind.SYSTEM and actor_id is not None:
        return ["Tác nhân SYSTEM không có id."]
    if actor_kind is not ActorKind.SYSTEM and actor_id is None:
        return [f"Tác nhân {actor_kind} phải có id."]
    return []


def check_event(  # noqa: PLR0913 (đủ các phần của một sự kiện, gọi bằng tên)
    *,
    kind: EventKind,
    cause: EventCause,
    container_number: str,
    source: EventSlot | None,
    target: EventSlot | None,
    exit_via: YardExit | None,
    order: EventOrder | None,
    actor_kind: ActorKind,
    actor_id: int | None,
    reverses_id: int | None = None,
) -> list[str]:
    """Mọi chỗ sai của một sự kiện sắp ghi; danh sách rỗng là ghi được."""
    problems = _shape_problems(kind, source, target, exit_via)
    if not CONTAINER_NUMBER_PATTERN.fullmatch(container_number):
        problems.append(
            f"Số container '{container_number}' phải liền, viết hoa, 11 ký tự.",
        )
    problems.extend(_order_problems(kind, cause, order))
    if (cause == EventCause.UNDO) != (reverses_id is not None):
        problems.append(
            "cause UNDO phải có reverses_id (sự kiện bị hoàn tác), và chỉ UNDO có "
            "reverses_id.",
        )
    problems.extend(_actor_problems(actor_kind, actor_id))
    return problems
