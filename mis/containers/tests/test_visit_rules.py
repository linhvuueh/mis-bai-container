"""Luật lượt container (`containers/rules/visit.py`, story 2.5): dữ kiện lượt, bảng
tương thích khi dùng lại lượt, so thuộc tính, bảng chuyển `stage`."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from mis.catalog.rules.layout import BlockDirection
from mis.containers.rules import iso6346
from mis.containers.rules import visit as rules
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.visit import ExitVia
from mis.containers.rules.visit import Stage
from mis.containers.rules.visit import VisitAttributes
from mis.containers.rules.visit import VisitPurpose

EXPORT = BlockDirection.EXPORT
IMPORT = BlockDirection.IMPORT
EMPTY = BlockDirection.EMPTY


def raw(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "number": "TCXU0759543",
        "direction": "EXPORT",
        "kind": "GP",
    }
    values.update(overrides)
    return values


def errors_of(**overrides: Any) -> dict[str, list[str]]:
    data, errors = rules.check_visit_data(raw(**overrides))
    assert data is None
    return errors


# ---------------------------------------------------------------------------
# Dữ kiện lượt.
# ---------------------------------------------------------------------------


def test_minimal_data_is_valid_and_cleaned():
    data, errors = rules.check_visit_data(raw(number=" tcxu 075954 3 "))

    assert errors == {}
    assert data == rules.VisitData(
        number="TCXU0759543",
        direction=EXPORT,
        kind=CargoKind.GP,
    )


def test_full_data_is_cleaned():
    data, errors = rules.check_visit_data(
        raw(
            kind="RF",
            vgm_kg="24000",
            set_temperature_c="-18.5",
            seal_no="  ab-123 ",
            vessel_visit_id=12,
            pod=" sgsin ",
            line="  MSC  ",
        ),
    )

    assert errors == {}
    assert data is not None
    assert data.vgm_kg == 24000  # noqa: PLR2004
    assert data.set_temperature_c == Decimal("-18.5")
    assert (data.seal_no, data.pod, data.line) == ("AB-123", "SGSIN", "MSC")
    assert data.vessel_visit_id == 12  # noqa: PLR2004


def test_blank_optional_fields_are_none():
    data, errors = rules.check_visit_data(
        raw(vgm_kg="", seal_no="  ", pod=None, line="", vessel_visit_id=None),
    )

    assert errors == {}
    assert data == rules.VisitData(
        number="TCXU0759543",
        direction=EXPORT,
        kind=CargoKind.GP,
    )


@pytest.mark.parametrize(
    ("number", "message"),
    [
        ("TCXU0759544", iso6346.CHECK_DIGIT_WRONG),
        ("TCXU07595", iso6346.NUMBER_INVALID),
        ("", rules.REQUIRED),
        (None, rules.REQUIRED),
        (759543, iso6346.NUMBER_INVALID),
    ],
)
def test_number_errors(number, message):
    assert errors_of(number=number) == {"number": [message]}


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("direction", None, rules.REQUIRED),
        ("direction", "export", rules.NOT_IN_LIST),
        ("direction", "SIDEWAYS", rules.NOT_IN_LIST),
        ("kind", "", rules.REQUIRED),
        ("kind", "OOG", rules.NOT_IN_LIST),
    ],
)
def test_enum_errors(field, value, message):
    assert errors_of(**{field: value}) == {field: [message]}


@pytest.mark.parametrize("imdg", [None, "", "  "])
def test_dg_without_imdg_class_is_rejected(imdg):
    assert errors_of(kind="DG", imdg_class=imdg) == {
        "imdg_class": [rules.IMDG_REQUIRED],
    }


@pytest.mark.parametrize("imdg", ["3.0", "2", "1.7", "10", "2,1", "III", 3.0])
def test_imdg_class_must_be_in_standard_form(imdg):
    assert errors_of(kind="DG", imdg_class=imdg) == {"imdg_class": [rules.IMDG_INVALID]}


@pytest.mark.parametrize(
    ("imdg", "expected"),
    [("3", "3"), (" 2.1 ", "2.1"), (8, "8"), ("6.2", "6.2"), ("1.6", "1.6")],
)
def test_standard_imdg_classes_are_accepted(imdg, expected):
    data, errors = rules.check_visit_data(raw(kind="DG", imdg_class=imdg))

    assert errors == {}
    assert data is not None
    assert data.imdg_class == expected


def test_imdg_classes_are_the_standard_list():
    assert len(rules.IMDG_CLASSES) == 20  # noqa: PLR2004
    assert {"1.1", "1.6", "2.3", "3", "4.3", "5.2", "6.2", "7", "8", "9"} <= set(
        rules.IMDG_CLASSES,
    )


@pytest.mark.parametrize("kind", ["GP", "RF"])
def test_imdg_class_only_for_dg(kind):
    assert errors_of(kind=kind, imdg_class="3") == {"imdg_class": [rules.IMDG_NOT_DG]}


def test_empty_container_cannot_be_dg():
    assert errors_of(direction="EMPTY", kind="DG", imdg_class="3") == {
        "kind": ["Container rỗng không khai loại DG."],
    }


def test_empty_reefer_is_valid():
    data, errors = rules.check_visit_data(raw(direction="EMPTY", kind="RF"))

    assert errors == {}
    assert data is not None
    assert (data.direction, data.kind) == (EMPTY, CargoKind.RF)


@pytest.mark.parametrize("vgm", [0, -1, 100_000, "24.000", "abc", True, 2.5, "١٢"])
def test_vgm_errors(vgm):
    assert errors_of(vgm_kg=vgm) == {"vgm_kg": [rules.VGM_INVALID]}


@pytest.mark.parametrize(
    ("vgm", "expected"),
    [(1, 1), (99_999, 99_999), (31_000, 31_000), (24000.0, 24000), (" 500 ", 500)],
)
def test_vgm_accepted_even_above_the_max(vgm, expected):
    data, errors = rules.check_visit_data(raw(vgm_kg=vgm))

    assert errors == {}
    assert data is not None
    assert data.vgm_kg == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("-40", Decimal("-40.0")),
        (30, Decimal("30.0")),
        (-18.5, Decimal("-18.5")),
        (Decimal("4.0"), Decimal("4.0")),
        # Số 0 thừa ở cuối: giá trị vẫn chỉ có một chữ số thập phân.
        ("-18.50", Decimal("-18.5")),
        (Decimal("4.00"), Decimal("4.0")),
        ("30.000", Decimal("30.0")),
        # Dấu phẩy thập phân kiểu Việt Nam.
        ("-18,5", Decimal("-18.5")),
        (" -40,0 ", Decimal("-40.0")),
    ],
)
def test_reefer_temperature_accepted(value, expected):
    data, errors = rules.check_visit_data(raw(kind="RF", set_temperature_c=value))

    assert errors == {}
    assert data is not None
    assert data.set_temperature_c == expected


@pytest.mark.parametrize(
    "value",
    ["-40.1", "30.1", "-18.55", "-18,55", "-18.550", "1,000.5", "abc", "NaN", True],
)
def test_reefer_temperature_errors(value):
    assert errors_of(kind="RF", set_temperature_c=value) == {
        "set_temperature_c": [rules.TEMPERATURE_INVALID],
    }


@pytest.mark.parametrize("kind", ["GP", "DG"])
def test_temperature_only_for_reefer(kind):
    extra = {"imdg_class": "3"} if kind == "DG" else {}
    assert errors_of(kind=kind, set_temperature_c="-18", **extra) == {
        "set_temperature_c": [rules.TEMPERATURE_NOT_REEFER],
    }


@pytest.mark.parametrize("seal", ["A B", "SEAL#1", "x" * 21, "Á1", 123])
def test_seal_errors(seal):
    assert errors_of(seal_no=seal) == {"seal_no": [rules.SEAL_NO_INVALID]}


@pytest.mark.parametrize("pod", ["SGSI", "SGSIN1", "S1SIN", "SGSI1", "SG-IN"])
def test_pod_errors(pod):
    assert errors_of(pod=pod) == {"pod": [rules.POD_INVALID]}


@pytest.mark.parametrize("pod", ["SGSIN", "VNSGN", "CNSH2", "vnhph"])
def test_pod_accepted(pod):
    data, errors = rules.check_visit_data(raw(pod=pod))

    assert errors == {}
    assert data is not None
    assert data.pod == pod.upper()


def test_line_errors():
    assert errors_of(line="x" * 61) == {"line": [rules.LINE_TOO_LONG]}
    assert errors_of(line="MS\tC") == {"line": [rules.INVALID_CHARACTER]}


@pytest.mark.parametrize("visit", ["abc", "1.0", "-3", 1.5, 0, 2**63, True, "١٢"])
def test_vessel_visit_id_must_be_a_positive_integer(visit):
    assert errors_of(vessel_visit_id=visit) == {
        "vessel_visit_id": [rules.VESSEL_VISIT_INVALID],
    }


@pytest.mark.parametrize(
    ("visit", "expected"),
    [(12, 12), ("12", 12), (" 12 ", 12), (12.0, 12)],
)
def test_vessel_visit_id_accepts_the_same_forms_as_vgm(visit, expected):
    """Cùng dạng với `vgm_kg`: số nguyên, số thực nguyên, chuỗi chữ số (ô bảng tính)."""
    data, errors = rules.check_visit_data(raw(vessel_visit_id=visit))

    assert errors == {}
    assert data is not None
    assert data.vessel_visit_id == expected


def test_errors_of_several_fields_are_reported_together():
    errors = errors_of(number="X", direction="?", vgm_kg=0, pod="?")

    assert list(errors) == ["number", "direction", "vgm_kg", "pod"]


def test_unknown_key_is_a_programming_error():
    with pytest.raises(ValueError, match="vessel_visit"):
        rules.check_visit_data(raw(vessel_visit=1))


# ---------------------------------------------------------------------------
# Bảng tương thích.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("purpose", "stage", "expected"),
    [
        (VisitPurpose.ARRIVAL, Stage.EXPECTED, True),
        (VisitPurpose.ARRIVAL, Stage.IN_YARD, False),
        (VisitPurpose.ARRIVAL, Stage.ON_TRUCK, False),
        (VisitPurpose.VESSEL_LOAD, Stage.EXPECTED, True),
        (VisitPurpose.VESSEL_LOAD, Stage.IN_YARD, True),
        (VisitPurpose.VESSEL_LOAD, Stage.ON_TRUCK, False),
    ],
)
def test_compatibility_by_purpose_and_stage(purpose, stage, expected):
    assert rules.visit_compatibility(purpose, stage, EXPORT, EXPORT) is expected


@pytest.mark.parametrize("purpose", list(VisitPurpose))
@pytest.mark.parametrize("stage", [Stage.EXPECTED, Stage.IN_YARD])
def test_another_direction_is_never_compatible(purpose, stage):
    assert rules.visit_compatibility(purpose, stage, EXPORT, IMPORT) is False


def test_conflict_message_names_the_open_visit():
    message = rules.visit_conflict_message("TCXU0759543", Stage.IN_YARD, IMPORT)

    assert "TCXU 075954 3" in message
    assert "hàng nhập" in message
    assert "Trong bãi" in message


# ---------------------------------------------------------------------------
# So thuộc tính khi dùng lại lượt.
# ---------------------------------------------------------------------------


def test_blank_fields_are_filled_and_different_values_kept():
    current = VisitAttributes(kind=CargoKind.GP, seal_no="A1")
    new = VisitAttributes(kind=CargoKind.GP, vgm_kg=20_000, seal_no="B2")

    merged, mismatches = rules.merge_attributes(current, new)

    assert merged == VisitAttributes(kind=CargoKind.GP, vgm_kg=20_000, seal_no="A1")
    assert mismatches == {"seal_no": ("A1", "B2")}


def test_new_blank_values_keep_the_old_ones_without_mismatch():
    current = VisitAttributes(kind=CargoKind.GP, vgm_kg=20_000, line="MSC")

    merged, mismatches = rules.merge_attributes(
        current,
        VisitAttributes(kind=CargoKind.GP),
    )

    assert merged == current
    assert mismatches == {}


def test_same_values_are_not_a_mismatch():
    current = VisitAttributes(
        kind=CargoKind.RF,
        set_temperature_c=Decimal("-18.0"),
        vessel_visit=3,
    )

    merged, mismatches = rules.merge_attributes(
        current,
        VisitAttributes(
            kind=CargoKind.RF,
            set_temperature_c=Decimal("-18"),
            vessel_visit=3,
        ),
    )

    assert merged == current
    assert mismatches == {}


def test_another_kind_keeps_the_old_kind_and_does_not_fill_unfit_fields():
    """Lượt cũ GP, nguồn mới DG lớp 3: giữ GP; lớp IMDG không điền được vào lượt GP nên
    cũng là lệch."""
    current = VisitAttributes(kind=CargoKind.GP)

    merged, mismatches = rules.merge_attributes(
        current,
        VisitAttributes(kind=CargoKind.DG, imdg_class="3", vgm_kg=10_000),
    )

    assert merged == VisitAttributes(kind=CargoKind.GP, vgm_kg=10_000)
    assert mismatches == {
        "kind": (CargoKind.GP, CargoKind.DG),
        "imdg_class": (None, "3"),
    }


def test_mismatch_alert_lists_old_and_new_values():
    detail, data = rules.mismatch_alert(
        {
            "seal_no": ("A1", "B2"),
            "kind": (CargoKind.GP, CargoKind.RF),
            "set_temperature_c": (None, Decimal("-18.0")),
        },
    )

    assert detail == (
        "Dữ kiện mới khác lượt đang mở ở: loại hàng, nhiệt độ cài đặt, số seal. "
        "Đã giữ giá trị cũ, cần kiểm lại."
    )
    assert data == {
        "fields": {
            "kind": {"old": "GP", "new": "RF"},
            "set_temperature_c": {"old": None, "new": "-18.0"},
            "seal_no": {"old": "A1", "new": "B2"},
        },
    }
    assert list(data["fields"]) == ["kind", "set_temperature_c", "seal_no"]


def test_vgm_alert():
    assert rules.vgm_exceeded(31_000, 30_480)
    assert not rules.vgm_exceeded(30_480, 30_480)
    assert not rules.vgm_exceeded(None, 30_480)
    assert rules.vgm_alert(31_000, 30_480) == (
        "VGM 31.000 kg vượt mức tối đa 30.480 kg.",
        {"vgm_kg": 31_000, "max_vgm_kg": 30_480},
    )


# ---------------------------------------------------------------------------
# Bảng chuyển `stage`.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stage", "new_stage", "exit_via"),
    [
        (Stage.EXPECTED, Stage.IN_YARD, None),
        (Stage.EXPECTED, Stage.VOID, None),
        (Stage.IN_YARD, Stage.ON_TRUCK, None),
        (Stage.IN_YARD, Stage.DEPARTED, ExitVia.VESSEL),
        (Stage.ON_TRUCK, Stage.DEPARTED, ExitVia.GATE),
    ],
)
def test_allowed_transitions(stage, new_stage, exit_via):
    assert rules.check_transition(stage, new_stage, exit_via) is None


ALLOWED = {
    (Stage.EXPECTED, Stage.IN_YARD),
    (Stage.EXPECTED, Stage.VOID),
    (Stage.IN_YARD, Stage.ON_TRUCK),
    (Stage.IN_YARD, Stage.DEPARTED),
    (Stage.ON_TRUCK, Stage.DEPARTED),
}


@pytest.mark.parametrize(
    ("stage", "new_stage"),
    [(a, b) for a in Stage for b in Stage if (a, b) not in ALLOWED],
)
@pytest.mark.parametrize("exit_via", [None, ExitVia.VESSEL, ExitVia.GATE])
def test_every_other_transition_is_rejected(stage, new_stage, exit_via):
    assert rules.check_transition(stage, new_stage, exit_via) is not None


@pytest.mark.parametrize(
    ("stage", "exit_via"),
    [
        (Stage.IN_YARD, None),
        (Stage.IN_YARD, ExitVia.GATE),
        (Stage.ON_TRUCK, None),
        (Stage.ON_TRUCK, ExitVia.VESSEL),
    ],
)
def test_departure_needs_the_right_exit(stage, exit_via):
    assert rules.check_transition(stage, Stage.DEPARTED, exit_via) is not None


@pytest.mark.parametrize("exit_via", list(ExitVia))
def test_exit_only_when_departing(exit_via):
    assert rules.check_transition(Stage.EXPECTED, Stage.IN_YARD, exit_via) is not None


def test_transition_message_is_vietnamese():
    assert rules.check_transition(Stage.EXPECTED, Stage.ON_TRUCK, None) == (
        "Không chuyển được container từ Dự kiến sang Trên xe."
    )
