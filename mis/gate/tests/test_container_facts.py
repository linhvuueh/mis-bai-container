"""I/O Matrix story 3.4 phần A: điểm vào `gate.services.update_container_facts`,
`POST /api/containers/{container_id}/customs-status` (`set_customs_status`) và
`POST /api/containers/{container_id}/alerts/{alert_id}/resolve`
(`resolve_container_alert`), cùng `container_condition.customs_status` của giao dịch.

Gọi qua `django.test.Client` (chuỗi middleware thật). Ca đồng thời chạy thật trên
PostgreSQL: `django_db(transaction=True)`, hai luồng (mỗi luồng một kết nối), gọi vỏ
`@entrypoint`.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest

from mis.audit.models import AuditEntry
from mis.audit.rules.events import EventCause
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.rules.slot import Slot
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.rules import eligibility as eligibility_rules
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.rules.visit import CustomsStatus
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.gate import services
from mis.gate.rules.facts import ResolveAlert
from mis.gate.rules.facts import SetCustoms
from mis.gate.tests.test_api import URL
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_api import customer
from mis.gate.tests.test_api import logged_in
from mis.gate.tests.test_approve_reject import import_pickup
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes
from mis.operations import services as operations_services
from mis.yard import services as yard_services

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.test import Client

    from mis.identity.models import User

pytestmark = pytest.mark.django_db

REASON = "Đã có tờ khai thông quan"
REASON_REQUIRED_MESSAGE = ERROR_MESSAGES[ErrorCode.REASON_REQUIRED]
WRITERS = (Role.GATE, Role.DISPATCHER_ADMIN)
NOT_WRITERS = (Role.CUSTOMER, Role.RTG_OPERATOR, Role.MANAGER)
FACTS_FIELDS = {
    "container_id",
    "number",
    "number_display",
    "customs_status",
    "held",
    "held_reasons",
    "open_alerts",
}


@pytest.fixture(autouse=True)
def _limits(settings):
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 30


def customs(
    client: Client,
    container_id: int,
    body: dict[str, Any],
    key: str | None = None,
):
    return client.post(
        f"/api/containers/{container_id}/customs-status",
        data=body,
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def resolve(
    client: Client,
    container_id: int,
    alert_id: int,
    body: dict[str, Any] | None = None,
    key: str | None = None,
):
    """`body` None thì không gửi body (body rỗng thật)."""
    return client.post(
        f"/api/containers/{container_id}/alerts/{alert_id}/resolve",
        data="" if body is None else body,
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def gate() -> tuple[Client, User]:
    user = UserFactory.create(role=Role.GATE)
    return logged_in(user), user


def import_box(serial: int = 1, **values: Any) -> Container:
    """Hàng nhập GP đang IN_YARD (không có ô), chưa thông quan."""
    fields = {"stage": "IN_YARD", "direction": "IMPORT", **values}
    return create_container(container_number(serial), **fields)


def entries(action: str) -> list[AuditEntry]:
    return list(AuditEntry.objects.filter(action=action).order_by("pk"))


def customs_of(box: Container) -> str:
    box.refresh_from_db()
    return box.customs_status


# ---------------------------------------------------------------------------
# Đổi cờ hải quan.
# ---------------------------------------------------------------------------


def test_clearing_customs_lifts_the_hold_and_writes_one_audit_entry():
    box = import_box()
    client, gate_user = gate()

    response = customs(client, box.pk, {"status": "CLEARED", "reason": f"  {REASON} "})

    assert response.status_code == HTTPStatus.OK, response.json()
    body = response.json()
    assert set(body) == FACTS_FIELDS
    assert body == {
        "container_id": box.pk,
        "number": box.number,
        "number_display": format_number_display(box.number),
        "customs_status": "CLEARED",
        "held": False,
        "held_reasons": [],
        "open_alerts": [],
    }
    assert customs_of(box) == "CLEARED"
    [entry] = entries("CONTAINER_CUSTOMS_UPDATE")
    assert (entry.actor_kind, entry.actor_id) == ("USER", gate_user.pk)
    assert (entry.object_type, entry.object_id) == ("Container", box.pk)
    assert entry.object_code == box.number
    assert entry.before == {"customs_status": "NOT_CLEARED"}
    assert entry.after == {"customs_status": "CLEARED"}
    assert entry.reason == REASON


def test_not_cleared_container_is_held_with_its_reason():
    box = import_box(customs_status="CLEARED")

    body = customs(
        client_for(Role.DISPATCHER_ADMIN),
        box.pk,
        {"status": "NOT_CLEARED", "reason": "Hải quan yêu cầu kiểm hóa"},
    ).json()

    assert body["customs_status"] == "NOT_CLEARED"
    assert body["held"] is True
    assert body["held_reasons"] == [
        {"code": "NOT_CLEARED", "message": eligibility_rules.NOT_CLEARED},
    ]
    [entry] = entries("CONTAINER_CUSTOMS_UPDATE")
    assert (entry.before, entry.after) == (
        {"customs_status": "CLEARED"},
        {"customs_status": "NOT_CLEARED"},
    )


def test_unchanged_flag_returns_the_same_facts_without_audit():
    box = import_box(customs_status="CLEARED")
    client, _ = gate()

    response = customs(client, box.pk, {"status": "CLEARED", "reason": REASON})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["customs_status"] == "CLEARED"
    assert response.json()["held"] is False
    assert not entries("CONTAINER_CUSTOMS_UPDATE")


@pytest.mark.parametrize("reason", [None, "", "   \t"])
def test_missing_reason_is_reason_required_and_changes_nothing(reason):
    box = import_box()
    body: dict[str, Any] = {"status": "CLEARED"}
    if reason is not None:
        body["reason"] = reason

    response = customs(client_for(Role.GATE), box.pk, body)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "REASON_REQUIRED"
    assert response.json()["fields"] == {"reason": [REASON_REQUIRED_MESSAGE]}
    assert customs_of(box) == "NOT_CLEARED"
    assert not AuditEntry.objects.exists()


def test_too_long_reason_is_a_validation_error():
    box = import_box()

    response = customs(
        client_for(Role.GATE),
        box.pk,
        {"status": "CLEARED", "reason": "x" * 501},
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["fields"] == {"reason": ["Tối đa 500 ký tự."]}
    assert customs_of(box) == "NOT_CLEARED"


def test_unknown_status_is_a_validation_error():
    box = import_box()

    response = customs(
        client_for(Role.GATE),
        box.pk,
        {"status": "MAYBE", "reason": REASON},
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert "status" in response.json()["fields"]
    assert customs_of(box) == "NOT_CLEARED"


@pytest.mark.parametrize(
    ("stage", "values"),
    [
        ("DEPARTED", {"exit_via": "VESSEL", "direction": "EXPORT"}),
        ("VOID", {}),
        ("ON_TRUCK", {}),
    ],
)
def test_closed_visit_is_invalid_transition(stage, values):
    box = import_box(stage=stage, **values)

    response = customs(
        client_for(Role.GATE),
        box.pk,
        {"status": "CLEARED", "reason": REASON},
    )

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "INVALID_TRANSITION"
    assert "chỉ đổi cờ hải quan khi lượt còn" in response.json()["message"]
    assert customs_of(box) == "NOT_CLEARED"
    assert not AuditEntry.objects.exists()


def test_expected_visit_can_be_cleared():
    box = create_container(container_number(3))

    response = customs(
        client_for(Role.GATE),
        box.pk,
        {"status": "CLEARED", "reason": REASON},
    )

    assert response.status_code == HTTPStatus.OK
    assert customs_of(box) == "CLEARED"


def test_missing_container_is_not_found():
    response = customs(
        client_for(Role.GATE),
        999_999_999,
        {"status": "CLEARED", "reason": REASON},
    )

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"


def test_resending_the_same_key_replays_with_one_audit_entry():
    box = import_box()
    client, _ = gate()
    key = str(uuid4())
    body = {"status": "CLEARED", "reason": REASON}

    first = customs(client, box.pk, body, key)
    # Người khác đổi cờ lại giữa hai lần gửi: lần gửi lại vẫn nhận phản hồi đã lưu.
    Container.objects.filter(pk=box.pk).update(customs_status="NOT_CLEARED")
    second = customs(client, box.pk, body, key)

    assert first.status_code == second.status_code == HTTPStatus.OK
    assert second.json() == first.json()
    assert len(entries("CONTAINER_CUSTOMS_UPDATE")) == 1


def test_same_key_with_another_body_is_idempotency_mismatch():
    box = import_box()
    client, _ = gate()
    key = str(uuid4())
    customs(client, box.pk, {"status": "CLEARED", "reason": REASON}, key)

    response = customs(client, box.pk, {"status": "NOT_CLEARED", "reason": REASON}, key)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "IDEMPOTENCY_MISMATCH"


@pytest.mark.parametrize("role", NOT_WRITERS, ids=str)
def test_other_roles_are_denied(role: Role):
    box = import_box()
    alert = create_alert(box, "SEAL_MISMATCH")
    client = client_for(role)

    changed = customs(client, box.pk, {"status": "CLEARED", "reason": REASON})
    resolved = resolve(client, box.pk, alert.pk, {"reason": REASON})

    for response in (changed, resolved):
        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == "PERMISSION_DENIED"
    assert customs_of(box) == "NOT_CLEARED"
    alert.refresh_from_db()
    assert alert.status == "OPEN"


@pytest.mark.parametrize("role", WRITERS, ids=str)
def test_gate_and_dispatcher_write(role: Role):
    box = import_box()
    alert = create_alert(box, "SEAL_MISMATCH")
    client = client_for(role)

    changed = customs(client, box.pk, {"status": "CLEARED", "reason": REASON})
    resolved = resolve(client, box.pk, alert.pk, {"reason": REASON})

    assert changed.status_code == resolved.status_code == HTTPStatus.OK


# ---------------------------------------------------------------------------
# Gỡ cảnh báo.
# ---------------------------------------------------------------------------


def test_resolving_the_last_alert_lifts_the_hold():
    box = import_box(customs_status="CLEARED")
    alert = create_alert(box, "SEAL_MISMATCH", detail="Seal lệch.")
    client, gate_user = gate()

    response = resolve(client, box.pk, alert.pk, {"reason": " Đã kiểm lại seal "})

    assert response.status_code == HTTPStatus.OK, response.json()
    assert response.json() == {
        "container_id": box.pk,
        "number": box.number,
        "number_display": format_number_display(box.number),
        "customs_status": "CLEARED",
        "held": False,
        "held_reasons": [],
        "open_alerts": [],
    }
    alert.refresh_from_db()
    assert alert.status == "RESOLVED"
    assert alert.resolved_at is not None
    assert alert.resolved_by_id == gate_user.pk
    assert alert.resolve_reason == "Đã kiểm lại seal"
    [entry] = entries("ALERT_RESOLVE")
    assert (entry.object_type, entry.object_id) == ("Container", box.pk)
    assert entry.object_code == box.number
    assert entry.before is None
    assert entry.after == {
        "alert_id": alert.pk,
        "kind": "SEAL_MISMATCH",
        "detail": "Seal lệch.",
    }
    assert entry.reason == "Đã kiểm lại seal"


def test_other_open_alerts_stay_and_keep_the_hold():
    box = import_box(customs_status="CLEARED")
    seal = create_alert(box, "SEAL_MISMATCH", detail="Seal lệch.")
    vgm = create_alert(box, "VGM_EXCEEDED", detail="VGM vượt.")

    body = resolve(client_for(Role.GATE), box.pk, seal.pk, {"reason": REASON}).json()

    assert body["held"] is True
    assert body["open_alerts"] == [
        {"id": vgm.pk, "kind": "VGM_EXCEEDED", "detail": "VGM vượt."},
    ]


def test_resolving_twice_is_invalid_transition():
    box = import_box()
    alert = create_alert(box, "SEAL_MISMATCH")
    client, _ = gate()
    resolve(client, box.pk, alert.pk, {"reason": REASON})

    response = resolve(client, box.pk, alert.pk, {"reason": "Lần hai"})

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "INVALID_TRANSITION"
    assert len(entries("ALERT_RESOLVE")) == 1
    alert.refresh_from_db()
    assert alert.resolve_reason == REASON


def test_alert_of_another_container_is_not_found():
    box = import_box(1)
    other = import_box(2)
    alert = create_alert(other, "SEAL_MISMATCH")

    response = resolve(client_for(Role.GATE), box.pk, alert.pk, {"reason": REASON})

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"
    alert.refresh_from_db()
    assert alert.status == "OPEN"
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize("body", [None, {}, {"reason": None}, {"reason": "  "}])
def test_resolve_without_reason_is_reason_required(body):
    box = import_box()
    alert = create_alert(box, "SEAL_MISMATCH")

    response = resolve(client_for(Role.GATE), box.pk, alert.pk, body)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "REASON_REQUIRED"
    alert.refresh_from_db()
    assert alert.status == "OPEN"


def test_resolve_resent_with_the_same_key_replays():
    box = import_box()
    alert = create_alert(box, "SEAL_MISMATCH")
    client, _ = gate()
    key = str(uuid4())

    first = resolve(client, box.pk, alert.pk, {"reason": REASON}, key)
    second = resolve(client, box.pk, alert.pk, {"reason": REASON}, key)

    assert first.status_code == second.status_code == HTTPStatus.OK
    assert second.json() == first.json()
    assert len(entries("ALERT_RESOLVE")) == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_resolves_of_one_alert_one_wins_other_is_409():
    box = import_box()
    alert = create_alert(box, "SEAL_MISMATCH")
    gates = [user_actor(UserFactory.create(role=Role.GATE)) for _ in range(2)]
    calls = [
        lambda actor=actor: services.update_container_facts(
            actor,
            box.pk,
            ResolveAlert(alert_id=alert.pk),
            reason=REASON,
        )
        for actor in gates
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert [error.code for error in errors] == [ErrorCode.INVALID_TRANSITION]
    assert Alert.objects.get(pk=alert.pk).status == "RESOLVED"
    assert AuditEntry.objects.filter(action="ALERT_RESOLVE").count() == 1


# ---------------------------------------------------------------------------
# Trình tự của điểm vào và phản ứng qua operations.
# ---------------------------------------------------------------------------


def test_entry_point_calls_write_then_reaction_then_pickup_then_audit(monkeypatch):
    box = import_box()
    actor = user_actor(UserFactory.create(role=Role.GATE))
    calls: list[tuple[str, str, int]] = []
    real_on_facts_changed = operations_services.on_facts_changed

    def on_facts_changed(container_id: int):
        calls.append(
            (
                "on_facts_changed",
                Container.objects.get(pk=container_id).customs_status,
                AuditEntry.objects.count(),
            ),
        )
        return real_on_facts_changed(container_id)

    def complete_pickup(_actor, container_id: int) -> None:
        calls.append(
            (
                "complete_pickup",
                Container.objects.get(pk=container_id).customs_status,
                AuditEntry.objects.count(),
            ),
        )

    monkeypatch.setattr(operations_services, "on_facts_changed", on_facts_changed)
    monkeypatch.setattr(services, "complete_pickup", complete_pickup)

    services.update_container_facts(
        actor,
        box.pk,
        SetCustoms(status=CustomsStatus.CLEARED),
        reason=REASON,
    )

    # Ghi containers trước, rồi phản ứng, rồi complete_pickup, nhật ký sau cùng.
    assert calls == [
        ("on_facts_changed", "CLEARED", 0),
        ("complete_pickup", "CLEARED", 0),
    ]
    assert AuditEntry.objects.count() == 1


def test_unchanged_flag_skips_the_reactions(monkeypatch):
    box = import_box(customs_status="CLEARED")
    actor = user_actor(UserFactory.create(role=Role.GATE))
    calls: list[str] = []
    monkeypatch.setattr(
        operations_services,
        "on_facts_changed",
        lambda container_id: calls.append("on_facts_changed"),
    )
    monkeypatch.setattr(
        services,
        "complete_pickup",
        lambda _actor, _container_id: calls.append("complete_pickup"),
    )

    services.update_container_facts(
        actor,
        box.pk,
        SetCustoms(status=CustomsStatus.CLEARED),
        reason=REASON,
    )

    assert calls == []


@entrypoint
def _run[R](call: Callable[[], R]) -> R:
    return call()


def test_hc_violation_found_on_change_opens_an_alert_recorded_in_the_audit():
    """Claim OCCUPIED đã vi phạm HC với dữ kiện hiện tại (hướng hàng ghi lệch block):
    đổi cờ vẫn được, Alert HC_VIOLATION mở như hệ quả phụ, nhật ký ghi `alerts_opened`.
    """
    create_default_blocks()
    box = create_container(container_number(7), vgm_kg=20_000)
    actor = user_actor(UserFactory.create(role=Role.GATE))
    _run(
        lambda: yard_services.place(
            actor,
            container_id=box.pk,
            slot=Slot.parse("F1-10-1-1"),
            cause=EventCause.SEED,
        ),
    )
    Container.objects.filter(pk=box.pk).update(direction="IMPORT")

    response = customs(
        client_for(Role.GATE),
        box.pk,
        {"status": "CLEARED", "reason": REASON},
    )

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["customs_status"] == "CLEARED"
    assert [alert["kind"] for alert in body["open_alerts"]] == ["HC_VIOLATION"]
    assert body["held"] is True
    [alert] = Alert.objects.filter(container=box, kind="HC_VIOLATION")
    assert alert.data == {"codes": ["HC-4"]}
    [entry] = entries("CONTAINER_CUSTOMS_UPDATE")
    assert entry.after == {
        "customs_status": "CLEARED",
        "alerts_opened": ["HC_VIOLATION"],
    }
    # Đổi lại lần nữa: vi phạm vẫn còn nhưng không mở Alert thứ hai.
    customs(client_for(Role.GATE), box.pk, {"status": "NOT_CLEARED", "reason": REASON})
    assert Alert.objects.filter(container=box, kind="HC_VIOLATION").count() == 1
    assert "alerts_opened" not in entries("CONTAINER_CUSTOMS_UPDATE")[1].after


def test_expected_visit_without_claim_opens_no_alert():
    box = create_container(container_number(8), vgm_kg=40_000)

    response = customs(
        client_for(Role.GATE),
        box.pk,
        {"status": "CLEARED", "reason": REASON},
    )

    assert response.status_code == HTTPStatus.OK
    assert not Alert.objects.filter(container=box, kind="HC_VIOLATION").exists()


# ---------------------------------------------------------------------------
# Khách hàng xem cờ qua giao dịch của doanh nghiệp mình.
# ---------------------------------------------------------------------------


def test_customer_sees_the_customs_flag_of_its_transaction():
    client_a, transaction_id = import_pickup(customs_status="NOT_CLEARED")
    client_b, _ = customer()
    container_id = Container.objects.get(
        gate_transactions__pk=transaction_id,
    ).pk

    before = client_a.get(f"{URL}/{transaction_id}").json()["container_condition"]
    customs(
        client_for(Role.GATE),
        container_id,
        {"status": "CLEARED", "reason": REASON},
    )
    detail = client_a.get(f"{URL}/{transaction_id}").json()["container_condition"]
    [item] = client_a.get(URL).json()["items"]

    assert before["customs_status"] == "NOT_CLEARED"
    assert detail["customs_status"] == "CLEARED"
    assert detail["held"] is False
    assert item["container_condition"]["customs_status"] == "CLEARED"
    assert client_b.get(f"{URL}/{transaction_id}").status_code == HTTPStatus.NOT_FOUND
    assert client_b.get(URL).json() == {"items": [], "count": 0}


# ---------------------------------------------------------------------------
# Cảnh báo HC_VIOLATION khớp thực tế bãi (quyết định sau review, 28/11/2026).
# ---------------------------------------------------------------------------

HC_STILL_VIOLATED = (
    "Vi phạm HC vẫn còn. Dời container sang ô hợp lệ rồi cảnh báo tự gỡ."
)


def placed_box(serial: int, code: str = "F1-10-1-1", **values: Any) -> Container:
    """Hàng xuất GP (VGM 20.000 kg) đã đặt vào ô `code` của bãi mặc định."""
    create_default_blocks()
    box = create_container(container_number(serial), vgm_kg=20_000, **values)
    actor = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    _run(
        lambda: yard_services.place(
            actor,
            container_id=box.pk,
            slot=Slot.parse(code),
            cause=EventCause.SEED,
        ),
    )
    return box


def violating_box(serial: int = 20) -> tuple[Container, Alert]:
    """Container ở F1 (khu xuất) mà hướng hàng ghi thành nhập (HC-4), đã có Alert
    HC_VIOLATION mở do một lần đổi dữ kiện trước."""
    box = placed_box(serial)
    Container.objects.filter(pk=box.pk).update(direction="IMPORT")
    _run(lambda: operations_services.on_facts_changed(box.pk))
    [alert] = Alert.objects.filter(container=box, kind="HC_VIOLATION")
    return box, alert


def test_resolving_an_hc_alert_while_still_violating_is_refused():
    box, alert = violating_box()

    response = resolve(client_for(Role.GATE), box.pk, alert.pk, {"reason": REASON})

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "INVALID_TRANSITION"
    assert response.json()["message"] == HC_STILL_VIOLATED
    alert.refresh_from_db()
    assert alert.status == "OPEN"
    assert Alert.objects.filter(container=box, kind="HC_VIOLATION").count() == 1
    assert not AuditEntry.objects.exists()


def test_hc_alert_on_a_clean_claim_can_be_resolved_by_hand():
    box = placed_box(21)
    alert = create_alert(box, "HC_VIOLATION", data={"codes": ["HC-4"]})

    response = resolve(client_for(Role.GATE), box.pk, alert.pk, {"reason": REASON})

    assert response.status_code == HTTPStatus.OK, response.json()
    alert.refresh_from_db()
    assert alert.status == "RESOLVED"
    assert not Alert.objects.filter(container=box, status="OPEN").exists()


def test_hc_alert_auto_resolves_when_the_violation_is_gone():
    box, alert = violating_box(22)
    # Dữ kiện được sửa lại đúng (khu xuất), rồi một lần đổi cờ kiểm lại claim.
    Container.objects.filter(pk=box.pk).update(direction="EXPORT")

    response = customs(
        client_for(Role.GATE),
        box.pk,
        {"status": "CLEARED", "reason": REASON},
    )

    assert response.status_code == HTTPStatus.OK
    assert response.json()["open_alerts"] == []
    alert.refresh_from_db()
    assert alert.status == "RESOLVED"
    assert alert.resolved_by_id is None
    assert alert.resolve_reason == "Hệ thống tự gỡ: vi phạm HC đã hết."
    [entry] = entries("CONTAINER_CUSTOMS_UPDATE")
    assert entry.after == {
        "customs_status": "CLEARED",
        "alerts_resolved": ["HC_VIOLATION"],
    }


def test_changed_hc_codes_replace_the_open_alert():
    box, old = violating_box(23)
    Container.objects.filter(pk=box.pk).update(vgm_kg=40_000)

    response = customs(
        client_for(Role.GATE),
        box.pk,
        {"status": "CLEARED", "reason": REASON},
    )

    old.refresh_from_db()
    assert old.status == "RESOLVED"
    [new] = Alert.objects.filter(container=box, kind="HC_VIOLATION", status="OPEN")
    assert new.data == {"codes": ["HC-4", "HC-8"]}
    assert [alert["id"] for alert in response.json()["open_alerts"]] == [new.pk]
    [entry] = entries("CONTAINER_CUSTOMS_UPDATE")
    assert entry.after == {
        "customs_status": "CLEARED",
        "alerts_opened": ["HC_VIOLATION"],
        "alerts_resolved": ["HC_VIOLATION"],
    }


def test_resolving_another_alert_in_a_violating_slot_records_the_opened_hc_alert():
    """Claim đã vi phạm nhưng chưa có Alert HC (dữ kiện ghi lệch ngoài điểm vào): gỡ
    một cảnh báo khác thì kiểm lại claim, mở Alert HC, ghi ở `ALERT_RESOLVE.after`."""
    box = placed_box(24)
    Container.objects.filter(pk=box.pk).update(direction="IMPORT")
    seal = create_alert(box, "SEAL_MISMATCH", detail="Seal lệch.")

    response = resolve(client_for(Role.GATE), box.pk, seal.pk, {"reason": REASON})

    assert response.status_code == HTTPStatus.OK, response.json()
    assert [alert["kind"] for alert in response.json()["open_alerts"]] == [
        "HC_VIOLATION",
    ]
    [entry] = entries("ALERT_RESOLVE")
    assert entry.after == {
        "alert_id": seal.pk,
        "kind": "SEAL_MISMATCH",
        "detail": "Seal lệch.",
        "alerts_opened": ["HC_VIOLATION"],
    }


def test_resolve_path_calls_write_then_reaction_then_pickup_then_audit(monkeypatch):
    box = import_box(30)
    alert = create_alert(box, "SEAL_MISMATCH")
    actor = user_actor(UserFactory.create(role=Role.GATE))
    calls: list[tuple[str, str, int]] = []
    real_on_facts_changed = operations_services.on_facts_changed

    def on_facts_changed(container_id: int):
        calls.append(
            (
                "on_facts_changed",
                Alert.objects.get(pk=alert.pk).status,
                AuditEntry.objects.count(),
            ),
        )
        return real_on_facts_changed(container_id)

    def complete_pickup(_actor, container_id: int) -> None:
        calls.append(
            (
                "complete_pickup",
                Alert.objects.get(pk=alert.pk).status,
                AuditEntry.objects.count(),
            ),
        )

    monkeypatch.setattr(operations_services, "on_facts_changed", on_facts_changed)
    monkeypatch.setattr(services, "complete_pickup", complete_pickup)

    services.update_container_facts(
        actor,
        box.pk,
        ResolveAlert(alert_id=alert.pk),
        reason=REASON,
    )

    assert calls == [
        ("on_facts_changed", "RESOLVED", 0),
        ("complete_pickup", "RESOLVED", 0),
    ]
    assert AuditEntry.objects.filter(action="ALERT_RESOLVE").count() == 1


def test_resolve_with_too_long_reason_is_a_validation_error():
    box = import_box(31)
    alert = create_alert(box, "SEAL_MISMATCH")

    response = resolve(client_for(Role.GATE), box.pk, alert.pk, {"reason": "x" * 501})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["fields"] == {"reason": ["Tối đa 500 ký tự."]}
    alert.refresh_from_db()
    assert alert.status == "OPEN"


def test_resolve_on_a_missing_container_is_not_found():
    response = resolve(
        client_for(Role.GATE),
        999_999_999,
        999_999_999,
        {"reason": REASON},
    )

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"


def test_resolve_same_key_with_another_body_is_idempotency_mismatch():
    box = import_box(32)
    alert = create_alert(box, "SEAL_MISMATCH")
    client, _ = gate()
    key = str(uuid4())
    resolve(client, box.pk, alert.pk, {"reason": REASON}, key)

    response = resolve(client, box.pk, alert.pk, {"reason": "Lý do khác"}, key)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "IDEMPOTENCY_MISMATCH"
    assert len(entries("ALERT_RESOLVE")) == 1
