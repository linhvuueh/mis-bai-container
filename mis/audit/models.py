"""Bảng của `audit` (AD-3, AD-10). Story nào cần bảng thì mới tạo.

Hai sổ chỉ ghi thêm: `AuditEntry` (nhật ký kiểm toán, dưới đây) và `OperationEvent`
(sổ thao tác vị trí, story 2.5, docstring của lớp).

`AuditEntry` là sổ nhật ký kiểm toán chỉ ghi thêm:
- chỉ ghi qua `audit.services.record()`, trong cùng transaction với thay đổi;
- trigger PostgreSQL (migration 0001) từ chối mọi UPDATE và DELETE, kể cả SQL chạy
  trực tiếp; không có API sửa hay xóa. Làm lại dữ liệu demo bằng cách tạo lại CSDL.
  Bảo đảm này áp cho các câu lệnh thường của ứng dụng: superuser hoặc chủ bảng trong
  PostgreSQL vẫn tắt được trigger, và TRUNCATE không bị chặn (tách vai trò CSDL ở
  production để sau);
- migration sau này cần UPDATE bảng này phải tắt trigger trước và bật lại ngay sau
  (`ALTER TABLE audit_auditentry DISABLE/ENABLE TRIGGER audit_auditentry_append_only`);
  trigger chạy theo câu lệnh nên chặn cả câu không khớp dòng nào;
- không có khóa ngoại (AD-29): tác nhân và đối tượng lưu bằng id trơn kèm nhãn/mã lúc
  ghi, nên `audit` không tra `identity` hay module khác khi đọc;
- không chứa mật khẩu hay dữ liệu cá nhân (danh sách khóa cấm ở `audit/rules`). Tên
  đăng nhập là định danh nên được ghi (`actor_label`, `object_code` của tài khoản);
  module sau không dùng biển số hay tên tài xế làm `object_code`;
- `occurred_at` là lúc transaction ghi bắt đầu, không phải lúc commit: bản ghi commit
  muộn có thể xếp dưới các dòng đã đọc, nên `from` hay cursor không dùng được làm mốc
  để chỉ tải phần mới.
"""

from django.db import models

from mis.common.actors import ActorKind
from mis.common.slots import SlotFields


def _simulated_field() -> models.BooleanField:
    """Cột `simulated` của hai sổ: CSDL điền bằng `mis_simulated()` lúc INSERT (đúng khi
    phiên đang đặt đồng hồ mô phỏng `mis.sim_now`, `mis/common/clock.py`). Không sửa
    được trên form admin; `audit.services` không truyền giá trị này."""
    return models.BooleanField(
        "Dữ liệu giả lập",
        db_default=models.Func(
            function="mis_simulated",
            output_field=models.BooleanField(),
        ),
        editable=False,
    )


