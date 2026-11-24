"""Dữ kiện container cho nhân HC (`containers/rules/facts.py`, story 2.4).

- `needs_reefer_plug`: chỉ RF có hướng hàng khác EMPTY; reefer rỗng xét như hàng rỗng
  `[GIẢ ĐỊNH]`.
- `is_dg`: chỉ loại DG.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from mis.catalog.rules.layout import BlockDirection
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.facts import ContainerFacts


def facts(kind: CargoKind, direction: BlockDirection) -> ContainerFacts:
    return ContainerFacts(
        container_id=1,
        kind=kind,
        direction=direction,
        vgm_kg=None,
        imdg_class="3" if kind == CargoKind.DG else None,
    )


@pytest.mark.parametrize(
    ("kind", "direction", "expected"),
    [
        (CargoKind.RF, BlockDirection.EXPORT, True),
        (CargoKind.RF, BlockDirection.IMPORT, True),
        (CargoKind.RF, BlockDirection.EMPTY, False),
        (CargoKind.GP, BlockDirection.EXPORT, False),
        (CargoKind.GP, BlockDirection.IMPORT, False),
        (CargoKind.GP, BlockDirection.EMPTY, False),
        (CargoKind.DG, BlockDirection.EXPORT, False),
        (CargoKind.DG, BlockDirection.IMPORT, False),
        (CargoKind.DG, BlockDirection.EMPTY, False),
    ],
)
def test_needs_reefer_plug_only_for_a_loaded_reefer(kind, direction, expected):
    assert facts(kind, direction).needs_reefer_plug is expected


@pytest.mark.parametrize(
    ("kind", "expected"),
    [(CargoKind.DG, True), (CargoKind.GP, False), (CargoKind.RF, False)],
)
@pytest.mark.parametrize("direction", list(BlockDirection))
def test_is_dg_only_for_kind_dg(kind, expected, direction):
    assert facts(kind, direction).is_dg is expected


def test_facts_are_frozen():
    container = facts(CargoKind.GP, BlockDirection.EXPORT)

    with pytest.raises(FrozenInstanceError):
        container.vgm_kg = 1  # type: ignore[misc]
