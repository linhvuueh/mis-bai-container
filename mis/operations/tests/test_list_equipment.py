"""Story 2.2 phần A: `GET /api/equipment` (`list_equipment`) và tiêu chí chấp nhận
"RTG-07 phụ trách F5, F6 rồi chuyển bảo trì".

Gọi qua `django.test.Client` (chuỗi middleware thật). Điều độ/Quản trị và Quản lý đọc
mọi thiết bị; Khách hàng và GATE 403 (dòng "Quyền" của I/O Matrix, phần đọc). Lái RTG
chỉ đọc RTG của mình từ story 4.1 (`test_shift_assignments.py`).
"""

from __future__ import annotations

from http import HTTPStatus
from uuid import uuid4

import pytest

from mis.catalog.tests.factories import create_equipment
from mis.common.roles import Role
from mis.operations.tests.helpers import URL
from mis.operations.tests.helpers import client_for
from mis.operations.tests.helpers import send

pytestmark = pytest.mark.django_db

READERS = (Role.DISPATCHER_ADMIN, Role.MANAGER)
ITEM_FIELDS = {"id", "code", "type", "status", "version", "blocks"}


@pytest.mark.parametrize("role", READERS, ids=str)
@pytest.mark.usefixtures("blocks")
def test_readers_get_sts_first_then_rtg_each_sorted_by_code(role):
    created = [
        create_equipment("RTG-08", blocks=("H12", "F2", "F10")),
        create_equipment("QC21", "STS"),
        create_equipment("RTG-07", status="MAINTENANCE", blocks=("F6", "F5")),
        create_equipment("QC15", "STS"),
        create_equipment("RTG-09"),
    ]

    response = client_for(role).get(URL)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert set(body) == {"items", "count"}
    assert body["count"] == 5  # noqa: PLR2004
    assert all(set(item) == ITEM_FIELDS for item in body["items"])
    assert [(i["code"], i["type"], i["blocks"]) for i in body["items"]] == [
        ("QC15", "STS", []),
        ("QC21", "STS", []),
        ("RTG-07", "RTG", ["F5", "F6"]),
        # Block theo vị trí trên sơ đồ, không theo thứ tự chữ.
        ("RTG-08", "RTG", ["F2", "F10", "H12"]),
        ("RTG-09", "RTG", []),
    ]
    statuses = {item["code"]: item["status"] for item in body["items"]}
    assert statuses["RTG-07"] == "MAINTENANCE"
    assert statuses["QC15"] == "ACTIVE"
    assert all(item["version"] == 1 for item in body["items"])
    # `id` là id thiết bị (Chuyển RTG gửi làm `rtg_id`; story 4.8 phần B).
    assert {item["code"]: item["id"] for item in body["items"]} == {
        equipment.code: equipment.pk for equipment in created
    }


def test_no_equipment_is_an_empty_list():
    response = client_for(Role.MANAGER).get(URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"items": [], "count": 0}


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role not in {*READERS, Role.RTG_OPERATOR}],
    ids=str,
)
def test_other_roles_are_403(role):
    """Lái RTG đọc được RTG của mình (story 4.1, `test_shift_assignments.py`); Khách
    hàng và GATE nhận 403."""
    create_equipment("RTG-07")

    response = client_for(role).get(URL)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"


@pytest.mark.usefixtures("blocks")
def test_acceptance_rtg_in_maintenance_keeps_its_blocks(admin):
    """Tiêu chí chấp nhận: RTG-07 phụ trách F5, F6 rồi chuyển bảo trì; GET trả
    `status` MAINTENANCE và `blocks` ["F5", "F6"]. Mọi bước qua API thật."""
    created = send(admin, "post", "", {"code": "rtg-07", "type": "RTG"})
    assigned = send(
        admin,
        "put",
        "/RTG-07/blocks",
        {"version": created.json()["version"], "blocks": ["F6", "F5"]},
    )
    maintenance = send(
        admin,
        "post",
        "/RTG-07/status",
        {"status": "MAINTENANCE"},
        **{"Idempotency-Key": str(uuid4())},
    )

    assert created.status_code == assigned.status_code == HTTPStatus.OK
    assert maintenance.status_code == HTTPStatus.OK
    items = client_for(Role.MANAGER).get(URL).json()["items"]
    rtg = next(item for item in items if item["code"] == "RTG-07")
    assert rtg["status"] == "MAINTENANCE"
    assert rtg["blocks"] == ["F5", "F6"]
