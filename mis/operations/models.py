"""Bảng của `operations`. Story nào cần bảng thì mới tạo (AD-3)."""

from django.conf import settings
from django.db.models import CASCADE
from django.db.models import SET_NULL
from django.db.models import CharField
from django.db.models import CheckConstraint
from django.db.models import DateField
from django.db.models import DateTimeField
from django.db.models import ForeignKey
from django.db.models import Func
from django.db.models import Index
from django.db.models import Model
from django.db.models import Q
from django.db.models import UniqueConstraint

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
    return Func(function="now", output_field=DateTimeField())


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
