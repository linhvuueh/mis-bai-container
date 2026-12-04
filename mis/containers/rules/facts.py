"""Dữ kiện container mà nhân HC cần (`yard.rules.hc`, AD-5; story 2.4).

`ContainerFacts` là dataclass thuần: `yard.services` đọc Container rồi dựng nó, nhân HC
chỉ đọc các trường dưới đây, không chạm ORM.

- `kind`: loại hàng GP (thường), RF (reefer), DG (hàng nguy hiểm).
- `direction`: hướng hàng của container, cùng enum với hướng hàng của block
  (`catalog.rules.layout.BlockDirection`) để HC-4 so trực tiếp.
- `vgm_kg`: VGM đã khai (kg), None khi chưa có. HC-8 chỉ xét khi có số; "VGM hợp lệ"
  của điều kiện xếp là việc của story 2.5.
- `imdg_class`: lớp IMDG dạng chuỗi ("3", "2.1"), chỉ có nghĩa với DG (HC-7).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from mis.catalog.rules.layout import BlockDirection


class CargoKind(StrEnum):
    """Loại hàng của container."""

    GP = "GP"
    RF = "RF"
    DG = "DG"


@dataclass(frozen=True, slots=True)
class ContainerFacts:
    """Dữ kiện một container cho nhân HC."""

    container_id: int
    kind: CargoKind
    direction: BlockDirection
    vgm_kg: int | None
    imdg_class: str | None

    @property
    def needs_reefer_plug(self) -> bool:
        """Cần ổ cắm reefer (HC-5): loại RF có hướng hàng khác EMPTY. Reefer rỗng xét
        như hàng rỗng, không cắm điện `[GIẢ ĐỊNH]`."""
        return self.kind == CargoKind.RF and self.direction != BlockDirection.EMPTY

    @property
    def is_dg(self) -> bool:
        """Hàng nguy hiểm (HC-6, HC-7)."""
        return self.kind == CargoKind.DG


@dataclass(frozen=True, slots=True)
class ShippingFacts:
    """Số container, chuyến tàu và cảng đích của một lượt (story 5.2 phần A): ảnh chụp
    payload của job tối ưu (hợp đồng EXT/V1 mục 3.4) và tiêu chí "cùng chuyến tàu" của
    luật dự phòng. Không phải dữ kiện nhân HC.

    - `vessel_visit_id`, `vessel_name`, `voyage_no`: None khi lượt chưa gắn chuyến.
    - `pod`: mã cảng đích, None khi trống.
    """

    number: str
    vessel_visit_id: int | None
    vessel_name: str | None
    voyage_no: str | None
    pod: str | None
