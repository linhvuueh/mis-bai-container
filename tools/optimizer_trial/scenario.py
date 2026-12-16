"""Kịch bản chạy thử MIS với bộ tối ưu thật của nhóm (SM-4, story 7.5).

Chạy bằng `bash scripts/optimizer_trial.sh`, không chạy tay trên CSDL đang dùng:
script tạo CSDL riêng, nạp `seed_demo`, bật máy chủ MIS và bộ tối ưu nối CSDL đó.
Hai lệnh:

- `key`: cấp key `optimizer` (Điều độ demo), in ra dòng cuối stdout.
- `run`: chạy kịch bản theo giờ thật, in JSON kết quả ra stdout, tiến độ ra stderr.

Kịch bản dùng lại luồng nghiệp vụ thật của lệnh nạp lịch sử (`gate/history.py`,
`operations/history.py`: giao dịch, duyệt, ảnh, vào/ra cổng, kế hoạch tàu, Lái RTG,
vòng `worker-realtime` trong tiến trình), chỉ thay đồng hồ mô phỏng bằng giờ thật:
chờ job là chờ bộ tối ưu nộp qua HTTP thật.

1. Xe hạ hàng đủ loại (`SINGLE`), gồm cả reefer rỗng; RTG chưa làm gì.
2. Xe lấy container bị đè (`RESHUFFLE`): có chuỗi đảo nhưng RTG vẫn chưa dời.
3. Tàu dỡ (`VESSEL_BATCH`) khi các chuỗi trên còn treo; trong lúc bộ tối ưu giải lô,
   thêm xe lấy hàng và hạ rỗng vào cổng.
4. Duyệt kế hoạch, RTG làm hết lệnh, xe ra cổng. Lệnh MIS tạm dừng chờ Điều độ xử lý
   (vd. nhiều chuỗi đảo chồng lên nhau) thì ghi vào `suspended`, xe đó chưa ra cổng.
5. Thêm một lượt `RESHUFFLE` và `SINGLE` sau khi bãi đã đổi.
6. Kiểm 8 HC trên toàn bãi (sau mỗi bước 1-5).
"""

# ruff: noqa: SLF001 (dùng lại các bước riêng của hai luồng lịch sử)

from __future__ import annotations

import json
import math
import random
import statistics
import sys
import time
from collections import Counter
from dataclasses import replace
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any

from django.conf import settings

from mis.catalog.rules.layout import BlockDirection
from mis.common import clock
from mis.common.ext import ExtScope
from mis.common.history import HistoryContext
from mis.common.history import HistoryError
from mis.containers.rules import visit as visit_rules
from mis.gate import history as gate_history
from mis.gate import services as gate_services
from mis.gate.rules import transaction as gate_rules
from mis.gate.rules.transaction import NewTransaction
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TruckVisitStatus
from mis.identity import services as identity_services
from mis.operations import history as operations_history
from mis.operations import services as operations_services
from mis.operations.models import VesselPlan
from mis.operations.models import WorkOrder
from mis.operations.rules.work_order import OrderKind
from mis.operations.rules.work_order import OrderStatus
from mis.optimization.models import SUGGESTION_SLOT
from mis.optimization.models import OptimizationJob
from mis.optimization.models import PlacementSuggestion
from mis.optimization.rules.job import OPEN_STATUSES
from mis.yard import services as yard_services
from mis.yard.rules import hc

if TYPE_CHECKING:
    from datetime import datetime

DB_PREFIX = "mis_sm4"
RNG_SEED = 75
POLL_SECONDS = 0.5

