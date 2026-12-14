"""I/O Matrix story 5.5 phần A: lỗi ở làn cổng và "Xe đang chờ".

- `POST /api/gate/truck-visits/{code}/hold` (`hold_at_lane`): "Cho xe chờ";
- `POST /api/gate/truck-visits/{code}/gate-in` với `seal_override_reason`: gỡ cảnh báo
  sai seal rồi gate-in tiếp;
- `GET /api/gate/lane-attempts/waiting` (`list_waiting_lane_attempts`);
- `POST /api/gate/lane-attempts/{id}/dismiss` (`dismiss_lane_attempt`);
- `GET /api/truck-visits/{code}` trả `gated_in_at`, `lane_in`.

Gọi qua `django.test.Client` (chuỗi middleware thật). Bãi, làn, giao dịch, ảnh dựng như
`test_gate_in.py` (dùng lại trợ giúp của file đó).
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.forms.models import model_to_dict
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.services import shift_clock
from mis.containers.models import Alert
from mis.containers.tests.factories import container_number
from mis.gate.models import LaneAttempt
from mis.gate.rules import gate_in as gate_in_rules
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_api import logged_in
from mis.gate.tests.test_approve_reject import import_pickup
from mis.gate.tests.test_gate_in import CONTAINER
from mis.gate.tests.test_gate_in import DRIVER
from mis.gate.tests.test_gate_in import DRIVER_STORED
from mis.gate.tests.test_gate_in import PLATE
from mis.gate.tests.test_gate_in import PLATE_STORED
from mis.gate.tests.test_gate_in import _settings
from mis.gate.tests.test_gate_in import _yard
from mis.gate.tests.test_gate_in import apply_now
from mis.gate.tests.test_gate_in import body
from mis.gate.tests.test_gate_in import confirm
from mis.gate.tests.test_gate_in import drop_code
from mis.gate.tests.test_gate_in import entries
from mis.gate.tests.test_gate_in import ok
from mis.gate.tests.test_gate_in import photo
from mis.gate.tests.test_gate_in import refused
from mis.gate.tests.test_gate_in import visit
from mis.gate.tests.test_gate_in import written
from mis.gate.tests.test_truck_visits import approved_code
from mis.identity.tests.factories import UserFactory
from mis.operations.tests.orders import assert_claims_match_orders

if TYPE_CHECKING:
    from django.test import Client

    from mis.identity.models import User

pytestmark = pytest.mark.django_db

OTHER_NUMBER = container_number(2)  # Số container xe mang, khác hồ sơ.
OTHER_NUMBER_TYPED = "tcxu 000002 " + OTHER_NUMBER[-1]
SEAL_DECLARED = "SL-01"  # Seal khai ở `export_body`.
SEAL_CARRIED = "zx-77 31"  # Seal xe mang, khác hồ sơ.
SEAL_CARRIED_STORED = "ZX-7731"
HOLD_FIELDS = {"outcome", "kind", "lane_attempt_id", "alert_id"}
ATTEMPT_FIELDS = {
    "id",
    "kind",
    "lane",
    "lane_label",
    "lane_direction",
    "status",
    "created_at",
    "closed_at",
    "truck_visit_code",
    "container_number",
    "container_number_display",
    "order_code",
}
WAITING_URL = "/api/gate/lane-attempts/waiting"
NOT_GATE = (Role.CUSTOMER, Role.MANAGER, Role.RTG_OPERATOR, Role.DISPATCHER_ADMIN)


@pytest.fixture(autouse=True)
def _gate_yard(settings):
    _settings(settings)
    _yard()
    yield
    assert_claims_match_orders()


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def gate_user_at(lane: str | None = "IN-1") -> tuple[Client, User]:
    """Một GATE đã đăng nhập, đang chọn làn `lane` (None: chưa chọn); trả (client,
    user)."""
    user = UserFactory.create(role=Role.GATE)
    client = logged_in(user)
    if lane is not None:
        response = client.post(
            "/api/gate/lane",
            data={"lane_code": lane},
            content_type="application/json",
        )
        assert response.status_code == HTTPStatus.OK, response.json()
    return client, user


def hold(
    client: Client,
    code: str,
    *,
    container: str = CONTAINER,
    seal: str | None = SEAL_DECLARED,
    key: str | None = None,
):
    return client.post(
        f"/api/gate/truck-visits/{code}/hold",
        data={"container_number": container, "seal_no": seal},
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def dismiss(client: Client, attempt_id: int, key: str | None = None):
    return client.post(
        f"/api/gate/lane-attempts/{attempt_id}/dismiss",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def all_written() -> dict[str, Any]:
    """`written()` của test gate-in, thêm Alert."""
    return {
        **written(),
        "alerts": list(Alert.objects.order_by("pk").values()),
    }


def lane_alerts(code: str) -> list[Alert]:
    return list(
        Alert.objects.filter(data__truck_visit=code, data__source="LANE").order_by(
            "pk",
        ),
    )


# ---------------------------------------------------------------------------
# "Cho xe chờ".
# ---------------------------------------------------------------------------


def test_io_hold_with_a_wrong_container_number():
    code = drop_code()
    client, user = gate_user_at("IN-3")

    payload = ok(hold(client, code, container=OTHER_NUMBER_TYPED))

    assert set(payload) == HOLD_FIELDS
    assert payload["outcome"] == "HELD_AT_LANE"
    assert payload["kind"] == "CONTAINER_MISMATCH"
    current = visit(code)
    assert current.status == "APPROVED"
    attempt = LaneAttempt.objects.get(pk=payload["lane_attempt_id"])
    assert (attempt.truck_visit_id, attempt.kind, attempt.status, attempt.lane) == (
        current.pk,
        "CONTAINER_MISMATCH",
        "OPEN",
        "IN-3",
    )
    alert = Alert.objects.get(pk=payload["alert_id"])
    assert alert.container_id == current.transaction.container_id
    assert (alert.kind, alert.status) == ("CONTAINER_MISMATCH", "OPEN")
    assert alert.detail == f"Sai số container ở làn IN 3 ({code})"
    assert alert.data == {"truck_visit": code, "lane": "IN-3", "source": "LANE"}
    [entry] = entries("LANE_ATTEMPT_OPEN")
    assert (entry.actor_kind, entry.actor_id) == ("USER", user.pk)
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "TruckVisit",
        current.pk,
        code,
    )
    assert entry.after == {
        "lane_attempt_id": attempt.pk,
        "kind": "CONTAINER_MISMATCH",
        "lane": "IN-3",
        "alert_id": alert.pk,
    }
    [opened] = entries("ALERT_OPEN")
    assert (opened.object_type, opened.object_id) == ("Container", alert.container_id)
    assert opened.actor_id == user.pk
    assert opened.reason == ""
    assert opened.after == {
        "alert_id": alert.pk,
        "kind": "CONTAINER_MISMATCH",
        "detail": alert.detail,
    }


def test_wrong_container_wins_over_a_wrong_seal():
    code = drop_code()
    client, _ = gate_user_at()

    payload = ok(hold(client, code, container=OTHER_NUMBER, seal=SEAL_CARRIED))

    assert payload["kind"] == "CONTAINER_MISMATCH"
    assert LaneAttempt.objects.get().kind == "CONTAINER_MISMATCH"
    assert Alert.objects.get().kind == "CONTAINER_MISMATCH"


def test_io_hold_with_a_wrong_seal():
    code = drop_code()
    client, _ = gate_user_at()

    payload = ok(hold(client, code, seal=SEAL_CARRIED))

    assert payload["kind"] == "SEAL_MISMATCH"
    alert = Alert.objects.get(pk=payload["alert_id"])
    assert alert.kind == "SEAL_MISMATCH"
    assert alert.detail == f"Sai seal ở làn IN 1 ({code})"
    assert LaneAttempt.objects.get().kind == "SEAL_MISMATCH"


def test_io_holding_again_keeps_the_open_attempt_and_alert():
    code = drop_code()
    client, _ = gate_user_at()
    first = ok(hold(client, code, seal=SEAL_CARRIED))
    before = all_written()

    second = ok(hold(client, code, seal="KHAC-1"))
    # Từ làn khác cũng vậy: lượt đã có lần thử và cảnh báo cùng loại đang mở.
    other_lane, _ = gate_user_at("IN-2")
    third = ok(hold(other_lane, code, seal=SEAL_CARRIED))

    assert second == first
    assert third == first
    assert all_written() == before


def test_same_key_replays_the_hold():
    code = drop_code()
    client, _ = gate_user_at()
    key = str(uuid4())

    first = ok(hold(client, code, seal=SEAL_CARRIED, key=key))
    second = ok(hold(client, code, seal=SEAL_CARRIED, key=key))

    assert second == first
    assert LaneAttempt.objects.count() == 1
    assert len(entries("LANE_ATTEMPT_OPEN")) == 1


def test_a_dismissed_attempt_is_reopened_and_the_open_alert_kept():
    code = drop_code()
    client, _ = gate_user_at()
    first = ok(hold(client, code, seal=SEAL_CARRIED))
    ok(dismiss(client, first["lane_attempt_id"]))

    second = ok(hold(client, code, seal=SEAL_CARRIED))

    assert second["lane_attempt_id"] != first["lane_attempt_id"]
    assert second["alert_id"] == first["alert_id"]
    assert Alert.objects.count() == 1
    assert len(entries("LANE_ATTEMPT_OPEN")) == 2  # noqa: PLR2004


def test_io_hold_when_everything_matches_is_no_mismatch():
    code = drop_code()
    client, _ = gate_user_at()
    before = all_written()

    refused(hold(client, code, seal=" sl-01 "), ErrorCode.NO_MISMATCH)

    assert all_written() == before


@pytest.mark.parametrize("lane", [None, "OUT-1"], ids=["no-lane", "out-lane"])
def test_io_hold_outside_an_in_lane_is_lane_required(lane):
    code = drop_code()
    client, _ = gate_user_at(lane)
    before = all_written()

    refused(hold(client, code, seal=SEAL_CARRIED), ErrorCode.GATE_LANE_REQUIRED)

    assert all_written() == before


def test_io_hold_of_a_pickup_or_gated_in_visit_is_not_open():
    pickup = approved_code(import_pickup(7)[1])
    code = drop_code()
    client, _ = gate_user_at()
    ok(confirm(client, code, body([photo(client, code)])))
    apply_now(code)
    assert visit(code).status == "GATED_IN"
    before = all_written()

    for visit_code in (pickup, code):
        payload = refused(
            hold(client, visit_code, seal=SEAL_CARRIED),
            ErrorCode.TRUCK_VISIT_NOT_OPEN,
        )
        assert visit_code in payload["message"]

    assert all_written() == before


def test_hold_with_a_blank_container_number_is_a_validation_error():
    code = drop_code()
    client, _ = gate_user_at()

    payload = refused(hold(client, code, container="  "), ErrorCode.VALIDATION_ERROR)

    assert list(payload["fields"]) == ["container_number"]
    assert not LaneAttempt.objects.exists()


def test_hold_with_a_too_long_seal_is_a_validation_error():
    code = drop_code()
    client, _ = gate_user_at()
    before = all_written()

    payload = refused(hold(client, code, seal="X" * 21), ErrorCode.VALIDATION_ERROR)

    assert list(payload["fields"]) == ["seal_no"]
    assert all_written() == before


def test_hold_of_a_gate_in_pending_visit_is_not_open():
    code = drop_code()
    client, _ = gate_user_at()
    ok(confirm(client, code, body([photo(client, code)])))
    assert visit(code).status == "GATE_IN_PENDING"
    before = all_written()

    refused(hold(client, code, seal=SEAL_CARRIED), ErrorCode.TRUCK_VISIT_NOT_OPEN)

    assert all_written() == before


def test_hold_of_an_unknown_visit_is_not_found():
    client, _ = gate_user_at()

    refused(hold(client, "LX-999999", seal=SEAL_CARRIED), ErrorCode.NOT_FOUND)


@pytest.mark.parametrize("role", NOT_GATE)
def test_only_gate_holds(role):
    code = drop_code()

    refused(
        hold(client_for(role), code, seal=SEAL_CARRIED),
        ErrorCode.PERMISSION_DENIED,
    )


# ---------------------------------------------------------------------------
# Gỡ cảnh báo sai seal lúc xác nhận gate-in.
# ---------------------------------------------------------------------------


def test_io_seal_override_resolves_the_alert_and_gates_in():
    code = drop_code()
    client, user = gate_user_at()
    data = body(
        [photo(client, code)],
        seal_no=SEAL_CARRIED,
        seal_override_reason="  Seal hãng thay   tại kho ",
    )

    payload = ok(confirm(client, code, data))

    assert payload["stage"] == "WAITING_OPTIMIZER"
    assert visit(code).status == "GATE_IN_PENDING"
    assert visit(code).seal_observed == SEAL_CARRIED_STORED
    [alert] = lane_alerts(code)
    assert (alert.kind, alert.status) == ("SEAL_MISMATCH", "RESOLVED")
    assert alert.detail == f"Sai seal ở làn IN 1 ({code})"
    assert alert.resolved_by_id == user.pk
    # Lý do chuẩn hóa như mọi lý do (`common.rules.reason`): bỏ khoảng trắng đầu/cuối.
    assert alert.resolve_reason == "Seal hãng thay   tại kho"
    assert alert.resolved_at is not None
    [resolved] = entries("ALERT_RESOLVE")
    assert resolved.reason == "Seal hãng thay   tại kho"
    assert resolved.after["alert_id"] == alert.pk
    assert len(entries("ALERT_OPEN")) == 1
    assert len(entries("GATE_IN_CONFIRM")) == 1


def test_io_seal_override_after_hold_resolves_the_same_alert_and_attempt():
    code = drop_code()
    client, _ = gate_user_at()
    held = ok(hold(client, code, seal=SEAL_CARRIED))
    waiting = ok(client.get(WAITING_URL))["items"]
    assert [item["id"] for item in waiting] == [held["lane_attempt_id"]]

    ok(
        confirm(
            client,
            code,
            body(
                [photo(client, code)],
                seal_no=SEAL_CARRIED,
                seal_override_reason="Đã kiểm seal",
            ),
        ),
    )

    [alert] = lane_alerts(code)
    assert alert.pk == held["alert_id"]
    assert alert.status == "RESOLVED"
    attempt = LaneAttempt.objects.get(pk=held["lane_attempt_id"])
    assert attempt.status == "RESOLVED"
    assert attempt.closed_at is not None
    assert len(entries("ALERT_OPEN")) == 1
    assert ok(client.get(WAITING_URL))["items"] == []


def test_io_seal_override_with_a_wrong_container_is_still_a_mismatch():
    code = drop_code()
    client, _ = gate_user_at()
    data = body(
        [photo(client, code)],
        container_number=OTHER_NUMBER,
        seal_no=SEAL_CARRIED,
        seal_override_reason="Đã kiểm seal",
    )
    before = all_written()

    payload = refused(confirm(client, code, data), ErrorCode.GATE_IN_MISMATCH)

    assert sorted(payload["fields"]) == ["container_number", "seal_no"]
    assert all_written() == before


def test_io_wrong_seal_without_a_reason_is_still_a_mismatch():
    code = drop_code()
    client, _ = gate_user_at()
    data = body([photo(client, code)], seal_no=SEAL_CARRIED, seal_override_reason=None)
    before = all_written()

    refused(confirm(client, code, data), ErrorCode.GATE_IN_MISMATCH)

    assert all_written() == before


def test_a_blank_seal_override_reason_is_reason_required():
    code = drop_code()
    client, _ = gate_user_at()
    data = body([photo(client, code)], seal_no=SEAL_CARRIED, seal_override_reason=" ")
    before = all_written()

    payload = refused(confirm(client, code, data), ErrorCode.REASON_REQUIRED)

    assert list(payload["fields"]) == ["seal_override_reason"]
    assert all_written() == before


def test_a_too_long_seal_override_reason_is_a_validation_error():
    code = drop_code()
    client, _ = gate_user_at()
    data = body(
        [photo(client, code)],
        seal_no=SEAL_CARRIED,
        seal_override_reason="x" * 501,
    )

    payload = refused(confirm(client, code, data), ErrorCode.VALIDATION_ERROR)

    assert list(payload["fields"]) == ["seal_override_reason"]


def test_a_reason_with_a_matching_seal_is_ignored():
    code = drop_code()
    client, _ = gate_user_at()
    data = body([photo(client, code)], seal_override_reason="")

    payload = ok(confirm(client, code, data))

    assert payload["stage"] == "WAITING_OPTIMIZER"
    assert not Alert.objects.exists()
    assert not entries("ALERT_RESOLVE")


def test_gating_in_does_not_resolve_alerts_without_the_override():
    """Lượt có cảnh báo sai số container đang mở rồi gate-in đúng: lần thử đóng
    (`RESOLVED`), cảnh báo giữ nguyên (chỉ đường gỡ sai seal mới gỡ cảnh báo)."""
    code = drop_code()
    client, _ = gate_user_at()
    held = ok(hold(client, code, container=OTHER_NUMBER))

    ok(confirm(client, code, body([photo(client, code)])))

    assert LaneAttempt.objects.get(pk=held["lane_attempt_id"]).status == "RESOLVED"
    assert Alert.objects.get(pk=held["alert_id"]).status == "OPEN"


# ---------------------------------------------------------------------------
# "Xe đang chờ" và "Bỏ khỏi danh sách".
# ---------------------------------------------------------------------------


def test_io_waiting_lists_open_attempts_of_the_lane_in_this_shift():
    codes = [drop_code(container_number=container_number(n)) for n in (11, 12, 13, 14)]
    client, _ = gate_user_at("IN-1")
    first = ok(hold(client, codes[0], container=OTHER_NUMBER))
    second = ok(hold(client, codes[1], container=OTHER_NUMBER))
    # Ca trước, cùng làn.
    earlier = ok(hold(client, codes[2], container=OTHER_NUMBER))
    since = gate_in_rules.waiting_since(timezone.now(), shift_clock())
    LaneAttempt.objects.filter(pk=earlier["lane_attempt_id"]).update(
        created_at=since - timedelta(minutes=1),
    )
    # Làn khác, ca này.
    other_lane, _ = gate_user_at("IN-2")
    ok(hold(other_lane, codes[3], container=OTHER_NUMBER))

    items = ok(client.get(WAITING_URL))["items"]

    assert [item["id"] for item in items] == [
        first["lane_attempt_id"],
        second["lane_attempt_id"],
    ]
    item = items[0]
    assert set(item) == ATTEMPT_FIELDS
    assert item["kind"] == "CONTAINER_MISMATCH"
    assert (item["lane"], item["lane_label"], item["lane_direction"]) == (
        "IN-1",
        "Làn IN 1",
        "IN",
    )
    assert (item["status"], item["closed_at"]) == ("OPEN", None)
    assert item["truck_visit_code"] == codes[0]
    assert item["container_number"] == container_number(11)
    assert item["container_number_display"] == "TCXU 000011 " + container_number(11)[-1]


def test_waiting_without_a_lane_is_lane_required():
    client, _ = gate_user_at(None)

    refused(client.get(WAITING_URL), ErrorCode.GATE_LANE_REQUIRED)


@pytest.mark.parametrize("role", NOT_GATE)
def test_only_gate_reads_the_waiting_list(role):
    refused(client_for(role).get(WAITING_URL), ErrorCode.PERMISSION_DENIED)


def test_io_dismiss_closes_the_attempt_and_keeps_the_alert():
    code = drop_code()
    client, user = gate_user_at()
    held = ok(hold(client, code, seal=SEAL_CARRIED))
    key = str(uuid4())

    payload = ok(dismiss(client, held["lane_attempt_id"], key=key))

    assert set(payload) == ATTEMPT_FIELDS
    assert payload["status"] == "DISMISSED"
    assert payload["closed_at"] is not None
    attempt = LaneAttempt.objects.get(pk=held["lane_attempt_id"])
    assert attempt.status == "DISMISSED"
    assert attempt.closed_at is not None
    assert Alert.objects.get(pk=held["alert_id"]).status == "OPEN"
    [entry] = entries("LANE_ATTEMPT_DISMISS")
    assert (entry.actor_id, entry.object_type, entry.object_code) == (
        user.pk,
        "TruckVisit",
        code,
    )
    assert entry.after == {
        "lane_attempt_id": attempt.pk,
        "kind": "SEAL_MISMATCH",
        "lane": "IN-1",
    }
    assert ok(client.get(WAITING_URL))["items"] == []
    # Gửi lại cùng key: phản hồi đã lưu.
    assert ok(dismiss(client, attempt.pk, key=key)) == payload
    # Key mới trên dòng đã đóng: 409, không ghi gì.
    before = all_written()
    refused(dismiss(client, attempt.pk), ErrorCode.LANE_ATTEMPT_CLOSED)
    assert all_written() == before


def test_dismissing_a_resolved_attempt_is_lane_attempt_closed():
    """Lần thử đã `RESOLVED` vì gate-in thành công: bỏ khỏi danh sách là 409, không
    ghi gì."""
    code = drop_code()
    client, _ = gate_user_at()
    held = ok(hold(client, code, seal=SEAL_CARRIED))
    ok(confirm(client, code, body([photo(client, code)])))
    attempt = LaneAttempt.objects.get(pk=held["lane_attempt_id"])
    assert attempt.status == "RESOLVED"
    before = all_written()

    refused(dismiss(client, attempt.pk), ErrorCode.LANE_ATTEMPT_CLOSED)

    assert all_written() == before


def test_dismissing_an_unknown_attempt_is_not_found():
    client, _ = gate_user_at()

    refused(dismiss(client, 999_999), ErrorCode.NOT_FOUND)


@pytest.mark.parametrize(
    "role",
    [role for role in NOT_GATE if role != Role.DISPATCHER_ADMIN],
)
def test_only_gate_and_dispatcher_dismiss(role):
    """Retro Epic 5 A1: Điều độ/Quản trị cũng bỏ được (thẻ "Ở làn cổng" của D1);
    Quản lý, Khách hàng, Lái RTG thì 403."""
    code = drop_code()
    client, _ = gate_user_at()
    held = ok(hold(client, code, seal=SEAL_CARRIED))

    refused(
        dismiss(client_for(role), held["lane_attempt_id"]),
        ErrorCode.PERMISSION_DENIED,
    )


def test_io_dispatcher_dismisses_an_attempt():
    """Điều độ/Quản trị bỏ một lần thử `OPEN` (mọi loại): 200 `DISMISSED`, nhật ký
    `LANE_ATTEMPT_DISMISS` ghi người bỏ; bỏ lại dòng đã đóng: 409."""
    code = drop_code()
    client, _ = gate_user_at()
    held = ok(hold(client, code, seal=SEAL_CARRIED))
    dispatcher = UserFactory.create(role=Role.DISPATCHER_ADMIN)
    dispatcher_client = logged_in(dispatcher)

    payload = ok(dismiss(dispatcher_client, held["lane_attempt_id"]))

    assert payload["status"] == "DISMISSED"
    assert payload["closed_at"] is not None
    attempt = LaneAttempt.objects.get(pk=held["lane_attempt_id"])
    assert attempt.status == "DISMISSED"
    [entry] = entries("LANE_ATTEMPT_DISMISS")
    assert (entry.actor_id, entry.object_code) == (dispatcher.pk, code)
    assert entry.after == {
        "lane_attempt_id": attempt.pk,
        "kind": "SEAL_MISMATCH",
        "lane": "IN-1",
    }
    assert ok(client.get(WAITING_URL))["items"] == []
    refused(
        dismiss(dispatcher_client, attempt.pk),
        ErrorCode.LANE_ATTEMPT_CLOSED,
    )


# ---------------------------------------------------------------------------
# Tra lượt: giờ vào cổng và làn vào.
# ---------------------------------------------------------------------------


def test_io_truck_visit_shows_gate_in_time_and_lane():
    code = drop_code()
    client, _ = gate_user_at("IN-3")
    ok(confirm(client, code, body([photo(client, code)])))
    pending = ok(client.get(f"/api/truck-visits/{code}"))
    assert pending["gated_in_at"] is None
    assert pending["lane_in"] == {"code": "IN-3", "label": "Làn IN 3"}

    apply_now(code)

    payload = ok(client.get(f"/api/truck-visits/{code}"))
    assert payload["status"] == "GATED_IN"
    assert payload["gated_in_at"] is not None
    assert payload["lane_in"] == {"code": "IN-3", "label": "Làn IN 3"}


# ---------------------------------------------------------------------------
# Dữ liệu cá nhân.
# ---------------------------------------------------------------------------


def test_personal_data_never_reaches_alerts_audit_or_logs(caplog):
    """Cho xe chờ (sai số container, sai seal), bỏ khỏi danh sách, gỡ sai seal lúc
    xác nhận: Alert, AuditEntry và log không có biển số, tên tài xế, số container hay
    seal xe mang."""
    caplog.set_level(logging.DEBUG)
    held, override = (drop_code(container_number=container_number(n)) for n in (21, 22))
    client, _ = gate_user_at()
    before = AuditEntry.objects.order_by("-pk").values_list("pk", flat=True).first()
    container_hold = ok(
        hold(client, held, container=OTHER_NUMBER_TYPED, seal=SEAL_CARRIED),
    )
    ok(dismiss(client, container_hold["lane_attempt_id"]))
    ok(hold(client, override, container=container_number(22), seal=SEAL_CARRIED))
    data = body(
        [photo(client, override)],
        container_number=container_number(22),
        seal_no=SEAL_CARRIED,
        seal_override_reason="Đã kiểm seal",
    )
    ok(confirm(client, override, data))

    dumps = [
        json.dumps(model_to_dict(entry), default=str, ensure_ascii=False)
        for entry in AuditEntry.objects.filter(pk__gt=before or 0)
    ] + [
        json.dumps(model_to_dict(alert), default=str, ensure_ascii=False)
        for alert in Alert.objects.all()
    ]
    dumps.append(caplog.text)

    assert len(dumps) > 1
    secrets = (
        PLATE,
        PLATE_STORED,
        DRIVER,
        DRIVER_STORED,
        "Tấn Dũng",
        SEAL_CARRIED,
        SEAL_CARRIED_STORED,
        OTHER_NUMBER,
        OTHER_NUMBER_TYPED,
    )
    for text in dumps:
        for secret in secrets:
            assert secret not in text, text
