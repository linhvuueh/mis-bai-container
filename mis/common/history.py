"""Nạp lịch sử giả lập (story 8.7 phần B; lệnh `manage.py seed_demo --history N`).

Chỉ dùng trên CSDL mới: lệnh chạy dữ liệu mẫu (`seed_demo`) rồi dựng N ngày lịch sử
vận hành bằng luồng nghiệp vụ thật, nên CSDL phải rỗng (như `seed_demo`) và chưa có
lần nạp nào (`SimulationRun`). Phải dừng `worker-realtime` và `worker-tasks` khi chạy:
lệnh tự chạy vòng `worker-realtime` trong tiến trình, theo đồng hồ mô phỏng; worker
thật chạy theo giờ thật trên kết nối khác và sẽ xử lý sai các hàng mang giờ quá khứ.

Vòng mô phỏng (`run_history`), cả lệnh trong một `clock.simulation(start)`, `start` là
00:00 giờ Việt Nam của ngày (hôm nay - N):
1. `seed_demo` (vỏ `@entrypoint`, như lệnh không có `--history`) tại `start`;
2. `begin` của mọi luồng (`MIS_HISTORY_FLOWS`), rồi lặp từng giờ từ `start` (bước
   giờ; luồng tự xem giờ Việt Nam của bước, vd. ca 06:00 và 18:00): mỗi bước gọi
   `step` của mọi luồng theo thứ tự trong settings. Luồng dời đồng hồ bằng
   `HistoryContext.pause`/`advance_to` (vài giây tới vài phút mỗi thao tác, ngẫu nhiên
   theo `random.Random(RNG_SEED)`: cùng N, cùng quy mô, cùng giờ chạy thì cùng kết
   quả). Đồng hồ không bao giờ tới `limit` = giờ thật lúc bắt đầu lệnh - 1 giờ. Bước
   giờ cuối bắt đầu sớm nhất một bước trước `work_limit` = `limit` - `FINISH_RESERVE`,
   và luồng hỏi `has_time` (so với `work_limit`) trước khi bắt đầu việc mới: phần dự
   trữ cho việc đang dở của bước cuối (lần dời đồng hồ, job quá hạn) và cho bước 3,
   nên mốc giờ thật lúc chạy (vd. vài giây sau giờ chẵn) không làm lần nạp hỏng ở cuối.
   Hết mỗi ngày mô phỏng, lệnh in một dòng tiến độ (`progress`);
3. `finish` của mọi luồng (áp dụng nốt job, kiểm không còn job mở);
4. ghi `SimulationRun` `[start, giờ mô phỏng cuối + 1 giây)` kèm các đếm của luồng
   (`record_simulation_run`, vẫn dưới đồng hồ mô phỏng nên nhật ký cũng `simulated`).

Mỗi thao tác là một vỏ `@entrypoint` riêng (`@entrypoint` không lồng), nên không thể
làm cả lệnh trong một transaction: lỗi sau bước 1 để lại một phần lịch sử
(`PartialHistoryError`). Lần chạy sau tự từ chối vì CSDL không rỗng.

Mọi OperationEvent và AuditEntry ghi trong khối mô phỏng có `simulated = true` (cột
lấy từ setting phiên `mis.sim_now`, `common/clock.py`). Setting gắn với kết nối CSDL:
`HistoryContext.check_database_clock` kiểm sau mỗi vòng worker rằng kết nối vẫn đang
mô phỏng (vòng worker đóng kết nối sau một bước lỗi).

Việc dọn dữ liệu cá nhân theo hạn lưu (`gate.services.purge_personal_data`, ảnh chưa
xác nhận, file của BackgroundTask) coi lịch sử giả lập là cũ theo giờ mô phỏng và dọn
như dữ liệu cũ thật: hợp lý, vì lịch sử đó đại diện cho quá khứ.

`common` không import module nghiệp vụ (AD-4): luồng nằm ở `history.py` của từng
module, nạp theo chuỗi đường dẫn trong `MIS_HISTORY_FLOWS` (như `MIS_SEED_PARTS`); hàm
ghi nhật ký của `SimulationRun` là `MIS_HISTORY_AUDIT_RECORDER`
(`audit.services.record`).
"""

from __future__ import annotations

import math
import random
from collections import Counter
from dataclasses import dataclass
from dataclasses import field
from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from typing import TYPE_CHECKING
from typing import Any

from django.conf import settings
from django.db import connection
from django.utils.module_loading import import_string

from mis.common import clock
from mis.common import services
from mis.common import settle
from mis.common.actors import SYSTEM
from mis.common.entrypoint import entrypoint
from mis.common.models import SimulationRun

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import Sequence

    from mis.common.actors import Actor

