"""Luật so biển số đọc được trên ảnh gate với biển số GATE đã nhập (FR-07).

- `PlateRead`: một biển số bộ đọc (`mis/gate/plate_reader.py`) thấy trên ảnh, kèm độ
  chắc 0-1 của từng ký tự.
- `compare`: `MATCH` khi một lần đọc trùng biển đã nhập, hoặc chỉ lệch đúng một ký tự
  mà máy đọc chưa chắc; `MISMATCH` khi không lần nào khớp mà có lần đọc chắc chắn ra
  biển khác; còn lại `NOT_FOUND` (không thấy biển số, hoặc thấy mà không đọc rõ).
- `plate_key`: bỏ dấu phân cách, gộp các ký tự máy hay đọc lẫn (`O/0`, `I/1`, `S/5`…).
- `BLOCKING`: kết quả chặn xác nhận (trừ khi GATE chọn lý do cho qua). `UNAVAILABLE` (bộ
  đọc tắt hoặc hỏng) không chặn: cổng không dừng vì AI.

Python thuần: không import django.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

# Tên trường của body xác nhận gate-in, gate-out: lý do cho qua.
PLATE_OVERRIDE_REASON = "plate_override_reason"
# Từ độ chắc này (đo trên ảnh thật) thì chữ đọc được coi là đúng.
CONFIDENT = 0.9
# Biển số Việt Nam có 7-9 ký tự; ngắn hơn chừng này là chữ khác trên xe.
MIN_READ_LENGTH = 6

NOT_FOUND_MESSAGE = (
    "Không thấy biển số xe trong ảnh. Chụp lại đầu xe, rõ biển số, hoặc chọn lý do "
    "để cho qua."
)
MISMATCH_MESSAGE = (
    "Biển số trong ảnh là {seen}, khác biển số đã nhập. Chụp lại hoặc sửa biển số, "
    "hoặc chọn lý do để cho qua."
)

# Nhật ký kiểm toán không lưu biển số (NFR-17), mà lý do vào thẳng nhật ký.
NO_PLATE_IN_REASON = (
    "Không ghi biển số vào lý do: nhật ký không lưu biển số. Chọn lại lý do cho qua."
)

_LOOKALIKES = str.maketrans("OQIZSGB", "0012568")
_SEPARATORS = re.compile(r"[^0-9A-Z]")
# 51C-123.45 (năm số) trước, 51C-1234 (bốn số) sau.
_DISPLAY = (
    re.compile(r"^(\d{2}[A-Z]{1,2})(\d{3})(\d{2})$"),
    re.compile(r"^(\d{2}[A-Z]{1,2})(\d{4})$"),
)


class PlateCheckStatus(StrEnum):
    """Kết quả so biển số trên ảnh với biển số đã nhập."""

    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    NOT_FOUND = "NOT_FOUND"
    UNAVAILABLE = "UNAVAILABLE"


BLOCKING = frozenset({PlateCheckStatus.MISMATCH, PlateCheckStatus.NOT_FOUND})


@dataclass(frozen=True, slots=True)
class PlateRead:
    """Một biển số đọc được trên ảnh: chữ và số viết liền, độ chắc 0-1 của từng ký
    tự."""

    text: str
    scores: tuple[float, ...]

    @property
    def sure(self) -> bool:
        """Mọi ký tự đều đọc rõ."""
        return min(self.scores) >= CONFIDENT


@dataclass(frozen=True, slots=True)
class PlateCheck:
    """Kết quả cho cả lần xác nhận. `seen`: các biển đọc chắc chắn khi `MISMATCH` (dạng
    hiển thị); là dữ liệu cá nhân, không vào nhật ký."""

    status: PlateCheckStatus
    seen: tuple[str, ...] = ()

    @property
    def blocks(self) -> bool:
        return self.status in BLOCKING


UNAVAILABLE = PlateCheck(PlateCheckStatus.UNAVAILABLE)


def _letters_and_digits(text: str) -> str:
    return _SEPARATORS.sub("", text.upper().replace("Đ", "D"))


def plate_key(text: str) -> str:
    """Biển số để so với chữ máy đọc: chỉ còn chữ và số, gộp ký tự dễ đọc lẫn."""
    return _letters_and_digits(text).translate(_LOOKALIKES)


def _wrong_letters(wanted: str, read: PlateRead) -> list[int]:
    """Vị trí các ký tự khác biển đã nhập. Khác số ký tự thì coi như khác hết: 51C-1234
    và 51C-123.45 là hai xe."""
    key = plate_key(read.text)
    if len(key) != len(wanted):
        return list(range(len(key)))
    return [i for i, (a, b) in enumerate(zip(key, wanted, strict=True)) if a != b]


def display(text: str) -> str:
    """Chữ máy đọc theo cách viết biển số Việt Nam ("51C12345" → "51C-123.45"); không
    đúng dạng thì giữ nguyên."""
    # Hai ký tự đầu (mã tỉnh) và bốn ký tự cuối luôn là số: "6OC1234" là 60C-1234.
    tidy = text[:2].translate(_LOOKALIKES) + text[2:-4]
    tidy += text[-4:].translate(_LOOKALIKES)
    five, four = _DISPLAY
    if found := five.match(tidy):
        return f"{found[1]}-{found[2]}.{found[3]}"
    if found := four.match(tidy):
        return f"{found[1]}-{found[2]}"
    return text


def shows(plate_no: str, reads: Iterable[PlateRead]) -> bool:
    """Có lần đọc trùng hẳn biển đã nhập."""
    wanted = plate_key(plate_no)
    return any(plate_key(read.text) == wanted for read in reads)


def _nearly(wanted: str, read: PlateRead) -> bool:
    """Lệch đúng một ký tự, và đó là ký tự máy đọc chưa chắc."""
    wrong = _wrong_letters(wanted, read)
    return len(wrong) == 1 and read.scores[wrong[0]] < CONFIDENT


def _matches(plate_no: str, reads: list[PlateRead]) -> bool:
    """Trùng biển đã nhập; hoặc gần trùng (`_nearly`), trừ khi một lần đọc chắc chắn
    cũng chỉ lệch một ký tự (khi đó là biển đã nhập sai)."""
    if shows(plate_no, reads):
        return True
    wanted = plate_key(plate_no)
    if any(read.sure and len(_wrong_letters(wanted, read)) == 1 for read in reads):
        return False
    return any(_nearly(wanted, read) for read in reads)


def compare(plate_no: str, reads: Iterable[PlateRead]) -> PlateCheck:
    """So biển đã nhập với mọi lần đọc trên các ảnh của lần xác nhận."""
    reads = [read for read in reads if len(plate_key(read.text)) >= MIN_READ_LENGTH]
    if _matches(plate_no, reads):
        return PlateCheck(PlateCheckStatus.MATCH)
    seen = tuple(
        dict.fromkeys(
            display(_letters_and_digits(read.text)) for read in reads if read.sure
        ),
    )
    if seen:
        return PlateCheck(PlateCheckStatus.MISMATCH, seen)
    return PlateCheck(PlateCheckStatus.NOT_FOUND)


def named_in(text: str, plates: Iterable[str]) -> bool:
    """Một lý do gõ tay có nhắc biển số nào trong `plates` không (viết kiểu gì cũng
    tính)."""
    written = plate_key(text)
    keys = [plate_key(plate) for plate in plates]
    return any(len(key) >= MIN_READ_LENGTH and key in written for key in keys)


def problem(check: PlateCheck) -> str:
    """Câu 409 `PLATE_NOT_VERIFIED`."""
    if check.status is PlateCheckStatus.MISMATCH:
        return MISMATCH_MESSAGE.format(seen=", ".join(check.seen))
    return NOT_FOUND_MESSAGE
