"""I/O Matrix story 2.1 phần A: `POST /api/blocks/load-defaults`.

Operation `load_default_blocks`. Dòng "Nạp mặc định", "Nạp lại", "Gửi lại cùng key",
"Quyền ghi" (nạp), cùng tiêu chí chấp nhận "nạp rồi GET". Gọi qua `django.test.Client`
(chuỗi middleware thật) kèm header `Idempotency-Key`. Ca đồng thời chạy thật trên
PostgreSQL: `django_db(transaction=True)`, hai luồng (mỗi luồng một kết nối), gọi vỏ
`@entrypoint`.
"""

from __future__ import annotations

import threading
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.db import IntegrityError
from django.test import Client

from mis.audit.models import AuditEntry
from mis.catalog import services as catalog_services
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.models import IdempotencyRecord
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes
from mis.yard import services

if TYPE_CHECKING:
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

URL = "/api/blocks/load-defaults"
LIST_URL = "/api/blocks"
HAS_BLOCKS = "Bãi đã có block. Sửa từng block thay vì nạp lại."
POSITIONS = [*(f"F{n}" for n in range(1, 13)), *(f"H{n}" for n in range(1, 13))]
LAYOUT_KEYS = {
    "rows",
    "bays",
    "tiers",
    "tier_limit",
    "direction",
    "special_zone",
    "reefer_plugs",
}

# Giá trị mặc định của `key`: sinh một UUID mới cho mỗi lần gọi.
NEW_KEY = object()


@pytest.fixture
def dispatcher() -> User:
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def admin(dispatcher) -> Client:
    client = Client()
    client.force_login(dispatcher)
    return client


def load(client: Client, *, key: Any = NEW_KEY):
    """POST nạp mặc định; `key=None` thì không gửi `Idempotency-Key`."""
    headers = {}
    if key is NEW_KEY:
        headers["Idempotency-Key"] = str(uuid4())
    elif key is not None:
        headers["Idempotency-Key"] = str(key)
    return client.post(URL, data="", content_type="application/json", headers=headers)


# ---------------------------------------------------------------------------
# Nạp mặc định.
# ---------------------------------------------------------------------------


def test_load_creates_the_24_default_blocks(admin):
    response = load(admin)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["count"] == 24  # noqa: PLR2004
    assert [item["code"] for item in body["items"]] == POSITIONS
    # Trả danh sách như GET.
    assert body == admin.get(LIST_URL).json()
    assert Block.objects.count() == 24  # noqa: PLR2004
    for item in body["items"]:
        assert (item["rows"], item["bays"], item["tiers"], item["tier_limit"]) == (
            6,
            75,
            4,
            4,
        )
        assert item["layout_version"] == 1
        assert item["is_code_locked"] is False


def test_load_writes_one_block_create_per_block_by_the_caller(admin, dispatcher):
    load(admin)

    entries = list(AuditEntry.objects.order_by("object_id"))
    blocks = {block.pk: block for block in Block.objects.all()}
    assert len(entries) == 24  # noqa: PLR2004
    assert len({entry.correlation_id for entry in entries}) == 1
    for entry in entries:
        block = blocks[entry.object_id]
        assert entry.action == "BLOCK_CREATE"
        assert entry.object_type == "Block"
        assert entry.object_code == block.code
        assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
            "USER",
            dispatcher.pk,
            "dieu.do",
        )
        assert entry.before is None
        assert entry.after == {
            "rows": block.rows,
            "bays": block.bays,
            "tiers": block.tiers,
            "tier_limit": block.tier_limit,
            "direction": block.direction,
            "special_zone": block.special_zone,
            "reefer_plugs": block.reefer_plugs,
        }
        assert set(entry.after) == LAYOUT_KEYS


def test_load_then_get_matches_the_acceptance_criteria(admin):
    """Tiêu chí chấp nhận: 24 block, H11/H12 khu Reefer 150 ổ, F10/H10 khu DG, tổng
    số ô 43.200."""
    load(admin)

    manager = Client()
    manager.force_login(UserFactory.create(role=Role.MANAGER))
    items = {item["code"]: item for item in manager.get(LIST_URL).json()["items"]}

    assert len(items) == 24  # noqa: PLR2004
    for code in ("H11", "H12"):
        assert (items[code]["special_zone"], items[code]["reefer_plugs"]) == (
            "REEFER",
            150,
        )
    assert items["F10"]["special_zone"] == items["H10"]["special_zone"] == "DG"
    assert sum(i["rows"] * i["bays"] * i["tiers"] for i in items.values()) == 43_200  # noqa: PLR2004
    reefer_blocks = {code for code, i in items.items() if i["reefer_plugs"]}
    assert reefer_blocks == {"H11", "H12"}


