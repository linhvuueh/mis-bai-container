"""Điều kiện xếp, giao và bị giữ (`containers/rules/eligibility.py`, story 2.5)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from mis.catalog.rules.layout import BlockDirection
from mis.containers.rules.eligibility import EligibilityFacts
from mis.containers.rules.eligibility import HoldCode
from mis.containers.rules.eligibility import evaluate
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.visit import AlertKind
from mis.containers.rules.visit import CustomsStatus

MAX_VGM = 30_480

# Hàng xuất đủ mọi điều kiện.
READY = EligibilityFacts(
    customs_status=CustomsStatus.CLEARED,
    direction=BlockDirection.EXPORT,
    kind=CargoKind.GP,
    vgm_kg=24_000,
    imdg_class=None,
    open_alert_kinds=frozenset(),
)


def facts(**changes) -> EligibilityFacts:
    return replace(READY, **changes)


def codes(reasons) -> list[HoldCode]:
    return [reason.code for reason in reasons]


def messages(reasons) -> list[str]:
    return [reason.message for reason in reasons]


def test_ready_container_is_eligible_and_not_held():
    result = evaluate(READY, max_vgm_kg=MAX_VGM)

    assert (result.load_ok, result.deliver_ok, result.held) == (True, True, False)
    assert result.load_reasons == result.deliver_reasons == result.held_reasons == ()


def test_not_cleared_blocks_load_and_delivery():
    result = evaluate(
        facts(customs_status=CustomsStatus.NOT_CLEARED),
        max_vgm_kg=MAX_VGM,
    )

    assert not result.load_ok
    assert not result.deliver_ok
    assert result.held
    assert messages(result.held_reasons) == [
        "Chưa đủ điều kiện qua khu vực giám sát.",
    ]
    assert codes(result.deliver_reasons) == [HoldCode.NOT_CLEARED]


def test_missing_vgm_blocks_load_only():
    result = evaluate(facts(vgm_kg=None), max_vgm_kg=MAX_VGM)

    assert not result.load_ok
    assert messages(result.load_reasons) == ["Chưa có VGM."]
    assert result.deliver_ok


@pytest.mark.parametrize(("vgm", "ok"), [(MAX_VGM, True), (MAX_VGM + 1, False)])
def test_vgm_above_the_max_blocks_load(vgm, ok):
    result = evaluate(facts(vgm_kg=vgm), max_vgm_kg=MAX_VGM)

    assert result.load_ok is ok
    if not ok:
        assert messages(result.load_reasons) == ["VGM vượt mức tối đa 30.480 kg."]


def test_open_seal_mismatch_blocks_load_and_delivery():
    result = evaluate(
        facts(open_alert_kinds=frozenset({AlertKind.SEAL_MISMATCH})),
        max_vgm_kg=MAX_VGM,
    )

    assert not result.load_ok
    assert not result.deliver_ok
    assert messages(result.load_reasons) == ["Container còn cảnh báo mở: Sai seal."]
    assert result.load_reasons[0].alert_kind == AlertKind.SEAL_MISMATCH
    assert messages(result.deliver_reasons) == [
        "Container còn cảnh báo mở: Sai seal.",
    ]


@pytest.mark.parametrize(
    "kind",
    [kind for kind in AlertKind if kind != AlertKind.SEAL_MISMATCH],
)
def test_other_open_alerts_block_delivery_but_not_load(kind):
    result = evaluate(facts(open_alert_kinds=frozenset({kind})), max_vgm_kg=MAX_VGM)

    assert result.load_ok
    assert not result.deliver_ok
    assert codes(result.deliver_reasons) == [HoldCode.OPEN_ALERT]
    assert result.deliver_reasons[0].alert_kind == kind


def test_dg_without_imdg_class_blocks_load():
    result = evaluate(facts(kind=CargoKind.DG, imdg_class=None), max_vgm_kg=MAX_VGM)

    assert codes(result.load_reasons) == [HoldCode.IMDG_MISSING]
    assert evaluate(
        facts(kind=CargoKind.DG, imdg_class="3"),
        max_vgm_kg=MAX_VGM,
    ).load_ok


def test_reasons_are_listed_in_order():
    result = evaluate(
        facts(
            customs_status=CustomsStatus.NOT_CLEARED,
            vgm_kg=None,
            kind=CargoKind.DG,
            imdg_class=None,
            open_alert_kinds=frozenset(
                {AlertKind.SEAL_MISMATCH, AlertKind.ATTRIBUTE_MISMATCH},
            ),
        ),
        max_vgm_kg=MAX_VGM,
    )

    assert codes(result.load_reasons) == [
        HoldCode.NOT_CLEARED,
        HoldCode.VGM_MISSING,
        HoldCode.OPEN_ALERT,
        HoldCode.IMDG_MISSING,
    ]
    assert [reason.alert_kind for reason in result.deliver_reasons] == [
        None,
        AlertKind.ATTRIBUTE_MISMATCH,
        AlertKind.SEAL_MISMATCH,
    ]


def test_export_is_held_by_load_conditions():
    """CLEARED, chưa có VGM, không Alert: hàng xuất bị giữ "Chưa có VGM."."""
    result = evaluate(facts(vgm_kg=None), max_vgm_kg=MAX_VGM)

    assert result.held
    assert messages(result.held_reasons) == ["Chưa có VGM."]


@pytest.mark.parametrize("direction", [BlockDirection.IMPORT, BlockDirection.EMPTY])
def test_import_and_empty_are_held_by_delivery_conditions(direction):
    """CLEARED, chưa có VGM, không Alert: hàng nhập/rỗng không bị giữ (đủ điều kiện
    giao); có Alert mở thì bị giữ với lý do của điều kiện giao."""
    free = evaluate(facts(direction=direction, vgm_kg=None), max_vgm_kg=MAX_VGM)
    blocked = evaluate(
        facts(
            direction=direction,
            open_alert_kinds=frozenset({AlertKind.VGM_EXCEEDED}),
        ),
        max_vgm_kg=MAX_VGM,
    )

    assert not free.load_ok
    assert free.deliver_ok
    assert not free.held
    assert blocked.held
    assert messages(blocked.held_reasons) == [
        "Container còn cảnh báo mở: VGM vượt mức.",
    ]


@pytest.mark.parametrize(
    ("field", "label"),
    [("kind", "loại hàng"), ("imdg_class", "lớp IMDG"), ("vgm_kg", "VGM")],
)
def test_open_mismatch_on_a_safety_field_blocks_load(field, label):
    """Alert ATTRIBUTE_MISMATCH đang mở ghi lệch ở loại hàng, lớp IMDG hoặc VGM: không
    đủ điều kiện xếp (hàng xuất bị giữ), lý do nêu tên trường."""
    result = evaluate(
        facts(
            open_alert_kinds=frozenset({AlertKind.ATTRIBUTE_MISMATCH}),
            mismatched_safety_fields=frozenset({field}),
        ),
        max_vgm_kg=MAX_VGM,
    )

    assert not result.load_ok
    assert codes(result.load_reasons) == [HoldCode.ATTRIBUTE_MISMATCH]
    assert messages(result.load_reasons) == [f"Thông tin khai lệch: {label}."]
    assert result.load_reasons[0].alert_kind == AlertKind.ATTRIBUTE_MISMATCH
    assert result.held


def test_mismatch_on_several_safety_fields_is_one_reason_in_field_order():
    result = evaluate(
        facts(
            open_alert_kinds=frozenset({AlertKind.ATTRIBUTE_MISMATCH}),
            mismatched_safety_fields=frozenset({"vgm_kg", "kind"}),
        ),
        max_vgm_kg=MAX_VGM,
    )

    assert messages(result.load_reasons) == ["Thông tin khai lệch: loại hàng, VGM."]


def test_mismatch_on_another_field_only_warns():
    """Lệch ở trường khác (vd. số seal): không ghi vào `mismatched_safety_fields`, vẫn
    đủ điều kiện xếp; Alert đang mở vẫn chặn giao."""
    result = evaluate(
        facts(open_alert_kinds=frozenset({AlertKind.ATTRIBUTE_MISMATCH})),
        max_vgm_kg=MAX_VGM,
    )

    assert result.load_ok
    assert not result.deliver_ok
    assert not result.held
