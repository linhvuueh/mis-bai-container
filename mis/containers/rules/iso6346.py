"""Số container theo ISO 6346 (AD-8; story 2.5). Nơi duy nhất kiểm số container.

Số container gồm 11 ký tự: 3 chữ mã chủ sở hữu, 1 chữ loại thiết bị (U, J hoặc Z),
6 chữ số sê-ri và 1 chữ số kiểm tra, vd. `TCXU0759543`.

- `normalize_number`: bỏ mọi khoảng trắng, viết hoa (dạng lưu: liền, chữ hoa).
- `check_digit`: chữ số kiểm tra của 10 ký tự đầu. Giá trị chữ cái bắt đầu từ A = 10
  và bỏ các bội số của 11 (A=10, B=12, … K=21, L=23, … U=32, V=34, … Z=38); chữ số giữ
  nguyên giá trị. Tổng `giá trị x 2^vị trí` (vị trí từ 0) mod 11, kết quả 10 tính là 0.
- `check_number`: câu lỗi tiếng Việt của một số container, None là hợp lệ.
- `format_number_display`: dạng hiển thị `TCXU 075954 3`; `serial_number`: 6 chữ số
  sê-ri (story 2.8).
- `check_search`: câu lỗi của một đoạn số container gõ dở để tìm (`q` của danh sách
  container, story 2.9), None là hợp lệ; `normalize_number` cho đoạn đã chuẩn hóa.
"""

from __future__ import annotations

import re
import string

NUMBER_LENGTH = 11
# Dạng lưu: 3 chữ chủ sở hữu, chữ loại thiết bị U/J/Z, 7 chữ số (6 sê-ri + kiểm tra).
NUMBER_PATTERN = re.compile(r"[A-Z]{3}[UJZ][0-9]{7}")
CHECK_DIGIT_MODULUS = 11
# Đoạn tìm kiếm: 1-11 chữ cái hoa không dấu hoặc chữ số (sau khi chuẩn hóa).
SEARCH_PATTERN = re.compile(r"[A-Z0-9]{1,11}")


def _letter_values() -> dict[str, int]:
    """A = 10 trở đi, bỏ qua bội số của 11 (11, 22, 33)."""
    values: dict[str, int] = {}
    value = 10
    for letter in string.ascii_uppercase:
        if value % CHECK_DIGIT_MODULUS == 0:
            value += 1
        values[letter] = value
        value += 1
    return values


_VALUES: dict[str, int] = {
    **_letter_values(),
    **{digit: int(digit) for digit in string.digits},
}

REQUIRED = "Bắt buộc nhập."
NUMBER_INVALID = (
    "Số container gồm 4 chữ cái (chữ thứ tư là U, J hoặc Z) và 7 chữ số, "
    "vd. TCXU 075954 3."
)
CHECK_DIGIT_WRONG = (
    "Sai chữ số kiểm tra (ISO 6346). Kiểm lại từng ký tự của số container."
)
SEARCH_INVALID = (
    "Nhập 1 đến 11 chữ cái không dấu hoặc chữ số của số container, vd. TCXU 0759."
)


def normalize_number(raw: str) -> str:
    """Số container như sẽ lưu: bỏ mọi khoảng trắng (cả ở giữa), viết hoa.

    Chỉ viết hoa khi chuỗi toàn ký tự ASCII: `upper()` của Unicode có thể đổi ký tự lạ
    thành chữ ASCII (vd. "ß" thành "SS"), làm một số sai lọt qua kiểm tra.
    """
    joined = "".join(raw.split())
    return joined.upper() if joined.isascii() else joined


def check_digit(prefix: str) -> int:
    """Chữ số kiểm tra của 10 ký tự đầu (chữ hoa, chữ số). Sai dạng là ValueError."""
    if len(prefix) != NUMBER_LENGTH - 1 or any(char not in _VALUES for char in prefix):
        msg = f"Cần 10 ký tự chữ hoa hoặc chữ số, nhận {prefix!r}."
        raise ValueError(msg)
    total = sum(_VALUES[char] * 2**position for position, char in enumerate(prefix))
    return total % CHECK_DIGIT_MODULUS % 10


def check_number(text: str) -> str | None:
    """Câu lỗi của số container (chuẩn hóa trước khi kiểm), None là hợp lệ."""
    number = normalize_number(text)
    if not number:
        return REQUIRED
    if NUMBER_PATTERN.fullmatch(number) is None:
        return NUMBER_INVALID
    if check_digit(number[:-1]) != int(number[-1]):
        return CHECK_DIGIT_WRONG
    return None


def check_search(text: str) -> str | None:
    """Câu lỗi của một đoạn số container để tìm (chuẩn hóa trước khi kiểm: bỏ mọi khoảng
    trắng, viết hoa), None là hợp lệ. Đoạn hợp lệ gồm 1-11 chữ cái không dấu hoặc chữ
    số, ở bất kỳ vị trí nào của số (không kiểm chữ số kiểm tra)."""
    if SEARCH_PATTERN.fullmatch(normalize_number(text)) is None:
        return SEARCH_INVALID
    return None


def format_number_display(number: str) -> str:
    """Dạng hiển thị `TCXU 075954 3` (mã chủ sở hữu và loại, sê-ri, chữ số kiểm tra).
    Chuỗi không đúng dạng thì trả dạng đã chuẩn hóa, không tách."""
    normalized = normalize_number(number)
    if NUMBER_PATTERN.fullmatch(normalized) is None:
        return normalized
    return f"{normalized[:4]} {normalized[4:10]} {normalized[10]}"


def serial_number(number: str) -> str | None:
    """6 chữ số sê-ri (`075954` của `TCXU 075954 3`). Chuỗi không đúng dạng thì None."""
    normalized = normalize_number(number)
    if NUMBER_PATTERN.fullmatch(normalized) is None:
        return None
    return normalized[4:10]
