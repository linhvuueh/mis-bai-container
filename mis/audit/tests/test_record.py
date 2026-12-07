"""I/O Matrix story 1.6: ghi sổ nhật ký kiểm toán (`audit.services.record`) và trigger.

- Ghi cùng transaction: lỗi sau `record()` thì cả thay đổi lẫn bản ghi đều mất.
- Từ chối nghiệp vụ (`DomainError`): không có bản ghi nào.
- SQL trực tiếp: UPDATE/DELETE bị PostgreSQL từ chối, dữ liệu không đổi.
- Dữ liệu cấm: ném lỗi, không ghi.
- `correlation_id` chung cho các bản ghi của một lời gọi `@entrypoint`.
"""

from __future__ import annotations

from datetime import UTC
from datetime import datetime
from typing import Any
from uuid import UUID
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import DatabaseError
from django.db import IntegrityError
from django.db import connection
from django.db import transaction

from mis.audit import services
from mis.audit.models import AuditEntry
from mis.common.actors import SYSTEM
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.actors import user_actor
from mis.common.correlation import current_correlation_id
from mis.common.entrypoint import LOCK_NOT_AVAILABLE
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role

pytestmark = pytest.mark.django_db

User = get_user_model()

MILO = Actor(kind=ActorKind.USER, id=7, label="milo")


def record_user_create(
    actor: Actor = SYSTEM,
    object_id: int = 1,
    **overrides: Any,
) -> None:
    values: dict[str, Any] = {
        "action": "USER_CREATE",
        "object_type": "User",
        "object_id": object_id,
        "object_code": "quantri",
        "after": {"role": "DISPATCHER_ADMIN", "must_change_password": True},
    }
    values.update(overrides)
    services.record(actor, **values)


@entrypoint
def record_once(actor: Actor = SYSTEM, **overrides: Any) -> None:
    record_user_create(actor, **overrides)


def test_record_writes_every_field():
    actor = Actor(kind=ActorKind.SYSTEM, on_behalf_of=12)

    @entrypoint
    def operation() -> None:
        services.record(
            actor,
            action="USER_INITIAL_PASSWORD_SET",
            object_type="User",
            object_id=12,
            object_code="milo",
            before={"must_change_password": True},
            after={"must_change_password": False},
            reason="Thử lý do",
        )

    operation()

    entry = AuditEntry.objects.get()
    assert entry.actor_kind == "SYSTEM"
    assert entry.actor_id is None
    assert entry.actor_label == "Hệ thống"
    assert entry.on_behalf_of == 12  # noqa: PLR2004
    assert entry.action == "USER_INITIAL_PASSWORD_SET"
    assert entry.object_type == "User"
    assert entry.object_id == 12  # noqa: PLR2004
    assert entry.object_code == "milo"
    assert entry.before == {"must_change_password": True}
    assert entry.after == {"must_change_password": False}
    assert entry.reason == "Thử lý do"
    assert isinstance(entry.correlation_id, UUID)


def test_user_actor_is_written_with_its_label():
    record_once(MILO)

    entry = AuditEntry.objects.get()
    assert (entry.actor_kind, entry.actor_id, entry.actor_label) == ("USER", 7, "milo")
    assert entry.on_behalf_of is None
    assert entry.before is None
    assert entry.reason == ""


def test_occurred_at_is_the_database_now():
    """`now()` của PostgreSQL là thời điểm bắt đầu transaction (ở đây: transaction bọc
    test), không phải giờ của tiến trình Python."""
    record_once()

    with connection.cursor() as cursor:
        cursor.execute("SELECT now()")
        (database_now,) = cursor.fetchone()
    assert AuditEntry.objects.get().occurred_at == database_now


def test_entries_of_one_call_share_the_correlation_id():
    @entrypoint
    def two_entities() -> None:
        record_user_create(object_id=1)
        record_user_create(object_id=2)

    two_entities()
    record_once(object_id=3)

    ids = dict(AuditEntry.objects.values_list("object_id", "correlation_id"))
    assert ids[1] == ids[2]
    assert ids[3] != ids[1]


# ---------------------------------------------------------------------------
# Cùng transaction với thay đổi; từ chối nghiệp vụ không ghi gì.
# ---------------------------------------------------------------------------