# Xe hạ hàng của bước 1: (loại giao dịch, loại hàng, số xe).
DROPS = (
    (TransactionKind.EXPORT_DROP, "GP", 12),
    (TransactionKind.EXPORT_DROP, "RF", 4),
    (TransactionKind.EXPORT_DROP, "DG", 4),
    (TransactionKind.EMPTY_DROP, "GP", 5),
    (TransactionKind.EMPTY_DROP, "RF", 5),
)
PICKUPS = 10
# Danh sách dỡ của bước 3: (hướng hàng, loại hàng, số container).
DISCHARGE = (
    (BlockDirection.IMPORT, "GP", 40),
    (BlockDirection.IMPORT, "RF", 8),
    (BlockDirection.IMPORT, "DG", 6),
    (BlockDirection.EMPTY, "RF", 6),
)
PICKUPS_DURING_BATCH = 5
EMPTIES_DURING_BATCH = 3
PICKUPS_AFTER = 5
DROPS_AFTER = 5


def say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)  # noqa: T201 (stdout dành cho kết quả)


class RealTimeContext(HistoryContext):
    """`HistoryContext` theo giờ thật: không dời đồng hồ, "dời tới hạn của job" là chờ
    bộ tối ưu (vòng worker vẫn chạy trong lúc chờ)."""

    @property
    def now(self) -> datetime:
        return clock.now()

    def pause(self, low: float, high: float) -> None:
        """Giờ thật: không chờ giữa hai thao tác."""

    def check_database_clock(self) -> None:
        """Giờ thật: không có đồng hồ mô phỏng để kiểm."""

    def advance_to(self, at: datetime) -> None:
        while self.now < at and open_jobs():
            worker_cycle(self)


def worker_cycle(ctx: HistoryContext) -> None:
    """Một vòng `worker-realtime`, rồi nghỉ `POLL_SECONDS`."""
    cycle = operations_history._state(ctx).loop.cycle()
    if cycle.step_errors or cycle.failed or cycle.sweep_failed:
        msg = f"Vòng worker-realtime lỗi lúc chờ bộ tối ưu: {cycle}."
        raise HistoryError(msg)
    time.sleep(POLL_SECONDS)


def open_jobs() -> bool:
    statuses = [status.value for status in OPEN_STATUSES]
    return OptimizationJob.objects.filter(status__in=statuses).exists()


def make_context() -> RealTimeContext:
    now = clock.now()
    far = now + timedelta(days=365)
    ctx = RealTimeContext(
        sim=None,  # type: ignore[arg-type]  # `now` ở trên không dùng tới.
        rng=random.Random(RNG_SEED),  # noqa: S311 (dữ liệu thử, không phải mật mã)
        scale=1.0,
        start=now,
        limit=far,
        work_limit=far,
    )
    operations_history._begin(ctx)
    gate_history._begin(ctx)
    operations_history.ensure_shifts(ctx)
    operations_history._ensure_voyages(ctx)
    return ctx


# ---------------------------------------------------------------------------
# Xe qua cổng.
# ---------------------------------------------------------------------------


def register_drop(
    ctx: RealTimeContext,
    kind: TransactionKind,
    cargo: str,
) -> gate_history._Truck:
    state = gate_history._state(ctx)
    number = gate_history._new_number(state)
    serial = state.next_serial
    seal = None
    values: dict[str, Any] = {"document_no": f"DO-SM4-{serial:05d}"}
    if kind is TransactionKind.EXPORT_DROP:
        seal = f"SM4{serial:06d}"
        values = {
            "vessel_visit_id": operations_history.open_voyage_id(
                ctx,
                gate_history.EXPORT_CUTOFF_LEAD,
            ),
            "booking_no": f"BK-SM4-{serial:05d}",
            "declaration_no": f"TK-SM4-{serial:05d}",
            "vgm_kg": ctx.rng.randint(8_000, 28_000),
            "seal_no": seal,
            "imdg_class": ctx.rng.choice(["3", "8"]) if cargo == "DG" else None,
            "set_temperature_c": -18 if cargo == "RF" else None,
        }
    created = gate_services.create_transaction(
        state.customer,
        NewTransaction(
            kind=kind,
            container_number=number,
            cargo_kind=cargo,
            expected_date=gate_rules.vietnam_date(ctx.now),
            **values,
        ),
    )
    return gate_history._Truck(
        kind=kind,
        code=gate_history._approve(ctx, created.id),
        transaction_id=created.id,
        container_number=number,
        seal_no=seal,
        plate_no=gate_history._plate(ctx),
        driver_name=ctx.rng.choice(gate_history.DRIVERS),
    )


