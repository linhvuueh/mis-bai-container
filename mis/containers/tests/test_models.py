"""Bảng Container và Alert (story 2.5): ràng buộc CSDL giữ dữ liệu đúng cả khi ghi
không qua service.

Giá trị chép trong `containers/models.py` (models không import rules, AD-2) phải khớp
luật.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

import pytest
from django.db import IntegrityError
from django.db import transaction
from django.db.models import DecimalField
from django.db.models import ProtectedError

from mis.catalog.rules.layout import BlockDirection
from mis.catalog.tests.factories import create_vessel_visit
from mis.containers import models
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.rules import iso6346
from mis.containers.rules import visit as rules
from mis.containers.rules.facts import CargoKind
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container

pytestmark = pytest.mark.django_db

NUMBER = "TCXU0759543"


def violates(name: str) -> str:
    return re.escape(f'constraint "{name}"')


def test_model_literals_match_the_rules():
    assert tuple(rules.Stage) == models.STAGES
    assert tuple(sorted(rules.CLOSED_STAGES)) == tuple(sorted(models.CLOSED_STAGES))
    assert tuple(rules.ExitVia) == models.EXIT_VIAS
    assert tuple(BlockDirection) == models.DIRECTIONS
    assert tuple(CargoKind) == models.CARGO_KINDS
    assert tuple(rules.CustomsStatus) == models.CUSTOMS_STATUSES
    assert tuple(rules.AlertKind) == models.ALERT_KINDS
    assert tuple(rules.AlertStatus) == models.ALERT_STATUSES
    assert rules.IMDG_CLASSES == models.IMDG_CLASSES
    assert f"^{iso6346.NUMBER_PATTERN.pattern}$" == models.NUMBER_REGEX
    assert iso6346.NUMBER_LENGTH == models.NUMBER_LENGTH
    assert rules.SEAL_NO_MAX_LENGTH == models.SEAL_NO_MAX_LENGTH
    assert rules.POD_LENGTH == models.POD_LENGTH
    assert rules.LINE_MAX_LENGTH == models.LINE_MAX_LENGTH
    assert rules.MIN_TEMPERATURE_C == models.MIN_TEMPERATURE_C
    assert rules.MAX_TEMPERATURE_C == models.MAX_TEMPERATURE_C
    # Hằng số đơn dùng trong CheckConstraint.
    assert rules.Stage.DEPARTED == models.STAGE_DEPARTED
    assert BlockDirection.EMPTY == models.DIRECTION_EMPTY
    assert CargoKind.DG == models.KIND_DG
    assert CargoKind.RF == models.KIND_RF
    # Mặc định của cột và số chữ số thập phân của nhiệt độ.
    assert Container().stage == rules.Stage.EXPECTED
    assert Container().customs_status == rules.CustomsStatus.NOT_CLEARED
    assert Alert().status == rules.AlertStatus.OPEN
    assert Alert._meta.get_field("detail").max_length == rules.ALERT_DETAIL_MAX_LENGTH  # noqa: SLF001
    temperature = Container._meta.get_field("set_temperature_c")  # noqa: SLF001
    assert isinstance(temperature, DecimalField)
    assert temperature.decimal_places == rules.TEMPERATURE_PLACES


def test_a_new_visit_has_defaults_and_database_time():
    container = create_container(NUMBER)
    container.refresh_from_db()

    assert (container.stage, container.customs_status, container.exit_via) == (
        "EXPECTED",
        "NOT_CLEARED",
        "",
    )
    assert container.created_at is not None


def test_open_number_is_unique():
    create_container(NUMBER)

    with (
        pytest.raises(IntegrityError, match=violates(models.OPEN_NUMBER_UNIQUE)),
        transaction.atomic(),
    ):
        create_container(NUMBER, stage="IN_YARD")


@pytest.mark.parametrize(
    "closed",
    [{"stage": "DEPARTED", "exit_via": "GATE"}, {"stage": "VOID"}],
)
def test_closed_visits_free_the_number(closed):
    create_container(NUMBER, **closed)
    create_container(NUMBER, **closed)

    create_container(NUMBER)

    assert Container.objects.filter(number=NUMBER).count() == 3  # noqa: PLR2004


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"number": "tcxu0759543"}, "containers_container_number_valid"),
        ({"number": "TCXU 075954"}, "containers_container_number_valid"),
        ({"number": "TCXA0759543"}, "containers_container_number_valid"),
        ({"stage": "LOST"}, "containers_container_stage_valid"),
        ({"direction": "SIDEWAYS"}, "containers_container_direction_valid"),
        ({"kind": "XX"}, "containers_container_kind_valid"),
        ({"customs_status": "MAYBE"}, "containers_container_customs_status_valid"),
        ({"stage": "DEPARTED"}, "containers_container_exit_via_when_departed"),
        (
            {"stage": "DEPARTED", "exit_via": "AIR"},
            "containers_container_exit_via_when_departed",
        ),
        (
            {"stage": "IN_YARD", "exit_via": "GATE"},
            "containers_container_exit_via_when_departed",
        ),
        ({"kind": "DG"}, "containers_container_imdg_class_only_dg"),
        (
            {"kind": "DG", "imdg_class": "3.0"},
            "containers_container_imdg_class_only_dg",
        ),
        ({"imdg_class": "3"}, "containers_container_imdg_class_only_dg"),
        (
            {"set_temperature_c": Decimal("-18.0")},
            "containers_container_temperature_only_rf",
        ),
        (
            {"kind": "RF", "set_temperature_c": Decimal("-40.1")},
            "containers_container_temperature_only_rf",
        ),
        (
            {"direction": "EMPTY", "kind": "DG", "imdg_class": "3"},
            "containers_container_empty_not_dg",
        ),
        ({"vgm_kg": 0}, "containers_container_vgm_positive"),
    ],
)
def test_database_rejects_an_invalid_visit(overrides, constraint):
    values: dict[str, Any] = {"number": NUMBER, **overrides}

    with (
        pytest.raises(IntegrityError, match=violates(constraint)),
        transaction.atomic(),
    ):
        create_container(**values)

    assert not Container.objects.exists()


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "DG", "imdg_class": "2.1"},
        {"kind": "RF", "set_temperature_c": Decimal("-40.0")},
        {"kind": "RF", "direction": "EMPTY"},
        {"stage": "DEPARTED", "exit_via": "VESSEL"},
        {"vgm_kg": 99_999, "seal_no": "AB-1", "pod": "SGSIN", "line": "MSC"},
    ],
)
def test_valid_visits_are_saved(overrides):
    create_container(NUMBER, **overrides)

    assert Container.objects.count() == 1


def test_vessel_visit_with_containers_cannot_be_deleted():
    visit = create_vessel_visit()
    create_container(NUMBER, vessel_visit=visit)

    with pytest.raises(ProtectedError):
        visit.delete()


def test_export_container_reads_the_cutoff_of_its_vessel_visit():
    visit = create_vessel_visit()
    create_container(NUMBER, vessel_visit=visit)

    container = Container.objects.select_related("vessel_visit").get(number=NUMBER)
    assert container.vessel_visit is not None
    assert container.vessel_visit.cutoff == visit.cutoff


def test_alert_defaults_and_cascade():
    container = create_container(NUMBER)
    alert = create_alert(container)
    alert.refresh_from_db()

    assert alert.status == "OPEN"
    assert alert.opened_at is not None
    assert alert.resolved_at is None

    container.delete()
    assert not Alert.objects.exists()


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"kind": "OTHER"}, "containers_alert_kind_valid"),
        ({"status": "CLOSED"}, "containers_alert_status_valid"),
    ],
)
def test_database_rejects_an_invalid_alert(overrides, constraint):
    container = create_container(NUMBER)

    with (
        pytest.raises(IntegrityError, match=violates(constraint)),
        transaction.atomic(),
    ):
        create_alert(container, **overrides)
