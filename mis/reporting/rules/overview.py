"""Luật tổng quan bãi (FR-09, màn D1; story 2.7): mức lấp đầy, bay đầy nhất, tổng khu,
bộ lọc, từ các con số đếm sẵn (Python thuần).

- `fill_percent`: phần trăm làm tròn xuống một chữ số thập phân, không quá 100.
- `block_fill`, `peak_bay`: sức chứa và lấp đầy của một block; bay có nhiều container
  nhất (bằng nhau thì bay số nhỏ).
- `bay_capacity` (story 2.8): số ô dùng được của một bay (row x giới hạn tier), dùng
  chung cho bay đầy nhất (D1) và dải bay (D2).
- `zone_fills`: tổng khu F và H (luôn đủ hai khu, kể cả khi chưa có block).
- `normalize_filters`: bộ lọc tàu/POD/loại hàng đã chuẩn hóa mà máy chủ áp dụng.

Sức chứa là số ô dùng được: row x bay x giới hạn tier (vd. 6 x 75 x 4 = 1.800 ô).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from mis.catalog.rules.layout import BLOCK_SIDES
from mis.containers.rules.facts import CargoKind

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Mapping

MAX_PERCENT = 100.0
# Một chữ số thập phân: tính trên phần nghìn rồi chia 10.
_PER_MILLE = 1000
_TENTHS = 10


def fill_percent(part: int, whole: int) -> float:
    """`part / whole x 100`, làm tròn xuống một chữ số thập phân, không quá 100.

    Tính bằng số nguyên (không sai số dấu phẩy động): 1/1800 là 0.0, 252/1800 là 14.0,
    21/24 là 87.5. `whole` không dương thì 0.0.
    """
    if whole <= 0 or part <= 0:
        return 0.0
    return min(part * _PER_MILLE // whole / _TENTHS, MAX_PERCENT)


@dataclass(frozen=True, slots=True)
class Fill:
    """Sức chứa (ô dùng được), số container đang nằm (claim OCCUPIED), phần trăm."""

    capacity: int
    occupied: int
    fill_percent: float


@dataclass(frozen=True, slots=True)
class BayPeak:
    """Bay có nhiều container nhất của một block; block trống thì `bay` None."""

    bay: int | None
    occupied: int
    percent: float


def block_capacity(rows: int, bays: int, tier_limit: int) -> int:
    """Số ô dùng được của block: row x bay x giới hạn tier."""
    return rows * bays * tier_limit


def bay_capacity(rows: int, tier_limit: int) -> int:
    """Số ô dùng được của một bay: row x giới hạn tier (vd. 6 x 4 = 24 ô)."""
    return rows * tier_limit


def block_fill(*, rows: int, bays: int, tier_limit: int, occupied: int) -> Fill:
    capacity = block_capacity(rows, bays, tier_limit)
    return Fill(
        capacity=capacity,
        occupied=occupied,
        fill_percent=fill_percent(occupied, capacity),
    )


def peak_bay(
    bay_counts: Mapping[int, int],
    *,
    rows: int,
    tier_limit: int,
) -> BayPeak:
    """Bay có nhiều container nhất trên `rows x tier_limit` ô của một bay.

    Bằng nhau thì lấy bay số nhỏ. Không có bay nào có container thì `BayPeak(None, 0,
    0.0)`.
    """
    best: tuple[int, int] | None = None
    for bay, count in bay_counts.items():
        if count <= 0:
            continue
        if best is None or count > best[1] or (count == best[1] and bay < best[0]):
            best = (bay, count)
    if best is None:
        return BayPeak(bay=None, occupied=0, percent=0.0)
    bay, count = best
    return BayPeak(
        bay=bay,
        occupied=count,
        percent=fill_percent(count, bay_capacity(rows, tier_limit)),
    )


def block_side(code: str) -> str:
    """Khu của block theo mã: `F` (bên trái sơ đồ) hoặc `H` (bên phải). Mã lạ là
    ValueError."""
    side = code[:1]
    if side not in BLOCK_SIDES:
        msg = f"Mã block không hợp lệ: {code!r}."
        raise ValueError(msg)
    return side


def zone_fills(blocks: Iterable[tuple[str, Fill]]) -> dict[str, Fill]:
    """Tổng khu theo `(mã block, lấp đầy)`: luôn có đủ `F` và `H`; phần trăm tính trên
    tổng của khu (không phải trung bình các block)."""
    totals = {side: [0, 0] for side in BLOCK_SIDES}
    for code, fill in blocks:
        total = totals[block_side(code)]
        total[0] += fill.capacity
        total[1] += fill.occupied
    return {
        side: Fill(
            capacity=capacity,
            occupied=occupied,
            fill_percent=fill_percent(occupied, capacity),
        )
        for side, (capacity, occupied) in totals.items()
    }


@dataclass(frozen=True, slots=True)
class OverviewFilters:
    """Bộ lọc đã chuẩn hóa. Trong cùng một loại lọc thì OR, giữa các loại thì AND.

    - `vessel_visit_ids`: id chuyến, không trùng, tăng dần;
    - `pods`: POD viết hoa, bỏ khoảng trắng hai đầu, bỏ giá trị trống, không trùng,
      sắp theo chữ cái;
    - `kinds`: loại hàng, không trùng, theo thứ tự GP, RF, DG.
    """

    vessel_visit_ids: tuple[int, ...] = ()
    pods: tuple[str, ...] = ()
    kinds: tuple[CargoKind, ...] = ()

    @property
    def active(self) -> bool:
        """Có ít nhất một lọc (khi không có lọc nào thì `matching` là None)."""
        return bool(self.vessel_visit_ids or self.pods or self.kinds)


def normalize_pod(value: str) -> str:
    return value.strip().upper()


def normalize_filters(
    *,
    vessel_visit_ids: Iterable[int] = (),
    pods: Iterable[str] = (),
    kinds: Iterable[CargoKind] = (),
) -> OverviewFilters:
    wanted_kinds = set(kinds)
    return OverviewFilters(
        vessel_visit_ids=tuple(sorted(set(vessel_visit_ids))),
        pods=tuple(sorted({pod for value in pods if (pod := normalize_pod(value))})),
        kinds=tuple(kind for kind in CargoKind if kind in wanted_kinds),
    )
