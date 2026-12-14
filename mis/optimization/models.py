"""Bảng của `optimization`. Story nào cần bảng thì mới tạo (AD-3): OptimizationJob và
PlacementSuggestion (story 5.2 phần A)."""

from django.db.models import PROTECT
from django.db.models import BigIntegerField
from django.db.models import BooleanField
from django.db.models import CharField
from django.db.models import CheckConstraint
from django.db.models import DateTimeField
from django.db.models import ForeignKey
from django.db.models import Func
from django.db.models import Index
from django.db.models import JSONField
from django.db.models import Model
from django.db.models import PositiveSmallIntegerField
from django.db.models import Q
from django.db.models import UniqueConstraint
from django.db.models import UUIDField

from mis.common.slots import SlotFields

# Giá trị chép từ `optimization/rules/job.py`: models là lớp dưới cùng nên không import
# rules (AD-2). `optimization/tests/test_models.py` giữ hai bên khớp nhau.
JOB_KINDS = ("VESSEL_BATCH", "SINGLE", "RESHUFFLE")
SUBJECT_KINDS = ("GATE_ORDER", "ORDER", "VESSEL_PLAN")
JOB_STATUSES = ("NEW", "CLAIMED", "SUCCEEDED", "EXPIRED", "FAILED")
SUGGESTION_SOURCES = ("MIP", "FALLBACK", "MANUAL")

JOB_CODE_UNIQUE = "optimization_job_code_unique"

# Ô gợi ý: block (khóa ngoại `block`) và ba cột `bay`, `row`, `tier`.
SUGGESTION_SLOT = SlotFields()


def _choices(values: tuple[str, ...]) -> list[tuple[str, str]]:
    return [(value, value) for value in values]


def _now() -> Func:
    return Func(function="mis_now", output_field=DateTimeField())


