"""Lớp services của `common` (AD-2, AD-28).

Transaction, khóa, nạp dữ liệu, gọi rules, ghi ORM.

`clean_reason` (story 3.4 phần A, chuyển từ `gate.services`): lý do bắt buộc của thao
tác ghi (từ chối giao dịch, đổi cờ hải quan, gỡ cảnh báo), báo lỗi bằng `DomainError`.

`shift_clock` (story 4.1 phần A): cấu hình ca làm việc đọc từ setting, cho các hàm của
`common.rules.shifts`.

`record_simulation_run_core`, `simulation_windows` (story 8.7 phần A): ghi và đọc các
lần nạp lịch sử giả lập (`SimulationRun`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from datetime import time
from typing import TYPE_CHECKING
from typing import Any
from typing import Protocol
from zoneinfo import ZoneInfo
from zoneinfo import ZoneInfoNotFoundError

from django.conf import settings
from django.contrib.auth import SESSION_KEY
from django.contrib.sessions.models import Session
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.db.models import Max
from django.utils import timezone

from mis.common import clock
from mis.common.entrypoint import entrypoint
from mis.common.entrypoint import require_transaction
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.models import SimulationRun
from mis.common.models import WorkerHeartbeat
from mis.common.rules import reason as reason_rules
from mis.common.rules import shifts as shift_rules
from mis.common.rules.sessions import is_session_expired
from mis.common.rules.sessions import session_expires_at
from mis.common.rules.tasks import is_stale

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import Sequence

    from django.contrib.sessions.backends.base import SessionBase

    from mis.common.actors import Actor


@dataclass(frozen=True, slots=True)
class Meta:
    """Cấu hình runtime SPA đọc một lần lúc khởi động (AD-19, AD-27)."""

    server_now: datetime
    session_idle_timeout_seconds: int
    session_expiry_warning_seconds: int
    # Màn hiện trường gửi heartbeat gia hạn phiên tối đa một lần mỗi chừng này giây.
    session_heartbeat_interval_seconds: int
    # Luật mật khẩu mới hiện trên màn hình (story 1.3).
    password_min_length: int
    # Cut-off còn ≤ chừng này giờ thì màn Tàu/chuyến cảnh báo (story 2.3).
    cutoff_warning_hours: int
    # Giới hạn file import của màn D8 (story 2.10 phần B).
    import_max_rows: int
    import_max_bytes: int
    # Ngưỡng VGM (FR-05) và số ngày tối đa của ngày dự kiến giao dịch cổng (story 3.1).
    max_vgm_kg: int
    transaction_max_days_ahead: int
    # Hạn của job tối ưu theo loại, giây tính từ lúc tạo (story 5.2 phần A).
    job_deadline_single_seconds: int
    job_deadline_reshuffle_seconds: int
    job_deadline_vessel_batch_seconds: int
    # Dung lượng tối đa của một ảnh gate tải lên (story 5.3 phần A).
    gate_photo_max_bytes: int
    # Hạn lưu dữ liệu cá nhân của lượt xe và của ảnh chưa xác nhận (story 5.10 phần A),
    # nêu trên trang "Chính sách dữ liệu cá nhân".
    gate_personal_data_retention_days: int
    gate_photo_unconfirmed_ttl_hours: int
    # Kênh hỗ trợ khách hàng (footer landing, trang chính sách); None khi chưa đặt.
    support_phone: str | None
    support_email: str | None
    support_contact_assumed: bool
    # Nút "Hoàn tác" ở cabin hiện chừng này giây sau "Hoàn thành" (story 4.11, UX-DR36);
    # nhỏ hơn cửa sổ hoàn tác của server (MIS_UNDO_WINDOW_SECONDS).
    cabin_undo_seconds: int
    # Nút "Hoàn tác" ở G3 hiện chừng này giây sau gate-in thành công (story 5.11);
    # nhỏ hơn MIS_UNDO_WINDOW_SECONDS.
    gate_undo_seconds: int


def _optional_text(value: str | None) -> str | None:
    """Chuỗi cấu hình đã bỏ khoảng trắng hai đầu; rỗng thì None."""
    return (value or "").strip() or None


def get_meta() -> Meta:
    """Chỉ đọc, không ghi gì nên không cần transaction."""
    return Meta(
        server_now=clock.now(),
        session_idle_timeout_seconds=settings.SESSION_IDLE_TIMEOUT_SECONDS,
        session_expiry_warning_seconds=settings.SESSION_EXPIRY_WARNING_SECONDS,
        session_heartbeat_interval_seconds=settings.SESSION_HEARTBEAT_INTERVAL_SECONDS,
        password_min_length=settings.PASSWORD_MIN_LENGTH,
        cutoff_warning_hours=settings.MIS_CUTOFF_WARNING_HOURS,
        import_max_rows=settings.MIS_IMPORT_MAX_ROWS,
        import_max_bytes=settings.MIS_IMPORT_MAX_BYTES,
        max_vgm_kg=settings.MIS_MAX_VGM_KG,
        transaction_max_days_ahead=settings.MIS_TRANSACTION_MAX_DAYS_AHEAD,
        job_deadline_single_seconds=settings.MIS_JOB_DEADLINE_SINGLE_SECONDS,
        job_deadline_reshuffle_seconds=settings.MIS_JOB_DEADLINE_RESHUFFLE_SECONDS,
        job_deadline_vessel_batch_seconds=settings.MIS_JOB_DEADLINE_VESSEL_BATCH_SECONDS,
        gate_photo_max_bytes=settings.MIS_GATE_PHOTO_MAX_BYTES,
        gate_personal_data_retention_days=settings.MIS_GATE_PERSONAL_DATA_RETENTION_DAYS,
        gate_photo_unconfirmed_ttl_hours=settings.MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS,
        support_phone=_optional_text(settings.MIS_SUPPORT_PHONE),
        support_email=_optional_text(settings.MIS_SUPPORT_EMAIL),
        support_contact_assumed=bool(settings.MIS_SUPPORT_CONTACT_ASSUMED),
        cabin_undo_seconds=settings.MIS_CABIN_UNDO_SECONDS,
        gate_undo_seconds=settings.MIS_GATE_UNDO_SECONDS,
    )


# ------------------------------------------------------------------------------------
# Giám sát worker (AD-12, story 2.10 phần A): GET /api/health báo tuổi heartbeat của
# mỗi worker trong MIS_EXPECTED_WORKERS. Heartbeat do tiến trình worker ghi
# (mis/common/worker.py `beat`), theo giờ câu lệnh của CSDL (`mis_statement_now()`);
# tuổi cũng tính theo giờ đó.
# ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WorkerHealth:
    name: str
    # Heartbeat mới nhất của mọi tiến trình mang tên này; None khi chưa từng ghi.
    last_beat_at: datetime | None
    age_seconds: float | None
    stale: bool


@dataclass(frozen=True, slots=True)
class Health:
    # OK khi mọi worker còn tươi, STALE khi có worker quá ngưỡng hoặc chưa từng ghi.
    status: str
    server_now: datetime
    workers: list[WorkerHealth]

    @property
    def healthy(self) -> bool:
        return self.status == HEALTH_OK


HEALTH_OK = "OK"
HEALTH_STALE = "STALE"


def _database_now() -> datetime:
    with connection.cursor() as cursor:
        cursor.execute("SELECT mis_statement_now()")
        (now,) = cursor.fetchone()
    return now


def get_health() -> Health:
    """Chỉ đọc, không cần transaction. Chạy nhiều tiến trình cùng tên (vd. hai bản
    `worker-tasks`) thì lấy heartbeat mới nhất của tên đó."""
    expected = tuple(settings.MIS_EXPECTED_WORKERS)
    latest = dict(
        WorkerHeartbeat.objects.filter(name__in=expected)
        .values("name")
        .annotate(last=Max("beat_at"))
        .values_list("name", "last"),
    )
    now = _database_now()
    workers = []
    for name in expected:
        last = latest.get(name)
        age = None if last is None else round(max((now - last).total_seconds(), 0), 1)
        workers.append(
            WorkerHealth(
                name=name,
                last_beat_at=last,
                age_seconds=age,
                stale=is_stale(age, settings.MIS_WORKER_STALE_SECONDS),
            ),
        )
    status = HEALTH_STALE if any(worker.stale for worker in workers) else HEALTH_OK
    return Health(status=status, server_now=now, workers=workers)


# ------------------------------------------------------------------------------------
# Phiên đăng nhập (AD-17): máy chủ tự đo thời gian không hoạt động bằng một mốc lưu
# trong phiên Django, không đổi thời hạn cookie. Mốc được ghi khi đăng nhập, ở mỗi
# request thường (SessionActivityMiddleware) và khi gia hạn; request poll không ghi.
# Phiên Django tự lưu xuống CSDL ở cuối request (SessionMiddleware), nên các hàm dưới
# không mở transaction.
# ------------------------------------------------------------------------------------

# Khóa trong phiên Django: mốc hoạt động cuối, giây epoch UTC (số thực, JSON được).
SESSION_ACTIVITY_KEY = "_mis_last_activity"


@dataclass(frozen=True, slots=True)
class SessionStatus:
    """Hạn của phiên hiện tại cho bộ theo dõi phiên của SPA."""

    expires_at: datetime
    server_now: datetime


def last_activity(session: SessionBase) -> datetime | None:
    """Mốc hoạt động cuối; None khi phiên chưa có mốc (phiên tạo trước story 1.5,
    SessionActivityMiddleware ghi mốc ở request đầu tiên thấy nó)."""
    value = session.get(SESSION_ACTIVITY_KEY)
    if not isinstance(value, int | float):
        return None
    return datetime.fromtimestamp(value, tz=UTC)


def record_activity(session: SessionBase, now: datetime | None = None) -> datetime:
    """Ghi mốc hoạt động (đăng nhập, request thường, gia hạn); trả mốc vừa ghi."""
    moment = now if now is not None else clock.now()
    session[SESSION_ACTIVITY_KEY] = moment.timestamp()
    return moment


def is_expired(session: SessionBase, now: datetime | None = None) -> bool:
    """Phiên đã quá thời hạn không hoạt động. Phiên chưa có mốc thì chưa hết (middleware
    ghi mốc ngay ở request này)."""
    last = last_activity(session)
    if last is None:
        return False
    return is_session_expired(
        last,
        now if now is not None else clock.now(),
        settings.SESSION_IDLE_TIMEOUT_SECONDS,
    )


def _status(last: datetime, now: datetime) -> SessionStatus:
    return SessionStatus(
        expires_at=session_expires_at(last, settings.SESSION_IDLE_TIMEOUT_SECONDS),
        server_now=now,
    )


def get_session_status(session: SessionBase) -> SessionStatus:
    """Hạn phiên, không gia hạn. Phiên chưa có mốc thì tính như vừa hoạt động."""
    now = clock.now()
    return _status(last_activity(session) or now, now)


def extend_session(session: SessionBase) -> SessionStatus:
    """Nút "Gia hạn" và heartbeat màn hiện trường: ghi mốc hoạt động rồi trả hạn mới."""
    now = record_activity(session)
    return _status(now, now)


def end_user_sessions(user_id: int) -> int:
    """Xóa mọi phiên đăng nhập còn hạn của một người dùng; trả số phiên đã xóa.

    Dùng khi khóa tài khoản hay đặt lại mật khẩu (FR-23): request tiếp theo mang cookie
    của phiên đã xóa là chưa đăng nhập (401 `NOT_AUTHENTICATED`); mở khóa sau đó cũng
    không làm phiên cũ sống lại. Chạy trong transaction của `@entrypoint`: thao tác bị
    từ chối thì phiên còn nguyên.

    Phiên nằm trong bảng `django_session` (SESSION_ENGINE mặc định `db`; engine có cache
    sẽ còn giữ phiên đã xóa). Dữ liệu phiên đã mã hóa, không lọc được bằng SQL, nên
    giải mã từng phiên còn hạn để tìm id người dùng (`SESSION_KEY` của Django).
    """
    require_transaction()
    owner = str(user_id)
    keys = [
        session.session_key
        for session in Session.objects.filter(expire_date__gt=clock.now()).iterator()
        if session.get_decoded().get(SESSION_KEY) == owner
    ]
    deleted, _ = Session.objects.filter(session_key__in=keys).delete()
    return deleted


# ------------------------------------------------------------------------------------
# Ca làm việc (story 4.1 phần A): cấu hình ca đọc từ setting cho `common.rules.shifts`.
# ------------------------------------------------------------------------------------


def shift_clock() -> shift_rules.ShiftClock:
    """Cấu hình ca từ ba setting `MIS_TIME_ZONE`, `MIS_DAY_SHIFT_START`,
    `MIS_NIGHT_SHIFT_START` (giờ "HH:MM"). Setting sai (múi giờ lạ, giờ sai dạng, ca
    ngày không trước ca đêm) là `ImproperlyConfigured`."""
    try:
        return shift_rules.ShiftClock(
            tz=ZoneInfo(settings.MIS_TIME_ZONE),
            day_start=time.fromisoformat(settings.MIS_DAY_SHIFT_START),
            night_start=time.fromisoformat(settings.MIS_NIGHT_SHIFT_START),
        )
    except (TypeError, ValueError, ZoneInfoNotFoundError) as error:
        msg = f"Cấu hình ca làm việc sai (MIS_TIME_ZONE, MIS_*_SHIFT_START): {error}"
        raise ImproperlyConfigured(msg) from error


# ------------------------------------------------------------------------------------
# Lý do bắt buộc của thao tác ghi (story 3.2, dùng chung từ story 3.4 phần A).
# ------------------------------------------------------------------------------------


def clean_reason(reason: str | None) -> str:
    """Lý do đã chuẩn hóa (`common.rules.reason`). Thiếu, rỗng hay chỉ có khoảng
    trắng: 422 `REASON_REQUIRED` ở trường `reason`; quá 500 ký tự hay có ký tự NUL:
    422 `VALIDATION_ERROR` ở trường `reason`. Không đọc CSDL: services gọi trước khi
    khóa."""
    reason = reason_rules.normalize_reason(reason)
    if not reason:
        raise DomainError(
            ErrorCode.REASON_REQUIRED,
            fields={reason_rules.REASON: [ERROR_MESSAGES[ErrorCode.REASON_REQUIRED]]},
        )
    if errors := reason_rules.check_reason(reason):
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields={reason_rules.REASON: errors},
        )
    return reason


# ------------------------------------------------------------------------------------
# Dữ liệu mẫu (lệnh `manage.py seed_demo`, FR-23; story 1.9). Mỗi module góp một hay
# nhiều "phần dữ liệu" (`SeedPart`) đặt trong chính module đó (vd. `identity/seed.py`);
# `config/settings/base.py` liệt kê các phần theo thứ tự ở `MIS_SEED_PARTS` (chuỗi
# đường dẫn, như config ghép router), nên `common` không import module nào. Epic sau
# thêm phần mới vào cuối danh sách, không sửa phần cũ.
# ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SeedOptions:
    """Giá trị lệnh truyền cho mọi phần dữ liệu."""

    # Mật khẩu chung của các tài khoản demo (MIS_DEMO_PASSWORD). Không vào repr, để
    # không lọt vào log hay traceback.
    demo_password: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class SeedPart:
    """Một phần dữ liệu mẫu.

    - `existing_data()`: dữ liệu của phần này đã có trong CSDL, mỗi mục một câu tiếng
      Việt; rỗng là chưa có. Chỉ đọc.
    - `write(actor, options)`: ghi dữ liệu của phần này bằng hàm lõi của services
      (đang ở trong transaction của `seed_demo`, không gọi vỏ `@entrypoint`); trả mỗi
      mục đã tạo một câu ngắn để lệnh in ra (không mật khẩu).
    """

    label: str
    existing_data: Callable[[], Sequence[str]]
    write: Callable[[Actor, SeedOptions], Sequence[str]]


@dataclass(frozen=True, slots=True)
class SeedResult:
    label: str
    created: tuple[str, ...]


class SeedError(Exception):
    """Một phần dữ liệu không ghi được vì thiếu cấu hình (vd. biến môi trường); message
    tiếng Việt cho người chạy lệnh. Transaction rollback nên không ghi gì."""


class DatabaseNotEmptyError(Exception):
    """CSDL đã có dữ liệu: `seed_demo` không ghi gì."""

    def __init__(self, existing: Sequence[str]) -> None:
        self.existing = tuple(existing)
        super().__init__("; ".join(self.existing))


def seed_demo_core(
    actor: Actor,
    parts: Sequence[SeedPart],
    options: SeedOptions,
) -> list[SeedResult]:
    """Kiểm mọi phần trước (có phần nào đã có dữ liệu thì ném `DatabaseNotEmptyError`
    với đủ các mục đã có, không ghi gì), rồi ghi lần lượt từng phần theo thứ tự.
    Lỗi giữa chừng thì transaction của `@entrypoint` rollback cả các phần đã ghi."""
    require_transaction()
    existing = [item for part in parts for item in part.existing_data()]
    if existing:
        raise DatabaseNotEmptyError(existing)
    return [
        SeedResult(label=part.label, created=tuple(part.write(actor, options)))
        for part in parts
    ]


@entrypoint
def seed_demo(
    actor: Actor,
    parts: Sequence[SeedPart],
    options: SeedOptions,
) -> list[SeedResult]:
    """Vỏ `@entrypoint` của `seed_demo_core` (lệnh `seed_demo`). `parts` là tuple:
    `@entrypoint` có thể chạy lại hàm với cùng tham số."""
    return seed_demo_core(actor, parts, options)


# ------------------------------------------------------------------------------------
# Lần nạp lịch sử giả lập (story 8.7 phần A). Lệnh nạp (phần B) chạy luồng nghiệp vụ
# với đồng hồ mô phỏng (`mis/common/clock.py`), rồi ghi một `SimulationRun` cho khoảng
# đã chạy. Báo cáo dùng `simulation_windows()` để biết khoảng xem có chạm dữ liệu giả
# lập không (các bảng ngoài hai sổ của `audit` không có cột `simulated`).
# ------------------------------------------------------------------------------------

ACTION_SIMULATION_RUN_RECORD = "SIMULATION_RUN_RECORD"
AUDIT_OBJECT_SIMULATION_RUN = "SimulationRun"


class AuditRecorder(Protocol):
    """Chữ ký của `audit.services.record`. `common` không import `audit` (AD-4), nên
    người gọi (lệnh nạp ở module được import `audit`) truyền hàm này vào."""

    def __call__(  # noqa: PLR0913 (khớp chữ ký của audit.services.record)
        self,
        actor: Actor,
        *,
        action: str,
        object_type: str,
        object_id: int,
        object_code: str,
        before: Mapping[str, Any] | None = None,
        after: Mapping[str, Any] | None = None,
        reason: str = "",
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class SimulationRunView:
    id: int
    started_at: datetime
    ended_at: datetime
    days: int
    scale: float
    created_at: datetime
    summary: dict[str, Any]


def record_simulation_run_core(  # noqa: PLR0913 (đủ các phần của một lần nạp, gọi bằng tên)
    actor: Actor,
    *,
    started_at: datetime,
    ended_at: datetime,
    days: int,
    scale: float,
    summary: Mapping[str, Any] | None = None,
    record_audit: AuditRecorder,
) -> SimulationRunView:
    """Ghi một lần nạp lịch sử giả lập với khoảng `[started_at, ended_at)` và một bản
    ghi nhật ký `SIMULATION_RUN_RECORD` (qua `record_audit`, tức
    `audit.services.record`), trong transaction của người gọi.

    Tham số sai (giờ không múi giờ, `started_at` không trước `ended_at`, `days` âm,
    `scale` không dương) là lỗi lập trình của lệnh nạp: `ValueError`, không ghi gì.
    `created_at` là giờ thật lúc chạy, không theo đồng hồ mô phỏng."""
    require_transaction()
    if timezone.is_naive(started_at) or timezone.is_naive(ended_at):
        msg = "started_at, ended_at phải có múi giờ."
        raise ValueError(msg)
    if started_at >= ended_at:
        msg = f"Khoảng giả lập rỗng: {started_at!r} >= {ended_at!r}."
        raise ValueError(msg)
    if days < 0:
        msg = f"days không được âm: {days}."
        raise ValueError(msg)
    if not (math.isfinite(scale) and scale > 0):
        msg = f"scale phải là số hữu hạn dương: {scale}."
        raise ValueError(msg)
    run = SimulationRun.objects.create(
        started_at=started_at,
        ended_at=ended_at,
        days=days,
        scale=scale,
        summary=dict(summary or {}),
    )
    run.refresh_from_db(fields=["created_at"])
    record_audit(
        actor,
        action=ACTION_SIMULATION_RUN_RECORD,
        object_type=AUDIT_OBJECT_SIMULATION_RUN,
        object_id=run.pk,
        object_code=f"SIM-{run.pk}",
        after={
            "started_at": started_at.isoformat(),
            "ended_at": ended_at.isoformat(),
            "days": days,
            "scale": scale,
        },
    )
    return _simulation_run_view(run)


def _simulation_run_view(run: SimulationRun) -> SimulationRunView:
    return SimulationRunView(
        id=run.pk,
        started_at=run.started_at,
        ended_at=run.ended_at,
        days=run.days,
        scale=run.scale,
        created_at=run.created_at,
        summary=run.summary,
    )


def simulation_windows() -> list[tuple[datetime, datetime]]:
    """Mọi khoảng giả lập `[started_at, ended_at)` đã ghi, sắp theo `started_at`. Chỉ
    đọc, không cần transaction."""
    return list(
        SimulationRun.objects.order_by("started_at", "id").values_list(
            "started_at",
            "ended_at",
        ),
    )
