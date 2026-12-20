"""`yard.services.occupied_slots` (story 2.9): ô của claim OCCUPIED hiện tại theo id
lượt, cho tra cứu container. Chỉ đọc; số câu SQL cố định (claim, mã block).
"""

from __future__ import annotations

import pytest

from mis.catalog.tests.factories import create_default_blocks
from mis.common.rules.slot import Slot
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.yard import services
from mis.yard.tests.factories import create_claim

pytestmark = pytest.mark.django_db

_serials = iter(range(400_000, 999_999))


def visit(**values):
    return create_container(container_number(next(_serials)), **values)


@pytest.fixture(autouse=True)
def _blocks():
    create_default_blocks()


def test_no_ids_is_no_query(django_assert_num_queries):
    with django_assert_num_queries(0):
        assert services.occupied_slots([]) == {}


def test_no_claim_is_one_query(django_assert_num_queries):
    container = visit()

    with django_assert_num_queries(1):
        assert services.occupied_slots([container.pk]) == {}


def test_only_occupied_claims_of_the_asked_visits(django_assert_num_queries):
    first = visit(stage="IN_YARD")
    create_claim(first, "F5-31-2-1")
    second = visit(stage="IN_YARD")
    create_claim(second, "H12-38-6-4")
    # Lượt có claim RESERVED và lượt không hỏi tới: không có khóa.
    reserved = visit()
    create_claim(reserved, "F5-31-3-1", "RESERVED")
    other = visit(stage="IN_YARD")
    create_claim(other, "F6-1-1-1")
    # Lượt nằm ở một ô và giữ chỗ ở ô khác: chỉ ô OCCUPIED.
    create_claim(first, "F5-20-1-1", "RESERVED")

    with django_assert_num_queries(2):
        slots = services.occupied_slots([first.pk, second.pk, reserved.pk, first.pk])

    assert slots == {
        first.pk: Slot.parse("F5-31-2-1"),
        second.pk: Slot.parse("H12-38-6-4"),
    }
