"""Luật chung của lý do (`reason`) cho thao tác bắt buộc kèm lý do (story 3.2).

Cùng câu và giới hạn với lý do khóa/mở khóa tài khoản của `identity` (story 1.8,
`identity/rules/accounts.py`), để mọi màn báo lỗi lý do giống nhau:
- `normalize_reason`: bỏ khoảng trắng đầu/cuối; không gửi thì chuỗi rỗng. Lý do rỗng
  là 422 `REASON_REQUIRED` ở trường `reason` (services kiểm trước khi khóa).
- `check_reason`: lỗi của lý do đã chuẩn hóa và không rỗng: có ký tự NUL, quá
  `REASON_MAX_LENGTH` ký tự (422 `VALIDATION_ERROR` ở `reason`).

Dùng cho từ chối giao dịch cổng (story 3.2), sau này cập nhật cờ hải quan và gỡ cảnh
báo (story 3.4). Lý do ghi vào `AuditEntry.reason`.

Python thuần: không import django.
"""

from __future__ import annotations

# Tên trường lỗi của API.
REASON = "reason"
# Bằng độ dài cột `AuditEntry.reason`.
REASON_MAX_LENGTH = 500
NUL = "\x00"
TOO_LONG = "Tối đa {max_length} ký tự."
INVALID_CHARACTER = "Có ký tự không hợp lệ."


def normalize_reason(reason: str | None) -> str:
    """Lý do bỏ khoảng trắng đầu/cuối; không gửi thì chuỗi rỗng."""
    return (reason or "").strip()


def check_reason(reason: str) -> list[str]:
    """Lỗi của một lý do đã chuẩn hóa và không rỗng (lý do rỗng là `REASON_REQUIRED`,
    services kiểm trước): không có ký tự NUL, tối đa `REASON_MAX_LENGTH` ký tự."""
    if NUL in reason:
        return [INVALID_CHARACTER]
    if len(reason) > REASON_MAX_LENGTH:
        return [TOO_LONG.format(max_length=REASON_MAX_LENGTH)]
    return []
