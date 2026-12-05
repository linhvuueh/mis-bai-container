"""Luật dự phòng (`optimization/rules/fallback.py`, story 5.2 phần A): Python thuần.

Phủ ma trận I/O của spec phần dự phòng: GP xuất có khu xuất còn ô, không còn ô, reefer
và DG, tất định; cùng thứ tự ưu tiên (cùng chuyến tàu, tier thấp, block-bay-row).
"""

from __future__ import annotations

import random
from dataclasses import replace

import pytest

from mis.catalog.rules.layout import SpecialZone
from mis.optimization.rules import fallback
from mis.optimization.rules.fallback import FALLBACK_VERSION
from mis.optimization.tests.helpers import EMPTY
from mis.optimization.tests.helpers import IMPORT
from mis.optimization.tests.helpers import LAYOUTS
from mis.optimization.tests.helpers import MAX_VGM_KG
from mis.optimization.tests.helpers import S
from mis.optimization.tests.helpers import dg
from mis.optimization.tests.helpers import fill_stack
from mis.optimization.tests.helpers import gp
from mis.optimization.tests.helpers import occupied
from mis.optimization.tests.helpers import reefer
from mis.optimization.tests.helpers import reserved
from mis.optimization.tests.helpers import yard
from mis.yard.rules import hc

EXPORT_NONE = ("F1", "F2", "F3", "F4", "F5", "F6", "H1", "H2", "H3", "H4", "H5", "H6")


def suggest(projection, container, *, visit=None, visits=None):
    return fallback.suggest_slot(
        projection,
        container,
        vessel_visit_id=visit,
        vessel_visits=visits or {},
        max_vgm_kg=MAX_VGM_KG,
    )


def assert_passes_check(projection, container, slot):
    result = hc.check(
        projection,
        hc.Place(
            target=slot,
            container=container,
            kind=hc.ClaimKind.RESERVED,
            seq=10**9,
        ),
        max_vgm_kg=MAX_VGM_KG,
    )
    assert result.ok, result.violations


def test_version_is_one():
    assert FALLBACK_VERSION == 1


def test_required_zone():
    assert fallback.required_zone(gp(1)) is SpecialZone.NONE
    assert fallback.required_zone(reefer(1)) is SpecialZone.REEFER
    # Reefer rỗng không cắm điện: khu thường.
    assert fallback.required_zone(reefer(1, EMPTY)) is SpecialZone.NONE
    assert fallback.required_zone(dg(1, "3")) is SpecialZone.DG


def test_only_blocks_of_the_right_direction_and_special_zone():
    projection = yard()
    assert fallback.fallback_block_codes(projection, gp(1)) == EXPORT_NONE
    assert fallback.fallback_block_codes(projection, gp(1, IMPORT)) == (
        "F7",
        "F8",
        "F9",
        "H7",
        "H8",
        "H9",
    )
    assert fallback.fallback_block_codes(projection, reefer(1)) == ("H11",)
    assert fallback.fallback_block_codes(projection, dg(1, "3")) == ("F10",)
    assert fallback.fallback_block_codes(projection, dg(1, "3", IMPORT)) == ("H10",)
    # Không có khu rỗng + DG: không block nào.
    assert fallback.fallback_block_codes(projection, dg(1, "3", EMPTY)) == ()
    assert suggest(projection, dg(1, "3", EMPTY)) is None


def test_gp_export_on_an_empty_yard_takes_the_first_slot():
    container = gp(1)
    projection = yard()

    slot = suggest(projection, container)

    assert slot == S("F1-1-1-1")
    assert_passes_check(projection, container, slot)


def test_import_goes_to_an_import_block():
    assert suggest(yard(), gp(1, IMPORT)) == S("F7-1-1-1")


def test_lower_tier_before_block_bay_row():
    # F1-1-1 đã có 1 tầng: ô tier 1 kế tiếp (row 2) đứng trước F1-1-1-2.
    projection = yard(fill_stack("F1", 1, 1, 1, 100))

    assert suggest(projection, gp(1)) == S("F1-1-2-1")


