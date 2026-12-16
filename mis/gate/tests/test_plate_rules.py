"""Luật so biển số trên ảnh với biển số đã nhập (`mis/gate/rules/plates.py`)."""

from __future__ import annotations

import pytest

from mis.gate.rules import plates as rules
from mis.gate.rules.plates import PlateCheckStatus
from mis.gate.rules.plates import PlateRead

SURE = 0.99
UNSURE = 0.6
TYPED = "51C-123.45"


def seen(text: str, confidence: float = SURE, **unsure: float) -> PlateRead:
    """Một lần đọc: mọi ký tự chắc `confidence`, trừ các vị trí `p<số>=<độ chắc>`."""
    scores = [confidence] * len(text)
    for position, score in unsure.items():
        scores[int(position[1:])] = score
    return PlateRead(text, tuple(scores))


def compare(*reads: PlateRead, typed: str = TYPED) -> rules.PlateCheck:
    return rules.compare(typed, reads)


@pytest.mark.parametrize(
    ("typed", "read"),
    [
        ("51C-123.45", "51C12345"),
        ("51c 123 45", "51C12345"),
        ("60C-1234", "6OCI234"),  # O/0 và I/1
        ("51C-568.25", "SIC5GB2S"),  # S/5, I/1, G/6, B/8
        ("29LĐ-123.45", "29LD12345"),
    ],
)
@pytest.mark.parametrize("confidence", [SURE, UNSURE])
def test_the_same_plate_matches_whatever_the_writing(typed, read, confidence):
    check = compare(seen(read, confidence), typed=typed)

    assert check == rules.PlateCheck(PlateCheckStatus.MATCH)
    assert not check.blocks


def test_one_matching_read_among_many_is_enough():
    """Ảnh cổng có cả xe phía sau."""
    check = compare(seen("29A99999"), seen("51C12345", UNSURE))

    assert check.status is PlateCheckStatus.MATCH


def test_one_character_the_reader_was_unsure_of_may_differ():
    """Một vết bẩn che số 3: máy đoán là 8."""
    assert compare(seen("51C12845", p5=UNSURE)).status is PlateCheckStatus.MATCH


@pytest.mark.parametrize(
    "read",
    [
        seen("51C12845", p2=UNSURE),  # ký tự lệch là ký tự đọc rõ
        seen("51C12885", UNSURE),  # lệch hai ký tự
        seen("51C1234", UNSURE),  # biển bốn số là xe khác
        seen("51CC12345", UNSURE),
    ],
)
def test_any_other_difference_is_not_the_typed_plate(read):
    assert compare(read).status is PlateCheckStatus.NOT_FOUND


def test_a_sure_read_one_character_off_is_another_plate():
    """GATE gõ nhầm một số: ảnh rõ thì phải báo."""
    check = compare(seen("51C12346"))

    assert check == rules.PlateCheck(PlateCheckStatus.MISMATCH, ("51C-123.46",))
    assert check.blocks


def test_an_unsure_read_does_not_hide_a_sure_one():
    blurred, sharp = seen("51C12346", p7=UNSURE), seen("51C12346")

    assert compare(blurred).status is PlateCheckStatus.MATCH
    assert compare(blurred, sharp).status is PlateCheckStatus.MISMATCH
    assert compare(sharp, blurred).status is PlateCheckStatus.MISMATCH


def test_every_sure_plate_is_named_once():
    check = compare(seen("29A99999"), seen("60C1234"), seen("29A99999", 0.95))

    assert check.seen == ("29A-999.99", "60C-1234")
    assert rules.problem(check) == (
        "Biển số trong ảnh là 29A-999.99, 60C-1234, khác biển số đã nhập. Chụp lại "
        "hoặc sửa biển số, hoặc chọn lý do để cho qua."
    )


@pytest.mark.parametrize(
    "reads",
    [
        (),
        (seen("29A99999", p0=UNSURE),),  # thấy biển mà không đọc rõ
        (seen("HINO"),),  # chữ khác trên xe
    ],
)
def test_nothing_readable_is_not_found(reads):
    check = compare(*reads)

    assert check == rules.PlateCheck(PlateCheckStatus.NOT_FOUND)
    assert check.blocks
    assert rules.problem(check) == rules.NOT_FOUND_MESSAGE


@pytest.mark.parametrize(
    ("reason", "named"),
    [
        ("Máy đọc nhầm 51c 12345", True),
        ("Biển thật là 51C-I23.45", True),
        ("Biển số bẩn, đã nhìn tận xe lúc 5 giờ 15", False),
    ],
)
def test_a_reason_naming_a_plate_is_found(reason, named):
    assert rules.named_in(reason, ["29A-999.99", TYPED]) is named


def test_unavailable_does_not_block():
    assert not rules.UNAVAILABLE.blocks


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("51C12345", "51C-123.45"),
        ("6OC1234", "60C-1234"),
        ("29LD12345", "29LD-123.45"),
        ("ABCDEFGH", "ABCDEFGH"),
    ],
)
def test_display_writes_plates_the_vietnamese_way(text, shown):
    assert rules.display(text) == shown
