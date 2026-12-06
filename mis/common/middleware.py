"""Middleware dùng chung của MIS.

`common` không import module nào khác (AD-4), nên middleware đọc thuộc tính của user
bằng `getattr` thay vì import model của `identity`.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from django.conf import settings
from django.contrib.auth import logout
from django.http import JsonResponse
from django.utils import timezone

from mis.common import services
from mis.common.errors import ERROR_STATUS
from mis.common.errors import ErrorCode
from mis.common.errors import error_body
from mis.common.errors import mark_session_expired

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpRequest
    from django.http import HttpResponse

API_PREFIX = "/api/"
# API ngoài cho hệ thống của nhóm (story 7.1): xác thực bằng API key, không dùng phiên
# đăng nhập. Hai middleware phiên dưới đây bỏ qua tiền tố này, để cookie phiên lọt vào
# (vd. thử API trong trình duyệt đang đăng nhập) không làm đổi kết quả.
EXT_API_PREFIX = "/api/ext/"


def is_ext_api_request(request: HttpRequest) -> bool:
    return request.path_info.startswith(EXT_API_PREFIX)


# AD-17: request tự cập nhật của SPA (poll) gửi header này; nó không tính là hoạt động.
POLL_HEADER = "X-MIS-Poll"
POLL_HEADER_VALUE = "1"
SESSION_STATUS_PATH = "/api/session"
SESSION_EXTEND_PATH = "/api/session/extend"
# Request ghi vào phiên: không bao giờ là poll, kể cả khi mang `X-MIS-Poll: 1`, để
# thay đổi phiên luôn được lưu. Chọn làn cổng (story 5.1) ghi làn vào phiên.
NEVER_POLL_PATHS = frozenset({SESSION_EXTEND_PATH, "/api/gate/lane"})


def is_poll_request(request: HttpRequest) -> bool:
    """Request không gia hạn phiên: có `X-MIS-Poll: 1`, hoặc là GET /api/session (xem
    hạn phiên không bao giờ tự gia hạn). POST /api/session/extend và POST
    /api/gate/lane (`NEVER_POLL_PATHS`) không bao giờ là poll."""
    path = request.path_info
    if path in NEVER_POLL_PATHS:
        return False
    if path == SESSION_STATUS_PATH and request.method == "GET":
        return True
    return request.headers.get(POLL_HEADER) == POLL_HEADER_VALUE


class SessionActivityMiddleware:
    """Đo thời gian không hoạt động của phiên đăng nhập (AD-17, NFR-07).

    Chạy cho mọi request mang cookie phiên của người đã đăng nhập, kể cả allauth
    headless. Đặt sau AuthenticationMiddleware, trước PasswordChangeRequiredMiddleware.
    - Quá SESSION_IDLE_TIMEOUT_SECONDS từ mốc hoạt động cuối: kết thúc phiên ở máy chủ
      và đánh dấu request; 401 của request này (API Ninja, kể cả GET /api/session) mang
      SESSION_EXPIRED (mis/common/errors.py), request sau là chưa đăng nhập.
    - Request thường: ghi mốc hoạt động (phiên được lưu, cookie được gia hạn).
    - Request poll (`is_poll_request`): không ghi mốc, không lưu phiên, không gia hạn
      cookie.
    Mốc được ghi lần đầu lúc đăng nhập (tín hiệu `user_logged_in`, mis/common/apps.py).
    Phiên chưa có mốc (tạo trước story 1.5) được ghi mốc ở request đầu tiên thấy nó, kể
    cả request poll: đó là lần duy nhất một request poll lưu phiên, để phiên chỉ nhận
    poll vẫn hết hạn tính từ đó.
    Không dùng thời hạn cookie của Django để đo không hoạt động.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        poll = False
        # Chỉ nạp phiên khi có cookie phiên: request ẩn danh (vd. /api/meta trước khi
        # đăng nhập) không chạm vào phiên. API ngoài không dùng phiên: không đo, không
        # gia hạn, không kết thúc phiên.
        if (
            not is_ext_api_request(request)
            and settings.SESSION_COOKIE_NAME in request.COOKIES
            and request.user.is_authenticated
        ):
            now = timezone.now()
            if services.is_expired(request.session, now):
                logout(request)
                mark_session_expired(request)
            elif services.last_activity(request.session) is None:
                services.record_activity(request.session, now)
            elif is_poll_request(request):
                poll = True
            else:
                services.record_activity(request.session, now)

        response = self.get_response(request)

        if poll:
            # Không lưu phiên dù view có chạm vào nó: SessionMiddleware chỉ lưu (và gửi
            # lại cookie với hạn mới) khi phiên `modified`.
            request.session.modified = False
        return response


# AD-17: khi cờ bắt đổi mật khẩu bật, chỉ các API này được gọi (phương thức, đường dẫn).
# Mọi đường dẫn khác dưới /api/ trả 403 PASSWORD_CHANGE_REQUIRED.
PASSWORD_CHANGE_ALLOWED: tuple[tuple[frozenset[str], re.Pattern[str]], ...] = (
    # Đặt mật khẩu lần đầu (identity).
    (frozenset({"POST"}), re.compile(r"^/api/password/initial$")),
    # Hồ sơ người dùng và cấu hình runtime.
    (frozenset({"GET"}), re.compile(r"^/api/me$")),
    (frozenset({"GET"}), re.compile(r"^/api/meta$")),
    # Giám sát worker (story 2.10), công khai.
    (frozenset({"GET"}), re.compile(r"^/api/health$")),
    # Theo dõi và gia hạn phiên (story 1.5).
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

    Đặt sau AuthenticationMiddleware. Chỉ xét đường dẫn dưới /api/, trừ API ngoài
    /api/ext/ (xác thực bằng API key); trang admin và file tĩnh không bị chặn. Phản hồi
    cùng dạng lỗi chung với Ninja.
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
        if not path.startswith(API_PREFIX) or is_ext_api_request(request):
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