def test_lowest_tier_wins_across_blocks_when_every_stack_is_started():
    # F1 có mọi chồng cao 1 (tier kế tiếp là 2); F2 trống nên tier 1 ở F2 đứng trước.
    layout = replace(LAYOUTS["F1"], rows=2, bays=2)
    claims = [
        claim
        for bay in (1, 2)
        for row in (1, 2)
        for claim in fill_stack("F1", bay, row, 1, 100 + 10 * bay + row)
    ]
    assert suggest(yard(claims, F1=layout), gp(1)) == S("F2-1-1-1")


def test_same_voyage_bay_comes_before_lower_tiers():
    # Bay 10 của F3 có container cùng chuyến 7 (row 1-5 cao 2, row 6 cao 3).
    claims = [
        claim
        for row in range(1, 6)
        for claim in fill_stack("F3", 10, row, 2, 100 * row)
    ]
    claims += fill_stack("F3", 10, 6, 3, 900)
    visits = {claim.container.container_id: 7 for claim in claims}

    slot = suggest(yard(claims), gp(1), visit=7, visits=visits)

    assert slot == S("F3-10-1-3")


def test_other_voyage_or_no_voyage_ignores_the_criterion():
    claims = fill_stack("F3", 10, 1, 1, 100)
    visits = {claim.container.container_id: 7 for claim in claims}

    assert suggest(yard(claims), gp(1), visit=8, visits=visits) == S("F1-1-1-1")
    assert suggest(yard(claims), gp(1), visit=None, visits=visits) == S("F1-1-1-1")


def test_reserved_claims_of_the_same_voyage_count():
    claims = [reserved("F4-20-1-1", gp(50), seq=3)]

    slot = suggest(yard(claims), gp(1), visit=7, visits={50: 7})

    assert slot == S("F4-20-2-1")


def test_own_claims_do_not_make_a_voyage_bay():
    claims = [reserved("F4-20-1-1", gp(1), seq=3)]

    assert suggest(yard(claims), gp(1), visit=7, visits={1: 7}) == S("F1-1-1-1")


def _only_f1_and_f2_open(f1_claims, f2_claims):
    """Mọi block xuất thường chỉ còn 1 chồng; F3…H6 đã đầy, F1 và F2 theo tham số."""
    claims, layouts = _tiny_full_blocks(EXPORT_NONE[2:])
    for code in ("F1", "F2"):
        layouts[code] = replace(LAYOUTS[code], rows=1, bays=1)
    return yard([*claims, *f1_claims, *f2_claims], **layouts)


def test_a_stack_whose_top_is_leaving_is_skipped():
    # F1-1-1-1 sắp rời: không đỡ được ô trên (HC-2), nên F1-1-1-2 bị loại dù đứng trước
    # F2-1-1-2 (cùng tier 2, F1 trước F2).
    projection = _only_f1_and_f2_open(
        [occupied("F1-1-1-1", gp(100), leaving_order_id=5)],
        fill_stack("F2", 1, 1, 1, 200),
    )

    assert suggest(projection, gp(1)) == S("F2-1-1-2")


def test_reserved_top_supports_the_new_reservation():
    # Claim giữ chỗ cũ (seq nhỏ hơn) đỡ được claim giữ chỗ mới.
    projection = _only_f1_and_f2_open(
        [reserved("F1-1-1-1", gp(100), seq=40)],
        fill_stack("F2", 1, 1, 1, 200),
    )

    assert suggest(projection, gp(1)) == S("F1-1-1-2")


def _tiny_full_blocks(codes):
    """Mỗi block trong `codes` chỉ còn 1 ô và ô đó đã có container."""
    layouts = {code: replace(LAYOUTS[code], rows=1, bays=1) for code in codes}
    claims = [
        claim
        for index, code in enumerate(codes)
        for claim in fill_stack(code, 1, 1, 4, 1000 + 10 * index)
    ]
    return claims, layouts


def test_no_slot_left_returns_none():
    claims, layouts = _tiny_full_blocks(EXPORT_NONE)
    # Khu xuất DG (F10) và Reefer (H11) còn trống nhưng không phải khu của hàng GP.
    assert suggest(yard(claims, **layouts), gp(1)) is None


def test_vgm_over_the_limit_has_no_slot():
    assert suggest(yard(), gp(1, vgm_kg=MAX_VGM_KG + 1)) is None