def register_buried_pickup(
    ctx: RealTimeContext,
    taken: set[int],
) -> gate_history._Truck:
    """Xe lấy một container nhập đang bị đè (luồng lịch sử chỉ chọn một xe như vậy mỗi
    ngày, nên xóa dấu của ngày trước mỗi lần gọi)."""
    gate_history._state(ctx).buried_done.clear()
    truck = gate_history._register_pickup(ctx, taken)
    if truck is None:
        msg = "Bãi mẫu hết container nhập lấy được."
        raise HistoryError(msg)
    return truck


def gate_in(ctx: RealTimeContext, truck: gate_history._Truck) -> None:
    drop = truck.kind is not TransactionKind.IMPORT_PICKUP
    state = gate_history._state(ctx)
    gate_services.confirm_gate_in(
        state.gate,
        truck.code,
        gate_history._lane(ctx, gate_history.IN_LANES),
        gate_services.GateInConfirmation(
            container_number=truck.container_number if drop else None,
            seal_no=truck.seal_no,
            plate_no=truck.plate_no,
            driver_name=truck.driver_name,
            photo_ids=[gate_history._photo(ctx, truck.code)],
        ),
        gate_history.NO_PHOTO_CHECK,
    )


def suspended_orders() -> dict[str, list[str]]:
    """Lệnh đang tạm dừng: mã lệnh -> mã lý do."""
    orders = WorkOrder.objects.filter(status=OrderStatus.SUSPENDED.value)
    return {
        f"{order.code} {order.kind}": [item["code"] for item in order.suspend_reasons]
        for order in orders.order_by("pk")
    }


def waiting_for_dispatcher(truck: gate_history._Truck) -> bool:
    """Lệnh lấy ra của xe đang tạm dừng: container chưa lên xe."""
    return WorkOrder.objects.filter(
        container__number=truck.container_number,
        kind=OrderKind.YARD_OUT.value,
        status=OrderStatus.SUSPENDED.value,
    ).exists()


def gate_out(ctx: RealTimeContext, truck: gate_history._Truck) -> None:
    if waiting_for_dispatcher(truck):
        ctx.count("xe_cho_dieu_do")
        return
    drop = truck.kind is not TransactionKind.IMPORT_PICKUP
    state = gate_history._state(ctx)
    status = gate_services.gate_in_status(truck.code)
    if status.status != TruckVisitStatus.GATED_IN:
        msg = f"Lượt xe {truck.code} không vào cổng được ({status.stage})."
        raise HistoryError(msg)
    seal = None if drop else gate_services.gate_out_status(truck.code).expected_seal
    gate_services.confirm_gate_out(
        state.gate,
        truck.code,
        gate_history._lane(ctx, gate_history.OUT_LANES),
        gate_services.GateOutConfirmation(
            plate_no=truck.plate_no,
            photo_ids=[gate_history._photo(ctx, truck.code)],
            container_number=None if drop else truck.container_number,
            seal_no=seal or None,
        ),
        gate_history.NO_PHOTO_CHECK,
    )


# ---------------------------------------------------------------------------
# Tàu dỡ.
# ---------------------------------------------------------------------------


def discharge_rows(ctx: RealTimeContext, voyage_id: int) -> list[dict[str, Any]]:
    rows = []
    for direction, cargo, count in DISCHARGE:
        for _ in range(count):
            row = operations_history._discharge_data(ctx, voyage_id)
            row[visit_rules.DIRECTION] = direction.value
            row[visit_rules.KIND] = cargo
            if direction is BlockDirection.EMPTY:
                del row[visit_rules.VGM_KG], row[visit_rules.SEAL_NO]
            elif cargo == "RF":
                row[visit_rules.SET_TEMPERATURE_C] = -18
            elif cargo == "DG":
                row[visit_rules.IMDG_CLASS] = ctx.rng.choice(["3", "8"])
            rows.append(row)
    return rows


