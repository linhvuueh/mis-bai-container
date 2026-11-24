"""`yard.services.bay_counts` và `bay_claims` (story 2.8): số claim OCCUPIED/RESERVED
theo bay của một block, và mọi claim của một bay. Chỉ đọc; một câu SQL mỗi hàm.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.yard import services
from mis.yard.rules.hc import ClaimKind
from mis.yard.services import BayClaim
from mis.yard.services import BayCount
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from mis.containers.models import Container

pytestmark = pytest.mark.django_db

_serials = iter(range(300_000, 999_999))


def claim(slot: str, kind: str = "OCCUPIED", **values) -> Container:
    container = create_container(container_number(next(_serials)))
    create_claim(container, slot, kind, **values)
    return container


@pytest.fixture(autouse=True)
def blocks() -> dict[str, int]:
    return {block.code: block.pk for block in create_default_blocks()}


def test_empty_block_has_no_bay(blocks):
    assert services.bay_counts(blocks["F1"]) == {}
    assert services.bay_claims(blocks["F1"], 1) == []


def test_counts_occupied_and_reserved_per_bay_of_one_block(blocks):
    claim("F5-31-1-1")
    claim("F5-31-1-2")
    claim("F5-31-2-1", "RESERVED")
    claim("F5-2-1-1", "RESERVED", seq=2, holder_order_id=9)
    claim("F5-75-6-1")
    # Block khác: không tính.
    claim("F6-31-1-1")

    assert services.bay_counts(blocks["F5"]) == {
        2: BayCount(occupied=0, reserved=1),
        31: BayCount(occupied=2, reserved=1),
        75: BayCount(occupied=1, reserved=0),
    }
    assert list(services.bay_counts(blocks["F5"])) == [2, 31, 75]


def test_bay_claims_sorted_by_row_then_tier(blocks):
    second = claim("F5-31-2-1")
    top = claim("F5-31-1-2")
    held = claim("F5-31-2-2", "RESERVED", seq=1, holder_order_id=42)
    bottom = claim("F5-31-1-1")
    claim("F5-30-1-1")
    claim("F6-31-1-1")

    assert services.bay_claims(blocks["F5"], 31) == [
        BayClaim(1, 1, ClaimKind.OCCUPIED, bottom.pk, None),
        BayClaim(1, 2, ClaimKind.OCCUPIED, top.pk, None),
        BayClaim(2, 1, ClaimKind.OCCUPIED, second.pk, None),
        BayClaim(2, 2, ClaimKind.RESERVED, held.pk, 42),
    ]


def test_one_query_each(blocks, django_assert_num_queries):
    block = Block.objects.get(code="H2")
    for row in range(1, block.rows + 1):
        for tier in range(1, block.tier_limit + 1):
            claim(f"H2-10-{row}-{tier}")
            claim(f"H2-11-{row}-{tier}")

    with django_assert_num_queries(1):
        counts = services.bay_counts(blocks["H2"])
    with django_assert_num_queries(1):
        claims = services.bay_claims(blocks["H2"], 10)

    assert counts == {10: BayCount(occupied=24), 11: BayCount(occupied=24)}
    assert len(claims) == 24  # noqa: PLR2004
