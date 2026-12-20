"""Lệnh xếp tàu bị giữ tự phát hành (story 6.5 phần A).

Phủ ma trận I/O: G5 thông quan phát hành lệnh `LOAD` của kế hoạch `APPROVED` và lệnh
không thuộc kế hoạch; kế hoạch `PENDING_APPROVAL` không phát hành nhưng lý do giữ đi
theo dữ kiện; tạo lệnh `YARD_IN` cho container có lệnh `LOAD` chưa phát hành; hoàn thành
`YARD_IN` thì lệnh `LOAD` gắn vào claim nguồn rồi phát hành (hoặc đổi lý do sang
`NOT_CLEARED`); quét định kỳ phát hành và chạy lại không ghi gì; dòng lệnh bận bị bỏ
qua mà thao tác gốc vẫn commit; cabin hoàn thành lệnh `LOAD` (`DEPARTED`/`VESSEL`,
`REMOVE`, cuộn lại khi lỗi); `load_order` ở API chi tiết container; lệnh `LOAD` tự
phát hành sắp cut-off đứng đầu cabin. Lệnh `YARD_OUT` bị giữ dùng cùng cơ chế (retro
Epic 5 F3(a)): còn bị giữ chỉ ghi lý do đổi, quét bắt kịp và phát hành, lệnh không mang
`HELD` không phải ứng viên.

Bãi có 24 block mặc định ghi thẳng bằng ORM; RTG-05 phụ trách F5 (block xuất). Kế
hoạch dựng bằng các hàm lõi của import danh sách xếp (`tests/plans.py`). Giờ máy chủ
đóng băng trong ca ngày. Bất biến claim-lệnh (AD-6) kiểm sau mọi test.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import connections
from django.db import transaction

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.catalog.tests.factories import schedule_with_cutoff
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.tests.import_helpers import commit
from mis.common.tests.import_helpers import run_worker
from mis.common.tests.import_helpers import upload
from mis.common.tests.import_helpers import xlsx_bytes
from mis.containers.models import Container
from mis.containers.rules.eligibility import NOT_CLEARED
from mis.containers.rules.visit import CustomsStatus
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.gate import services as gate_services
from mis.gate.rules.facts import SetCustoms
from mis.identity.tests.factories import UserFactory
from mis.operations import services
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderOrigin
from mis.operations.rules.work_order import Reason
from mis.operations.rules.work_order import ReasonCode
from mis.operations.rules.work_order import TargetSource
from mis.operations.rules.work_order import cascade
from mis.operations.tests.helpers import client_for
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.incidents import NOW
from mis.operations.tests.orders import RELEASED
from mis.operations.tests.orders import S
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.orders import complete
from mis.operations.tests.orders import create
from mis.operations.tests.orders import leaving_of
from mis.operations.tests.orders import move_to
from mis.operations.tests.orders import placed
from mis.operations.tests.orders import refused
from mis.operations.tests.orders import run
from mis.operations.tests.orders import start
from mis.operations.tests.orders import view
from mis.operations.tests.plans import make_plan
from mis.optimization import realtime
from mis.optimization.models import OptimizationJob
from mis.yard import services as yard_services
from mis.yard.models import SlotClaim

if TYPE_CHECKING:
    from mis.catalog.models import Equipment
    from mis.catalog.models import VesselVisit
    from mis.common.actors import Actor

pytestmark = pytest.mark.django_db

REASON = "Đã có tờ khai thông quan"
NOT_IN_YARD = "Container chưa vào bãi."
SWEEP = services.HELD_LOADS_SWEEP
SWEEP_SETTING = "MIS_HELD_RELEASE_SWEEP_SECONDS"


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    yield
    assert_claims_match_orders()


@pytest.fixture
def voyage() -> VesselVisit:
    """Chuyến còn 3 giờ tới cut-off (lệnh xếp của nó đứng hạng cut-off)."""
    return create_vessel_visit(
        "SONGHAU",
        "2611W",
        **schedule_with_cutoff(NOW + timedelta(hours=3)),
    )


@pytest.fixture
def rtg() -> Equipment:
    """RTG-05 phụ trách F5, block nguồn của các lệnh xếp."""
    return create_equipment("RTG-05", blocks=("F5",))


@pytest.fixture
def dispatcher() -> Actor:
    return user_actor(UserFactory.create(role=Role.DISPATCHER_ADMIN))


# ---------------------------------------------------------------------------
# Trợ giúp.
# ---------------------------------------------------------------------------


def in_yard(
    serial: int,
    voyage: VesselVisit,
    *,
    bay: int | None = None,
    **values: Any,
) -> Container:
    """Hàng xuất GP của chuyến, VGM 20.000 kg, đặt ở F5 (mặc định chưa thông quan), bay
    `bay` (mặc định bằng `serial`)."""
    return placed(
        serial,
        f"F5-{bay or serial}-1-1",
        **{"vessel_visit": voyage, "customs_status": "NOT_CLEARED", **values},
    )


def expected(serial: int, voyage: VesselVisit, **values: Any) -> Container:
    """Hàng xuất GP của chuyến chưa vào bãi (lượt `EXPECTED`), VGM 20.000 kg."""
    return create_container(
        container_number(serial),
        **{"vessel_visit": voyage, "vgm_kg": 20_000, **values},
    )


def approved_plan(
    voyage: VesselVisit,
    dispatcher: Actor,
    *boxes: Container,
) -> VesselPlan:
    """Kế hoạch xếp đã duyệt cho `boxes`. Thêm đầu file một container trong bãi đủ điều
    kiện xếp: lần duyệt phát hành được dòng đó nên kế hoạch sang `APPROVED`; các dòng
    của `boxes` bị giữ ở lại `PENDING_APPROVAL`."""
    anchor = in_yard(40, voyage, bay=21, customs_status="CLEARED")
    plan = make_plan(voyage, [], load=[anchor, *boxes])
    services.approve_vessel_plan(dispatcher, plan.code)
    plan.refresh_from_db()
    assert plan.status == "APPROVED"
    return plan


def load_of(box: Container) -> WorkOrder:
    return WorkOrder.objects.get(container=box, kind="LOAD")


def load_of_plan(voyage: VesselVisit, box: Container) -> WorkOrder:
    """Lệnh `LOAD` của một kế hoạch xếp chưa duyệt cho `box`."""
    make_plan(voyage, [], load=[box])
    return load_of(box)


def clear_customs(actor: Actor, box: Container) -> gate_services.ContainerFactsView:
    """G5: Điều độ đặt cờ đã thông quan qua `update_container_facts` thật."""
    return gate_services.update_container_facts(
        actor,
        box.pk,
        SetCustoms(status=CustomsStatus.CLEARED),
        reason=REASON,
    )


def held_codes(order: WorkOrder) -> list[str]:
    assert order.blocked_reason["code"] == "HELD", order.blocked_reason
    return [item["code"] for item in order.blocked_reason["params"]["held_reasons"]]


def entries(action: str, order: WorkOrder) -> list[AuditEntry]:
    return list(
        AuditEntry.objects.filter(action=action, object_id=order.pk).order_by("pk"),
    )


def order_audit(order: WorkOrder) -> list[tuple[str, str]]:
    """(hành động, loại tác nhân) của mọi nhật ký của lệnh, theo thứ tự ghi."""
    return list(
        AuditEntry.objects.filter(object_type="WorkOrder", object_id=order.pk)
        .order_by("pk")
        .values_list("action", "actor_kind"),
    )


def yard_in_done(box: Container) -> WorkOrder:
    """Lệnh hạ bãi (ô đích F5 trống, bay 9) tạo cạnh lệnh `LOAD` chưa phát hành,
    phát hành, bắt đầu, hoàn thành qua lõi cabin thật; trả lệnh hạ bãi."""
    order = services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.GATE,
        S("F5-9-1-1"),
        TargetSource.MANUAL,
    ).order
    order = move_to(SYSTEM, order, RELEASED)
    complete(start(order))
    return WorkOrder.objects.get(pk=order.id)


# ---------------------------------------------------------------------------
# G5 thông quan.
# ---------------------------------------------------------------------------


def test_io_customs_clearance_releases_the_held_load_of_an_approved_plan(
    voyage,
    rtg,
    dispatcher,
):
    box = in_yard(1, voyage)
    approved_plan(voyage, dispatcher, box)
    order = load_of(box)
    assert order.status == "PENDING_APPROVAL"
    assert held_codes(order) == ["NOT_CLEARED"]
    assert leaving_of(box) == order.pk

    clear_customs(dispatcher, box)

    order.refresh_from_db()
    assert order.status == "RELEASED"
    assert order.blocked_reason == {}
    assert order.rtg_id == rtg.pk
    [release] = entries("WORK_ORDER_RELEASE", order)
    assert release.actor_kind == "SYSTEM"
    assert leaving_of(box) == order.pk


def test_customs_clearance_releases_a_held_load_without_a_plan(rtg, dispatcher):
    box = placed(2, "F5-2-1-1", customs_status="NOT_CLEARED")
    created = create(dispatcher, box, None, OrderKind.LOAD).order
    # Lần kiểm phát hành của Điều độ bị giữ vì chưa thông quan.
    assert not services.release_order(dispatcher, created.id, created.version).released
    order = load_of(box)
    assert held_codes(order) == ["NOT_CLEARED"]

    clear_customs(dispatcher, box)

    order.refresh_from_db()
    assert order.status == "RELEASED"
    assert order.rtg_id == rtg.pk
    assert entries("WORK_ORDER_RELEASE", order)[-1].actor_kind == "SYSTEM"


def test_io_a_pending_approval_plan_is_never_released_but_its_reason_follows(
    voyage,
    rtg,
    dispatcher,
):
    """Kế hoạch chưa duyệt: lý do giữ đổi theo dữ kiện (có nhật ký `SYSTEM`), lệnh
    không bao giờ phát hành; hết vướng thì lý do được gỡ nhưng lệnh vẫn chờ duyệt."""
    box = in_yard(3, voyage, vgm_kg=None)
    plan = make_plan(voyage, [], load=[box])
    assert plan.status == "PENDING_APPROVAL"
    order = load_of(box)
    assert held_codes(order) == ["NOT_CLEARED", "VGM_MISSING"]
    version = order.version

    clear_customs(dispatcher, box)

    order.refresh_from_db()
    assert order.status == "PENDING_APPROVAL"
    assert held_codes(order) == ["VGM_MISSING"]
    assert order.version == version + 1
    [block] = entries("WORK_ORDER_BLOCK", order)
    assert block.actor_kind == "SYSTEM"

    Container.objects.filter(pk=box.pk).update(vgm_kg=20_000)
    run(
        lambda: (
            services.lock_container_facts(box.pk),
            services.release_held_loads(box.pk, best_effort=False),
        ),
    )

    order.refresh_from_db()
    assert order.status == "PENDING_APPROVAL"
    assert order.blocked_reason == {}
    assert order.version == version + 2
    assert entries("WORK_ORDER_UNBLOCK", order)[-1].actor_kind == "SYSTEM"
    assert not entries("WORK_ORDER_RELEASE", order)


def test_an_unchanged_reason_writes_nothing(voyage, dispatcher):
    box = in_yard(4, voyage)
    approved_plan(voyage, dispatcher, box)
    order = load_of(box)
    before = (order.version, AuditEntry.objects.count())

    released = run(
        lambda: (
            services.lock_container_facts(box.pk),
            services.release_held_loads(box.pk, best_effort=False),
        )[1],
    )

    assert released == ()
    order.refresh_from_db()
    assert (order.version, AuditEntry.objects.count()) == before


def test_a_load_without_a_held_reason_is_never_auto_released(rtg, dispatcher):
    """Lệnh `LOAD` không thuộc kế hoạch, `PLANNING`, `blocked_reason` rỗng (chờ Điều
    độ phát hành): không phải ứng viên, cả sau G5 lẫn sau quét."""
    box = placed(25, "F5-25-1-1", customs_status="NOT_CLEARED")
    create(dispatcher, box, None, OrderKind.LOAD)
    order = load_of(box)
    assert (order.status, order.blocked_reason) == ("PLANNING", {})
    version = order.version

    clear_customs(dispatcher, box)
    assert services.held_load_container_ids() == []
    assert services.sweep_held_loads() == 0

    order.refresh_from_db()
    assert (order.status, order.blocked_reason) == ("PLANNING", {})
    assert order.version == version
    assert not entries("WORK_ORDER_RELEASE", order)


def test_customs_clearance_on_a_buried_held_load_requests_a_reshuffle(
    voyage,
    rtg,
    dispatcher,
):
    """Hết `HELD` mà container bị đè: lý do sang `BURIED`, yêu cầu chuỗi đảo chuyển
    (job `RESHUFFLE`, `current_job_id`), lệnh chưa phát hành."""
    box = in_yard(26, voyage)
    top = placed(27, "F5-26-1-2")
    approved_plan(voyage, dispatcher, box)
    order = load_of(box)
    assert held_codes(order) == ["NOT_CLEARED"]

    clear_customs(dispatcher, box)

    order.refresh_from_db()
    assert order.status == "PENDING_APPROVAL"
    assert order.blocked_reason["code"] == "BURIED"
    assert order.current_job_id is not None
    job = OptimizationJob.objects.get(pk=order.current_job_id)
    assert (job.kind, job.subject_kind, job.subject_id) == (
        "RESHUFFLE",
        "ORDER",
        order.pk,
    )
    assert [entry["container_number"] for entry in job.payload["request"]["place"]] == [
        top.number,
    ]
    assert entries("WORK_ORDER_BLOCK", order)[-1].actor_kind == "SYSTEM"


def test_manual_release_attaches_an_unattached_load_in_the_yard(voyage, dispatcher):
    """Container vào bãi không qua lệnh hạ bãi (claim chưa mang dấu rời của lệnh
    `LOAD`): Điều độ phát hành thì lệnh gắn vào claim nguồn trước, dù vẫn bị giữ."""
    box = expected(28, voyage)
    make_plan(voyage, [], load=[box])
    load = load_of(box)
    run(
        lambda: yard_services.place(
            SYSTEM,
            container_id=box.pk,
            slot=S("F5-28-1-1"),
            cause=EventCause.SEED,
        ),
    )
    assert leaving_of(box) is None

    outcome = services.release_order(dispatcher, load.pk, load.version)

    assert outcome.released is False
    assert leaving_of(box) == load.pk
    load.refresh_from_db()
    assert held_codes(load) == ["NOT_CLEARED"]


# ---------------------------------------------------------------------------
# Gate-in và vừa vào bãi.
# ---------------------------------------------------------------------------


def test_io_yard_in_is_allowed_beside_an_unreleased_load(voyage, dispatcher):
    """Container có lệnh `LOAD` chờ vào bãi vẫn nhận lệnh `YARD_IN`; lệnh thứ hai (trừ
    lệnh `LOAD` đó) vẫn bị 409 `CONTAINER_HAS_ORDER`."""
    box = expected(5, voyage, customs_status="CLEARED")
    approved_plan(voyage, dispatcher, box)
    load = load_of(box)
    assert held_codes(load) == ["NOT_IN_YARD"]

    yard_in = services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.GATE,
    ).order

    assert (yard_in.kind, yard_in.status.value) == (OrderKind.YARD_IN, "PLANNING")
    error = refused(
        lambda: services.create_order(
            SYSTEM,
            OrderKind.YARD_IN,
            box.pk,
            OrderOrigin.GATE,
        ),
    )
    assert error.code == ErrorCode.CONTAINER_HAS_ORDER
    assert yard_in.code in error.message
    load.refresh_from_db()
    assert load.status == "PENDING_APPROVAL"


def test_discharge_is_allowed_beside_an_unreleased_load(voyage, dispatcher):
    box = expected(29, voyage)
    load = load_of_plan(voyage, box)

    discharge = services.create_order(
        SYSTEM,
        OrderKind.DISCHARGE,
        box.pk,
        OrderOrigin.PLAN,
    ).order

    assert (discharge.kind, discharge.status.value) == (OrderKind.DISCHARGE, "PLANNING")
    load.refresh_from_db()
    assert load.status == "PENDING_APPROVAL"


def test_only_yard_in_skips_the_unreleased_load(voyage, dispatcher):
    box = expected(6, voyage)
    make_plan(voyage, [], load=[box])

    error = refused(
        lambda: services.create_order(
            SYSTEM,
            OrderKind.TRANSFER,
            box.pk,
            OrderOrigin.DISPATCHER,
        ),
    )

    assert error.code == ErrorCode.CONTAINER_HAS_ORDER


def test_yard_in_for_a_container_in_the_yard_still_sees_the_load(voyage, dispatcher):
    box = in_yard(7, voyage)
    make_plan(voyage, [], load=[box])

    error = refused(
        lambda: services.create_order(
            SYSTEM,
            OrderKind.YARD_IN,
            box.pk,
            OrderOrigin.GATE,
        ),
    )

    assert error.code == ErrorCode.CONTAINER_HAS_ORDER
    assert load_of(box).code in error.message


def test_io_yard_in_completion_marks_leaving_and_releases_the_load(
    voyage,
    rtg,
    dispatcher,
):
    box = expected(8, voyage, customs_status="CLEARED")
    approved_plan(voyage, dispatcher, box)
    load = load_of(box)

    yard_in = yard_in_done(box)

    assert yard_in.status == "DONE"
    box.refresh_from_db()
    assert box.stage == "IN_YARD"
    load.refresh_from_db()
    assert leaving_of(box) == load.pk
    assert load.status == "RELEASED"
    assert load.blocked_reason == {}
    assert load.rtg_id == rtg.pk
    assert entries("WORK_ORDER_RELEASE", load)[-1].actor_kind == "SYSTEM"


def test_yard_in_completion_turns_not_in_yard_into_not_cleared(voyage, rtg, dispatcher):
    box = expected(9, voyage)
    approved_plan(voyage, dispatcher, box)
    load = load_of(box)
    version = load.version

    yard_in_done(box)

    load.refresh_from_db()
    assert load.status == "PENDING_APPROVAL"
    assert held_codes(load) == ["NOT_CLEARED"]
    assert leaving_of(box) == load.pk
    assert load.version == version + 1
    assert entries("WORK_ORDER_BLOCK", load)[-1].actor_kind == "SYSTEM"


def test_yard_in_completion_attaches_a_load_blocked_for_another_reason(voyage, rtg):
    """Lệnh `LOAD` chưa phát hành bị chặn `CASCADE` (không phải `HELD`): vừa vào bãi
    thì vẫn gắn vào claim nguồn; lý do giữ nguyên, không phát hành."""
    box = expected(30, voyage, customs_status="CLEARED")
    load = load_of_plan(voyage, box)
    reason = cascade(load.pk + 1000, "L-ROOT").to_json()
    WorkOrder.objects.filter(pk=load.pk).update(blocked_reason=reason)

    yard_in_done(box)

    load.refresh_from_db()
    assert leaving_of(box) == load.pk
    assert load.status == "PENDING_APPROVAL"
    assert load.blocked_reason == reason


def test_yard_in_completion_suspends_a_reservation_above_the_new_load(
    voyage,
    rtg,
    dispatcher,
):
    """Lệnh khác giữ ô tier 2 ngay trên ô đích của lệnh hạ bãi: hạ xong, lệnh `LOAD`
    gắn vào claim nguồn (claim đang rời không đỡ claim phía trên) nên lệnh kia bị tạm
    dừng `HC_2`."""
    box = expected(31, voyage)
    load = load_of_plan(voyage, box)
    yard_in = services.create_order(
        SYSTEM,
        OrderKind.YARD_IN,
        box.pk,
        OrderOrigin.GATE,
        S("F5-9-1-1"),
        TargetSource.MANUAL,
    ).order
    yard_in = move_to(SYSTEM, yard_in, RELEASED)
    other = placed(32, "F5-10-1-1")
    above = move_to(dispatcher, create(dispatcher, other, "F5-9-1-2").order, RELEASED)

    complete(start(yard_in))

    assert leaving_of(box) == load.pk
    suspended = WorkOrder.objects.get(pk=above.id)
    assert suspended.status == "SUSPENDED"
    assert [item["code"] for item in suspended.suspend_reasons] == ["HC_2"]


def test_yard_in_completion_for_a_pending_plan_gates_nothing_out(voyage, rtg):
    """Kế hoạch chưa duyệt: vừa vào bãi thì gắn claim nguồn và gỡ `NOT_IN_YARD` (đủ điều
    kiện xếp), nhưng không phát hành."""
    box = expected(10, voyage, customs_status="CLEARED")
    make_plan(voyage, [], load=[box])
    load = load_of(box)

    yard_in_done(box)

    load.refresh_from_db()
    assert leaving_of(box) == load.pk
    assert load.status == "PENDING_APPROVAL"
    assert load.blocked_reason == {}


# ---------------------------------------------------------------------------
# Quét định kỳ.
# ---------------------------------------------------------------------------


def test_io_the_sweep_releases_a_load_and_a_second_sweep_writes_nothing(
    voyage,
    rtg,
    dispatcher,
):
    box = in_yard(11, voyage)
    approved_plan(voyage, dispatcher, box)
    load = load_of(box)
    # Cờ đổi mà không qua phản ứng (vd. lần phản ứng bị bỏ qua vì dòng bận).
    Container.objects.filter(pk=box.pk).update(customs_status="CLEARED")

    assert services.held_load_container_ids() == [box.pk]
    assert services.sweep_held_loads() == 1

    load.refresh_from_db()
    assert load.status == "RELEASED"
    assert load.rtg_id == rtg.pk
    audit = AuditEntry.objects.count()
    assert services.held_load_container_ids() == []
    assert services.sweep_held_loads() == 0
    assert AuditEntry.objects.count() == audit


def test_the_sweep_updates_a_pending_plan_once_its_container_is_in_the_yard(voyage):
    """Kế hoạch chưa duyệt, `NOT_IN_YARD`, container nay đã nằm trong bãi mà không qua
    lệnh hạ bãi: quét gắn claim nguồn, đổi lý do một lần; lần quét sau không ghi gì."""
    box = expected(12, voyage)
    make_plan(voyage, [], load=[box])
    load = load_of(box)
    run(
        lambda: yard_services.place(
            SYSTEM,
            container_id=box.pk,
            slot=S("F5-12-1-1"),
            cause=EventCause.SEED,
        ),
    )

    assert services.sweep_held_loads() == 0

    load.refresh_from_db()
    assert load.status == "PENDING_APPROVAL"
    assert held_codes(load) == ["NOT_CLEARED"]
    assert leaving_of(box) == load.pk
    audit = AuditEntry.objects.count()
    assert services.held_load_container_ids() == []
    assert services.sweep_held_loads() == 0
    assert AuditEntry.objects.count() == audit


def test_held_loads_that_stay_held_are_swept_without_writes(voyage, dispatcher):
    box = in_yard(13, voyage)
    approved_plan(voyage, dispatcher, box)
    audit = AuditEntry.objects.count()

    assert services.held_load_container_ids() == [box.pk]
    assert services.sweep_held_loads() == 0
    assert services.sweep_held_loads() == 0

    assert AuditEntry.objects.count() == audit


def test_worker_realtime_runs_the_sweep_when_due(voyage, rtg, dispatcher, settings):
    box = in_yard(14, voyage)
    approved_plan(voyage, dispatcher, box)
    Container.objects.filter(pk=box.pk).update(customs_status="CLEARED")
    loop = realtime.Loop("worker-realtime", "worker-realtime@test:1:abc")

    first = loop.cycle()

    assert first.step_errors == 0
    assert first.swept == {SWEEP: 1}
    assert load_of(box).status == "RELEASED"
    # Chưa tới hạn: vòng sau không quét.
    assert loop.cycle().swept == {}
    loop.next_sweep[SWEEP] -= settings.MIS_HELD_RELEASE_SWEEP_SECONDS
    assert loop.cycle().swept == {SWEEP: 0}


def test_operations_registers_the_held_loads_sweep():
    assert SWEEP in realtime.registered_sweeps()
    # Đăng ký lại đúng hàm và setting cũ (Django có thể gọi `ready()` hai lần) thì bỏ
    # qua.
    realtime.register_sweep(SWEEP, services.sweep_held_loads, SWEEP_SETTING)
    with pytest.raises(ValueError, match=SWEEP):
        realtime.register_sweep(SWEEP, lambda: 0, SWEEP_SETTING)


def test_one_failing_container_does_not_stop_the_sweep(
    voyage,
    rtg,
    dispatcher,
    monkeypatch,
    caplog,
):
    first = in_yard(33, voyage)
    second = in_yard(34, voyage)
    approved_plan(voyage, dispatcher, first, second)
    Container.objects.filter(pk__in=[first.pk, second.pk]).update(
        customs_status="CLEARED",
    )
    assert services.held_load_container_ids() == [first.pk, second.pk]
    real = services.release_held_loads_of

    def failing_first(container_id: int) -> tuple[int, ...]:
        if container_id == first.pk:
            msg = "lỗi giả lập"
            raise RuntimeError(msg)
        return real(container_id)

    monkeypatch.setattr(services, "release_held_loads_of", failing_first)

    with caplog.at_level(logging.ERROR, logger="mis.operations.services"):
        assert services.sweep_held_loads() == 1

    assert load_of(first).status == "PENDING_APPROVAL"
    assert load_of(second).status == "RELEASED"
    assert f"lượt {first.pk} lỗi" in caplog.text


def test_the_sweep_takes_at_most_a_batch_of_containers(
    voyage,
    rtg,
    dispatcher,
    settings,
):
    first = in_yard(35, voyage)
    second = in_yard(36, voyage)
    approved_plan(voyage, dispatcher, first, second)
    Container.objects.filter(pk__in=[first.pk, second.pk]).update(
        customs_status="CLEARED",
    )
    settings.MIS_HELD_RELEASE_SWEEP_BATCH = 1

    assert services.sweep_held_loads() == 1
    assert load_of(first).status == "RELEASED"
    assert load_of(second).status == "PENDING_APPROVAL"
    assert services.sweep_held_loads() == 1
    assert load_of(second).status == "RELEASED"


# ---------------------------------------------------------------------------
# Lệnh YARD_OUT bị giữ (retro Epic 5 F3(a)): cùng cơ chế với lệnh LOAD.
# ---------------------------------------------------------------------------


def yard_out_of(box: Container) -> WorkOrder:
    return WorkOrder.objects.get(container=box, kind="YARD_OUT")


def held_yard_out(
    dispatcher: Actor,
    serial: int,
    bay: int,
) -> tuple[Container, WorkOrder]:
    """Lệnh `YARD_OUT` của Điều độ cho container chưa thông quan ở F5, bay `bay`, kèm
    cảnh báo sai seal đang mở; lần kiểm phát hành của Điều độ bị giữ (`HELD`: hải quan,
    cảnh báo)."""
    box = placed(serial, f"F5-{bay}-1-1", customs_status="NOT_CLEARED")
    box.alerts.create(kind="SEAL_MISMATCH", detail="Lệch seal.", data={})
    created = create(dispatcher, box, None, OrderKind.YARD_OUT).order
    assert not services.release_order(dispatcher, created.id, created.version).released
    order = yard_out_of(box)
    assert order.status == "PLANNING"
    assert held_codes(order) == ["NOT_CLEARED", "OPEN_ALERT"]
    return box, order


def test_io_a_held_yard_out_that_stays_held_only_records_a_changed_reason(
    rtg,
    dispatcher,
):
    """STILL_HELD: thông quan nhưng còn cảnh báo mở: không phát hành, lý do giữ ghi lại
    một lần (nhật ký `SYSTEM`); quét lặp không ghi gì."""
    box, order = held_yard_out(dispatcher, 41, 31)
    version = order.version

    clear_customs(dispatcher, box)

    order.refresh_from_db()
    assert order.status == "PLANNING"
    assert held_codes(order) == ["OPEN_ALERT"]
    assert order.version == version + 1
    assert entries("WORK_ORDER_BLOCK", order)[-1].actor_kind == "SYSTEM"
    assert not entries("WORK_ORDER_RELEASE", order)
    audit = AuditEntry.objects.count()
    assert services.held_load_container_ids() == [box.pk]
    assert services.sweep_held_loads() == 0
    assert services.sweep_held_loads() == 0
    order.refresh_from_db()
    assert order.version == version + 1
    assert AuditEntry.objects.count() == audit


def test_io_the_sweep_catches_up_on_a_held_yard_out(rtg, dispatcher):
    """SWEEP_CATCHES_UP: container đã đủ điều kiện giao mà không qua phản ứng (vd. lần
    đổi dữ kiện bỏ qua vì dòng lệnh bận): quét phát hành lệnh `YARD_OUT`; lần quét sau
    không ghi gì."""
    box, order = held_yard_out(dispatcher, 42, 32)
    Container.objects.filter(pk=box.pk).update(customs_status="CLEARED")
    box.alerts.all().delete()

    assert services.held_load_container_ids() == [box.pk]
    assert services.sweep_held_loads() == 1

    order.refresh_from_db()
    assert order.status == "RELEASED"
    assert order.blocked_reason == {}
    assert order.rtg_id == rtg.pk
    [release] = entries("WORK_ORDER_RELEASE", order)
    assert release.actor_kind == "SYSTEM"
    assert leaving_of(box) == order.pk
    audit = AuditEntry.objects.count()
    assert services.held_load_container_ids() == []
    assert services.sweep_held_loads() == 0
    assert AuditEntry.objects.count() == audit


def test_customs_clearance_on_a_buried_held_yard_out_requests_a_reshuffle(
    rtg,
    dispatcher,
):
    """Hết `HELD` mà container bị đè thật: lý do sang `BURIED` (nhật ký `SYSTEM`), yêu
    cầu chuỗi đảo chuyển, lệnh chưa phát hành."""
    box = placed(44, "F5-6-1-1", customs_status="NOT_CLEARED")
    top = placed(45, "F5-6-1-2")
    created = create(dispatcher, box, None, OrderKind.YARD_OUT).order
    assert not services.release_order(dispatcher, created.id, created.version).released
    order = yard_out_of(box)
    assert held_codes(order) == ["NOT_CLEARED"]
    assert order.current_job_id is None

    clear_customs(dispatcher, box)

    order.refresh_from_db()
    assert order.status == "PLANNING"
    assert order.blocked_reason["code"] == "BURIED"
    assert order.current_job_id is not None
    job = OptimizationJob.objects.get(pk=order.current_job_id)
    assert (job.kind, job.subject_kind, job.subject_id) == (
        "RESHUFFLE",
        "ORDER",
        order.pk,
    )
    assert [entry["container_number"] for entry in job.payload["request"]["place"]] == [
        top.number,
    ]
    assert entries("WORK_ORDER_BLOCK", order)[-1].actor_kind == "SYSTEM"


@pytest.mark.parametrize("buried", [False, True], ids=["empty", "buried"])
def test_io_a_yard_out_without_a_held_reason_is_never_auto_released(
    rtg,
    dispatcher,
    buried,
):
    """NON_HELD_YARD_OUT: lệnh `YARD_OUT` `PLANNING` lý do rỗng (chờ Điều độ phát hành)
    hay `BURIED` không phải ứng viên: thông quan rồi quét vẫn không phát hành, không
    ghi gì, không vào danh sách quét."""
    box = placed(43, "F5-5-1-1", customs_status="NOT_CLEARED")
    create(dispatcher, box, None, OrderKind.YARD_OUT)
    order = yard_out_of(box)
    assert (order.status, order.blocked_reason) == ("PLANNING", {})
    if buried:
        reason = Reason(
            code=ReasonCode.BURIED,
            params={"above": ["F5-5-1-2"]},
            root=order.pk,
        ).to_json()
        WorkOrder.objects.filter(pk=order.pk).update(blocked_reason=reason)
        order.refresh_from_db()
    blocked = order.blocked_reason
    version = order.version
    audit = list(
        AuditEntry.objects.filter(object_type="WorkOrder", object_id=order.pk),
    )

    clear_customs(dispatcher, box)
    assert services.held_load_container_ids() == []
    assert services.sweep_held_loads() == 0

    order.refresh_from_db()
    assert (order.status, order.blocked_reason) == ("PLANNING", blocked)
    assert order.version == version
    assert (
        list(AuditEntry.objects.filter(object_type="WorkOrder", object_id=order.pk))
        == audit
    )


# ---------------------------------------------------------------------------
# Dòng lệnh bận.
# ---------------------------------------------------------------------------


def _hold_row(order_id: int, locked: threading.Event, done: threading.Event) -> None:
    """Từ một kết nối khác: khóa `FOR UPDATE` dòng lệnh tới khi `done`."""
    try:
        with transaction.atomic():
            list(WorkOrder.objects.select_for_update().filter(pk=order_id))
            locked.set()
            done.wait(timeout=30)
    finally:
        connections.close_all()


@pytest.mark.django_db(transaction=True)
def test_io_a_busy_load_is_skipped_and_the_customs_update_still_commits(
    voyage,
    rtg,
    dispatcher,
):
    box = in_yard(15, voyage)
    approved_plan(voyage, dispatcher, box)
    load = load_of(box)
    locked, done = threading.Event(), threading.Event()
    holder = threading.Thread(target=_hold_row, args=(load.pk, locked, done))
    holder.start()
    try:
        assert locked.wait(timeout=30)
        facts = clear_customs(dispatcher, box)
    finally:
        done.set()
        holder.join(timeout=30)
    assert not holder.is_alive(), "Luồng bị treo."

    assert facts.customs_status == CustomsStatus.CLEARED
    box.refresh_from_db()
    assert box.customs_status == "CLEARED"
    load.refresh_from_db()
    assert load.status == "PENDING_APPROVAL"
    # Lưới an toàn: lần quét sau phát hành.
    assert services.sweep_held_loads() == 1
    load.refresh_from_db()
    assert load.status == "RELEASED"


# ---------------------------------------------------------------------------
# Cabin hoàn thành lệnh xếp.
# ---------------------------------------------------------------------------


def released_load(voyage: VesselVisit, dispatcher: Actor, serial: int) -> WorkOrder:
    box = in_yard(serial, voyage)
    approved_plan(voyage, dispatcher, box)
    clear_customs(dispatcher, box)
    order = load_of(box)
    assert order.status == "RELEASED"
    return order


def test_io_completing_a_load_departs_the_container_by_vessel(voyage, rtg, dispatcher):
    order = released_load(voyage, dispatcher, 16)
    source = yard_services.occupied_slots([order.container_id])[order.container_id]

    done = complete(start(view(order.pk)))

    assert done.status.value == "DONE"
    container = Container.objects.get(pk=order.container_id)
    assert (container.stage, container.exit_via) == ("DEPARTED", "VESSEL")
    assert not SlotClaim.objects.filter(container_id=container.pk).exists()
    event = OperationEvent.objects.filter(container_id=container.pk).latest("pk")
    assert (event.kind, event.cause, event.exit_via) == ("REMOVE", "ORDER", "VESSEL")
    assert (event.order_id, event.order_kind, event.equipment_id) == (
        order.pk,
        "LOAD",
        rtg.pk,
    )
    slot = (event.src_block_code, event.src_bay, event.src_row, event.src_tier)
    assert "-".join(map(str, slot)) == str(source)
    assert entries("WORK_ORDER_COMPLETE", order)


def test_io_a_failure_after_removing_rolls_the_load_back(
    voyage,
    rtg,
    dispatcher,
    monkeypatch,
):
    order = start(view(released_load(voyage, dispatcher, 17).pk))
    before = (
        list(WorkOrder.objects.order_by("pk").values()),
        list(SlotClaim.objects.order_by("pk").values()),
        OperationEvent.objects.count(),
        AuditEntry.objects.count(),
    )
    real = yard_services.remove

    def remove_then_fail(*args, **kwargs):
        real(*args, **kwargs)
        msg = "Lỗi giả lập sau yard.remove"
        raise RuntimeError(msg)

    monkeypatch.setattr(yard_services, "remove", remove_then_fail)

    with pytest.raises(RuntimeError, match=r"Lỗi giả lập sau yard.remove"):
        complete(order)

    after = (
        list(WorkOrder.objects.order_by("pk").values()),
        list(SlotClaim.objects.order_by("pk").values()),
        OperationEvent.objects.count(),
        AuditEntry.objects.count(),
    )
    assert after == before
    assert Container.objects.get(pk=order.container_id).stage == "IN_YARD"
    assert WorkOrder.objects.get(pk=order.id).status == "IN_PROGRESS"


def test_an_auto_released_load_near_cutoff_heads_the_cabin(voyage, rtg, dispatcher):
    """Lệnh `LOAD` tự phát hành của chuyến còn 3 giờ tới cut-off đứng trước một lệnh
    dời container phát hành trước nó ở cabin của RTG-05."""
    other = placed(18, "F5-18-1-1", direction="EXPORT")
    transfer = move_to(
        dispatcher,
        create(dispatcher, other, "F5-19-1-1").order,
        RELEASED,
    )
    order = released_load(voyage, dispatcher, 20)
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtg, user, NOW.date())

    cabin = services.list_cabin_orders(user_actor(user))

    shown = [cabin.current, *cabin.next]
    codes = [item.code for item in shown if item is not None]
    assert codes.index(order.code) < codes.index(transfer.code)


def test_a_held_load_never_reaches_the_cabin(voyage, rtg, dispatcher):
    box = in_yard(37, voyage)
    approved_plan(voyage, dispatcher, box)
    held = load_of(box)
    assert held.status == "PENDING_APPROVAL"
    user = UserFactory.create(role=Role.RTG_OPERATOR)
    make_assignment(rtg, user, NOW.date())

    cabin = services.list_cabin_orders(user_actor(user))

    shown = [cabin.current, *cabin.next]
    codes = [item.code for item in shown if item is not None]
    # Dòng neo của kế hoạch (đã phát hành) có mặt; lệnh bị giữ thì không.
    assert codes
    assert held.code not in codes


def test_io_a_g6_customs_import_releases_a_held_load(voyage, rtg, dispatcher):
    box = in_yard(38, voyage)
    approved_plan(voyage, dispatcher, box)
    order = load_of(box)
    assert held_codes(order) == ["NOT_CLEARED"]
    client = client_for(Role.GATE)

    response = upload(
        client,
        "CUSTOMS_STATUS",
        "co-hai-quan.xlsx",
        xlsx_bytes([["Số container", "Cờ hải quan"], [box.number, "Đủ"]]),
    )
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert run_worker() == 1
    assert commit(client, response.json()["id"]).status_code == HTTPStatus.ACCEPTED
    assert run_worker() == 1

    order.refresh_from_db()
    assert order.status == "RELEASED"
    assert order.rtg_id == rtg.pk
    assert entries("WORK_ORDER_RELEASE", order)[-1].actor_kind == "SYSTEM"


# ---------------------------------------------------------------------------
# D7: lệnh xếp trong chi tiết container.
# ---------------------------------------------------------------------------


def lookup(box: Container) -> dict[str, Any]:
    response = client_for(Role.DISPATCHER_ADMIN).get(f"/api/containers/{box.number}")
    assert response.status_code == HTTPStatus.OK, response.content
    return response.json()


def test_container_detail_shows_the_held_load_order(voyage, dispatcher):
    box = expected(21, voyage, customs_status="NOT_CLEARED")
    approved_plan(voyage, dispatcher, box)
    load = load_of(box)

    [visit] = lookup(box)["visits"]

    assert visit["load_order"] == {
        "code": load.code,
        "status": "PENDING_APPROVAL",
        "status_label": "Chờ duyệt",
        "held": True,
        "reasons": [NOT_IN_YARD],
    }


def test_container_detail_shows_the_customs_reason_once_in_the_yard(
    voyage,
    dispatcher,
):
    box = in_yard(22, voyage)
    approved_plan(voyage, dispatcher, box)

    [visit] = lookup(box)["visits"]

    assert visit["load_order"]["held"] is True
    assert visit["load_order"]["reasons"] == [NOT_CLEARED]


def test_container_detail_without_a_load_order_is_null(voyage, rtg, dispatcher):
    box = in_yard(23, voyage)
    order = released_load(voyage, dispatcher, 24)

    [plain] = lookup(box)["visits"]
    assert plain["load_order"] is None
    [released] = lookup(Container.objects.get(pk=order.container_id))["visits"]
    assert released["load_order"]["status"] == "RELEASED"
    assert released["load_order"]["held"] is False
    assert released["load_order"]["reasons"] == []
