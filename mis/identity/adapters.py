"""Tùy biến allauth cho MIS: không tự đăng ký, thông điệp đăng nhập tiếng Việt, khóa tạm
kèm số phút, câu riêng cho tài khoản bị khóa, chặn đăng nhập sai lối vào (cổng khách
hàng / nội bộ), và thêm vai trò vào user mà allauth headless trả cho SPA.
"""

from __future__ import annotations

import math
import time
import typing

from allauth.account.adapter import DefaultAccountAdapter
from allauth.core.internal import ratelimit as allauth_ratelimit
from allauth.headless.adapter import DefaultHeadlessAdapter
from django.core.cache import cache
from django.core.exceptions import ValidationError

from mis.common.roles import Role
from mis.identity import services

if typing.TYPE_CHECKING:
    from typing import Any

    from django.contrib.auth.base_user import AbstractBaseUser
    from django.http import HttpRequest

    from mis.identity.models import User

LOGIN_FAILED_ACTION = "login_failed"
TOO_MANY_LOGIN_ATTEMPTS = "too_many_login_attempts"
LOCKED_MESSAGE = (
    "Tài khoản tạm khóa. Thử lại sau {minutes} phút hoặc liên hệ Điều độ/Quản trị."
)
# Tài khoản bị Điều độ/Quản trị khóa (`is_active` sai, story 1.8); khác khóa tạm do
# nhập sai nhiều lần ở trên.
ACCOUNT_INACTIVE = "account_inactive"
ACCOUNT_INACTIVE_MESSAGE = "Tài khoản này đã bị khóa. Liên hệ Điều độ/Quản trị."

# Lối vào của form đăng nhập C2: SPA gửi trong header (URL đăng nhập giữ nguyên). Thiếu
# header hoặc giá trị lạ là lối nội bộ, giống `validateSearch` của trang /dang-nhap.
# Header do trình duyệt gửi nên kiểm lối chỉ tách hai lối đăng nhập; phân quyền thật
# vẫn là kiểm quyền theo vai trò ở mọi API.
ENTRY_HEADER = "X-MIS-Loi-Vao"
ENTRY_CUSTOMER = "khach-hang"
ENTRY_STAFF = "noi-bo"
# Tài khoản nhân viên cảng gõ ở lối khách hàng, và ngược lại.
WRONG_ENTRY_STAFF = "wrong_entry_staff"
WRONG_ENTRY_STAFF_MESSAGE = "Đây là tài khoản nhân viên cảng. Dùng Đăng nhập nội bộ."
WRONG_ENTRY_CUSTOMER = "wrong_entry_customer"
WRONG_ENTRY_CUSTOMER_MESSAGE = (
    "Đây là tài khoản doanh nghiệp vận tải. Dùng Đăng nhập cổng khách hàng."
)


def login_entry(request: HttpRequest) -> str:
    """Lối vào của lần đăng nhập: `khach-hang` hoặc `noi-bo` (mặc định)."""
    value = request.headers.get(ENTRY_HEADER, "")
    return ENTRY_CUSTOMER if value == ENTRY_CUSTOMER else ENTRY_STAFF


def wrong_entry_code(request: HttpRequest, user: User) -> str | None:
    """Mã lỗi khi tài khoản không thuộc lối đang dùng, `None` khi đúng lối.

    Lối khách hàng chỉ nhận vai trò Khách hàng; lối nội bộ nhận mọi vai trò còn lại.
    """
    is_customer = user.role == Role.CUSTOMER
    if login_entry(request) == ENTRY_CUSTOMER:
        return None if is_customer else WRONG_ENTRY_STAFF
    return WRONG_ENTRY_CUSTOMER if is_customer else None


def user_display(user: User) -> str:
    """Tên hiển thị (ACCOUNT_USER_DISPLAY), cùng cách với GET /api/me."""
    return services.display_name(user)


def login_lock_minutes(request: HttpRequest, key: str, now: float | None = None) -> int:
    """Số phút (làm tròn lên, ít nhất 1) tới khi lần đăng nhập kế tiếp được thử lại.

    Đọc lịch sử lần thử trong cache đúng như allauth đếm
    (allauth/core/internal/ratelimit.py): mỗi mức của `login_failed` (theo IP, theo tên
    đăng nhập) giữ các mốc giờ, mới nhất đứng đầu; mức đang chặn mở lại khi mốc thứ
    `amount` tính từ mới nhất hết hạn. Nhiều mức cùng chặn thì lấy mức mở muộn nhất.
    """
    now = time.time() if now is None else now
    unlock_at = now
    rates = allauth_ratelimit.get_rates(
        app="allauth.account",
        action=LOGIN_FAILED_ACTION,
    )
    for rate in rates:
        cache_key = allauth_ratelimit.get_cache_key(
            request,
            app="allauth.account",
            action=LOGIN_FAILED_ACTION,
            rate=rate,
            key=key,
        )
        history = [ts for ts in cache.get(cache_key, []) if ts > now - rate.duration]
        if len(history) >= rate.amount:
            unlock_at = max(unlock_at, history[rate.amount - 1] + rate.duration)
    return max(1, math.ceil((unlock_at - now) / 60))


