"""I/O Matrix story 5.4 phần A, dòng "Cabin hoàn thành YARD_IN": Lái RTG bấm "Hoàn
thành" lệnh hạ bãi (`POST /api/work-orders/{id}/complete`) thì `yard.place()` đặt
container vào ô đích trong cùng transaction.

Bãi có 24 block mặc định ghi thẳng bằng ORM; RTG-07 phụ trách F5. Lệnh `YARD_IN` gán
tay ô đích rồi phát hành qua `operations.services` (claim `RESERVED`), Lái RTG bắt đầu
và hoàn thành qua API cabin thật. Giờ máy chủ đóng băng trong ca ngày. Bất biến
claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import SYSTEM
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.rules.work_order import TargetSource
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.helpers import vn
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import view
from mis.operations.tests.test_cabin_api import act
from mis.operations.tests.test_cabin_api import login
from mis.operations.tests.test_cabin_api import ok
from mis.operations.tests.test_cabin_api import refused
from mis.operations.tests.test_cabin_api import started
from mis.operations.tests.test_cabin_api import written
from mis.yard import services as yard_services
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from django.test import Client

    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db

NOW = vn(29, 10, 0)
TARGET = "F5-41-1-1"


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def operator() -> Client:
    """Lái RTG được gán RTG-07 (phụ trách F5) trong ca ngày hiện tại."""
    rtg = create_equipment("RTG-07", blocks=("F5",))
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtg, user, NOW.date())
    return login(user)


def yard_in(serial: int = 1, target: str = TARGET) -> WorkOrderView:
    """Lệnh hạ bãi đã phát hành cho một lượt EXPECTED, giữ ô `target` (RESERVED)."""
    box = create_container(container_number(serial), vgm_kg=20_000)
    order = services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.GATE,
        S(target),
        TargetSource.MANUAL,
    ).order
    assert services.release_order(SYSTEM, order.id, order.version).released
    return view(order.id)


def test_io_completing_a_yard_in_places_the_container(operator):
    order = started(operator, yard_in())
    assert order.status.value == "IN_PROGRESS"

    payload = ok(act(operator, order, "complete"))

    assert payload["outcome"] == "DONE"
    assert WorkOrder.objects.get(pk=order.id).status == "DONE"
    container = Container.objects.get(pk=order.container_id)
    assert container.stage == "IN_YARD"
    claim = SlotClaim.objects.get(container_id=container.pk)
    assert claim.kind == "OCCUPIED"
    assert claim.holder_order_id == order.id
    assert not SlotClaim.objects.filter(kind="RESERVED").exists()
    [event] = OperationEvent.objects.filter(container_id=container.pk)
    assert (event.kind, event.cause) == ("PLACE", "ORDER")
    assert (event.order_id, event.order_kind, event.equipment_id) == (
        order.id,
        "YARD_IN",
        order.rtg_id,
    )
    assert event.suggestion_source == "MANUAL"
    slot = (event.dst_block_code, event.dst_bay, event.dst_row, event.dst_tier)
    assert "-".join(map(str, slot)) == TARGET
    assert AuditEntry.objects.filter(
        action="WORK_ORDER_COMPLETE",
        object_id=order.id,
    ).exists()


def test_io_a_failure_while_placing_rolls_everything_back(operator, monkeypatch):
    order = started(operator, yard_in())
    before = written()

    def fail(*_args, **_kwargs):
        raise DomainError(ErrorCode.HC_VIOLATION, "Vi phạm HC lúc đặt.")

    monkeypatch.setattr(yard_services, "place", fail)

    refused(act(operator, order, "complete"), ErrorCode.HC_VIOLATION)

    assert written() == before
    assert Container.objects.get(pk=order.container_id).stage == "EXPECTED"
    assert WorkOrder.objects.get(pk=order.id).status == "IN_PROGRESS"