def test_error_after_record_rolls_back_the_change_and_the_entry():
    @entrypoint
    def create_then_crash() -> None:
        user = User.objects.create(username="cung-giao-dich", role=Role.GATE)
        record_user_create(object_id=user.pk, object_code=user.username)
        msg = "lỗi sau khi ghi"
        raise RuntimeError(msg)

    with pytest.raises(RuntimeError):
        create_then_crash()

    assert not User.objects.filter(username="cung-giao-dich").exists()
    assert not AuditEntry.objects.exists()


def test_domain_error_writes_no_entry():
    @entrypoint
    def refuse() -> None:
        record_user_create()
        raise DomainError(ErrorCode.PERMISSION_DENIED)

    with pytest.raises(DomainError):
        refuse()

    assert not AuditEntry.objects.exists()


def test_record_outside_a_transaction_is_an_assertion_error():
    with pytest.raises(AssertionError, match="transaction"):
        record_user_create()

    assert not AuditEntry.objects.exists()


def test_record_in_a_plain_atomic_without_entrypoint_is_an_assertion_error():
    """Không có lời gọi @entrypoint thì không có correlation_id."""
    with pytest.raises(AssertionError, match="@entrypoint"), transaction.atomic():
        record_user_create()

    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Dữ liệu cấm và lỗi lập trình khác: ném lỗi, không ghi.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"after": {"password": "Mat-khau-goc-1"}},
        {"before": {"email": "milo@example.com"}},
        {"after": {"driver": {"name": "Nguyễn Thanh Trúc"}}},
        {"after": {"truck_plate": "51C-123.45"}},
        {"after": {"plate_no": "51C-123.45"}},
        {"before": {"plateNo": "51C-123.45"}},
        {"after": {"driver": "Nguyễn Thanh Trúc"}},
        {"action": "user_create"},
        {"reason": "x" * 501},
        # Quá độ dài cột hoặc không mã hóa được JSON: ValueError trước INSERT, không
        # phải lỗi CSDL lúc ghi.
        {"action": "USER_" + "X" * 60},
        {"object_type": "U" * 65},
        {"object_code": "m" * 151},
        {"after": {"changed_at": datetime(2026, 11, 23, tzinfo=UTC)}},
        {"after": {"roles": {"GATE"}}},
    ],
    ids=[
        "password",
        "email",
        "ten-long-nhau",
        "bien-so",
        "plate-no",
        "plate-no-camel",
        "driver",
        "action-sai",
        "ly-do-dai",
        "action-dai",
        "object-type-dai",
        "object-code-dai",
        "datetime",
        "set",
    ],
)
def test_invalid_entry_raises_and_writes_nothing(overrides):
    with pytest.raises(ValueError):  # noqa: PT011 (thông điệp kiểm ở test_rules.py)
        record_once(**overrides)

    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize(
    ("actor", "match"),
    [
        (Actor(kind=ActorKind.USER, id=7), "label"),
        (Actor(kind=ActorKind.USER, id=7, label="m" * 151), "label"),
        (Actor(kind=ActorKind.USER, label="milo"), "phải có id"),
        (Actor(kind=ActorKind.API_KEY, label="unity"), "phải có id"),
        (Actor(kind=ActorKind.SYSTEM, id=3), "không có id"),
    ],
    ids=[
        "thieu-label",
        "label-dai",
        "user-thieu-id",
        "api-key-thieu-id",
        "system-co-id",
    ],
)
def test_inconsistent_actor_raises_and_writes_nothing(actor, match):
    with pytest.raises(ValueError, match=match):
        record_once(actor)

    assert not AuditEntry.objects.exists()


def test_user_actor_builds_a_user_actor_from_request_user():
    user = User.objects.create(username="milo.quanly", role=Role.MANAGER)

    actor = user_actor(user)

    assert actor == Actor(kind=ActorKind.USER, id=user.pk, label="milo.quanly")
    assert actor.on_behalf_of is None
    record_once(actor)
    entry = AuditEntry.objects.get()
    assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
        "USER",
        user.pk,
        "milo.quanly",
    )


# ---------------------------------------------------------------------------
# Thử lại (@entrypoint) cùng với sổ: lần đầu ghi rồi gặp khóa bận.
# ---------------------------------------------------------------------------


