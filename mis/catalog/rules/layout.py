"""Luật bố cục block (FR-02, AD-6; story 2.1).

Bãi có đúng 24 block F1-F12, H1-H12. Bố cục của một block gồm số row, bay, tier, giới
hạn tier, hướng hàng (`BlockDirection`), khu đặc biệt (`SpecialZone`) và số ổ cắm
reefer. Ô là giá trị ảo (block, bay, row, tier), không có bảng ô (AD-6).

- `check_layout`: lỗi theo trường của một bố cục đầy đủ (giá trị đã đúng kiểu).
- `apply_changes`: bố cục sau khi sửa (PATCH chỉ gửi trường muốn đổi).
- `layout_from_mapping`, `check_default_blocks`: kiểm kiểu và giá trị của dữ liệu thô
  (file cấu hình mặc định `catalog/default_blocks.json`) bằng cùng luật.
- `layout_audit`, `update_audit`: `after` của `BLOCK_CREATE`, trước/sau của
  `BLOCK_UPDATE` (chỉ các khóa đã đổi).

Tên trường là tên của API; lỗi trả theo dạng `{tên trường: [câu tiếng Việt]}`.
"""

from __future__ import annotations

from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import fields
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any

if TYPE_CHECKING:
    from collections.abc import Mapping


class BlockDirection(StrEnum):
    """Hướng hàng của block."""

    EXPORT = "EXPORT"
    IMPORT = "IMPORT"
    EMPTY = "EMPTY"


class SpecialZone(StrEnum):
    """Khu đặc biệt của block."""

    NONE = "NONE"
    REEFER = "REEFER"
    DG = "DG"


# Mã block theo vị trí: F1…F12 (bên trái sơ đồ) rồi H1…H12 (bên phải), F1/H1 sát cầu
# tàu. Danh sách đầy đủ và cố định: không thêm, không xóa block (story 2.1).
BLOCKS_PER_SIDE = 12
BLOCK_SIDES = ("F", "H")
BLOCK_CODES: tuple[str, ...] = tuple(
    f"{side}{number}"
    for side in BLOCK_SIDES
    for number in range(1, BLOCKS_PER_SIDE + 1)
)
_POSITIONS = {code: index for index, code in enumerate(BLOCK_CODES)}

# Tên trường của API.
CODE = "code"
ROWS = "rows"
BAYS = "bays"
TIERS = "tiers"
TIER_LIMIT = "tier_limit"
DIRECTION = "direction"
SPECIAL_ZONE = "special_zone"
REEFER_PLUGS = "reefer_plugs"

# [GIẢ ĐỊNH] cận trên của row, bay, tier (story 2.1).
MIN_DIMENSION = 1
MAX_DIMENSION = 99

REQUIRED = "Bắt buộc nhập."
NOT_INTEGER = "Phải là số nguyên."
NOT_IN_LIST = "Giá trị không nằm trong danh sách cho phép."
DIMENSION_RANGE = f"Nhập số nguyên từ {MIN_DIMENSION} đến {MAX_DIMENSION}."
TIER_LIMIT_RANGE = "Giới hạn tier phải từ 1 đến số tier ({tiers})."
REEFER_PLUGS_NEGATIVE = "Số ổ cắm reefer không được âm."
REEFER_PLUGS_RANGE = (
    "Số ổ cắm reefer phải từ 0 đến {max} (số row nhân số bay nhân giới hạn tier)."
)
REEFER_PLUGS_NOT_REEFER = (
    "Chỉ block khu Reefer có ổ cắm reefer. Nhập 0, hoặc đổi khu đặc biệt sang Reefer."
)
# Câu của 409 INVALID_TRANSITION khi nạp cấu hình mặc định lúc bãi đã có block.
LOAD_DEFAULTS_HAS_BLOCKS = "Bãi đã có block. Sửa từng block thay vì nạp lại."


@dataclass(frozen=True, slots=True)
class BlockLayout:
    """Nhóm trường "bố cục" của một block (không gồm mã và version)."""

    rows: int
    bays: int
    tiers: int
    tier_limit: int
    direction: BlockDirection
    special_zone: SpecialZone
    reefer_plugs: int


# Tên các trường bố cục, theo thứ tự khai báo.
LAYOUT_FIELDS: tuple[str, ...] = tuple(field.name for field in fields(BlockLayout))
ENUM_FIELDS: dict[str, type[StrEnum]] = {
    DIRECTION: BlockDirection,
    SPECIAL_ZONE: SpecialZone,
}