class AccountAdapter(DefaultAccountAdapter):
    error_messages = {
        **DefaultAccountAdapter.error_messages,
        # Sai mật khẩu và không có tài khoản cùng một mã, cùng một câu (không lộ tài
        # khoản có tồn tại hay không).
        "username_password_mismatch": "Tên đăng nhập hoặc mật khẩu không đúng.",
        # Câu dự phòng khi không biết số phút; khóa do sai mật khẩu: LOCKED_MESSAGE.
        TOO_MANY_LOGIN_ATTEMPTS: (
            "Tài khoản tạm khóa. Thử lại sau ít phút hoặc liên hệ Điều độ/Quản trị."
        ),
        ACCOUNT_INACTIVE: ACCOUNT_INACTIVE_MESSAGE,
        WRONG_ENTRY_STAFF: WRONG_ENTRY_STAFF_MESSAGE,
        WRONG_ENTRY_CUSTOMER: WRONG_ENTRY_CUSTOMER_MESSAGE,
    }

    # Đang xác thực lại người đã trong phiên (`reauthenticate`): không kiểm lối vào,
    # vì yêu cầu đó không phải form đăng nhập C2 và không mang header lối vào.
    _reauthenticating = False

    def is_open_for_signup(self, request: HttpRequest) -> bool:
        # Tài khoản do Điều độ/Quản trị cấp (story 1.7), không tự đăng ký.
        return False

    def pre_authenticate(self, request: HttpRequest, **credentials: Any) -> None:
        """Chặn trước khi xác thực (kể cả mật khẩu đúng) và nêu số phút còn khóa."""
        try:
            super().pre_authenticate(request, **credentials)
        except ValidationError as exc:
            if exc.code != TOO_MANY_LOGIN_ATTEMPTS:
                raise
            key = self._get_login_attempts_cache_key(request, **credentials)
            minutes = login_lock_minutes(request, key)
            raise ValidationError(
                LOCKED_MESSAGE.format(minutes=minutes),
                code=TOO_MANY_LOGIN_ATTEMPTS,
            ) from exc

    def authenticate(
        self,
        request: HttpRequest,
        **credentials: Any,
    ) -> AbstractBaseUser | None:
        """Tài khoản bị khóa (`is_active` sai) mà mật khẩu đúng: báo câu riêng
        `ACCOUNT_INACTIVE_MESSAGE` (lỗi 400 của form đăng nhập headless).

        allauth vẫn trả user bị khóa khi mật khẩu đúng (để chuyển tới trang "account
        inactive", trang này không có ở chế độ headless: SPA chỉ nhận 401 không lời).
        Câu "đã bị khóa" chỉ hiện khi mật khẩu đúng, nên nó xác nhận với người gõ rằng
        mật khẩu đúng và tài khoản bị khóa: đây là đánh đổi spec yêu cầu (người bị khóa
        biết phải liên hệ ai), không phải "không lộ gì". Mật khẩu sai thì không tới đây
        với user, vẫn là câu chung (không lộ tài khoản có tồn tại hay bị khóa). Lần đúng
        mật khẩu này không tính là lần sai (allauth đã hoàn lại lượt đếm khóa tạm); khóa
        tạm do sai nhiều lần vẫn chặn trước (`pre_authenticate`).

        Sau đó kiểm lối vào (header `X-MIS-Loi-Vao`): tài khoản sai lối báo
        `wrong_entry_staff` / `wrong_entry_customer`, không tạo phiên. Cũng như tài
        khoản bị khóa, câu này chỉ hiện khi mật khẩu đúng (mật khẩu sai vẫn là câu
        chung, không lộ loại tài khoản) và không tính là lần sai. Tài khoản còn mật khẩu
        tạm mà sai lối cũng dừng ở đây, chưa sang bước đặt mật khẩu mới. Kiểm lối chỉ
        tách hai lối đăng nhập (header do trình duyệt gửi); phân quyền thật vẫn là kiểm
        quyền theo vai trò ở mọi API.
        """
        user = super().authenticate(request, **credentials)
        if user is None:
            return None
        if not user.is_active:
            raise self.validation_error(ACCOUNT_INACTIVE)
        if not self._reauthenticating:
            code = wrong_entry_code(request, typing.cast("User", user))
            if code is not None:
                raise self.validation_error(code)
        return user

    def reauthenticate(self, user: AbstractBaseUser, password: str) -> bool:
        self._reauthenticating = True
        try:
            return super().reauthenticate(user, password)
        finally:
            self._reauthenticating = False


class HeadlessAdapter(DefaultHeadlessAdapter):
    def serialize_user(self, user: User) -> dict[str, Any]:
        """User trong phản hồi của allauth headless, thêm vai trò và nhãn tiếng Việt."""
        data = super().serialize_user(user)
        role = Role(user.role)
        data["role"] = role.value
        data["role_label"] = role.label
        return data
