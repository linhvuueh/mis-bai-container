"""Luật làn cổng (AD-18, AD-24; story 5.1 phần A).

- Bãi có 4 làn vào (`IN-1`…`IN-4`) và 4 làn ra (`OUT-1`…`OUT-4`) `[GIẢ ĐỊNH]`; v1 không
  có API sửa làn, lệnh `seed_demo` và `seed_lanes` tạo các làn này (`STANDARD_LANES`).
- Mã làn: `clean_code` (bỏ khoảng trắng đầu/cuối, viết hoa) rồi `is_code`.
- Chiều làn (`LaneDirection`) là phần trước dấu `-` của mã; tên hiển thị
  ("Làn IN 3") tính từ mã bằng `lane_label`.
- Thứ tự danh sách (`list_order`): IN trước OUT, trong mỗi chiều theo số.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


# Thứ tự khai báo là thứ tự trong danh sách: IN trước OUT (`list_order`).
class LaneDirection(StrEnum):
    """Chiều của làn: IN là làn vào, OUT là làn ra."""

    IN = "IN"
    OUT = "OUT"


# Số làn mỗi chiều `[GIẢ ĐỊNH]`.
LANES_PER_DIRECTION = 4
CODE_SEPARATOR = "-"
# Cột `code` vừa mã dài nhất ("OUT-4"), dư chỗ cho số hai chữ số.
CODE_MAX_LENGTH = 8
# Mã làn: chiều, dấu gạch ngang, số từ 1 (không có số 0 đứng đầu).
CODE_PATTERN = re.compile(
    rf"(?:{'|'.join(LaneDirection)}){CODE_SEPARATOR}[1-9][0-9]?",
)

# Tên trường của API chọn làn.
LANE_CODE = "lane_code"
REQUIRED = "Bắt buộc chọn làn."
UNKNOWN_LANE = "Không có làn {code}. Chọn một làn trong danh sách."

_DIRECTION_POSITIONS = {
    direction: index for index, direction in enumerate(LaneDirection)
}


@dataclass(frozen=True, slots=True)
class LaneSpec:
    """Một làn cần có: mã và chiều."""

    code: str
    direction: LaneDirection


def lane_code(direction: LaneDirection, number: int) -> str:
    """Mã làn của chiều `direction`, số `number` (vd. `IN-3`)."""
    return f"{direction.value}{CODE_SEPARATOR}{number}"


# 8 làn chuẩn, theo thứ tự danh sách (IN-1…IN-4, OUT-1…OUT-4).
STANDARD_LANES = tuple(
    LaneSpec(code=lane_code(direction, number), direction=direction)
    for direction in LaneDirection
    for number in range(1, LANES_PER_DIRECTION + 1)
)
LANE_CODES = tuple(spec.code for spec in STANDARD_LANES)


def clean_code(raw: str) -> str:
    """Mã như đã lưu: bỏ khoảng trắng đầu/cuối, viết hoa (`in-3` thành `IN-3`).

    Chỉ viết hoa khi chuỗi toàn ký tự ASCII: `upper()` của Unicode có thể đổi ký tự lạ
    thành chữ ASCII, làm một mã sai khớp một làn có thật.
    """
    stripped = raw.strip()
    return stripped.upper() if stripped.isascii() else stripped


def is_code(code: str) -> bool:
    """`code` (đã qua `clean_code`) đúng định dạng mã làn."""
    return CODE_PATTERN.fullmatch(code) is not None


def _parts(code: str) -> tuple[LaneDirection, int]:
    """(chiều, số) của một mã đúng định dạng; mã sai thì ValueError."""
    if not is_code(code):
        msg = f"Mã làn không hợp lệ: {code!r}"
        raise ValueError(msg)
    direction, number = code.split(CODE_SEPARATOR)
    return LaneDirection(direction), int(number)


def lane_direction(code: str) -> LaneDirection:
    """Chiều của làn theo mã (`IN-3` là IN)."""
    return _parts(code)[0]


def lane_label(code: str) -> str:
    """Tên hiển thị của làn theo mã: `IN-3` là "Làn IN 3"."""
    direction, number = _parts(code)
    return f"Làn {direction.value} {number}"


def list_order(code: str) -> tuple[int, int]:
    """Khóa sắp danh sách làn: IN trước OUT, trong mỗi chiều theo số (IN-2 trước
    IN-10)."""
    direction, number = _parts(code)
    return (_DIRECTION_POSITIONS[direction], number)


def check_choice(code: str, *, exists: bool) -> list[str]:
    """Lỗi của mã làn chọn (đã qua `clean_code`); rỗng là hợp lệ. `exists`: CSDL có
    làn mang mã này."""
    if not code:
        return [REQUIRED]
    if not exists:
        return [UNKNOWN_LANE.format(code=code)]
    return []


def creation_audit(spec: LaneSpec) -> dict[str, Any]:
    """`after` của nhật ký `LANE_CREATE`."""
    return {"code": spec.code, "direction": spec.direction.value}