DEFAULT_DAYS = 28
MIN_DAYS = 1
MAX_DAYS = 90
DEFAULT_SCALE = 1.0
# Seed của mọi lựa chọn ngẫu nhiên của các luồng.
RNG_SEED = 2026
# Đồng hồ mô phỏng dừng trước giờ thật lúc bắt đầu lệnh ít nhất chừng này.
REAL_TIME_MARGIN = timedelta(hours=1)
# Bước giờ của vòng mô phỏng.
STEP = timedelta(hours=1)
# Quy mô lớn nhất của `--history-scale` (quy mô 1 với 28 ngày mất khoảng 9 phút).
MAX_SCALE = 5.0
# Dự trữ trước `limit`: luồng chỉ bắt đầu việc mới trước `limit - FINISH_RESERVE`.
FINISH_RESERVE = timedelta(hours=1)


class HistoryError(Exception):
    """Một luồng không đi tiếp được (message tiếng Việt cho người chạy lệnh)."""


class HistoryAlreadyLoadedError(Exception):
    """CSDL đã có một lần nạp lịch sử giả lập (`SimulationRun`): không ghi gì."""


class PartialHistoryError(Exception):
    """Lỗi (hay Ctrl+C) sau khi dữ liệu mẫu đã ghi: CSDL có một phần lịch sử giả lập.
    `flow`: nhãn luồng (hay giai đoạn) đang chạy; `at`: giờ mô phỏng lúc dừng."""

    def __init__(
        self,
        cause: BaseException,
        *,
        flow: str | None = None,
        at: datetime | None = None,
    ) -> None:
        self.cause = cause
        self.flow = flow
        self.at = at
        super().__init__(str(cause) or type(cause).__name__)

    @property
    def where(self) -> str:
        """Chỗ dừng cho người chạy lệnh, vd. "luồng 'Cổng', giờ mô phỏng 14/11/2026
        17:56:03"."""
        pieces = []
        if self.flow:
            pieces.append(f"luồng '{self.flow}'")
        if self.at is not None:
            local = self.at.astimezone(services.shift_clock().tz)
            pieces.append(f"giờ mô phỏng {local:%d/%m/%Y %H:%M:%S}")
        return ", ".join(pieces)


@dataclass(slots=True)
class HistoryContext:
    """Trạng thái dùng chung của một lần nạp: đồng hồ mô phỏng, bộ ngẫu nhiên, quy mô,
    mốc dừng, các đếm (vào `SimulationRun.summary`), các dòng in thêm ra stdout và chỗ
    để mỗi luồng giữ trạng thái riêng (`state[tên module]`)."""

    sim: clock.Simulation
    rng: random.Random
    scale: float
    start: datetime
    limit: datetime
    work_limit: datetime
    counts: Counter[str] = field(default_factory=Counter)
    notes: list[str] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=dict)
    # Nhãn luồng (hay giai đoạn) đang chạy, cho `PartialHistoryError`.
    phase: str = "bắt đầu"

    @property
    def now(self) -> datetime:
        return self.sim.now

    def local(self, at: datetime | None = None) -> datetime:
        """`at` (mặc định giờ mô phỏng) theo giờ địa phương `MIS_TIME_ZONE`."""
        return (at or self.now).astimezone(services.shift_clock().tz)

    def advance_to(self, at: datetime) -> None:
        """Dời đồng hồ tới `at`; `at` không sau giờ hiện tại thì không làm gì. Không bao
        giờ tới `limit` (`HistoryError`: luồng đã không hỏi `has_time`)."""
        if at <= self.now:
            return
        if at >= self.limit:
            msg = (
                f"Đồng hồ mô phỏng sắp tới {at.isoformat()}, quá mốc dừng "
                f"{self.limit.isoformat()} (giờ thật - 1 giờ)."
            )
            raise HistoryError(msg)
        self.sim.set(at)

    def pause(self, low: float, high: float) -> None:
        """Dời đồng hồ một khoảng ngẫu nhiên từ `low` tới `high` giây."""
        seconds = self.rng.uniform(low, high)
        self.advance_to(self.now + timedelta(seconds=seconds))

    def has_time(self, needed: timedelta) -> bool:
        """Còn ít nhất `needed` trước mốc bắt đầu việc mới (`work_limit`)."""
        return self.now + needed < self.work_limit

    def scaled(self, base: float) -> int:
        """`base` nhân quy mô, làm tròn, ít nhất 1."""
        return max(1, round(base * self.scale))

    def count(self, key: str, amount: int = 1) -> None:
        self.counts[key] += amount

    def check_database_clock(self) -> None:
        """Kết nối CSDL vẫn mang setting mô phỏng (không bị đóng rồi mở lại giữa
        chừng); không thì `HistoryError`, vì mọi bản ghi sau đó sẽ mang giờ thật."""
        with connection.cursor() as cursor:
            cursor.execute("SELECT mis_simulated()")
            (simulated,) = cursor.fetchone()
        if not simulated:
            msg = (
                "Kết nối CSDL đã mất đồng hồ mô phỏng (kết nối bị đóng rồi mở lại sau "
                "một lỗi). Dừng để không ghi bản ghi mang giờ thật."
            )
            raise HistoryError(msg)