def test_reefer_goes_to_the_reefer_zone_with_free_plugs():
    container = reefer(1)
    projection = yard()

    slot = suggest(projection, container)

    assert slot == S("H11-1-1-1")
    assert_passes_check(projection, container, slot)


def test_reefer_zone_without_free_plugs_has_no_slot():
    layout = replace(LAYOUTS["H11"], reefer_plugs=2)
    claims = [occupied("H11-1-1-1", reefer(100)), occupied("H11-1-2-1", reefer(101))]

    assert suggest(yard(claims, H11=layout), reefer(1)) is None
    # GP trong khu reefer không tốn ổ.
    gp_claims = [occupied("H11-1-1-1", gp(100)), occupied("H11-1-2-1", reefer(101))]
    assert suggest(yard(gp_claims, H11=layout), reefer(1)) == S("H11-1-3-1")


def test_reefer_already_plugged_in_the_block_needs_no_extra_plug():
    # Hết ổ (2/2), nhưng một trong hai là chính container: không tốn thêm ổ.
    layout = replace(LAYOUTS["H11"], reefer_plugs=2)
    claims = [occupied("H11-1-1-1", reefer(1)), occupied("H11-1-2-1", reefer(100))]
    projection = yard(claims, H11=layout)
    container = reefer(1)

    slot = suggest(projection, container)

    assert slot is not None
    assert_passes_check(projection, container, slot)


def test_dg_avoids_slots_next_to_dg_of_another_class():
    container = dg(1, "3")
    projection = yard([occupied("F10-1-1-1", dg(100, "2.1"))])

    slot = suggest(projection, container)

    # F10-1-2-1 kề F10-1-1-1 (lớp 2.1): bỏ; F10-1-3-1 không kề.
    assert slot == S("F10-1-3-1")
    assert_passes_check(projection, container, slot)


def test_dg_next_to_the_same_class_is_fine():
    projection = yard([occupied("F10-1-1-1", dg(100, "3"))])

    assert suggest(projection, dg(1, "3")) == S("F10-1-2-1")


def test_every_suggestion_passes_the_hc_kernel():
    claims = [
        *fill_stack("F1", 1, 1, 4, 100),
        *fill_stack("F1", 1, 2, 3, 200),
        occupied("F1-1-3-1", gp(300), leaving_order_id=9),
        occupied("F10-1-1-1", dg(400, "2.1")),
    ]
    projection = yard(claims)
    for container in (gp(1), gp(2, IMPORT), reefer(3), dg(4, "3"), gp(5, EMPTY)):
        slot = suggest(projection, container)
        assert slot is not None
        assert_passes_check(projection, container, slot)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_same_input_same_slot_whatever_the_claim_order(seed):
    claims = [
        *fill_stack("F2", 5, 1, 2, 100),
        *fill_stack("F2", 5, 2, 1, 200),
        *fill_stack("F1", 1, 1, 4, 300),
        reserved("F3-7-1-1", gp(400), seq=8),
    ]
    visits = {101: 7, 400: 7}
    shuffled = claims[:]
    random.Random(seed).shuffle(shuffled)  # noqa: S311 (xáo thứ tự test)

    first = suggest(yard(claims), gp(1), visit=7, visits=visits)
    second = suggest(yard(claims), gp(1), visit=7, visits=visits)
    third = suggest(yard(shuffled), gp(1), visit=7, visits=visits)

    # Bay cùng chuyến: F2-5 (container 101) và F3-7 (container 400); tier 1 thấp nhất,
    # F2 trước F3, row 3 là chồng trống đầu tiên của F2-5.
    assert first == second == third == S("F2-5-3-1")


# ---------------------------------------------------------------------------
# `plan_reshuffle`: chuỗi đảo chuyển dự phòng (story 5.6).
# ---------------------------------------------------------------------------


def reshuffle(projection, retrieve, *above):
    return fallback.plan_reshuffle(
        projection,
        S(retrieve),
        [S(code) for code in above],
        max_vgm_kg=MAX_VGM_KG,
    )


def chain(*steps):
    return tuple(
        fallback.ChainMove(
            container_id=container_id,
            source=S(source),
            target=S(target),
        )
        for container_id, source, target in steps
    )


