"""Nhân kiểm 8 ràng buộc cứng (`yard/rules/hc.py`, story 2.4): Python thuần, không CSDL.

Dùng bố cục mặc định thật (`catalog/default_blocks.json`): F1, F5 xuất; F7 nhập; F10
xuất + DG; F11 rỗng; H10 nhập + DG; H11 xuất + Reefer (150 ổ). Mỗi block 6 row x 38
bay x 4 tier, giới hạn tier 4.

- Mỗi HC có test đạt và test vi phạm; câu tiếng Việt kiểm nguyên văn.
- Mọi dòng của bảng I/O trong spec 2.4.
- `project()`, `apply()`, `slot_error()`; lỗi của người gọi là ValueError.
- Kết quả sắp theo số HC, cùng đầu vào cho cùng kết quả, không sửa đầu vào.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from mis.catalog.rules import layout
from mis.catalog.rules.layout import BlockDirection
from mis.common.rules.slot import Slot
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.facts import ContainerFacts
from mis.yard.rules import hc
from mis.yard.rules.hc import Claim
from mis.yard.rules.hc import ClaimKind
from mis.yard.rules.hc import HcCode
from mis.yard.rules.hc import Move
from mis.yard.rules.hc import Place
from mis.yard.rules.hc import Remove


def _default_layouts() -> dict[str, layout.BlockLayout]:
    """24 bố cục của `catalog/default_blocks.json`, đọc qua luật, không qua services."""
    path = Path(layout.__file__).resolve().parent.parent / "default_blocks.json"
    blocks, problems = layout.check_default_blocks(
        json.loads(path.read_text(encoding="utf-8")),
    )
    assert problems == []
    return {block.code: block.layout for block in blocks}


LAYOUTS = _default_layouts()
MAX_VGM_KG = 30480
OCCUPIED = ClaimKind.OCCUPIED
RESERVED = ClaimKind.RESERVED
EXPORT = BlockDirection.EXPORT
IMPORT = BlockDirection.IMPORT
EMPTY = BlockDirection.EMPTY

S = Slot.parse


# ---------------------------------------------------------------------------
# Dữ liệu dựng test.
# ---------------------------------------------------------------------------


def gp(
    container_id: int,
    direction: BlockDirection = EXPORT,
    *,
    vgm_kg: int | None = 20_000,
) -> ContainerFacts:
    return ContainerFacts(
        container_id=container_id,
        kind=CargoKind.GP,
        direction=direction,
        vgm_kg=vgm_kg,
        imdg_class=None,
    )


def reefer(
    container_id: int,
    direction: BlockDirection = EXPORT,
    *,
    vgm_kg: int | None = 20_000,
) -> ContainerFacts:
    return replace(gp(container_id, direction, vgm_kg=vgm_kg), kind=CargoKind.RF)


def dg(
    container_id: int,
    imdg_class: str | None,
    direction: BlockDirection = EXPORT,
    *,
    vgm_kg: int | None = 20_000,
) -> ContainerFacts:
    return ContainerFacts(
        container_id=container_id,
        kind=CargoKind.DG,
        direction=direction,
        vgm_kg=vgm_kg,
        imdg_class=imdg_class,
    )


def occupied(
    code: str,
    container: ContainerFacts,
    *,
    leaving: int | None = None,
    holder: int | None = None,
) -> Claim:
    return Claim(
        slot=S(code),
        container=container,
        kind=OCCUPIED,
        holder_order_id=holder,
        leaving_order_id=leaving,
    )


def reserved(
    code: str,
    container: ContainerFacts,
    seq: int,
    *,
    holder: int | None = None,
) -> Claim:
    return Claim(
        slot=S(code),
        container=container,
        kind=RESERVED,
        seq=seq,
        holder_order_id=holder,
    )


def place(
    code: str,
    container: ContainerFacts,
    kind: ClaimKind = OCCUPIED,
    *,
    holder: int | None = None,
    seq: int | None = None,
) -> Place:
    return Place(
        target=S(code),
        container=container,
        kind=kind,
        holder_order_id=holder,
        seq=seq,
    )


def move(source: str, target: str, *, holder: int | None = None) -> Move:
    return Move(source=S(source), target=S(target), holder_order_id=holder)


def yard(*claims: Claim) -> hc.Projection:
    return hc.project(LAYOUTS, claims)


def check(projection: hc.Projection, change: hc.Change) -> hc.CheckResult:
    return hc.check(projection, change, max_vgm_kg=MAX_VGM_KG)


def messages(result: hc.CheckResult) -> list[str]:
    return [violation.message for violation in result.violations]


def codes(result: hc.CheckResult) -> list[HcCode]:
    return [violation.code for violation in result.violations]


def full_h11(*extra: Claim) -> hc.Projection:
    """H11 với 150 reefer xuất ở tier 1 (bay 1-25, row 1-6): hết ổ. Container 1000 ở
    H11-1-1-1."""
    claims = [
        occupied(f"H11-{bay}-{row}-1", reefer(1000 + (bay - 1) * 6 + (row - 1)))
        for bay in range(1, 26)
        for row in range(1, 7)
    ]
    return yard(*claims, *extra)


# ---------------------------------------------------------------------------
# Bảng I/O của spec, từng dòng.
# ---------------------------------------------------------------------------


def test_io_valid_place_gp_export_into_f1_tier_1():
    result = check(yard(), place("F1-31-2-1", gp(1)))

    assert result.violations == ()
    assert result.orphaned == ()
    assert result.ok


def test_io_place_on_a_leaving_container_is_hc2():
    projection = yard(occupied("F1-31-2-1", gp(1), leaving=9))

    result = check(projection, place("F1-31-2-2", gp(2)))

    assert messages(result) == [
        (
            "Vi phạm HC-2: container ở ô dưới F1-31-2-1 sắp rời đi, "
            "không đỡ được ô F1-31-2-2."
        ),
    ]
    assert not result.ok


def test_io_place_into_the_slot_being_left_is_hc1():
    projection = yard(occupied("F1-31-2-1", gp(1), leaving=9))

    result = check(projection, place("F1-31-2-1", gp(2)))

    assert messages(result) == ["Vi phạm HC-1: ô F1-31-2-1 đã có container."]


def test_io_occupied_on_a_reserved_slot_is_hc2():
    projection = yard(reserved("F1-31-2-1", gp(1), seq=3, holder=4))

    result = check(projection, place("F1-31-2-2", gp(2)))

    assert messages(result) == [
        (
            "Vi phạm HC-2: ô dưới F1-31-2-1 mới được giữ chỗ, "
            "chưa có container đỡ ô F1-31-2-2."
        ),
    ]


@pytest.mark.parametrize("seq", [2, 3])
def test_io_reserve_on_a_later_or_same_reservation_is_hc2(seq):
    projection = yard(reserved("F1-31-2-1", gp(1), seq=3, holder=4))

    result = check(projection, place("F1-31-2-2", gp(2), RESERVED, holder=5, seq=seq))

    assert messages(result) == [
        "Vi phạm HC-2: ô dưới F1-31-2-1 được giữ chỗ sau, không đỡ được ô F1-31-2-2.",
    ]


def test_io_reserve_on_an_earlier_reservation_passes():
    projection = yard(reserved("F1-31-2-1", gp(1), seq=3, holder=4))

    result = check(projection, place("F1-31-2-2", gp(2), RESERVED, holder=5, seq=5))

    assert result.ok


def test_io_own_reservation_is_swapped_in_place_without_hc1():
    projection = yard(reserved("F1-31-2-1", gp(1), seq=1, holder=7))
    change = place("F1-31-2-1", gp(1), OCCUPIED, holder=7)

    result = check(projection, change)

    assert result.violations == ()
    after = hc.apply(projection, change)
    assert after.claims == {
        S("F1-31-2-1"): Claim(
            slot=S("F1-31-2-1"),
            container=gp(1),
            kind=OCCUPIED,
            holder_order_id=7,
        ),
    }


@pytest.mark.parametrize(
    ("reservation_holder", "change_holder"),
    [(7, 8), (None, None)],
)
def test_io_reservation_of_another_order_is_hc1(reservation_holder, change_holder):
    projection = yard(reserved("F1-31-2-1", gp(1), seq=1, holder=reservation_holder))

    result = check(projection, place("F1-31-2-1", gp(2), holder=change_holder))

    assert messages(result) == [
        "Vi phạm HC-1: ô F1-31-2-1 đang giữ chỗ cho lệnh khác.",
    ]


@pytest.mark.parametrize("leaving", [None, 9])
def test_io_remove_under_an_occupied_tier_is_hc2(leaving):
    projection = yard(
        occupied("F1-31-2-1", gp(1)),
        occupied("F1-31-2-2", gp(2), leaving=leaving),
    )

    result = check(projection, Remove(S("F1-31-2-1")))

    assert messages(result) == [
        "Vi phạm HC-2: bỏ trống ô F1-31-2-1 sẽ để container ở ô F1-31-2-2 lơ lửng.",
    ]
    assert result.orphaned == ()


def test_io_remove_under_a_reservation_passes_and_orphans_it():
    above = reserved("F1-31-2-2", gp(2), seq=4, holder=6)
    projection = yard(occupied("F1-31-2-1", gp(1)), above)

    result = check(projection, Remove(S("F1-31-2-1")))

    assert result.violations == ()
    assert result.ok
    assert result.orphaned == (above,)


def test_io_reefer_with_its_own_reservation_is_counted_once():
    # Container 1000 (RF xuất) đã OCCUPIED ở H11-1-1-1, H11 đã dùng hết 150 ổ.
    projection = full_h11()

    result = check(projection, place("H11-30-3-1", reefer(1000), RESERVED, seq=1))

    assert result.violations == ()


def test_io_empty_reefer_into_the_empty_block_f11_passes():
    result = check(yard(), place("F11-1-1-1", reefer(1, EMPTY)))

    assert result.ok


@pytest.mark.parametrize(
    ("target", "neighbor"),
    [
        ("F10-31-2-2", "F10-31-2-1"),  # tier - 1
        ("F10-31-2-1", "F10-31-2-2"),  # tier + 1
        ("F10-31-2-1", "F10-31-1-1"),  # row - 1
        ("F10-31-2-1", "F10-31-3-1"),  # row + 1
        ("F10-31-2-1", "F10-30-2-1"),  # bay - 1
        ("F10-31-2-1", "F10-32-2-1"),  # bay + 1
    ],
)
@pytest.mark.parametrize(
    ("neighbor_class", "expected"),
    [
        (
            "2.1",
            [
                (
                    "Vi phạm HC-7: container DG lớp 3 nằm sát container DG khác lớp "
                    "ở ô {n} (lớp 2.1)."
                ),
            ],
        ),
        ("3", []),
    ],
)
def test_io_dg_face_to_face_with_dg(target, neighbor, neighbor_class, expected):
    projection, change = _dg_pair(target, neighbor, neighbor_class)

    result = check(projection, change)

    assert messages(result) == [text.format(n=neighbor) for text in expected]


def _dg_pair(
    target: str,
    neighbor: str,
    neighbor_class: str,
) -> tuple[hc.Projection, Place]:
    """DG lớp 3 (container 1) đặt vào `target` khi ô `neighbor` có DG `neighbor_class`
    (container 2). Ô kề nằm trên ô đích thì ô đích là ô giữ chỗ của chính lệnh 7 (ô kề
    giữ chỗ sau), để bãi không có container lơ lửng."""
    other = dg(2, neighbor_class)
    if S(neighbor).tier > S(target).tier:
        claims = [
            reserved(target, dg(1, "3"), seq=1, holder=7),
            reserved(neighbor, other, seq=2, holder=8),
        ]
    else:
        claims = [occupied(neighbor, other)]
    return yard(*claims), place(target, dg(1, "3"), holder=7)


@pytest.mark.parametrize(
    "neighbor",
    [
        "F10-32-3-1",  # chéo trong cùng tier
        "F10-30-1-1",
        "F10-32-1-1",
        "F10-30-3-1",
        "F10-33-2-1",  # cách một ô
        "F10-31-4-1",
        "H10-31-2-1",  # cùng tọa độ, block khác (cũng là khu DG)
    ],
)
def test_io_dg_diagonal_apart_or_in_another_block_passes(neighbor):
    projection = yard(occupied(neighbor, dg(2, "2.1")))

    result = check(projection, place("F10-31-2-1", dg(1, "3")))

    assert result.ok


def test_io_dg_diagonal_across_tiers_passes():
    projection = yard(
        occupied("F10-31-2-1", gp(1)),
        occupied("F10-31-3-1", dg(2, "2.1")),
    )

    result = check(projection, place("F10-31-2-2", dg(3, "3")))

    assert result.ok


@pytest.mark.parametrize(
    ("vgm_kg", "expected"),
    [
        (30_480, []),
        (30_481, ["Vi phạm HC-8: VGM 30.481 kg vượt mức tối đa 30.480 kg."]),
        (None, []),
    ],
)
def test_io_vgm(vgm_kg, expected):
    result = check(yard(), place("F1-31-2-1", gp(1, vgm_kg=vgm_kg)))

    assert messages(result) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (" f5-31-2-3 ", Slot("F5", 31, 2, 3)),
        ("F5-031-2-3", None),
        ("F5-31-2", None),
    ],
)
def test_io_slot_code(text, expected):
    if expected is None:
        with pytest.raises(ValueError, match="Mã ô phải có dạng block-bay-row-tier"):
            Slot.parse(text)
    else:
        assert Slot.parse(text) == expected


# ---------------------------------------------------------------------------
# Từng HC: đạt và vi phạm.
# ---------------------------------------------------------------------------


def test_hc1_empty_slot_passes_and_occupied_slot_fails():
    projection = yard(occupied("F1-31-2-1", gp(1)))

    assert check(projection, place("F1-31-3-1", gp(2))).ok
    assert codes(check(projection, place("F1-31-2-1", gp(2)))) == [HcCode.HC_1]


def test_hc1_own_reservation_does_not_excuse_an_occupied_slot():
    projection = yard(occupied("F1-31-2-1", gp(1), holder=7))

    result = check(projection, place("F1-31-2-1", gp(2), holder=7))

    assert messages(result) == ["Vi phạm HC-1: ô F1-31-2-1 đã có container."]


def test_hc2_supported_by_an_occupied_tier_passes():
    projection = yard(occupied("F1-31-2-1", gp(1)))

    assert check(projection, place("F1-31-2-2", gp(2))).ok
    assert check(projection, place("F1-31-2-2", gp(2), RESERVED, seq=1)).ok


def test_hc2_floating_slot_fails():
    result = check(yard(), place("F1-31-2-2", gp(1)))

    assert messages(result) == [
        "Vi phạm HC-2: ô dưới F1-31-2-1 đang trống, ô F1-31-2-2 sẽ lơ lửng.",
    ]


def test_hc2_reservation_on_a_leaving_container_fails():
    projection = yard(occupied("F1-31-2-1", gp(1), leaving=9))

    result = check(projection, place("F1-31-2-2", gp(2), RESERVED, seq=5))

    assert codes(result) == [HcCode.HC_2]


def test_hc3_up_to_the_tier_limit_passes():
    projection = yard(*(occupied(f"F1-31-2-{tier}", gp(tier)) for tier in (1, 2, 3)))

    assert check(projection, place("F1-31-2-4", gp(4))).ok


def test_hc3_above_the_tier_limit_fails():
    projection = hc.project(
        {"F1": replace(LAYOUTS["F1"], tier_limit=3)},
        [occupied(f"F1-31-2-{tier}", gp(tier)) for tier in (1, 2, 3)],
    )

    result = check(projection, place("F1-31-2-4", gp(4)))

    assert messages(result) == [
        "Vi phạm HC-3: tier 4 vượt giới hạn tier 3 của block F1.",
    ]


def test_hc3_above_the_number_of_tiers_fails():
    projection = yard(*(occupied(f"F1-31-2-{tier}", gp(tier)) for tier in (1, 2, 3, 4)))

    result = check(projection, place("F1-31-2-5", gp(5)))

    assert messages(result) == [
        "Vi phạm HC-3: tier 5 vượt giới hạn tier 4 của block F1.",
    ]


@pytest.mark.parametrize(
    ("block", "direction"),
    [("F1", EXPORT), ("F7", IMPORT), ("F11", EMPTY), ("F10", EXPORT), ("H11", EXPORT)],
)
def test_hc4_matching_direction_passes(block, direction):
    assert check(yard(), place(f"{block}-1-1-1", gp(1, direction))).ok


@pytest.mark.parametrize(
    ("block", "direction", "expected"),
    [
        ("F7", EXPORT, "Vi phạm HC-4: block F7 là khu nhập, không nhận hàng xuất."),
        ("F1", EMPTY, "Vi phạm HC-4: block F1 là khu xuất, không nhận hàng rỗng."),
        ("F11", IMPORT, "Vi phạm HC-4: block F11 là khu rỗng, không nhận hàng nhập."),
    ],
)
def test_hc4_wrong_direction_fails(block, direction, expected):
    result = check(yard(), place(f"{block}-1-1-1", gp(1, direction)))

    assert messages(result) == [expected]


def test_hc5_reefer_inside_the_reefer_zone_passes():
    assert check(yard(), place("H11-1-1-1", reefer(1))).ok
    assert check(yard(), place("H12-1-1-1", reefer(1, IMPORT))).ok


def test_hc5_reefer_outside_the_reefer_zone_fails():
    result = check(yard(), place("F5-31-2-1", reefer(1)))

    assert messages(result) == ["Vi phạm HC-5: block F5 không phải khu reefer."]


def test_hc5_one_reefer_too_many_for_the_plugs_fails():
    result = check(full_h11(), place("H11-30-3-1", reefer(1)))

    assert messages(result) == [
        "Vi phạm HC-5: block H11 chỉ có 150 ổ cắm reefer, sau thay đổi cần 151 ổ.",
    ]


def test_hc5_last_free_plug_passes():
    projection = hc.project(
        LAYOUTS,
        [
            claim
            for claim in full_h11().claims.values()
            if claim.slot != S("H11-25-6-1")
        ],
    )

    assert check(projection, place("H11-30-3-1", reefer(1))).ok


def test_hc5_gp_into_a_full_reefer_block_passes():
    assert check(full_h11(), place("H11-30-3-1", gp(1))).ok


def test_hc5_move_inside_the_block_uses_no_extra_plug():
    result = check(full_h11(), move("H11-1-1-1", "H11-30-3-1"))

    assert result.violations == ()
    assert result.orphaned == ()


def test_hc5_reefer_moved_in_from_another_block_needs_a_plug():
    projection = full_h11(occupied("H12-1-1-1", reefer(1)))

    result = check(projection, move("H12-1-1-1", "H11-30-3-1"))

    assert messages(result) == [
        "Vi phạm HC-5: block H11 chỉ có 150 ổ cắm reefer, sau thay đổi cần 151 ổ.",
    ]


def test_hc5_plugs_taken_by_reservations_of_other_reefers_fail():
    projection = yard(
        *(
            reserved(f"H11-{bay}-{row}-1", reefer(1000 + bay * 6 + row), seq=bay)
            for bay in range(1, 26)
            for row in range(1, 7)
        ),
    )

    result = check(projection, place("H11-30-3-1", reefer(1)))

    assert messages(result) == [
        "Vi phạm HC-5: block H11 chỉ có 150 ổ cắm reefer, sau thay đổi cần 151 ổ.",
    ]


def test_hc5_counts_the_occupant_and_the_new_reefer_when_hc1_fails():
    result = check(full_h11(), place("H11-1-1-1", reefer(1)))

    assert codes(result) == [HcCode.HC_1, HcCode.HC_5]


def test_hc6_dg_inside_the_dg_zone_passes():
    assert check(yard(), place("F10-1-1-1", dg(1, "3"))).ok
    assert check(yard(), place("H10-1-1-1", dg(1, "3", IMPORT))).ok


def test_hc6_dg_outside_the_dg_zone_fails():
    result = check(yard(), place("F1-1-1-1", dg(1, "3")))

    assert messages(result) == ["Vi phạm HC-6: block F1 không phải khu DG."]


def test_hc7_lists_every_conflicting_slot_once():
    projection = yard(
        occupied("F10-31-3-1", dg(2, "2.2")),
        occupied("F10-31-1-1", dg(3, "2.1")),
        occupied("F10-30-2-1", dg(4, "3")),  # cùng lớp
        occupied("F10-32-2-1", gp(5)),  # không phải DG
    )

    result = check(projection, place("F10-31-2-1", dg(1, "3")))

    assert messages(result) == [
        (
            "Vi phạm HC-7: container DG lớp 3 nằm sát container DG khác lớp ở ô "
            "F10-31-1-1 (lớp 2.1), F10-31-3-1 (lớp 2.2)."
        ),
    ]


def test_hc7_lists_conflicts_by_bay_row_tier_not_scan_order():
    # Thứ tự duyệt: row - 1 (F10-31-1-1) trước bay - 1 (F10-30-2-1).
    projection = yard(
        occupied("F10-31-1-1", dg(2, "2.1")),
        occupied("F10-30-2-1", dg(3, "2.2")),
    )

    result = check(projection, place("F10-31-2-1", dg(1, "3")))

    assert messages(result) == [
        (
            "Vi phạm HC-7: container DG lớp 3 nằm sát container DG khác lớp ở ô "
            "F10-30-2-1 (lớp 2.2), F10-31-1-1 (lớp 2.1)."
        ),
    ]


def test_hc7_counts_a_reserved_dg_neighbor():
    projection = yard(reserved("F10-31-3-1", dg(2, "2.1"), seq=1, holder=4))

    result = check(projection, place("F10-31-2-1", dg(1, "3")))

    assert codes(result) == [HcCode.HC_7]


def test_hc7_skips_the_containers_own_claims_and_flags_unknown_classes():
    # Lớp chưa rõ xem như khác mọi lớp; claim của chính container thì không so.
    own = dg(1, None)
    projection = yard(occupied("F10-31-2-1", own, leaving=7))
    change = place("F10-31-3-1", own, RESERVED, holder=7, seq=1)

    assert check(projection, change).ok

    with_other = yard(
        occupied("F10-31-2-1", own, leaving=7),
        occupied("F10-31-4-1", dg(2, None)),
    )
    assert messages(check(with_other, change)) == [
        (
            "Vi phạm HC-7: container DG lớp chưa rõ nằm sát container DG khác lớp "
            "ở ô F10-31-4-1 (lớp chưa rõ)."
        ),
    ]


def test_hc7_does_not_apply_to_a_non_dg_container():
    projection = yard(occupied("F10-31-3-1", dg(2, "2.1")))

    assert check(projection, place("F10-31-2-1", gp(1))).ok


def test_hc8_applies_to_the_moved_container():
    projection = yard(occupied("F1-31-2-1", gp(1, vgm_kg=31_000)))

    result = check(projection, move("F1-31-2-1", "F1-20-1-1"))

    assert messages(result) == [
        "Vi phạm HC-8: VGM 31.000 kg vượt mức tối đa 30.480 kg.",
    ]


def test_hc8_uses_the_given_maximum():
    change = place("F1-1-1-1", gp(1, vgm_kg=25_000))

    result = hc.check(yard(), change, max_vgm_kg=24_000)

    assert codes(result) == [HcCode.HC_8]


# ---------------------------------------------------------------------------
# Nhiều vi phạm, dời, chỉ xét phần thay đổi chạm tới.
# ---------------------------------------------------------------------------


def test_all_violations_are_reported_sorted_by_hc_number():
    projection = yard(occupied("F7-10-1-1", gp(9, IMPORT)))

    result = check(projection, place("F7-10-1-1", dg(1, "3", vgm_kg=31_000)))

    assert codes(result) == [HcCode.HC_1, HcCode.HC_4, HcCode.HC_6, HcCode.HC_8]
    for violation in result.violations:
        assert violation.message.startswith(f"Vi phạm {violation.code}: ")


def test_floating_reefer_above_the_limit_in_the_wrong_block():
    result = check(yard(), place("F7-10-1-6", reefer(1, vgm_kg=40_000)))

    assert messages(result) == [
        "Vi phạm HC-2: ô dưới F7-10-1-5 đang trống, ô F7-10-1-6 sẽ lơ lửng.",
        "Vi phạm HC-3: tier 6 vượt giới hạn tier 4 của block F7.",
        "Vi phạm HC-4: block F7 là khu nhập, không nhận hàng xuất.",
        "Vi phạm HC-5: block F7 không phải khu reefer.",
        "Vi phạm HC-8: VGM 40.000 kg vượt mức tối đa 30.480 kg.",
    ]


def test_dg_outside_the_zone_next_to_another_dg_reports_hc6_and_hc7():
    projection = yard(occupied("F1-31-1-1", dg(2, "2.1")))

    result = check(projection, place("F1-31-2-1", dg(1, "3")))

    assert codes(result) == [HcCode.HC_6, HcCode.HC_7]


def test_move_can_report_hc2_at_the_target_and_at_the_source():
    projection = yard(
        occupied("F1-31-2-1", gp(1)),
        occupied("F1-31-2-2", gp(2)),
    )

    result = check(projection, move("F1-31-2-1", "F1-20-1-2"))

    assert messages(result) == [
        "Vi phạm HC-2: ô dưới F1-20-1-1 đang trống, ô F1-20-1-2 sẽ lơ lửng.",
        "Vi phạm HC-2: bỏ trống ô F1-31-2-1 sẽ để container ở ô F1-31-2-2 lơ lửng.",
    ]


def test_move_onto_its_own_stack_sees_the_source_as_empty():
    projection = yard(occupied("F1-31-2-1", gp(1)))

    result = check(projection, move("F1-31-2-1", "F1-31-2-2"))

    assert messages(result) == [
        "Vi phạm HC-2: ô dưới F1-31-2-1 đang trống, ô F1-31-2-2 sẽ lơ lửng.",
    ]


def test_move_into_its_own_reservation_orphans_the_reservation_above_the_source():
    above = reserved("F1-31-2-2", gp(2), seq=4, holder=6)
    projection = yard(
        occupied("F1-31-2-1", gp(1), leaving=7),
        above,
        reserved("F1-31-3-1", gp(1), seq=3, holder=7),
    )
    change = move("F1-31-2-1", "F1-31-3-1", holder=7)

    result = check(projection, change)

    assert result.violations == ()
    assert result.orphaned == (above,)
    assert hc.apply(projection, change) == yard(
        above,
        occupied("F1-31-3-1", gp(1)),
    )


def test_move_into_another_orders_reservation_is_hc1():
    projection = yard(
        occupied("F1-31-2-1", gp(1), leaving=7),
        reserved("F1-31-3-1", gp(5), seq=3, holder=8),
    )

    result = check(projection, move("F1-31-2-1", "F1-31-3-1", holder=7))

    assert messages(result) == [
        "Vi phạm HC-1: ô F1-31-3-1 đang giữ chỗ cho lệnh khác.",
    ]


def test_move_into_an_occupied_slot_is_hc1_and_apply_refuses_it():
    projection = yard(occupied("F1-31-2-1", gp(1)), occupied("F1-31-3-1", gp(2)))
    change = move("F1-31-2-1", "F1-31-3-1")

    assert messages(check(projection, change)) == [
        "Vi phạm HC-1: ô F1-31-3-1 đã có container.",
    ]
    with pytest.raises(ValueError, match=re.escape("Ô F1-31-3-1 đã có claim (HC-1)")):
        hc.apply(projection, change)


def test_move_reports_violations_sorted_by_hc_number():
    # Ô đích được xét trước (HC-8), ô nguồn sau (HC-2): kết quả vẫn sắp theo số HC.
    projection = yard(
        occupied("F1-31-2-1", gp(1, vgm_kg=31_000)),
        occupied("F1-31-2-2", gp(2)),
    )

    result = check(projection, move("F1-31-2-1", "F1-20-1-1"))

    assert codes(result) == [HcCode.HC_2, HcCode.HC_8]


def test_move_keeps_the_kind_and_seq_of_a_reservation():
    projection = yard(
        reserved("F1-31-2-1", gp(1), seq=3, holder=4),
        reserved("F1-30-1-1", gp(2), seq=5, holder=6),
    )
    change = move("F1-30-1-1", "F1-31-2-2")

    assert check(projection, change).violations == ()
    moved = hc.apply(projection, change).claims[S("F1-31-2-2")]
    assert moved.kind == RESERVED
    assert moved.seq == 5  # noqa: PLR2004
    assert moved == reserved("F1-31-2-2", gp(2), seq=5, holder=6)


def test_removing_a_reservation_orphans_the_reservation_above():
    above = reserved("F1-31-2-2", gp(2), seq=4, holder=6)
    projection = yard(reserved("F1-31-2-1", gp(1), seq=3, holder=5), above)

    result = check(projection, Remove(S("F1-31-2-1")))

    assert result.ok
    assert result.orphaned == (above,)


def test_remove_with_nothing_above_passes():
    result = check(yard(occupied("F1-31-2-1", gp(1))), Remove(S("F1-31-2-1")))

    assert result.violations == ()
    assert result.orphaned == ()


def test_remove_orphans_only_the_reservation_directly_above():
    tier_2 = reserved("F1-31-2-2", gp(2), seq=4, holder=6)
    tier_3 = reserved("F1-31-2-3", gp(3), seq=5, holder=7)
    projection = yard(occupied("F1-31-2-1", gp(1)), tier_2, tier_3)

    result = check(projection, Remove(S("F1-31-2-1")))

    assert result.violations == ()
    assert result.orphaned == (tier_2,)


def test_rests_on_is_the_holder_of_the_reservation_directly_below():
    projection = yard(
        occupied("F1-31-2-1", gp(1)),
        reserved("F1-31-2-2", gp(2), seq=4, holder=6),
        reserved("F1-32-2-1", gp(3), seq=5, holder=7),
    )

    assert hc.rests_on(projection, S("F1-31-2-3")) == (6,)
    # Ô dưới là OCCUPIED, ô dưới trống, hay tier 1: không tựa lên lệnh nào.
    assert hc.rests_on(projection, S("F1-31-2-2")) == ()
    assert hc.rests_on(projection, S("F1-33-2-2")) == ()
    assert hc.rests_on(projection, S("F1-32-2-1")) == ()


def test_buried_under_lists_occupied_claims_above_in_the_same_stack():
    projection = yard(
        occupied("F1-31-2-1", gp(1)),
        occupied("F1-31-2-3", gp(3)),
        occupied("F1-31-2-2", gp(2), leaving=9),
        reserved("F1-31-2-4", gp(4), seq=4, holder=6),
        occupied("F1-31-3-2", gp(5)),
        occupied("F1-32-2-2", gp(7)),
    )

    # Cùng block, bay, row, tier cao hơn; RESERVED không tính; sắp theo tier.
    assert hc.buried_under(projection, S("F1-31-2-1")) == (
        S("F1-31-2-2"),
        S("F1-31-2-3"),
    )
    assert hc.buried_under(projection, S("F1-31-2-3")) == ()
    assert hc.buried_under(projection, S("F1-31-3-1")) == (S("F1-31-3-2"),)


def test_tier_99_has_no_slot_above_or_neighbor_beyond_the_bound():
    assert check(yard(occupied("F1-1-1-99", gp(1))), Remove(S("F1-1-1-99"))).ok

    result = check(yard(), place("F10-1-1-99", dg(1, "3")))

    assert codes(result) == [HcCode.HC_2, HcCode.HC_3]


def test_existing_violations_elsewhere_do_not_fail_an_unrelated_change():
    projection = full_h11(
        occupied("H11-30-3-1", reefer(1)),  # H11: 151 reefer cho 150 ổ
        occupied("F1-25-1-3", gp(2)),  # lơ lửng
        occupied("F5-10-1-1", dg(3, "2.1")),  # DG ngoài khu DG
        occupied("F1-31-1-1", gp(4, IMPORT)),  # sai hướng hàng, sát ô đích
    )

    assert check(projection, place("F1-31-2-1", gp(5))).ok
    assert check(projection, place("H11-31-3-1", gp(6))).ok


# ---------------------------------------------------------------------------
# project, apply, slot_error.
# ---------------------------------------------------------------------------


def test_project_rejects_two_claims_on_one_slot():
    with pytest.raises(ValueError, match=re.escape("Hai claim cùng ô F1-31-2-1.")):
        yard(occupied("F1-31-2-1", gp(1)), reserved("F1-31-2-1", gp(2), seq=1))


def test_project_rejects_a_claim_in_an_unknown_block():
    with pytest.raises(ValueError, match="thuộc block F5, không có trong bãi dự kiến"):
        hc.project({"F1": LAYOUTS["F1"]}, [occupied("F5-1-1-1", gp(1))])


def test_project_copies_its_inputs_and_is_read_only():
    blocks = {"F1": LAYOUTS["F1"]}
    claims = [occupied("F1-1-1-1", gp(1))]
    projection = hc.project(blocks, claims)

    blocks["F2"] = LAYOUTS["F2"]
    claims.append(occupied("F1-2-1-1", gp(2)))

    assert set(projection.blocks) == {"F1"}
    assert list(projection.claims) == [S("F1-1-1-1")]
    with pytest.raises(TypeError):
        projection.claims[S("F1-3-1-1")] = claims[0]  # type: ignore[index]


@pytest.mark.parametrize("factory", [Claim, Place])
def test_reserved_without_seq_is_a_caller_error(factory):
    with pytest.raises(ValueError, match="RESERVED phải có seq"):
        factory(S("F1-1-1-1"), gp(1), RESERVED)


def test_move_to_its_own_source_is_a_caller_error():
    with pytest.raises(ValueError, match=re.escape("Ô đích trùng ô nguồn F1-1-1-1.")):
        move("F1-1-1-1", "F1-1-1-1")


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("F1-38-6-4", None),
        ("F1-1-1-9", None),  # tier vượt là HC-3, không phải lỗi ô
        ("F1-39-1-1", "Ô F1-39-1-1 nằm ngoài block F1 (block có 38 bay, 6 row)."),
        ("F1-1-7-1", "Ô F1-1-7-1 nằm ngoài block F1 (block có 38 bay, 6 row)."),
        ("Z9-1-1-1", "Block Z9 không có trong bãi."),
    ],
)
def test_slot_error(code, expected):
    assert hc.slot_error(yard(), S(code)) == expected


def test_slot_error_for_a_block_missing_from_the_projection():
    projection = hc.project({"F1": LAYOUTS["F1"]}, [])

    assert hc.slot_error(projection, S("F5-1-1-1")) == "Block F5 không có trong bãi."


CALLER_ERRORS = [
    (place("F1-39-1-1", gp(1)), "Ô F1-39-1-1 nằm ngoài block F1"),
    (place("F1-1-7-1", gp(1)), "Ô F1-1-7-1 nằm ngoài block F1"),
    (place("Z9-1-1-1", gp(1)), "Block Z9 không có trong bãi."),
    (move("F1-1-1-1", "F1-2-1-1"), "Ô F1-1-1-1 không có claim nào để dời."),
    (move("Z9-1-1-1", "F1-2-1-1"), "Block Z9 không có trong bãi."),
    (move("F1-31-2-1", "F1-39-1-1"), "Ô F1-39-1-1 nằm ngoài block F1"),
    (Remove(S("F1-1-1-1")), "Ô F1-1-1-1 không có claim nào để nhấc."),
    (Remove(S("Z9-1-1-1")), "Block Z9 không có trong bãi."),
]


@pytest.mark.parametrize(("change", "expected"), CALLER_ERRORS)
def test_check_raises_on_caller_errors(change, expected):
    projection = yard(occupied("F1-31-2-1", gp(1)))

    with pytest.raises(ValueError, match=re.escape(expected)):
        check(projection, change)


@pytest.mark.parametrize(("change", "expected"), CALLER_ERRORS)
def test_apply_raises_on_caller_errors(change, expected):
    projection = yard(occupied("F1-31-2-1", gp(1)))

    with pytest.raises(ValueError, match=re.escape(expected)):
        hc.apply(projection, change)


def test_apply_refuses_a_second_claim_on_an_occupied_slot():
    projection = yard(occupied("F1-31-2-1", gp(1)))

    with pytest.raises(ValueError, match=re.escape("Ô F1-31-2-1 đã có claim (HC-1)")):
        hc.apply(projection, place("F1-31-2-1", gp(2)))


def test_apply_place_move_and_remove():
    first = occupied("F1-31-2-1", gp(1), leaving=9)
    projection = yard(first)

    placed = hc.apply(projection, place("F1-31-3-1", gp(2), RESERVED, holder=4, seq=8))
    assert placed == yard(first, reserved("F1-31-3-1", gp(2), seq=8, holder=4))

    moved = hc.apply(projection, move("F1-31-2-1", "F1-20-1-1"))
    assert moved == yard(occupied("F1-20-1-1", gp(1)))

    removed = hc.apply(projection, Remove(S("F1-31-2-1")))
    assert removed == yard()


def test_check_and_apply_are_deterministic_and_leave_the_input_untouched():
    projection = yard(
        occupied("F10-31-2-1", dg(1, "3")),
        reserved("F10-31-2-2", dg(2, "2.1"), seq=4, holder=6),
        occupied("F10-31-4-1", dg(3, "2.2")),
    )
    blocks_before = dict(projection.blocks)
    claims_before = dict(projection.claims)
    change = move("F10-31-2-1", "F10-31-3-1")

    first = check(projection, change)
    second = check(projection, change)
    hc.apply(projection, change)

    assert first == second
    assert codes(first) == [HcCode.HC_7]
    assert first.orphaned == (claims_before[S("F10-31-2-2")],)
    assert dict(projection.blocks) == blocks_before
    assert dict(projection.claims) == claims_before


# ---------------------------------------------------------------------------
# `check_sequence`: chuỗi thay đổi có thứ tự (chuỗi đảo chuyển, story 5.6).
# ---------------------------------------------------------------------------


def _stack_of_three() -> hc.Projection:
    """F1-31-2: container 1 (tier 1), 2 (tier 2), 3 (tier 3)."""
    return yard(
        occupied("F1-31-2-1", gp(1)),
        occupied("F1-31-2-2", gp(2)),
        occupied("F1-31-2-3", gp(3)),
    )


def sequence(projection: hc.Projection, *changes: hc.Change):
    return hc.check_sequence(projection, changes, max_vgm_kg=MAX_VGM_KG)


def test_check_sequence_accepts_steps_that_are_valid_one_after_another():
    """Bước 2 chỉ đạt sau bước 1 (dời từ trên xuống, HC-2): bước sau được kiểm trên
    bãi đã cộng dồn bước trước."""
    projection = _stack_of_three()
    top_down = (move("F1-31-2-3", "F1-31-1-1"), move("F1-31-2-2", "F1-31-3-1"))

    assert sequence(projection, *top_down) is None
    # Từng bước riêng lẻ trên bãi gốc: bước 2 vi phạm.
    assert codes(check(projection, top_down[1])) == [HcCode.HC_2]


def test_check_sequence_returns_the_first_violating_step():
    projection = _stack_of_three()
    steps = (
        move("F1-31-2-3", "F1-31-1-1"),
        move("F1-31-2-1", "F1-31-3-1"),
        move("F1-31-2-2", "F1-31-4-1"),
    )

    found = sequence(projection, *steps)

    assert found is not None
    assert found.index == 1
    assert found.change == steps[1]
    assert [violation.code for violation in found.violations] == [HcCode.HC_2]
    assert (
        found.violations == check(hc.apply(projection, steps[0]), steps[1]).violations
    )


def test_check_sequence_stops_at_the_first_step_and_ignores_the_rest():
    projection = _stack_of_three()
    first = move("F1-31-2-2", "F1-31-1-1")

    found = sequence(projection, first, move("F1-31-2-3", "F1-31-3-1"))

    assert found is not None
    assert found.index == 0
    assert found.change == first


def test_check_sequence_of_no_steps_passes_and_leaves_the_input_untouched():
    projection = _stack_of_three()
    claims_before = dict(projection.claims)

    assert sequence(projection) is None
    assert sequence(projection, move("F1-31-2-3", "F1-31-1-1")) is None
    assert dict(projection.claims) == claims_before


def test_check_sequence_caller_error_is_a_value_error():
    projection = _stack_of_three()

    with pytest.raises(ValueError, match="F1-20-1-1"):
        sequence(
            projection,
            move("F1-31-2-3", "F1-31-1-1"),
            move("F1-20-1-1", "F1-31-3-1"),
        )