@dataclass(frozen=True, slots=True)
class HistoryFlow:
    """Các bước một module góp vào lần nạp (đặt trong `history.py` của module):
    - `begin(ctx)`: sau dữ liệu mẫu, tại `start` (vd. tài khoản giả lập);
    - `step(ctx, at)`: mỗi bước giờ, `at` là mốc của bước (giờ mô phỏng có thể đã qua
      mốc khi bước trước chạy lâu);
    - `finish(ctx)`: sau bước giờ cuối.
    Mỗi thao tác ghi gọi một vỏ `@entrypoint` của services, không ghi model trực tiếp.
    """

    label: str
    begin: Callable[[HistoryContext], None] | None = None
    step: Callable[[HistoryContext, datetime], None] | None = None
    finish: Callable[[HistoryContext], None] | None = None


@dataclass(frozen=True, slots=True)
class HistoryResult:
    seed: list[services.SeedResult]
    run: services.SimulationRunView
    counts: dict[str, int]
    notes: list[str]


def check_days(days: object) -> int:
    """Số ngày của `--history`: số nguyên từ `MIN_DAYS` tới `MAX_DAYS`; sai thì
    ValueError (câu tiếng Việt)."""
    try:
        value = int(str(days).strip())
    except ValueError:
        value = None
    if value is None or not MIN_DAYS <= value <= MAX_DAYS:
        msg = (
            f"--history phải là số nguyên từ {MIN_DAYS} đến {MAX_DAYS} "
            f"(số ngày lịch sử), nhận '{days}'."
        )
        raise ValueError(msg)
    return value


def check_scale(scale: object) -> float:
    """Quy mô của `--history-scale`: số thực > 0, không quá `MAX_SCALE`; sai thì
    ValueError."""
    try:
        value = float(str(scale).strip())
    except ValueError:
        value = math.nan
    if not (math.isfinite(value) and 0 < value <= MAX_SCALE):
        msg = (
            f"--history-scale phải là số thực lớn hơn 0 và không quá {MAX_SCALE:g}, "
            f"nhận '{scale}'."
        )
        raise ValueError(msg)
    return value


def flows() -> tuple[HistoryFlow, ...]:
    """Các luồng theo `MIS_HISTORY_FLOWS` (thứ tự trong settings). Đường dẫn không nạp
    được là ImportError; mục không phải `HistoryFlow` là TypeError."""
    loaded = []
    for path in settings.MIS_HISTORY_FLOWS:
        flow = import_string(path)
        if not isinstance(flow, HistoryFlow):
            msg = f"MIS_HISTORY_FLOWS có '{path}' không phải một HistoryFlow."
            raise TypeError(msg)
        loaded.append(flow)
    return tuple(loaded)


@entrypoint
def record_simulation_run(  # noqa: PLR0913 (đủ các phần của một lần nạp, gọi bằng tên)
    actor: Actor,
    *,
    started_at: datetime,
    ended_at: datetime,
    days: int,
    scale: float,
    summary: Mapping[str, Any],
) -> services.SimulationRunView:
    """Vỏ `@entrypoint` của `common.services.record_simulation_run_core`, với hàm ghi
    nhật ký `MIS_HISTORY_AUDIT_RECORDER` (`audit.services.record`; `common` không
    import `audit`, AD-4)."""
    return services.record_simulation_run_core(
        actor,
        started_at=started_at,
        ended_at=ended_at,
        days=days,
        scale=scale,
        summary=summary,
        record_audit=import_string(settings.MIS_HISTORY_AUDIT_RECORDER),
    )


def real_now() -> datetime:
    """Giờ thật lúc bắt đầu lệnh (test thay hàm này để chọn mốc, vd. sau giờ chẵn)."""
    return clock.now()


def _day_line(ctx: HistoryContext, day: date, before: Counter[str]) -> str:
    delta = ctx.counts - before
    done = ", ".join(f"{key} {value}" for key, value in sorted(delta.items()))
    return f"Xong ngày mô phỏng {day:%d/%m/%Y}: {done or 'không có việc'}."


