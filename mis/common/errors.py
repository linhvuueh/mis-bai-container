"""Dạng lỗi chung của API Ninja: JSON `{code, message, fields}`, message tiếng Việt.

Story này chỉ cần `NOT_AUTHENTICATED`; story 1.3 dựng đủ enum mã lỗi. Handler được đăng
ký qua `register_error_handlers` để test dựng được NinjaAPI tạm với cùng handler.
"""

from __future__ import annotations

from enum import StrEnum
from http import HTTPStatus
from typing import TYPE_CHECKING

from ninja.errors import AuthenticationError

if TYPE_CHECKING:
    from django.http import HttpRequest
    from django.http import HttpResponse
    from ninja import NinjaAPI


class ErrorCode(StrEnum):
    NOT_AUTHENTICATED = "NOT_AUTHENTICATED"


ERROR_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.NOT_AUTHENTICATED: "Bạn chưa đăng nhập. Đăng nhập để tiếp tục.",
}


def error_body(
    code: ErrorCode,
    message: str | None = None,
    fields: dict[str, list[str]] | None = None,
) -> dict:
    """Body lỗi chung. `fields`: tên trường -> các thông điệp lỗi của trường đó."""
    return {
        "code": code.value,
        "message": message if message is not None else ERROR_MESSAGES[code],
        "fields": fields or {},
    }


def register_error_handlers(api: NinjaAPI) -> None:
    """Gắn handler lỗi chung vào một NinjaAPI (thay `{"detail": "Unauthorized"}`)."""

    def on_not_authenticated(
        request: HttpRequest,
        exc: AuthenticationError,
    ) -> HttpResponse:
        return api.create_response(
            request,
            error_body(ErrorCode.NOT_AUTHENTICATED),
            status=HTTPStatus.UNAUTHORIZED,
        )

    api.add_exception_handler(AuthenticationError, on_not_authenticated)
