"""Ràng buộc CSDL của `SlotClaim` (story 2.5): ghi thẳng bằng ORM, không qua service,
để chắc CSDL tự giữ phần không được sai."""

from __future__ import annotations

from typing import Any

import pytest
from django.db import IntegrityError
from django.db import transaction

from mis.catalog.tests.factories import create_default_blocks
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.yard import models
from mis.yard.models import SlotClaim
from mis.yard.rules.hc import ClaimKind
from mis.yard.tests.factories import create_claim

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _blocks(db) -> None:
    create_default_blocks()


def refused(code: str, kind: str = "OCCUPIED", serial: int = 1, **values: Any) -> None:
    box = create_container(container_number(serial))
    with pytest.raises(IntegrityError), transaction.atomic():
        create_claim(box, code, kind, **values)


def test_claim_kinds_match_the_rules():
    assert tuple(ClaimKind) == models.CLAIM_KINDS
    assert models.KIND_OCCUPIED == ClaimKind.OCCUPIED
    assert models.KIND_RESERVED == ClaimKind.RESERVED


def test_one_claim_per_slot():
    create_claim(create_container(container_number(1)), "F1-1-1-1")

    refused("F1-1-1-1", serial=2)
    refused("F1-1-1-1", "RESERVED", serial=3)
    # Cùng bay-row-tier ở block khác là ô khác.
    create_claim(create_container(container_number(4)), "F2-1-1-1")

    assert SlotClaim.objects.count() == 2  # noqa: PLR2004


def test_one_occupied_claim_per_container_but_reservations_may_add_up():
    box = create_container(container_number(1))
    create_claim(box, "F1-1-1-1")

    with pytest.raises(IntegrityError), transaction.atomic():
        create_claim(box, "F1-2-1-1")
    create_claim(box, "F1-3-1-1", "RESERVED", seq=1)
    create_claim(box, "F1-4-1-1", "RESERVED", seq=2)

    assert SlotClaim.objects.filter(container=box).count() == 3  # noqa: PLR2004


@pytest.mark.parametrize(
    "values",
    [{"seq": None}, {"holder_order_id": None}],
)
def test_reserved_needs_seq_and_holder(values):
    refused("F1-1-1-1", "RESERVED", **values)


def test_leaving_order_only_on_occupied():
    refused("F1-1-1-1", "RESERVED", leaving_order_id=5)
    create_claim(create_container(container_number(2)), "F1-2-1-1", leaving_order_id=5)

    assert SlotClaim.objects.get().leaving_order_id == 5  # noqa: PLR2004


@pytest.mark.parametrize("values", [{"tier": 0}, {"bay": 100}, {"row": -1}])
def test_slot_numbers_are_1_to_99(values):
    box = create_container(container_number(1))
    claim = create_claim(box, "F1-1-1-1")
    for name, value in values.items():
        setattr(claim, name, value)

    with pytest.raises(IntegrityError), transaction.atomic():
        claim.save()


def test_unknown_kind_is_refused():
    refused("F1-1-1-1", "PARKED")