def test_load_locks_every_new_block_in_ascending_id_order(admin, monkeypatch):
    locked: list[tuple[int, int]] = []
    original = services.advisory_xact_lock

    def spy(namespace, key):
        locked.append((int(namespace), key))
        original(namespace, key)

    monkeypatch.setattr(services, "advisory_xact_lock", spy)

    load(admin)

    ids = sorted(Block.objects.values_list("pk", flat=True))
    assert locked == [(2, block_id) for block_id in ids]


# ---------------------------------------------------------------------------
# Nạp lại.
# ---------------------------------------------------------------------------


def test_reload_is_409_and_changes_nothing(admin):
    load(admin)
    before = list(Block.objects.order_by("pk").values())

    response = load(admin)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "INVALID_TRANSITION",
        "message": HAS_BLOCKS,
        "fields": {},
    }
    assert list(Block.objects.order_by("pk").values()) == before
    assert AuditEntry.objects.count() == 24  # noqa: PLR2004


def test_load_is_refused_when_any_block_exists(admin):
    create_default_blocks()
    Block.objects.exclude(code="F1").delete()

    response = load(admin)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "INVALID_TRANSITION"
    assert list(Block.objects.values_list("code", flat=True)) == ["F1"]
    assert not AuditEntry.objects.exists()
    # Từ chối thì không lưu phản hồi cho key (rollback cả bản ghi).
    assert not IdempotencyRecord.objects.exists()


# ---------------------------------------------------------------------------
# Gửi lại cùng key.
# ---------------------------------------------------------------------------


def test_resent_with_the_same_key_returns_the_stored_response(admin, dispatcher):
    key = uuid4()
    first = load(admin, key=key)

    again = load(admin, key=key)

    assert again.status_code == first.status_code == HTTPStatus.OK
    assert again.json() == first.json()
    assert Block.objects.count() == 24  # noqa: PLR2004
    assert AuditEntry.objects.count() == 24  # noqa: PLR2004
    record = IdempotencyRecord.objects.get()
    assert (record.user_id, record.route) == (dispatcher.pk, "load_default_blocks/0")


@pytest.mark.parametrize(
    ("key", "message"),
    [(None, "Bắt buộc nhập."), ("khong-phai-uuid", "Giá trị không hợp lệ.")],
    ids=["thieu", "khong-phai-uuid"],
)
def test_missing_or_invalid_key_is_422_and_nothing_is_created(admin, key, message):
    response = load(admin, key=key)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["fields"] == {"Idempotency-Key": [message]}
    assert not Block.objects.exists()
    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Quyền ghi.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role is not Role.DISPATCHER_ADMIN],
    ids=str,
)
def test_other_roles_are_403_and_nothing_is_created(role):
    client = Client()
    client.force_login(UserFactory.create(role=role))

    response = load(client)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"
    assert not Block.objects.exists()
    assert not AuditEntry.objects.exists()
    assert not IdempotencyRecord.objects.exists()


# ---------------------------------------------------------------------------
# Hai lần nạp đồng thời (key khác nhau).
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_loads_create_the_blocks_once(monkeypatch):
    """Hai lần nạp cùng qua bước "chưa có block" (đọc file chờ cả hai luồng tới) rồi
    mới ghi: lần ghi sau gặp ràng buộc duy nhất của mã block và nhận 409, không 500."""
    actor = user_actor(UserFactory.create(username="dieu.do"))
    barrier = threading.Barrier(2)
    original = catalog_services.default_blocks

    def default_blocks_after_both_checked():
        barrier.wait(timeout=10)
        return original()

    monkeypatch.setattr(
        catalog_services,
        "default_blocks",
        default_blocks_after_both_checked,
    )

    successes, errors = split_outcomes(
        run_together(
            lambda: services.load_default_blocks(actor),
            lambda: services.load_default_blocks(actor),
        ),
    )

    assert len(successes) == 1
    assert successes[0].count == 24  # noqa: PLR2004
    assert len(errors) == 1
    assert (errors[0].code, errors[0].message) == (
        ErrorCode.INVALID_TRANSITION,
        HAS_BLOCKS,
    )
    assert isinstance(errors[0].__cause__, IntegrityError)
    assert Block.objects.count() == 24  # noqa: PLR2004
    assert AuditEntry.objects.filter(action="BLOCK_CREATE").count() == 24  # noqa: PLR2004