@dataclass(frozen=True, slots=True)
class LayoutChanges:
    """Dữ liệu sửa bố cục một block; trường None là giữ nguyên. Không có mã block."""

    layout_version: int
    rows: int | None = None
    bays: int | None = None
    tiers: int | None = None
    tier_limit: int | None = None
    direction: BlockDirection | None = None
    special_zone: SpecialZone | None = None
    reefer_plugs: int | None = None


@dataclass(frozen=True, slots=True)
class DefaultBlock:
    """Một block của file cấu hình mặc định."""

    code: str
    layout: BlockLayout


def is_block_code(code: str) -> bool:
    """`code` là một trong 24 mã block (đúng chữ hoa)."""
    return code in _POSITIONS


def block_position(code: str) -> int:
    """Vị trí của block trên sơ đồ (F1 = 0 … F12 = 11, H1 = 12 … H12 = 23), để sắp
    danh sách. Mã lạ là ValueError."""
    try:
        return _POSITIONS[code]
    except KeyError:
        msg = f"Mã block không hợp lệ: {code!r}."
        raise ValueError(msg) from None


def slot_count(layout: BlockLayout) -> int:
    """Số ô của block: row x bay x tier (ô ảo, AD-6)."""
    return layout.rows * layout.bays * layout.tiers


def max_reefer_plugs(layout: BlockLayout) -> int:
    """Số ổ cắm reefer tối đa: mỗi ô dùng được (row x bay x giới hạn tier) một ổ."""
    return layout.rows * layout.bays * layout.tier_limit


def _format_count(value: int) -> str:
    """Số có dấu chấm ngăn hàng nghìn (1.800)."""
    return f"{value:,}".replace(",", ".")


def check_layout(layout: BlockLayout) -> dict[str, list[str]]:
    """Lỗi theo trường của một bố cục đầy đủ; rỗng là hợp lệ.

    - `rows`, `bays`, `tiers`: số nguyên từ 1 đến 99.
    - `tier_limit`: từ 1 đến `tiers`; khi `tiers` đã sai thì từ 1 đến 99.
    - `reefer_plugs`: bằng 0 khi khu đặc biệt khác REEFER. Với REEFER: không âm, và
      không quá row x bay x giới hạn tier (cận trên chỉ xét khi ba số đó hợp lệ).
    """
    errors = _size_errors(layout)
    if problem := _reefer_plugs_error(layout, sizes_valid=not errors):
        errors[REEFER_PLUGS] = [problem]
    return errors


def _size_errors(layout: BlockLayout) -> dict[str, list[str]]:
    """Lỗi của `rows`, `bays`, `tiers`, `tier_limit`."""
    errors: dict[str, list[str]] = {}
    for name in (ROWS, BAYS, TIERS):
        if not MIN_DIMENSION <= getattr(layout, name) <= MAX_DIMENSION:
            errors[name] = [DIMENSION_RANGE]
    if TIERS in errors:
        if not MIN_DIMENSION <= layout.tier_limit <= MAX_DIMENSION:
            errors[TIER_LIMIT] = [DIMENSION_RANGE]
    elif not 1 <= layout.tier_limit <= layout.tiers:
        errors[TIER_LIMIT] = [TIER_LIMIT_RANGE.format(tiers=layout.tiers)]
    return errors


def _reefer_plugs_error(layout: BlockLayout, *, sizes_valid: bool) -> str | None:
    """Lỗi của `reefer_plugs`; cận trên chỉ xét khi các kích thước đều hợp lệ."""
    if layout.special_zone != SpecialZone.REEFER:
        return None if layout.reefer_plugs == 0 else REEFER_PLUGS_NOT_REEFER
    if layout.reefer_plugs < 0:
        return REEFER_PLUGS_NEGATIVE
    bound = max_reefer_plugs(layout)
    if sizes_valid and layout.reefer_plugs > bound:
        return REEFER_PLUGS_RANGE.format(max=_format_count(bound))
    return None


def apply_changes(current: BlockLayout, changes: LayoutChanges) -> BlockLayout:
    """Bố cục sau khi sửa: trường None của `changes` giữ giá trị hiện tại. Chưa kiểm
    luật (gọi `check_layout` trên kết quả)."""
    values = {}
    for name in LAYOUT_FIELDS:
        new = getattr(changes, name)
        values[name] = getattr(current, name) if new is None else new
    return BlockLayout(**values)


