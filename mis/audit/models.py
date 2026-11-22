"""Bảng của `audit` (AD-3, AD-10). Story nào cần bảng thì mới tạo.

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


class AuditEntry(models.Model):
    # `now()` của PostgreSQL (AD-10): thời điểm bắt đầu transaction ghi, nên mọi bản
    # ghi của một lời gọi @entrypoint cùng thời điểm. Không dùng `Now()` của Django:
    # trên PostgreSQL nó là STATEMENT_TIMESTAMP().
    occurred_at = models.DateTimeField(
        "Thời điểm",
        db_default=models.Func(function="now", output_field=models.DateTimeField()),
    )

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
