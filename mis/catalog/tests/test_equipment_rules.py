"""Luật thiết bị (`catalog/rules/equipment.py`, story 2.2): Python thuần, không CSDL.

- Mã: bỏ khoảng trắng đầu/cuối, viết hoa; chữ hoa, số, `-`, 2-20 ký tự.
- Thứ tự danh sách: STS trước RTG, trong mỗi loại theo mã.
- Gán block: mã không có, kế hoạch (block đổi RTG, RTG đổi tập block, trước/sau).
- Trước/sau của nhật ký.
"""

from __future__ import annotations

import pytest

from mis.catalog.rules import equipment as rules
from mis.catalog.rules.equipment import EquipmentStatus
from mis.catalog.rules.equipment import EquipmentType
from mis.catalog.rules.equipment import NewEquipment
from mis.catalog.rules.layout import BLOCK_CODES

# Câu hiển thị dưới ô (chép nguyên văn).
CODE_INVALID = (
    "Mã thiết bị dài 2 đến 20 ký tự, chỉ gồm chữ không dấu, số và dấu gạch ngang "
    "(vd. QC15, RTG-07)."
)


# ---------------------------------------------------------------------------
# Mã thiết bị.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        ("rtg-07", "RTG-07"),
        ("  Qc15 ", "QC15"),
        ("\tRTG-07\n", "RTG-07"),
        ("RTG-07", "RTG-07"),
        ("", ""),
        ("   ", ""),
        # Ký tự ngoài ASCII không viết hoa: "ß".upper() là "SS", sẽ thành mã hợp lệ.
        ("rtgß", "rtgß"),
        ("ﬀ7", "ﬀ7"),
    ],
)
def test_clean_code_strips_and_uppercases_ascii(raw, cleaned):
    assert rules.clean_code(raw) == cleaned


@pytest.mark.parametrize(
    "code",
    ["QC15", "RTG-07", "R7", "A" * 20, "12", "--", "STS-QC-21"],
)
def test_valid_codes(code):
    assert rules.check_code(code) == []
    assert rules.is_code(code)


@pytest.mark.parametrize(
    ("code", "problems"),
    [
        ("", ["Bắt buộc nhập."]),
        ("R", [CODE_INVALID]),
        ("A" * 21, [CODE_INVALID]),
        ("RTG 07", [CODE_INVALID]),
        ("RTG_07", [CODE_INVALID]),
        ("RTG#7", [CODE_INVALID]),
        ("RTGĐ", [CODE_INVALID]),
        ("rtg-07", [CODE_INVALID]),
        ("RTG-07\n", [CODE_INVALID]),
        ("RTG\x0007", [CODE_INVALID]),
    ],
    ids=[
        "rong",
        "mot-ky-tu",
        "qua-20",
        "dau-cach-giua",
        "gach-duoi",
        "ky-tu-la",
        "co-dau",
        "chu-thuong-chua-lam-sach",
        "xuong-dong",
        "nul",
    ],
)
def test_invalid_codes(code, problems):
    assert rules.check_code(code) == problems
    assert not rules.is_code(code)


# U+FF32 U+FF17: "R7" chữ toàn khổ (fullwidth).
@pytest.mark.parametrize("raw", ["rtgß", "ﬀ7", chr(0xFF32) + chr(0xFF17)])
def test_non_ascii_never_becomes_a_valid_code(raw):
    assert rules.check_code(rules.clean_code(raw)) == [CODE_INVALID]


# ---------------------------------------------------------------------------
# Thứ tự danh sách và block.
# ---------------------------------------------------------------------------


def test_list_order_puts_sts_before_rtg_then_sorts_by_code():
    rows = [
        (EquipmentType.RTG, "RTG-08"),
        (EquipmentType.STS, "QC21"),
        (EquipmentType.RTG, "RTG-07"),
        (EquipmentType.STS, "QC15"),
    ]

    assert sorted(rows, key=lambda row: rules.list_order(*row)) == [
        (EquipmentType.STS, "QC15"),
        (EquipmentType.STS, "QC21"),
        (EquipmentType.RTG, "RTG-07"),
        (EquipmentType.RTG, "RTG-08"),
    ]


def test_sorted_blocks_follow_the_map_and_drop_duplicates():
    assert rules.sorted_blocks(["H1", "F10", "F2", "F2", "F1"]) == (
        "F1",
        "F2",
        "F10",
        "H1",
    )


def test_chosen_blocks_drop_duplicates_and_keep_the_order():
    assert rules.chosen_blocks(["F6", "F5", "F6"]) == ("F6", "F5")
    assert rules.chosen_blocks([]) == ()


def test_unknown_blocks_name_every_missing_code_in_order():
    assert rules.unknown_blocks(["F5", "Z9", "f6", "F13"], BLOCK_CODES) == {
        "blocks": ["Bãi không có block Z9, f6, F13."],
    }
    assert rules.unknown_blocks(["F5", "H12"], BLOCK_CODES) == {}
    assert rules.unknown_blocks([], []) == {}
    # Mã thuộc 24 mã nhưng bãi chưa có block đó.
    assert rules.unknown_blocks(["F5"], ["F1"]) == {
        "blocks": ["Bãi không có block F5."],
    }


