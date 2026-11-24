"""Mã ô `F5-31-2-3`: block-bay-row-tier, đánh số từ 1 (AD-6; story 2.4).

Ô là giá trị ảo (block, bay, row, tier), không có bảng ô. `Slot` là chỗ duy nhất
parse và format mã ô; API, import, nhân HC và màn hình đều đi qua đây.

- Mã block: một chữ hoa và một số từ 1 đến 99 không có số 0 đứng đầu (F5, H12). Có
  thuộc 24 block thật hay không là việc của người gọi (`common` không import `catalog`).
- Bay, row, tier: số nguyên từ 1 đến 99, cùng cận với bố cục block
  (`catalog.rules.layout.MAX_DIMENSION`, test ghim hai số này bằng nhau).
- `Slot.parse` bỏ khoảng trắng hai đầu trước (kể cả khoảng trắng Unicode như NBSP,
  U+3000), rồi từ chối mọi ký tự ngoài ASCII còn lại và viết hoa; không nhận số 0
  đứng đầu (`F5-031-2-3`), để mỗi ô chỉ có một cách viết.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from dataclasses import replace

MIN_NUMBER = 1
MAX_NUMBER = 99

_BLOCK_CODE = re.compile(r"[A-Z][1-9][0-9]?")
_NUMBER = r"([1-9][0-9]?)"
_SLOT_CODE = re.compile(rf"([A-Z][1-9][0-9]?)-{_NUMBER}-{_NUMBER}-{_NUMBER}")

FORMAT_ERROR = "Mã ô phải có dạng block-bay-row-tier, ví dụ F5-31-2-3."
BLOCK_CODE_ERROR = (
    "Mã block phải là một chữ hoa và một số từ 1 đến 99, ví dụ F5 (nhận {value!r})."
)
NUMBER_ERROR = (
    f"{{name}} phải là số nguyên từ {MIN_NUMBER} đến {MAX_NUMBER} (nhận {{value!r}})."
)


@dataclass(frozen=True, slots=True)
class Slot:
    """Một ô của bãi. Hai `Slot` bằng nhau khi cùng block, bay, row, tier."""

    block_code: str
    bay: int
    row: int
    tier: int

    def __post_init__(self) -> None:
        if not isinstance(self.block_code, str) or not _BLOCK_CODE.fullmatch(
            self.block_code,
        ):
            raise ValueError(BLOCK_CODE_ERROR.format(value=self.block_code))
        for name in ("bay", "row", "tier"):
            value = getattr(self, name)
            # bool là lớp con của int trong Python, nhưng True không phải số thứ tự ô.
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or not MIN_NUMBER <= value <= MAX_NUMBER
            ):
                raise ValueError(NUMBER_ERROR.format(name=name, value=value))

    @classmethod
    def parse(cls, text: str) -> Slot:
        """Ô từ mã dạng `F5-31-2-3`. Bỏ khoảng trắng hai đầu trước (kể cả khoảng
        trắng Unicode), rồi viết hoa; sai dạng (kể cả số 0 đứng đầu, số ngoài 1-99,
        ký tự ngoài ASCII còn lại sau khi bỏ khoảng trắng) là ValueError kèm
        `FORMAT_ERROR`."""
        if not isinstance(text, str):
            raise ValueError(FORMAT_ERROR)  # noqa: TRY004 - lỗi dữ liệu đầu vào, như sai dạng
        normalized = text.strip()
        # Chặn trước khi viết hoa: vd. chữ i không chấm (U+0131) viết hoa thành "I".
        if not normalized.isascii():
            raise ValueError(FORMAT_ERROR)
        match = _SLOT_CODE.fullmatch(normalized.upper())
        if match is None:
            raise ValueError(FORMAT_ERROR)
        block_code, bay, row, tier = match.groups()
        return cls(block_code, int(bay), int(row), int(tier))

    @property
    def code(self) -> str:
        """Mã ô dạng `F5-31-2-3`."""
        return f"{self.block_code}-{self.bay}-{self.row}-{self.tier}"

    def __str__(self) -> str:
        return self.code

    def with_tier(self, tier: int) -> Slot:
        """Ô cùng chồng (block, bay, row) ở tier khác; tier ngoài 1-99 là ValueError."""
        return replace(self, tier=tier)