def start_vessel_plan(ctx: RealTimeContext) -> str:
    """Ghi kế hoạch dỡ như một lần import; job `VESSEL_BATCH` vào hàng đợi."""
    state = operations_history._state(ctx)
    voyage = state.voyages[0]
    import_id = state.next_import
    state.next_import += 1
    return operations_history._write_plan(
        state.dispatcher,
        import_id,
        voyage.id,
        discharge_rows(ctx, voyage.id),
        (),
    )


# ---------------------------------------------------------------------------
# Kết quả.
# ---------------------------------------------------------------------------


def check_yard(label: str) -> dict[str, Any]:
    """8 HC trên toàn bãi. Container đang nằm bãi (`OCCUPIED`) xét như lúc chưa có lệnh
    lấy đi: container đè lên một container sắp rời là hiện trạng đang chờ RTG dỡ, không
    phải ô được gán sai. Ô giữ chỗ (`RESERVED`) xét chặt, kể cả tựa lên container sắp
    rời."""
    projection = yard_services.projected_yard()
    settled = hc.project(
        projection.blocks,
        [replace(claim, leaving_order_id=None) for claim in projection.claims.values()],
    )
    found = {
        slot: violations
        for slot, claim in projection.claims.items()
        if (
            violations := hc.claim_violations(
                settled if claim.kind is hc.ClaimKind.OCCUPIED else projection,
                slot,
                max_vgm_kg=settings.MIS_MAX_VGM_KG,
            )
        )
    }
    # Vi phạm ở ô `OCCUPIED` là container nằm sai; ở ô `RESERVED` là chỗ giữ hỏng của
    # một lệnh chưa làm (MIS phải đang tạm dừng lệnh đó, xem `suspended`).
    kinds = Counter(projection.claims[slot].kind.value for slot in found)
    say(f"  kiểm bãi: {len(projection.claims)} ô có claim, vi phạm HC: {dict(kinds)}")
    return {
        "after": label,
        "claims": len(projection.claims),
        "violations_by_kind": dict(kinds),
        "violations": {
            str(slot): [violation.message for violation in violations]
            for slot, violations in found.items()
        },
    }


def seconds(later: datetime | None, earlier: datetime | None) -> float | None:
    if later is None or earlier is None:
        return None
    return round((later - earlier).total_seconds(), 3)


def used_slots(job: OptimizationJob) -> int:
    """Số gợi ý `MIP` của job đã thành ô đích của lệnh (lệnh của đúng container, đúng ô,
    nguồn `SUGGESTION`)."""
    count = 0
    suggestions = PlacementSuggestion.objects.filter(job=job, source="MIP")
    for mip in suggestions.select_related("block"):
        slot = SUGGESTION_SLOT.to_slot(mip, mip.block.code)
        assert slot is not None  # Gợi ý luôn có ô.
        count += WorkOrder.objects.filter(
            container_id=mip.container_id,
            target_source="SUGGESTION",
            target_block_id=mip.block_id,
            target_bay=slot.bay,
            target_row=slot.row,
            target_tier=slot.tier,
        ).exists()
    return count