def test_retry_after_writing_an_entry_keeps_exactly_one_entry():
    seen: list[UUID | None] = []

    @entrypoint
    def write_then_lock_error() -> None:
        seen.append(current_correlation_id())
        record_user_create()
        if len(seen) == 1:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DO $$ BEGIN RAISE EXCEPTION 'khoa ban' "
                    f"USING ERRCODE = '{LOCK_NOT_AVAILABLE}'; END $$;",
                )

    write_then_lock_error()

    assert len(seen) == 2  # noqa: PLR2004
    entry = AuditEntry.objects.get()
    assert seen[0] == seen[1] == entry.correlation_id


# ---------------------------------------------------------------------------
# CheckConstraint `audit_entry_actor_kind_valid`.
# ---------------------------------------------------------------------------


def create_raw(actor_kind: str) -> AuditEntry:
    return AuditEntry.objects.create(
        actor_kind=actor_kind,
        actor_label="x",
        action="USER_CREATE",
        object_type="User",
        object_id=1,
        correlation_id=uuid4(),
    )


@pytest.mark.parametrize("actor_kind", ["", "ROBOT", "user"])
def test_database_refuses_an_unknown_actor_kind(actor_kind):
    with pytest.raises(IntegrityError), transaction.atomic():
        create_raw(actor_kind)

    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize("actor_kind", list(ActorKind), ids=str)
def test_database_accepts_every_actor_kind(actor_kind):
    create_raw(actor_kind)

    assert AuditEntry.objects.get().actor_kind == actor_kind


# ---------------------------------------------------------------------------
# Trigger PostgreSQL: chỉ ghi thêm, kể cả SQL chạy trực tiếp.
# ---------------------------------------------------------------------------

APPEND_ONLY = "chỉ ghi thêm"


def run_sql(sql: str, params: list | None = None) -> None:
    # Savepoint riêng: lỗi của câu lệnh không làm hỏng transaction bọc test.
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE audit_auditentry SET reason = 'sửa'",
        "UPDATE audit_auditentry SET after = NULL WHERE id = %s",
        "DELETE FROM audit_auditentry",
        "DELETE FROM audit_auditentry WHERE id = %s",
        # Trigger mức câu lệnh: câu không khớp dòng nào cũng bị từ chối.
        "UPDATE audit_auditentry SET reason = 'sửa' WHERE false",
        "DELETE FROM audit_auditentry WHERE false",
    ],
)
def test_direct_sql_update_or_delete_is_refused_and_nothing_changes(sql):
    record_once()
    stored = AuditEntry.objects.values().get()
    params = [stored["id"]] if "%s" in sql else None

    with pytest.raises(DatabaseError, match=APPEND_ONLY):
        run_sql(sql, params)

    assert AuditEntry.objects.values().get() == stored


def test_orm_update_save_and_delete_are_refused_too():
    record_once()
    entry = AuditEntry.objects.get()

    with pytest.raises(DatabaseError, match=APPEND_ONLY), transaction.atomic():
        AuditEntry.objects.filter(pk=entry.pk).update(reason="sửa")
    entry.reason = "sửa"
    with pytest.raises(DatabaseError, match=APPEND_ONLY), transaction.atomic():
        entry.save()
    with pytest.raises(DatabaseError, match=APPEND_ONLY), transaction.atomic():
        AuditEntry.objects.all().delete()

    assert AuditEntry.objects.get().reason == ""


def test_truncate_is_not_blocked():
    """Flush của test (TransactionTestCase) dùng TRUNCATE nên trigger không chặn nó."""
    record_once()

    run_sql("TRUNCATE audit_auditentry")

    assert not AuditEntry.objects.exists()


def test_model_has_no_relation_and_no_personal_field():
    fields = AuditEntry._meta.get_fields()  # noqa: SLF001

    assert [field.name for field in fields if field.is_relation] == []
    assert {field.name for field in fields} == {
        "id",
        "occurred_at",
        # Dấu giả lập (story 8.7), CSDL tự điền.
        "simulated",
        "actor_kind",
        "actor_id",
        "actor_label",
        "on_behalf_of",
        "action",
        "object_type",
        "object_id",
        "object_code",
        "before",
        "after",
        "reason",
        "correlation_id",
    }
