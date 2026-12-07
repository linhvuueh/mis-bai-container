"""Bảng của `containers`. Story nào cần bảng thì mới tạo (AD-3)."""

from decimal import Decimal

from django.conf import settings
from django.db.models import CASCADE
from django.db.models import PROTECT
from django.db.models import CharField
from django.db.models import CheckConstraint
from django.db.models import DateTimeField
from django.db.models import DecimalField
from django.db.models import ForeignKey
from django.db.models import Func
from django.db.models import Index
from django.db.models import JSONField
from django.db.models import Model
from django.db.models import PositiveIntegerField
from django.db.models import Q
from django.db.models import UniqueConstraint

# Giá trị chép từ `containers/rules/visit.py` (`Stage`, `CLOSED_STAGES`, `ExitVia`,
# `CustomsStatus`, `AlertKind`, `AlertStatus`, `IMDG_CLASSES`, độ dài, khoảng nhiệt
# độ), `containers/rules/facts.py` (`CargoKind`), `containers/rules/iso6346.py`
# (`NUMBER_PATTERN`) và `catalog/rules/layout.py` (`BlockDirection`): models là lớp
# dưới cùng nên không import rules (AD-2). `containers/tests/test_models.py` giữ hai
# bên khớp nhau.
STAGES = ("EXPECTED", "IN_YARD", "ON_TRUCK", "DEPARTED", "VOID")
CLOSED_STAGES = ("DEPARTED", "VOID")
STAGE_DEPARTED = "DEPARTED"
EXIT_VIAS = ("VESSEL", "GATE")
DIRECTIONS = ("EXPORT", "IMPORT", "EMPTY")
DIRECTION_EMPTY = "EMPTY"
CARGO_KINDS = ("GP", "RF", "DG")
KIND_DG = "DG"
KIND_RF = "RF"
CUSTOMS_STATUSES = ("CLEARED", "NOT_CLEARED")
ALERT_KINDS = (
    "ATTRIBUTE_MISMATCH",
    "VGM_EXCEEDED",
    "SEAL_MISMATCH",
    "CONTAINER_MISMATCH",
    "HC_VIOLATION",
)
ALERT_STATUSES = ("OPEN", "RESOLVED")
IMDG_CLASSES = (
    "1.1",
    "1.2",
    "1.3",
    "1.4",
    "1.5",
    "1.6",
    "2.1",
    "2.2",
    "2.3",
    "3",
    "4.1",
    "4.2",
    "4.3",
    "5.1",
    "5.2",
    "6.1",
    "6.2",
    "7",
    "8",
    "9",
)
# Regex POSIX của PostgreSQL: `$` chỉ khớp cuối chuỗi.
NUMBER_REGEX = r"^[A-Z]{3}[UJZ][0-9]{7}$"
NUMBER_LENGTH = 11
SEAL_NO_MAX_LENGTH = 20
POD_LENGTH = 5
LINE_MAX_LENGTH = 60
MIN_TEMPERATURE_C = Decimal("-40.0")
MAX_TEMPERATURE_C = Decimal("30.0")

# Tên ràng buộc được services đọc khi hai lần tạo lượt đồng thời cùng số container.
OPEN_NUMBER_UNIQUE = "containers_container_open_number_unique"
# Index btree trên số container của mọi lượt, kể cả lượt đã đóng: tra cứu theo số
# (story 2.9). Unique một phần ở trên chỉ phủ các lượt đang mở.
NUMBER_INDEX = "containers_number_idx"