def job_record(job: OptimizationJob) -> dict[str, Any]:
    evaluation = job.evaluation or {}
    rejected = evaluation.get("rejected", [])
    applied = job.apply_result or {}
    return {
        "job": job.code,
        "kind": job.kind,
        "status": job.status,
        "late": job.result_late,
        "asked": len(job.payload["request"]["place"]),
        "accepted": len(evaluation.get("accepted", [])),
        "used": used_slots(job),
        "rejected": len(rejected),
        "rejected_codes": dict(
            Counter(
                violation["code"]
                for entry in rejected
                for violation in entry.get("hc_violations", [])
            ),
        ),
        "fail_reason": job.fail_reason,
        "fallback_reason": applied.get("fallback_reason"),
        "apply_outcome": applied.get("outcome"),
        # Chờ trong hàng đợi, rồi từ lúc nhận tới lúc nộp, và tổng từ lúc tạo job.
        "wait_s": seconds(job.claimed_at, job.created_at),
        "work_s": seconds(job.finished_at, job.claimed_at),
        "response_s": seconds(job.finished_at, job.created_at),
        "deadline_s": seconds(job.deadline_at, job.created_at),
    }


def p95(values: list[float]) -> float | None:
    """Phân vị 95 theo hạng gần nhất (nearest-rank)."""
    if not values:
        return None
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def failures(
    rows: list[dict[str, Any]],
    checks: list[dict[str, Any]],
) -> list[str]:
    """Lý do không đạt SM-4; rỗng là đạt. Mỗi loại job phải có ít nhất một job đúng hạn
    có ô MIP được dùng, và không lúc nào có container nằm sai ô."""
    reasons = [
        f"{row['kind']}: không job nào đúng hạn có ô MIP được dùng."
        for row in rows
        if not (row["succeeded"] and row["used"])
    ]
    occupied = hc.ClaimKind.OCCUPIED.value
    reasons.extend(
        f"Sau bước '{check['after']}': {check['violations_by_kind'][occupied]} "
        "container nằm sai ô."
        for check in checks
        if check["violations_by_kind"].get(occupied)
    )
    return reasons


