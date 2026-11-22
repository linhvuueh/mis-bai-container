"""I/O Matrix story 1.6, dòng "Đọc nhật ký": `GET /api/audit-entries`.

Bản ghi tạo thẳng bằng ORM (INSERT vẫn được, trigger chỉ chặn UPDATE/DELETE) để đặt
được `occurred_at` khác nhau hoặc trùng nhau; cách ghi thật (`record`) kiểm ở
test_record.py.
"""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import Any
from uuid import uuid4

import pytest
from django.test import Client

from config.api import api
from mis.audit.models import AuditEntry
from mis.audit.rules.filters import ACTOR_KIND_REQUIRED
from mis.audit.rules.filters import OBJECT_TYPE_REQUIRED
from mis.audit.rules.filters import TO_NOT_AFTER_FROM
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.pagination import INVALID_CURSOR
from mis.common.pagination import encode_cursor
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

URL = "/api/audit-entries"
T0 = datetime(2026, 11, 23, 8, 0, tzinfo=UTC)


def make_entry(**overrides: Any) -> AuditEntry:
    values = {
        "occurred_at": T0,
        "actor_kind": "SYSTEM",
        "actor_id": None,
        "actor_label": "Hệ thống",
        "action": "USER_CREATE",
        "object_type": "User",
        "object_id": 1,
        "object_code": "quantri",
        "correlation_id": uuid4(),
    }
    values.update(overrides)
    return AuditEntry.objects.create(**values)


def newest_first(entries: list[AuditEntry]) -> list[int]:
    return [
        entry.pk
        for entry in sorted(entries, key=lambda e: (e.occurred_at, e.pk), reverse=True)
    ]


