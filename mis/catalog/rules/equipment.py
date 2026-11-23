"""Luật thiết bị STS/RTG và RTG phụ trách block (FR-03, AD-3; story 2.2).

- Mã thiết bị: `clean_code` (bỏ khoảng trắng đầu/cuối, viết hoa) rồi `check_code`
  (chữ hoa, số, `-`, 2-20 ký tự). Mã duy nhất, nên hai mã chỉ khác hoa thường là một.
- Loại (`EquipmentType`, chọn khi thêm, không đổi sau) và trạng thái
  (`EquipmentStatus`, thêm mới là ACTIVE).
- Gán block cho một RTG: `unknown_blocks`, `plan_assignment` (block nào đổi RTG, RTG
  nào đổi tập block). Mỗi block tối đa một RTG; một RTG phụ trách được nhiều block;
  STS không phụ trách block; RTG bảo trì vẫn giữ block.
- Trước/sau của nhật ký: `creation_audit`, `code_audit`, `status_audit`,
  `blocks_audit`.

Tên trường là tên của API; lỗi trả theo dạng `{tên trường: [câu tiếng Việt]}`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any

from mis.catalog.rules.layout import block_position

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Mapping


class EquipmentType(StrEnum):
    """Loại thiết bị. Thứ tự khai báo là thứ tự trong danh sách: STS trước RTG."""

    STS = "STS"
    RTG = "RTG"


class EquipmentStatus(StrEnum):
    """Trạng thái thiết bị."""

    ACTIVE = "ACTIVE"
    MAINTENANCE = "MAINTENANCE"


# Tên trường của API.
CODE = "code"
BLOCKS = "blocks"

# Mã thiết bị: chữ hoa không dấu, số, `-`, 2 đến 20 ký tự (vd. QC15, RTG-07).
CODE_MIN_LENGTH = 2
CODE_MAX_LENGTH = 20
CODE_PATTERN = re.compile(rf"[A-Z0-9-]{{{CODE_MIN_LENGTH},{CODE_MAX_LENGTH}}}")

REQUIRED = "Bắt buộc nhập."
CODE_INVALID = (
    f"Mã thiết bị dài {CODE_MIN_LENGTH} đến {CODE_MAX_LENGTH} ký tự, chỉ gồm chữ "
    "không dấu, số và dấu gạch ngang (vd. QC15, RTG-07)."
)
CODE_TAKEN = "Mã thiết bị đã có. Chọn mã khác."
UNKNOWN_BLOCKS = "Bãi không có block {codes}."
UNKNOWN_BLOCKS_MORE = "Bãi không có block {codes}, …"
# Cận của danh sách block gửi lên (schema kiểm), rộng hơn 24 block của bãi; câu 422 chỉ
# nêu vài mã sai đầu tiên, để thân lỗi không lớn theo thân yêu cầu.
BLOCKS_MAX_ITEMS = 100
BLOCK_CODE_MAX_LENGTH = 10
UNKNOWN_BLOCKS_SHOWN = 5
# Câu của 409 INVALID_TRANSITION.
NOT_AN_RTG = "Chỉ RTG phụ trách block. {code} là STS."
ALREADY_IN_STATUS = {
    EquipmentStatus.ACTIVE: "{code} đang hoạt động.",
    EquipmentStatus.MAINTENANCE: "{code} đang bảo trì.",
}

_TYPE_POSITIONS = {kind: index for index, kind in enumerate(EquipmentType)}


@dataclass(frozen=True, slots=True)
class NewEquipment:
    """Dữ liệu thêm một thiết bị. Trạng thái luôn bắt đầu là ACTIVE."""

    code: str
    type: EquipmentType


@dataclass(frozen=True, slots=True)
class EquipmentChanges:
    """Dữ liệu sửa một thiết bị; `code` None là giữ nguyên. Không đổi được loại."""

    version: int
    code: str | None = None


@dataclass(frozen=True, slots=True)
class BlockAssignment:
    """Tập block mới của một RTG (thay hẳn tập cũ), kèm `version` của RTG."""

    version: int
    blocks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AssignmentPlan[R]:
    """Kết quả gán tập block mới cho một RTG. `R` là khóa của RTG (vd. id).

    - `moves`: block (mã) -> RTG mới (None là không còn RTG), chỉ block đổi RTG.
    - `rtg_blocks`: RTG -> (tập block trước, tập block sau), chỉ RTG đổi tập block (cả
      RTG mất block vì block chuyển sang RTG khác). Mỗi tập sắp theo vị trí F1…H12.
    """

    moves: dict[str, R | None]
    rtg_blocks: dict[R, tuple[tuple[str, ...], tuple[str, ...]]]

    @property
    def is_empty(self) -> bool:
        return not self.moves


def clean_code(raw: str) -> str:
    """Mã như sẽ lưu: bỏ khoảng trắng đầu/cuối, viết hoa.

    Chỉ viết hoa khi chuỗi toàn ký tự ASCII: `upper()` của Unicode có thể đổi ký tự lạ
    thành chữ ASCII (vd. "ß" thành "SS"), làm một mã sai lọt qua `check_code`.
    """
    stripped = raw.strip()
    return stripped.upper() if stripped.isascii() else stripped


def check_code(code: str) -> list[str]:
    """Lỗi của một mã đã qua `clean_code`; rỗng là hợp lệ."""
    if not code:
        return [REQUIRED]
    if not CODE_PATTERN.fullmatch(code):
        return [CODE_INVALID]
    return []


def is_code(code: str) -> bool:
    """`code` (đã qua `clean_code`) đúng định dạng mã thiết bị."""
    return CODE_PATTERN.fullmatch(code) is not None


def list_order(kind: EquipmentType, code: str) -> tuple[int, str]:
    """Khóa sắp danh sách thiết bị: STS trước RTG, trong mỗi loại theo mã."""
    return (_TYPE_POSITIONS[kind], code)


def sorted_blocks(codes: Iterable[str]) -> tuple[str, ...]:
    """Các mã block (không trùng) sắp theo vị trí F1…F12, H1…H12."""
    return tuple(sorted(set(codes), key=block_position))


def chosen_blocks(raw: Iterable[str]) -> tuple[str, ...]:
    """Tập block gửi lên: bỏ mã trùng, giữ thứ tự gửi. Mã block phải đúng chữ hoa
    như danh sách block (vd. `F5`), không viết hoa giúp."""
    return tuple(dict.fromkeys(raw))


def unknown_blocks(
    chosen: Iterable[str],
    known: Iterable[str],
) -> dict[str, list[str]]:
    """Lỗi 422 theo trường `blocks` khi có mã block không có trong bãi; rỗng là hợp lệ.
    Câu nêu tối đa `UNKNOWN_BLOCKS_SHOWN` mã đầu tiên theo thứ tự gửi, còn nữa thì thêm
    "…"."""
    existing = set(known)
    missing = [code for code in chosen if code not in existing]
    if not missing:
        return {}
    template = (
        UNKNOWN_BLOCKS_MORE if len(missing) > UNKNOWN_BLOCKS_SHOWN else UNKNOWN_BLOCKS
    )
    codes = ", ".join(missing[:UNKNOWN_BLOCKS_SHOWN])
    return {BLOCKS: [template.format(codes=codes)]}


def plan_assignment[R](
    rtg: R,
    chosen: Iterable[str],
    owners: Mapping[str, R | None],
) -> AssignmentPlan[R]:
    """Gán tập block `chosen` cho RTG `rtg`, thay hẳn tập hiện tại.

    `owners` là RTG đang phụ trách mỗi block của bãi (None là chưa có). Mã trong
    `chosen` mà không có trong `owners` bị bỏ qua: kiểm bằng `unknown_blocks` trước.
    Block trong `chosen` đang thuộc RTG khác thì chuyển sang `rtg`; block đang thuộc
    `rtg` mà không có trong `chosen` thì không còn RTG. Tập không đổi thì kế hoạch
    rỗng.
    """
    selected = set(chosen)
    moves: dict[str, R | None] = {}
    for block, owner in owners.items():
        if block in selected and owner != rtg:
            moves[block] = rtg
        elif block not in selected and owner == rtg:
            moves[block] = None
    after = {block: moves.get(block, owner) for block, owner in owners.items()}
    affected: set[R] = set()
    for block, new_owner in moves.items():
        for key in (owners[block], new_owner):
            if key is not None:
                affected.add(key)
    rtg_blocks: dict[R, tuple[tuple[str, ...], tuple[str, ...]]] = {}
    for key in affected:
        old = sorted_blocks(block for block, owner in owners.items() if owner == key)
        new = sorted_blocks(block for block, owner in after.items() if owner == key)
        if old != new:
            rtg_blocks[key] = (old, new)
    return AssignmentPlan(moves=moves, rtg_blocks=rtg_blocks)


def creation_audit(new: NewEquipment, status: EquipmentStatus) -> dict[str, Any]:
    """`after` của nhật ký `EQUIPMENT_CREATE`."""
    return {CODE: new.code, "type": new.type.value, "status": status.value}


def code_audit(before: str, after: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """(`before`, `after`) của nhật ký `EQUIPMENT_UPDATE`: mã trước/sau."""
    return {CODE: before}, {CODE: after}


def status_audit(
    before: EquipmentStatus,
    after: EquipmentStatus,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(`before`, `after`) của nhật ký `EQUIPMENT_STATUS`: trạng thái trước/sau."""
    return {"status": before.value}, {"status": after.value}


def blocks_audit(
    before: tuple[str, ...],
    after: tuple[str, ...],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(`before`, `after`) của nhật ký `EQUIPMENT_BLOCKS`: danh sách block trước/sau,
    theo vị trí."""
    return {BLOCKS: list(before)}, {BLOCKS: list(after)}
