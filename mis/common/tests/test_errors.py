"""Lỗi chung của API Ninja: chưa đăng nhập là 401 `{code, message, fields}`.

Chưa có endpoint thật nào cần đăng nhập (story 1.3/1.4 thêm), nên test dựng một
NinjaAPI tạm có route cần đăng nhập và gắn cùng handler qua `register_error_handlers`.
"""

from __future__ import annotations

import json
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.test import RequestFactory
from ninja import NinjaAPI
from ninja.errors import AuthenticationError
from ninja.security import SessionAuth
from ninja.testing import TestClient

from config.api import api as internal_api
from mis.common.errors import ErrorCode
from mis.common.errors import error_body
from mis.common.errors import register_error_handlers

if TYPE_CHECKING:
    from mis.identity.models import User

NOT_AUTHENTICATED_BODY = {
    "code": "NOT_AUTHENTICATED",
    "message": "Bạn chưa đăng nhập. Đăng nhập để tiếp tục.",
    "fields": {},
}

temp_api = NinjaAPI(urls_namespace="test-common-errors", auth=SessionAuth())
register_error_handlers(temp_api)


@temp_api.get("/can-dang-nhap")
def needs_login(request):
    return {"ok": True}


client = TestClient(temp_api)


def test_anonymous_request_gets_common_401_body():
    response = client.get("/can-dang-nhap")

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == NOT_AUTHENTICATED_BODY


@pytest.mark.django_db
def test_authenticated_request_passes(user: User):
    response = client.get("/can-dang-nhap", user=user)

    assert response.status_code == HTTPStatus.OK


def test_internal_api_registers_the_handler():
    handler = internal_api._lookup_exception_handler(AuthenticationError())  # noqa: SLF001
    assert handler is not None

    response = handler(RequestFactory().get("/api/x"), AuthenticationError())

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response["Content-Type"].startswith("application/json")
    assert json.loads(response.content) == NOT_AUTHENTICATED_BODY


def test_error_body_shape():
    assert error_body(ErrorCode.NOT_AUTHENTICATED) == NOT_AUTHENTICATED_BODY
    assert error_body(
        ErrorCode.NOT_AUTHENTICATED,
        message="Khác",
        fields={"username": ["Bắt buộc."]},
    ) == {
        "code": "NOT_AUTHENTICATED",
        "message": "Khác",
        "fields": {"username": ["Bắt buộc."]},
    }