def _run_flows(
    ctx: HistoryContext,
    history_flows: Sequence[HistoryFlow],
    progress: Callable[[str], None] | None,
) -> None:
    """Bước 2 và 3 của docstring module: `begin`, các bước giờ (bước cuối bắt đầu sớm
    nhất `STEP` trước `work_limit`), `finish`; dòng tiến độ hết mỗi ngày mô phỏng."""
    for flow in history_flows:
        ctx.phase = flow.label
        if flow.begin is not None:
            flow.begin(ctx)
    at = ctx.start
    day, before = ctx.local(at).date(), Counter(ctx.counts)
    while at + STEP <= ctx.work_limit:
        ctx.advance_to(at)
        if progress is not None and ctx.local(at).date() != day:
            progress(_day_line(ctx, day, before))
            day, before = ctx.local(at).date(), Counter(ctx.counts)
        for flow in history_flows:
            ctx.phase = flow.label
            if flow.step is not None:
                flow.step(ctx, at)
        at += STEP
    for flow in history_flows:
        ctx.phase = flow.label
        if flow.finish is not None:
            flow.finish(ctx)
    if progress is not None:
        progress(_day_line(ctx, day, before))


def history_start(real_now: datetime, days: int) -> datetime:
    """00:00 giờ địa phương (`MIS_TIME_ZONE`) của ngày (hôm nay - `days`)."""
    tz = services.shift_clock().tz
    day = real_now.astimezone(tz).date() - timedelta(days=days)
    return datetime.combine(day, time(0), tzinfo=tz)


def run_history(  # noqa: PLR0913 (các phần của một lần nạp, gọi bằng tên)
    *,
    days: int,
    scale: float,
    parts: Sequence[services.SeedPart],
    options: services.SeedOptions,
    history_flows: Sequence[HistoryFlow],
    actor: Actor = SYSTEM,
    progress: Callable[[str], None] | None = None,
) -> HistoryResult:
    """Một lần nạp (docstring module). Trước khi ghi gì: `days`, `scale` sai là
    ValueError; đã có `SimulationRun` là `HistoryAlreadyLoadedError`; CSDL không rỗng
    là `services.DatabaseNotEmptyError` (từ `seed_demo`). Lỗi sau khi dữ liệu mẫu đã
    ghi (cả Ctrl+C): `PartialHistoryError` kèm luồng và giờ mô phỏng lúc dừng.
    `progress` nhận một dòng tiến độ hết mỗi ngày mô phỏng."""
    days = check_days(days)
    scale = check_scale(scale)
    if SimulationRun.objects.exists():
        msg = "CSDL đã có một lần nạp lịch sử giả lập."
        raise HistoryAlreadyLoadedError(msg)
    started = real_now()
    start = history_start(started, days)
    limit = started - REAL_TIME_MARGIN
    work_limit = limit - FINISH_RESERVE
    # Story 8.6 phần A: nâng `transaction_timeout` lên giới hạn dài trên kết nối của
    # lệnh (kết nối riêng, không phải request web): dữ liệu mẫu là một transaction lớn,
    # các bước của luồng (vd. ghi cả lô của chuyến tàu) có thể vượt giới hạn thường trên
    # máy chậm, và một transaction bị ngắt làm hỏng cả lần nạp (`PartialHistoryError`).
    # Replay khoảng quá khứ trong lúc đang nạp không được cửa sổ ổn định bảo vệ (sự kiện
    # mang giờ mô phỏng): phần B từ chối replay khi đang có lần nạp. Trả lại khi xong.
    with settle.long_transaction_timeout(), clock.simulation(start) as sim:
        seed = services.seed_demo(actor, tuple(parts), options)
        ctx = HistoryContext(
            sim=sim,
            rng=random.Random(RNG_SEED),  # noqa: S311 (dữ liệu giả lập, không bảo mật)
            scale=scale,
            start=start,
            limit=limit,
            work_limit=work_limit,
        )
        try:
            _run_flows(ctx, history_flows, progress)
            ctx.phase = "ghi SimulationRun"
            ctx.check_database_clock()
            counts = dict(sorted(ctx.counts.items()))
            run = record_simulation_run(
                actor,
                started_at=start,
                ended_at=ctx.now + timedelta(seconds=1),
                days=days,
                scale=scale,
                summary=counts,
            )
        except (Exception, KeyboardInterrupt) as error:
            raise PartialHistoryError(error, flow=ctx.phase, at=ctx.now) from error
    return HistoryResult(seed=seed, run=run, counts=counts, notes=list(ctx.notes))
