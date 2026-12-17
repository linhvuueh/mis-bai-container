"""Luồng của `operations` cho lệnh nạp lịch sử giả lập (story 8.7 phần B;
`common/history.py`, `MIS_HISTORY_FLOWS`).

- Đầu lần nạp (`begin`): hai đội Lái RTG giả lập (ca ngày, ca đêm), mỗi đội một người
  cho mỗi RTG nhận lệnh được (RTG có block phụ trách, không bảo trì), tạo qua
  `identity.services.create_simulated_account` (tên `gialap-rtg-NN`, mật khẩu không
  dùng được); danh sách in ra cuối lệnh.
- Mỗi bước giờ (`step`):
  - ca hiện tại và ca kế tiếp đã có phân công đủ RTG (`assign_shift`, Điều độ `misu`);
  - luôn có một chuyến giả lập còn xa cut-off (`create_vessel_visit`, cut-off sau giờ
    mô phỏng): ETB 14:00 giờ Việt Nam, chuyến sau cách chuyến trước `VOYAGE_INTERVAL`;
  - chuyến tới ETB thì cập cảng (`_berth`): kế hoạch dỡ (container nhập mới) và xếp
    (container xuất của chuyến trong bãi, đủ điều kiện xếp: đã thông quan, có VGM) qua
    đúng các hàm lõi của handler import danh sách dỡ/xếp (`_write_plan`, một vỏ
    `@entrypoint`), áp dụng job `VESSEL_BATCH` (`drain_jobs`), duyệt
    (`approve_vessel_plan`), RTG hoàn tất lệnh (`work_orders`). Dòng không làm được
    (vd. thiếu ô) thì Điều độ hủy (`cancel_order`), đếm ở `lenh_huy`.
- Hàm cho luồng của `gate` (`gate/history.py`): `drain_jobs` (vòng
  `worker-realtime` trong tiến trình tới khi không còn job chưa áp dụng; dời đồng hồ
  quá hạn job để job dùng luật dự phòng), `work_orders` (Lái RTG bắt đầu rồi hoàn tất
  mọi lệnh `RELEASED`, kể cả chuỗi đảo chuyển và lệnh được bước quét phát hành sau
  đó), `open_voyage_id`, `import_stacks`.
- Cuối lần nạp (`finish`): áp dụng nốt job, kiểm không còn job mở.

Mọi thao tác ghi đi qua vỏ `@entrypoint` của services; chỉ đọc ORM của chính
`operations` (lệnh, kế hoạch) để biết việc còn lại.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from datetime import time
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any

from django.conf import settings

from mis.catalog import services as catalog_services
from mis.catalog.rules import equipment as equipment_rules
from mis.catalog.rules import vessel_visit as vessel_rules
from mis.catalog.rules.layout import BlockDirection
from mis.common import services as common_services
from mis.common.actors import SYSTEM
from mis.common.entrypoint import entrypoint
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.history import HistoryContext
from mis.common.history import HistoryError
from mis.common.history import HistoryFlow
from mis.common.pagination import MAX_LIMIT
from mis.common.roles import Role
from mis.common.rules import shifts as shift_rules
from mis.containers import services as containers_services
from mis.containers.rules import visit as visit_rules
from mis.containers.rules.iso6346 import check_digit
from mis.containers.rules.visit import Stage
from mis.containers.rules.visit import VisitPurpose
from mis.identity import services as identity_services
from mis.identity.rules.accounts import NewAccount
from mis.operations import services
from mis.operations.models import OrderDependency
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules import shift_assignment as assignment_rules
from mis.operations.rules import work_order as order_rules
from mis.operations.rules.vessel_plan import ListKind
from mis.operations.rules.vessel_plan import PlanStatus
from mis.optimization import realtime
from mis.optimization import services as optimization_services
from mis.optimization.rules.job import OPEN_STATUSES
from mis.yard import services as yard_services
from mis.yard.rules.hc import ClaimKind

if TYPE_CHECKING:
    from collections.abc import Sequence

    from mis.common.actors import Actor

STATE_KEY = "operations"
LABEL = "Ca trực, tàu, vòng worker"
# Điều độ demo (`identity.seed.ACCOUNTS`): phân công ca, tạo chuyến, duyệt kế hoạch.
DISPATCHER_USERNAME = "misu"
OPERATOR_USERNAME = "gialap-rtg-{number:02d}"
OPERATOR_NAME = "Lái RTG giả lập {number:02d}"
OPERATOR_REASON = "Lái RTG giả lập của lệnh nạp lịch sử (không đăng nhập được)"
# Tên instance của vòng worker-realtime chạy trong tiến trình lệnh.
LOOP_INSTANCE = "history:1"

# Chuyến giả lập: ETB lúc 14:00 giờ địa phương, chuyến sau cách chuyến trước chừng này;
# luôn giữ một chuyến có cut-off sau giờ mô phỏng ít nhất `VOYAGE_LEAD`.
VOYAGE_INTERVAL = timedelta(days=2)
VOYAGE_LEAD = timedelta(hours=40)
BERTH_TIME = time(14, 0)
ETA_BEFORE_ETB = timedelta(hours=3)
CUTOFF_BEFORE_ETB = timedelta(hours=4)
ETD_AFTER_ETB = timedelta(hours=14)
VESSEL_NAMES = (
    "MIS GL TRUONG SA",
    "MIS GL HOANG SA",
    "MIS GL PHU QUOC",
    "MIS GL CON DAO",
    "MIS GL CAT BA",
    "MIS GL LY SON",
)
VESSEL_LINE = "GLV"
VESSEL_BERTHS = (1, 2)
# Lệnh dỡ mỗi chuyến ở quy mô 1 (một chuyến mỗi 2 ngày: khoảng 12 container nhập vào
# bãi mỗi ngày, cân với số xe lấy hàng nhập của `gate/history.py`).
DISCHARGE_PER_VESSEL = 24
# Container nhập mới của danh sách dỡ: chủ sở hữu giả lập.
DISCHARGE_OWNER = "GLN"
DISCHARGE_LINE = "GLN"
# Lần import giả lập của kế hoạch tàu (`VesselPlan.import_task_id` không có khóa
# ngoại): bắt đầu từ số lớn để không trùng id BackgroundTask thật.
IMPORT_ID_BASE = 2_000_000_000
PLAN_REASON = "Danh sách dỡ/xếp của chuyến giả lập (lệnh nạp lịch sử)"
CANCEL_REASON = "Không làm được trong lịch sử giả lập"
# Thời gian tối đa cần cho một lần cập cảng; còn ít hơn trước mốc dừng thì bỏ qua.
BERTH_BUDGET = timedelta(hours=10)
# Giới hạn số vòng: quá thì coi như kẹt (lỗi rõ thay vì lặp mãi).
MAX_DRAIN_CYCLES = 30
MAX_WORK_ROUNDS = 50
# Số lần Điều độ phát hành lại lệnh còn bị chặn của một kế hoạch (vd. bị đè).
MAX_RELEASE_ROUNDS = 20


@dataclass(slots=True)
class _Voyage:
    id: int
    etb: datetime
    cutoff: datetime
    berthed: bool = False


@dataclass(slots=True)
class _State:
    dispatcher: Actor
    loop: realtime.Loop
    # Mã RTG nhận lệnh được, và id theo mã.
    rtg_codes: list[str]
    rtg_ids: dict[str, int]
    # Đội Lái RTG theo ca (ngày / đêm), mỗi người một RTG theo thứ tự `rtg_codes`.
    teams: dict[shift_rules.Shift, list[Actor]]
    # Phân công đã ghi: ca -> id RTG -> Lái RTG.
    assigned: dict[shift_rules.ShiftKey, dict[int, Actor]] = field(default_factory=dict)
    voyages: list[_Voyage] = field(default_factory=list)
    next_voyage: int = 1
    next_serial: int = 1
    next_import: int = IMPORT_ID_BASE + 1


def _state(ctx: HistoryContext) -> _State:
    state = ctx.state.get(STATE_KEY)
    if not isinstance(state, _State):
        msg = "Luồng operations chưa chạy begin."
        raise HistoryError(msg)
    return state


# ---------------------------------------------------------------------------
# Đầu lần nạp: Lái RTG giả lập.
# ---------------------------------------------------------------------------


def _working_rtgs() -> list[catalog_services.EquipmentView]:
    """RTG nhận lệnh được: có block phụ trách và không bảo trì, theo mã."""
    return [
        item
        for item in catalog_services.list_equipment().items
        if item.type == equipment_rules.EquipmentType.RTG
        and item.blocks
        and item.status != equipment_rules.EquipmentStatus.MAINTENANCE
    ]


def _begin(ctx: HistoryContext) -> None:
    dispatcher = identity_services.actor_of_username(DISPATCHER_USERNAME)
    if dispatcher is None:
        msg = f"Không có tài khoản Điều độ demo '{DISPATCHER_USERNAME}'."
        raise HistoryError(msg)
    rtgs = _working_rtgs()
    if not rtgs:
        msg = "Bãi mẫu không có RTG nào nhận lệnh được."
        raise HistoryError(msg)
    teams: dict[shift_rules.Shift, list[Actor]] = {}
    number = 0
    usernames = []
    for shift in shift_rules.Shift:
        team = []
        for _rtg in rtgs:
            number += 1
            account = identity_services.create_simulated_account(
                SYSTEM,
                NewAccount(
                    username=OPERATOR_USERNAME.format(number=number),
                    role=Role.RTG_OPERATOR,
                    name=OPERATOR_NAME.format(number=number),
                ),
                reason=OPERATOR_REASON,
            )
            actor = identity_services.actor_of_username(account.username)
            assert actor is not None  # Vừa tạo.
            team.append(actor)
            usernames.append(account.username)
        teams[shift] = team
    ctx.state[STATE_KEY] = _State(
        dispatcher=dispatcher,
        loop=realtime.Loop(realtime.DEFAULT_NAME, LOOP_INSTANCE),
        rtg_codes=[rtg.code for rtg in rtgs],
        rtg_ids={rtg.code: rtg.id for rtg in rtgs},
        teams=teams,
    )
    ctx.count("lai_rtg_gia_lap", len(usernames))
    ctx.notes.append(
        f"{len(usernames)} tài khoản Lái RTG giả lập (không đăng nhập được): "
        f"{', '.join(usernames)}.",
    )


# ---------------------------------------------------------------------------
# Ca trực.
# ---------------------------------------------------------------------------


def _shift_key(at: datetime) -> shift_rules.ShiftKey:
    return shift_rules.current_shift(at, common_services.shift_clock())


def ensure_shifts(ctx: HistoryContext) -> None:
    """Ca hiện tại và ca kế tiếp có phân công đủ RTG nhận lệnh (đội ca ngày hay ca
    đêm, mỗi người một RTG)."""
    state = _state(ctx)
    current = _shift_key(ctx.now)
    upcoming = _shift_key(ctx.now + timedelta(hours=12))
    for key in dict.fromkeys((current, upcoming)):
        if key in state.assigned:
            continue
        rows: dict[int, Actor] = {}
        for code, operator in zip(state.rtg_codes, state.teams[key.shift], strict=True):
            assert operator.id is not None  # Tác nhân USER.
            services.assign_shift(
                state.dispatcher,
                assignment_rules.NewShiftAssignment(
                    user_id=operator.id,
                    rtg_code=code,
                    date=key.date,
                    shift=key.shift,
                ),
            )
            rows[state.rtg_ids[code]] = operator
        state.assigned[key] = rows
        ctx.count("phan_cong_ca", len(rows))


def _operator(ctx: HistoryContext, rtg_id: int | None) -> Actor:
    ensure_shifts(ctx)
    state = _state(ctx)
    operator = state.assigned[_shift_key(ctx.now)].get(rtg_id) if rtg_id else None
    if operator is None:
        msg = f"Không có Lái RTG nào trong ca hiện tại cho RTG id {rtg_id}."
        raise HistoryError(msg)
    return operator


# ---------------------------------------------------------------------------
# Vòng worker-realtime và lệnh của RTG.
# ---------------------------------------------------------------------------


def drain_jobs(ctx: HistoryContext) -> None:
    """Chạy vòng `worker-realtime` (một `realtime.Loop` của lần nạp) tới khi không còn
    job chưa áp dụng. Còn job mở thì dời đồng hồ quá hạn của job mở trễ nhất: không có
    bộ tối ưu nên job hết hạn rồi dùng luật dự phòng. Vòng có bước lỗi hay áp dụng lỗi
    thì dừng (`HistoryError`): vòng lỗi đóng kết nối CSDL, mất đồng hồ mô phỏng."""
    state = _state(ctx)
    for _ in range(MAX_DRAIN_CYCLES):
        jobs = optimization_services.unsettled_jobs()
        if not jobs:
            return
        deadlines = [job.deadline_at for job in jobs if job.status in OPEN_STATUSES]
        if deadlines:
            ctx.advance_to(max(deadlines) + timedelta(seconds=1))
            ctx.pause(0.2, 2.0)
        cycle = state.loop.cycle()
        if cycle.step_errors or cycle.failed or cycle.sweep_failed:
            msg = (
                f"Vòng worker-realtime lỗi ({cycle.step_errors} bước lỗi, job áp dụng "
                f"lỗi {cycle.failed}, bước quét lỗi {cycle.sweep_failed}); xem log."
            )
            raise HistoryError(msg)
        ctx.check_database_clock()
        ctx.count("job_qua_han_dung_du_phong", len(cycle.expired))
        ctx.count("job_da_ap_dung", len(cycle.applied))
    codes = ", ".join(job.code for job in optimization_services.unsettled_jobs()[:10])
    msg = f"Còn job chưa áp dụng sau {MAX_DRAIN_CYCLES} vòng worker: {codes}."
    raise HistoryError(msg)


def _waiting(order_id: int) -> bool:
    """Lệnh còn phụ thuộc một lệnh chưa kết thúc (chuỗi đảo chuyển, ô tựa)."""
    return (
        OrderDependency.objects.filter(order_id=order_id)
        .exclude(
            depends_on__status__in=[status.value for status in order_rules.TERMINAL],
        )
        .exists()
    )


def _guard(order_id: int) -> tuple[order_rules.CabinGuard, int | None, str]:
    order = WorkOrder.objects.get(pk=order_id)
    guard = order_rules.CabinGuard(
        target_version=order.target_version,
        rtg_id=order.rtg_id,
    )
    return guard, order.rtg_id, order.kind


def _run_order(ctx: HistoryContext, order_id: int) -> bool:
    """Lái RTG của ca bắt đầu rồi hoàn tất một lệnh `RELEASED`; trả có làm gì không.
    Lệnh bị tạm dừng lúc bắt đầu (vd. còn bị đè: đã yêu cầu chuỗi đảo chuyển) thì vòng
    sau áp dụng job rồi làm tiếp."""
    if _waiting(order_id):
        return False
    ctx.pause(20, 120)
    # Chọn Lái RTG sau mỗi lần dời đồng hồ: lần dời có thể qua giờ giao ca.
    guard, rtg_id, kind = _guard(order_id)
    try:
        result = services.start_order(_operator(ctx, rtg_id), order_id, guard)
    except DomainError as error:
        if error.code is ErrorCode.ORDER_WAITING:
            return False
        raise
    if result.outcome is order_rules.CabinOutcome.SUSPENDED:
        ctx.count("lenh_tam_dung_luc_bat_dau")
        return True
    ctx.pause(90, 300)
    guard, rtg_id, _kind = _guard(order_id)
    services.complete_order(_operator(ctx, rtg_id), order_id, guard)
    ctx.count(f"lenh_xong_{kind.lower()}")
    if kind == order_rules.OrderKind.RESHUFFLE.value:
        ctx.count("dao_chuyen")
    return True


def work_orders(ctx: HistoryContext) -> None:
    """Áp dụng job (`drain_jobs`), rồi Lái RTG làm mọi lệnh `RELEASED` (id tăng; lệnh
    còn chờ lệnh khác thì để vòng sau), lặp tới khi không còn lệnh `RELEASED`. Hết lệnh
    `RELEASED` thì chạy bước quét `sweep_held_loads` (lệnh bị đè đang chờ lệnh giữ ô
    phía trên chỉ đi tiếp nhờ bước này); sau đó có job hay lệnh `RELEASED` (vừa phát
    hành, hay vừa hết tạm dừng) thì làm tiếp, không thì xong. Một vòng không làm được gì
    là kẹt: `HistoryError`."""
    for _ in range(MAX_WORK_ROUNDS):
        drain_jobs(ctx)
        ready = WorkOrder.objects.filter(status=order_rules.OrderStatus.RELEASED.value)
        released = list(ready.order_by("pk").values_list("pk", flat=True))
        if not released:
            # Số trả về của bước quét không tính lệnh `SUSPENDED` vừa chạy tiếp.
            services.sweep_held_loads()
            if optimization_services.unsettled_jobs() or ready.exists():
                continue
            return
        progressed = False
        for order_id in released:
            if WorkOrder.objects.filter(
                pk=order_id,
                status=order_rules.OrderStatus.RELEASED.value,
            ).exists():
                progressed = _run_order(ctx, order_id) or progressed
        if not progressed:
            codes = ", ".join(services.order_codes(released).values())
            msg = f"Các lệnh RELEASED không làm tiếp được: {codes}."
            raise HistoryError(msg)
    msg = f"Lệnh RTG chưa xong sau {MAX_WORK_ROUNDS} vòng."
    raise HistoryError(msg)


# ---------------------------------------------------------------------------
# Container nhập trong bãi (cho xe lấy hàng của `gate`).
# ---------------------------------------------------------------------------


def import_stacks() -> dict[int, bool]:
    """Container hàng nhập đang nằm trong bãi (claim `OCCUPIED`, chưa có lệnh lấy đi)
    -> có bị đè không (có container khác ở tier cao hơn cùng chồng). Chỉ đọc
    (`yard.services.projected_yard`)."""
    projection = yard_services.projected_yard()
    top: dict[tuple[str, int, int], int] = {}
    for slot, claim in projection.claims.items():
        if claim.kind == ClaimKind.OCCUPIED:
            stack = (slot.block_code, slot.bay, slot.row)
            top[stack] = max(top.get(stack, 0), slot.tier)
    return {
        claim.container.container_id: top[(slot.block_code, slot.bay, slot.row)]
        > slot.tier
        for slot, claim in projection.claims.items()
        if claim.kind == ClaimKind.OCCUPIED
        and claim.leaving_order_id is None
        and claim.container.direction == BlockDirection.IMPORT
    }


# ---------------------------------------------------------------------------
# Chuyến tàu.
# ---------------------------------------------------------------------------


def open_voyage_id(ctx: HistoryContext, lead: timedelta) -> int | None:
    """Chuyến giả lập chưa cập cảng có cut-off sau giờ mô phỏng ít nhất `lead`, cut-off
    gần nhất trước (đơn hạ hàng xuất của ngày); None khi không có."""
    candidates = [
        voyage
        for voyage in _state(ctx).voyages
        if not voyage.berthed and voyage.cutoff >= ctx.now + lead
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda voyage: voyage.cutoff).id


def _ensure_voyages(ctx: HistoryContext) -> None:
    state = _state(ctx)
    while not any(v.cutoff >= ctx.now + VOYAGE_LEAD for v in state.voyages):
        if state.voyages:
            etb = state.voyages[-1].etb + VOYAGE_INTERVAL
        else:
            day = ctx.local(ctx.start).date() + timedelta(days=1)
            etb = datetime.combine(day, BERTH_TIME, tzinfo=ctx.local().tzinfo)
        number = state.next_voyage
        state.next_voyage += 1
        view = services.create_vessel_visit(
            state.dispatcher,
            vessel_rules.NewVesselVisit(
                vessel_name=VESSEL_NAMES[(number - 1) % len(VESSEL_NAMES)],
                voyage_no=f"GL{number:03d}{'N' if number % 2 else 'S'}",
                line=VESSEL_LINE,
                berth=VESSEL_BERTHS[(number - 1) % len(VESSEL_BERTHS)],
                eta=(etb - ETA_BEFORE_ETB).isoformat(),
                etb=etb.isoformat(),
                etd=(etb + ETD_AFTER_ETB).isoformat(),
                cutoff=(etb - CUTOFF_BEFORE_ETB).isoformat(),
            ),
        )
        state.voyages.append(
            _Voyage(id=view.id, etb=etb, cutoff=etb - CUTOFF_BEFORE_ETB),
        )
        ctx.count("chuyen_tau_tao")
        ctx.pause(5, 60)


def _new_number(state: _State) -> str:
    prefix = f"{DISCHARGE_OWNER}U{state.next_serial:06d}"
    state.next_serial += 1
    return f"{prefix}{check_digit(prefix)}"


def _discharge_data(ctx: HistoryContext, voyage_id: int) -> dict[str, Any]:
    state = _state(ctx)
    return {
        visit_rules.NUMBER: _new_number(state),
        visit_rules.DIRECTION: BlockDirection.IMPORT.value,
        visit_rules.KIND: "GP",
        visit_rules.VGM_KG: ctx.rng.randint(8_000, 28_000),
        visit_rules.SEAL_NO: f"GLS{ctx.rng.randint(100_000, 999_999)}",
        visit_rules.VESSEL_VISIT_ID: voyage_id,
        visit_rules.LINE: DISCHARGE_LINE,
    }


def _loadable(voyage_id: int) -> list[int]:
    """Container xuất của chuyến đang trong bãi, đủ điều kiện xếp, theo id."""
    ids: list[int] = []
    offset = 0
    while True:
        page = containers_services.list_visits(
            stages=[Stage.IN_YARD],
            vessel_visit_ids=[voyage_id],
            limit=MAX_LIMIT,
            offset=offset,
            max_vgm_kg=settings.MIS_MAX_VGM_KG,
        )
        ids.extend(
            row.id
            for row in page.items
            if row.direction == BlockDirection.EXPORT and row.load_eligible
        )
        offset += MAX_LIMIT
        if offset >= page.count:
            return sorted(ids)


@entrypoint
def _write_plan(
    actor: Actor,
    import_id: int,
    vessel_visit_id: int,
    discharge: Sequence[dict[str, Any]],
    loads: Sequence[int],
) -> str:
    """Một kế hoạch tàu như một lần import danh sách dỡ/xếp ghi một lô (cùng thứ tự
    khóa: kế hoạch, rồi block và Container của container xếp): lượt nhập mới qua
    `containers.import_visit`, lệnh và dòng danh sách qua `create_plan_order_core`,
    rồi hook kết thúc (job `VESSEL_BATCH` khi có lệnh dỡ). Trả mã kế hoạch."""
    plan = services.lock_import_plan_core(
        actor,
        import_id=import_id,
        vessel_visit_id=vessel_visit_id,
    )
    services.lock_containers_facts(loads)
    for data in discharge:
        visit = containers_services.import_visit(
            actor,
            data,
            purpose=VisitPurpose.ARRIVAL,
        )
        services.create_plan_order_core(
            actor,
            plan,
            ListKind.DISCHARGE,
            visit.container_id,
            import_id=import_id,
            reason=PLAN_REASON,
        )
    for container_id in loads:
        services.create_plan_order_core(
            actor,
            plan,
            ListKind.LOAD,
            container_id,
            import_id=import_id,
            reason=PLAN_REASON,
        )
    services.finish_import_plan_core(actor, import_id=import_id, reason=PLAN_REASON)
    return plan.code


def _release_blocked(ctx: HistoryContext, plan_code: str) -> None:
    """Điều độ phát hành lại các lệnh của kế hoạch còn ở `PLANNING`/`PENDING_APPROVAL`
    (lệnh xếp; vd. bị đè bởi container xếp khác của cùng kế hoạch: xếp xong lớp trên thì
    hết đè; còn đè thì `release_core` yêu cầu chuỗi đảo chuyển), rồi RTG làm tiếp; lặp
    tới khi một vòng không phát hành được lệnh nào."""
    state = _state(ctx)
    waiting = [
        order_rules.OrderStatus.PLANNING.value,
        order_rules.OrderStatus.PENDING_APPROVAL.value,
    ]
    for _ in range(MAX_RELEASE_ROUNDS):
        released = 0
        orders = WorkOrder.objects.filter(
            vessel_plan__code=plan_code,
            kind=order_rules.OrderKind.LOAD.value,
            status__in=waiting,
        ).order_by("pk")
        for order_id in orders.values_list("pk", flat=True):
            order = WorkOrder.objects.filter(pk=order_id, status__in=waiting).first()
            if order is None:
                continue
            ctx.pause(5, 30)
            outcome = services.release_order(state.dispatcher, order.pk, order.version)
            if outcome.released:
                released += 1
                ctx.count("lenh_phat_hanh_lai")
        work_orders(ctx)
        if not released:
            return


def _close_leftovers(ctx: HistoryContext, plan_code: str) -> None:
    """Điều độ hủy các lệnh của kế hoạch chưa kết thúc sau khi RTG làm xong phần làm
    được (vd. dòng thiếu ô), cùng lệnh đảo chuyển còn treo phục vụ chúng (vd. đảo chuyển
    bị tạm dừng vì ô dự phòng mất chỗ tựa): hủy lệnh phục vụ trước, rồi lệnh của kế
    hoạch. Đọc lại từng lệnh ngay trước khi hủy (hủy một lệnh có thể kéo theo lệnh
    khác).
    """
    state = _state(ctx)
    terminal = [status.value for status in order_rules.TERMINAL]
    plan_orders = list(
        WorkOrder.objects.filter(vessel_plan__code=plan_code)
        .exclude(status__in=terminal)
        .order_by("pk")
        .values_list("pk", flat=True),
    )
    serving = list(
        WorkOrder.objects.filter(serves_id__in=plan_orders)
        .exclude(status__in=terminal)
        .order_by("pk")
        .values_list("pk", flat=True),
    )
    for order_id in (*serving, *plan_orders):
        order = (
            WorkOrder.objects.filter(pk=order_id).exclude(status__in=terminal).first()
        )
        if order is None:
            continue
        services.cancel_order(state.dispatcher, order.pk, order.version, CANCEL_REASON)
        ctx.count("lenh_huy")
        ctx.pause(10, 60)


def _berth(ctx: HistoryContext, voyage: _Voyage) -> None:
    state = _state(ctx)
    discharge = tuple(
        _discharge_data(ctx, voyage.id) for _ in range(ctx.scaled(DISCHARGE_PER_VESSEL))
    )
    loads = tuple(_loadable(voyage.id))
    import_id = state.next_import
    state.next_import += 1
    code = _write_plan(state.dispatcher, import_id, voyage.id, discharge, loads)
    ctx.pause(30, 180)
    drain_jobs(ctx)
    status = PlanStatus(
        VesselPlan.objects.values_list("status", flat=True).get(code=code),
    )
    if status is not PlanStatus.PENDING_APPROVAL:
        msg = f"Kế hoạch {code} đang {status.value}, không duyệt được."
        raise HistoryError(msg)
    ctx.pause(60, 600)
    services.approve_vessel_plan(state.dispatcher, code)
    work_orders(ctx)
    _release_blocked(ctx, code)
    _close_leftovers(ctx, code)
    voyage.berthed = True
    ctx.count("chuyen_tau_cap_cang")
    ctx.count("lenh_do", len(discharge))
    ctx.count("lenh_xep", len(loads))


def _step(ctx: HistoryContext, at: datetime) -> None:
    del at  # Ca và chuyến theo giờ mô phỏng hiện tại.
    ensure_shifts(ctx)
    _ensure_voyages(ctx)
    for voyage in list(_state(ctx).voyages):
        if voyage.berthed or voyage.etb > ctx.now:
            continue
        if not ctx.has_time(BERTH_BUDGET):
            return
        _berth(ctx, voyage)


def _finish(ctx: HistoryContext) -> None:
    drain_jobs(ctx)
    still_open = [
        job.code
        for job in optimization_services.unsettled_jobs()
        if job.status in OPEN_STATUSES
    ]
    if still_open:
        msg = f"Còn job mở khi kết thúc: {', '.join(still_open)}."
        raise HistoryError(msg)


FLOW = HistoryFlow(label=LABEL, begin=_begin, step=_step, finish=_finish)
