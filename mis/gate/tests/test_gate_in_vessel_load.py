"""Gate-in container xuất đã có lệnh xếp tàu bị giữ, và chuỗi máy chủ tới lúc xếp lên
tàu (story 6.5 phần A).

Chuỗi: kế hoạch xếp đã duyệt (lệnh `LOAD` của container chưa vào bãi bị giữ
`NOT_IN_YARD`) → Khách hàng đăng ký hạ hàng xuất, GATE duyệt, xác nhận gate-in (lệnh
`YARD_IN` tạo cạnh lệnh `LOAD`) → `worker-realtime` gợi ý ô → RTG hạ bãi (lệnh `LOAD`
gắn vào claim nguồn, đổi lý do sang `NOT_CLEARED`) → Điều độ cập nhật cờ hải quan (lệnh
`LOAD` tự phát hành) → RTG bắt đầu, hoàn thành → container `DEPARTED`, nhật ký đủ mốc.

Gọi API qua `django.test.Client`; kế hoạch dựng bằng các hàm lõi của import danh sách
xếp (`operations/tests/plans.py`). Bãi như `test_gate_in.py` (24 block, RTG-01 phụ trách
mọi block, 8 làn). Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.common.actors import user_actor
from mis.common.roles import Role
from mis.containers.tests.factories import create_container
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_api import customer
from mis.gate.tests.test_api import export_body
from mis.gate.tests.test_api import open_visit
from mis.gate.tests.test_api import post
from mis.gate.tests.test_container_facts import customs
from mis.gate.tests.test_gate_in import _settings
from mis.gate.tests.test_gate_in import _yard
from mis.gate.tests.test_gate_in import apply_now
from mis.gate.tests.test_gate_in import body
from mis.gate.tests.test_gate_in import confirm
from mis.gate.tests.test_gate_in import gate_at
from mis.gate.tests.test_gate_in import gate_order
from mis.gate.tests.test_gate_in import ok
from mis.gate.tests.test_gate_in import photo
from mis.gate.tests.test_gate_in import visit
from mis.gate.tests.test_truck_visits import approved_code
from mis.identity.tests.factories import UserFactory
from mis.operations import services as operations_services
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import leaving_of
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view
from mis.operations.tests.plans import make_plan
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from mis.containers.models import Container

pytestmark = pytest.mark.django_db

NUMBER = "TCXU0759543"  # như `export_body`
REASON = "Đã có tờ khai thông quan"


@pytest.fixture(autouse=True)
def _gate_yard(settings):
    _settings(settings)
    _yard()
    yield
    assert_claims_match_orders()


def approved_load_plan() -> tuple[Container, VesselPlan]:
    """Chuyến còn 22 giờ tới cut-off; lượt `EXPECTED` của container xuất (như import
    danh sách xếp tạo, chưa thông quan, cùng VGM và seal với đăng ký hạ hàng) và một
    container trong bãi đủ điều kiện xếp; kế hoạch xếp cả hai đã duyệt (dòng trong bãi
    phát hành, dòng chưa vào bãi bị giữ `NOT_IN_YARD`)."""
    voyage = open_visit(voyage_no="651N")
    box = create_container(NUMBER, vessel_visit=voyage, vgm_kg=24_000, seal_no="SL-01")
    anchor = placed(41, "F5-41-1-1", vessel_visit=voyage, customs_status="CLEARED")
    plan = make_plan(voyage, [], load=[box, anchor])
    dispatcher = user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))
    operations_services.approve_vessel_plan(dispatcher, plan.code)
    plan.refresh_from_db()
    assert plan.status == "APPROVED"
    return box, plan


def load_of(box: Container) -> WorkOrder:
    return WorkOrder.objects.get(container=box, kind="LOAD")


def held_codes(order: WorkOrder) -> list[str]:
    assert order.blocked_reason["code"] == "HELD", order.blocked_reason
    return [item["code"] for item in order.blocked_reason["params"]["held_reasons"]]


def gated_in(box: Container) -> str:
    """Khách hàng đăng ký hạ hàng xuất cho chuyến của `box`, GATE duyệt rồi xác nhận
    gate-in ở IN-1; trả mã lượt `LX-`."""
    client, _ = customer()
    response = post(client, export_body(box.vessel_visit))
    assert response.status_code == HTTPStatus.OK, response.json()
    code = approved_code(response.json()["id"])
    gate = gate_at()
    ok(confirm(gate, code, body([photo(gate, code)])))
    return code


def test_io_gate_in_works_for_a_container_whose_load_waits_for_the_yard():
    box, _ = approved_load_plan()
    load = load_of(box)
    assert held_codes(load) == ["NOT_IN_YARD"]

    code = gated_in(box)

    current = visit(code)
    assert current.status == "GATE_IN_PENDING"
    assert current.transaction.container_id == box.pk
    yard_in = gate_order(code)
    assert (yard_in.kind, yard_in.status) == ("YARD_IN", "PLANNING")
    load.refresh_from_db()
    assert load.status == "PENDING_APPROVAL"
    assert held_codes(load) == ["NOT_IN_YARD"]


def test_the_bay_shows_the_yard_in_as_the_active_order_of_the_reserved_cell():
    """Ô giữ chỗ của lệnh hạ bãi: lệnh đang hoạt động là lệnh `YARD_IN`, không phải
    lệnh `LOAD` chưa phát hành (id nhỏ hơn) của cùng lượt."""
    box, _ = approved_load_plan()
    load = load_of(box)
    code = gated_in(box)
    apply_now(code)
    yard_in = gate_order(code)
    assert yard_in.pk > load.pk
    claim = SlotClaim.objects.select_related("block").get(
        container=box,
        kind="RESERVED",
    )
    slot = f"{claim.block.code}-{claim.bay}-{claim.row}-{claim.tier}"

    response = client_for(Role.DISPATCHER_ADMIN).get(
        f"/api/yard/blocks/{claim.block.code}/bays/{claim.bay}",
    )

    assert response.status_code == HTTPStatus.OK, response.content
    cells = {cell["slot"]["code"]: cell for cell in response.json()["cells"]}
    assert cells[slot]["active_order"] == {"id": yard_in.pk, "code": yard_in.code}


def test_io_vessel_load_chain_ends_departed_with_every_milestone():
    box, _ = approved_load_plan()
    load = load_of(box)

    # Gate-in, gợi ý ô, RTG hạ bãi.
    code = gated_in(box)
    apply_now(code)
    yard_in = gate_order(code)
    assert yard_in.status == "RELEASED"
    complete(start(view(yard_in.pk)))
    box.refresh_from_db()
    assert box.stage == "IN_YARD"
    load.refresh_from_db()
    assert leaving_of(box) == load.pk
    assert load.status == "PENDING_APPROVAL"
    assert held_codes(load) == ["NOT_CLEARED"]

    # G5: cờ hải quan; lệnh xếp tự phát hành cho RTG của block nguồn.
    response = customs(
        client_for(Role.DISPATCHER_ADMIN),
        box.pk,
        {"status": "CLEARED", "reason": REASON},
    )
    assert response.status_code == HTTPStatus.OK, response.json()
    load.refresh_from_db()
    assert load.status == "RELEASED"
    assert load.rtg_id is not None

    # RTG xếp lên tàu.
    done = complete(start(view(load.pk)))

    assert done.status.value == "DONE"
    box.refresh_from_db()
    assert (box.stage, box.exit_via) == ("DEPARTED", "VESSEL")
    assert not SlotClaim.objects.filter(container=box).exists()
    events = list(
        OperationEvent.objects.filter(container_id=box.pk)
        .order_by("pk")
        .values_list("kind", "cause", "order_kind"),
    )
    assert ("PLACE", "ORDER", "YARD_IN") in events
    assert events[-1] == ("REMOVE", "ORDER", "LOAD")
    current = visit(code)
    # Mỗi mốc khớp đúng đối tượng của chuỗi này (giao dịch, lượt xe, container, lệnh).
    milestones = [
        ("GATE_TRANSACTION_CREATE", current.transaction_id),
        ("GATE_TRANSACTION_APPROVE", current.transaction_id),
        ("GATE_IN_CONFIRM", current.pk),
        ("WORK_ORDER_COMPLETE", yard_in.pk),
        # Cùng transaction: phản ứng (phát hành) ghi trước nhật ký của lần đổi cờ.
        ("WORK_ORDER_RELEASE", load.pk),
        ("CONTAINER_CUSTOMS_UPDATE", box.pk),
        ("WORK_ORDER_START", load.pk),
        ("WORK_ORDER_COMPLETE", load.pk),
    ]
    entries = list(AuditEntry.objects.order_by("pk"))
    positions = []
    for action, object_id in milestones:
        matches = [
            index
            for index, entry in enumerate(entries)
            if (entry.action, entry.object_id) == (action, object_id)
        ]
        assert len(matches) == 1, (action, object_id, matches)
        positions.append(matches[0])
    assert positions == sorted(positions)
    [release] = [
        entry
        for entry in entries
        if entry.action == "WORK_ORDER_RELEASE" and entry.object_id == load.pk
    ]
    assert release.actor_kind == "SYSTEM"
