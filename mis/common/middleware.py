"""Middleware dùng chung của MIS.

`common` không import module nào khác (AD-4), nên middleware đọc thuộc tính của user
bằng `getattr` thay vì import model của `identity`.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from django.http import JsonResponse

from mis.common.errors import ERROR_STATUS
from mis.common.errors import ErrorCode
from mis.common.errors import error_body

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpRequest
    from django.http import HttpResponse

API_PREFIX = "/api/"

# AD-17: khi cờ bắt đổi mật khẩu bật, chỉ các API này được gọi (phương thức, đường dẫn).
# Mọi đường dẫn khác dưới /api/ trả 403 PASSWORD_CHANGE_REQUIRED.
PASSWORD_CHANGE_ALLOWED: tuple[tuple[frozenset[str], re.Pattern[str]], ...] = (
    # Đặt mật khẩu lần đầu (identity).
    (frozenset({"POST"}), re.compile(r"^/api/password/initial$")),
    # Hồ sơ người dùng và cấu hình runtime.
    (frozenset({"GET"}), re.compile(r"^/api/me$")),
    (frozenset({"GET"}), re.compile(r"^/api/meta$")),
    # Theo dõi và gia hạn phiên (story 1.5 dựng; để sẵn trong danh sách).
    (frozenset({"GET"}), re.compile(r"^/api/session$")),
    (frozenset({"POST"}), re.compile(r"^/api/session/extend$")),
    # allauth headless: xem phiên, đăng xuất, đăng nhập (đăng nhập lại khi đã có phiên
    # trả 409 để SPA dùng luôn phiên đó).
    (
        frozenset({"GET", "DELETE"}),
        re.compile(r"^/api/_allauth/browser/v1/auth/session$"),
    ),
    (frozenset({"POST"}), re.compile(r"^/api/_allauth/browser/v1/auth/login$")),
)


def is_allowed_during_password_change(method: str, path: str) -> bool:
    return any(
        method in methods and pattern.match(path)
        for methods, pattern in PASSWORD_CHANGE_ALLOWED
    )


class PasswordChangeRequiredMiddleware:
    """Chặn API của tài khoản còn cờ `must_change_password` (AD-17, FR-23).

    Đặt sau AuthenticationMiddleware. Chỉ xét đường dẫn dưới /api/; trang admin và file
    tĩnh không bị chặn. Phản hồi cùng dạng lỗi chung với Ninja.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if self._blocks(request):
            code = ErrorCode.PASSWORD_CHANGE_REQUIRED
            return JsonResponse(error_body(code), status=ERROR_STATUS[code])
        return self.get_response(request)

    @staticmethod
    def _blocks(request: HttpRequest) -> bool:
        path = request.path_info
        if not path.startswith(API_PREFIX):
            return False
        # Xét danh sách trước để API được phép (vd. /api/meta công khai) không phải nạp
        # phiên và user.
        if is_allowed_during_password_change(request.method or "", path):
            return False
        user = getattr(request, "user", None)
        return bool(
            user is not None
            and user.is_authenticated
            and getattr(user, "must_change_password", False),
        )
