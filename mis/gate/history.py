"""Luồng của `gate` cho lệnh nạp lịch sử giả lập (story 8.7 phần B;
`common/history.py`, `MIS_HISTORY_FLOWS`, chạy sau luồng của `operations`).

Mỗi ngày, `EXPORT_PER_DAY` xe giao container xuất và `PICKUP_PER_DAY` xe lấy container
nhập (nhân quy mô), mỗi xe một giờ ngẫu nhiên từ `FIRST_HOUR` tới `LAST_HOUR` giờ Việt
Nam. Ở bước giờ của xe, Khách hàng demo `milu` đăng ký giao dịch và GATE demo `miko`
duyệt, rồi từng xe đi hết luồng thật qua vỏ `@entrypoint` của services:

- Xe giao container xuất (`EXPORT_DROP`, container mới chủ sở hữu giả lập `GLX`, lên
  chuyến giả lập còn xa cut-off của `operations`): giao dịch, duyệt, ảnh camera, vào
  cổng (lệnh `YARD_IN` + job `SINGLE`), `operations.history.work_orders` (dời đồng hồ
  quá hạn job, vòng worker áp dụng ô theo luật dự phòng, RTG bắt đầu và hoàn tất), ảnh,
  ra cổng, rồi thông quan hàng xuất (`update_container_facts`) cho lần xếp tàu.
- Xe lấy container nhập: container hàng nhập trong bãi không có cảnh báo mở và không có
  giao dịch mở (xe đầu tiên mỗi ngày chọn container bị đè, để có chuỗi đảo chuyển);
  thông quan nếu chưa (`update_container_facts`), giao dịch, duyệt, ảnh, vào cổng (lệnh
  `YARD_OUT`; bị đè thì job chuỗi đảo chuyển), `work_orders`, ảnh, ra cổng cùng biển
  số, kèm số container và seal.

Ảnh là một JPEG nhỏ dựng sẵn, mã hóa lại như ảnh tải lên (`rules.photos.reencode`) và
ghi vào kho riêng như `upload_photo`, mỗi ảnh một file.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from dataclasses import field
from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from PIL import Image

from mis.catalog import services as catalog_services
from mis.catalog.rules.layout import BlockDirection
from mis.common import clock
from mis.common.history import HistoryContext
from mis.common.history import HistoryError
from mis.common.history import HistoryFlow
from mis.common.pagination import MAX_LIMIT
from mis.containers import services as containers_services
from mis.containers.rules.iso6346 import check_digit
from mis.containers.rules.visit import CustomsStatus
from mis.containers.rules.visit import Stage
from mis.gate import services
from mis.gate.models import GateTransaction
from mis.gate.rules import photos as photo_rules
from mis.gate.rules import plates
from mis.gate.rules import transaction as rules
from mis.gate.rules.facts import SetCustoms
from mis.gate.rules.photos import PhotoSource
from mis.gate.rules.transaction import NewTransaction
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TransactionStatus
from mis.gate.rules.transaction import TruckVisitStatus
from mis.identity import services as identity_services
from mis.operations import history as operations_history

if TYPE_CHECKING:
    from datetime import date
    from datetime import datetime

    from mis.common.actors import Actor

STATE_KEY = "gate"
LABEL = "Xe giao, lấy container"
CUSTOMER_USERNAME = "milu"
GATE_USERNAME = "miko"
# Số xe mỗi ngày ở quy mô 1, mỗi loại (khoảng 24 xe mỗi ngày: 28 ngày có hơn 500 lượt xe
# đã ra cổng).
EXPORT_PER_DAY = 12
PICKUP_PER_DAY = 12
FIRST_HOUR = 6
LAST_HOUR = 21
# Thời gian tối đa của một xe (đăng ký tới ra cổng); còn ít hơn trước mốc dừng thì
# không nhận xe mới.
TRUCK_BUDGET = timedelta(hours=1)
# Đơn hạ hàng xuất chỉ lên chuyến còn ít nhất chừng này tới cut-off (xe của ngày vào
# cổng trước cut-off).
EXPORT_CUTOFF_LEAD = timedelta(hours=18)
EXPORT_OWNER = "GLX"
IN_LANES = ("IN-1", "IN-2", "IN-3", "IN-4")
OUT_LANES = ("OUT-1", "OUT-2", "OUT-3", "OUT-4")
PLATE_PREFIXES = ("51C", "51D", "50H", "61C", "72C", "60C")
DRIVERS = (
    "Nguyễn Văn An",
    "Trần Minh Bảo",
    "Lê Hoàng Cường",
    "Phạm Quốc Dũng",
    "Võ Thành Đạt",
    "Huỳnh Tấn Phát",
)
EXPORT_CUSTOMS_REASON = "Thông quan hàng xuất (lịch sử giả lập)"
IMPORT_CUSTOMS_REASON = "Thông quan hàng nhập (lịch sử giả lập)"
PHOTO_SIZE = (320, 240)
PHOTO_COLOR = (90, 110, 130)


@dataclass(slots=True)
class _Truck:
    kind: TransactionKind
    code: str
    transaction_id: int
    container_number: str
    seal_no: str | None
    plate_no: str
    driver_name: str


@dataclass(slots=True)
class _State:
    customer: Actor
    gate: Actor
    photo: photo_rules.Encoded
    # Ngày -> giờ -> loại xe của giờ đó; ngày đã có xe lấy hàng bị đè.
    plans: dict[date, dict[int, list[TransactionKind]]] = field(default_factory=dict)
    buried_done: set[date] = field(default_factory=set)
    next_serial: int = 1
    next_document: int = 1


def _state(ctx: HistoryContext) -> _State:
    state = ctx.state.get(STATE_KEY)
    if not isinstance(state, _State):
        msg = "Luồng gate chưa chạy begin."
        raise HistoryError(msg)
    return state


def _photo_bytes() -> photo_rules.Encoded:
    out = io.BytesIO()
    Image.new("RGB", PHOTO_SIZE, PHOTO_COLOR).save(out, format="JPEG")
    return photo_rules.reencode(out.getvalue(), settings.MIS_GATE_PHOTO_MAX_EDGE_PX)


def _begin(ctx: HistoryContext) -> None:
    customer = identity_services.actor_of_username(CUSTOMER_USERNAME)
    gate = identity_services.actor_of_username(GATE_USERNAME)
    if customer is None or gate is None:
        msg = (
            f"Thiếu tài khoản demo '{CUSTOMER_USERNAME}' hoặc '{GATE_USERNAME}' cho "
            "xe giả lập."
        )
        raise HistoryError(msg)
    ctx.state[STATE_KEY] = _State(customer=customer, gate=gate, photo=_photo_bytes())


# ---------------------------------------------------------------------------
# Đăng ký và duyệt.
# ---------------------------------------------------------------------------


def _day_plan(ctx: HistoryContext) -> dict[int, list[TransactionKind]]:
    plan: dict[int, list[TransactionKind]] = {}
    kinds = [TransactionKind.EXPORT_DROP] * ctx.scaled(EXPORT_PER_DAY) + [
        TransactionKind.IMPORT_PICKUP,
    ] * ctx.scaled(PICKUP_PER_DAY)
    for kind in kinds:
        plan.setdefault(ctx.rng.randint(FIRST_HOUR, LAST_HOUR), []).append(kind)
    for kinds_of_hour in plan.values():
        ctx.rng.shuffle(kinds_of_hour)
    return plan


def _plate(ctx: HistoryContext) -> str:
    prefix = ctx.rng.choice(PLATE_PREFIXES)
    return f"{prefix}-{ctx.rng.randint(100, 999)}.{ctx.rng.randint(10, 99)}"


def _new_number(state: _State) -> str:
    prefix = f"{EXPORT_OWNER}U{state.next_serial:06d}"
    state.next_serial += 1
    return f"{prefix}{check_digit(prefix)}"


def _approve(ctx: HistoryContext, transaction_id: int) -> str:
    ctx.pause(30, 300)
    approved = services.approve_transaction(_state(ctx).gate, transaction_id)
    assert approved.truck_visit_code is not None  # Đã duyệt thì có lượt xe.
    return approved.truck_visit_code


def _register_drop(ctx: HistoryContext) -> _Truck | None:
    state = _state(ctx)
    voyage_id = operations_history.open_voyage_id(ctx, EXPORT_CUTOFF_LEAD)
    if voyage_id is None:
        ctx.count("xe_bo_qua_khong_co_chuyen")
        return None
    number = _new_number(state)
    serial = state.next_serial
    seal = f"GLX{ctx.rng.randint(100_000, 999_999)}"
    created = services.create_transaction(
        state.customer,
        NewTransaction(
            kind=TransactionKind.EXPORT_DROP,
            container_number=number,
            cargo_kind="GP",
            vessel_visit_id=voyage_id,
            booking_no=f"BK-GL-{serial:05d}",
            declaration_no=f"TK-GL-{serial:05d}",
            vgm_kg=ctx.rng.randint(8_000, 28_000),
            seal_no=seal,
            expected_date=rules.vietnam_date(ctx.now),
        ),
    )
    return _Truck(
        kind=TransactionKind.EXPORT_DROP,
        code=_approve(ctx, created.id),
        transaction_id=created.id,
        container_number=number,
        seal_no=seal,
        plate_no=_plate(ctx),
        driver_name=ctx.rng.choice(DRIVERS),
    )


@dataclass(frozen=True, slots=True)
class _Candidate:
    container_id: int
    number: str
    customs_status: CustomsStatus
    buried: bool


def _pickup_candidates() -> list[_Candidate]:
    """Container hàng nhập trong bãi giao được sau khi thông quan: không cảnh báo mở,
    không có giao dịch mở, chưa có lệnh lấy đi (`operations.history.import_stacks`),
    theo id."""
    stacks = operations_history.import_stacks()
    if not stacks:
        return []
    open_transactions = set(
        GateTransaction.objects.filter(
            container_id__in=list(stacks),
            status__in=[
                TransactionStatus.PENDING.value,
                TransactionStatus.APPROVED.value,
            ],
        ).values_list("container_id", flat=True),
    )
    candidates: list[_Candidate] = []
    offset = 0
    while True:
        page = containers_services.list_visits(
            stages=[Stage.IN_YARD],
            limit=MAX_LIMIT,
            offset=offset,
            max_vgm_kg=settings.MIS_MAX_VGM_KG,
        )
        candidates.extend(
            _Candidate(
                container_id=row.id,
                number=row.number,
                customs_status=row.customs_status,
                buried=stacks[row.id],
            )
            for row in page.items
            if row.id in stacks
            and row.direction == BlockDirection.IMPORT
            and row.open_alert_count == 0
            and row.id not in open_transactions
        )
        offset += MAX_LIMIT
        if offset >= page.count:
            return sorted(candidates, key=lambda candidate: candidate.container_id)


def _register_pickup(ctx: HistoryContext, taken: set[int]) -> _Truck | None:
    state = _state(ctx)
    candidates = [c for c in _pickup_candidates() if c.container_id not in taken]
    day = ctx.local().date()
    buried = [candidate for candidate in candidates if candidate.buried]
    if day not in state.buried_done and buried:
        choice = ctx.rng.choice(buried)
        state.buried_done.add(day)
    elif candidates:
        choice = ctx.rng.choice(candidates)
    else:
        ctx.count("xe_bo_qua_khong_co_container")
        return None
    taken.add(choice.container_id)
    if choice.customs_status != CustomsStatus.CLEARED:
        services.update_container_facts(
            state.gate,
            choice.container_id,
            SetCustoms(status=CustomsStatus.CLEARED),
            reason=IMPORT_CUSTOMS_REASON,
        )
        ctx.pause(60, 600)
    document = state.next_document
    state.next_document += 1
    created = services.create_transaction(
        state.customer,
        NewTransaction(
            kind=TransactionKind.IMPORT_PICKUP,
            container_number=choice.number,
            document_no=f"DO-GL-{document:05d}",
            expected_date=rules.vietnam_date(ctx.now),
        ),
    )
    return _Truck(
        kind=TransactionKind.IMPORT_PICKUP,
        code=_approve(ctx, created.id),
        transaction_id=created.id,
        container_number=choice.number,
        seal_no=None,
        plate_no=_plate(ctx),
        driver_name=ctx.rng.choice(DRIVERS),
    )


# ---------------------------------------------------------------------------
# Xe đi qua cổng.
# ---------------------------------------------------------------------------


def _photo(ctx: HistoryContext, code: str) -> int:
    """Một ảnh camera của lượt xe: ghi file vào kho riêng như `upload_photo`, rồi dòng
    GatePhoto (`create_photo`); lỗi thì xóa file vừa ghi."""
    state = _state(ctx)
    storage = storages[services.PRIVATE_STORAGE]
    name = storage.save(
        photo_rules.storage_name(clock.now(), uuid4()),
        ContentFile(state.photo.data),
    )
    try:
        view = services.create_photo(
            state.gate,
            code,
            PhotoSource.CAMERA,
            services.StoredPhoto(
                storage_name=name,
                width=state.photo.width,
                height=state.photo.height,
                size_bytes=len(state.photo.data),
            ),
        )
    except BaseException:
        storage.delete(name)
        raise
    ctx.pause(10, 40)
    return view.id


def _lane(ctx: HistoryContext, codes: tuple[str, ...]) -> catalog_services.LaneView:
    lane = catalog_services.find_lane(ctx.rng.choice(codes))
    if lane is None:
        msg = f"Thiếu làn cổng {', '.join(codes)} (phần làn cổng của seed_demo)."
        raise HistoryError(msg)
    return lane


# Ảnh của dữ liệu giả lập không phải ảnh xe: không có biển số để đọc.
NO_PHOTO_CHECK = plates.UNAVAILABLE


def _container_id(transaction_id: int) -> int:
    return GateTransaction.objects.values_list("container_id", flat=True).get(
        pk=transaction_id,
    )


def _drive(ctx: HistoryContext, truck: _Truck) -> None:
    state = _state(ctx)
    drop = truck.kind == TransactionKind.EXPORT_DROP
    ctx.pause(60, 900)
    photo_in = _photo(ctx, truck.code)
    services.confirm_gate_in(
        state.gate,
        truck.code,
        _lane(ctx, IN_LANES),
        services.GateInConfirmation(
            container_number=truck.container_number if drop else None,
            seal_no=truck.seal_no if drop else None,
            plate_no=truck.plate_no,
            driver_name=truck.driver_name,
            photo_ids=[photo_in],
        ),
        NO_PHOTO_CHECK,
    )
    operations_history.work_orders(ctx)
    status = services.gate_in_status(truck.code)
    if status.status != TruckVisitStatus.GATED_IN:
        msg = f"Lượt xe {truck.code} không vào cổng được ({status.stage})."
        raise HistoryError(msg)
    ctx.pause(120, 480)
    photo_out = _photo(ctx, truck.code)
    seal = None if drop else services.gate_out_status(truck.code).expected_seal
    services.confirm_gate_out(
        state.gate,
        truck.code,
        _lane(ctx, OUT_LANES),
        services.GateOutConfirmation(
            plate_no=truck.plate_no,
            photo_ids=[photo_out],
            container_number=None if drop else truck.container_number,
            seal_no=None if drop else (seal or None),
        ),
        NO_PHOTO_CHECK,
    )
    if drop:
        ctx.pause(60, 600)
        services.update_container_facts(
            state.gate,
            _container_id(truck.transaction_id),
            SetCustoms(status=CustomsStatus.CLEARED),
            reason=EXPORT_CUSTOMS_REASON,
        )
        ctx.count("xe_giao_hang_xuat")
    else:
        ctx.count("xe_lay_hang_nhap")


def _step(ctx: HistoryContext, at: datetime) -> None:
    state = _state(ctx)
    local = ctx.local(at)
    day = local.date()
    if day not in state.plans:
        state.plans[day] = _day_plan(ctx)
    kinds = state.plans[day].pop(local.hour, [])
    trucks: list[_Truck] = []
    taken: set[int] = set()
    for kind in kinds:
        if not ctx.has_time(TRUCK_BUDGET * (len(trucks) + 1)):
            ctx.count("xe_bo_qua_het_gio")
            continue
        truck = (
            _register_drop(ctx)
            if kind == TransactionKind.EXPORT_DROP
            else _register_pickup(ctx, taken)
        )
        if truck is not None:
            trucks.append(truck)
    for truck in trucks:
        _drive(ctx, truck)


FLOW = HistoryFlow(label=LABEL, begin=_begin, step=_step)
