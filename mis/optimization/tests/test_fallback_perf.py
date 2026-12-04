"""Đo thời gian gợi ý dự phòng (NFR-02; story 5.2 phần A): block đích của bãi mặc định
lấp khoảng 85% thì service gợi ý dự phòng cho một container xong trong 3 giây.

Thời gian đo gồm cả đọc bãi dự kiến cả bãi (`yard.services.projected_yard()`), dữ kiện
container, luật dự phòng và ghi PlacementSuggestion. Block đích lấp theo mẫu: chồng có
`(bay + row) % 7 == 0` để trống, mọi chồng khác đủ 4 tầng (386/450 chồng, khoảng 86%).
"""

from __future__ import annotations

import time

import pytest

from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_vessel_visit
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.optimization import services
from mis.optimization.models import PlacementSuggestion
from mis.yard.models import SlotClaim

pytestmark = pytest.mark.django_db

BUDGET_SECONDS = 3.0
ROWS, BAYS, TIERS = 6, 75, 4


def _is_empty_stack(bay: int, row: int) -> bool:
    return (bay + row) % 7 == 0


def fill_block(code: str, *, owner: str, **container_values) -> float:
    """Lấp block `code` theo mẫu ở docstring module (ghi thẳng bằng ORM, hai lệnh
    `bulk_create`); trả tỷ lệ lấp."""
    block = Block.objects.get(code=code)
    slots = [
        (bay, row, tier)
        for bay in range(1, BAYS + 1)
        for row in range(1, ROWS + 1)
        if not _is_empty_stack(bay, row)
        for tier in range(1, TIERS + 1)
    ]
    containers = Container.objects.bulk_create(
        Container(
            number=container_number(serial, owner=owner),
            stage="IN_YARD",
            **{"direction": "EXPORT", "kind": "GP", **container_values},
        )
        for serial in range(1, len(slots) + 1)
    )
    SlotClaim.objects.bulk_create(
        SlotClaim(
            block=block,
            kind="OCCUPIED",
            container=container,
            bay=bay,
            row=row,
            tier=tier,
        )
        for container, (bay, row, tier) in zip(containers, slots, strict=True)
    )
    return len(slots) / (ROWS * BAYS * TIERS)


def _timed(container_id: int):
    started = time.monotonic()
    suggestion = services.suggest_fallback(container_id)
    return suggestion, time.monotonic() - started


def test_gp_export_into_a_block_filled_85_percent():
    create_default_blocks()
    visit = create_vessel_visit("SONGHAU", "2611W")
    ratio = fill_block("F1", owner="PFA", vessel_visit=visit)
    assert 0.80 <= ratio <= 0.95  # noqa: PLR2004
    container = create_container(container_number(1), vessel_visit=visit)

    suggestion, elapsed = _timed(container.pk)

    assert suggestion is not None
    # Cùng chuyến tàu nằm ở F1: ô gợi ý ở F1, tier 1 của chồng trống đầu tiên.
    assert suggestion.slot.code == "F1-1-6-1"
    assert PlacementSuggestion.objects.count() == 1
    assert elapsed <= BUDGET_SECONDS, f"Gợi ý dự phòng mất {elapsed:.2f} giây."


def test_dg_with_no_feasible_slot_checks_every_candidate_in_time():
    """Trường hợp xấu nhất: block DG duy nhất của khu xuất (F10) lấp ~86% bằng DG lớp
    2.1, mỗi chồng trống đều kề DG khác lớp, nên luật kiểm hết mọi ứng viên rồi trả
    None."""
    create_default_blocks()
    ratio = fill_block("F10", owner="PFD", kind="DG", imdg_class="2.1")
    assert 0.80 <= ratio <= 0.95  # noqa: PLR2004
    container = create_container(container_number(1), kind="DG", imdg_class="3")

    suggestion, elapsed = _timed(container.pk)

    assert suggestion is None
    assert not PlacementSuggestion.objects.exists()
    assert elapsed <= BUDGET_SECONDS, f"Gợi ý dự phòng mất {elapsed:.2f} giây."