class Container(Model):
    """Một lượt vào cảng của một container (AD-8; story 2.5).

    Chỉ `containers.services` ghi (`ensure_visit` là nơi duy nhất tạo lượt, `set_stage`
    đổi giai đoạn). Luật ở `containers/rules/`; CSDL giữ phần không được sai dù ghi
    không qua service (seed, factory):
    - số container unique trong các lượt chưa DEPARTED/VOID, đúng dạng (liền, chữ hoa,
      chữ thứ tư U/J/Z; chữ số kiểm tra ISO 6346 chỉ rules kiểm);
    - các enum; DG có lớp IMDG dạng chuẩn, loại khác để trống; nhiệt độ cài đặt chỉ RF,
      trong khoảng; container rỗng không là DG; VGM > 0;
    - nơi rời (`exit_via`) có khi và chỉ khi DEPARTED.
    Chuỗi trống ("") là không có giá trị (`imdg_class`, `seal_no`, `pod`, `line`,
    `exit_via`). Container xuất kế thừa cut-off của chuyến (`vessel_visit.cutoff`),
    không lưu cột riêng.
    """

    number = CharField("Số container", max_length=NUMBER_LENGTH)
    stage = CharField(
        "Giai đoạn",
        max_length=16,
        choices=[(value, value) for value in STAGES],
        default="EXPECTED",
    )
    exit_via = CharField(
        "Nơi rời",
        max_length=8,
        choices=[(value, value) for value in EXIT_VIAS],
        blank=True,
        default="",
    )
    direction = CharField(
        "Hướng hàng",
        max_length=8,
        choices=[(value, value) for value in DIRECTIONS],
    )
    kind = CharField(
        "Loại hàng",
        max_length=2,
        choices=[(value, value) for value in CARGO_KINDS],
    )
    imdg_class = CharField("Lớp IMDG", max_length=3, blank=True, default="")
    vgm_kg = PositiveIntegerField("VGM (kg)", null=True, blank=True)
    set_temperature_c = DecimalField(
        "Nhiệt độ cài đặt (°C)",
        max_digits=3,
        decimal_places=1,
        null=True,
        blank=True,
    )
    seal_no = CharField(
        "Số seal",
        max_length=SEAL_NO_MAX_LENGTH,
        blank=True,
        default="",
    )
    customs_status = CharField(
        "Hải quan",
        max_length=16,
        choices=[(value, value) for value in CUSTOMS_STATUSES],
        default="NOT_CLEARED",
    )
    # Chuyến tàu của lượt (hàng xuất: chuyến xếp, hàng nhập: chuyến dỡ). PROTECT: không
    # xóa được chuyến còn container (API không có lệnh xóa chuyến).
    vessel_visit = ForeignKey(
        "catalog.VesselVisit",
        verbose_name="Chuyến tàu",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="containers",
    )
    pod = CharField("Cảng đích", max_length=POD_LENGTH, blank=True, default="")
    # Hãng tàu, chỉ để hiển thị.
    line = CharField("Hãng tàu", max_length=LINE_MAX_LENGTH, blank=True, default="")
    created_at = DateTimeField(
        "Thời điểm tạo",
        db_default=Func(function="mis_now", output_field=DateTimeField()),
    )

    class Meta:
        verbose_name = "Container (lượt)"
        verbose_name_plural = "Container (lượt)"
        indexes = [Index(fields=["number"], name=NUMBER_INDEX)]
        constraints = [
            UniqueConstraint(
                fields=["number"],
                condition=~Q(stage__in=CLOSED_STAGES),
                name=OPEN_NUMBER_UNIQUE,
            ),
            CheckConstraint(
                condition=Q(number__regex=NUMBER_REGEX),
                name="containers_container_number_valid",
            ),
            CheckConstraint(
                condition=Q(stage__in=STAGES),
                name="containers_container_stage_valid",
            ),
            CheckConstraint(
                condition=Q(direction__in=DIRECTIONS),
                name="containers_container_direction_valid",
            ),
            CheckConstraint(
                condition=Q(kind__in=CARGO_KINDS),
                name="containers_container_kind_valid",
            ),
            CheckConstraint(
                condition=Q(customs_status__in=CUSTOMS_STATUSES),
                name="containers_container_customs_status_valid",
            ),
            CheckConstraint(
                condition=(Q(stage=STAGE_DEPARTED) & Q(exit_via__in=EXIT_VIAS))
                | (~Q(stage=STAGE_DEPARTED) & Q(exit_via="")),
                name="containers_container_exit_via_when_departed",
            ),
            CheckConstraint(
                condition=(Q(kind=KIND_DG) & Q(imdg_class__in=IMDG_CLASSES))
                | (~Q(kind=KIND_DG) & Q(imdg_class="")),
                name="containers_container_imdg_class_only_dg",
            ),
            CheckConstraint(
                condition=Q(set_temperature_c__isnull=True)
                | Q(
                    kind=KIND_RF,
                    set_temperature_c__gte=MIN_TEMPERATURE_C,
                    set_temperature_c__lte=MAX_TEMPERATURE_C,
                ),
                name="containers_container_temperature_only_rf",
            ),
            CheckConstraint(
                condition=~Q(direction=DIRECTION_EMPTY, kind=KIND_DG),
                name="containers_container_empty_not_dg",
            ),
            CheckConstraint(
                condition=Q(vgm_kg__isnull=True) | Q(vgm_kg__gt=0),
                name="containers_container_vgm_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.number} ({self.stage})"


class Alert(Model):
    """Một cảnh báo của một lượt container (story 2.5; gỡ cảnh báo ở Epic 3).

    Chỉ `containers.services.open_alert()` mở. `detail` là câu tiếng Việt cho người
    đọc; `data` là dữ kiện máy đọc (vd. trường lệch kèm giá trị cũ và mới), cũng dùng
    để không mở trùng (cùng `kind`, cùng `data`, đang OPEN).
    """

    container = ForeignKey(
        Container,
        verbose_name="Container",
        on_delete=CASCADE,
        related_name="alerts",
    )
    kind = CharField(
        "Loại cảnh báo",
        max_length=24,
        choices=[(value, value) for value in ALERT_KINDS],
    )
    status = CharField(
        "Trạng thái",
        max_length=16,
        choices=[(value, value) for value in ALERT_STATUSES],
        default="OPEN",
    )
    detail = CharField("Chi tiết", max_length=500)
    data = JSONField("Dữ kiện", default=dict, blank=True)
    opened_at = DateTimeField(
        "Thời điểm mở",
        db_default=Func(function="mis_now", output_field=DateTimeField()),
    )
    # Gỡ cảnh báo: để dành Epic 3.
    resolved_at = DateTimeField("Thời điểm gỡ", null=True, blank=True)
    resolved_by = ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Người gỡ",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    resolve_reason = CharField("Lý do gỡ", max_length=500, blank=True, default="")

    class Meta:
        verbose_name = "Cảnh báo container"
        verbose_name_plural = "Cảnh báo container"
        constraints = [
            CheckConstraint(
                condition=Q(kind__in=ALERT_KINDS),
                name="containers_alert_kind_valid",
            ),
            CheckConstraint(
                condition=Q(status__in=ALERT_STATUSES),
                name="containers_alert_status_valid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} ({self.status})"
