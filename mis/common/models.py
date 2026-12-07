"""Bảng của `common`. Story nào cần bảng thì mới tạo (AD-3).

`IdempotencyRecord` (AD-26, story 1.8): mỗi dòng là một `Idempotency-Key` một người đã
dùng cho một đường dẫn, kèm phản hồi đã lưu. Chỉ `@entrypoint` đọc và ghi bảng này
(`mis/common/idempotency.py`); service bên trong không chạm tới. `worker-tasks` xóa
bản ghi quá 24 giờ.

`BackgroundTask`, `WorkerHeartbeat` (AD-12, story 2.10 phần A): hàng việc nền và nhịp
của tiến trình worker. Chỉ `mis/common/tasks.py` (xếp việc, báo tiến độ) và
`mis/common/worker.py` (lấy việc, ghi kết quả, nhịp, dọn) ghi hai bảng này;
`services.get_health()` chỉ đọc nhịp.

`ImportCommitBatch` (AD-20, story 2.11 phần B): đánh dấu `committed_at` của từng lô của
một lần import ghi theo lô. Chỉ `mis/common/imports/pipeline.py` ghi bảng này.

`SimulationRun` (story 8.7 phần A): một lần nạp lịch sử giả lập. Chỉ
`common.services.record_simulation_run_core` ghi bảng này.
"""

from django.db import models


