"""Luật của phân công RTG theo ca (ShiftAssignment; story 4.1 phần A, FR-23, UX-DR51).

- `check_assignment`: lỗi 422 theo trường của một lần gán (người không phải Lái RTG,
  RTG không có hay không phải RTG, ca đã kết thúc). RTG đang bảo trì vẫn gán được.
- Câu 409 `SHIFT_TAKEN` khi ca đã có phân công trùng RTG hoặc trùng người
  (`rtg_taken_message`, `user_taken_message`).
- `blocks_label`: nhãn các block RTG phụ trách cho header cabin ("F5–F6").
- Nội dung nhật ký kiểm toán của gán và bỏ gán.

Ca làm việc (giờ bắt đầu, kết thúc, ca hiện tại) ở `common/rules/shifts.py`.

Python thuần: không import django.
"""  # noqa: RUF002 (gạch nối khoảng block, đúng nhãn hàm trả)

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from mis.catalog.rules.equipment import EquipmentType
from mis.catalog.rules.equipment import sorted_blocks
from mis.common.roles import Role
from mis.common.rules.shifts import shift_title

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import date

    from mis.common.rules.shifts import Shift

type FieldErrors = dict[str, list[str]]

# Tên trường của API.
USER_ID = "user_id"
RTG_CODE = "rtg_code"
DATE = "date"

USER_NOT_FOUND = "Không có tài khoản này."
USER_NOT_RTG_OPERATOR = "Tài khoản này không phải Lái RTG."
RTG_NOT_FOUND = "Không có RTG mang mã này."
NOT_AN_RTG = "{code} không phải RTG."
SHIFT_PAST = "Không gán cho ca đã qua."
RTG_TAKEN = "{rtg} đã có {user} trong {shift}."
USER_TAKEN = "{user} đã được gán {rtg} trong ca đó."
REMOVE_SHIFT_ENDED = "Ca này đã kết thúc. Không bỏ gán được."

# Nối hai đầu một dải block liền nhau: gạch nối en (U+2013), như nhãn của UX.
RANGE_DASH = "–"  # noqa: RUF001 (gạch nối khoảng block)
LABEL_SEPARATOR = ", "


@dataclass(frozen=True, slots=True)
class NewShiftAssignment:
    """Một lần gán: người (`user_id`), RTG (mã, không phân biệt hoa thường), ngày bắt
    đầu ca theo giờ địa phương và ca."""

    user_id: int
    rtg_code: str
    date: date
    shift: Shift


def check_assignment(
    *,
    user_role: Role | None,
    rtg: tuple[str, EquipmentType] | None,
    shift_ended: bool,
) -> FieldErrors:
    """Lỗi 422 theo trường của một lần gán; rỗng là hợp lệ.

    - `user_role`: vai trò của tài khoản `user_id`, None khi không có tài khoản;
    - `rtg`: (mã, loại) của thiết bị `rtg_code`, None khi không có thiết bị;
    - `shift_ended`: ca (ngày, ca) đã kết thúc lúc gán.
    Thiết bị đang bảo trì không bị từ chối.
    """
    errors: FieldErrors = {}
    if user_role is None:
        errors[USER_ID] = [USER_NOT_FOUND]
    elif user_role is not Role.RTG_OPERATOR:
        errors[USER_ID] = [USER_NOT_RTG_OPERATOR]
    if rtg is None:
        errors[RTG_CODE] = [RTG_NOT_FOUND]
    elif rtg[1] is not EquipmentType.RTG:
        errors[RTG_CODE] = [NOT_AN_RTG.format(code=rtg[0])]
    if shift_ended:
        errors[DATE] = [SHIFT_PAST]
    return errors


def rtg_taken_message(rtg_code: str, holder: str, day: date, shift: Shift) -> str:
    """409 khi RTG đã có người trong ca, vd. "RTG-07 đã có Nguyễn Thanh Trúc trong Ca ngày
    29/11/2026."."""
    return RTG_TAKEN.format(rtg=rtg_code, user=holder, shift=shift_title(day, shift))


def user_taken_message(user: str, rtg_code: str) -> str:
    """409 khi người đã có RTG trong ca, vd. "Nguyễn Thanh Trúc đã được gán RTG-03 trong ca
    đó."."""
    return USER_TAKEN.format(user=user, rtg=rtg_code)


def _block_number(code: str) -> tuple[str, int]:
    """(hàng, số) của mã block, vd. "F5" -> ("F", 5)."""
    return code[0], int(code[1:])


def blocks_label(codes: Iterable[str]) -> str:
    """Nhãn các block (mã của 24 block) theo vị trí F1…F12, H1…H12: dải block liền nhau
    cùng hàng gộp bằng "–" ("F5–F6", "F5–F7"), các dải không liền nối bằng ", "
    ("F5, F7", "F12, H1"); không có block thì chuỗi rỗng. Mã lạ là ValueError.
    """  # noqa: RUF002 (gạch nối khoảng block, đúng nhãn hàm trả)
    runs: list[list[str]] = []
    previous: tuple[str, int] | None = None
    for code in sorted_blocks(codes):
        side, number = _block_number(code)
        if runs and previous == (side, number - 1):
            runs[-1].append(code)
        else:
            runs.append([code])
        previous = (side, number)
    return LABEL_SEPARATOR.join(
        run[0] if len(run) == 1 else f"{run[0]}{RANGE_DASH}{run[-1]}" for run in runs
    )


def assignment_code(rtg_code: str, day: date, shift: Shift) -> str:
    """`object_code` của nhật ký: RTG và ca, vd. "RTG-07 2026-11-29 DAY"."""
    return f"{rtg_code} {day.isoformat()} {shift.value}"


def assignment_audit(
    *,
    rtg_code: str,
    user_id: int,
    username: str,
    day: date,
    shift: Shift,
) -> dict[str, Any]:
    """`after` của nhật ký gán (`before` của nhật ký bỏ gán): RTG, người (id và tên đăng
    nhập, không họ tên), ngày, ca."""
    return {
        "rtg_code": rtg_code,
        "user_id": user_id,
        "username": username,
        "date": day.isoformat(),
        "shift": shift.value,
    }