def _is_integer(value: object) -> bool:
    # bool là lớp con của int trong Python, nhưng `true` không phải số trong file JSON.
    return isinstance(value, int) and not isinstance(value, bool)


def layout_from_mapping(
    raw: Mapping[str, object],
) -> tuple[BlockLayout | None, dict[str, list[str]]]:
    """Bố cục từ dữ liệu thô (vd. một mục của file JSON) và lỗi theo trường.

    Thiếu trường: "Bắt buộc nhập."; số không phải số nguyên (kể cả `true`/`false`,
    `4.0`, `"4"`): "Phải là số nguyên."; hướng hàng, khu đặc biệt ngoài danh sách:
    "Giá trị không nằm trong danh sách cho phép.". Đúng kiểu thì kiểm tiếp bằng
    `check_layout`. Có lỗi thì bố cục là None. Khóa khác (vd. `code`) không xét ở đây.
    """
    errors: dict[str, list[str]] = {}
    values: dict[str, Any] = {}
    for name in LAYOUT_FIELDS:
        if name not in raw:
            errors[name] = [REQUIRED]
            continue
        value = raw[name]
        enum = ENUM_FIELDS.get(name)
        if enum is None:
            if _is_integer(value):
                values[name] = value
            else:
                errors[name] = [NOT_INTEGER]
        elif isinstance(value, str) and value in {member.value for member in enum}:
            values[name] = enum(value)
        else:
            errors[name] = [NOT_IN_LIST]
    if errors:
        return None, errors
    layout = BlockLayout(**values)
    if errors := check_layout(layout):
        return None, errors
    return layout, {}


def check_default_blocks(data: object) -> tuple[list[DefaultBlock], list[str]]:
    """Kiểm nội dung file cấu hình mặc định (đã đọc JSON) bằng cùng luật bố cục.

    Hợp lệ khi `data` là danh sách đúng 24 mục, mỗi mục một mã của `BLOCK_CODES`
    (không trùng, không thiếu), chỉ có `code` và các trường bố cục, và bố cục qua
    `layout_from_mapping`. Trả (các block sắp theo vị trí, các lỗi dạng
    "F1.rows: …"); có lỗi thì danh sách block rỗng.
    """
    if not isinstance(data, list):
        return [], ["Nội dung phải là một danh sách block."]
    problems: list[str] = []
    seen: set[str] = set()
    blocks: dict[str, DefaultBlock] = {}
    allowed_keys = {CODE, *LAYOUT_FIELDS}
    for index, item in enumerate(data):
        if not isinstance(item, dict):
            problems.append(f"Mục {index}: phải là một object.")
            continue
        code = item.get(CODE)
        if not isinstance(code, str) or not is_block_code(code):
            problems.append(
                f"Mục {index}.{CODE}: mã block phải là một trong F1-F12, H1-H12.",
            )
            continue
        if code in seen:
            problems.append(f"{code}: mã block bị trùng.")
            continue
        seen.add(code)
        problems.extend(
            f"{code}.{key}: trường không có trong bố cục block."
            for key in sorted(map(str, set(item) - allowed_keys))
        )
        layout, errors = layout_from_mapping(item)
        for name, messages in errors.items():
            problems.extend(f"{code}.{name}: {message}" for message in messages)
        if layout is not None:
            blocks[code] = DefaultBlock(code=code, layout=layout)
    problems.extend(f"{code}: thiếu block." for code in BLOCK_CODES if code not in seen)
    if problems:
        return [], problems
    return [blocks[code] for code in BLOCK_CODES], []


def layout_audit(layout: BlockLayout) -> dict[str, Any]:
    """`after` của nhật ký `BLOCK_CREATE`: mọi trường bố cục (enum ghi bằng giá trị)."""
    return {name: _audit_value(value) for name, value in asdict(layout).items()}


def update_audit(
    before: BlockLayout,
    after: BlockLayout,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(`before`, `after`) của nhật ký `BLOCK_UPDATE`: chỉ các khóa đã đổi."""
    old: dict[str, Any] = {}
    new: dict[str, Any] = {}
    for name in LAYOUT_FIELDS:
        old_value, new_value = getattr(before, name), getattr(after, name)
        if old_value != new_value:
            old[name] = _audit_value(old_value)
            new[name] = _audit_value(new_value)
    return old, new


def _audit_value(value: object) -> object:
    return value.value if isinstance(value, StrEnum) else value