def test_plan_reshuffle_moves_top_down_to_the_nearest_stack():
    """Container cần lấy ở F5-31-2-1 dưới 2 container: container trên cùng đi trước,
    sang chồng gần nhất (cùng bay, row kề, row nhỏ trước); container sau được xếp trên
    bãi đã cộng dồn bước trước."""
    projection = yard(fill_stack("F5", 31, 2, 3, 0))

    plan = reshuffle(projection, "F5-31-2-1", "F5-31-2-2", "F5-31-2-3")

    assert plan == chain(
        (3, "F5-31-2-3", "F5-31-1-1"),
        (2, "F5-31-2-2", "F5-31-1-2"),
    )
    steps = [hc.Move(source=step.source, target=step.target) for step in plan]
    assert hc.check_sequence(projection, steps, max_vgm_kg=MAX_VGM_KG) is None


def test_plan_reshuffle_input_order_does_not_matter_and_is_deterministic():
    projection = yard(fill_stack("F5", 31, 2, 3, 0))
    claims_before = dict(projection.claims)

    first = reshuffle(projection, "F5-31-2-1", "F5-31-2-2", "F5-31-2-3")
    second = reshuffle(projection, "F5-31-2-1", "F5-31-2-3", "F5-31-2-2")

    assert first == second
    assert dict(projection.claims) == claims_before


def test_plan_reshuffle_orders_candidates_by_bay_then_row_within_the_tier_limit():
    """Khoảng cách bay xét trước khoảng cách row: cùng bay, row 4 (cách 2) trước bay kề.
    Mọi chồng khác của bay 31 đã đủ giới hạn tier (4): bỏ qua; kế đến là bay kề (cách
    bay 1, row 0), bay nhỏ trước. Không bao giờ chọn chồng đang lấy."""
    near = yard(
        [
            *fill_stack("F5", 31, 2, 2, 0),
            *fill_stack("F5", 31, 1, 4, 10),
            *fill_stack("F5", 31, 3, 4, 20),
        ],
    )
    full_bay = yard(
        [
            *fill_stack("F5", 31, 2, 2, 0),
            *(
                claim
                for row in (1, 3, 4, 5, 6)
                for claim in fill_stack("F5", 31, row, 4, row * 10)
            ),
        ],
    )

    assert reshuffle(near, "F5-31-2-1", "F5-31-2-2") == chain(
        (2, "F5-31-2-2", "F5-31-4-1"),
    )
    assert reshuffle(full_bay, "F5-31-2-1", "F5-31-2-2") == chain(
        (2, "F5-31-2-2", "F5-30-2-1"),
    )


def test_plan_reshuffle_tie_on_distance_takes_the_smaller_bay_then_row():
    """Ví dụ của spec: cần lấy ở F5-31-2-2; F5-31-1 và F5-31-3 cách row 1 trước
    F5-30-2 / F5-32-2 cách bay 1; hòa thì row nhỏ trước."""
    projection = yard(
        [
            *fill_stack("F5", 31, 2, 4, 0),
            *fill_stack("F5", 31, 1, 4, 10),
        ],
    )

    plan = reshuffle(projection, "F5-31-2-2", "F5-31-2-3", "F5-31-2-4")

    assert plan == chain(
        (4, "F5-31-2-4", "F5-31-3-1"),
        (3, "F5-31-2-3", "F5-31-3-2"),
    )


def test_plan_reshuffle_skips_a_candidate_refused_by_hc():
    """Đỉnh chồng F5-31-1 đang chờ rời (HC-2: không đặt lên container leaving): ứng
    viên kế tiếp."""
    projection = yard(
        [
            *fill_stack("F5", 31, 2, 2, 0),
            occupied("F5-31-1-1", gp(10), leaving_order_id=7),
        ],
    )

    plan = reshuffle(projection, "F5-31-2-1", "F5-31-2-2")

    assert plan == chain((2, "F5-31-2-2", "F5-31-3-1"))


def test_plan_reshuffle_without_a_slot_is_none():
    """Block 1 bay x 2 row: chồng còn lại đã đủ giới hạn tier."""
    layout = replace(LAYOUTS["F5"], rows=2, bays=1)
    projection = yard(
        [*fill_stack("F5", 1, 1, 2, 0), *fill_stack("F5", 1, 2, 4, 10)],
        F5=layout,
    )

    assert reshuffle(projection, "F5-1-1-1", "F5-1-1-2") is None