@pytest.fixture
def reader() -> Client:
    client = Client()
    client.force_login(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    return client


def get_ids(client: Client, **params) -> list[int]:
    response = client.get(URL, params)
    assert response.status_code == HTTPStatus.OK, response.json()
    return [item["id"] for item in response.json()["items"]]


# ---------------------------------------------------------------------------
# Quyền.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", list(Role), ids=str)
def test_only_dispatcher_admin_and_manager_can_read(role: Role):
    make_entry()
    client = Client()
    client.force_login(UserFactory.create(role=role))

    response = client.get(URL)

    if role in {Role.DISPATCHER_ADMIN, Role.MANAGER}:
        assert response.status_code == HTTPStatus.OK
        assert len(response.json()["items"]) == 1
    else:
        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json() == {
            "code": "PERMISSION_DENIED",
            "message": ERROR_MESSAGES[ErrorCode.PERMISSION_DENIED],
            "fields": {},
        }


def test_anonymous_is_401(client: Client):
    assert client.get(URL).status_code == HTTPStatus.UNAUTHORIZED


def test_there_is_no_write_operation_on_audit_entries():
    """NFR-09: không có API sửa hay xóa nhật ký, kể cả cho Điều độ/Quản trị."""
    paths = api.get_openapi_schema()["paths"]
    operations = {
        (path, method)
        for path, item in paths.items()
        if path.startswith(URL)
        for method in item
    }

    assert operations == {(URL, "get")}


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_write_methods_are_rejected(reader: Client, method: str):
    entry = make_entry()

    response = getattr(reader, method)(URL)
    on_item = getattr(reader, method)(f"{URL}/{entry.pk}")

    assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert on_item.status_code == HTTPStatus.NOT_FOUND
    assert AuditEntry.objects.get() == entry


# ---------------------------------------------------------------------------
# Nội dung và thứ tự.
# ---------------------------------------------------------------------------


def test_item_shape(reader: Client):
    correlation_id = uuid4()
    entry = make_entry(
        actor_kind="USER",
        actor_id=12,
        actor_label="milo",
        on_behalf_of=None,
        action="USER_INITIAL_PASSWORD_SET",
        object_id=12,
        object_code="milo",
        before={"must_change_password": True},
        after={"must_change_password": False},
        reason="",
        correlation_id=correlation_id,
    )

    body = reader.get(URL).json()

    assert body == {
        "items": [
            {
                "id": entry.pk,
                "occurred_at": "2026-11-23T08:00:00Z",
                "actor_kind": "USER",
                "actor_id": 12,
                "actor_label": "milo",
                "on_behalf_of": None,
                "action": "USER_INITIAL_PASSWORD_SET",
                "object_type": "User",
                "object_id": 12,
                "object_code": "milo",
                "before": {"must_change_password": True},
                "after": {"must_change_password": False},
                "reason": "",
                "correlation_id": str(correlation_id),
            },
        ],
        "next_cursor": None,
    }


def test_newest_first_with_ties_broken_by_id(reader: Client):
    entries = [
        make_entry(occurred_at=T0),
        make_entry(occurred_at=T0 + timedelta(minutes=5)),
        make_entry(occurred_at=T0),
        make_entry(occurred_at=T0 - timedelta(days=1)),
        make_entry(occurred_at=T0 + timedelta(minutes=5)),
    ]

    assert get_ids(reader) == newest_first(entries)


def test_empty_ledger(reader: Client):
    assert reader.get(URL).json() == {"items": [], "next_cursor": None}


# ---------------------------------------------------------------------------
# Phân trang keyset.
# ---------------------------------------------------------------------------


def test_pages_cover_every_entry_once_without_duplicates(reader: Client):
    # Nhiều bản ghi cùng thời điểm, để ranh giới trang rơi giữa một nhóm trùng giờ.
    entries = [
        make_entry(occurred_at=T0 + timedelta(seconds=index // 3))
        for index in range(11)
    ]
    seen: list[int] = []
    cursor = None
    pages = 0

    while True:
        params = {"limit": 3} | ({"cursor": cursor} if cursor else {})
        body = reader.get(URL, params).json()
        seen.extend(item["id"] for item in body["items"])
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break
        assert len(body["items"]) == 3  # noqa: PLR2004

    assert pages == 4  # noqa: PLR2004
    assert seen == newest_first(entries)
    assert len(set(seen)) == len(entries)


def test_new_entry_does_not_shift_the_next_page(reader: Client):
    """Bản ghi mới chen vào giữa hai lần đọc không làm trang sau lặp hay sót dòng."""
    entries = [make_entry(occurred_at=T0 + timedelta(minutes=i)) for i in range(4)]
    first = reader.get(URL, {"limit": 2}).json()

    make_entry(occurred_at=T0 + timedelta(hours=1))
    second = reader.get(URL, {"limit": 2, "cursor": first["next_cursor"]}).json()

    ids = [item["id"] for item in first["items"] + second["items"]]
    assert ids == newest_first(entries)
    assert second["next_cursor"] is None


def test_exact_multiple_of_limit_ends_with_a_null_cursor(reader: Client):
    for i in range(4):
        make_entry(occurred_at=T0 + timedelta(minutes=i))

    first = reader.get(URL, {"limit": 2}).json()
    second = reader.get(URL, {"limit": 2, "cursor": first["next_cursor"]}).json()

    assert first["next_cursor"] is not None
    assert len(second["items"]) == 2  # noqa: PLR2004
    assert second["next_cursor"] is None


def test_default_limit_is_50(reader: Client):
    AuditEntry.objects.bulk_create(
        [
            AuditEntry(
                occurred_at=T0 + timedelta(seconds=i),
                actor_kind="SYSTEM",
                actor_label="Hệ thống",
                action="USER_CREATE",
                object_type="User",
                object_id=i,
                correlation_id=uuid4(),
            )
            for i in range(51)
        ],
    )

    body = reader.get(URL).json()

    assert len(body["items"]) == 50  # noqa: PLR2004
    assert body["next_cursor"] is not None
    rest = reader.get(URL, {"cursor": body["next_cursor"]}).json()
    assert [item["object_id"] for item in rest["items"]] == [0]


def test_limit_200_is_allowed(reader: Client):
    make_entry()

    assert reader.get(URL, {"limit": 200}).status_code == HTTPStatus.OK


@pytest.mark.parametrize("limit", ["201", "0", "-1", "nhieu"])
def test_limit_outside_1_to_200_is_422(reader: Client, limit: str):
    response = reader.get(URL, {"limit": limit})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert list(body["fields"]) == ["limit"]


@pytest.mark.parametrize(
    "cursor",
    [
        "khong-phai-cursor",
        "MjAyNi0xMS0yM1QwODowMDowMCswMDowMHxtdW9p",  # "...|muoi"
    ],
)
def test_invalid_cursor_is_422_on_the_cursor_field(reader: Client, cursor: str):
    make_entry()

    response = reader.get(URL, {"cursor": cursor})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        "code": "VALIDATION_ERROR",
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": {"cursor": [INVALID_CURSOR]},
    }


def test_cursor_from_another_query_still_pages_by_time_and_id(reader: Client):
    """Cursor chỉ mang (thời điểm, id): dòng đứng sau mốc đó, mới nhất trước."""
    older = make_entry(occurred_at=T0 - timedelta(minutes=1))
    same_time_lower_id = make_entry(occurred_at=T0)
    marker = make_entry(occurred_at=T0)
    make_entry(occurred_at=T0 + timedelta(minutes=1))

    ids = get_ids(reader, cursor=encode_cursor(T0, marker.pk))

    assert ids == [same_time_lower_id.pk, older.pk]


# ---------------------------------------------------------------------------
# Bộ lọc.
# ---------------------------------------------------------------------------


def test_filter_by_actor_kind(reader: Client):
    system = make_entry(actor_kind="SYSTEM")
    make_entry(actor_kind="USER", actor_id=5, actor_label="milo")

    assert get_ids(reader, actor_kind="SYSTEM") == [system.pk]


def test_filter_by_actor_id(reader: Client):
    milo = make_entry(actor_kind="USER", actor_id=5, actor_label="milo")
    make_entry(actor_kind="USER", actor_id=6, actor_label="miko")
    make_entry(actor_kind="API_KEY", actor_id=5, actor_label="unity")
    make_entry()

    assert get_ids(reader, actor_kind="USER", actor_id=5) == [milo.pk]
    assert get_ids(reader, actor_kind="SYSTEM", actor_id=5) == []


def test_filter_by_object_type(reader: Client):
    user = make_entry(object_type="User")
    make_entry(object_type="Block")

    assert get_ids(reader, object_type="User") == [user.pk]


def test_filter_by_object_id(reader: Client):
    first = make_entry(object_type="User", object_id=1)
    make_entry(object_type="User", object_id=2)
    block = make_entry(object_type="Block", object_id=1)

    assert get_ids(reader, object_type="User", object_id=1) == [first.pk]
    assert get_ids(reader, object_type="Block", object_id=1) == [block.pk]


@pytest.mark.parametrize(
    ("params", "fields"),
    [
        ({"actor_id": 5}, {"actor_kind": [ACTOR_KIND_REQUIRED]}),
        ({"object_id": 1}, {"object_type": [OBJECT_TYPE_REQUIRED]}),
        (
            {"from": T0.isoformat(), "to": T0.isoformat()},
            {"to": [TO_NOT_AFTER_FROM]},
        ),
        (
            {"from": T0.isoformat(), "to": (T0 - timedelta(hours=1)).isoformat()},
            {"to": [TO_NOT_AFTER_FROM]},
        ),
    ],
    ids=["actor-id-thieu-loai", "object-id-thieu-loai", "from-bang-to", "from-sau-to"],
)
def test_ambiguous_filter_is_422_on_the_missing_field(reader: Client, params, fields):
    make_entry(actor_kind="USER", actor_id=5, actor_label="milo")

    response = reader.get(URL, params)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        "code": "VALIDATION_ERROR",
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": fields,
    }


@pytest.mark.parametrize(
    "param",
    ["cursor", "actor_kind", "actor_id", "object_type", "object_id", "from", "to"],
)
def test_blank_parameter_counts_as_absent(reader: Client, param: str):
    """`cursor=` là trang đầu; `object_type=` (và bộ lọc khác để trống) là không lọc."""
    entries = [make_entry(object_type="User"), make_entry(object_type="Block")]

    assert get_ids(reader, **{param: ""}) == newest_first(entries)
    assert get_ids(reader, **{param: "  "}) == newest_first(entries)


def test_filter_from_is_inclusive_and_to_is_exclusive(reader: Client):
    before = make_entry(occurred_at=T0 - timedelta(microseconds=1))
    at_from = make_entry(occurred_at=T0)
    inside = make_entry(occurred_at=T0 + timedelta(minutes=30))
    at_to = make_entry(occurred_at=T0 + timedelta(hours=1))

    to = T0 + timedelta(hours=1)
    assert get_ids(reader, **{"from": T0.isoformat()}) == newest_first(
        [at_from, inside, at_to],
    )
    assert get_ids(reader, to=to.isoformat()) == newest_first([before, at_from, inside])
    assert get_ids(reader, **{"from": T0.isoformat(), "to": to.isoformat()}) == (
        newest_first([at_from, inside])
    )


def test_filter_time_accepts_other_timezones(reader: Client):
    entry = make_entry(occurred_at=T0)  # 15:00 giờ Việt Nam

    assert get_ids(reader, **{"from": "2026-11-23T15:00:00+07:00"}) == [entry.pk]
    assert get_ids(reader, to="2026-11-23T15:00:00+07:00") == []


def test_filters_combine_with_pagination(reader: Client):
    wanted = [
        make_entry(object_id=9, occurred_at=T0 + timedelta(minutes=i)) for i in range(5)
    ]
    for i in range(5):
        make_entry(object_id=8, occurred_at=T0 + timedelta(minutes=i))

    query = {"object_type": "User", "object_id": 9, "limit": 3}
    first = reader.get(URL, query).json()
    second = reader.get(URL, query | {"cursor": first["next_cursor"]}).json()

    ids = [item["id"] for item in first["items"] + second["items"]]
    assert ids == newest_first(wanted)
    assert second["next_cursor"] is None


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"actor_kind": "ROBOT"}, "actor_kind"),
        ({"actor_id": "mot"}, "actor_id"),
        ({"object_id": "mot"}, "object_id"),
        ({"from": "hom-qua"}, "from"),
        ({"from": "2026-11-23T08:00:00"}, "from"),  # thiếu múi giờ
        ({"to": "2026-11-23"}, "to"),
    ],
)
def test_invalid_filter_is_422(reader: Client, params: dict, field: str):
    response = reader.get(URL, params)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert list(body["fields"]) == [field]
