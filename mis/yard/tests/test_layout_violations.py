"""`yard.rules.hc.layout_violations` (story 2.5): claim đang có theo bố cục mới (D9).

Python thuần, không CSDL. Bố cục mặc định thật: F1 xuất, F10 xuất + DG, H11 xuất +
Reefer (150 ổ); 6 row x 38 bay x 4 tier, giới hạn tier 4.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.layout import SpecialZone
from mis.yard.rules import hc
from mis.yard.rules.hc import HcCode
from mis.yard.tests.test_hc import LAYOUTS
from mis.yard.tests.test_hc import dg
from mis.yard.tests.test_hc import gp
from mis.yard.tests.test_hc import occupied
from mis.yard.tests.test_hc import reefer
from mis.yard.tests.test_hc import reserved

F1 = LAYOUTS["F1"]
F10 = LAYOUTS["F10"]
H11 = LAYOUTS["H11"]


def test_no_claims_accept_any_layout():
    smallest = replace(F1, rows=1, bays=1, tiers=1, tier_limit=1)

    fit = hc.layout_violations("F1", smallest, [])

    assert fit.ok
    assert fit.outside is None
    assert fit.violations == ()


def test_claims_that_still_fit_are_ok():
    claims = [occupied("F1-10-1-1", gp(1)), occupied("F1-10-1-2", gp(2))]

    fit = hc.layout_violations("F1", replace(F1, tier_limit=3, bays=30), claims)

    assert fit.ok


def test_shrinking_bays_below_a_claim_is_outside():
    claims = [occupied(f"F1-{bay}-1-1", gp(bay)) for bay in (31, 38, 35)]

    fit = hc.layout_violations("F1", replace(F1, bays=30), claims)

    assert not fit.ok
    assert fit.outside == (
        "Block F1 còn container ở bay 31–38, không thu nhỏ còn 30 bay được."  # noqa: RUF001
    )


def test_one_bay_and_rows_are_named_too():
    claims = [occupied("F1-35-6-1", gp(1))]

    fit = hc.layout_violations("F1", replace(F1, rows=5, bays=30), claims)

    assert fit.outside == (
        "Block F1 còn container ở row 6, không thu nhỏ còn 5 row được. "
        "Block F1 còn container ở bay 35, không thu nhỏ còn 30 bay được."
    )


def test_reserved_claims_count_as_well():
    claims = [reserved("F1-35-1-1", gp(1), seq=1, holder=9)]

    fit = hc.layout_violations("F1", replace(F1, bays=30), claims)

    assert fit.outside is not None


def test_lowering_the_tier_limit_below_a_claim_is_hc3():
    claims = [occupied("F1-10-1-4", gp(1)), occupied("F1-10-1-3", gp(2))]

    fit = hc.layout_violations("F1", replace(F1, tier_limit=3), claims)

    assert fit.outside is None
    assert fit.violations == (
        hc.HcViolation(
            HcCode.HC_3,
            "Vi phạm HC-3: ô F1-10-1-4 vượt giới hạn tier 3 mới của block F1.",
        ),
    )


def test_at_most_five_slots_are_listed():
    claims = [occupied(f"F1-{bay}-1-4", gp(bay)) for bay in range(7, 0, -1)]

    (violation,) = hc.layout_violations(
        "F1",
        replace(F1, tier_limit=3),
        claims,
    ).violations

    assert violation.message == (
        "Vi phạm HC-3: các ô F1-1-1-4, F1-2-1-4, F1-3-1-4, F1-4-1-4, F1-5-1-4 và 2 ô "
        "khác vượt giới hạn tier 3 mới của block F1."
    )


def test_exactly_five_slots_have_no_tail():
    claims = [occupied(f"F1-{bay}-1-4", gp(bay)) for bay in range(1, 6)]

    (violation,) = hc.layout_violations(
        "F1",
        replace(F1, tier_limit=3),
        claims,
    ).violations

    assert violation.message.endswith("F1-5-1-4 vượt giới hạn tier 3 mới của block F1.")
    assert "ô khác" not in violation.message


def test_changing_the_direction_is_hc4():
    claims = [occupied("F1-1-1-1", gp(1)), occupied("F1-2-1-1", gp(2))]

    fit = hc.layout_violations(
        "F1",
        replace(F1, direction=BlockDirection.IMPORT),
        claims,
    )

    assert [violation.code for violation in fit.violations] == [HcCode.HC_4]
    assert fit.violations[0].message == (
        "Vi phạm HC-4: block F1 sẽ là khu nhập, nhưng các ô F1-1-1-1, F1-2-1-1 đang có "
        "hàng khác hướng."
    )


def test_removing_the_reefer_zone_under_a_plugged_reefer_is_hc5():
    claims = [occupied("H11-1-1-1", reefer(1))]

    fit = hc.layout_violations(
        "H11",
        replace(H11, special_zone=SpecialZone.NONE, reefer_plugs=0),
        claims,
    )

    assert fit.violations == (
        hc.HcViolation(
            HcCode.HC_5,
            "Vi phạm HC-5: block H11 sẽ không còn là khu reefer, nhưng ô H11-1-1-1 "
            "đang có container cần ổ cắm reefer.",
        ),
    )


def test_fewer_plugs_than_plugged_reefers_is_hc5():
    claims = [
        occupied("H11-1-1-1", reefer(1)),
        occupied("H11-2-1-1", reefer(2)),
        # Cùng container có thêm một ô giữ chỗ: vẫn chỉ cần một ổ.
        reserved("H11-9-1-1", reefer(2), seq=1, holder=7),
    ]

    too_few = hc.layout_violations("H11", replace(H11, reefer_plugs=1), claims)
    enough = hc.layout_violations("H11", replace(H11, reefer_plugs=2), claims)

    assert too_few.violations == (
        hc.HcViolation(
            HcCode.HC_5,
            "Vi phạm HC-5: block H11 sẽ chỉ có 1 ổ cắm reefer, đang có 2 container "
            "cần ổ.",
        ),
    )
    assert enough.ok


def test_an_empty_reefer_needs_no_plug():
    claims = [occupied("F11-1-1-1", reefer(1, BlockDirection.EMPTY))]

    assert hc.layout_violations("F11", LAYOUTS["F11"], claims).ok


def test_removing_the_dg_zone_under_a_dg_container_is_hc6():
    claims = [occupied("F10-1-1-1", dg(1, "3")), occupied("F10-2-1-1", gp(2))]

    fit = hc.layout_violations(
        "F10",
        replace(F10, special_zone=SpecialZone.NONE),
        claims,
    )

    assert fit.violations == (
        hc.HcViolation(
            HcCode.HC_6,
            "Vi phạm HC-6: block F10 sẽ không còn là khu DG, nhưng ô F10-1-1-1 đang có "
            "container DG.",
        ),
    )


def test_violations_are_sorted_by_code_one_entry_each():
    claims = [
        occupied("F10-1-1-4", dg(1, "3")),
        occupied("F10-2-1-4", dg(2, "8")),
    ]
    layout = replace(
        F10,
        tier_limit=3,
        direction=BlockDirection.IMPORT,
        special_zone=SpecialZone.NONE,
    )

    fit = hc.layout_violations("F10", layout, claims)

    assert [violation.code for violation in fit.violations] == [
        HcCode.HC_3,
        HcCode.HC_4,
        HcCode.HC_6,
    ]


def test_a_claim_of_another_block_is_a_value_error():
    with pytest.raises(ValueError, match="không thuộc block F1"):
        hc.layout_violations("F1", F1, [occupied("F2-1-1-1", gp(1))])
