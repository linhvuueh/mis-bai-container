"""I/O Matrix story 2.2 phần A: `POST /api/equipment/{code}/status`
(`set_equipment_status`).

Dòng "Bảo trì", "Đổi trùng", "Gửi lại" và "Quyền" (đổi trạng thái), cùng chỗ gắn phản
ứng của Epic 4 sau khi RTG đổi trạng thái. Gọi qua `django.test.Client` (chuỗi
middleware thật) kèm header `Idempotency-Key`.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest

from mis.audit.models import AuditEntry
from mis.catalog.models import Equipment
from mis.catalog.rules.equipment import EquipmentStatus
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.models import IdempotencyRecord
from mis.common.roles import Role
from mis.operations import services
from mis.operations.tests.helpers import block_rtg_state
from mis.operations.tests.helpers import client_for
from mis.operations.tests.helpers import equipment_state
from mis.operations.tests.helpers import send

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

# Giá trị mặc định của `key`: sinh một UUID mới cho mỗi lần gọi.
NEW_KEY = object()


def set_status(client: Client, code: str, status: Any, *, key: Any = NEW_KEY):
    """POST đổi trạng thái; `key=None` thì không gửi `Idempotency-Key`."""
    headers = {}
    if key is NEW_KEY:
        headers["Idempotency-Key"] = str(uuid4())
    elif key is not None:
        headers["Idempotency-Key"] = str(key)
    return send(client, "post", f"/{code}/status", {"status": status}, **headers)


# ---------------------------------------------------------------------------
# Bảo trì.
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("blocks")
def test_maintenance_keeps_the_blocks_and_logs_before_after(admin, dispatcher):
    rtg = create_equipment("RTG-07", blocks=("F5", "F6"))
    blocks_before = block_rtg_state()

    response = set_status(admin, "RTG-07", "MAINTENANCE")

    assert response.status_code == HTTPStatus.OK, response.json()
    assert response.json() == {
        "id": rtg.pk,
        "code": "RTG-07",
        "type": "RTG",
        "status": "MAINTENANCE",
        "version": 2,
        "blocks": ["F5", "F6"],
    }
    rtg.refresh_from_db()
    assert (rtg.status, rtg.version) == ("MAINTENANCE", 2)
    # Block giữ nguyên RTG và `rtg_version`.
    assert block_rtg_state() == blocks_before
    entry = AuditEntry.objects.get()
    assert entry.action == "EQUIPMENT_STATUS"
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "Equipment",
        rtg.pk,
        "RTG-07",
    )
    assert entry.actor_id == dispatcher.pk
    assert (entry.before, entry.after) == (
        {"status": "ACTIVE"},
        {"status": "MAINTENANCE"},
    )
    assert entry.reason == ""


def test_back_to_active_and_sts_work_the_same(admin):
    create_equipment("QC15", "STS", status="MAINTENANCE")

    response = set_status(admin, "qc15", "ACTIVE")

    assert response.status_code == HTTPStatus.OK
    assert (response.json()["status"], response.json()["version"]) == ("ACTIVE", 2)
    assert AuditEntry.objects.get().after == {"status": "ACTIVE"}


# ---------------------------------------------------------------------------
# Đổi trùng.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "message"),
    [("MAINTENANCE", "RTG-07 đang bảo trì."), ("ACTIVE", "RTG-07 đang hoạt động.")],
)
def test_same_status_is_409_and_changes_nothing(admin, status, message):
    create_equipment("RTG-07", status=status)
    before = equipment_state()

    response = set_status(admin, "RTG-07", status)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "INVALID_TRANSITION",
        "message": message,
        "fields": {},
    }
    assert equipment_state() == before
    assert not AuditEntry.objects.exists()
    # Từ chối thì không lưu phản hồi cho key (rollback cả bản ghi).
    assert not IdempotencyRecord.objects.exists()


# ---------------------------------------------------------------------------
# Gửi lại cùng key.
# ---------------------------------------------------------------------------


def test_resent_with_the_same_key_returns_the_stored_response(admin, dispatcher):
    rtg = create_equipment("RTG-07")
    key = uuid4()
    first = set_status(admin, "RTG-07", "MAINTENANCE", key=key)

    again = set_status(admin, "RTG-07", "MAINTENANCE", key=key)

    assert again.status_code == first.status_code == HTTPStatus.OK
    assert again.json() == first.json()
    rtg.refresh_from_db()
    assert (rtg.status, rtg.version) == ("MAINTENANCE", 2)
    assert AuditEntry.objects.count() == 1
    record = IdempotencyRecord.objects.get()
    assert (record.user_id, record.route) == (
        dispatcher.pk,
        f"set_equipment_status/{rtg.pk}",
    )


def test_resent_key_with_a_lowercase_code_is_the_same_request(admin):
    """Id đối tượng của key là id thiết bị, nên `rtg-07` và `RTG-07` là một."""
    create_equipment("RTG-07")
    key = uuid4()
    first = set_status(admin, "RTG-07", "MAINTENANCE", key=key)

    again = set_status(admin, "rtg-07", "MAINTENANCE", key=key)

    assert again.status_code == HTTPStatus.OK
    assert again.json() == first.json()
    assert AuditEntry.objects.count() == 1


def test_same_key_with_another_status_is_422_mismatch(admin):
    create_equipment("RTG-07")
    key = uuid4()
    set_status(admin, "RTG-07", "MAINTENANCE", key=key)

    response = set_status(admin, "RTG-07", "ACTIVE", key=key)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "IDEMPOTENCY_MISMATCH"
    assert Equipment.objects.get().status == "MAINTENANCE"


@pytest.mark.parametrize(
    ("key", "message"),
    [(None, "Bắt buộc nhập."), ("khong-phai-uuid", "Giá trị không hợp lệ.")],
    ids=["thieu", "khong-phai-uuid"],
)
def test_missing_or_invalid_key_is_422_and_changes_nothing(admin, key, message):
    create_equipment("RTG-07")
    before = equipment_state()

    response = set_status(admin, "RTG-07", "MAINTENANCE", key=key)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["fields"] == {"Idempotency-Key": [message]}
    assert equipment_state() == before
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize(
    ("status", "fields"),
    [
        ("BROKEN", {"status": ["Giá trị không nằm trong danh sách cho phép."]}),
        (None, {"status": ["Giá trị không nằm trong danh sách cho phép."]}),
    ],
    ids=["la", "null"],
)
def test_wrong_status_is_422(admin, status, fields):
    create_equipment("RTG-07")

    response = set_status(admin, "RTG-07", status)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["fields"] == fields
    assert Equipment.objects.get().status == "ACTIVE"


def test_unknown_equipment_is_404_and_stores_no_reply(admin):
    response = set_status(admin, "RTG-99", "MAINTENANCE")

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"
    assert not IdempotencyRecord.objects.exists()


# ---------------------------------------------------------------------------
# Chỗ gắn phản ứng của Epic 4.
# ---------------------------------------------------------------------------


def test_rtg_status_hook_runs_after_the_write(admin, dispatcher, monkeypatch):
    """Hook nhận tác nhân, id RTG, trạng thái mới và các lệnh đã khóa (ở đây không có
    lệnh nào); lúc đó trạng thái mới đã ghi (cùng transaction)."""
    rtg = create_equipment("RTG-07")
    seen: list[Any] = []

    def hook(actor, rtg_id, status, orders):
        seen.append(
            (
                actor.id,
                rtg_id,
                status,
                dict(orders),
                Equipment.objects.get(pk=rtg_id).status,
            ),
        )

    monkeypatch.setattr(services, "after_rtg_status_change", hook)

    set_status(admin, "RTG-07", "MAINTENANCE")

    assert seen == [
        (dispatcher.pk, rtg.pk, EquipmentStatus.MAINTENANCE, {}, "MAINTENANCE"),
    ]


def test_status_hook_is_not_called_for_sts(admin, monkeypatch):
    create_equipment("QC15", "STS")
    calls: list[int] = []
    monkeypatch.setattr(
        services,
        "after_rtg_status_change",
        lambda actor, rtg_id, status, orders: calls.append(rtg_id),
    )

    response = set_status(admin, "QC15", "MAINTENANCE")

    assert response.status_code == HTTPStatus.OK
    assert calls == []


def test_status_hook_refusal_saves_nothing(admin, monkeypatch):
    """Epic 4 ném lỗi ở hook: không đổi trạng thái, không nhật ký, không lưu phản
    hồi."""
    create_equipment("RTG-07")
    before = equipment_state()

    def refuse(actor, rtg_id, status, orders):
        raise DomainError(ErrorCode.BLOCKS_BUSY)

    monkeypatch.setattr(services, "after_rtg_status_change", refuse)

    response = set_status(admin, "RTG-07", "MAINTENANCE")

    assert response.status_code == HTTPStatus.CONFLICT
    assert equipment_state() == before
    assert not AuditEntry.objects.exists()
    assert not IdempotencyRecord.objects.exists()


def test_status_hook_without_orders_writes_nothing(dispatcher):
    """Không có lệnh nào đã khóa thì hook không ghi gì (phản ứng thật của 4.10 có test
    ở `test_rtg_recompute.py`)."""
    services.after_rtg_status_change(
        user_actor(dispatcher),
        1,
        EquipmentStatus.MAINTENANCE,
        {},
    )

    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Quyền.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role is not Role.DISPATCHER_ADMIN],
    ids=str,
)
def test_other_roles_are_403_and_change_nothing(role):
    create_equipment("RTG-07")
    before = equipment_state()

    response = set_status(client_for(role), "RTG-07", "MAINTENANCE")

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"
    assert equipment_state() == before
    assert not AuditEntry.objects.exists()
    assert not IdempotencyRecord.objects.exists()
