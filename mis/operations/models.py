"""Bảng của `operations`. Story nào cần bảng thì mới tạo (AD-3): ShiftAssignment (story
4.1), WorkOrder và OrderDependency (story 4.2), VesselPlan và VesselListItem (story 6.1
phần A)."""

from django.conf import settings
from django.db.models import CASCADE
from django.db.models import PROTECT
from django.db.models import SET_NULL
from django.db.models import BigIntegerField
from django.db.models import BooleanField
from django.db.models import CharField
from django.db.models import CheckConstraint
from django.db.models import DateField
from django.db.models import DateTimeField
from django.db.models import F
from django.db.models import ForeignKey
from django.db.models import Func
from django.db.models import Index
from django.db.models import IntegerField
from django.db.models import JSONField
from django.db.models import Model
from django.db.models import OneToOneField
from django.db.models import PositiveSmallIntegerField
from django.db.models import Q
from django.db.models import UniqueConstraint

from mis.common.slots import SlotFields

# Giá trị chép từ `common/rules/shifts.py` (`Shift`) và `catalog/models.py`
# (`EQUIPMENT_RTG`): models là lớp dưới cùng nên không import rules (AD-2).
# `operations/tests/test_models.py` giữ hai bên khớp nhau.
SHIFTS = ("DAY", "NIGHT")
EQUIPMENT_RTG = "RTG"

# Tên ràng buộc được services đọc khi lần ghi gặp phân công đã có trong cùng ca (409
# SHIFT_TAKEN nêu RTG hay người đang giữ ca, không 500).
SHIFT_RTG_UNIQUE = "operations_shiftassignment_rtg_shift_unique"
SHIFT_USER_UNIQUE = "operations_shiftassignment_user_shift_unique"


def _now() -> Func:
    return Func(function="mis_now", output_field=DateTimeField())


