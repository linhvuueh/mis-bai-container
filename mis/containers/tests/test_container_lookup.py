"""`containers.services.list_visits` và `visits_of_number` (story 2.9): trang lượt đã
lọc, sắp, đếm trong CSDL (có "bị giữ" bằng SQL, cùng kết luận với `evaluate`), và mọi
lượt của một số container. Chỉ đọc; số câu SQL cố định.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import connection
from django.utils import timezone

from mis.catalog.tests.factories import create_vessel_visit
from mis.containers import services
from mis.containers.models import NUMBER_INDEX
from mis.containers.models import Container
from mis.containers.rules.eligibility import HoldCode
from mis.containers.rules.visit import ExitVia
from mis.containers.rules.visit import Stage
from mis.containers.rules.visit import VisitOrdering
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.containers.tests.test_services import MAX_VGM
from mis.containers.tests.test_services import build_matrix

pytestmark = pytest.mark.django_db

NUMBER = container_number(75954)
# Đếm và trang; chi tiết: lượt và Alert mở.
LIST_QUERIES = 2
DETAIL_QUERIES = 2


@pytest.fixture(autouse=True)
def _max_vgm(settings):
    settings.MIS_MAX_VGM_KG = MAX_VGM


def page_ids(**filters) -> list[int]:
    return [row.id for row in services.list_visits(limit=1000, **filters).items]


def test_every_ordering_has_an_order_by():
    assert set(services.VISIT_ORDER_BY) == set(VisitOrdering)
    assert all(order[-1] in {"id", "-id"} for order in services.VISIT_ORDER_BY.values())


def test_number_index_covers_every_visit():
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(
            cursor,
            Container._meta.db_table,  # noqa: SLF001
        )
    index = constraints[NUMBER_INDEX]
    assert index["columns"] == ["number"]
    assert index["index"] is True
    # Django báo index btree mặc định bằng hậu tố "idx" (`Index.suffix`).
    assert index["type"] == "idx"
    assert not index["unique"]


def test_held_and_eligibility_match_evaluate_on_the_matrix(django_assert_num_queries):
    containers = build_matrix()
    expected = {
        container.pk: services.container_eligibility(container)
        for container in containers
    }

    with django_assert_num_queries(LIST_QUERIES):
        rows = services.list_visits(limit=1000, stages=[Stage.EXPECTED]).items
    held = set(page_ids(held=True))
    free = set(page_ids(held=False))

    assert len(rows) == len(containers)
    for row in rows:
        eligibility = expected[row.id]
        assert (row.held, row.load_eligible, row.deliver_eligible) == (
            eligibility.held,
            eligibility.load_ok,
            eligibility.deliver_ok,
        )
    assert held == {pk for pk, value in expected.items() if value.held}
    assert free == {pk for pk, value in expected.items() if not value.held}
    assert held
    assert free


def test_open_alert_count_counts_only_open_alerts():
    container = create_container(NUMBER)
    create_alert(container, "SEAL_MISMATCH")
    create_alert(container, "VGM_EXCEEDED")
    create_alert(container, "HC_VIOLATION", status="RESOLVED")
    create_container(container_number(1))

    rows = {row.id: row for row in services.list_visits(limit=10).items}

    assert rows[container.pk].open_alert_count == 2  # noqa: PLR2004
    assert sorted(row.open_alert_count for row in rows.values()) == [0, 2]


def test_out_of_range_visit_ids_match_nothing():
    visit = create_vessel_visit()
    create_container(NUMBER, vessel_visit=visit)

    assert page_ids(vessel_visit_ids=[2**63]) == []
    assert services.list_visits(limit=1, vessel_visit_ids=[2**63]).count == 0
    assert len(page_ids(vessel_visit_ids=[visit.pk, 2**63])) == 1


@pytest.mark.parametrize(("limit", "offset"), [(0, 0), (1, -1)])
def test_bad_paging_is_a_programming_error(limit, offset):
    with pytest.raises(ValueError, match="limit"):
        services.list_visits(limit=limit, offset=offset)


def test_visits_of_number_newest_first_with_reasons(django_assert_num_queries):
    now = timezone.now()
    old = create_container(
        NUMBER,
        stage="DEPARTED",
        exit_via="GATE",
        direction="IMPORT",
        created_at=now - timedelta(days=2),
    )
    new = create_container(NUMBER, stage="IN_YARD", vgm_kg=20_000)
    create_alert(new, "SEAL_MISMATCH", detail="Sai seal.")
    create_container(container_number(1))

    with django_assert_num_queries(DETAIL_QUERIES):
        visits = services.visits_of_number(NUMBER)

    assert [visit.id for visit in visits] == [new.pk, old.pk]
    current, previous = visits
    assert current.stage == Stage.IN_YARD
    assert current.exit_via is None
    assert current.held is True
    assert [reason.code for reason in current.held_reasons] == [
        HoldCode.NOT_CLEARED,
        HoldCode.OPEN_ALERT,
    ]
    assert [alert.detail for alert in current.open_alerts] == ["Sai seal."]
    assert current.held_reasons == services.container_eligibility(new).held_reasons
    assert previous.stage == Stage.DEPARTED
    assert previous.exit_via == ExitVia.GATE
    assert previous.number_display == "TCXU 075954 3"


def test_unknown_number_is_one_query(django_assert_num_queries):
    with django_assert_num_queries(1):
        assert services.visits_of_number(NUMBER) == []
