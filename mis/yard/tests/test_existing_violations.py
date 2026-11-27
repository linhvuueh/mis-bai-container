"""`yard.rules.hc.existing_violations` (story 2.6): kiểm toàn bãi, mọi claim đang có.

Python thuần, không CSDL. Bố cục mặc định thật: F1 xuất; F10 xuất + DG; H11 xuất +
Reefer (150 ổ). Bãi dự kiến không chứa được hai claim một ô, nên HC-1 không bao giờ
xuất hiện ở đây.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from mis.common.rules.slot import Slot
from mis.yard.rules import hc
from mis.yard.rules.hc import HcCode
from mis.yard.tests.test_hc import IMPORT
from mis.yard.tests.test_hc import LAYOUTS
from mis.yard.tests.test_hc import MAX_VGM_KG
from mis.yard.tests.test_hc import dg
from mis.yard.tests.test_hc import gp
from mis.yard.tests.test_hc import occupied
from mis.yard.tests.test_hc import reefer
from mis.yard.tests.test_hc import reserved

S = Slot.parse


def violations(claims, layouts=LAYOUTS) -> dict[str, list[HcCode]]:
    """Mã ô -> các mã HC vi phạm, theo thứ tự hàm trả."""
    found = hc.existing_violations(hc.project(layouts, claims), max_vgm_kg=MAX_VGM_KG)
    return {
        str(slot): [violation.code for violation in result]
        for slot, result in found.items()
    }


def test_empty_yard_has_no_violation():
    assert hc.existing_violations(hc.project(LAYOUTS, []), max_vgm_kg=MAX_VGM_KG) == {}


def test_valid_yard_has_no_violation():
    claims = [
        occupied("F1-10-1-1", gp(1)),
        occupied("F1-10-1-2", gp(2)),
        occupied("F1-10-1-3", gp(3)),
        occupied("F1-11-1-1", gp(4)),
        occupied("F10-5-1-1", dg(5, "3")),
        occupied("F10-6-1-1", dg(6, "3")),
        occupied("F10-8-1-1", dg(7, "8")),
        occupied("H11-1-1-1", reefer(8)),
        reserved("F1-20-1-1", gp(9), 1, holder=1),
        reserved("F1-20-1-2", gp(10), 2, holder=2),
    ]

    assert violations(claims) == {}


def test_floating_container_is_hc2_at_its_slot_only():
    claims = [occupied("F1-10-1-1", gp(1)), occupied("F1-10-2-2", gp(2))]

    assert violations(claims) == {"F1-10-2-2": [HcCode.HC_2]}


def test_reserved_below_a_later_reservation_supports_it_only_in_order():
    claims = [
        reserved("F1-20-1-1", gp(1), 2, holder=1),
        reserved("F1-20-1-2", gp(2), 1, holder=2),
    ]

    assert violations(claims) == {"F1-20-1-2": [HcCode.HC_2]}


def test_occupied_on_a_reservation_is_hc2():
    claims = [reserved("F1-20-1-1", gp(1), 1, holder=1), occupied("F1-20-1-2", gp(2))]

    assert violations(claims) == {"F1-20-1-2": [HcCode.HC_2]}


def test_dg_of_different_classes_side_by_side_flags_both_slots():
    claims = [occupied("F10-5-1-1", dg(1, "3")), occupied("F10-6-1-1", dg(2, "8"))]

    assert violations(claims) == {
        "F10-5-1-1": [HcCode.HC_7],
        "F10-6-1-1": [HcCode.HC_7],
    }


def test_each_layout_rule_is_found():
    claims = [
        occupied("F1-1-1-1", gp(1, IMPORT)),
        occupied("F1-3-1-1", reefer(2)),
        occupied("F1-5-1-1", dg(3, "3")),
        occupied("F1-7-1-1", gp(4, vgm_kg=MAX_VGM_KG + 1)),
    ]

    assert violations(claims) == {
        "F1-1-1-1": [HcCode.HC_4],
        "F1-3-1-1": [HcCode.HC_5],
        "F1-5-1-1": [HcCode.HC_6],
        "F1-7-1-1": [HcCode.HC_8],
    }


def test_tier_above_the_limit_is_hc3():
    layouts = {**LAYOUTS, "F1": replace(LAYOUTS["F1"], tier_limit=2)}
    claims = [
        occupied("F1-1-1-1", gp(1)),
        occupied("F1-1-1-2", gp(2)),
        occupied("F1-1-1-3", gp(3)),
    ]

    assert violations(claims, layouts) == {"F1-1-1-3": [HcCode.HC_3]}


def test_too_many_reefers_flag_every_plugged_slot():
    layouts = {**LAYOUTS, "H11": replace(LAYOUTS["H11"], reefer_plugs=1)}
    claims = [occupied("H11-1-1-1", reefer(1)), occupied("H11-3-1-1", reefer(2))]

    assert violations(claims, layouts) == {
        "H11-1-1-1": [HcCode.HC_5],
        "H11-3-1-1": [HcCode.HC_5],
    }


def test_several_violations_of_one_slot_are_sorted_by_hc():
    claims = [occupied("F1-1-1-2", dg(1, "3", IMPORT, vgm_kg=MAX_VGM_KG + 1))]

    assert violations(claims) == {
        "F1-1-1-2": [HcCode.HC_2, HcCode.HC_4, HcCode.HC_6, HcCode.HC_8],
    }


def test_slots_follow_map_order_and_the_input_is_not_changed():
    """Block theo sơ đồ (F2 trước F10), mã lạ xếp sau; trong block theo bay, row."""
    layouts = {**LAYOUTS, "Z9": LAYOUTS["F1"]}
    claims = [
        occupied("Z9-1-1-2", gp(1)),
        occupied("F10-1-1-2", gp(2)),
        occupied("F2-1-1-2", gp(3)),
        occupied("F1-9-1-2", gp(4)),
        occupied("F1-3-1-2", gp(5)),
        occupied("F1-3-2-1", gp(6)),
    ]
    projection = hc.project(layouts, claims)
    before = dict(projection.claims)

    found = hc.existing_violations(projection, max_vgm_kg=MAX_VGM_KG)

    assert list(found) == [
        S("F1-3-1-2"),
        S("F1-9-1-2"),
        S("F2-1-1-2"),
        S("F10-1-1-2"),
        S("Z9-1-1-2"),
    ]
    assert dict(projection.claims) == before
    assert all(
        violation.message.startswith("Vi phạm HC-2:")
        for result in found.values()
        for violation in result
    )


def test_claim_outside_its_block_is_a_value_error():
    layouts = {**LAYOUTS, "F1": replace(LAYOUTS["F1"], bays=5)}
    projection = hc.project(layouts, [occupied("F1-10-1-1", gp(1))])

    with pytest.raises(ValueError, match="nằm ngoài block F1"):
        hc.existing_violations(projection, max_vgm_kg=MAX_VGM_KG)


# ---------------------------------------------------------------------------
# `claim_violations` (story 3.4): kiểm lại một claim đang có.
# ---------------------------------------------------------------------------


def test_claim_violations_checks_only_the_given_claim():
    claims = [
        occupied("F1-10-1-1", gp(1, vgm_kg=40_000)),
        occupied("F1-11-1-1", gp(2, IMPORT)),
        occupied("F1-12-1-1", gp(3)),
    ]
    projection = hc.project(LAYOUTS, claims)

    heavy = hc.claim_violations(projection, S("F1-10-1-1"), max_vgm_kg=MAX_VGM_KG)
    wrong_way = hc.claim_violations(projection, S("F1-11-1-1"), max_vgm_kg=MAX_VGM_KG)
    valid = hc.claim_violations(projection, S("F1-12-1-1"), max_vgm_kg=MAX_VGM_KG)

    assert [violation.code for violation in heavy] == [HcCode.HC_8]
    assert heavy[0].message == "Vi phạm HC-8: VGM 40.000 kg vượt mức tối đa 30.480 kg."
    assert [violation.code for violation in wrong_way] == [HcCode.HC_4]
    assert valid == ()


def test_claim_violations_agree_with_existing_violations():
    claims = [
        occupied("F1-10-1-1", gp(1, vgm_kg=40_000)),
        occupied("F1-10-2-2", gp(2)),
        occupied("F10-5-1-1", dg(3, None)),
    ]
    projection = hc.project(LAYOUTS, claims)

    found = hc.existing_violations(projection, max_vgm_kg=MAX_VGM_KG)

    for claim in claims:
        assert hc.claim_violations(
            projection,
            claim.slot,
            max_vgm_kg=MAX_VGM_KG,
        ) == found.get(claim.slot, ())


def test_claim_violations_of_an_empty_slot_is_a_value_error():
    projection = hc.project(LAYOUTS, [])

    with pytest.raises(ValueError, match="không có claim"):
        hc.claim_violations(projection, S("F1-10-1-1"), max_vgm_kg=MAX_VGM_KG)
