"""I/O Matrix story 1.3: GET /api/me (thuộc `reporting`, chỉ đọc)."""

from __future__ import annotations

from http import HTTPStatus

import pytest

from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

URL = "/api/me"


def test_me_with_the_flag(client):
    user = UserFactory.create(
        username="quantri",
        name="",
        role=Role.DISPATCHER_ADMIN,
        must_change_password=True,
    )
    client.force_login(user)

    response = client.get(URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {
        "username": "quantri",
        # Chưa có tên thì tên hiển thị là tên đăng nhập.
        "display_name": "quantri",
        "role": "DISPATCHER_ADMIN",
        "role_label": "Điều độ/Quản trị",
        "must_change_password": True,
    }


def test_me_without_the_flag(client):
    user = UserFactory.create(
        username="miko.gate",
        name="Nguyễn Văn Miko",
        role=Role.GATE,
        must_change_password=False,
    )
    client.force_login(user)

    response = client.get(URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {
        "username": "miko.gate",
        "display_name": "Nguyễn Văn Miko",
        "role": "GATE",
        "role_label": "Cổng",
        "must_change_password": False,
    }


def test_me_anonymous_is_401_not_authenticated(client):
    response = client.get(URL)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.json() == {
        "code": "NOT_AUTHENTICATED",
        "message": "Bạn chưa đăng nhập. Đăng nhập để tiếp tục.",
        "fields": {},
    }


def test_me_operation_id_is_get_me():
    from config.api import api  # noqa: PLC0415

    schema = api.get_openapi_schema()

    assert schema["paths"]["/api/me"]["get"]["operationId"] == "get_me"
