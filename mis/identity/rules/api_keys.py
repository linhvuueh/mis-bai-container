"""Luật API key cho hệ thống ngoài (AD-16, FR-28; story 7.1).

- Chuỗi key: `mis_` + `secrets.token_urlsafe(32)` (256 bit ngẫu nhiên, 43 ký tự
  base64url). Phần đầu 12 ký tự (`prefix`) công khai để nhận diện key trên màn D12.
- Máy chủ chỉ lưu SHA-256 hex của chuỗi key (`digest`). Key đủ ngẫu nhiên nên không cần
  hàm băm chậm (Argon2/bcrypt): tra theo digest có index, mỗi request một truy vấn.
- Trạng thái hiển thị: ACTIVE hoặc REVOKED.
- `before`/`after` của nhật ký chỉ có phạm vi, prefix, trạng thái; không chuỗi key,
  không digest.

Python thuần: không django, không đọc giờ hệ thống.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from enum import StrEnum
from typing import Any

KEY_PREFIX = "mis_"
# `secrets.token_urlsafe(32)`: 32 byte -> 43 ký tự base64url không đệm.
TOKEN_BYTES = 32
TOKEN_LENGTH = 43
KEY_PATTERN = re.compile(rf"{KEY_PREFIX}[A-Za-z0-9_-]{{{TOKEN_LENGTH}}}")
# Độ dài phần công khai lưu ở cột `prefix` (khớp model).
PUBLIC_PREFIX_LENGTH = 12
DIGEST_LENGTH = 64


class ApiKeyStatus(StrEnum):
    ACTIVE = "ACTIVE"
    REVOKED = "REVOKED"


def generate_key() -> str:
    """Một chuỗi key mới `mis_…`; chỉ trả cho người cấp đúng một lần."""
    return KEY_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)


def is_well_formed(raw: str) -> bool:
    """Chuỗi có đúng dạng key `mis_` + 43 ký tự base64url không. Kiểm trước khi băm, để
    header rác hay quá dài không tốn công băm và tra CSDL."""
    return KEY_PATTERN.fullmatch(raw) is not None


def public_prefix(key: str) -> str:
    return key[:PUBLIC_PREFIX_LENGTH]


def digest(key: str) -> str:
    """SHA-256 hex (64 ký tự) của chuỗi key: giá trị duy nhất CSDL lưu."""
    return hashlib.sha256(key.encode()).hexdigest()


def status_of(*, revoked: bool) -> ApiKeyStatus:
    return ApiKeyStatus.REVOKED if revoked else ApiKeyStatus.ACTIVE


def audit_values(scope: str, prefix: str, status: ApiKeyStatus) -> dict[str, Any]:
    """Giá trị `before`/`after` của nhật ký API key: không chuỗi key, không digest."""
    return {"scope": str(scope), "prefix": prefix, "status": status.value}


def scope_taken_message(scope: str) -> str:
    return f"Hệ thống {scope} đã có key đang hoạt động; thu hồi key hiện tại trước."


def already_revoked_message(prefix: str) -> str:
    return f"Key {prefix}… đã thu hồi."
