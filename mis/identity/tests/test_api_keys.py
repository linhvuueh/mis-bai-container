"""I/O Matrix story 7.1 phần A: cấp, liệt kê, thu hồi API key (API nội bộ, màn D12).

Gọi qua `django.test.Client` (chuỗi middleware thật) bằng phiên của một Điều độ/Quản
trị, kèm header `Idempotency-Key`. Ca đồng thời chạy thật trên PostgreSQL:
`django_db(transaction=True)`, hai luồng, gọi vỏ `@entrypoint`.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import timedelta
from http import HTTPStatus
from typing import Any
from uuid import uuid4

import pytest
from django.test import Client
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.identity import services
from mis.identity.models import ApiKey
from mis.identity.models import User
from mis.identity.rules import api_keys as api_key_rules
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes

pytestmark = pytest.mark.django_db

URL = "/api/api-keys"
SCOPE_TAKEN = "Hệ thống optimizer đã có key đang hoạt động; thu hồi key hiện tại trước."


@pytest.fixture
def dispatcher() -> User:
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def admin(dispatcher) -> Client:
    client = Client()
    client.force_login(dispatcher)
    return client


def issue(client: Client, scope: Any = "optimizer", *, key: str | None = None):
    return client.post(
        URL,
        data={"scope": scope},
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def revoke(client: Client, api_key_id: int | str, *, key: str | None = None):
    return client.post(
        f"{URL}/{api_key_id}/revoke",
        data="",
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


# ---------------------------------------------------------------------------
# Luật thuần.
# ---------------------------------------------------------------------------


def test_generated_key_is_well_formed_and_digest_is_sha256():
    key = api_key_rules.generate_key()

    assert key.startswith("mis_")
    assert api_key_rules.is_well_formed(key)
    assert api_key_rules.public_prefix(key) == key[:12]
    assert api_key_rules.digest(key) == hashlib.sha256(key.encode()).hexdigest()
    assert api_key_rules.generate_key() != key


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "mis_",
        "abc",
        "mis_" + "a" * 42,
        "mis_" + "a" * 44,
        "MIS_" + "a" * 43,
        "mis_" + "a" * 42 + "!",
    ],
)
def test_malformed_keys_are_rejected(raw: str):
    assert not api_key_rules.is_well_formed(raw)


# ---------------------------------------------------------------------------
# Cấp key.
# ---------------------------------------------------------------------------


def test_issue_returns_the_key_once_and_stores_only_its_digest(admin, dispatcher):
    response = issue(admin)

    assert response.status_code == HTTPStatus.CREATED
    body = response.json()
    key = body["key"]
    assert api_key_rules.is_well_formed(key)
    assert body["prefix"] == key[:12]
    assert (body["scope"], body["status"], body["replayed"]) == (
        "optimizer",
        "ACTIVE",
        False,
    )
    assert body["created_by"] == {"id": dispatcher.pk, "username": "dieu.do"}
    assert body["last_used_at"] is None
    assert body["revoked_at"] is None

    stored = ApiKey.objects.get(pk=body["id"])
    assert stored.digest == hashlib.sha256(key.encode()).hexdigest()
    row = ApiKey.objects.filter(pk=body["id"]).values().get()
    assert key not in json.dumps(row, default=str)

    # Danh sách không bao giờ có chuỗi key.
    listed = admin.get(URL).json()
    assert [item["id"] for item in listed] == [body["id"]]
    assert "key" not in listed[0]


def test_issue_writes_an_audit_entry_without_key_or_digest(admin, dispatcher):
    body = issue(admin).json()

    entry = AuditEntry.objects.get(action="API_KEY_ISSUE")
    assert (entry.actor_id, entry.object_type, entry.object_id, entry.object_code) == (
        dispatcher.pk,
        "ApiKey",
        body["id"],
        body["prefix"],
    )
    assert entry.before is None
    assert entry.after == {
        "scope": "optimizer",
        "prefix": body["prefix"],
        "status": "ACTIVE",
    }
    digest = ApiKey.objects.get(pk=body["id"]).digest
    dumped = json.dumps(
        [entry.before, entry.after, entry.object_code, entry.reason],
        default=str,
    )
    assert body["key"] not in dumped
    assert digest not in dumped


def test_replay_with_the_same_idempotency_key_has_no_key(admin):
    idempotency_key = str(uuid4())
    first = issue(admin, key=idempotency_key)

    again = issue(admin, key=idempotency_key)

    assert again.status_code == HTTPStatus.CREATED
    body = again.json()
    assert body["key"] is None
    assert body["replayed"] is True
    assert body["id"] == first.json()["id"]
    assert ApiKey.objects.count() == 1
    assert AuditEntry.objects.filter(action="API_KEY_ISSUE").count() == 1


def test_scope_with_an_active_key_is_refused(admin):
    issue(admin)

    response = issue(admin)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "INVALID_TRANSITION",
        "message": SCOPE_TAKEN,
        "fields": {},
    }
    assert ApiKey.objects.count() == 1


def test_each_scope_has_its_own_active_key(admin):
    for scope in ("optimizer", "ai", "unity"):
        assert issue(admin, scope).status_code == HTTPStatus.CREATED

    assert ApiKey.objects.filter(revoked_at__isnull=True).count() == 3  # noqa: PLR2004


def test_unknown_scope_is_422(admin):
    response = issue(admin, "mip")

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert "scope" in response.json()["fields"]
    assert not ApiKey.objects.exists()


def test_a_revoked_scope_can_be_issued_again(admin):
    first = issue(admin).json()
    revoke(admin, first["id"])

    second = issue(admin)

    assert second.status_code == HTTPStatus.CREATED
    assert second.json()["key"] != first["key"]
    listed = admin.get(URL).json()
    # Mới cấp trước.
    assert [(item["id"], item["status"]) for item in listed] == [
        (second.json()["id"], "ACTIVE"),
        (first["id"], "REVOKED"),
    ]


@pytest.mark.django_db(transaction=True)
def test_concurrent_issues_for_one_scope_only_one_succeeds():
    actor = user_actor(UserFactory.create(username="dieu.do"))

    successes, errors = split_outcomes(
        run_together(
            lambda: services.issue_api_key(actor, "optimizer"),
            lambda: services.issue_api_key(actor, "optimizer"),
        ),
    )

    assert len(successes) == 1
    assert len(errors) == 1
    assert (errors[0].code, errors[0].message) == (
        ErrorCode.INVALID_TRANSITION,
        SCOPE_TAKEN,
    )
    assert ApiKey.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_constraint_violation_without_the_lock_is_the_same_409(monkeypatch):
    """Bỏ khóa advisory: cả hai lần cấp cùng qua bước kiểm, ràng buộc duy nhất của CSDL
    chặn lần ghi sau, và lỗi vẫn là 409 với cùng câu (không 500)."""
    actor = user_actor(UserFactory.create(username="dieu.do"))
    barrier = threading.Barrier(2)

    def meet_instead_of_lock(namespace, key) -> None:
        barrier.wait(timeout=10)

    monkeypatch.setattr(services, "advisory_xact_lock", meet_instead_of_lock)

    successes, errors = split_outcomes(
        run_together(
            lambda: services.issue_api_key(actor, "optimizer"),
            lambda: services.issue_api_key(actor, "optimizer"),
        ),
    )

    assert len(successes) == 1
    assert len(errors) == 1
    assert (errors[0].code, errors[0].message) == (
        ErrorCode.INVALID_TRANSITION,
        SCOPE_TAKEN,
    )


# ---------------------------------------------------------------------------
# Thu hồi.
# ---------------------------------------------------------------------------


def test_revoke_marks_the_key_revoked_and_audits(admin, dispatcher):
    issued = issue(admin).json()

    response = revoke(admin, issued["id"])

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["status"] == "REVOKED"
    assert body["revoked_at"] is not None
    assert "key" not in body
    stored = ApiKey.objects.get(pk=issued["id"])
    assert stored.revoked_by_id == dispatcher.pk
    entry = AuditEntry.objects.get(action="API_KEY_REVOKE")
    assert (entry.object_id, entry.object_code) == (issued["id"], issued["prefix"])
    assert entry.before == {
        "scope": "optimizer",
        "prefix": issued["prefix"],
        "status": "ACTIVE",
    }
    assert entry.after == {
        "scope": "optimizer",
        "prefix": issued["prefix"],
        "status": "REVOKED",
    }
    assert services.resolve_api_key(issued["key"]) is None


def test_revoking_twice_is_409(admin):
    issued = issue(admin).json()
    revoke(admin, issued["id"])

    response = revoke(admin, issued["id"])

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "INVALID_TRANSITION"
    assert response.json()["message"] == f"Key {issued['prefix']}… đã thu hồi."
    assert AuditEntry.objects.filter(action="API_KEY_REVOKE").count() == 1


def test_revoking_a_missing_key_is_404(admin):
    response = revoke(admin, 999999999)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"


def test_revoke_replay_returns_the_saved_response(admin):
    issued = issue(admin).json()
    idempotency_key = str(uuid4())
    first = revoke(admin, issued["id"], key=idempotency_key)

    again = revoke(admin, issued["id"], key=idempotency_key)

    assert again.status_code == HTTPStatus.OK
    assert again.json() == first.json()


# ---------------------------------------------------------------------------
# Quyền.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role is not Role.DISPATCHER_ADMIN],
    ids=str,
)
def test_other_roles_are_denied(role: Role, admin):
    issued = issue(admin).json()
    client = Client()
    client.force_login(UserFactory.create(username="khac", role=role))

    responses = [client.get(URL), issue(client, "ai"), revoke(client, issued["id"])]

    assert [r.status_code for r in responses] == [HTTPStatus.FORBIDDEN] * 3
    assert {r.json()["code"] for r in responses} == {"PERMISSION_DENIED"}
    assert ApiKey.objects.count() == 1
    assert ApiKey.objects.get().revoked_at is None


def test_anonymous_is_401():
    assert Client().get(URL).status_code == HTTPStatus.UNAUTHORIZED


# ---------------------------------------------------------------------------
# Tra key cho API ngoài (`resolve_api_key`) và `last_used_at`.
# ---------------------------------------------------------------------------


def test_resolve_returns_id_scope_prefix_and_rejects_unknown_keys(admin):
    issued = issue(admin, "unity").json()

    resolved = services.resolve_api_key(issued["key"])

    assert resolved is not None
    assert (resolved.id, resolved.scope, resolved.prefix) == (
        issued["id"],
        "unity",
        issued["prefix"],
    )
    assert services.resolve_api_key(api_key_rules.generate_key()) is None
    assert services.resolve_api_key("khong-phai-key") is None


def test_last_used_at_is_updated_at_most_every_60_seconds(admin):
    issued = issue(admin).json()
    api_key = ApiKey.objects.get(pk=issued["id"])

    services.resolve_api_key(issued["key"])
    api_key.refresh_from_db()
    first = api_key.last_used_at
    assert first is not None

    # Dùng lại ngay: không ghi lại.
    services.resolve_api_key(issued["key"])
    api_key.refresh_from_db()
    assert api_key.last_used_at == first

    # Mốc cũ 30 giây: vẫn không ghi.
    thirty_ago = timezone.now() - timedelta(seconds=30)
    ApiKey.objects.filter(pk=api_key.pk).update(last_used_at=thirty_ago)
    services.resolve_api_key(issued["key"])
    api_key.refresh_from_db()
    assert api_key.last_used_at == thirty_ago

    # Mốc cũ hơn 60 giây: ghi mốc mới.
    long_ago = timezone.now() - timedelta(seconds=61)
    ApiKey.objects.filter(pk=api_key.pk).update(last_used_at=long_ago)
    services.resolve_api_key(issued["key"])
    api_key.refresh_from_db()
    assert api_key.last_used_at > long_ago + timedelta(seconds=60)
    assert admin.get(URL).json()[0]["last_used_at"] is not None


def test_issued_key_is_not_in_repr():
    actor = user_actor(UserFactory.create(username="dieu.do"))

    issued = services.issue_api_key(actor, "ai")

    assert issued.key not in repr(issued)
