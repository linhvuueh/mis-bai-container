"""Bộ lọc của tổng quan bãi ở `containers.services` (story 2.7):
`matching_container_ids` (subquery id lượt IN_YARD khớp lọc) và
`in_yard_filter_options` (lựa chọn lọc theo các lượt đang ở bãi).
"""

from __future__ import annotations

import pytest

from mis.catalog.tests.factories import create_vessel_visit
from mis.containers import services
from mis.containers.models import Container
from mis.containers.rules.facts import CargoKind
from mis.containers.services import FilterOptions
from mis.containers.services import VesselVisitOption
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container

pytestmark = pytest.mark.django_db

GP, RF, DG = CargoKind.GP, CargoKind.RF, CargoKind.DG
_serials = iter(range(300_000, 999_999))


def visit(stage: str = "IN_YARD", kind: str = "GP", **values) -> Container:
    if kind == "DG":
        values.setdefault("imdg_class", "3")
    return create_container(
        container_number(next(_serials)),
        stage=stage,
        kind=kind,
        **values,
    )


def matching(vessel_visit_ids=(), pods=(), kinds=()) -> set[int]:
    subquery = services.matching_container_ids(vessel_visit_ids, pods, kinds)
    return set(Container.objects.filter(pk__in=subquery).values_list("pk", flat=True))


def test_only_in_yard_visits_match():
    in_yard = visit()
    visit(stage="EXPECTED")
    visit(stage="ON_TRUCK")

    assert matching() == {in_yard.pk}


def test_or_within_a_filter_and_across_filters():
    anna = create_vessel_visit("MSC ANNA", "245N")
    gp_sin = visit(kind="GP", pod="SGSIN", vessel_visit=anna)
    dg_sin = visit(kind="DG", pod="SGSIN")
    visit(kind="RF", pod="SGSIN")
    gp_hkg = visit(kind="GP", pod="HKHKG")

    assert matching(kinds=[GP, DG]) == {gp_sin.pk, dg_sin.pk, gp_hkg.pk}
    assert matching(kinds=[GP, DG], pods=["SGSIN"]) == {gp_sin.pk, dg_sin.pk}
    assert matching(pods=["SGSIN", "HKHKG"], kinds=[GP]) == {gp_sin.pk, gp_hkg.pk}
    assert matching(vessel_visit_ids=[anna.pk], pods=["SGSIN"]) == {gp_sin.pk}
    assert matching(vessel_visit_ids=[anna.pk + 1000]) == set()


@pytest.mark.parametrize(
    "filters",
    [
        {"vessel_visit_ids": [0]},
        {"vessel_visit_ids": [2**63]},
        {"pods": ["TOOLONG"]},
        {"pods": ["SG\x00IN"]},
    ],
    ids=["id-0", "id-qua-lon", "pod-dai", "pod-nul"],
)
def test_values_that_cannot_be_stored_match_nothing(filters):
    visit(pod="SGSIN")

    assert matching(**filters) == set()


def test_mixed_pods_keep_the_usable_values():
    sin = visit(pod="SGSIN")
    visit(pod="HKHKG")

    assert matching(pods=["SGSIN", "TOOLONG"]) == {sin.pk}
    assert matching(pods=["SG\x00IN", "SGSIN"]) == {sin.pk}


def test_filter_options_follow_visits_in_yard():
    anna = create_vessel_visit("MSC ANNA", "245N")
    ever = create_vessel_visit("EVER GIVEN", "012S")
    gone = create_vessel_visit("ZIM ASIA", "001E")
    visit(vessel_visit=anna, pod="SGSIN")
    visit(vessel_visit=anna, pod="SGSIN")
    visit(vessel_visit=ever, pod="HKHKG")
    visit(pod="")
    visit(stage="EXPECTED", vessel_visit=gone, pod="CNSHA")

    assert services.in_yard_filter_options() == FilterOptions(
        vessel_visits=[
            VesselVisitOption(id=ever.pk, label="EVER GIVEN / 012S"),
            VesselVisitOption(id=anna.pk, label="MSC ANNA / 245N"),
        ],
        pods=["HKHKG", "SGSIN"],
        kinds=[GP, RF, DG],
    )


def test_filter_options_of_an_empty_yard(django_assert_num_queries):
    with django_assert_num_queries(2):
        options = services.in_yard_filter_options()

    assert options == FilterOptions(vessel_visits=[], pods=[], kinds=[GP, RF, DG])
