"""Bảng của `gate`. Story nào cần bảng thì mới tạo (AD-3)."""

from decimal import Decimal

from django.conf import settings
from django.db.models import PROTECT
from django.db.models import SET_NULL
from django.db.models import BooleanField
from django.db.models import CharField
from django.db.models import CheckConstraint
from django.db.models import DateField
from django.db.models import DateTimeField
from django.db.models import DecimalField
from django.db.models import ForeignKey
from django.db.models import Func
from django.db.models import Index
from django.db.models import Model
from django.db.models import OneToOneField
from django.db.models import PositiveIntegerField
from django.db.models import Q
from django.db.models import UniqueConstraint

# Giá trị chép từ `gate/rules/transaction.py` (`TransactionKind`, `TransactionStatus`,
# `OPEN_STATUSES`, `TruckVisitStatus`, `DOCUMENT_MAX_LENGTH`,
# `REJECT_REASON_MAX_LENGTH`) và `containers/rules` (`CargoKind`, độ dài, khoảng nhiệt
# độ): models là lớp dưới cùng nên không import rules (AD-2).
# `gate/tests/test_models.py` giữ hai bên khớp nhau.
KINDS = ("EXPORT_DROP", "IMPORT_PICKUP", "EMPTY_DROP", "EMPTY_PICKUP")
KIND_EXPORT_DROP = "EXPORT_DROP"
STATUSES = ("PENDING", "APPROVED", "REJECTED", "CLOSED")
TRUCK_VISIT_STATUSES = (
    "APPROVED",
    "GATE_IN_PENDING",
    "GATED_IN",
    "GATED_OUT",
    "CLOSED",
)
# Mã `GD-`/`LX-` của `common.codes.next_code`: tiền tố, gạch nối, ít nhất 6 chữ số.
CODE_MAX_LENGTH = 20
OPEN_STATUSES = ("PENDING", "APPROVED")
CARGO_KINDS = ("GP", "RF", "DG")
DOCUMENT_MAX_LENGTH = 35
IMDG_CLASS_MAX_LENGTH = 3
SEAL_NO_MAX_LENGTH = 20
LINE_MAX_LENGTH = 60
REJECT_REASON_MAX_LENGTH = 500
# Lý do đóng lượt xe (retro Epic 5 A5), bằng `common.rules.reason`.
CLOSE_REASON_MAX_LENGTH = 500
# Gate-in (story 5.4 phần A), chép từ `gate/rules/gate_in.py` và `catalog` (mã làn).
GATED_STATUSES = ("GATED_IN", "GATED_OUT")
LANE_CODE_MAX_LENGTH = 8
PLATE_NO_MAX_LENGTH = 15
DRIVER_NAME_MAX_LENGTH = 100
LANE_ATTEMPT_KINDS = (
    "HELD",
    "SEAL_MISMATCH",
    "CONTAINER_MISMATCH",
    "NO_FEASIBLE_SLOT",
    "PICKUP_NOT_DONE",
)
LANE_ATTEMPT_STATUSES = ("OPEN", "RESOLVED", "DISMISSED")
MIN_TEMPERATURE_C = Decimal("-40.0")
MAX_TEMPERATURE_C = Decimal("30.0")

# Tên ràng buộc được services đọc khi hai lần đăng ký đồng thời cùng container, cùng
# loại (409 TRANSACTION_OPEN, không 500).
OPEN_TRANSACTION_UNIQUE = "gate_gatetransaction_open_unique"
DECISION_MATCHES_STATUS = "gate_gatetransaction_decision_matches_status"


def _now() -> Func:
    return Func(function="mis_now", output_field=DateTimeField())


