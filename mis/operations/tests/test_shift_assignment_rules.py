"""Story 4.1 phần A: luật phân công ca (`operations/rules/shift_assignment.py`, Python
thuần): lỗi 422 theo trường, câu 409, nhãn block của header cabin, nội dung nhật ký."""

# Nhãn block dùng gạch nối en (U+2013), đúng nhãn hàm trả.
# ruff: noqa: RUF001

from __future__ import annotations

from datetime import date

import pytest

from mis.catalog.rules.equipment import EquipmentType
from mis.common.roles import Role
from mis.common.rules.shifts import Shift
from mis.operations.rules import shift_assignment as rules


@pytest.mark.parametrize(
    ("codes", "label"),
    [
        ((), ""),
        (("F5",), "F5"),
        (("F5", "F6"), "F5–F6"),
        (("F5", "F6", "F7"), "F5–F7"),
        (("F5", "F7"), "F5, F7"),
        (("F5", "F6", "F8"), "F5–F6, F8"),
        # Khác hàng thì không gộp, kể cả F12 với H1 đứng liền trên sơ đồ.
        (("F12", "H1"), "F12, H1"),
        (("F5", "H5", "H6"), "F5, H5–H6"),
        # Theo vị trí trên sơ đồ, không theo thứ tự gửi; mã trùng tính một lần.
        (("F10", "F9", "F2", "F9"), "F2, F9–F10"),
    ],
)
def test_blocks_label(codes: tuple[str, ...], label: str):
    assert rules.blocks_label(codes) == label


def test_blocks_label_uses_an_en_dash():
    assert rules.blocks_label(["F5", "F6"]) == "F5–F6"


def test_blocks_label_rejects_unknown_codes():
    with pytest.raises(ValueError, match="Mã block"):
        rules.blocks_label(["Z1"])


def test_valid_assignment_has_no_errors():
    assert (
        rules.check_assignment(
            user_role=Role.RTG_OPERATOR,
            rtg=("RTG-07", EquipmentType.RTG),
            shift_ended=False,
        )
        == {}
    )


@pytest.mark.parametrize(
    ("user_role", "message"),
    [
        (None, "Không có tài khoản này."),
        (Role.GATE, "Tài khoản này không phải Lái RTG."),
        (Role.DISPATCHER_ADMIN, "Tài khoản này không phải Lái RTG."),
    ],
)
def test_user_must_be_an_rtg_operator(user_role: Role | None, message: str):
    errors = rules.check_assignment(
        user_role=user_role,
        rtg=("RTG-07", EquipmentType.RTG),
        shift_ended=False,
    )

    assert errors == {"user_id": [message]}


def test_equipment_must_exist_and_be_an_rtg():
    missing = rules.check_assignment(
        user_role=Role.RTG_OPERATOR,
        rtg=None,
        shift_ended=False,
    )
    sts = rules.check_assignment(
        user_role=Role.RTG_OPERATOR,
        rtg=("STS-01", EquipmentType.STS),
        shift_ended=False,
    )

    assert missing == {"rtg_code": ["Không có RTG mang mã này."]}
    assert sts == {"rtg_code": ["STS-01 không phải RTG."]}


def test_every_field_error_is_reported_at_once():
    errors = rules.check_assignment(
        user_role=Role.GATE,
        rtg=None,
        shift_ended=True,
    )

    assert errors == {
        "user_id": ["Tài khoản này không phải Lái RTG."],
        "rtg_code": ["Không có RTG mang mã này."],
        "date": ["Không gán cho ca đã qua."],
    }


def test_taken_messages_name_the_holder():
    assert (
        rules.rtg_taken_message(
            "RTG-07",
            "Nguyễn Thanh Trúc",
            date(2026, 11, 29),
            Shift.DAY,
        )
        == "RTG-07 đã có Nguyễn Thanh Trúc trong Ca ngày 29/11/2026."
    )
    assert (
        rules.user_taken_message("Nguyễn Thanh Trúc", "RTG-03")
        == "Nguyễn Thanh Trúc đã được gán RTG-03 trong ca đó."
    )


def test_audit_content_has_no_personal_name():
    after = rules.assignment_audit(
        rtg_code="RTG-07",
        user_id=12,
        username="rtg001",
        day=date(2026, 11, 29),
        shift=Shift.NIGHT,
    )

    assert after == {
        "rtg_code": "RTG-07",
        "user_id": 12,
        "username": "rtg001",
        "date": "2026-11-29",
        "shift": "NIGHT",
    }
    assert (
        rules.assignment_code("RTG-07", date(2026, 11, 29), Shift.NIGHT)
        == "RTG-07 2026-11-29 NIGHT"
    )
