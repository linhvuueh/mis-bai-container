"""`containers.services.panel_facts` (story 2.8): dữ kiện, điều kiện xếp/giao và Alert
đang mở của nhiều lượt cho panel ô của mặt cắt bay. Chỉ đọc; hai câu SQL dù bao nhiêu
lượt; kết luận đúng như `rules.eligibility.evaluate()` (`container_eligibility`).
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from mis.catalog.rules.layout import BlockDirection
from mis.catalog.tests.factories import create_vessel_visit
from mis.containers import services
from mis.containers.rules.eligibility import NOT_CLEARED
from mis.containers.rules.eligibility import HoldCode
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.visit import AlertKind
from mis.containers.rules.visit import CustomsStatus
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.containers.tests.test_services import MAX_VGM
from mis.containers.tests.test_services import build_matrix

pytestmark = pytest.mark.django_db

# Một câu cho Container (kèm chuyến qua JOIN), một câu cho mọi Alert OPEN.
PANEL_QUERIES = 2


@pytest.fixture(autouse=True)
def _max_vgm(settings):
    settings.MIS_MAX_VGM_KG = MAX_VGM


def test_fields_of_one_visit():
    visit = create_vessel_visit("MSC ANNA", "245N")
    reefer = create_container(
        container_number(75954),
        kind="RF",
        set_temperature_c=Decimal("-18.5"),
        vgm_kg=24_000,
        pod="SGSIN",
        vessel_visit=visit,
        customs_status="CLEARED",
        seal_no="SEAL123",
    )

    facts = services.panel_facts([reefer.pk])[reefer.pk]

    assert facts == services.PanelFacts(
        id=reefer.pk,
        number="TCXU0759543",
        number_display="TCXU 075954 3",
        serial="075954",
        kind=CargoKind.RF,
        direction=BlockDirection.EXPORT,
        vessel_visit=services.VesselVisitOption(id=visit.pk, label="MSC ANNA / 245N"),
        pod="SGSIN",
        vgm_kg=24_000,
        imdg_class=None,
        set_temperature_c=Decimal("-18.5"),
        customs_status=CustomsStatus.CLEARED,
        load_eligible=True,
        deliver_eligible=True,
        held=False,
        held_reasons=(),
        open_alerts=(),
    )
    # Không có số seal (panel không cần).
    assert not hasattr(facts, "seal_no")


def test_blank_columns_are_none_and_dg_has_its_class():
    dg = create_container(container_number(1), kind="DG", imdg_class="2.1")

    facts = services.panel_facts([dg.pk])[dg.pk]

    assert facts.vessel_visit is None
    assert facts.pod is None
    assert facts.vgm_kg is None
    assert facts.imdg_class == "2.1"
    assert facts.set_temperature_c is None


def test_held_export_not_cleared_and_open_alerts_in_opening_order():
    box = create_container(container_number(2), vgm_kg=20_000)
    seal = create_alert(box, "SEAL_MISMATCH", detail="Seal lệch.")
    vgm = create_alert(box, "VGM_EXCEEDED", detail="VGM vượt.")
    create_alert(box, "CONTAINER_MISMATCH", detail="Đã gỡ.", status="RESOLVED")

    facts = services.panel_facts([box.pk])[box.pk]

    assert facts.held is True
    assert facts.load_eligible is False
    assert facts.deliver_eligible is False
    assert facts.held_reasons[0].code == HoldCode.NOT_CLEARED
    assert facts.held_reasons[0].message == NOT_CLEARED
    assert facts.open_alerts == (
        services.OpenAlert(
            id=seal.pk,
            kind=AlertKind.SEAL_MISMATCH,
            detail="Seal lệch.",
        ),
        services.OpenAlert(id=vgm.pk, kind=AlertKind.VGM_EXCEEDED, detail="VGM vượt."),
    )


def test_matches_container_eligibility_on_the_matrix():
    containers = build_matrix()

    facts = services.panel_facts(container.pk for container in containers)

    assert set(facts) == {container.pk for container in containers}
    for container in containers:
        expected = services.container_eligibility(container)
        got = facts[container.pk]
        assert (
            got.load_eligible,
            got.deliver_eligible,
            got.held,
            got.held_reasons,
        ) == (
            expected.load_ok,
            expected.deliver_ok,
            expected.held,
            expected.held_reasons,
        ), container


def test_unknown_ids_are_skipped_and_no_ids_is_no_query(django_assert_num_queries):
    box = create_container(container_number(3))

    with django_assert_num_queries(0):
        assert services.panel_facts([]) == {}
    assert set(services.panel_facts([box.pk, 999_999, box.pk])) == {box.pk}


def test_query_count_does_not_depend_on_the_number_of_visits(
    django_assert_num_queries,
):
    visit = create_vessel_visit()
    boxes = [
        create_container(container_number(100 + n), vessel_visit=visit)
        for n in range(30)
    ]
    for box in boxes:
        create_alert(box, "SEAL_MISMATCH")

    with django_assert_num_queries(PANEL_QUERIES):
        facts = services.panel_facts(box.pk for box in boxes)

    assert len(facts) == len(boxes)
    assert all(fact.vessel_visit is not None for fact in facts.values())