class GateTransaction(Model):
    """Một giao dịch cổng Khách hàng đăng ký trước khi xe tới (FR-04, FR-05; story 3.1).

    Chỉ `gate.services` ghi. Loại giao dịch: hạ hàng xuất, lấy hàng nhập, hạ rỗng, lấy
    rỗng. Trạng thái `PENDING → APPROVED | REJECTED` (duyệt, từ chối ở story 3.2);
    `APPROVED → CLOSED` khi Điều độ/Quản trị đóng lượt xe của giao dịch (retro Epic 5
    A5): giao dịch rời tập "đang mở", container đăng ký lại được.
    `container` là lượt container (dòng `containers.Container`) mà giao dịch gắn vào:
    hạ hàng tạo hoặc dùng lại lượt EXPECTED qua `containers.services.ensure_visit()`,
    lấy hàng gắn lượt đang IN_YARD.

    Luật ở `gate/rules/transaction.py`. CSDL giữ phần không được sai dù ghi không qua
    service:
    - các enum; chuyến có khi và chỉ khi hạ hàng xuất;
    - mỗi lượt container có tối đa một giao dịch cùng loại đang PENDING hoặc APPROVED.
    Chuỗi trống ("") là không có giá trị (chứng từ, `imdg_class`, `seal_no`, `line`,
    `reject_reason`).
    """

    company = ForeignKey(
        "identity.Company",
        verbose_name="Doanh nghiệp",
        on_delete=PROTECT,
        related_name="gate_transactions",
    )
    container = ForeignKey(
        "containers.Container",
        verbose_name="Lượt container",
        on_delete=PROTECT,
        related_name="gate_transactions",
    )
    # Chuyến xếp của hàng xuất; null với mọi loại khác.
    vessel_visit = ForeignKey(
        "catalog.VesselVisit",
        verbose_name="Chuyến tàu",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="gate_transactions",
    )
    created_by = ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Người đăng ký",
        on_delete=PROTECT,
        related_name="+",
    )
    kind = CharField(
        "Loại giao dịch",
        max_length=16,
        choices=[(value, value) for value in KINDS],
    )
    status = CharField(
        "Trạng thái",
        max_length=16,
        choices=[(value, value) for value in STATUSES],
        default="PENDING",
    )
    booking_no = CharField(
        "Số booking",
        max_length=DOCUMENT_MAX_LENGTH,
        blank=True,
        default="",
    )
    declaration_no = CharField(
        "Số tờ khai",
        max_length=DOCUMENT_MAX_LENGTH,
        blank=True,
        default="",
    )
    # Lệnh giao hàng (lấy hàng nhập), số chứng từ (hạ rỗng) hoặc lệnh trả rỗng (lấy
    # rỗng).
    document_no = CharField(
        "Số chứng từ",
        max_length=DOCUMENT_MAX_LENGTH,
        blank=True,
        default="",
    )
    # Hạ hàng: loại khai; lấy hàng: chép từ lượt container lúc đăng ký.
    cargo_kind = CharField(
        "Loại hàng",
        max_length=2,
        choices=[(value, value) for value in CARGO_KINDS],
    )
    vgm_kg = PositiveIntegerField("VGM (kg)", null=True, blank=True)
    imdg_class = CharField(
        "Lớp IMDG",
        max_length=IMDG_CLASS_MAX_LENGTH,
        blank=True,
        default="",
    )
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
    line = CharField("Hãng tàu", max_length=LINE_MAX_LENGTH, blank=True, default="")
    expected_date = DateField("Ngày dự kiến")
    # Giao dịch này tạo lượt EXPECTED (không dùng lại lượt đã có): từ chối ở story 3.2
    # thì chuyển lượt đó sang VOID.
    visit_created = BooleanField("Tạo lượt container", default=False)
    reject_reason = CharField(
        "Lý do từ chối",
        max_length=REJECT_REASON_MAX_LENGTH,
        blank=True,
        default="",
    )
    # Mã giao dịch `GD-xxxxxx` (`common.codes`), cấp khi GATE duyệt (story 3.2); null
    # tới lúc đó (giao dịch từ chối không có mã).
    code = CharField(
        "Mã giao dịch",
        max_length=CODE_MAX_LENGTH,
        unique=True,
        null=True,
        blank=True,
    )
    # GATE duyệt hoặc từ chối: lúc nào, ai (story 3.2). Null khi còn PENDING.
    decided_at = DateTimeField("Thời điểm quyết", null=True, blank=True)
    decided_by = ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Người quyết",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = DateTimeField("Thời điểm đăng ký", db_default=_now())
    updated_at = DateTimeField("Thời điểm cập nhật", db_default=_now())

    class Meta:
        verbose_name = "Giao dịch cổng"
        verbose_name_plural = "Giao dịch cổng"
        indexes = [
            Index(
                fields=["company", "-created_at", "-id"],
                name="gate_tx_company_created_idx",
            ),
            Index(fields=["-created_at", "-id"], name="gate_tx_created_idx"),
        ]
        constraints = [
            UniqueConstraint(
                fields=["container", "kind"],
                condition=Q(status__in=OPEN_STATUSES),
                name=OPEN_TRANSACTION_UNIQUE,
            ),
            CheckConstraint(
                condition=Q(kind__in=KINDS),
                name="gate_gatetransaction_kind_valid",
            ),
            CheckConstraint(
                condition=Q(status__in=STATUSES),
                name="gate_gatetransaction_status_valid",
            ),
            CheckConstraint(
                condition=Q(cargo_kind__in=CARGO_KINDS),
                name="gate_gatetransaction_cargo_kind_valid",
            ),
            CheckConstraint(
                condition=(Q(kind=KIND_EXPORT_DROP) & Q(vessel_visit__isnull=False))
                | (~Q(kind=KIND_EXPORT_DROP) & Q(vessel_visit__isnull=True)),
                name="gate_gatetransaction_vessel_visit_only_export_drop",
            ),
            # Trường quyết khớp trạng thái (story 3.2): chờ thì chưa có mã, chưa ai
            # quyết; duyệt thì có mã `GD-`, lúc và người duyệt; từ chối thì không mã,
            # có lúc, người và lý do; đã đóng (retro Epic 5 A5) giữ mã và người duyệt
            # như lúc duyệt. Trạng thái lạ để ràng buộc enum báo.
            CheckConstraint(
                condition=~Q(status__in=STATUSES)
                | Q(
                    status="PENDING",
                    code__isnull=True,
                    decided_at__isnull=True,
                    decided_by__isnull=True,
                )
                | Q(
                    status__in=("APPROVED", "CLOSED"),
                    code__isnull=False,
                    decided_at__isnull=False,
                    decided_by__isnull=False,
                )
                | (
                    Q(
                        status="REJECTED",
                        code__isnull=True,
                        decided_at__isnull=False,
                        decided_by__isnull=False,
                    )
                    & ~Q(reject_reason="")
                ),
                name=DECISION_MATCHES_STATUS,
            ),
            CheckConstraint(
                condition=Q(vgm_kg__isnull=True) | Q(vgm_kg__gt=0),
                name="gate_gatetransaction_vgm_positive",
            ),
            CheckConstraint(
                condition=Q(set_temperature_c__isnull=True)
                | Q(
                    set_temperature_c__gte=MIN_TEMPERATURE_C,
                    set_temperature_c__lte=MAX_TEMPERATURE_C,
                ),
                name="gate_gatetransaction_temperature_range",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} #{self.pk} ({self.status})"


class TruckVisit(Model):
    """Một lượt xe (story 3.2): tạo cùng lúc GATE duyệt giao dịch, mã `LX-xxxxxx`
    (`common.codes`) để tài xế đọc ở cổng (FR-04).

    Chỉ `gate.services` ghi. Mỗi giao dịch đã duyệt có đúng một lượt xe. Trạng thái
    `APPROVED → GATE_IN_PENDING → GATED_IN → GATED_OUT` (enum đủ theo spine; luật chuyển
    ở `gate/rules/gate_in.py`); story 3.2 chỉ tạo `APPROVED`.

    Gate-in hạ hàng (story 5.4 phần A): `gate_order` là lệnh `YARD_IN` của lượt (mỗi
    lệnh của tối đa một lượt; lượt `GATE_IN_PENDING` luôn có; MIS gỡ khi hủy lệnh vì
    không còn ô). Khóa ngoại SET_NULL, nhưng lệnh chỉ bị xóa bởi lệnh dọn e2e, sau khi
    đã xóa lượt; lượt `GATE_IN_PENDING` mà lệnh bị xóa thì CheckConstraint chặn;
    `lane_in` mã làn vào lúc xác nhận; `gated_in_at` giờ CSDL lúc giữ được ô. Biển số,
    tên tài xế, seal nhập (dữ liệu cá nhân, NFR-17) chỉ lưu ở đây, không vào nhật ký
    hay sổ sự kiện. Chuỗi trống ("") là không có giá trị.

    Gate-out (story 5.8 phần A): `lane_out` mã làn ra lúc xác nhận gate-out,
    `gated_out_at` giờ CSDL lúc đó; lượt `GATED_OUT` luôn có cả hai.

    Đóng lượt (retro Epic 5 A5): Điều độ/Quản trị đóng lượt chưa ra cổng (`APPROVED`,
    `GATE_IN_PENDING`, `GATED_IN`) kèm lý do: lượt `CLOSED` (trạng thái cuối),
    `closed_at` giờ lúc đóng, `close_reason` lý do (không phải dữ liệu cá nhân; Khách
    hàng không thấy). Lượt đóng không có `lane_out`/`gated_out_at`: không phải xe ra
    cổng thật. `gate_order` giữ lệnh cổng cũ (đã hủy hoặc đã xong) để tra lại.
    """

    code = CharField("Mã lượt xe", max_length=CODE_MAX_LENGTH, unique=True)
    transaction = OneToOneField(
        GateTransaction,
        verbose_name="Giao dịch cổng",
        on_delete=PROTECT,
        related_name="truck_visit",
    )
    status = CharField(
        "Trạng thái",
        max_length=16,
        choices=[(value, value) for value in TRUCK_VISIT_STATUSES],
        default="APPROVED",
    )
    created_at = DateTimeField("Thời điểm tạo", db_default=_now())
    updated_at = DateTimeField("Thời điểm cập nhật", db_default=_now())
    gate_order = ForeignKey(
        "operations.WorkOrder",
        verbose_name="Lệnh cổng",
        on_delete=SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    lane_in = CharField(
        "Làn vào",
        max_length=LANE_CODE_MAX_LENGTH,
        blank=True,
        default="",
    )
    gated_in_at = DateTimeField("Thời điểm vào cổng", null=True, blank=True)
    plate_no = CharField(
        "Biển số xe",
        max_length=PLATE_NO_MAX_LENGTH,
        blank=True,
        default="",
    )
    driver_name = CharField(
        "Tên tài xế",
        max_length=DRIVER_NAME_MAX_LENGTH,
        blank=True,
        default="",
    )
    seal_observed = CharField(
        "Seal ghi nhận ở cổng",
        max_length=SEAL_NO_MAX_LENGTH,
        blank=True,
        default="",
    )
    lane_out = CharField(
        "Làn ra",
        max_length=LANE_CODE_MAX_LENGTH,
        blank=True,
        default="",
    )
    gated_out_at = DateTimeField("Thời điểm ra cổng", null=True, blank=True)
    closed_at = DateTimeField("Thời điểm đóng", null=True, blank=True)
    close_reason = CharField(
        "Lý do đóng",
        max_length=CLOSE_REASON_MAX_LENGTH,
        blank=True,
        default="",
    )

    class Meta:
        verbose_name = "Lượt xe"
        verbose_name_plural = "Lượt xe"
        constraints = [
            CheckConstraint(
                condition=Q(status__in=TRUCK_VISIT_STATUSES),
                name="gate_truckvisit_status_valid",
            ),
            # Lượt đã vào cổng thì có giờ vào cổng và làn vào.
            CheckConstraint(
                condition=~Q(status__in=GATED_STATUSES)
                | (Q(gated_in_at__isnull=False) & ~Q(lane_in="")),
                name="gate_truckvisit_gated_in_has_time",
            ),
            # Lượt đã ra cổng thì có giờ ra cổng và làn ra (story 5.8 phần A).
            CheckConstraint(
                condition=~Q(status="GATED_OUT")
                | (Q(gated_out_at__isnull=False) & ~Q(lane_out="")),
                name="gate_truckvisit_gated_out_has_time",
            ),
            # Lượt đã đóng (retro Epic 5 A5) có giờ đóng và lý do; lượt khác thì không.
            CheckConstraint(
                condition=(
                    Q(status="CLOSED", closed_at__isnull=False) & ~Q(close_reason="")
                )
                | (~Q(status="CLOSED") & Q(closed_at__isnull=True, close_reason="")),
                name="gate_truckvisit_closed_has_time",
            ),
            # Lượt chờ ô luôn trỏ tới lệnh cổng đang xin ô cho nó.
            CheckConstraint(
                condition=~Q(status="GATE_IN_PENDING") | Q(gate_order__isnull=False),
                name="gate_truckvisit_pending_has_order",
            ),
            # Một lệnh cổng thuộc tối đa một lượt xe.
            UniqueConstraint(
                fields=["gate_order"],
                condition=Q(gate_order__isnull=False),
                name="gate_truckvisit_one_visit_per_gate_order",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} ({self.status})"


# Giá trị chép từ `gate/rules/photos.py` (`PhotoSource`, `STORAGE_NAME_MAX_LENGTH`);
# `gate/tests/test_models.py` giữ hai bên khớp nhau.
PHOTO_SOURCES = ("CAMERA", "LIBRARY")
PHOTO_STORAGE_NAME_MAX_LENGTH = 255


class GatePhoto(Model):
    """Một ảnh gate của lượt xe (FR-07, NFR-17; story 5.3 phần A).

    Chỉ `gate.services` ghi. File nằm trong kho riêng (`STORAGES["private"]`) dưới tên
    `storage_name`; không FileField, không URL công khai, file chỉ ra ngoài qua API có
    kiểm quyền. Ảnh tải lên ở dạng chưa xác nhận (`confirmed_at` null); xác nhận gate-in
    (story 5.4) mới gắn chính thức. Ảnh chưa xác nhận quá hạn bị `worker-tasks` xóa
    (index một phần theo `created_at`).
    """

    truck_visit = ForeignKey(
        TruckVisit,
        verbose_name="Lượt xe",
        on_delete=PROTECT,
        related_name="photos",
    )
    # Đường dẫn tương đối trong kho riêng, vd. `gate-photos/2026/12/<uuid4>.jpg`.
    storage_name = CharField(
        "Tên file trong kho riêng",
        max_length=PHOTO_STORAGE_NAME_MAX_LENGTH,
        unique=True,
    )
    source = CharField(
        "Nguồn ảnh",
        max_length=8,
        choices=[(value, value) for value in PHOTO_SOURCES],
    )
    # Giờ máy chủ lúc nhận ảnh (không tin giờ của điện thoại hay EXIF).
    captured_at = DateTimeField("Thời điểm nhận ảnh")
    uploaded_by = ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Người tải lên",
        on_delete=PROTECT,
        related_name="+",
    )
    confirmed_at = DateTimeField("Thời điểm xác nhận", null=True, blank=True)
    width = PositiveIntegerField("Chiều rộng (px)")
    height = PositiveIntegerField("Chiều cao (px)")
    size_bytes = PositiveIntegerField("Dung lượng (byte)")
    created_at = DateTimeField("Thời điểm tạo", db_default=_now())

    class Meta:
        verbose_name = "Ảnh gate"
        verbose_name_plural = "Ảnh gate"
        indexes = [
            Index(
                fields=["created_at"],
                condition=Q(confirmed_at__isnull=True),
                name="gate_photo_unconfirmed_idx",
            ),
        ]
        constraints = [
            CheckConstraint(
                condition=Q(source__in=PHOTO_SOURCES),
                name="gate_gatephoto_source_valid",
            ),
            CheckConstraint(
                condition=Q(width__gt=0, height__gt=0, size_bytes__gt=0),
                name="gate_gatephoto_dimensions_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"Ảnh #{self.pk} ({self.source})"


class LaneAttempt(Model):
    """Một lần thử ở làn chưa xong của lượt xe (AD-24, "Xe đang chờ"; story 5.4 phần A).

    Chỉ `gate.services` ghi. Trạng thái `OPEN → RESOLVED | DISMISSED`; mỗi lượt có tối
    đa một dòng `OPEN` cho mỗi loại (unique một phần). Story 5.4 phần A chỉ tạo
    `NO_FEASIBLE_SLOT` (MIS hủy lệnh cổng vì không còn ô); xác nhận gate-in lại đóng
    dòng `OPEN` cũ, giữ được ô thì `RESOLVED`. Không chứa dữ liệu cá nhân.
    """

    truck_visit = ForeignKey(
        TruckVisit,
        verbose_name="Lượt xe",
        on_delete=PROTECT,
        related_name="lane_attempts",
    )
    lane = CharField("Mã làn", max_length=LANE_CODE_MAX_LENGTH)
    kind = CharField(
        "Loại",
        max_length=20,
        choices=[(value, value) for value in LANE_ATTEMPT_KINDS],
    )
    status = CharField(
        "Trạng thái",
        max_length=12,
        choices=[(value, value) for value in LANE_ATTEMPT_STATUSES],
        default="OPEN",
    )
    created_at = DateTimeField("Thời điểm tạo", db_default=_now())
    closed_at = DateTimeField("Thời điểm đóng", null=True, blank=True)

    class Meta:
        verbose_name = "Lần thử ở làn"
        verbose_name_plural = "Lần thử ở làn"
        constraints = [
            CheckConstraint(
                condition=Q(kind__in=LANE_ATTEMPT_KINDS),
                name="gate_laneattempt_kind_valid",
            ),
            CheckConstraint(
                condition=Q(status__in=LANE_ATTEMPT_STATUSES),
                name="gate_laneattempt_status_valid",
            ),
            # Dòng OPEN chưa đóng; dòng đã đóng có giờ đóng.
            CheckConstraint(
                condition=Q(status="OPEN", closed_at__isnull=True)
                | (~Q(status="OPEN") & Q(closed_at__isnull=False)),
                name="gate_laneattempt_closed_at_by_status",
            ),
            UniqueConstraint(
                fields=["truck_visit", "kind"],
                condition=Q(status="OPEN"),
                name="gate_laneattempt_one_open_per_kind",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} ({self.status})"
