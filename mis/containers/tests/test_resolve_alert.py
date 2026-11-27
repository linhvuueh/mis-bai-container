"""`containers.services.resolve_alert` và `rules.visit.hc_violation_alert` (story 3.4
phần A): gỡ một Alert OPEN kèm lý do; câu và dữ liệu của Alert HC_VIOLATION.

Hàm lõi gọi `require_transaction()`, nên test bọc lời gọi trong một `@entrypoint`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.containers import services
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.visit import AlertKind
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_alert
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.django_db

REASON = "Đã kiểm seal tại cổng, khớp chứng từ"


@entrypoint
def run[R](call: Callable[[], R]) -> R:
    return call()


def refused(call: Callable[[], object]) -> DomainError:
    with pytest.raises(DomainError) as caught:
        run(call)
    return caught.value


def test_resolve_sets_status_time_user_and_reason():
    box = create_container(container_number(1))
    alert = create_alert(box, "SEAL_MISMATCH")
    user = UserFactory.create()

    resolved = run(
        lambda: services.resolve_alert(alert.pk, box.pk, by=user.pk, reason=REASON),
    )

    alert.refresh_from_db()
    assert resolved.pk == alert.pk
    assert alert.status == "RESOLVED"
    assert alert.resolved_at is not None
    assert alert.resolved_by_id == user.pk
    assert alert.resolve_reason == REASON


def test_resolved_alert_leaves_the_open_list():
    box = create_container(container_number(1))
    seal = create_alert(box, "SEAL_MISMATCH")
    vgm = create_alert(box, "VGM_EXCEEDED")

    run(lambda: services.resolve_alert(seal.pk, box.pk, by=None, reason=REASON))

    facts = services.panel_facts([box.pk])[box.pk]
    assert [alert.id for alert in facts.open_alerts] == [vgm.pk]


def test_resolving_twice_is_invalid_transition():
    box = create_container(container_number(1))
    alert = create_alert(box, "SEAL_MISMATCH")
    run(lambda: services.resolve_alert(alert.pk, box.pk, by=None, reason=REASON))

    error = refused(
        lambda: services.resolve_alert(alert.pk, box.pk, by=None, reason="Lần hai"),
    )

    assert error.code == ErrorCode.INVALID_TRANSITION
    assert error.message == visit_rules.ALERT_NOT_OPEN
    alert.refresh_from_db()
    assert alert.resolve_reason == REASON


def test_alert_of_another_container_is_not_found():
    box = create_container(container_number(1))
    other = create_container(container_number(2))
    alert = create_alert(other, "SEAL_MISMATCH")

    error = refused(
        lambda: services.resolve_alert(alert.pk, box.pk, by=None, reason=REASON),
    )

    assert error.code == ErrorCode.NOT_FOUND
    alert.refresh_from_db()
    assert alert.status == "OPEN"


@pytest.mark.parametrize("container_id", [999_999_999, None])
def test_missing_alert_or_container_is_not_found(container_id):
    box = create_container(container_number(1))
    target = box.pk if container_id is None else container_id

    error = refused(
        lambda: services.resolve_alert(999_999_999, target, by=None, reason=REASON),
    )

    assert error.code == ErrorCode.NOT_FOUND


# ---------------------------------------------------------------------------
# hc_violation_alert.
# ---------------------------------------------------------------------------


def test_hc_violation_alert_joins_messages_and_lists_codes():
    detail, data = visit_rules.hc_violation_alert(
        [
            ("HC-4", "Vi phạm HC-4: block F1 là khu hàng xuất."),
            ("HC-8", "Vi phạm HC-8: VGM vượt."),
        ],
    )

    assert detail == "Vi phạm HC-4: block F1 là khu hàng xuất. Vi phạm HC-8: VGM vượt."
    assert data == {"codes": ["HC-4", "HC-8"]}


def test_hc_violation_alert_detail_fits_the_column():
    detail, data = visit_rules.hc_violation_alert(
        [("HC-2", "x" * 300), ("HC-7", "y" * 300)],
    )

    assert len(detail) == visit_rules.ALERT_DETAIL_MAX_LENGTH
    assert detail.endswith("…")
    assert data == {"codes": ["HC-2", "HC-7"]}


# ---------------------------------------------------------------------------
# lock_open_alert, open_alert_data.
# ---------------------------------------------------------------------------


def test_lock_open_alert_returns_the_alert_without_writing():
    box = create_container(container_number(1))
    alert = create_alert(box, "HC_VIOLATION", data={"codes": ["HC-4"]})

    locked = run(lambda: services.lock_open_alert(alert.pk, box.pk))

    assert (locked.pk, locked.kind, locked.status) == (alert.pk, "HC_VIOLATION", "OPEN")


def test_lock_open_alert_refuses_like_resolve():
    box = create_container(container_number(1))
    other = create_container(container_number(2))
    foreign = create_alert(other, "SEAL_MISMATCH")
    done = create_alert(box, "SEAL_MISMATCH", status="RESOLVED")

    missing = refused(lambda: services.lock_open_alert(foreign.pk, box.pk))
    closed = refused(lambda: services.lock_open_alert(done.pk, box.pk))

    assert missing.code == ErrorCode.NOT_FOUND
    assert closed.code == ErrorCode.INVALID_TRANSITION


def test_open_alert_data_lists_only_open_alerts_of_the_kind():
    box = create_container(container_number(1))
    first = create_alert(box, "HC_VIOLATION", data={"codes": ["HC-4"]})
    create_alert(box, "HC_VIOLATION", data={"codes": ["HC-8"]}, status="RESOLVED")
    create_alert(box, "SEAL_MISMATCH", data={"seal": "X"})

    assert services.open_alert_data(box.pk, AlertKind.HC_VIOLATION) == {
        first.pk: {"codes": ["HC-4"]},
    }