def summary(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for kind in ("SINGLE", "RESHUFFLE", "VESSEL_BATCH"):
        mine = [job for job in jobs if job["kind"] == kind]
        times = [job["response_s"] for job in mine if job["response_s"] is not None]
        codes: Counter[str] = Counter()
        for job in mine:
            codes.update(job["rejected_codes"])
        rows.append(
            {
                "kind": kind,
                "jobs": len(mine),
                "succeeded": sum(
                    job["status"] == "SUCCEEDED" and not job["late"] for job in mine
                ),
                "expired": sum(job["status"] == "EXPIRED" for job in mine),
                **{
                    name: sum(job[name] for job in mine)
                    for name in ("asked", "accepted", "used", "rejected")
                },
                "rejected_codes": dict(codes),
                "fallbacks": dict(
                    Counter(
                        job["fallback_reason"] for job in mine if job["fallback_reason"]
                    ),
                ),
                "response_median_s": statistics.median(times) if times else None,
                "response_p95_s": p95(times),
                "response_max_s": max(times, default=None),
            },
        )
    return rows


# ---------------------------------------------------------------------------
# Kịch bản.
# ---------------------------------------------------------------------------


def run() -> dict[str, Any]:
    last_job = OptimizationJob.objects.order_by("-pk").values_list("pk", flat=True)
    baseline = last_job.first() or 0
    ctx = make_context()
    checks = [check_yard("trước khi chạy")]
    trucks: list[gate_history._Truck] = []
    taken: set[int] = set()

    def arrive(truck: gate_history._Truck) -> None:
        gate_in(ctx, truck)
        trucks.append(truck)

    say("1. Xe hạ hàng (SINGLE), RTG chưa làm gì")
    for kind, cargo, count in DROPS:
        for _ in range(count):
            arrive(register_drop(ctx, kind, cargo))
            operations_history.drain_jobs(ctx)
    checks.append(check_yard("1. xe hạ hàng"))

    say("2. Xe lấy container bị đè (RESHUFFLE), RTG chưa dời")
    for _ in range(PICKUPS):
        arrive(register_buried_pickup(ctx, taken))
        operations_history.drain_jobs(ctx)
    checks.append(check_yard("2. đảo chuyển đã nhận, chưa dời"))

    say("3. Tàu dỡ (VESSEL_BATCH), xe vẫn vào cổng trong lúc giải lô")
    coming = [
        *(register_buried_pickup(ctx, taken) for _ in range(PICKUPS_DURING_BATCH)),
        *(
            register_drop(ctx, TransactionKind.EMPTY_DROP, "GP")
            for _ in range(EMPTIES_DURING_BATCH)
        ),
    ]
    plan_code = start_vessel_plan(ctx)
    for truck in coming:
        arrive(truck)
        worker_cycle(ctx)
    operations_history.drain_jobs(ctx)
    checks.append(check_yard("3. kế hoạch dỡ"))

    say("4. Duyệt kế hoạch, RTG làm hết lệnh, xe ra cổng")
    plan = VesselPlan.objects.get(code=plan_code)
    say(f"  {plan_code}: {plan.status}")
    dispatcher = operations_history._state(ctx).dispatcher
    operations_services.approve_vessel_plan(dispatcher, plan_code)
    operations_history.work_orders(ctx)
    for truck in trucks:
        gate_out(ctx, truck)
    trucks.clear()
    checks.append(check_yard("4. RTG làm xong"))

    say("5. Thêm xe sau khi bãi đã đổi")
    for _ in range(PICKUPS_AFTER):
        arrive(register_buried_pickup(ctx, taken))
        operations_history.drain_jobs(ctx)
    for _ in range(DROPS_AFTER):
        arrive(register_drop(ctx, TransactionKind.EXPORT_DROP, "GP"))
        operations_history.drain_jobs(ctx)
    operations_history.work_orders(ctx)
    for truck in trucks:
        gate_out(ctx, truck)
    checks.append(check_yard("5. xong"))
    return report(ctx, checks, baseline)


def report(
    ctx: RealTimeContext,
    checks: list[dict[str, Any]],
    baseline: int,
) -> dict[str, Any]:
    """Kết quả của các job tạo sau job `baseline`."""
    jobs = [
        job_record(job)
        for job in OptimizationJob.objects.filter(pk__gt=baseline).order_by("pk")
    ]
    rows = summary(jobs)
    # Vòng worker chạy cả trong lúc chờ nên hai bộ đếm này của luồng lịch sử thiếu job;
    # số đúng nằm ở `summary`.
    for partial in ("job_qua_han_dung_du_phong", "job_da_ap_dung"):
        ctx.counts.pop(partial, None)
    return {
        "started_at": ctx.start.isoformat(),
        "finished_at": ctx.now.isoformat(),
        "failures": failures(rows, checks),
        "summary": rows,
        "yard_checks": checks,
        "suspended": suspended_orders(),
        "counts": dict(ctx.counts),
        "jobs": jobs,
    }


def issue_key() -> str:
    dispatcher = identity_services.actor_of_username(
        operations_history.DISPATCHER_USERNAME,
    )
    assert dispatcher is not None  # Tài khoản của seed_demo.
    return identity_services.issue_api_key(dispatcher, ExtScope.OPTIMIZER).key


def main(argv: list[str]) -> None:
    database = settings.DATABASES["default"]["NAME"]
    if not database.startswith(DB_PREFIX):
        sys.exit(
            f"CSDL '{database}' không phải CSDL thử ({DB_PREFIX}…): không ghi gì. "
            "Chạy bash scripts/optimizer_trial.sh.",
        )
    if argv == ["key"]:
        sys.stdout.write(f"{issue_key()}\n")
        return
    if argv != ["run"]:
        sys.exit("Cách dùng: python -m tools.optimizer_trial key|run")
    result = run()
    sys.stdout.write(f"{json.dumps(result, ensure_ascii=False, indent=1)}\n")
    for row in result["summary"]:
        say(json.dumps(row, ensure_ascii=False))
    for reason in result["failures"]:
        say(f"KHÔNG ĐẠT: {reason}")
    if result["failures"]:
        sys.exit(1)
    say("ĐẠT SM-4")
