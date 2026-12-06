"""Story 2.5: sổ sự kiện vị trí (`OperationEvent`) và `audit.services.record_event`.

- Ràng buộc CSDL theo `kind` (ô nguồn/đích, `exit_via`) và theo `cause` (ORDER có lệnh),
  ghi thẳng bằng ORM để chắc CSDL tự giữ, không nhờ service.
- `record_event()`: chạy trong `@entrypoint`, ghi đủ trường, từ chối sự kiện sai trước
  INSERT (ValueError, không ghi gì).
- Trigger: UPDATE/DELETE bị PostgreSQL từ chối, kể cả SQL trực tiếp.
- Hằng số chép trong models khớp rules.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID
from uuid import uuid4

import pytest
from django.db import DatabaseError
from django.db import IntegrityError
from django.db import connection
from django.db import transaction

from mis.audit import models
from mis.audit import services
from mis.audit.models import OperationEvent
from mis.audit.rules import events
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.audit.rules.events import EventOrder
from mis.audit.rules.events import EventSlot
from mis.audit.rules.events import YardExit
from mis.common.actors import SYSTEM
from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.common.correlation import current_correlation_id
from mis.common.entrypoint import entrypoint
from mis.common.rules.slot import Slot

pytestmark = pytest.mark.django_db

NUMBER = "TCXU0759543"
MILO = Actor(kind=ActorKind.USER, id=7, label="milo", on_behalf_of=3)
F1 = EventSlot(block_id=1, slot=Slot.parse("F1-31-2-1"))
F2 = EventSlot(block_id=2, slot=Slot.parse("F2-10-1-1"))
ORDER = EventOrder(
    order_id=11,
    order_kind="GATE_IN",
    equipment_id=5,
    suggestion_source="FALLBACK",
    fallback_version="1",
)

SOURCE = {"src_block_id": 1, "src_block_code": "F1", "src_bay": 31, "src_row": 2}
TARGET = {"dst_block_id": 2, "dst_block_code": "F2", "dst_bay": 10, "dst_row": 1}


def raw(kind: str, **values: Any) -> OperationEvent:
    """Một sự kiện ghi thẳng bằng ORM (không qua service)."""
    fields: dict[str, Any] = {
        "kind": kind,
        "cause": "SEED",
        "container_id": 1,
        "container_number": NUMBER,
        "actor_kind": "SYSTEM",
        "correlation_id": uuid4(),
        **values,
    }
    return OperationEvent.objects.create(**fields)


def source(**overrides: Any) -> dict[str, Any]:
    return {**SOURCE, "src_tier": 1, **overrides}


def target(**overrides: Any) -> dict[str, Any]:
    return {**TARGET, "dst_tier": 1, **overrides}


@entrypoint
def record(actor: Actor = SYSTEM, **values: Any) -> tuple[int, UUID | None]:
    fields: dict[str, Any] = {
        "kind": EventKind.PLACE,
        "cause": EventCause.SEED,
        "container_id": 1,
        "container_number": NUMBER,
        "target": F1,
        **values,
    }
    return services.record_event(actor, **fields), current_correlation_id()


# ---------------------------------------------------------------------------
# Ràng buộc CSDL.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        ("PLACE", target()),
        ("MOVE", {**source(), **target()}),
        ("REMOVE", {**source(), "exit_via": "VESSEL"}),
        ("REMOVE", {**source(), "exit_via": "TRUCK"}),
    ],
    ids=["place", "move", "remove-vessel", "remove-truck"],
)
def test_database_accepts_each_kind_with_its_shape(kind, values):
    raw(kind, **values)

    assert OperationEvent.objects.get().kind == kind


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        ("PLACE", {}),
        ("PLACE", {**source(), **target()}),
        ("PLACE", {**target(), "exit_via": "TRUCK"}),
        ("MOVE", target()),
        ("MOVE", source()),
        ("REMOVE", source()),
        ("REMOVE", {**source(), **target(), "exit_via": "VESSEL"}),
        ("REMOVE", {**target(), "exit_via": "VESSEL"}),
        ("REMOVE", {**source(), "exit_via": "GATE"}),
        # Ô có một phần: thiếu tier, thiếu mã block, thiếu id block.
        ("PLACE", target(dst_tier=None)),
        ("PLACE", target(dst_block_code="")),
        ("PLACE", target(dst_block_id=None)),
        # Ngoài 1-99.
        ("PLACE", target(dst_tier=0)),
        ("PLACE", target(dst_bay=100)),
        ("TELEPORT", target()),
    ],
)
def test_database_refuses_a_wrong_shape(kind, values):
    with pytest.raises(IntegrityError), transaction.atomic():
        raw(kind, **values)

    assert not OperationEvent.objects.exists()


@pytest.mark.parametrize(
    "missing",
    [
        {"order_id": None},
        {"order_kind": ""},
        {"equipment_id": None},
    ],
)
def test_cause_order_needs_order_kind_and_equipment(missing):
    order = {"order_id": 11, "order_kind": "GATE_IN", "equipment_id": 5}

    with pytest.raises(IntegrityError), transaction.atomic():
        raw("PLACE", cause="ORDER", **target(), **{**order, **missing})
    raw("PLACE", cause="ORDER", **target(), **order)

    assert OperationEvent.objects.count() == 1


# ---------------------------------------------------------------------------
# Mốc cổng GATE_IN (story 5.4 phần A): không có ô, lệnh cổng có thể chưa có RTG.
# ---------------------------------------------------------------------------

GATE_ORDER = {"order_id": 11, "order_kind": "YARD_IN"}


@pytest.mark.parametrize("equipment_id", [None, 5])
def test_database_accepts_gate_in_without_slots_with_or_without_equipment(
    equipment_id,
):
    raw("GATE_IN", cause="ORDER", **GATE_ORDER, equipment_id=equipment_id)

    assert OperationEvent.objects.get().kind == "GATE_IN"


@pytest.mark.parametrize(
    "values",
    [
        target(),
        source(),
        {"exit_via": "TRUCK"},
        {"order_id": None},
        {"order_kind": ""},
    ],
    ids=["target", "source", "exit-via", "no-order", "no-order-kind"],
)
def test_database_refuses_gate_in_with_a_slot_or_without_its_order(values):
    with pytest.raises(IntegrityError), transaction.atomic():
        raw("GATE_IN", cause="ORDER", **{**GATE_ORDER, **values})

    assert not OperationEvent.objects.exists()


def test_record_event_writes_a_gate_in_milestone():
    order = EventOrder(
        order_id=11,
        order_kind="YARD_IN",
        equipment_id=None,
        suggestion_source="FALLBACK",
        fallback_version="1",
    )

    record(kind=EventKind.GATE_IN, cause=EventCause.ORDER, target=None, order=order)

    event = OperationEvent.objects.get()
    assert (event.kind, event.dst_block_code) == ("GATE_IN", "")
    assert event.equipment_id is None
    assert (event.order_id, event.suggestion_source) == (11, "FALLBACK")


@pytest.mark.parametrize(
    ("values", "match"),
    [
        ({"target": F1}, "không có ô đích"),
        ({"target": None, "source": F1}, "không có ô nguồn"),
        ({"target": None, "exit_via": YardExit.TRUCK}, "exit_via"),
    ],
)
def test_record_event_refuses_gate_in_with_a_slot(values, match):
    order = EventOrder(order_id=11, order_kind="YARD_IN", equipment_id=None)

    with pytest.raises(ValueError, match=match):
        record(kind=EventKind.GATE_IN, cause=EventCause.ORDER, order=order, **values)

    assert not OperationEvent.objects.exists()


# Mốc GATE_OUT (story 5.8 phần A): cùng dạng GATE_IN, lệnh là lệnh lấy ra (YARD_OUT).


def test_database_accepts_gate_out_without_slots():
    raw("GATE_OUT", cause="ORDER", order_id=12, order_kind="YARD_OUT", equipment_id=5)

    assert OperationEvent.objects.get().kind == "GATE_OUT"


@pytest.mark.parametrize(
    "values",
    [target(), source(), {"order_id": None}],
    ids=["target", "source", "no-order"],
)
def test_database_refuses_gate_out_with_a_slot_or_without_its_order(values):
    order = {"order_id": 12, "order_kind": "YARD_OUT"}
    with pytest.raises(IntegrityError), transaction.atomic():
        raw("GATE_OUT", cause="ORDER", **{**order, **values})

    assert not OperationEvent.objects.exists()


def test_record_event_writes_a_gate_out_milestone():
    order = EventOrder(order_id=12, order_kind="YARD_OUT", equipment_id=5)

    record(kind=EventKind.GATE_OUT, cause=EventCause.ORDER, target=None, order=order)

    event = OperationEvent.objects.get()
    assert (event.kind, event.order_id, event.equipment_id) == ("GATE_OUT", 12, 5)
    assert event.src_block_code == event.dst_block_code == ""


def test_position_event_with_an_order_still_needs_equipment():
    order = EventOrder(order_id=11, order_kind="YARD_IN", equipment_id=None)

    with pytest.raises(ValueError, match="equipment_id"):
        record(cause=EventCause.ORDER, order=order)

    assert not OperationEvent.objects.exists()


@pytest.mark.parametrize("cause", ["IMPORT", "CORRECTION", "SEED"])
def test_other_causes_need_no_order(cause):
    raw("PLACE", cause=cause, **target())

    assert OperationEvent.objects.get().cause == cause


@pytest.mark.parametrize(
    ("cause", "reverses_id"),
    [("UNDO", None), ("SEED", 5), ("IMPORT", 5)],
)
def test_database_refuses_reverses_id_without_undo_and_undo_without_it(
    cause,
    reverses_id,
):
    with pytest.raises(IntegrityError), transaction.atomic():
        raw("PLACE", cause=cause, reverses_id=reverses_id, **target())
    raw("PLACE", cause="UNDO", reverses_id=5, **target())

    assert OperationEvent.objects.get().reverses_id == 5  # noqa: PLR2004


@pytest.mark.parametrize("cause", ["", "MAGIC", "seed"])
def test_database_refuses_an_unknown_cause(cause):
    with pytest.raises(IntegrityError), transaction.atomic():
        raw("PLACE", cause=cause, **target())


# ---------------------------------------------------------------------------
# record_event().
# ---------------------------------------------------------------------------


def test_record_event_writes_every_field():
    event_id, correlation_id = record(
        MILO,
        kind=EventKind.MOVE,
        cause=EventCause.ORDER,
        container_id=42,
        source=F1,
        target=F2,
        order=ORDER,
    )

    event = OperationEvent.objects.get()
    assert event.pk == event_id
    assert event.occurred_at is not None
    assert (event.kind, event.cause) == ("MOVE", "ORDER")
    assert (event.container_id, event.container_number) == (42, NUMBER)
    assert (
        event.src_block_id,
        event.src_block_code,
        event.src_bay,
        event.src_row,
        event.src_tier,
    ) == (1, "F1", 31, 2, 1)
    assert (
        event.dst_block_id,
        event.dst_block_code,
        event.dst_bay,
        event.dst_row,
        event.dst_tier,
    ) == (2, "F2", 10, 1, 1)
    assert event.exit_via == ""
    assert (event.order_id, event.order_kind, event.equipment_id) == (11, "GATE_IN", 5)
    assert (event.suggestion_source, event.fallback_version) == ("FALLBACK", "1")
    assert event.reverses_id is None
    assert (event.actor_kind, event.actor_id, event.on_behalf_of) == ("USER", 7, 3)
    assert event.correlation_id == correlation_id
    assert models.SOURCE_SLOT.to_slot(event, event.src_block_code) == F1.slot
    assert models.TARGET_SLOT.to_slot(event, event.dst_block_code) == F2.slot


def test_record_event_remove_and_undo():
    record(
        kind=EventKind.REMOVE,
        cause=EventCause.UNDO,
        source=F1,
        target=None,
        exit_via=YardExit.TRUCK,
        reverses_id=99,
    )

    event = OperationEvent.objects.get()
    assert (event.kind, event.exit_via, event.reverses_id) == ("REMOVE", "TRUCK", 99)
    assert models.TARGET_SLOT.to_slot(event, event.dst_block_code) is None
    assert event.dst_block_id is None


def test_record_event_outside_an_entrypoint_is_an_assertion_error():
    with pytest.raises(AssertionError, match="@entrypoint"):
        services.record_event(
            SYSTEM,
            kind=EventKind.PLACE,
            cause=EventCause.SEED,
            container_id=1,
            container_number=NUMBER,
            target=F1,
        )
    with pytest.raises(AssertionError, match="record_event"), transaction.atomic():
        services.record_event(
            SYSTEM,
            kind=EventKind.PLACE,
            cause=EventCause.SEED,
            container_id=1,
            container_number=NUMBER,
            target=F1,
        )

    assert not OperationEvent.objects.exists()


@pytest.mark.parametrize(
    ("values", "match"),
    [
        ({"target": None}, "PLACE phải có ô đích"),
        ({"source": F2}, "PLACE không có ô nguồn"),
        ({"kind": EventKind.MOVE}, "MOVE phải có ô nguồn"),
        ({"kind": EventKind.MOVE, "source": F1}, "trùng ô đích"),
        ({"exit_via": YardExit.VESSEL}, "exit_via"),
        (
            {"kind": EventKind.REMOVE, "source": F1, "target": None},
            "REMOVE phải có exit_via",
        ),
        ({"cause": EventCause.ORDER}, "cause ORDER phải có order"),
        (
            {
                "order": EventOrder(
                    order_id=1,
                    order_kind="Nguyễn Thanh Trúc",
                    equipment_id=1,
                ),
            },
            "chữ tự do",
        ),
        (
            {
                "order": EventOrder(
                    order_id=1,
                    order_kind="GATE_IN",
                    equipment_id=1,
                    suggestion_source="51C-123.45 tài xế",
                ),
            },
            "suggestion_source",
        ),
        ({"order": EventOrder(order_id=1, order_kind="", equipment_id=1)}, "rỗng"),
        ({"container_number": "tcxu0759543"}, "Số container"),
        ({"cause": EventCause.UNDO}, "cause UNDO phải có reverses_id"),
        ({"reverses_id": 5}, "chỉ UNDO có reverses_id"),
        ({"target": EventSlot(block_id=0, slot=F1.slot)}, "block_id"),
    ],
)
def test_invalid_event_raises_and_writes_nothing(values, match):
    with pytest.raises(ValueError, match=match):
        record(**values)

    assert not OperationEvent.objects.exists()


@pytest.mark.parametrize(
    ("actor", "match"),
    [
        (Actor(kind=ActorKind.SYSTEM, id=1), "SYSTEM không có id"),
        (Actor(kind=ActorKind.USER, label="milo"), "phải có id"),
    ],
)
def test_inconsistent_actor_raises(actor, match):
    with pytest.raises(ValueError, match=match):
        record(actor)

    assert not OperationEvent.objects.exists()


def test_events_of_one_call_share_the_correlation_id():
    @entrypoint
    def two() -> None:
        for slot in (F1, F2):
            services.record_event(
                SYSTEM,
                kind=EventKind.PLACE,
                cause=EventCause.SEED,
                container_id=slot.block_id,
                container_number=NUMBER,
                target=slot,
            )

    two()

    assert OperationEvent.objects.values("correlation_id").distinct().count() == 1


# ---------------------------------------------------------------------------
# Trigger PostgreSQL: chỉ ghi thêm.
# ---------------------------------------------------------------------------

APPEND_ONLY = "chỉ ghi thêm"


def run_sql(sql: str, params: list | None = None) -> None:
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE audit_operationevent SET dst_tier = 2",
        "UPDATE audit_operationevent SET cause = 'IMPORT' WHERE id = %s",
        "DELETE FROM audit_operationevent",
        "DELETE FROM audit_operationevent WHERE id = %s",
        "UPDATE audit_operationevent SET dst_tier = 2 WHERE false",
        "DELETE FROM audit_operationevent WHERE false",
    ],
)
def test_direct_sql_update_or_delete_is_refused_and_nothing_changes(sql):
    record()
    stored = OperationEvent.objects.values().get()
    params = [stored["id"]] if "%s" in sql else None

    with pytest.raises(DatabaseError, match=APPEND_ONLY):
        run_sql(sql, params)

    assert OperationEvent.objects.values().get() == stored


def test_orm_update_save_and_delete_are_refused_too():
    record()
    event = OperationEvent.objects.get()

    with pytest.raises(DatabaseError, match=APPEND_ONLY), transaction.atomic():
        OperationEvent.objects.filter(pk=event.pk).update(dst_tier=2)
    event.dst_tier = 2
    with pytest.raises(DatabaseError, match=APPEND_ONLY), transaction.atomic():
        event.save()
    with pytest.raises(DatabaseError, match=APPEND_ONLY), transaction.atomic():
        OperationEvent.objects.all().delete()

    assert OperationEvent.objects.get().dst_tier == 1


# ---------------------------------------------------------------------------
# Model khớp rules, không khóa ngoại, không dữ liệu cá nhân.
# ---------------------------------------------------------------------------


def test_model_constants_match_the_rules():
    assert tuple(EventKind) == models.EVENT_KINDS
    assert tuple(sorted(events.MILESTONE_KINDS)) == models.MILESTONE_KINDS
    every_kind = set(EventKind)
    assert every_kind == events.POSITION_KINDS | events.MILESTONE_KINDS
    assert not events.POSITION_KINDS & events.MILESTONE_KINDS
    assert tuple(EventCause) == models.EVENT_CAUSES
    assert tuple(YardExit) == models.YARD_EXITS
    assert models.CONTAINER_NUMBER_LENGTH == events.CONTAINER_NUMBER_LENGTH
    assert models.BLOCK_CODE_MAX_LENGTH == events.BLOCK_CODE_MAX_LENGTH
    assert models.TOKEN_MAX_LENGTH == events.TOKEN_MAX_LENGTH
    meta = OperationEvent._meta  # noqa: SLF001
    for name in ("order_kind", "suggestion_source", "fallback_version"):
        assert meta.get_field(name).max_length == events.TOKEN_MAX_LENGTH


def test_model_has_no_relation_and_no_free_text():
    fields = OperationEvent._meta.get_fields()  # noqa: SLF001

    assert [field.name for field in fields if field.is_relation] == []
    text = {
        field.name
        for field in fields
        if field.get_internal_type() in {"CharField", "TextField", "JSONField"}
    }
    assert text == {
        "kind",
        "cause",
        "container_number",
        "src_block_code",
        "dst_block_code",
        "exit_via",
        "order_kind",
        "suggestion_source",
        "fallback_version",
        "actor_kind",
    }