class AuditEntry(models.Model):
    # Đồng hồ hệ thống `mis_now()` (AD-10, `mis/common/clock.py`): ngoài mô phỏng là
    # thời điểm bắt đầu transaction ghi, nên mọi bản ghi của một lời gọi @entrypoint
    # cùng thời điểm. Không dùng giờ câu lệnh (`mis_statement_now()`).
    occurred_at = models.DateTimeField(
        "Thời điểm",
        db_default=models.Func(function="mis_now", output_field=models.DateTimeField()),
    )
    # Ghi khi đồng hồ mô phỏng đang bật (story 8.7). CSDL tự điền bằng
    # `mis_simulated()`, cùng nguồn với `occurred_at`; code Python không gán.
    simulated = _simulated_field()

    # Tác nhân (AD-28). `actor_label`: tên đăng nhập lúc ghi, SYSTEM là "Hệ thống".
    actor_kind = models.CharField(
        "Loại tác nhân",
        max_length=16,
        choices=[(kind.value, kind.value) for kind in ActorKind],
    )
    actor_id = models.BigIntegerField("Id tác nhân", null=True, blank=True)
    actor_label = models.CharField("Tác nhân", max_length=150)
    on_behalf_of = models.BigIntegerField(
        "Làm thay cho (id User)",
        null=True,
        blank=True,
    )

    # Hành động dạng ENTITY_VERB chữ HOA, vd. USER_CREATE.
    action = models.CharField("Hành động", max_length=64)

    # Đối tượng bị đổi: loại (tên model, vd. User), id trơn, mã nghiệp vụ lúc ghi.
    object_type = models.CharField("Loại đối tượng", max_length=64)
    object_id = models.BigIntegerField("Id đối tượng")
    object_code = models.CharField("Mã đối tượng", max_length=150, blank=True)

    before = models.JSONField("Trước", null=True, blank=True)
    after = models.JSONField("Sau", null=True, blank=True)
    reason = models.CharField("Lý do", max_length=500, blank=True, default="")

    # Chung cho mọi bản ghi của một lời gọi @entrypoint.
    correlation_id = models.UUIDField("Mã lời gọi")

    class Meta:
        verbose_name = "Bản ghi nhật ký kiểm toán"
        verbose_name_plural = "Nhật ký kiểm toán"
        indexes = [
            # Keyset (occurred_at, id) giảm dần, không lọc.
            models.Index(fields=["occurred_at", "id"], name="audit_entry_time_idx"),
            # Lọc theo tác nhân (loại, rồi id) và theo đối tượng, vẫn sắp theo keyset.
            models.Index(
                fields=["actor_kind", "actor_id", "occurred_at", "id"],
                name="audit_entry_actor_idx",
            ),
            models.Index(
                fields=["object_type", "object_id", "occurred_at", "id"],
                name="audit_entry_object_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(actor_kind__in=[kind.value for kind in ActorKind]),
                name="audit_entry_actor_kind_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.action} {self.object_type}#{self.object_id}"


# ---------------------------------------------------------------------------
# Sổ thao tác vị trí (AD-10; story 2.5).
# ---------------------------------------------------------------------------

# Giá trị chép từ `audit/rules/events.py` (`EventKind`, `EventCause`, `YardExit`, độ
# dài): models là lớp dưới cùng nên không import rules (AD-2).
# `audit/tests/test_operation_event.py` giữ hai bên khớp nhau.
EVENT_KINDS = ("PLACE", "MOVE", "REMOVE", "GATE_IN", "GATE_OUT")
MILESTONE_KINDS = ("GATE_IN", "GATE_OUT")
EVENT_CAUSES = ("ORDER", "IMPORT", "CORRECTION", "UNDO", "SEED")
YARD_EXITS = ("VESSEL", "TRUCK")
CONTAINER_NUMBER_LENGTH = 11
BLOCK_CODE_MAX_LENGTH = 3
TOKEN_MAX_LENGTH = 32

SOURCE_SLOT = SlotFields("src_", null=True, label="nguồn")
TARGET_SLOT = SlotFields("dst_", null=True, label="đích")


def _slot_present(slot: SlotFields) -> models.Q:
    """Ô nguồn/đích có đủ: id block, mã block, bay, row, tier."""
    prefix = slot.prefix
    return (
        slot.present()
        & models.Q(**{f"{prefix}block_id__isnull": False})
        & ~models.Q(**{f"{prefix}block_code": ""})
    )


def _slot_absent(slot: SlotFields) -> models.Q:
    """Ô nguồn/đích trống hẳn."""
    prefix = slot.prefix
    return (
        slot.absent()
        & models.Q(**{f"{prefix}block_id__isnull": True})
        & models.Q(**{f"{prefix}block_code": ""})
    )


class OperationEvent(models.Model):
    """Một lần đổi vị trí container: đặt (PLACE), dời (MOVE), nhấc (REMOVE); hoặc một
    mốc cổng không đổi vị trí (GATE_IN, story 5.4 phần A; GATE_OUT, story 5.8 phần A).

    Sổ chỉ ghi thêm, như `AuditEntry`:
    - chỉ ghi qua `audit.services.record_event()`, trong cùng transaction với claim
      (`yard.services.place/move/remove`, mỗi lần gọi đúng một sự kiện);
    - trigger PostgreSQL (migration 0002) từ chối mọi UPDATE và DELETE (cùng giới hạn
      với `audit_auditentry_append_only`: superuser, chủ bảng, TRUNCATE);
    - không có khóa ngoại (AD-29): container, block, lệnh, thiết bị, sự kiện bị hoàn
      tác lưu bằng id trơn, kèm số container và mã block lúc ghi;
    - không có dữ liệu cá nhân, không có cột chữ tự do (luật ở `audit/rules/events.py`).

    Hình dạng theo `kind` do CSDL giữ: PLACE chỉ ô đích, MOVE cả hai ô, REMOVE chỉ ô
    nguồn kèm `exit_via`, GATE_IN/GATE_OUT không có ô nào; `cause = ORDER` có
    `order_id`, `order_kind`, `equipment_id` (mốc cổng được thiếu `equipment_id`);
    `cause = UNDO` khi và chỉ khi có `reverses_id`.
    Chuỗi trống ("") là không có giá trị.

    Gộp sự kiện theo `id` tăng dần ra tập claim `OCCUPIED` hiện có
    (`yard.rules.replay.occupancy`). `occurred_at` là `mis_now()` (AD-10): lúc
    transaction ghi bắt đầu, nên chỉ để hiển thị và lọc, không dùng để sắp khi gộp.
    """

    occurred_at = models.DateTimeField(
        "Thời điểm",
        db_default=models.Func(function="mis_now", output_field=models.DateTimeField()),
    )
    # Như `AuditEntry.simulated`.
    simulated = _simulated_field()
    kind = models.CharField(
        "Loại thao tác",
        max_length=8,
        choices=[(value, value) for value in EVENT_KINDS],
    )
    cause = models.CharField(
        "Nguồn thao tác",
        max_length=16,
        choices=[(value, value) for value in EVENT_CAUSES],
    )

    container_id = models.BigIntegerField("Id container (lượt)")
    container_number = models.CharField(
        "Số container",
        max_length=CONTAINER_NUMBER_LENGTH,
    )

    src_block_id = models.IntegerField("Id block nguồn", null=True, blank=True)
    src_block_code = models.CharField(
        "Block nguồn",
        max_length=BLOCK_CODE_MAX_LENGTH,
        blank=True,
        default="",
    )
    source = SOURCE_SLOT
    dst_block_id = models.IntegerField("Id block đích", null=True, blank=True)
    dst_block_code = models.CharField(
        "Block đích",
        max_length=BLOCK_CODE_MAX_LENGTH,
        blank=True,
        default="",
    )
    target = TARGET_SLOT
    exit_via = models.CharField(
        "Nơi rời bãi",
        max_length=8,
        choices=[(value, value) for value in YARD_EXITS],
        blank=True,
        default="",
    )

    # Lệnh gây ra thao tác (Epic 4-6); bắt buộc khi `cause = ORDER`.
    order_id = models.BigIntegerField("Id lệnh", null=True, blank=True)
    order_kind = models.CharField(
        "Loại lệnh",
        max_length=TOKEN_MAX_LENGTH,
        blank=True,
        default="",
    )
    equipment_id = models.BigIntegerField("Id thiết bị", null=True, blank=True)
    suggestion_source = models.CharField(
        "Nguồn gợi ý ô",
        max_length=TOKEN_MAX_LENGTH,
        blank=True,
        default="",
    )
    fallback_version = models.CharField(
        "Phiên bản luật dự phòng",
        max_length=TOKEN_MAX_LENGTH,
        blank=True,
        default="",
    )
    # Sự kiện bị hoàn tác: có khi và chỉ khi `cause = UNDO` (Epic 4).
    reverses_id = models.BigIntegerField(
        "Hoàn tác sự kiện (id)",
        null=True,
        blank=True,
    )

    # Tác nhân (AD-28), không có nhãn: sổ không chứa tên người.
    actor_kind = models.CharField(
        "Loại tác nhân",
        max_length=16,
        choices=[(kind.value, kind.value) for kind in ActorKind],
    )
    actor_id = models.BigIntegerField("Id tác nhân", null=True, blank=True)
    on_behalf_of = models.BigIntegerField(
        "Làm thay cho (id User)",
        null=True,
        blank=True,
    )
    correlation_id = models.UUIDField("Mã lời gọi")

    class Meta:
        verbose_name = "Sự kiện vị trí"
        verbose_name_plural = "Sổ sự kiện vị trí"
        indexes = [
            # Lọc và hiển thị theo thời điểm (gộp sự kiện sắp theo id, khóa chính).
            models.Index(fields=["occurred_at", "id"], name="audit_event_time_idx"),
            # Vòng đời một lượt container (story 2.9).
            models.Index(
                fields=["container_id", "occurred_at", "id"],
                name="audit_event_container_idx",
            ),
        ]
        constraints = [
            *SOURCE_SLOT.constraints("audit_event"),
            *TARGET_SLOT.constraints("audit_event"),
            models.CheckConstraint(
                condition=models.Q(kind__in=EVENT_KINDS),
                name="audit_event_kind_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(cause__in=EVENT_CAUSES),
                name="audit_event_cause_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(actor_kind__in=[kind.value for kind in ActorKind]),
                name="audit_event_actor_kind_valid",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(kind="PLACE")
                    & _slot_absent(SOURCE_SLOT)
                    & _slot_present(TARGET_SLOT)
                    & models.Q(exit_via="")
                )
                | (
                    models.Q(kind="MOVE")
                    & _slot_present(SOURCE_SLOT)
                    & _slot_present(TARGET_SLOT)
                    & models.Q(exit_via="")
                )
                | (
                    models.Q(kind="REMOVE")
                    & _slot_present(SOURCE_SLOT)
                    & _slot_absent(TARGET_SLOT)
                    & models.Q(exit_via__in=YARD_EXITS)
                )
                | (
                    models.Q(kind__in=MILESTONE_KINDS)
                    & _slot_absent(SOURCE_SLOT)
                    & _slot_absent(TARGET_SLOT)
                    & models.Q(exit_via="")
                ),
                name="audit_event_shape_by_kind",
            ),
            models.CheckConstraint(
                condition=~models.Q(cause="ORDER")
                | (
                    models.Q(order_id__isnull=False)
                    & ~models.Q(order_kind="")
                    & (
                        models.Q(equipment_id__isnull=False)
                        | models.Q(kind__in=MILESTONE_KINDS)
                    )
                ),
                name="audit_event_order_when_cause_order",
            ),
            models.CheckConstraint(
                condition=models.Q(cause="UNDO", reverses_id__isnull=False)
                | (~models.Q(cause="UNDO") & models.Q(reverses_id__isnull=True)),
                name="audit_event_reverses_iff_undo",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.container_number}"
