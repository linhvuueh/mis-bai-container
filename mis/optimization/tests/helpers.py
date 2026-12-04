"""Dữ liệu dựng test thuần của `optimization` (không CSDL): bố cục mặc định thật và
dữ kiện container.

Bố cục mặc định (`catalog/default_blocks.json`): F1-F6, H1-H6 xuất; F7-F9, H7-H9 nhập;
F10 xuất + DG; H10 nhập + DG; F11-F12 rỗng; H11 xuất + Reefer (150 ổ); H12 nhập +
Reefer. Mỗi block 6 row x 75 bay x 4 tier, giới hạn tier 4.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from mis.catalog.rules import layout
from mis.catalog.rules.layout import BlockDirection
from mis.common.rules.slot import Slot
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.facts import ContainerFacts
from mis.yard.rules import hc

if TYPE_CHECKING:
    from collections.abc import Iterable

MAX_VGM_KG = 30480
EXPORT = BlockDirection.EXPORT
IMPORT = BlockDirection.IMPORT
EMPTY = BlockDirection.EMPTY
S = Slot.parse


def default_layouts() -> dict[str, layout.BlockLayout]:
    path = Path(layout.__file__).resolve().parent.parent / "default_blocks.json"
    blocks, problems = layout.check_default_blocks(
        json.loads(path.read_text(encoding="utf-8")),
    )
    assert problems == []
    return {block.code: block.layout for block in blocks}


LAYOUTS = default_layouts()


def gp(
    container_id: int,
    direction: BlockDirection = EXPORT,
    *,
    vgm_kg: int | None = 20_000,
) -> ContainerFacts:
    return ContainerFacts(
        container_id=container_id,
        kind=CargoKind.GP,
        direction=direction,
        vgm_kg=vgm_kg,
        imdg_class=None,
    )


def reefer(container_id: int, direction: BlockDirection = EXPORT) -> ContainerFacts:
    return replace(gp(container_id, direction), kind=CargoKind.RF)


def dg(
    container_id: int,
    imdg_class: str | None,
    direction: BlockDirection = EXPORT,
) -> ContainerFacts:
    return replace(
        gp(container_id, direction),
        kind=CargoKind.DG,
        imdg_class=imdg_class,
    )


def occupied(code: str, container: ContainerFacts, **values: object) -> hc.Claim:
    return hc.Claim(
        slot=S(code),
        container=container,
        kind=hc.ClaimKind.OCCUPIED,
        **values,
    )


def reserved(code: str, container: ContainerFacts, seq: int) -> hc.Claim:
    return hc.Claim(
        slot=S(code),
        container=container,
        kind=hc.ClaimKind.RESERVED,
        seq=seq,
        holder_order_id=seq,
    )


def yard(
    claims: Iterable[hc.Claim] = (),
    **layouts: layout.BlockLayout,
) -> hc.Projection:
    """Bãi dự kiến 24 block mặc định (đổi bố cục block nào thì truyền theo mã)."""
    return hc.project({**LAYOUTS, **layouts}, claims)


def fill_stack(  # noqa: PLR0913, PLR0917 (dựng test, gọi theo vị trí cho gọn)
    block: str,
    bay: int,
    row: int,
    height: int,
    first_id: int,
    make=gp,
) -> list[hc.Claim]:
    """`height` claim `OCCUPIED` từ tier 1 của một chồng, id container từ `first_id`."""
    return [
        occupied(f"{block}-{bay}-{row}-{tier}", make(first_id + tier))
        for tier in range(1, height + 1)
    ]
