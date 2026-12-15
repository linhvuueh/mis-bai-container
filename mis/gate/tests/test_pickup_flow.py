"""Luồng lấy hàng xuyên story khi container bị đè (retro Epic 5, F5).

Các test khác dừng ở từng đoạn (`test_gate_in_pickup.py` dừng sau gate-in,
`test_gate_out.py` bắt đầu từ container đã `ON_TRUCK`), nên lỗi ở chỗ nối giữa các story
không test nào thấy. Ở đây đi hết một luồng bằng code thật: xác nhận gate-in G2 qua
HTTP (story 5.6/5.7) → lệnh `YARD_OUT` chờ chuỗi đảo chuyển → một vòng
`worker-realtime` thật áp dụng job `RESHUFFLE` bằng luật dự phòng (Epic 6) → Lái RTG
bắt đầu/hoàn thành từng lệnh đảo rồi lệnh lấy ra (`start_order`/`complete_order` thật)
→ gate-out G4 qua HTTP (story 5.8). Mỗi chuyển trạng thái được khẳng định ngay sau bước
gây ra nó; không bước nào ghi thẳng trạng thái trung gian.

Các test sau dựng nhánh F3(a): container bị giữ hải quan trong lúc lệnh lấy ra chờ chuỗi
đảo, nên lệnh lấy ra bị giữ (`HELD`) khi áp dụng chuỗi, rồi được thông quan lại (đổi cờ
qua API dữ kiện thật): lệnh lấy ra tự phát hành ngay trong lần đổi dữ kiện
(`on_facts_changed` → `release_held_loads`, cùng cơ chế với lệnh `LOAD` bị giữ), dù
chuỗi đảo đã xong hay còn bước chưa làm.

Bãi, làn, cách đăng ký và duyệt như `test_gate_in_pickup.py` (24 block, RTG-01 phụ trách
mọi block, 8 làn). Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.gate.tests.test_container_facts import REASON
from mis.gate.tests.test_container_facts import customs
from mis.gate.tests.test_container_facts import gate
from mis.gate.tests.test_gate_in import _settings
from mis.gate.tests.test_gate_in import _yard
from mis.gate.tests.test_gate_in import apply_now
from mis.gate.tests.test_gate_in import cycle
from mis.gate.tests.test_gate_in import gate_at
from mis.gate.tests.test_gate_in import ok
from mis.gate.tests.test_gate_in import photo
from mis.gate.tests.test_gate_in import visit
from mis.gate.tests.test_gate_in_pickup import assert_gated_in
from mis.gate.tests.test_gate_in_pickup import confirmed_pickup
from mis.gate.tests.test_gate_in_pickup import pickup_code
from mis.gate.tests.test_gate_out import gate_out
from mis.gate.tests.test_gate_out import out_body
from mis.operations import services as operations_services
from mis.operations.rules.work_order import CabinGuard
from mis.operations.rules.work_order import OrderStatus
from mis.operations.rules.work_order import ReasonCode
from mis.operations.tests.orders import HELD_REASON
from mis.operations.tests.orders import _operator_on
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import start
from mis.operations.tests.orders import suspend
from mis.operations.tests.orders import unsuspend
from mis.operations.tests.orders import view
from mis.operations.tests.test_reshuffle_chain import chain
from mis.operations.tests.test_reshuffle_chain import source_of
from mis.optimization.models import OptimizationJob

if TYPE_CHECKING:
    from mis.containers.models import Container
    from mis.operations.models import WorkOrder
    from mis.operations.services import WorkOrderView

pytestmark = pytest.mark.django_db

SLOT = "F7-10-1-1"
ABOVE = "F7-10-1-2"
RELEASED = OrderStatus.RELEASED
IN_PROGRESS = OrderStatus.IN_PROGRESS
DONE = OrderStatus.DONE


@pytest.fixture(autouse=True)
def _gate_yard(settings):
    _settings(settings)
    _yard()
    yield
    assert_claims_match_orders()


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def buried_pickup_gated_in() -> tuple[str, Container, Container, WorkOrder]:
    """G2: lượt lấy hàng đã duyệt, container `CLEARED` ở `SLOT` bị một container khác
    đè ở `ABOVE`; GATE xác nhận gate-in qua HTTP. Khẳng định ngay: lượt `GATED_IN`,
    lệnh `YARD_OUT` `PLANNING` lý do `BURIED`, có job `RESHUFFLE` của lệnh. Trả (mã
    lượt, container cần lấy, container đè, lệnh lấy ra)."""
    code, box = pickup_code(slot=SLOT, customs_status="CLEARED")
    above = placed(2, ABOVE, direction="IMPORT")

    _, payload = confirmed_pickup(code)

    order = assert_gated_in(code, box)
    assert payload["stage"] == "PLACED"
    assert payload["order_code"] == order.code
    assert order.status == "PLANNING"
    assert order.blocked_reason["code"] == "BURIED"
    assert order.current_job_id is not None
    job = OptimizationJob.objects.get(pk=order.current_job_id)
    assert (job.kind, job.subject_kind, job.subject_id) == (
        "RESHUFFLE",
        "ORDER",
        order.pk,
    )
    assert source_of(box) == SLOT
    assert source_of(above) == ABOVE
    return code, box, above, order


def apply_reshuffle_job(code: str, order: WorkOrder) -> None:
    """Job `RESHUFFLE` của lệnh lấy ra quá hạn, một vòng `worker-realtime` thật áp dụng
    phương án dự phòng (`apply_now`)."""
    job_id = order.current_job_id
    result = apply_now(code)
    assert job_id in result.applied
    job = OptimizationJob.objects.get(pk=job_id)
    assert job.applied_at is not None
    assert job.apply_result is not None
    assert job.apply_result["outcome"] == "CHAIN_CREATED", job.apply_result


def refused_as_waiting(order_id: int) -> DomainError:
    """Lái RTG có phân công ca hiện tại trên RTG của lệnh (`_operator_on`) bấm Bắt đầu
    (`start_order` thật) khi chuỗi đảo chưa xong: bị từ chối `ORDER_WAITING`, lệnh
    không đổi. Phân công tạm (nếu vừa tạo) bị xóa sau đó."""
    order = view(order_id)
    assert order.rtg_id is not None
    operator, temporary = _operator_on(order.rtg_id)
    try:
        with pytest.raises(DomainError) as caught:
            operations_services.start_order(
                operator,
                order.id,
                CabinGuard(target_version=order.target_version, rtg_id=order.rtg_id),
            )
    finally:
        if temporary is not None:
            temporary.delete()
    assert caught.value.code == ErrorCode.ORDER_WAITING
    after = view(order_id)
    assert (after.status, after.version) == (order.status, order.version)
    return caught.value


def run_chain(order: WorkOrder, above: Container) -> None:
    """Kịch bản có đúng một container đè, nên chuỗi đảo có đúng một lệnh `RESHUFFLE`,
    dời container `above`. Lái RTG bắt đầu rồi hoàn thành lệnh đó (đọc lại lệnh trước
    mỗi bước cabin), khẳng định sau từng bước. Không khẳng định ô đích cụ thể (đọc lúc
    chạy)."""
    [step] = chain(view(order.pk))
    assert step.container_id == above.pk
    current = view(step.id)
    assert current.status is RELEASED, current.code
    started = start(current)
    assert started.status is IN_PROGRESS, started.code
    done = complete(view(step.id))
    assert done.status is DONE, done.code
    event = OperationEvent.objects.filter(container_id=above.pk).latest("pk")
    assert (event.kind, event.cause, event.order_kind, event.order_id) == (
        "MOVE",
        "ORDER",
        "RESHUFFLE",
        step.id,
    )
    assert source_of(above) != ABOVE
    assert_claims_match_orders()


def finish_yard_out(order: WorkOrder, box: Container) -> None:
    """Lái RTG bắt đầu rồi hoàn thành lệnh lấy ra (đọc lại lệnh trước mỗi bước):
    container lên xe (`ON_TRUCK`)."""
    started = start(view(order.pk))
    assert started.status is IN_PROGRESS
    box.refresh_from_db()
    assert box.stage == "IN_YARD"
    done = complete(view(order.pk))
    assert done.status is DONE
    box.refresh_from_db()
    assert box.stage == "ON_TRUCK"
    assert_claims_match_orders()


def gate_out_departs(code: str, box: Container, order: WorkOrder) -> None:
    """G4: GATE ở làn OUT-1 xác nhận gate-out qua HTTP. Khẳng định ngay: lượt
    `GATED_OUT`, container `DEPARTED` qua cổng, sự kiện `GATE_OUT` gắn lệnh lấy ra."""
    assert visit(code).status == "GATED_IN"
    client = gate_at("OUT-1")
    photo_id = photo(client, code)

    payload = ok(gate_out(client, code, out_body([photo_id], box)))

    assert payload["status"] == "GATED_OUT"
    assert payload["lane_out"] == "OUT-1"
    current = visit(code)
    assert current.status == "GATED_OUT"
    assert current.gated_out_at is not None
    box.refresh_from_db()
    assert (box.stage, box.exit_via) == ("DEPARTED", "GATE")
    [event] = OperationEvent.objects.filter(kind="GATE_OUT")
    assert (event.container_id, event.cause, event.order_id, event.order_kind) == (
        box.pk,
        "ORDER",
        order.pk,
        "YARD_OUT",
    )


def set_customs(box: Container, status: str) -> None:
    """GATE đổi cờ hải quan qua API dữ kiện thật (`update_container_facts`)."""
    client, _ = gate()
    response = customs(client, box.pk, {"status": status, "reason": REASON})
    assert response.status_code == HTTPStatus.OK, response.json()
    assert response.json()["customs_status"] == status


def held_after_chain() -> tuple[str, Container, WorkOrder]:
    """Nhánh F3(a) tới hết chuỗi đảo: G2 → GATE đổi hải quan `NOT_CLEARED` (lệnh lấy
    ra vẫn `PLANNING`/`BURIED`) → vòng `worker-realtime` áp dụng job (chuỗi đảo phát
    hành, lệnh lấy ra bị giữ `PLANNING`/`HELD`) → làm xong chuỗi đảo (lệnh lấy ra vẫn
    `PLANNING`/`HELD`, container vẫn ở `SLOT`). Trả (mã lượt, container, lệnh)."""
    code, box, above, order = buried_pickup_gated_in()

    # Hải quan giữ container trong lúc chờ: lệnh lấy ra chưa đổi.
    set_customs(box, "NOT_CLEARED")
    order.refresh_from_db()
    assert order.status == "PLANNING"
    assert order.blocked_reason.get("code") == "BURIED", order.blocked_reason

    # Áp dụng job: chuỗi đảo vẫn phát hành, lệnh lấy ra bị giữ.
    apply_reshuffle_job(code, order)
    order.refresh_from_db()
    assert order.status == "PLANNING"
    assert order.blocked_reason.get("code") == "HELD", order.blocked_reason
    [step] = chain(view(order.pk))
    assert step.status is RELEASED

    # Làm xong chuỗi đảo: lệnh lấy ra vẫn bị giữ.
    run_chain(order, above)
    order.refresh_from_db()
    assert order.status == "PLANNING"
    assert order.blocked_reason.get("code") == "HELD", order.blocked_reason
    assert source_of(box) == SLOT
    return code, box, order


# ---------------------------------------------------------------------------
# Luồng.
# ---------------------------------------------------------------------------


def test_flow_buried_pickup_reshuffles_then_gates_out():
    # G2: vào cổng, lệnh lấy ra chờ chuỗi đảo chuyển.
    code, box, above, order = buried_pickup_gated_in()

    # Vòng worker-realtime áp dụng job RESHUFFLE: chuỗi đảo phát hành, lệnh lấy ra
    # phát hành nhưng còn chờ chuỗi.
    apply_reshuffle_job(code, order)
    order.refresh_from_db()
    assert order.status == "RELEASED"
    assert order.blocked_reason == {}
    [step] = chain(view(order.pk))
    assert step.container_id == above.pk
    assert step.status is RELEASED
    assert source_of(above) == ABOVE
    assert_claims_match_orders()

    # Lái RTG bấm Bắt đầu lệnh lấy ra trước khi chuỗi xong: dịch vụ `start_order` từ
    # chối với ORDER_WAITING.
    error = refused_as_waiting(order.pk)
    assert step.code in error.message

    # Lệnh đảo: container đè rời ô phía trên, container cần lấy vẫn ở ô cũ.
    run_chain(order, above)
    assert view(order.pk).status is RELEASED
    assert source_of(box) == SLOT

    # Lệnh lấy ra: container lên xe.
    finish_yard_out(order, box)
    assert visit(code).status == "GATED_IN"

    # G4: xe ra cổng.
    gate_out_departs(code, box, order)


def test_flow_customs_hold_during_reshuffle_wait_keeps_yard_out_held():
    held_after_chain()


def assert_released_by_system(order: WorkOrder) -> None:
    """Lệnh lấy ra đã tự phát hành: `RELEASED`, lý do rỗng, đúng một nhật ký
    `WORK_ORDER_RELEASE` của lệnh, tác nhân SYSTEM."""
    order.refresh_from_db()
    assert order.status == "RELEASED", order.blocked_reason
    assert order.blocked_reason == {}
    [release] = AuditEntry.objects.filter(
        action="WORK_ORDER_RELEASE",
        object_type="WorkOrder",
        object_id=order.pk,
    )
    assert release.actor_kind == "SYSTEM"


def held_with_chain_pending() -> tuple[
    str,
    Container,
    Container,
    WorkOrder,
    WorkOrderView,
]:
    """G2 → GATE đổi hải quan `NOT_CLEARED` → áp dụng job: lệnh lấy ra
    `PLANNING`/`HELD`, bước đảo duy nhất `RELEASED` chưa làm. Trả (mã lượt, container,
    container đè, lệnh lấy ra, bước đảo)."""
    code, box, above, order = buried_pickup_gated_in()
    set_customs(box, "NOT_CLEARED")
    apply_reshuffle_job(code, order)
    order.refresh_from_db()
    assert order.status == "PLANNING"
    assert order.blocked_reason.get("code") == "HELD", order.blocked_reason
    [step] = chain(view(order.pk))
    assert step.status is RELEASED
    return code, box, above, order, step


def test_flow_customs_hold_during_reshuffle_wait_then_cleared():
    # Bước dựng (G2 → giữ hải quan → áp dụng job → xong chuỗi đảo) được kiểm ở test
    # `..._keeps_yard_out_held`.
    code, box, order = held_after_chain()

    # Thông quan lại: lệnh lấy ra tự phát hành ngay trong lần đổi dữ kiện.
    set_customs(box, "CLEARED")
    assert_released_by_system(order)

    # Một vòng worker-realtime sau đó không ghi lại lệnh, không phát hành lần nữa.
    version = order.version
    result = cycle()
    assert result.step_errors == 0
    assert_released_by_system(order)
    assert order.version == version

    # Lệnh lấy ra làm xong được, xe ra cổng.
    finish_yard_out(order, box)
    gate_out_departs(code, box, order)


def test_flow_customs_cleared_again_before_the_reshuffle_chain_runs():
    """CLEARED_CHAIN_PENDING: thông quan lại khi chuỗi đảo còn bước chưa làm. Lệnh lấy
    ra phát hành (container đang được chuỗi cùng gốc lấy đi không tính là đè), nhưng
    bắt đầu trước khi chuỗi xong bị `ORDER_WAITING`; không job `RESHUFFLE` mới."""
    code, box, above, order, step = held_with_chain_pending()
    jobs = OptimizationJob.objects.filter(kind="RESHUFFLE").count()

    set_customs(box, "CLEARED")

    assert_released_by_system(order)
    assert OptimizationJob.objects.filter(kind="RESHUFFLE").count() == jobs
    assert cycle().step_errors == 0
    assert_released_by_system(order)
    assert OptimizationJob.objects.filter(kind="RESHUFFLE").count() == jobs
    assert source_of(above) == ABOVE
    assert_claims_match_orders()
    error = refused_as_waiting(order.pk)
    assert step.code in error.message

    run_chain(order, above)
    assert view(order.pk).status is RELEASED
    finish_yard_out(order, box)
    gate_out_departs(code, box, order)


def test_flow_customs_cleared_while_the_chain_step_is_suspended():
    """Bước đảo bị tạm dừng trong lúc lệnh lấy ra `HELD`: thông quan lại chưa phát hành
    được (bước trên còn tạm dừng), lệnh giữ nguyên `HELD` và quét lặp không ghi gì; gỡ
    tạm dừng bước đảo thì lần quét sau phát hành, xe đi hết luồng."""
    code, box, above, order, step = held_with_chain_pending()
    assert suspend([step.id], HELD_REASON) == (step.id,)
    version = order.version

    set_customs(box, "CLEARED")

    audit = AuditEntry.objects.count()
    for _ in range(2):
        assert operations_services.sweep_held_loads() == 0
    order.refresh_from_db()
    assert order.status == "PLANNING"
    assert order.blocked_reason.get("code") == "HELD", order.blocked_reason
    assert order.version == version
    assert AuditEntry.objects.count() == audit

    # Gỡ tạm dừng không tự phát hành lệnh lấy ra; lần quét sau làm.
    unsuspend(step.id, ReasonCode.HELD, step.id)
    assert view(step.id).status is RELEASED
    order.refresh_from_db()
    assert order.status == "PLANNING"
    assert operations_services.sweep_held_loads() == 1
    assert_released_by_system(order)

    run_chain(order, above)
    finish_yard_out(order, box)
    gate_out_departs(code, box, order)