class OptimizationJob(Model):
    """Một job tối ưu (AD-13, AD-14; story 5.2 phần A).

    Chỉ `optimization.services` ghi, dưới khóa dòng `FOR UPDATE`; trạng thái đổi theo
    `optimization/rules/job.py`, "muộn" xét theo giờ CSDL trong khóa. `payload` là ảnh
    chụp bãi lúc tạo job theo hợp đồng EXT/V1 mục 3.4 (`rules/snapshot.py`).
    `subject_id` là id trơn của chủ thể (lệnh cổng, lệnh tác nghiệp, kế hoạch tàu),
    không khóa ngoại: `optimization` không import `operations` hay `gate` (AD-4, AD-29).

    `claim_token`, `claimed_at`, `lease_until`: lần nhận của bộ tối ưu (Epic 7).
    `applied_at`, `apply_result`, `apply_lease_until`: lần áp dụng kết quả của
    `worker-realtime` (story 5.2 phần B).

    Story 7.3 phần A:
    - `context`: dữ liệu nội bộ, không trả ra API: `exclude_holder_order_ids` mà
      `create_job_core` nhận, và `container_ids` (số container -> id, của
      `request.place`);
    - `result`, `result_digest`: body bộ tối ưu nộp (đã chuẩn hóa) và SHA-256 của JSON
      chuẩn hóa, để so lần nộp lại; `result_late`: kết quả hay báo lỗi về muộn;
    - `fail_reason`: lý do bộ tối ưu báo lỗi;
    - `evaluation`: `{accepted: [...], rejected: [...]}` của lần đánh giá HC lúc nộp;
    - `finished_at`: giờ CSDL lúc job vào trạng thái cuối (kể cả khi do quét).

    CSDL giữ phần không được sai dù ghi không qua service: mã duy nhất, enum,
    `RESHUFFLE` chỉ cho chủ thể `ORDER`, chủ thể `GATE_ORDER` chỉ có job `SINGLE`,
    job `CLAIMED` có token.
    """

    code = CharField("Mã job", max_length=20)
    kind = CharField("Loại job", max_length=16, choices=_choices(JOB_KINDS))
    subject_kind = CharField(
        "Loại chủ thể",
        max_length=16,
        choices=_choices(SUBJECT_KINDS),
    )
    subject_id = BigIntegerField("Chủ thể (id)")
    status = CharField("Trạng thái", max_length=16, choices=_choices(JOB_STATUSES))
    payload = JSONField("Ảnh chụp và yêu cầu", default=dict)
    created_at = DateTimeField("Thời điểm tạo", db_default=_now())
    deadline_at = DateTimeField("Hạn")
    claim_token = UUIDField("Mã nhận job", null=True, blank=True)
    claimed_at = DateTimeField("Thời điểm nhận", null=True, blank=True)
    lease_until = DateTimeField("Giữ job tới", null=True, blank=True)
    applied_at = DateTimeField("Thời điểm áp dụng", null=True, blank=True)
    apply_result = JSONField("Kết quả áp dụng", null=True, blank=True)
    apply_lease_until = DateTimeField("Giữ quyền áp dụng tới", null=True, blank=True)
    # Retro Epic 5 A4: số lần đã nhận quyền áp dụng (tăng trong UPDATE của lease, nên
    # vẫn còn khi lần áp dụng rollback). Quá `MIS_JOB_APPLY_MAX_ATTEMPTS` thì
    # `worker-realtime` bỏ cuộc (`apply_result.outcome = APPLY_FAILED`); thêm
    # `realtime.GIVE_UP_RETRIES` lần nhận nữa mà vẫn chưa áp dụng thì bỏ hẳn
    # (`APPLY_ABANDONED`, cũng đặt `applied_at`: "xong việc áp dụng", không phải "thành
    # công"). Dừng ở trần `services.APPLY_ATTEMPTS_CAP`, không tràn số.
    apply_attempts = PositiveSmallIntegerField("Số lần nhận áp dụng", default=0)
    # Story 7.3 phần A: dữ liệu nội bộ (không trả ra API) và kết quả của bộ tối ưu.
    context = JSONField("Dữ liệu nội bộ", default=dict)
    result = JSONField("Kết quả bộ tối ưu nộp", null=True, blank=True)
    result_digest = CharField("Băm kết quả", max_length=64, null=True, blank=True)
    result_late = BooleanField("Kết quả về muộn", default=False)
    fail_reason = CharField("Lý do lỗi", max_length=500, null=True, blank=True)
    evaluation = JSONField("Đánh giá kết quả", null=True, blank=True)
    finished_at = DateTimeField("Thời điểm kết thúc", null=True, blank=True)

    class Meta:
        verbose_name = "Job tối ưu"
        verbose_name_plural = "Job tối ưu"
        indexes = [
            Index(fields=["status", "deadline_at"], name="optimization_job_due_idx"),
            Index(
                fields=["subject_kind", "subject_id"],
                name="optimization_job_subject_idx",
            ),
        ]
        constraints = [
            UniqueConstraint(fields=["code"], name=JOB_CODE_UNIQUE),
            CheckConstraint(
                condition=Q(kind__in=JOB_KINDS),
                name="optimization_job_kind_valid",
            ),
            CheckConstraint(
                condition=Q(subject_kind__in=SUBJECT_KINDS),
                name="optimization_job_subject_kind_valid",
            ),
            CheckConstraint(
                condition=Q(status__in=JOB_STATUSES),
                name="optimization_job_status_valid",
            ),
            CheckConstraint(
                condition=~Q(kind="RESHUFFLE") | Q(subject_kind="ORDER"),
                name="optimization_job_reshuffle_for_order",
            ),
            CheckConstraint(
                condition=~Q(subject_kind="GATE_ORDER") | Q(kind="SINGLE"),
                name="optimization_job_gate_order_single",
            ),
            CheckConstraint(
                condition=~Q(status="CLAIMED") | Q(claim_token__isnull=False),
                name="optimization_job_claimed_has_token",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} {self.kind} {self.status}"


class PlacementSuggestion(Model):
    """Một gợi ý vị trí cho một container (FR-10; story 5.2 phần A): từ bộ tối ưu
    (`MIP`, có job), luật dự phòng (`FALLBACK`, có `fallback_version`, job tùy lúc) hay
    gán tay (`MANUAL`, không job). Chỉ `optimization.services` ghi; không sửa, không
    xóa. Ô đã qua HC lúc gợi ý; giữ ô thật (`yard.reserve`) vẫn kiểm lại.
    """

    job = ForeignKey(
        OptimizationJob,
        verbose_name="Job",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="suggestions",
    )
    container = ForeignKey(
        "containers.Container",
        verbose_name="Container (lượt)",
        on_delete=PROTECT,
        related_name="+",
    )
    block = ForeignKey(
        "catalog.Block",
        verbose_name="Block",
        on_delete=PROTECT,
        related_name="+",
    )
    slot = SUGGESTION_SLOT
    source = CharField("Nguồn", max_length=16, choices=_choices(SUGGESTION_SOURCES))
    fallback_version = PositiveSmallIntegerField(
        "Phiên bản luật dự phòng",
        null=True,
        blank=True,
    )
    # Thứ tự bước của chuỗi `RESHUFFLE` từ bộ tối ưu (story 7.3 phần A); None với gợi ý
    # khác.
    seq = PositiveSmallIntegerField("Thứ tự bước", null=True, blank=True)
    created_at = DateTimeField("Thời điểm tạo", db_default=_now())

    class Meta:
        verbose_name = "Gợi ý vị trí"
        verbose_name_plural = "Gợi ý vị trí"
        constraints = [
            *SUGGESTION_SLOT.constraints("optimization_suggestion"),
            CheckConstraint(
                condition=Q(source__in=SUGGESTION_SOURCES),
                name="optimization_suggestion_source_valid",
            ),
            CheckConstraint(
                condition=(Q(source="FALLBACK") & Q(fallback_version__isnull=False))
                | (~Q(source="FALLBACK") & Q(fallback_version__isnull=True)),
                name="optimization_suggestion_fallback_version",
            ),
            CheckConstraint(
                condition=(~Q(source="MIP") | Q(job__isnull=False))
                & (~Q(source="MANUAL") | Q(job__isnull=True)),
                name="optimization_suggestion_job_by_source",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.source} {self.container_id} {self.block_id}"  # type: ignore[attr-defined]