class IdempotencyRecord(models.Model):
    # Id User trơn, không khóa ngoại: `common` không trỏ khóa ngoại tới `identity`
    # (AD-29, `mis/common/tests/test_architecture.py`).
    user_id = models.BigIntegerField("Id người gửi")
    # Thao tác + id đối tượng đã phân tích, vd. lock_account/12 (`mis/common/api.py`),
    # không phải đường dẫn thô: cùng key viết id khác vẫn là một key, độ dài có cận.
    route = models.CharField("Đường dẫn", max_length=255)
    key = models.UUIDField("Idempotency-Key")
    # SHA-256 (hex) của method + đường dẫn + JSON chuẩn hóa của body
    # (`mis/common/rules/idempotency.py`).
    request_hash = models.CharField("Băm yêu cầu", max_length=64)
    # Phản hồi 2xx đã lưu; null khi yêu cầu giành key còn đang chạy (chưa commit).
    response_status = models.PositiveSmallIntegerField(
        "Mã HTTP đã lưu",
        null=True,
        blank=True,
    )
    response_body = models.JSONField("Body đã lưu", null=True, blank=True)
    # Đồng hồ hệ thống `mis_now()` (AD-10, `mis/common/clock.py`): lúc transaction giành
    # key bắt đầu. Quá 24 giờ thì coi như không có (kiểm lúc đọc); `worker-tasks` xóa
    # bản ghi quá hạn (`mis/common/worker.py`, `purge_expired`).
    created_at = models.DateTimeField(
        "Thời điểm tạo",
        db_default=models.Func(function="mis_now", output_field=models.DateTimeField()),
    )

    class Meta:
        verbose_name = "Khóa chống gửi lặp"
        verbose_name_plural = "Khóa chống gửi lặp"
        constraints = [
            # Đích của `INSERT … ON CONFLICT (user_id, route, key) DO NOTHING`.
            models.UniqueConstraint(
                fields=["user_id", "route", "key"],
                name="common_idempotency_user_route_key",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.route} {self.key}"


# Giá trị chép từ `common/rules/tasks.py` (`TaskStatus`): models là lớp dưới cùng nên
# không import rules (AD-2). `mis/common/tests/test_tasks.py` giữ hai bên khớp nhau.
TASK_STATUSES = ("QUEUED", "RUNNING", "SUCCEEDED", "FAILED")
TASK_QUEUED = "QUEUED"
KIND_MAX_LENGTH = 64
WORKER_ID_MAX_LENGTH = 255
WORKER_NAME_MAX_LENGTH = 64

# Đồng hồ hệ thống (AD-10, `mis/common/clock.py`): ngoài mô phỏng là `now()` của
# PostgreSQL, lúc transaction bắt đầu.
_DB_NOW = models.Func(function="mis_now", output_field=models.DateTimeField())


class BackgroundTask(models.Model):
    """Một việc nền (AD-12, story 2.10 phần A): import, xuất file, job tối ưu.

    Module chủ xếp việc bằng `mis.common.tasks.enqueue()` (cùng transaction với thay đổi
    nghiệp vụ); tiến trình `worker-tasks` (`mis/common/worker.py`) lấy việc, chạy
    handler đã đăng ký cho `kind`, rồi ghi kết quả. Chỉ hai nơi đó ghi bảng này.
    Vòng đời ở `mis/common/rules/tasks.py`.

    Quy ước file kết quả (story 5.10 phần A; AD-21; xuất báo cáo story 8.x dùng): task
    tạo ra file thì ghi file vào kho riêng `STORAGES["private"]` dưới tiền tố
    `task-files/` (`rules.tasks.TASK_FILE_PREFIX`, vd.
    `task-files/2026/12/<uuid4>.xlsx`) và trả tên đó ở `result["file"]`. Task đã kết
    thúc (`finished_at`) quá `MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS` ngày thì
    `worker-tasks` xóa file (sau commit) và đặt `result["file"] = None`,
    `result["file_purged"] = True` (`worker.purge_task_files`, đăng ký qua
    `common.purges`). Tên không dưới `task-files/` thì không bao giờ bị xóa.
    """

    # Loại việc, khớp tên handler đã đăng ký bằng `tasks.register(kind)`, vd. IMPORT.
    kind = models.CharField("Loại việc", max_length=KIND_MAX_LENGTH)
    status = models.CharField(
        "Trạng thái",
        max_length=16,
        choices=[(value, value) for value in TASK_STATUSES],
        default=TASK_QUEUED,
    )
    # Tham số của handler (JSON). Không chứa bí mật.
    payload = models.JSONField("Tham số", default=dict)
    # Id User đã xếp việc (handler chạy bằng tác nhân SYSTEM thay mặt người này). Id
    # trơn, không khóa ngoại: `common` không trỏ khóa ngoại tới `identity` (AD-29).
    actor_id = models.BigIntegerField("Id người xếp việc", null=True, blank=True)
    # Tiến độ do handler báo bằng `ctx.report_progress(done, total)`.
    progress_done = models.PositiveIntegerField("Đã xong", default=0)
    progress_total = models.PositiveIntegerField("Tổng", null=True, blank=True)
    # Dict handler trả về khi `SUCCEEDED`. Có file kết quả thì `file` là tên file trong
    # kho riêng dưới `task-files/` (quy ước ở docstring).
    result = models.JSONField("Kết quả", null=True, blank=True)
    # `{code, message}` khi `FAILED` (mã trong `ErrorCode`); không chứa traceback.
    error = models.JSONField("Lỗi", null=True, blank=True)
    # Số lần bị xếp lại vì hết lease (tối đa `rules.tasks.MAX_REQUEUES`).
    requeue_count = models.PositiveSmallIntegerField("Số lần xếp lại", default=0)
    # Tiến trình đang giữ task (`{tên}@{máy}:{pid}:{token}`). Xóa khi task bị xếp lại
    # hoặc FAILED vì hết lease; task do worker chạy xong (SUCCEEDED/FAILED) giữ lại để
    # truy vết.
    worker_id = models.CharField(
        "Worker đang giữ",
        max_length=WORKER_ID_MAX_LENGTH,
        blank=True,
        default="",
    )
    # Hạn giữ task của worker, theo giờ CSDL; thread nhịp của worker gia hạn liên tục.
    lease_until = models.DateTimeField("Hạn giữ", null=True, blank=True)
    # Các mốc theo đồng hồ hệ thống của CSDL (`mis_now()`, `mis_statement_now()`).
    created_at = models.DateTimeField("Thời điểm xếp việc", db_default=_DB_NOW)
    started_at = models.DateTimeField("Thời điểm bắt đầu", null=True, blank=True)
    finished_at = models.DateTimeField("Thời điểm xong", null=True, blank=True)

    class Meta:
        verbose_name = "Việc nền"
        verbose_name_plural = "Việc nền"
        indexes = [
            # Lấy task QUEUED cũ nhất; tìm task RUNNING hết lease.
            models.Index(
                fields=["status", "created_at"],
                name="common_task_status_created",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=TASK_STATUSES),
                name="common_task_status_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} #{self.pk} {self.status}"


class ImportCommitBatch(models.Model):
    """Một lô đã ghi của một lần import theo lô (AD-20, story 2.11 phần B): đánh dấu
    `committed_at`.

    Ghi trong cùng transaction với dữ liệu của lô (`mis/common/imports/pipeline.py`,
    nơi duy nhất ghi bảng này), nên có bản ghi là lô đã ghi, không có là chưa. Lần chạy
    lại (bấm "Thử lại", hay lease hết hạn) bỏ qua các dòng đã nằm trong một lô đã ghi;
    kết quả cuối gộp `rows` của mọi lô.
    """

    # Lần import: task `IMPORT_VALIDATE` (id lần import là id task này).
    import_task = models.ForeignKey(
        BackgroundTask,
        on_delete=models.CASCADE,
        related_name="commit_batches",
        verbose_name="Lần import",
    )
    # Số lô, từ 1, tăng dần qua các lần chạy của cùng lần import.
    batch_no = models.PositiveIntegerField("Số lô")
    # Kết quả từng dòng của lô (cùng dạng `commit_rows` của GET /api/imports/{id}).
    rows = models.JSONField("Kết quả từng dòng", default=list)
    # `mis_now()`: lúc transaction của lô bắt đầu.
    committed_at = models.DateTimeField("Thời điểm ghi", db_default=_DB_NOW)

    class Meta:
        verbose_name = "Lô import đã ghi"
        verbose_name_plural = "Lô import đã ghi"
        constraints = [
            models.UniqueConstraint(
                fields=["import_task", "batch_no"],
                name="common_import_batch_unique",
            ),
        ]

    def __str__(self) -> str:
        return f"Import #{self.import_task_id} lô {self.batch_no}"


class WorkerHeartbeat(models.Model):
    """Nhịp của một tiến trình worker (AD-12): `/api/health` lấy `max(beat_at)` theo
    `name`, nên chạy nhiều bản cùng tên vẫn đúng. Dòng cũ hơn một ngày bị dọn."""

    # `{tên}@{máy}:{pid}`: mỗi tiến trình một dòng.
    instance = models.CharField(
        "Tiến trình",
        max_length=WORKER_ID_MAX_LENGTH,
        primary_key=True,
    )
    # Tên worker, vd. worker-tasks (một mục của `MIS_EXPECTED_WORKERS`).
    name = models.CharField("Tên worker", max_length=WORKER_NAME_MAX_LENGTH)
    # `mis_statement_now()` lúc ghi nhịp cuối.
    beat_at = models.DateTimeField("Nhịp cuối")

    class Meta:
        verbose_name = "Nhịp worker"
        verbose_name_plural = "Nhịp worker"
        indexes = [
            models.Index(fields=["name", "beat_at"], name="common_heartbeat_name_beat"),
        ]

    def __str__(self) -> str:
        return f"{self.instance} {self.beat_at}"


class SimulationRun(models.Model):
    """Một lần nạp lịch sử giả lập (story 8.7): khoảng giờ mô phỏng `[started_at,
    ended_at)` mà lệnh nạp đã chạy luồng nghiệp vụ qua.

    Hai sổ của `audit` có cột `simulated` riêng; các bảng khác (TruckVisit, WorkOrder…)
    không có, nên báo cáo dùng các khoảng này (`common.services.simulation_windows`) để
    biết một khoảng xem có chạm dữ liệu giả lập không.
    """

    # Khoảng giờ mô phỏng, nửa mở `[started_at, ended_at)`.
    started_at = models.DateTimeField("Đầu khoảng giả lập")
    ended_at = models.DateTimeField("Cuối khoảng giả lập (không gồm)")
    # Tham số của lệnh nạp: số ngày lịch sử và hệ số quy mô.
    days = models.PositiveIntegerField("Số ngày")
    scale = models.FloatField("Quy mô")
    # Giờ thật lúc chạy lệnh (giờ bắt đầu transaction của PostgreSQL), cố ý không theo
    # đồng hồ mô phỏng `mis_now()`. Dòng `function=` dưới đây là chỗ duy nhất được
    # miễn trong test chặn hồi quy (`common/tests/test_clock.py`).
    created_at = models.DateTimeField(
        "Thời điểm chạy",
        db_default=models.Func(
            function="transaction_timestamp",
            output_field=models.DateTimeField(),
        ),
    )
    # Tóm tắt kết quả của lệnh nạp (số lượt, số lệnh…), JSON.
    summary = models.JSONField("Tóm tắt", default=dict)

    class Meta:
        verbose_name = "Lần nạp lịch sử giả lập"
        verbose_name_plural = "Lần nạp lịch sử giả lập"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(started_at__lt=models.F("ended_at")),
                name="common_simulation_run_window_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"Giả lập {self.started_at:%Y-%m-%d} - {self.ended_at:%Y-%m-%d}"
