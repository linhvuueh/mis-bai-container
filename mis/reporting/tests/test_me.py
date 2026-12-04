"""I/O Matrix story 1.3 và 1.4: GET /api/me (thuộc `reporting`, chỉ đọc); story 4.1
phần A: `shift`, phân công RTG của ca hiện tại (giờ máy chủ cố định)."""

from __future__ import annotations

from datetime import date
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.test import Client

from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.permissions import ALL_ROLES
from mis.common.permissions import PERMISSIONS
from mis.common.permissions import PUBLIC
from mis.common.permissions import permissions_for
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.helpers import vn

if TYPE_CHECKING:
    from datetime import datetime

    from mis.identity.models import User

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
        "shift": None,
        "lane": None,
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
        "shift": None,
        "lane": None,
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


# ---------------------------------------------------------------------------
# Story 4.1 phần A: `shift`, phân công RTG của ca hiện tại.
# ---------------------------------------------------------------------------


@pytest.fixture
def blocks() -> None:
    """24 block mặc định (ghi thẳng bằng ORM)."""
    create_default_blocks()


@pytest.fixture
def operator() -> User:
    return UserFactory.create(username="rtg001", role=Role.RTG_OPERATOR)


def me_at(monkeypatch, now: datetime, user: User) -> dict:
    """GET /api/me lúc `now` (giờ máy chủ cố định trước khi đăng nhập)."""
    freeze(monkeypatch, now)
    client = Client()
    client.force_login(user)
    response = client.get(URL)
    assert response.status_code == HTTPStatus.OK
    return response.json()


@pytest.mark.usefixtures("blocks")
def test_night_shift_after_midnight_is_the_current_assignment(monkeypatch, operator):
    """02:00 ngày 29 thuộc ca đêm ngày 28."""
    rtg = create_equipment("RTG-07", blocks=("F6", "F5"))
    row = make_assignment(rtg, operator, date(2026, 11, 28), "NIGHT")

    body = me_at(monkeypatch, vn(29, 2), operator)

    assert body["shift"] == {
        "id": row.pk,
        "rtg_code": "RTG-07",
        "rtg_status": "ACTIVE",
        "blocks": ["F5", "F6"],
        "blocks_label": "F5–F6",  # noqa: RUF001
        "date": "2026-11-28",
        "shift": "NIGHT",
        "shift_label": "Ca đêm",
    }


@pytest.mark.usefixtures("blocks")
def test_assignment_of_another_shift_is_not_current(monkeypatch, operator):
    rtg = create_equipment("RTG-07")
    make_assignment(rtg, operator, date(2026, 11, 29), "NIGHT")
    make_assignment(rtg, operator, date(2026, 11, 28), "DAY")

    # 18:00 ngày 28: ca ngày 28 vừa hết, ca đêm 29 chưa tới.
    assert me_at(monkeypatch, vn(28, 18), operator)["shift"] is None


def test_operator_without_assignment_has_null_shift(monkeypatch, operator):
    assert me_at(monkeypatch, vn(29, 7), operator)["shift"] is None


@pytest.mark.usefixtures("blocks")
def test_rtg_in_maintenance_shows_in_the_shift(monkeypatch, operator):
    rtg = create_equipment("RTG-07", status="MAINTENANCE", blocks=("F5", "F7"))
    make_assignment(rtg, operator, date(2026, 11, 29), "DAY")

    shift = me_at(monkeypatch, vn(29, 7), operator)["shift"]

    assert shift["rtg_status"] == "MAINTENANCE"
    assert (shift["blocks"], shift["blocks_label"]) == (["F5", "F7"], "F5, F7")


def test_rtg_without_blocks_has_an_empty_label(monkeypatch, operator):
    rtg = create_equipment("RTG-07")
    make_assignment(rtg, operator, date(2026, 11, 29), "DAY")

    shift = me_at(monkeypatch, vn(29, 17, 59), operator)["shift"]

    assert (shift["blocks"], shift["blocks_label"]) == ([], "")
    assert (shift["date"], shift["shift"], shift["shift_label"]) == (
        "2026-11-29",
        "DAY",
        "Ca ngày",
    )


def test_other_roles_always_have_null_shift(monkeypatch):
    """Tài khoản từng là Lái RTG rồi đổi vai trò: phân công cũ không hiện."""
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(create_equipment("RTG-07"), user, date(2026, 11, 29), "DAY")
    user.role = Role.GATE
    user.save(update_fields=["role"])

    assert me_at(monkeypatch, vn(29, 7), user)["shift"] is None
