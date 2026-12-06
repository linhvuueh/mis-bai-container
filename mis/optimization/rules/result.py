"""Kết quả bộ tối ưu nộp cho một job (AD-13, FR-26; story 7.3 phần A).

Python thuần (AD-2). `optimization.services` khóa dòng job, nạp bãi dự kiến
(`yard.services.projected_yard`) và dữ kiện HC rồi gọi các hàm ở đây:

- `normalize`: body bộ tối ưu nộp (không gồm `claim_token`) ở dạng chuẩn để lưu và so:
  số container bỏ khoảng trắng, viết hoa; mã ô viết theo `Slot` khi đọc được. `digest`:
  SHA-256 của JSON chuẩn hóa (`sort_keys`, không khoảng trắng), dùng để so lần nộp lại.
- `structure_errors`: kiểm cấu trúc theo loại job, trả `fields` của 422 theo đường dẫn
  (`placements[0].slot`). `SINGLE`/`VESSEL_BATCH` chỉ có `placements`; `RESHUFFLE` chỉ
  có `moves` (`seq` nguyên dương duy nhất). Mỗi số container thuộc `request.place` của
  job và xuất hiện tối đa một lần; ô đọc được và nằm trong block có thật.
- `evaluate_placements`: đánh giá cộng dồn theo thứ tự gửi bằng nhân HC (`hc.check`, rồi
  `hc.apply` khi đạt), mỗi đề xuất là một `Place(RESERVED)` không có lệnh giữ.
- `evaluate_moves`: chuỗi `RESHUFFLE` theo `seq` tăng dần; ô nguồn phải là vị trí hiện
  tại của container trên bãi đã cộng các bước trước; ô đích không được nằm trên chồng
  của container cần lấy, hay là ô đích của lệnh được phục vụ (`chain_target_problem`,
  dùng chung với áp dụng chuỗi ở `operations`); rồi `hc.check` từng bước. Một bước vi
  phạm thì cả chuỗi bị loại.

`evaluation` = `{accepted: [...], rejected: [...]}`; mỗi mục có `container_number`, ô
(`slot`, hay `to_slot` và `seq` với chuỗi), mục bị loại thêm `hc_violations`
`[{code, message}]` (bước khác của chuỗi bị loại có `note = chain_rejected`).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from mis.common.rules.slot import Slot
from mis.containers.rules.iso6346 import normalize_number
from mis.optimization.rules.job import JobKind
from mis.yard.rules import hc

if TYPE_CHECKING:
    from collections.abc import Collection
    from collections.abc import Iterable
    from collections.abc import Mapping
    from collections.abc import Sequence

    from mis.containers.rules.facts import ContainerFacts

PLACEMENTS = "placements"
MOVES = "moves"

# Ghi chú của các bước khác trong một chuỗi bị loại vì một bước vi phạm.
CHAIN_REJECTED = "chain_rejected"
# Mã vi phạm riêng của chuỗi đảo chuyển (không phải HC của nhân).
MOVE_SOURCE_MISMATCH = "MOVE_SOURCE_MISMATCH"
MOVE_INTO_RETRIEVE_STACK = "MOVE_INTO_RETRIEVE_STACK"
MOVE_INTO_SERVED_TARGET = "MOVE_INTO_SERVED_TARGET"
# Container cần lấy không còn nằm trong bãi: không đánh giá được chuỗi.
RETRIEVE_NOT_IN_YARD = "RETRIEVE_NOT_IN_YARD"
# Không có dữ kiện HC của container (lượt không còn): không đánh giá được đề xuất.
CONTAINER_UNKNOWN = "CONTAINER_UNKNOWN"

REQUIRED = "Trường này là bắt buộc."
ONLY_PLACEMENTS = "Job {kind} chỉ nhận placements, không nhận moves."
ONLY_MOVES = "Job RESHUFFLE chỉ nhận moves, không nhận placements."
MOVES_EMPTY = "Job RESHUFFLE cần ít nhất một bước trong moves."
MOVES_INCOMPLETE = "Chuỗi phải dời đủ mọi container phía trên: thiếu {numbers}."
RETRIEVE_MISSING = (
    "Container cần lấy không còn nằm trong bãi: không đánh giá được chuỗi đảo chuyển."
)
FACTS_MISSING = "Không có dữ kiện của container {number}: không đánh giá được đề xuất."
NOT_IN_REQUEST = "Container {number} không thuộc yêu cầu của job."
DUPLICATE_NUMBER = "Container {number} xuất hiện nhiều lần."
SEQ_INVALID = "seq phải là số nguyên dương."
SEQ_DUPLICATE = "seq {seq} xuất hiện nhiều lần."
SAME_SLOT = "Ô đích trùng ô nguồn {slot}."
SOURCE_MISMATCH = "Container {number} không nằm ở ô {slot} (đang ở {current})."
SOURCE_UNKNOWN = "Container {number} không nằm ở ô {slot} (không có trong bãi)."
INTO_RETRIEVE_STACK = (
    "Ô {slot} nằm trên chồng của container cần lấy: container đó lại bị đè."
)
INTO_SERVED_TARGET = "Ô {slot} là ô đích của lệnh được phục vụ."


def _number(value: object) -> object:
    return normalize_number(value) if isinstance(value, str) else value


def _slot_text(value: object) -> object:
    if not isinstance(value, str):
        return value
    try:
        return str(Slot.parse(value))
    except ValueError:
        return value.strip()


def normalize(body: Mapping[str, Any]) -> dict[str, Any]:
    """Dạng chuẩn của body bộ tối ưu nộp: chỉ `placements` và `moves` (khóa nào None
    thì bỏ), giữ thứ tự gửi."""
    result: dict[str, Any] = {}
    placements = body.get(PLACEMENTS)
    if placements is not None:
        result[PLACEMENTS] = [
            {
                "container_number": _number(entry.get("container_number")),
                "slot": _slot_text(entry.get("slot")),
            }
            for entry in placements
        ]
    moves = body.get(MOVES)
    if moves is not None:
        result[MOVES] = [
            {
                "seq": entry.get("seq"),
                "container_number": _number(entry.get("container_number")),
                "from_slot": _slot_text(entry.get("from_slot")),
                "to_slot": _slot_text(entry.get("to_slot")),
            }
            for entry in moves
        ]
    return result


def digest(result: Mapping[str, Any]) -> str:
    """SHA-256 (hex) của JSON chuẩn hóa: `sort_keys`, không khoảng trắng."""
    text = json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Kiểm cấu trúc.
# ---------------------------------------------------------------------------


class _Fields:
    def __init__(self) -> None:
        self.errors: dict[str, list[str]] = {}

    def add(self, path: str, message: str) -> None:
        messages = self.errors.setdefault(path, [])
        if message not in messages:
            messages.append(message)


def _check_slot(
    fields: _Fields,
    path: str,
    value: object,
    projection: hc.Projection,
) -> Slot | None:
    if not isinstance(value, str):
        fields.add(path, REQUIRED)
        return None
    try:
        slot = Slot.parse(value)
    except ValueError as error:
        fields.add(path, str(error))
        return None
    if (problem := hc.slot_error(projection, slot)) is not None:
        fields.add(path, problem)
        return None
    return slot


def _check_numbers(
    fields: _Fields,
    entries: Sequence[Mapping[str, Any]],
    key: str,
    place_numbers: Collection[str],
) -> None:
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        path = f"{key}[{index}].container_number"
        number = entry.get("container_number")
        if not isinstance(number, str) or not number:
            fields.add(path, REQUIRED)
            continue
        if number not in place_numbers:
            fields.add(path, NOT_IN_REQUEST.format(number=number))
        elif number in seen:
            fields.add(path, DUPLICATE_NUMBER.format(number=number))
        seen.add(number)


def structure_errors(
    kind: JobKind,
    result: Mapping[str, Any],
    *,
    place_numbers: Collection[str],
    projection: hc.Projection,
) -> dict[str, list[str]]:
    """Lỗi cấu trúc của `result` (đã `normalize`) cho job loại `kind`; rỗng khi hợp
    lệ. `place_numbers`: số container của `request.place`; `projection`: bãi dự kiến
    (chỉ dùng bố cục block để kiểm ô)."""
    fields = _Fields()
    kind = JobKind(kind)
    if kind is JobKind.RESHUFFLE:
        if PLACEMENTS in result:
            fields.add(PLACEMENTS, ONLY_MOVES)
        moves = result.get(MOVES)
        if moves is None:
            fields.add(MOVES, REQUIRED)
            return fields.errors
        if not moves:
            fields.add(MOVES, MOVES_EMPTY)
        _check_numbers(fields, moves, MOVES, place_numbers)
        sent = {entry.get("container_number") for entry in moves}
        missing = [number for number in place_numbers if number not in sent]
        if moves and missing:
            fields.add(MOVES, MOVES_INCOMPLETE.format(numbers=", ".join(missing)))
        seqs: set[int] = set()
        for index, entry in enumerate(moves):
            path = f"{MOVES}[{index}]"
            seq = entry.get("seq")
            if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
                fields.add(f"{path}.seq", SEQ_INVALID)
            elif seq in seqs:
                fields.add(f"{path}.seq", SEQ_DUPLICATE.format(seq=seq))
            else:
                seqs.add(seq)
            source = _check_slot(
                fields,
                f"{path}.from_slot",
                entry.get("from_slot"),
                projection,
            )
            target = _check_slot(
                fields,
                f"{path}.to_slot",
                entry.get("to_slot"),
                projection,
            )
            if source is not None and source == target:
                fields.add(f"{path}.to_slot", SAME_SLOT.format(slot=source))
        return fields.errors
    if MOVES in result:
        fields.add(MOVES, ONLY_PLACEMENTS.format(kind=kind.value))
    placements = result.get(PLACEMENTS)
    if placements is None:
        fields.add(PLACEMENTS, REQUIRED)
        return fields.errors
    _check_numbers(fields, placements, PLACEMENTS, place_numbers)
    for index, entry in enumerate(placements):
        _check_slot(
            fields,
            f"{PLACEMENTS}[{index}].slot",
            entry.get("slot"),
            projection,
        )
    return fields.errors


# ---------------------------------------------------------------------------
# Đánh giá bằng nhân HC.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Accepted:
    """Một đề xuất đạt: container (id), ô đích, `seq` (chỉ với chuỗi)."""

    container_id: int
    slot: Slot
    seq: int | None = None


@dataclass(frozen=True, slots=True)
class Evaluation:
    """Kết quả đánh giá: `to_json()` là `evaluation` lưu trên job; `accepted` là các
    đề xuất được ghi gợi ý `MIP`."""

    accepted_entries: tuple[dict[str, Any], ...]
    rejected_entries: tuple[dict[str, Any], ...]
    accepted: tuple[Accepted, ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "accepted": [dict(entry) for entry in self.accepted_entries],
            "rejected": [dict(entry) for entry in self.rejected_entries],
        }


@dataclass(frozen=True, slots=True)
class ChainViolation:
    """Vi phạm riêng của chuỗi đảo chuyển (không phải HC của nhân): mã và câu."""

    code: str
    message: str


def violation_json(
    violations: Iterable[hc.HcViolation | ChainViolation],
) -> list[dict[str, str]]:
    """`hc_violations` `[{code, message}]` (mã HC là chuỗi `HC-n`)."""
    return [
        {"code": str(violation.code), "message": violation.message}
        for violation in violations
    ]


def evaluate_placements(
    projection: hc.Projection,
    placements: Sequence[Mapping[str, Any]],
    *,
    container_ids: Mapping[str, int],
    facts: Mapping[int, ContainerFacts],
    max_vgm_kg: int,
) -> Evaluation:
    """Đánh giá `placements` (đã qua `structure_errors`) cộng dồn theo thứ tự gửi: mỗi
    đề xuất là `Place(ô, container, RESERVED)` không lệnh giữ, `seq` lớn hơn mọi `seq`
    đang có; đạt `hc.check` thì `hc.apply` vào bãi để đề xuất sau thấy ô này. Không sửa
    `projection`."""
    current = projection
    seq = max((claim.seq or 0 for claim in current.claims.values()), default=0) + 1
    accepted_entries: list[dict[str, Any]] = []
    rejected_entries: list[dict[str, Any]] = []
    accepted: list[Accepted] = []
    for entry in placements:
        number = entry["container_number"]
        slot = Slot.parse(entry["slot"])
        container_id = container_ids[number]
        item = {"container_number": number, "slot": str(slot)}
        container = facts.get(container_id)
        if container is None:
            violation = ChainViolation(
                CONTAINER_UNKNOWN,
                FACTS_MISSING.format(number=number),
            )
            rejected_entries.append(
                {**item, "hc_violations": violation_json([violation])},
            )
            continue
        change = hc.Place(
            target=slot,
            container=container,
            kind=hc.ClaimKind.RESERVED,
            holder_order_id=None,
            seq=seq,
        )
        result = hc.check(current, change, max_vgm_kg=max_vgm_kg)
        if result.violations:
            rejected_entries.append(
                {**item, "hc_violations": violation_json(result.violations)},
            )
            continue
        current = hc.apply(current, change)
        seq += 1
        accepted_entries.append(item)
        accepted.append(Accepted(container_id=container_id, slot=slot))
    return Evaluation(
        accepted_entries=tuple(accepted_entries),
        rejected_entries=tuple(rejected_entries),
        accepted=tuple(accepted),
    )


def chain_target_problem(
    target: Slot,
    *,
    retrieve_slot: Slot | None,
    avoid: Collection[Slot] = (),
) -> ChainViolation | None:
    """Luật riêng của chuỗi đảo chuyển ngoài nhân HC (dùng chung cho đánh giá lúc nộp và
    áp dụng chuỗi `MIP` ở `operations`): ô đích không được nằm trên chồng của container
    cần lấy (container đó lại bị đè), và không được là ô `avoid` (ô đích của lệnh được
    phục vụ, chưa có claim nên bãi dự kiến không thấy). Trả vi phạm (mã riêng, câu tiếng
    Việt) hoặc None."""
    if (
        retrieve_slot is not None
        and target.block_code == retrieve_slot.block_code
        and (target.bay, target.row) == (retrieve_slot.bay, retrieve_slot.row)
    ):
        return ChainViolation(
            MOVE_INTO_RETRIEVE_STACK,
            INTO_RETRIEVE_STACK.format(slot=target),
        )
    if target in avoid:
        return ChainViolation(
            MOVE_INTO_SERVED_TARGET,
            INTO_SERVED_TARGET.format(slot=target),
        )
    return None


def _current_slot(projection: hc.Projection, container_id: int) -> Slot | None:
    for slot, claim in projection.claims.items():
        if (
            claim.container.container_id == container_id
            and claim.kind is hc.ClaimKind.OCCUPIED
        ):
            return slot
    return None


def evaluate_moves(  # noqa: PLR0913 (tham số sau `*` gọi bằng tên)
    projection: hc.Projection,
    moves: Sequence[Mapping[str, Any]],
    *,
    container_ids: Mapping[str, int],
    retrieve_slot: Slot | None,
    avoid: Collection[Slot] = (),
    max_vgm_kg: int,
    retrieve_missing: bool = False,
) -> Evaluation:
    """Đánh giá chuỗi `moves` (đã qua `structure_errors`) theo `seq` tăng dần trên bãi
    cộng dồn. Bước đầu tiên vi phạm (ô nguồn không phải vị trí hiện tại của container:
    `MOVE_SOURCE_MISMATCH`; `chain_target_problem`; hay vi phạm HC của `hc.check`) làm cả
    chuỗi bị loại: bước đó kèm `hc_violations`, các bước khác `note = chain_rejected`.
    Đạt hết thì mọi bước được nhận, kèm `seq`. `retrieve_missing`: container cần lấy
    không còn trong bãi, cả chuỗi bị loại với `RETRIEVE_NOT_IN_YARD` ở mọi bước. Không
    sửa `projection`."""
    ordered = sorted(moves, key=lambda entry: entry["seq"])
    items = [
        {
            "container_number": entry["container_number"],
            "to_slot": str(Slot.parse(entry["to_slot"])),
            "seq": entry["seq"],
        }
        for entry in ordered
    ]
    if retrieve_missing:
        gone = ChainViolation(RETRIEVE_NOT_IN_YARD, RETRIEVE_MISSING)
        missing = violation_json([gone])
        return Evaluation(
            accepted_entries=(),
            rejected_entries=tuple(
                {**item, "hc_violations": list(missing)} for item in items
            ),
            accepted=(),
        )
    current = projection
    for index, entry in enumerate(ordered):
        number = entry["container_number"]
        container_id = container_ids[number]
        source = Slot.parse(entry["from_slot"])
        target = Slot.parse(entry["to_slot"])
        where = _current_slot(current, container_id)
        violations: list[hc.HcViolation | ChainViolation] = []
        if where != source:
            message = (
                SOURCE_UNKNOWN.format(number=number, slot=source)
                if where is None
                else SOURCE_MISMATCH.format(number=number, slot=source, current=where)
            )
            violations.append(ChainViolation(MOVE_SOURCE_MISMATCH, message))
        elif (
            problem := chain_target_problem(
                target,
                retrieve_slot=retrieve_slot,
                avoid=avoid,
            )
        ) is not None:
            violations.append(problem)
        else:
            change = hc.Move(source=source, target=target)
            checked = hc.check(current, change, max_vgm_kg=max_vgm_kg)
            if checked.ok:
                current = hc.apply(current, change)
                continue
            violations.extend(checked.violations)
        rejected = [
            (
                {**item, "hc_violations": violation_json(violations)}
                if position == index
                else {**item, "hc_violations": [], "note": CHAIN_REJECTED}
            )
            for position, item in enumerate(items)
        ]
        return Evaluation(
            accepted_entries=(),
            rejected_entries=tuple(rejected),
            accepted=(),
        )
    return Evaluation(
        accepted_entries=tuple(items),
        rejected_entries=(),
        accepted=tuple(
            Accepted(
                container_id=container_ids[entry["container_number"]],
                slot=Slot.parse(entry["to_slot"]),
                seq=entry["seq"],
            )
            for entry in ordered
        ),
    )