class ShiftAssignment(Model):
    """Một RTG giao cho một Lái RTG trong một ca (FR-23, UX-DR51; story 4.1).

    Chỉ `operations.services` ghi: gán (thêm dòng) và bỏ gán (xóa dòng, nhật ký kèm lý
    do giữ lại dấu vết). Không sửa dòng: đổi người hay RTG là bỏ gán rồi gán lại.
    `date` là ngày bắt đầu ca theo giờ địa phương (ca đêm qua nửa đêm thuộc ngày bắt
    đầu ca, `common/rules/shifts.py`).

    CSDL giữ phần không được sai dù ghi không qua service: mỗi ca một RTG có tối đa một
    người và một người có tối đa một RTG (hai ràng buộc duy nhất, cũng là cách hai lần
    gán đồng thời chỉ một lần thành công), ca trong enum. CSDL không kiểm `rtg` là RTG
    hay `user` là Lái RTG (cần trigger): services từ chối trước khi ghi.
    """

    # CASCADE: API không xóa thiết bị hay tài khoản (tài khoản chỉ bị khóa); chỉ lệnh
    # dọn dữ liệu e2e (`reset_e2e_accounts`, `reset_e2e_equipment`) xóa thẳng, và khi
    # đó phân công của thiết bị hay tài khoản đó đi theo (không chặn lệnh dọn).
    rtg = ForeignKey(
        "catalog.Equipment",
        verbose_name="RTG",
        on_delete=CASCADE,
        related_name="shift_assignments",
        limit_choices_to={"type": EQUIPMENT_RTG},
    )
    user = ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Lái RTG",
        on_delete=CASCADE,
        related_name="shift_assignments",
    )
    date = DateField("Ngày của ca")
    shift = CharField(
        "Ca",
        max_length=8,
        choices=[(value, value) for value in SHIFTS],
    )
    # Người gán; null khi tác nhân là SYSTEM (dữ liệu mẫu), hoặc khi tài khoản người gán
    # bị xóa (lệnh dọn e2e; nhật ký kiểm toán vẫn giữ id người gán).
    created_by = ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Người gán",
        on_delete=SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = DateTimeField("Thời điểm gán", db_default=_now())

    class Meta:
        verbose_name = "Phân công ca"
        verbose_name_plural = "Phân công ca"
        indexes = [
            Index(fields=["date", "shift"], name="operations_shift_date_idx"),
        ]
        constraints = [
            UniqueConstraint(
                fields=["rtg", "date", "shift"],
                name=SHIFT_RTG_UNIQUE,
            ),
            UniqueConstraint(
                fields=["user", "date", "shift"],
                name=SHIFT_USER_UNIQUE,
            ),
            CheckConstraint(
                condition=Q(shift__in=SHIFTS),
                name="operations_shiftassignment_shift_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.rtg_id} {self.date} {self.shift}"


# ---------------------------------------------------------------------------
# Lệnh tác nghiệp (FR-03, FR-12, AD-9; story 4.2 phần A).
# ---------------------------------------------------------------------------

# Giá trị chép từ `operations/rules/work_order.py`: models không import rules (AD-2).
# `operations/tests/test_models.py` giữ hai bên khớp nhau.
ORDER_KINDS = ("DISCHARGE", "LOAD", "YARD_IN", "YARD_OUT", "RESHUFFLE", "TRANSFER")
ORDER_STATUSES = (
    "PLANNING",
    "PENDING_APPROVAL",
    "RELEASED",
    "IN_PROGRESS",
    "SUSPENDED",
    "DONE",
    "CANCELLED",
)
ORDER_ORIGINS = ("GATE", "PLAN", "DISPATCHER", "RESHUFFLE")
TARGET_SOURCES = ("MANUAL", "SUGGESTION", "FALLBACK")
SUSPENDED_FROM = ("RELEASED", "IN_PROGRESS")
DEPENDENCY_CAUSES = ("STACK", "RESHUFFLE")

ORDER_CODE_UNIQUE = "operations_workorder_code_unique"
# Mỗi container có tối đa một lệnh lấy ra (`YARD_OUT`) chưa kết thúc (story 5.7 phần A:
# `operations.services.ensure_pickup_order` chạy lại không tạo lệnh thứ hai).
ONE_OPEN_YARD_OUT = "operations_workorder_one_open_yard_out"
ORDER_DEPENDENCY_UNIQUE = "operations_orderdependency_unique"

# Ô đích: block (khóa ngoại `target_block`) và ba cột `target_bay`, `target_row`,
# `target_tier`, cùng có hoặc cùng trống. Chỉ `operations.services._set_target` ghi.
ORDER_TARGET = SlotFields("target_", null=True, label="đích")
# Ô đề xuất của dòng kế hoạch thay thế (story 6.6 phần A): block (`proposed_block`) và
# ba cột `proposed_bay`, `proposed_row`, `proposed_tier`, cùng có hoặc cùng trống.
# Không có claim: lúc duyệt kế hoạch thay thế mới thành ô đích (`_set_target`).
ORDER_PROPOSED = SlotFields("proposed_", null=True, label="đề xuất")


def _choices(values: tuple[str, ...]) -> list[tuple[str, str]]:
    return [(value, value) for value in values]


class WorkOrder(Model):
    """Một lệnh tác nghiệp (AD-9; story 4.2 phần A).

    Chỉ `operations.services` ghi. Trạng thái đổi theo máy trạng thái ở
    `operations/rules/work_order.py`: chuyển tới vào `IN_PROGRESS`/`DONE` chỉ qua lõi
    bắt đầu và hoàn thành của cabin (story 4.5; hết tạm dừng thì về `suspended_from`,
    có thể là `IN_PROGRESS`), vào `RELEASED` qua phát hành hoặc, với lệnh đã bắt đầu,
    "Chuyển RTG" (`restarted_state`), còn lại qua `transition_core`; ô đích
    (`target_block` + `target`, `target_source`, `target_version`) chỉ do `_set_target`
    ghi, cùng lúc giữ, dời hay nhả claim `RESERVED` ở `yard`. Ô nguồn không lưu: là
    claim `OCCUPIED` của container. Trường gắn với job và kế hoạch tàu do Epic 5-6
    thêm.

    `blocked_reason` (lệnh chưa phát hành bị chặn: một mục `{code, params, root}` hoặc
    `{}`) và `suspend_reasons` (danh sách mục đó, không trùng (code, root); lệnh
    `SUSPENDED` khi và chỉ khi khác rỗng) theo bộ lý do ở `operations/rules/work_order.py`
    (phần B); chỉ lõi tạm dừng của `operations.services` ghi `suspend_reasons`.
    `suspended_from` là trạng thái trước khi tạm dừng.
    """

    code = CharField("Mã lệnh", max_length=20)
    kind = CharField("Loại lệnh", max_length=16, choices=_choices(ORDER_KINDS))
    container = ForeignKey(
        "containers.Container",
        verbose_name="Container (lượt)",
        on_delete=PROTECT,
        related_name="+",
    )
    status = CharField("Trạng thái", max_length=20, choices=_choices(ORDER_STATUSES))
    origin = CharField("Nguồn tạo lệnh", max_length=16, choices=_choices(ORDER_ORIGINS))
    target_block = ForeignKey(
        "catalog.Block",
        verbose_name="Block đích",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    target = ORDER_TARGET
    target_source = CharField(
        "Nguồn ô đích",
        max_length=16,
        choices=_choices(TARGET_SOURCES),
        null=True,
        blank=True,
    )
    target_version = IntegerField("Phiên bản ô đích", default=0)
    rtg = ForeignKey(
        "catalog.Equipment",
        verbose_name="RTG",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="+",
        limit_choices_to={"type": EQUIPMENT_RTG},
    )
    rtg_pinned = BooleanField("RTG gán tay", default=False)
    serves = ForeignKey(
        "self",
        verbose_name="Phục vụ lệnh",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="served_by",
    )
    blocked_reason = JSONField("Lý do bị chặn", default=dict, blank=True)
    suspend_reasons = JSONField("Lý do tạm dừng", default=list, blank=True)
    suspended_from = CharField(
        "Trạng thái trước tạm dừng",
        max_length=20,
        choices=_choices(SUSPENDED_FROM),
        null=True,
        blank=True,
    )
    version = IntegerField("Phiên bản", default=1)
    # Người tạo; null khi tác nhân không phải tài khoản (SYSTEM, API key), hoặc tài
    # khoản bị xóa (nhật ký kiểm toán vẫn giữ id).
    created_by = ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Người tạo",
        on_delete=SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = DateTimeField("Thời điểm tạo", db_default=_now())
    updated_at = DateTimeField("Thời điểm sửa", db_default=_now())
    # Lái RTG đã bấm "Bắt đầu" và lúc bấm (story 4.5); null khi lệnh chưa bắt đầu, hoặc
    # tài khoản bị xóa (nhật ký kiểm toán vẫn giữ id). Chỉ lõi bắt đầu ghi; "Chuyển
    # RTG" của lệnh đã bắt đầu xóa.
    started_by = ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Người bắt đầu",
        on_delete=SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    started_at = DateTimeField("Thời điểm bắt đầu", null=True, blank=True)
    # Lần đổi ô đích Lái RTG chưa bấm "Đã xem" (story 4.8): `{from, by_id, by_name, at}`
    # (`from` là ô Lái RTG đã biết; giữ nguyên qua nhiều lần đổi liên tiếp), null khi
    # không có. Chỉ ghi ở "Sửa ô đích" (`retarget_core`), xóa ở "Đã xem"
    # (`ack_target_core`) và khi lệnh `DONE`/`CANCELLED`.
    target_change = JSONField("Ô đích đổi chưa xem", null=True, blank=True)
    # Gắn với job tối ưu (story 5.2 phần A; chưa nơi nào ghi, phần B và 5.4/5.6 ghi):
    # gợi ý vị trí đã áp dụng cho ô đích, phiên bản luật dự phòng khi ô đích từ luật dự
    # phòng (`target_source = FALLBACK`), và job hiện hành của lệnh (id trơn: job không
    # còn là job hiện hành thì chỉ được đánh dấu `SUPERSEDED_JOB`, không áp dụng).
    applied_suggestion = ForeignKey(
        "optimization.PlacementSuggestion",
        verbose_name="Gợi ý đã áp dụng",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    fallback_version = PositiveSmallIntegerField(
        "Phiên bản luật dự phòng",
        null=True,
        blank=True,
    )
    current_job_id = BigIntegerField("Job hiện hành (id)", null=True, blank=True)
    # Kế hoạch tàu của lệnh (story 6.1 phần A): lệnh `DISCHARGE`/`LOAD` sinh từ danh
    # sách dỡ/xếp (`origin = PLAN`); null với lệnh khác. Chỉ `operations.services` ghi
    # lúc tạo lệnh.
    vessel_plan = ForeignKey(
        "VesselPlan",
        verbose_name="Kế hoạch tàu",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="orders",
    )
    # Lúc xe của lệnh cổng qua cổng vào (story 5.4 phần A; giờ CSDL lúc áp dụng job
    # GATE_ORDER giữ được ô): hạng 2 của hàng đợi tác nghiệp xếp theo trường này. Null
    # với lệnh không đến từ cổng. Chỉ `operations.services.mark_gated_in_core` ghi.
    gated_in_at = DateTimeField("Thời điểm vào cổng", null=True, blank=True)
    # Kế hoạch thay thế (story 6.6 phần A): ô gợi ý của bộ tối ưu cho dòng dỡ của kế
    # hoạch thay thế chờ duyệt, chưa giữ chỗ (ngoại lệ duy nhất của luật "lệnh
    # `PENDING_APPROVAL` có ô đích thì có claim"); và lệnh cũ của kế hoạch bị thay mà
    # dòng này thay cho. Chỉ `operations.services` ghi.
    proposed_block = ForeignKey(
        "catalog.Block",
        verbose_name="Block đề xuất",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    proposed = ORDER_PROPOSED
    replaces = ForeignKey(
        "self",
        verbose_name="Thay cho lệnh",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="replacements",
    )

    class Meta:
        verbose_name = "Lệnh tác nghiệp"
        verbose_name_plural = "Lệnh tác nghiệp"
        indexes = [
            Index(fields=["status"], name="operations_order_status_idx"),
        ]
        constraints = [
            UniqueConstraint(fields=["code"], name=ORDER_CODE_UNIQUE),
            UniqueConstraint(
                fields=["container"],
                condition=Q(kind="YARD_OUT") & ~Q(status__in=("DONE", "CANCELLED")),
                name=ONE_OPEN_YARD_OUT,
            ),
            *ORDER_TARGET.constraints("operations_workorder"),
            CheckConstraint(
                condition=(Q(target_block__isnull=True) & ORDER_TARGET.absent())
                | (Q(target_block__isnull=False) & ORDER_TARGET.present()),
                name="operations_workorder_target_block_with_slot",
            ),
            *ORDER_PROPOSED.constraints("operations_workorder"),
            CheckConstraint(
                condition=(Q(proposed_block__isnull=True) & ORDER_PROPOSED.absent())
                | (Q(proposed_block__isnull=False) & ORDER_PROPOSED.present()),
                name="operations_workorder_proposed_block_with_slot",
            ),
            CheckConstraint(
                condition=Q(kind__in=ORDER_KINDS),
                name="operations_workorder_kind_valid",
            ),
            CheckConstraint(
                condition=Q(status__in=ORDER_STATUSES),
                name="operations_workorder_status_valid",
            ),
            CheckConstraint(
                condition=Q(origin__in=ORDER_ORIGINS),
                name="operations_workorder_origin_valid",
            ),
            CheckConstraint(
                condition=Q(target_source__isnull=True)
                | Q(target_source__in=TARGET_SOURCES),
                name="operations_workorder_target_source_valid",
            ),
            CheckConstraint(
                condition=Q(suspended_from__isnull=True)
                | Q(suspended_from__in=SUSPENDED_FROM),
                name="operations_workorder_suspended_from_valid",
            ),
            CheckConstraint(
                # `target_source__isnull=False`: `NULL = 'FALLBACK'` là NULL, CHECK sẽ
                # cho qua nếu thiếu vế này.
                condition=Q(fallback_version__isnull=True)
                | Q(target_source__isnull=False, target_source="FALLBACK"),
                name="operations_workorder_fallback_version_source",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} {self.kind} {self.status}"


class OrderDependency(Model):
    """Cạnh phụ thuộc `order → depends_on` (AD-9): `order` chỉ bắt đầu khi
    `depends_on` đã xong. `STACK`: ô đích của `order` tựa lên ô giữ chỗ của
    `depends_on` (`rests_on` của `yard.reserve`, thay mỗi lần `_set_target`);
    `RESHUFFLE`: chuỗi đảo chuyển (Epic 5). Chỉ `operations.services` ghi."""

    order = ForeignKey(
        WorkOrder,
        verbose_name="Lệnh",
        on_delete=PROTECT,
        related_name="dependencies",
    )
    depends_on = ForeignKey(
        WorkOrder,
        verbose_name="Phụ thuộc lệnh",
        on_delete=PROTECT,
        related_name="dependents",
    )
    cause = CharField(
        "Nguyên nhân",
        max_length=16,
        choices=_choices(DEPENDENCY_CAUSES),
    )

    class Meta:
        verbose_name = "Phụ thuộc lệnh"
        verbose_name_plural = "Phụ thuộc lệnh"
        constraints = [
            UniqueConstraint(
                fields=["order", "depends_on", "cause"],
                name=ORDER_DEPENDENCY_UNIQUE,
            ),
            CheckConstraint(
                condition=Q(cause__in=DEPENDENCY_CAUSES),
                name="operations_orderdependency_cause_valid",
            ),
            CheckConstraint(
                condition=~Q(order=F("depends_on")),
                name="operations_orderdependency_not_self",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.order_id} -> {self.depends_on_id} ({self.cause})"


# ---------------------------------------------------------------------------
# Kế hoạch tàu và danh sách dỡ/xếp (FR-14, AD-9, AD-13; story 6.1 phần A).
# ---------------------------------------------------------------------------

# Giá trị chép từ `operations/rules/vessel_plan.py`: models không import rules (AD-2).
# `operations/tests/test_models.py` giữ hai bên khớp nhau.
PLAN_STATUSES = (
    "COMPUTING",
    "PENDING_APPROVAL",
    "APPROVED",
    "CANCELLED",
    "SUPERSEDED",
)
LIST_ITEM_KINDS = ("DISCHARGE", "LOAD")

PLAN_CODE_UNIQUE = "operations_vesselplan_code_unique"
PLAN_IMPORT_UNIQUE = "operations_vesselplan_import_task_unique"
# Story 6.6: mỗi kế hoạch có tối đa một kế hoạch thay thế đang mở.
PLAN_ONE_OPEN_REPLACEMENT = "operations_vesselplan_one_open_replacement"


class VesselPlan(Model):
    """Một kế hoạch tàu (`KH-…`) của một chuyến (AD-9; story 6.1 phần A).

    Mỗi lần import danh sách dỡ hay xếp tạo đúng một kế hoạch (`import_task_id` là id
    lần import, unique; null với kế hoạch không sinh từ import, vd. kế hoạch thay thế
    của story 6.6). Trạng thái đổi theo bảng của `operations/rules/vessel_plan.py`.
    `current_job_id` là job `VESSEL_BATCH` hiện hành (id trơn, như
    `WorkOrder.current_job_id`). Chỉ `operations.services` ghi.

    Kế hoạch thay thế (story 6.6 phần A): `supersedes` là kế hoạch mà kế hoạch này thay
    khi lịch chuyến đổi (null với kế hoạch thường); `failure` là lý do job của kế hoạch
    thay thế không có kết quả (`{code, message}`; `{}` khi không có).
    """

    code = CharField("Mã kế hoạch", max_length=20)
    vessel_visit = ForeignKey(
        "catalog.VesselVisit",
        verbose_name="Chuyến",
        on_delete=PROTECT,
        related_name="+",
    )
    status = CharField("Trạng thái", max_length=20, choices=_choices(PLAN_STATUSES))
    current_job_id = BigIntegerField("Job hiện hành (id)", null=True, blank=True)
    import_task_id = BigIntegerField("Lần import (id)", null=True, blank=True)
    supersedes = ForeignKey(
        "self",
        verbose_name="Thay cho kế hoạch",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="replacements",
    )
    failure = JSONField("Lý do không có kết quả", default=dict, blank=True)
    # Người import; null khi tác nhân không thay mặt tài khoản nào, hoặc tài khoản bị
    # xóa (nhật ký kiểm toán vẫn giữ id).
    created_by = ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Người tạo",
        on_delete=SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = DateTimeField("Thời điểm tạo", db_default=_now())
    updated_at = DateTimeField("Thời điểm sửa", db_default=_now())

    class Meta:
        verbose_name = "Kế hoạch tàu"
        verbose_name_plural = "Kế hoạch tàu"
        constraints = [
            UniqueConstraint(fields=["code"], name=PLAN_CODE_UNIQUE),
            UniqueConstraint(fields=["import_task_id"], name=PLAN_IMPORT_UNIQUE),
            UniqueConstraint(
                fields=["supersedes"],
                condition=Q(status__in=("COMPUTING", "PENDING_APPROVAL")),
                name=PLAN_ONE_OPEN_REPLACEMENT,
            ),
            CheckConstraint(
                condition=Q(status__in=PLAN_STATUSES),
                name="operations_vesselplan_status_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} {self.status}"


class VesselListItem(Model):
    """Một dòng của danh sách dỡ hay xếp của một chuyến (story 6.1 phần A): container
    (lượt), loại (`DISCHARGE`/`LOAD`), kế hoạch và đúng một lệnh của dòng. Chỉ
    `operations.services` ghi."""

    vessel_visit = ForeignKey(
        "catalog.VesselVisit",
        verbose_name="Chuyến",
        on_delete=PROTECT,
        related_name="+",
    )
    container = ForeignKey(
        "containers.Container",
        verbose_name="Container (lượt)",
        on_delete=PROTECT,
        related_name="+",
    )
    kind = CharField("Loại dòng", max_length=16, choices=_choices(LIST_ITEM_KINDS))
    plan = ForeignKey(
        VesselPlan,
        verbose_name="Kế hoạch tàu",
        on_delete=PROTECT,
        related_name="items",
    )
    work_order = OneToOneField(
        WorkOrder,
        verbose_name="Lệnh",
        on_delete=PROTECT,
        related_name="vessel_list_item",
    )
    created_at = DateTimeField("Thời điểm tạo", db_default=_now())

    class Meta:
        verbose_name = "Dòng danh sách dỡ/xếp"
        verbose_name_plural = "Dòng danh sách dỡ/xếp"
        indexes = [
            Index(
                fields=["vessel_visit", "container"],
                name="operations_listitem_visit_idx",
            ),
        ]
        constraints = [
            CheckConstraint(
                condition=Q(kind__in=LIST_ITEM_KINDS),
                name="operations_vessellistitem_kind_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.plan_id} {self.kind} {self.container_id}"
