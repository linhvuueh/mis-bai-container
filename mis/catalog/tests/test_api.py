"""I/O Matrix story 2.1 phần A, dòng "Đọc": `GET /api/blocks` (`list_blocks`).

Gọi qua `django.test.Client` (chuỗi middleware thật). Điều độ/Quản trị và Quản lý đọc
được đủ 24 block theo thứ tự vị trí; vai trò khác 403.
"""

from __future__ import annotations

from http import HTTPStatus

import pytest
from django.db import transaction
from django.test import Client

from mis.catalog import services
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

URL = "/api/blocks"
READERS = (Role.DISPATCHER_ADMIN, Role.MANAGER)
POSITIONS = [*(f"F{n}" for n in range(1, 13)), *(f"H{n}" for n in range(1, 13))]
BLOCK_FIELDS = {
    "code",
    "rows",
    "bays",
    "tiers",
    "tier_limit",
    "direction",
    "special_zone",
    "reefer_plugs",
    "layout_version",
    "is_code_locked",
}


def client_for(role: Role) -> Client:
    client = Client()
    client.force_login(UserFactory.create(role=role))
    return client


@pytest.mark.parametrize("role", READERS, ids=str)
def test_readers_get_every_block_in_map_order(role):
    create_default_blocks()

    response = client_for(role).get(URL)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert set(body) == {"items", "count"}
    assert body["count"] == 24  # noqa: PLR2004
    assert [item["code"] for item in body["items"]] == POSITIONS
    assert all(set(item) == BLOCK_FIELDS for item in body["items"])


def test_each_item_has_the_layout_fields_and_an_unlocked_code():
    create_default_blocks()

    items = {
        item["code"]: item for item in client_for(Role.MANAGER).get(URL).json()["items"]
    }

    assert items["H11"] == {
        "code": "H11",
        "rows": 6,
        "bays": 75,
        "tiers": 4,
        "tier_limit": 4,
        "direction": "EXPORT",
        "special_zone": "REEFER",
        "reefer_plugs": 150,
        "layout_version": 1,
        "is_code_locked": False,
    }
    assert items["F10"]["special_zone"] == "DG"
    assert all(item["is_code_locked"] is False for item in items.values())


def test_is_code_locked_reads_code_used():
    """Story 2.5: cờ bật khi mã block đã được dùng (cột `code_used`, `yard.place`/`move`
    đánh dấu); block khác vẫn false."""
    create_default_blocks()
    Block.objects.filter(code__in=["F1", "H12"]).update(code_used=True)

    items = {
        item["code"]: item["is_code_locked"]
        for item in client_for(Role.MANAGER).get(URL).json()["items"]
    }

    assert {code for code, locked in items.items() if locked} == {"F1", "H12"}


def test_mark_block_code_used_sets_the_flag_once():

    block = create_default_blocks()[0]
    with transaction.atomic():
        services.mark_block_code_used(block.pk)
        services.mark_block_code_used(block.pk)

    block.refresh_from_db()
    assert block.code_used is True
    assert services.block_snapshots([block.pk])[block.pk].code_used is True
    with pytest.raises(AssertionError, match="@entrypoint"):
        services.mark_block_code_used(block.pk)


def test_order_does_not_depend_on_insert_order():
    for block in reversed(create_default_blocks()):
        Block.objects.filter(pk=block.pk).delete()
        block.pk = None
        block.save()

    response = client_for(Role.DISPATCHER_ADMIN).get(URL)

    assert [item["code"] for item in response.json()["items"]] == POSITIONS


def test_empty_yard_is_an_empty_list():
    response = client_for(Role.DISPATCHER_ADMIN).get(URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"items": [], "count": 0}


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role not in READERS],
    ids=str,
)
def test_other_roles_are_403(role):
    create_default_blocks()

    response = client_for(role).get(URL)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"
