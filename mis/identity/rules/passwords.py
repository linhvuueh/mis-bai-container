"""Luật mật khẩu (FR-23; EXPERIENCE.md, [GIẢ ĐỊNH]).

Mật khẩu mới ở lần đăng nhập đầu: đủ luật thật, không hơn, để luật hiện trên màn hình
đúng là luật máy chủ kiểm: dài tối thiểu `min_length` ký tự, khác mật khẩu tạm, và ô
nhập lại khớp. Việc so với mật khẩu tạm cần hash trong CSDL, nên services so rồi truyền
kết quả vào.

Mật khẩu tạm (story 1.7): sinh bằng `secrets`, bỏ ký tự dễ nhầm khi đọc rồi gõ lại.
"""

from __future__ import annotations

import secrets
import string

TEMPORARY_PASSWORD_LENGTH = 12
# Chữ và số, bỏ ký tự dễ nhầm: 0/O, 1/l/I.
TEMPORARY_PASSWORD_ALPHABET = "".join(
    char for char in string.ascii_letters + string.digits if char not in "0O1lI"
)

NEW_PASSWORD = "new_password"  # noqa: S105 (tên trường, không phải mật khẩu)
NEW_PASSWORD_CONFIRM = "new_password_confirm"  # noqa: S105

TOO_SHORT = "Mật khẩu mới cần ít nhất {min_length} ký tự."
SAME_AS_TEMPORARY = "Mật khẩu mới phải khác mật khẩu tạm."
CONFIRM_MISMATCH = "Mật khẩu nhập lại chưa khớp."


def check_new_password(
    new_password: str,
    new_password_confirm: str,
    *,
    min_length: int,
    same_as_temporary: bool,
) -> dict[str, list[str]]:
    """Lỗi theo tên trường; rỗng là hợp lệ. Độ dài tính theo ký tự (code point)."""
    errors: dict[str, list[str]] = {}
    if len(new_password) < min_length:
        errors.setdefault(NEW_PASSWORD, []).append(
            TOO_SHORT.format(min_length=min_length),
        )
    if same_as_temporary:
        errors.setdefault(NEW_PASSWORD, []).append(SAME_AS_TEMPORARY)
    if new_password_confirm != new_password:
        errors.setdefault(NEW_PASSWORD_CONFIRM, []).append(CONFIRM_MISMATCH)
    return errors


def generate_temporary_password(*, min_length: int) -> str:
    """Mật khẩu tạm ngẫu nhiên: `TEMPORARY_PASSWORD_LENGTH` ký tự, dài hơn nếu
    `min_length` (PASSWORD_MIN_LENGTH) lớn hơn, lấy từ `TEMPORARY_PASSWORD_ALPHABET`."""
    length = max(TEMPORARY_PASSWORD_LENGTH, min_length)
    return "".join(secrets.choice(TEMPORARY_PASSWORD_ALPHABET) for _ in range(length))
