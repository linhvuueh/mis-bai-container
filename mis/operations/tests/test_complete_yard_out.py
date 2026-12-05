"""I/O Matrix story 5.7 phần A, dòng "Hoàn thành YARD_OUT": Lái RTG bấm "Hoàn thành"
lệnh lấy ra (`POST /api/work-orders/{id}/complete`) thì `yard.remove(TRUCK)` nhấc
container khỏi bãi trong cùng transaction.

Bãi có 24 block mặc định ghi thẳng bằng ORM; RTG-07 phụ trách F5. Lệnh `YARD_OUT`
(`origin = GATE`) tạo rồi phát hành qua `operations.services`, Lái RTG bắt đầu và hoàn
thành qua API cabin thật. Giờ máy chủ đóng băng trong ca ngày. Bất biến claim-lệnh
(AD-6) kiểm sau mọi test.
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
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.helpers import vn
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import placed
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
SOURCE = "F5-31-2-1"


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


def yard_out(serial: int = 1, source: str = SOURCE) -> WorkOrderView:
    """Lệnh lấy ra đã phát hành cho một container đã thông quan đặt ở ô `source`."""
    box = placed(serial, source, customs_status="CLEARED")
    order = services.create_order(
        SYSTEM,
        OrderKind.YARD_OUT,
        box.pk,
        OrderOrigin.GATE,
    ).order
    assert services.release_order(SYSTEM, order.id, order.version).released
    return view(order.id)


def test_io_completing_a_yard_out_removes_the_container_to_the_truck(operator):
    order = started(operator, yard_out())
    assert order.status.value == "IN_PROGRESS"

    payload = ok(act(operator, order, "complete"))

    assert payload["outcome"] == "DONE"
    assert WorkOrder.objects.get(pk=order.id).status == "DONE"
    container = Container.objects.get(pk=order.container_id)
    assert container.stage == "ON_TRUCK"
    assert not SlotClaim.objects.filter(container_id=container.pk).exists()
    event = OperationEvent.objects.filter(container_id=container.pk).latest("pk")
    assert (event.kind, event.cause, event.exit_via) == ("REMOVE", "ORDER", "TRUCK")
    assert (event.order_id, event.order_kind, event.equipment_id) == (
        order.id,
        "YARD_OUT",
        order.rtg_id,
    )
    slot = (event.src_block_code, event.src_bay, event.src_row, event.src_tier)
    assert "-".join(map(str, slot)) == SOURCE
    assert AuditEntry.objects.filter(
        action="WORK_ORDER_COMPLETE",
        object_id=order.id,
    ).exists()


def test_io_a_failure_while_removing_rolls_everything_back(operator, monkeypatch):
    order = started(operator, yard_out())
    before = written()

    def fail(*_args, **_kwargs):
        raise DomainError(ErrorCode.HC_VIOLATION, "Vi phạm HC lúc nhấc.")

    monkeypatch.setattr(yard_services, "remove", fail)

    refused(act(operator, order, "complete"), ErrorCode.HC_VIOLATION)

    assert written() == before
    assert Container.objects.get(pk=order.container_id).stage == "IN_YARD"
    assert WorkOrder.objects.get(pk=order.id).status == "IN_PROGRESS"
