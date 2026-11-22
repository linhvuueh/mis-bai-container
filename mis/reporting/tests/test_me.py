"""I/O Matrix story 1.3 và 1.4: GET /api/me (thuộc `reporting`, chỉ đọc)."""

from __future__ import annotations

from http import HTTPStatus

import pytest

from mis.common.permissions import ALL_ROLES
from mis.common.permissions import PERMISSIONS
from mis.common.permissions import PUBLIC
from mis.common.permissions import permissions_for
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

URL = "/api/me"


def expected_permissions(role: Role) -> list[str]:
    """Đọc thẳng từ `PERMISSIONS`: dòng không công khai có vai trò này, sắp xếp."""
    return sorted(
        operation_id
        for operation_id, rule in PERMISSIONS.items()
        if rule is not PUBLIC and role in rule
    )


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
        "permissions": expected_permissions(Role.DISPATCHER_ADMIN),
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
        "permissions": expected_permissions(Role.GATE),
    }


@pytest.mark.parametrize("role", list(Role), ids=str)
def test_me_permissions_follow_the_matrix_for_each_role(client, role: Role):
    client.force_login(UserFactory.create(role=role))

    permissions = client.get(URL).json()["permissions"]

    assert permissions == expected_permissions(role)
    assert permissions == permissions_for(role)
    # Không gồm API công khai.
    public = {op for op, rule in PERMISSIONS.items() if rule is PUBLIC}
    assert public.isdisjoint(permissions)


def test_me_permissions_differ_by_role(client, monkeypatch):
    """Dòng chỉ cho một vai trò: vai trò đó thấy, vai trò khác không; có sắp xếp."""
    monkeypatch.setitem(PERMISSIONS, "a_chi_cong", frozenset({Role.GATE}))
    monkeypatch.setitem(PERMISSIONS, "z_cong_khai", PUBLIC)
    monkeypatch.setitem(PERMISSIONS, "b_moi_vai_tro", ALL_ROLES)

    client.force_login(UserFactory.create(username="miko.gate", role=Role.GATE))
    gate = client.get(URL).json()["permissions"]
    client.force_login(UserFactory.create(username="milo.quanly", role=Role.MANAGER))
    manager = client.get(URL).json()["permissions"]

    assert gate == expected_permissions(Role.GATE)
    assert manager == expected_permissions(Role.MANAGER)
    assert "a_chi_cong" in gate
    assert "a_chi_cong" not in manager
    assert "b_moi_vai_tro" in gate
    assert "b_moi_vai_tro" in manager
    assert "z_cong_khai" not in gate + manager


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
