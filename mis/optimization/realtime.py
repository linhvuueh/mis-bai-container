"""Vòng của tiến trình `worker-realtime` (AD-12, AD-13; FR-10, FR-24, NFR-11; story 5.2
phần B).

Lệnh `manage.py worker_realtime` gọi `run()`. Mỗi `MIS_REALTIME_POLL_SECONDS` giây một
vòng, mỗi bước một transaction ngắn riêng (vỏ `@entrypoint`):
1. đánh dấu job quá hạn thành `EXPIRED` (`services.expire_overdue_jobs`);
2. tính sẵn gợi ý dự phòng: job `SINGLE` còn mở, chủ thể đã đăng ký, chưa có gợi ý
   `FALLBACK` thì gọi `services.suggest_fallback(container, job_id=…)` cho từng
   container của `Applier.containers`. Mỗi tiến trình chỉ thử mỗi job một lần (tập id
   trong bộ nhớ, bỏ id của job không còn cần tính), nên job không còn ô không bị tính
   lại mỗi giây;
3. nhận quyền áp dụng một lô job đã ở trạng thái cuối (`services.lease_for_apply`,
   `SKIP LOCKED`);
4. áp dụng từng job qua `Applier.apply` của loại chủ thể (vỏ `@entrypoint` của module
   chủ thể, một transaction mỗi job). Lần nhận thứ `MIS_JOB_APPLY_MAX_ATTEMPTS` vẫn
   lỗi, hoặc job đã nhận quá số lần đó (bỏ cuộc lần trước lỗi), thì gọi
   `Applier.give_up` (retro Epic 5 A4): transaction riêng đánh dấu job đã áp dụng
   (`APPLY_FAILED`; job không còn hiện hành: `SUPERSEDED_JOB`). Lệnh cổng của lượt
   còn chờ: như không còn ô; kế hoạch thay thế đang mở: hủy như job không có kết
   quả; lệnh và kế hoạch khác: chỉ đánh dấu job. Job đã nhận quyền áp dụng
   N + `GIVE_UP_RETRIES` lần mà chưa áp dụng thì lần nhận đó bỏ hẳn job
   (`services.abandon_apply`: chỉ đánh dấu job `APPLY_ABANDONED`, không chạm chủ
   thể);
5. ghi heartbeat `worker-realtime` (`common.worker.beat`) ít nhất mỗi
   `MIS_WORKER_HEARTBEAT_SECONDS`, ngay trong vòng (không có thread nhịp): vòng treo thì
   heartbeat cũ đi và `/api/health` báo `STALE`. Ghi trước bước quét: bước quét chậm
   không làm heartbeat trễ;
6. quét định kỳ (story 6.5 phần A): mỗi hàm module chủ thể đăng ký (`register_sweep`)
   chạy khi tới hạn, mỗi `settings.<interval_setting>` giây của bước đó (đọc lại mỗi
   lần tới hạn) theo đồng hồ đơn điệu (lần đầu ngay vòng đầu). `operations` đăng ký
   bước phát hành lệnh xếp tàu bị giữ đã hết vướng (`MIS_HELD_RELEASE_SWEEP_SECONDS`;
   lưới an toàn của phản ứng gắn vào thao tác gốc). Hàm tự mở transaction (vỏ
   `@entrypoint`), trả số việc đã làm để ghi log; hàm lỗi thì ghi log, đi tiếp.
Một bước hay một job lỗi thì ghi log (`logger.exception`), bỏ kết nối có thể đã hỏng,
rồi đi tiếp; vòng không chết. Job áp dụng lỗi đã rollback (`applied_at` vẫn rỗng): vòng
sau nhận lại khi quyền áp dụng hết hạn, tới khi bỏ cuộc (bước 4).

`worker-realtime` không bao giờ nhận BackgroundTask (việc của `worker-tasks`).

Bảng điều phối theo `subject_kind`: module chủ thể đăng ký một `Applier` lúc khởi động
(`register`, trong `AppConfig.ready()`): `operations` đăng ký `ORDER` và `VESSEL_PLAN`
(story 6.2); `GATE_ORDER` (story 5.4) đăng ký qua `operations` từ `gate`.
`optimization` không import `operations` hay `gate` (AD-4): chiều gọi đi qua bảng này,
và qua bảng bước quét (`register_sweep`).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from dataclasses import field
from typing import TYPE_CHECKING

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import connection

from mis.common import worker
from mis.optimization import services
from mis.optimization.rules.job import SubjectKind

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Sequence

logger = logging.getLogger(__name__)

DEFAULT_NAME = "worker-realtime"
# Số job tối đa mỗi vòng ở bước tính sẵn và bước nhận quyền áp dụng.
BATCH_SIZE = 20
# `apply_result.outcome` khi `Applier.give_up` thật sự bỏ cuộc (giá trị chép từ
# `operations.ApplyOutcome`; `optimization` không import `operations`, AD-4): job còn
# hiện hành bị đánh dấu lỗi, hay kế hoạch thay thế đang mở bị hủy (`_fail_replacement`).
GAVE_UP_OUTCOMES = frozenset({"APPLY_FAILED", "REPLACEMENT_FAILED"})
# Số lần nhận quyền áp dụng thêm sau lần thứ `MIS_JOB_APPLY_MAX_ATTEMPTS` (N) trước khi
# bỏ hẳn job: đếm theo lần nhận (`apply_attempts`), không theo số lần `give_up` thật sự
# lỗi (worker chết giữa lease và `give_up` cũng tính). Các lần nhận N … N +
# GIVE_UP_RETRIES - 1 thử bỏ cuộc (`Applier.give_up`); job được nhận đúng N +
# GIVE_UP_RETRIES lần mà vẫn chưa áp dụng thì lần đó bỏ hẳn (`services.abandon_apply`),
# job ra khỏi hàng lease.
GIVE_UP_RETRIES = 3
# `apply_result.outcome` của job bị bỏ hẳn: chỉ đánh dấu job, chủ thể giữ nguyên.
ABANDONED_OUTCOME = services.APPLY_ABANDONED
# Setting thời gian của vòng; số không dương thì worker dừng lúc khởi động (cùng
# setting chu kỳ của các bước quét đã đăng ký, `check_settings`).
TIMING_SETTINGS = (
    "MIS_REALTIME_POLL_SECONDS",
    "MIS_JOB_APPLY_LEASE_SECONDS",
    "MIS_WORKER_HEARTBEAT_SECONDS",
    "MIS_JOB_APPLY_MAX_ATTEMPTS",
)


# ------------------------------------------------------------------------------------
# Bảng điều phối theo `subject_kind`.
# ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Applier:
    """Cách áp dụng job của một loại chủ thể.

    - `containers(subject_id)`: id các container cần xếp của chủ thể (đọc, không khóa;
      rỗng khi chủ thể không có), cho bước tính sẵn gợi ý dự phòng.
    - `apply(job_id, subject_id)`: vỏ `@entrypoint` áp dụng kết quả của job lên chủ thể
      trong transaction riêng (khóa chủ thể, `services.lock_for_apply`, ghi, rồi
      `services.mark_applied`).
    - `give_up(job_id, subject_id)`: vỏ `@entrypoint` bỏ cuộc với job áp dụng lỗi quá
      `MIS_JOB_APPLY_MAX_ATTEMPTS` lần (retro Epic 5 A4), transaction riêng: khóa chủ
      thể rồi job theo thứ tự khóa toàn cục, kiểm lại `applied_at` trong khóa (đã áp
      dụng thì không ghi gì: trả None), `services.mark_applied`, trả kết quả có
      `outcome` (`GAVE_UP_OUTCOMES` khi thật sự bỏ cuộc; `SUPERSEDED_JOB` khi job không
      còn hiện hành).
    """

    containers: Callable[[int], Sequence[int]]
    apply: Callable[[int, int], object]
    give_up: Callable[[int, int], object]


_APPLIERS: dict[SubjectKind, Applier] = {}


def register(subject_kind: SubjectKind, applier: Applier) -> None:
    """Đăng ký cách áp dụng job cho một loại chủ thể (gọi trong `AppConfig.ready()`).
    Đăng ký lại đúng cách cũ (Django có thể gọi `ready()` hai lần) thì bỏ qua; loại đã
    có cách áp dụng khác là ValueError."""
    kind = SubjectKind(subject_kind)
    existing = _APPLIERS.get(kind)
    if existing == applier:
        return
    if existing is not None:
        msg = f"Loại chủ thể {kind} đã có cách áp dụng job khác."
        raise ValueError(msg)
    _APPLIERS[kind] = applier


def applier_for(subject_kind: SubjectKind) -> Applier | None:
    """Cách áp dụng của loại chủ thể; None khi chưa đăng ký."""
    return _APPLIERS.get(SubjectKind(subject_kind))


def registered_kinds() -> tuple[SubjectKind, ...]:
    """Các loại chủ thể đã đăng ký: vòng chỉ tính sẵn, áp dụng job của các loại này."""
    return tuple(sorted(_APPLIERS))


# ------------------------------------------------------------------------------------
# Bước quét định kỳ (story 6.5 phần A).
# ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Sweep:
    """Một bước quét: hàm và tên setting chu kỳ (giây) của nó."""

    fn: Callable[[], object]
    interval_setting: str


_SWEEPS: dict[str, Sweep] = {}


def register_sweep(name: str, fn: Callable[[], object], interval_setting: str) -> None:
    """Đăng ký một bước quét định kỳ (gọi trong `AppConfig.ready()`): `fn()` không
    tham số, tự mở transaction, trả số việc đã làm (ghi log khi khác 0); chạy mỗi
    `settings.<interval_setting>` giây (đọc lại mỗi lần tới hạn; không dương thì
    `check_settings` dừng worker). Đăng ký lại đúng hàm và setting cũ thì bỏ qua; tên
    đã có cách khác là ValueError."""
    sweep = Sweep(fn=fn, interval_setting=interval_setting)
    existing = _SWEEPS.get(name)
    if existing == sweep:
        return
    if existing is not None:
        msg = f"Bước quét {name} đã có hàm khác."
        raise ValueError(msg)
    _SWEEPS[name] = sweep


def registered_sweeps() -> tuple[str, ...]:
    """Tên các bước quét đã đăng ký, theo thứ tự chạy (tên tăng)."""
    return tuple(sorted(_SWEEPS))


# ------------------------------------------------------------------------------------
# Vòng worker.
# ------------------------------------------------------------------------------------


def check_settings() -> None:
    """Dừng worker khi một setting thời gian của vòng (`TIMING_SETTINGS`, setting chu
    kỳ của các bước quét đã đăng ký) không dương."""
    names = dict.fromkeys(
        [*TIMING_SETTINGS, *(sweep.interval_setting for sweep in _SWEEPS.values())],
    )
    problems = [
        f"{name} phải dương (đang là {getattr(settings, name)!r})."
        for name in names
        if not getattr(settings, name) > 0
    ]
    if problems:
        raise ImproperlyConfigured(" ".join(problems))


def _drop_connection() -> None:
    """Bỏ kết nối CSDL có thể đã hỏng sau một lỗi; câu lệnh sau mở kết nối mới.

    Đang trong một atomic (chỉ xảy ra khi test bọc cả vòng trong transaction của
    pytest-django) thì giữ kết nối: đóng giữa transaction làm mất cả transaction đó."""
    if not connection.in_atomic_block:
        connection.close()


@dataclass(slots=True)
class Cycle:
    """Việc của một vòng: id job vừa `EXPIRED`, vừa được ghi gợi ý dự phòng tính sẵn,
    vừa áp dụng xong (kể cả lần gọi không phải ghi gì vì job đã áp dụng), áp dụng lỗi,
    vừa bỏ cuộc (`give_up` chạy xong, kể cả lần không ghi gì vì job đã áp dụng),
    vừa bị bỏ hẳn (đã nhận quyền áp dụng N + `GIVE_UP_RETRIES` lần mà chưa áp dụng;
    không kể job đã áp dụng ở nơi khác); kết quả của các bước quét vừa chạy (tên →
    giá trị trả về) và tên bước quét lỗi; vòng có ghi heartbeat không; số bước lỗi."""

    expired: list[int] = field(default_factory=list)
    precomputed: list[int] = field(default_factory=list)
    applied: list[int] = field(default_factory=list)
    failed: list[int] = field(default_factory=list)
    gave_up: list[int] = field(default_factory=list)
    abandoned: list[int] = field(default_factory=list)
    swept: dict[str, object] = field(default_factory=dict)
    sweep_failed: list[str] = field(default_factory=list)
    beat: bool = False
    step_errors: int = 0


@dataclass(slots=True)
class Totals:
    """Cộng dồn qua các vòng của một lần `run()`."""

    cycles: int = 0
    expired: int = 0
    precomputed: int = 0
    applied: int = 0
    failed: int = 0
    gave_up: int = 0
    abandoned: int = 0

    def add(self, cycle: Cycle) -> None:
        self.cycles += 1
        self.expired += len(cycle.expired)
        self.precomputed += len(cycle.precomputed)
        self.applied += len(cycle.applied)
        self.failed += len(cycle.failed)
        self.gave_up += len(cycle.gave_up)
        self.abandoned += len(cycle.abandoned)


class Loop:
    """Trạng thái trong bộ nhớ của một tiến trình `worker-realtime`: tên heartbeat, các
    job đã thử tính sẵn, lần ghi heartbeat gần nhất và lần tới hạn của từng bước quét
    (đồng hồ đơn điệu)."""

    def __init__(self, name: str, instance: str) -> None:
        self.name = name
        self.instance = instance
        self.attempted: set[int] = set()
        self.last_beat: float | None = None
        self.next_sweep: dict[str, float] = {}

    def cycle(self) -> Cycle:
        """Một vòng (docstring module), các bước theo thứ tự; bước lỗi không chặn bước
        sau."""
        cycle = Cycle()
        self._step(cycle, "đánh dấu job quá hạn", lambda: self._expire(cycle))
        self._step(cycle, "tính sẵn gợi ý dự phòng", lambda: self._precompute(cycle))
        self._step(cycle, "áp dụng job", lambda: self._apply(cycle))
        self._step(cycle, "ghi heartbeat", lambda: self._beat(cycle))
        self._step(cycle, "quét định kỳ", lambda: self._sweep(cycle))
        return cycle

    def _step(self, cycle: Cycle, label: str, body: Callable[[], None]) -> None:
        try:
            body()
        except Exception:
            cycle.step_errors += 1
            logger.exception("%s: bước %s gặp lỗi, đi tiếp.", self.instance, label)
            _drop_connection()

    def _expire(self, cycle: Cycle) -> None:
        cycle.expired = [job.id for job in services.expire_overdue_jobs()]

    def _precompute(self, cycle: Cycle) -> None:
        kinds = registered_kinds()
        if not kinds:
            return
        pending = services.jobs_needing_fallback(kinds)
        # Job không còn cần tính (đã xong, đã có gợi ý) thì bỏ khỏi tập đã thử.
        self.attempted &= {job.id for job in pending}
        todo = [job for job in pending if job.id not in self.attempted][:BATCH_SIZE]
        for job in todo:
            self.attempted.add(job.id)
            applier = applier_for(job.subject_kind)
            if applier is None:
                continue
            try:
                written = [
                    services.suggest_fallback(container_id, job_id=job.id)
                    for container_id in applier.containers(job.subject_id)
                ]
            except Exception:
                logger.exception(
                    "%s: không tính sẵn được gợi ý dự phòng cho job %s.",
                    self.instance,
                    job.code,
                )
                _drop_connection()
                continue
            # Không còn ô (None): không ghi gì, job không được thử lại ở tiến trình này.
            if any(suggestion is not None for suggestion in written):
                cycle.precomputed.append(job.id)

    def _apply(self, cycle: Cycle) -> None:
        kinds = registered_kinds()
        if not kinds:
            return
        max_attempts = settings.MIS_JOB_APPLY_MAX_ATTEMPTS
        for job in services.lease_for_apply(kinds, BATCH_SIZE):
            applier = applier_for(job.subject_kind)
            if applier is None:
                continue
            # Lần bỏ cuộc trước lỗi: chỉ thử bỏ cuộc lại, không áp dụng nữa; đã nhận
            # N + `GIVE_UP_RETRIES` lần thì bỏ hẳn.
            if job.apply_attempts > max_attempts:
                if job.apply_attempts >= max_attempts + GIVE_UP_RETRIES:
                    self._abandon(cycle, job)
                else:
                    self._give_up(cycle, applier, job)
                continue
            try:
                applier.apply(job.id, job.subject_id)
            except Exception:
                logger.exception(
                    "%s: áp dụng job %s (%s %s) lỗi lần %s/%s.",
                    self.instance,
                    job.code,
                    job.subject_kind,
                    job.subject_id,
                    job.apply_attempts,
                    max_attempts,
                )
                _drop_connection()
                cycle.failed.append(job.id)
                if job.apply_attempts == max_attempts:
                    self._give_up(cycle, applier, job)
                continue
            cycle.applied.append(job.id)

    def _give_up(
        self,
        cycle: Cycle,
        applier: Applier,
        job: services.JobState,
    ) -> None:
        """Bỏ cuộc với job áp dụng lỗi quá số lần (retro Epic 5 A4): `Applier.give_up`
        trong transaction riêng. Lỗi thì ghi log; vòng sau (khi hết quyền áp dụng) thử
        bỏ cuộc lại, tới lần nhận N + `GIVE_UP_RETRIES` thì bỏ hẳn job (`_abandon`).
        Kết quả None (job đã áp dụng ở nơi khác) hay outcome ngoài `GAVE_UP_OUTCOMES`
        (vd. `SUPERSEDED_JOB`: job không còn hiện hành): ghi log info, không tính là
        bỏ cuộc."""
        try:
            result = applier.give_up(job.id, job.subject_id)
        except Exception:
            logger.exception(
                "%s: bỏ cuộc với job %s (%s %s) lỗi, thử lại khi hết quyền áp dụng.",
                self.instance,
                job.code,
                job.subject_kind,
                job.subject_id,
            )
            _drop_connection()
            return
        outcome = getattr(result, "outcome", None)
        if outcome not in GAVE_UP_OUTCOMES:
            logger.info(
                "%s: job %s (%s %s) không bỏ cuộc: %s.",
                self.instance,
                job.code,
                job.subject_kind,
                job.subject_id,
                "đã áp dụng" if result is None else outcome,
            )
            return
        logger.error(
            "%s: job %s (%s %s) áp dụng lỗi %s lần, đã bỏ cuộc (%s).",
            self.instance,
            job.code,
            job.subject_kind,
            job.subject_id,
            job.apply_attempts,
            outcome,
        )
        cycle.gave_up.append(job.id)

    def _abandon(self, cycle: Cycle, job: services.JobState) -> None:
        """Bỏ hẳn job đã nhận quyền áp dụng N + `GIVE_UP_RETRIES` lần mà chưa áp dụng
        (retro Epic 5 A4, mục hoãn): `services.abandon_apply` trong transaction riêng
        chỉ đánh dấu job `APPLY_ABANDONED` (chủ thể giữ nguyên), job ra khỏi hàng lease.
        Job đã áp dụng ở nơi khác: không ghi gì, ghi log info. Lỗi thì ghi log; vòng
        sau (khi hết quyền áp dụng) thử lại."""
        try:
            abandoned = services.abandon_apply(job.id)
        except Exception:
            logger.exception(
                "%s: bỏ hẳn job %s (%s %s) lỗi, thử lại khi hết quyền áp dụng.",
                self.instance,
                job.code,
                job.subject_kind,
                job.subject_id,
            )
            _drop_connection()
            return
        if not abandoned:
            logger.info(
                "%s: job %s (%s %s) không bỏ hẳn: đã áp dụng.",
                self.instance,
                job.code,
                job.subject_kind,
                job.subject_id,
            )
            return
        logger.error(
            "%s: job %s (%s %s) đã nhận quyền áp dụng %s lần mà chưa áp dụng được, "
            "đã bỏ hẳn (%s); chủ thể giữ nguyên, cần xử lý tay.",
            self.instance,
            job.code,
            job.subject_kind,
            job.subject_id,
            job.apply_attempts,
            ABANDONED_OUTCOME,
        )
        cycle.abandoned.append(job.id)

    def _sweep(self, cycle: Cycle) -> None:
        for name in registered_sweeps():
            now = time.monotonic()
            due = self.next_sweep.get(name)
            if due is not None and now < due:
                continue
            sweep = _SWEEPS[name]
            self.next_sweep[name] = now + getattr(settings, sweep.interval_setting)
            try:
                result = sweep.fn()
            except Exception:
                logger.exception(
                    "%s: bước quét %s lỗi, thử lại ở lần tới hạn sau.",
                    self.instance,
                    name,
                )
                _drop_connection()
                cycle.sweep_failed.append(name)
                continue
            cycle.swept[name] = result
            if result:
                logger.info("%s: bước quét %s: %s.", self.instance, name, result)

    def _beat(self, cycle: Cycle) -> None:
        now = time.monotonic()
        due = (
            self.last_beat is None
            or now - self.last_beat >= settings.MIS_WORKER_HEARTBEAT_SECONDS
        )
        if not due:
            return
        worker.beat(self.name, self.instance)
        self.last_beat = now
        cycle.beat = True


def run(
    name: str = DEFAULT_NAME,
    *,
    once: bool = False,
    stop: worker.StopFlag | None = None,
) -> Totals:
    """Vòng `worker-realtime` (docstring module); trả số vòng và số job đã xử lý.

    `once`: chạy một vòng rồi dừng. `stop`: đặt cờ thì dừng sau vòng đang chạy (lệnh
    đặt cờ khi nhận SIGTERM/SIGINT). Setting thời gian không dương:
    `ImproperlyConfigured`.
    """
    check_settings()
    stop = stop or worker.StopFlag()
    loop = Loop(name, worker.instance_name(name))
    totals = Totals()
    logger.info("%s bắt đầu.", loop.instance)
    try:
        while not stop.is_set():
            started = time.monotonic()
            totals.add(loop.cycle())
            if once:
                break
            elapsed = time.monotonic() - started
            stop.wait(max(0.0, settings.MIS_REALTIME_POLL_SECONDS - elapsed))
    finally:
        logger.info(
            "%s dừng sau %s vòng, áp dụng %s job, bỏ hẳn %s job.",
            loop.instance,
            totals.cycles,
            totals.applied,
            totals.abandoned,
        )
    return totals
