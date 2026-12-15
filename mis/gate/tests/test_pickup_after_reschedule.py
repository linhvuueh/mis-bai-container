"""Xe lấy hàng tới cổng khi tàu vừa đổi lịch (retro Epic 6, B2/R2, V2).

Kế hoạch dỡ đã duyệt, tàu đổi lịch nên có kế hoạch thay thế chờ duyệt; Lái RTG vẫn làm
xong lệnh dỡ cũ. Xe tới lấy container đó: GATE xác nhận gate-in qua HTTP phải được, có
lệnh lấy ra, không bị dòng bản sao của kế hoạch thay thế chặn.
"""

from __future__ import annotations

import pytest

from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import user_actor
from mis.common.roles import Role
from mis.gate.tests.test_api import customer
from mis.gate.tests.test_api import pickup_body
from mis.gate.tests.test_api import post
from mis.gate.tests.test_gate_in import _settings
from mis.gate.tests.test_gate_in import _yard
from mis.gate.tests.test_gate_in import ok
from mis.gate.tests.test_gate_in_pickup import assert_gated_in
from mis.gate.tests.test_gate_in_pickup import confirmed_pickup
from mis.gate.tests.test_truck_visits import approved_code
from mis.identity.tests.factories import UserFactory
from mis.operations import services as operations_services
from mis.operations.models import WorkOrder
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view
from mis.operations.tests.plans import apply_plan
from mis.operations.tests.plans import discharge_box
from mis.operations.tests.plans import expire_job
from mis.operations.tests.plans import make_plan
from mis.operations.tests.plans import plan_orders
from mis.operations.tests.test_vessel_plan_replacement import change_schedule
from mis.operations.tests.test_vessel_plan_replacement import later_cutoff
from mis.operations.tests.test_vessel_plan_replacement import proposed_replacement
from mis.operations.tests.test_vessel_plan_replacement import replacement_of

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _gate_yard(settings):
    _settings(settings)
    _yard()
    yield
    assert_claims_match_orders()


@pytest.mark.parametrize("plan_status", ["COMPUTING", "PENDING_APPROVAL"])
def test_pickup_gates_in_while_a_replacement_plan_is_open(plan_status):
    """Kế hoạch thay thế đang chờ bộ tối ưu, hay đã có ô đề xuất và chờ duyệt."""
    actor = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    voyage = create_vessel_visit("SONGHAU", "2611W")
    box = discharge_box(1, voyage, customs_status="CLEARED")
    plan = make_plan(voyage, [box])
    apply_plan(plan, expire_job(plan))
    operations_services.approve_vessel_plan(actor, plan.code)
    change_schedule(actor, voyage, **later_cutoff(voyage))
    if plan_status == "PENDING_APPROVAL":
        proposed_replacement(plan)
    [old] = plan_orders(plan)
    complete(start(view(old.pk)))
    client, _ = customer()
    registered = ok(post(client, pickup_body(container_number=box.number)))
    code = approved_code(registered["id"])

    _, payload = confirmed_pickup(code)

    order = assert_gated_in(code, box)
    assert payload["order_code"] == order.code
    assert order.status == "RELEASED"
    replacement = replacement_of(plan)
    assert replacement.status == plan_status
    copy = WorkOrder.objects.get(vessel_plan=replacement, container=box)
    assert copy.status == "PENDING_APPROVAL"