def test_plan_reshuffle_is_none_when_a_later_container_finds_no_slot():
    """Bước 1 lấy chỗ trống cuối cùng (tier 4 của chồng kia): bước 2 hết ô."""
    layout = replace(LAYOUTS["F5"], rows=2, bays=1)
    projection = yard(
        [*fill_stack("F5", 1, 1, 3, 0), *fill_stack("F5", 1, 2, 3, 10)],
        F5=layout,
    )

    assert reshuffle(projection, "F5-1-1-1", "F5-1-1-2", "F5-1-1-3") is None


def test_plan_reshuffle_with_nothing_above_is_an_empty_chain():
    projection = yard(fill_stack("F5", 31, 2, 1, 0))

    assert reshuffle(projection, "F5-31-2-1") == ()


@pytest.mark.parametrize(
    ("above", "message"),
    [
        ("F5-31-3-2", "không nằm trên ô F5-31-2-1"),
        ("F5-31-2-1", "không nằm trên ô F5-31-2-1"),
        ("F5-31-2-3", "không có claim"),
    ],
)
def test_plan_reshuffle_caller_error_is_a_value_error(above, message):
    projection = yard(fill_stack("F5", 31, 2, 2, 0))

    with pytest.raises(ValueError, match=message):
        reshuffle(projection, "F5-31-2-1", above)


def test_plan_reshuffle_skips_an_avoided_slot():
    """Ô đích của lệnh được phục vụ (chưa giữ claim) nằm đúng ứng viên gần nhất: bỏ
    qua, sang ứng viên kế."""
    projection = yard(fill_stack("F5", 31, 2, 2, 0))

    plan = fallback.plan_reshuffle(
        projection,
        S("F5-31-2-1"),
        [S("F5-31-2-2")],
        max_vgm_kg=MAX_VGM_KG,
        avoid=[S("F5-31-1-1")],
    )

    assert plan == chain((2, "F5-31-2-2", "F5-31-3-1"))


# ---------------------------------------------------------------------------
# Cộng dồn một lô (story 6.2 phần A): `reserve_in`.
# ---------------------------------------------------------------------------


def test_reserve_in_adds_a_reserved_claim_above_every_seq_without_touching_input():
    container = gp(2)
    projection = yard([reserved("F1-1-1-1", gp(1), seq=41)])

    after = fallback.reserve_in(projection, container, S("F1-1-1-2"))

    claim = after.claims[S("F1-1-1-2")]
    assert claim.kind is hc.ClaimKind.RESERVED
    assert claim.container == container
    assert claim.seq == 42  # noqa: PLR2004
    assert S("F1-1-1-2") not in projection.claims
    # Claim giữ chỗ mới tựa lên claim giữ chỗ cũ (seq lớn hơn): đạt HC-2.
    assert hc.existing_violations(after, max_vgm_kg=MAX_VGM_KG) == {}


def test_reserve_in_refuses_a_slot_that_already_has_a_claim():
    projection = yard([occupied("F1-1-1-1", gp(1))])

    with pytest.raises(ValueError, match="HC-1"):
        fallback.reserve_in(projection, gp(2), S("F1-1-1-1"))


def test_a_batch_in_order_never_gets_the_same_slot_twice():
    """Ô của container trước cộng vào bãi trước khi tính container sau: mỗi container
    một ô khác nhau, và mọi ô vẫn đạt HC trên bãi đã cộng dồn."""
    voyage = 7
    batch = [gp(container_id, IMPORT) for container_id in range(1, 6)]
    visits = {container.container_id: voyage for container in batch}
    projection = yard()
    slots = []
    for container in batch:
        slot = suggest(projection, container, visit=voyage, visits=visits)
        assert slot is not None
        assert_passes_check(projection, container, slot)
        slots.append(slot)
        projection = fallback.reserve_in(projection, container, slot)

    assert len(set(slots)) == len(batch)
    # Không cộng dồn thì mọi container cùng nhận ô đầu tiên.
    assert {suggest(yard(), container) for container in batch} == {S("F7-1-1-1")}
    # Cùng chuyến: các container sau vào cùng bay với container đầu.
    assert {(slot.block_code, slot.bay) for slot in slots} == {("F7", 1)}