def test_unknown_blocks_name_at_most_five_codes():
    """Thân lỗi không lớn theo thân yêu cầu: chỉ nêu 5 mã sai đầu tiên, kèm "…"."""
    five = [f"Z{n}" for n in range(1, 6)]
    many = [f"Z{n}" for n in range(1, 101)]

    assert rules.unknown_blocks(five, BLOCK_CODES) == {
        "blocks": ["Bãi không có block Z1, Z2, Z3, Z4, Z5."],
    }
    assert rules.unknown_blocks(many, BLOCK_CODES) == {
        "blocks": ["Bãi không có block Z1, Z2, Z3, Z4, Z5, …"],
    }


# ---------------------------------------------------------------------------
# Kế hoạch gán block.
# ---------------------------------------------------------------------------


def owners(**assigned: str) -> dict[str, str | None]:
    """RTG phụ trách của 24 block: mặc định chưa có, `assigned` là mã block -> RTG."""
    return {code: assigned.get(code) for code in BLOCK_CODES}


def test_assigning_free_blocks():
    plan = rules.plan_assignment("RTG-07", ["F6", "F5"], owners())

    assert plan.moves == {"F5": "RTG-07", "F6": "RTG-07"}
    assert plan.rtg_blocks == {"RTG-07": ((), ("F5", "F6"))}
    assert not plan.is_empty


def test_taking_a_block_from_another_rtg_changes_both_sets():
    plan = rules.plan_assignment(
        "RTG-08",
        ["F6"],
        owners(F5="RTG-07", F6="RTG-07"),
    )

    assert plan.moves == {"F6": "RTG-08"}
    assert plan.rtg_blocks == {
        "RTG-07": (("F5", "F6"), ("F5",)),
        "RTG-08": ((), ("F6",)),
    }


def test_an_empty_set_unassigns_every_block_of_the_rtg():
    plan = rules.plan_assignment("RTG-07", [], owners(F5="RTG-07", H1="RTG-07"))

    assert plan.moves == {"F5": None, "H1": None}
    assert plan.rtg_blocks == {"RTG-07": (("F5", "H1"), ())}


def test_replacing_the_set_moves_only_the_difference():
    plan = rules.plan_assignment(
        "RTG-07",
        ["F6", "F7", "F8"],
        owners(F5="RTG-07", F6="RTG-07", F8="RTG-09"),
    )

    assert plan.moves == {"F5": None, "F7": "RTG-07", "F8": "RTG-07"}
    assert plan.rtg_blocks == {
        "RTG-07": (("F5", "F6"), ("F6", "F7", "F8")),
        "RTG-09": (("F8",), ()),
    }


def test_the_same_set_is_an_empty_plan():
    plan = rules.plan_assignment(
        "RTG-07",
        ["F6", "F5", "F5"],
        owners(F5="RTG-07", F6="RTG-07", F7="RTG-08"),
    )

    assert plan.moves == {}
    assert plan.rtg_blocks == {}
    assert plan.is_empty


def test_other_rtgs_blocks_are_untouched():
    plan = rules.plan_assignment(
        "RTG-07",
        ["F5"],
        owners(F6="RTG-08", H12="RTG-09"),
    )

    assert plan.moves == {"F5": "RTG-07"}
    assert set(plan.rtg_blocks) == {"RTG-07"}


def test_plan_works_with_any_rtg_key():
    """Services dùng id của RTG làm khóa."""
    by_id: dict[str, int | None] = dict.fromkeys(BLOCK_CODES)
    by_id["F6"] = 7

    plan = rules.plan_assignment(8, ["F6"], by_id)

    assert plan.moves == {"F6": 8}
    assert plan.rtg_blocks == {7: (("F6",), ()), 8: ((), ("F6",))}


def test_codes_missing_from_owners_are_ignored():
    plan = rules.plan_assignment("RTG-07", ["Z9", "F5"], owners())

    assert plan.moves == {"F5": "RTG-07"}


# ---------------------------------------------------------------------------
# Nhật ký.
# ---------------------------------------------------------------------------


def test_audit_values():
    assert rules.creation_audit(
        NewEquipment(code="RTG-07", type=EquipmentType.RTG),
        EquipmentStatus.ACTIVE,
    ) == {"code": "RTG-07", "type": "RTG", "status": "ACTIVE"}
    assert rules.code_audit("RTG-07", "RTG-70") == (
        {"code": "RTG-07"},
        {"code": "RTG-70"},
    )
    assert rules.status_audit(
        EquipmentStatus.ACTIVE,
        EquipmentStatus.MAINTENANCE,
    ) == ({"status": "ACTIVE"}, {"status": "MAINTENANCE"})
    assert rules.blocks_audit(("F5",), ("F5", "F6")) == (
        {"blocks": ["F5"]},
        {"blocks": ["F5", "F6"]},
    )


def test_already_in_status_messages_name_the_equipment():
    assert (
        rules.ALREADY_IN_STATUS[EquipmentStatus.MAINTENANCE].format(code="RTG-07")
        == "RTG-07 đang bảo trì."
    )
    assert (
        rules.ALREADY_IN_STATUS[EquipmentStatus.ACTIVE].format(code="QC15")
        == "QC15 đang hoạt động."
    )
    assert set(rules.ALREADY_IN_STATUS) == set(EquipmentStatus)
