"""Bảng của `common`. Story nào cần bảng thì mới tạo (AD-3).

`IdempotencyRecord` (AD-26, story 1.8): mỗi dòng là một `Idempotency-Key` một người đã
dùng cho một đường dẫn, kèm phản hồi đã lưu. Chỉ `@entrypoint` đọc và ghi bảng này
(`mis/common/idempotency.py`); service bên trong không chạm tới.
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
    # `now()` của PostgreSQL: lúc transaction giành key bắt đầu. Quá 24 giờ thì coi như
    # không có (kiểm lúc đọc; dọn bảng ở story 2.10).
    created_at = models.DateTimeField(
        "Thời điểm tạo",
        db_default=models.Func(function="now", output_field=models.DateTimeField()),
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
