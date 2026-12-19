"""`yard.services.occupancy_by_block` (story 2.7): đếm claim OCCUPIED theo block và
theo bay, có hoặc không có tập lượt lọc. Chỉ đọc; số câu SQL cố định.
"""

from __future__ import annotations

import pytest

from mis.catalog.tests.factories import create_default_blocks
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.yard import services
from mis.yard.services import Occupancy
from mis.yard.tests.factories import create_claim

pytestmark = pytest.mark.django_db

# Đếm không lọc: GROUP BY block, GROUP BY (block, bay), đọc mã block.
COUNT_QUERIES = 3
_serials = iter(range(200_000, 999_999))


def place(slot: str, *, kind: str = "OCCUPIED", **values) -> Container:
    container = create_container(container_number(next(_serials)), **values)
    extra = {"seq": 1, "holder_order_id": 1} if kind == "RESERVED" else {}
    create_claim(container, slot, kind, **extra)
    return container


@pytest.fixture(autouse=True)
def _blocks() -> None:
    create_default_blocks()


def test_empty_yard():
    assert services.occupancy_by_block() == Occupancy(blocks={}, bays={})


def test_counts_occupied_by_block_and_bay_not_reserved():
    place("F1-12-1-1")
    place("F1-12-2-1")
    place("F1-30-1-1")
    place("H7-3-1-1")
    place("H7-4-1-1", kind="RESERVED")

    assert services.occupancy_by_block() == Occupancy(
        blocks={"F1": 3, "H7": 1},
        bays={"F1": {12: 2, 30: 1}, "H7": {3: 1}},
    )


def test_counts_only_the_given_containers():
    first = place("F2-5-1-1")
    place("F2-5-2-1")
    second = place("F3-9-1-1")

    ids = Container.objects.filter(pk__in=[first.pk, second.pk]).values("pk")

    assert services.occupancy_by_block(ids) == Occupancy(
        blocks={"F2": 1, "F3": 1},
        bays={"F2": {5: 1}, "F3": {9: 1}},
    )
    assert services.occupancy_by_block(Container.objects.none().values("pk")) == (
        Occupancy(blocks={}, bays={})
    )


def test_query_count_is_fixed(django_assert_num_queries):
    for bay in range(1, 39):
        place(f"F5-{bay}-1-1")
        place(f"H2-{bay}-1-1")

    with django_assert_num_queries(COUNT_QUERIES):
        occupancy = services.occupancy_by_block()

    assert occupancy.blocks == {"F5": 38, "H2": 38}
