"""Bảng của `catalog`. Story nào cần bảng thì mới tạo (AD-3)."""

from django.db.models import PROTECT
from django.db.models import AutoField
from django.db.models import BooleanField
from django.db.models import CharField
from django.db.models import CheckConstraint
from django.db.models import DateTimeField
from django.db.models import F
from django.db.models import ForeignKey
from django.db.models import IntegerField
from django.db.models import Model
from django.db.models import PositiveIntegerField
from django.db.models import PositiveSmallIntegerField
from django.db.models import Q
from django.db.models import UniqueConstraint
from django.db.models.functions import Cast
from django.db.models.functions import Upper

# Giá trị chép từ `catalog/rules/layout.py` (`BLOCK_CODES`, `BlockDirection`,
# `SpecialZone`), `catalog/rules/equipment.py` (`EquipmentType`, `EquipmentStatus`,
# `CODE_PATTERN`), `catalog/rules/vessel_visit.py` (độ dài, `VOYAGE_NO_PATTERN`,
# `BERTHS`) và `catalog/rules/lane.py` (`LaneDirection`, `LANE_CODES`,
# `CODE_MAX_LENGTH`): models là lớp dưới cùng nên không import rules (AD-2).
# `catalog/tests/test_models.py` giữ hai bên khớp nhau.
BLOCK_CODES = tuple(f"{side}{number}" for side in ("F", "H") for number in range(1, 13))
DIRECTIONS = ("EXPORT", "IMPORT", "EMPTY")
SPECIAL_ZONES = ("NONE", "REEFER", "DG")
EQUIPMENT_TYPES = ("STS", "RTG")
EQUIPMENT_STATUSES = ("ACTIVE", "MAINTENANCE")
# Regex POSIX của PostgreSQL: `$` chỉ khớp cuối chuỗi (không khớp trước dấu xuống dòng).
EQUIPMENT_CODE_REGEX = r"^[A-Z0-9-]{2,20}$"
EQUIPMENT_RTG = "RTG"
VESSEL_NAME_MAX_LENGTH = 60
VOYAGE_NO_MAX_LENGTH = 20
LINE_MAX_LENGTH = 60
VOYAGE_NO_REGEX = r"^(?=.*[A-Z0-9])[A-Z0-9/-]{1,20}$"
# Tên tàu đã làm sạch thì không có khoảng trắng đầu/cuối hay hai khoảng trắng liền;
# chuỗi chỉ có khoảng trắng (kể cả rỗng) là rỗng.
SPACES_NOT_CLEANED_REGEX = r"^\s|\s$|\s\s"
BLANK_REGEX = r"^\s*$"
BERTHS = (1, 2)
LANE_DIRECTIONS = ("IN", "OUT")
LANE_CODES = tuple(
    f"{direction}-{number}" for direction in LANE_DIRECTIONS for number in range(1, 5)
)
LANE_CODE_MAX_LENGTH = 8


class Equipment(Model):
    """Một thiết bị: cẩu bờ STS hoặc cẩu bãi RTG (FR-03; story 2.2).

    Chỉ `operations.services` gọi ghi, qua hàm của `catalog.services` (AD-4). Luật mã
    ở `catalog/rules/equipment.py`; CSDL giữ phần không được sai dù ghi không qua
    service: mã duy nhất, đúng định dạng (chữ hoa, nên duy nhất cũng là duy nhất không
    phân biệt hoa thường), loại và trạng thái trong enum. Không xóa thiết bị, không
    đổi loại.
    """

    code = CharField("Mã thiết bị", max_length=20)
    type = CharField(
        "Loại",
        max_length=8,
        choices=[(value, value) for value in EQUIPMENT_TYPES],
    )
    status = CharField(
        "Trạng thái",
        max_length=16,
        choices=[(value, value) for value in EQUIPMENT_STATUSES],
        default="ACTIVE",
    )
    # Sửa đồng thời (AD-17): tăng khi mã, trạng thái hoặc tập block phụ trách đổi; lưu
    # (sửa mã, gán block) với version cũ thì 409 STALE_VERSION.
    version = PositiveIntegerField("Phiên bản", default=1)

    class Meta:
        verbose_name = "Thiết bị"
        verbose_name_plural = "Thiết bị"
        constraints = [
            # Tên ràng buộc được services đọc khi hai lần thêm hay sửa mã đồng thời
            # cùng ghi một mã (lần ghi sau trả 422 ở `code`, không 500).
            UniqueConstraint(fields=["code"], name="catalog_equipment_code_unique"),
            CheckConstraint(
                condition=Q(code__regex=EQUIPMENT_CODE_REGEX),
                name="catalog_equipment_code_valid",
            ),
            CheckConstraint(
                condition=Q(type__in=EQUIPMENT_TYPES),
                name="catalog_equipment_type_valid",
            ),
            CheckConstraint(
                condition=Q(status__in=EQUIPMENT_STATUSES),
                name="catalog_equipment_status_valid",
            ),
        ]

    def __str__(self) -> str:
        return self.code


class Block(Model):
    """Một block của bãi (FR-02, AD-6; story 2.1). Bãi có đúng 24 block F1-F12, H1-H12.

    Ô là giá trị ảo (block, bay, row, tier đánh số từ 1), không có bảng ô. Hai nhóm
    trường, mỗi nhóm một version (AD-4, AD-7):
    - "bố cục" (`layout_version`, story 2.1): chỉ `yard.services` gọi ghi qua hàm của
      `catalog.services`;
    - "RTG phụ trách" (`rtg`, `rtg_version`, story 2.2): chỉ `operations.services` gọi
      ghi qua hàm của `catalog.services`. Mỗi block tối đa một RTG; một RTG phụ trách
      được nhiều block. CSDL không kiểm loại của thiết bị được trỏ tới (muốn kiểm thì
      cần FK ghép `(rtg_id, rtg_type)` tới unique `(id, type)` của Equipment, hoặc
      trigger; repo chọn không làm): `operations.services` từ chối STS, và
      `catalog.services.write_rtg_assignment_core` có chốt chặn (ValueError).

    Luật bố cục (cận trên 99, `reefer_plugs` theo khu đặc biệt) ở
    `catalog/rules/layout.py`; CSDL giữ phần không được sai dù ghi không qua service:
    mã thuộc 24 mã và duy nhất, số dương, `tier_limit` ≤ `tiers`, `reefer_plugs` ≥ 0
    (ràng buộc sẵn có của `PositiveIntegerField`, tên
    `catalog_block_reefer_plugs_check`), ổ reefer chỉ ở khu Reefer và không quá
    row x bay x giới hạn tier, hướng hàng và khu đặc biệt trong enum.
    """

    # int4, không phải BigAutoField mặc định: id là key của khóa advisory `(BLOCK, id)`,
    # mà `pg_advisory_xact_lock(int, int)` chỉ nhận int4 (`common/locks.py`). Bãi chỉ có
    # 24 block nên không bao giờ chạm cận 2^31.
    id = AutoField(primary_key=True)
    code = CharField("Mã block", max_length=3)
    rows = PositiveSmallIntegerField("Số row")
    bays = PositiveSmallIntegerField("Số bay")
    tiers = PositiveSmallIntegerField("Số tier")
    tier_limit = PositiveSmallIntegerField("Giới hạn tier")
    direction = CharField(
        "Hướng hàng",
        max_length=8,
        choices=[(value, value) for value in DIRECTIONS],
    )
    special_zone = CharField(
        "Khu đặc biệt",
        max_length=8,
        choices=[(value, value) for value in SPECIAL_ZONES],
    )
    reefer_plugs = PositiveIntegerField("Số ổ cắm reefer", default=0)
    # Sửa đồng thời (AD-17): tăng ở mỗi lần sửa bố cục có thay đổi; lưu với version cũ
    # thì 409 STALE_VERSION.
    layout_version = PositiveIntegerField("Phiên bản bố cục", default=1)
    # RTG phụ trách (rỗng là chưa có). PROTECT: không xóa được thiết bị đang phụ trách
    # block (API không có lệnh xóa thiết bị).
    rtg = ForeignKey(
        Equipment,
        verbose_name="RTG phụ trách",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="blocks",
        limit_choices_to={"type": EQUIPMENT_RTG},
    )
    # Tăng mỗi lần block đổi RTG phụ trách (gán, chuyển sang RTG khác, bỏ gán).
    rtg_version = PositiveIntegerField("Phiên bản RTG phụ trách", default=1)
    # Mã block đã được dùng (story 2.5): bật khi lần đầu đặt hay dời container vào
    # block (`yard.services` gọi `catalog.services.mark_block_code_used`), không tắt
    # lại. `is_code_locked` của API đọc cột này. Mã block không sửa được qua API.
    code_used = BooleanField("Mã đã được dùng", default=False)

    class Meta:
        verbose_name = "Block"
        verbose_name_plural = "Block"
        constraints = [
            # Tên ràng buộc được services đọc khi hai lần nạp mặc định chạy đồng thời
            # (lần ghi sau trả 409, không 500).
            UniqueConstraint(fields=["code"], name="catalog_block_code_unique"),
            CheckConstraint(
                condition=Q(code__in=BLOCK_CODES),
                name="catalog_block_code_valid",
            ),
            CheckConstraint(
                condition=Q(rows__gt=0, bays__gt=0, tiers__gt=0, tier_limit__gt=0),
                name="catalog_block_dimensions_positive",
            ),
            CheckConstraint(
                condition=Q(tier_limit__lte=F("tiers")),
                name="catalog_block_tier_limit_within_tiers",
            ),
            CheckConstraint(
                condition=Q(special_zone="REEFER") | Q(reefer_plugs=0),
                name="catalog_block_reefer_plugs_only_in_reefer_zone",
            ),
            # Ép kiểu int4 trước khi nhân: tích của ba cột smallint là smallint, tràn ở
            # 32.767 (99 x 99 x 99 = 970.299).
            CheckConstraint(
                condition=Q(
                    reefer_plugs__lte=Cast("rows", IntegerField())
                    * F("bays")
                    * F("tier_limit"),
                ),
                name="catalog_block_reefer_plugs_within_slots",
            ),
            CheckConstraint(
                condition=Q(direction__in=DIRECTIONS),
                name="catalog_block_direction_valid",
            ),
            CheckConstraint(
                condition=Q(special_zone__in=SPECIAL_ZONES),
                name="catalog_block_special_zone_valid",
            ),
        ]

    def __str__(self) -> str:
        return self.code


class VesselVisit(Model):
    """Một chuyến tàu ghé cảng (FR-01; story 2.3): tên tàu, số chuyến, hãng tàu, bến,
    ETA, ETB, ETD, cut-off.

    Chỉ `operations.services` gọi ghi (thêm, sửa lịch, hủy chuyến), qua hàm của
    `catalog.services` (AD-4). Không xóa chuyến: hủy chuyến (story 6.6) chỉ đặt
    `cancelled_at`; chuyến đã hủy vẫn nằm trong sổ chuyến (D4) nhưng không sửa được,
    không dùng được cho K2, import hay giao dịch cổng. Chuyến nhận diện bằng cặp (tên
    tàu, số chuyến); API dùng `id` vì cặp này sửa được.

    Luật ở `catalog/rules/vessel_visit.py`. CSDL giữ phần không được sai dù ghi không
    qua service (seed, factory, import):
    - tên tàu bằng `upper()` của chính nó (theo PostgreSQL), không có khoảng trắng
      đầu/cuối hay hai khoảng trắng liền; số chuyến chỉ gồm chữ hoa, số, `-`, `/`, có ít
      nhất một chữ hoặc số. Nhờ vậy unique của cặp (tên tàu, số chuyến) cũng là unique
      không phân biệt hoa thường;
    - tên tàu và hãng tàu không rỗng, không chỉ có khoảng trắng;
    - bến 1 hoặc 2; ETA ≤ ETB ≤ ETD và cut-off trước ETB.
    CSDL không kiểm chuẩn hóa Unicode NFC, ký tự điều khiển hay độ dài tính sau chuẩn
    hóa: chỉ rules kiểm, nên ghi thẳng phải đưa giá trị đã qua các hàm `clean_*` của
    rules.
    Thời điểm lưu UTC (`timestamptz`).
    """

    vessel_name = CharField("Tên tàu", max_length=VESSEL_NAME_MAX_LENGTH)
    voyage_no = CharField("Số chuyến", max_length=VOYAGE_NO_MAX_LENGTH)
    line = CharField("Hãng tàu", max_length=LINE_MAX_LENGTH)
    berth = PositiveSmallIntegerField(
        "Bến",
        choices=[(value, str(value)) for value in BERTHS],
    )
    eta = DateTimeField("ETA")
    etb = DateTimeField("ETB")
    etd = DateTimeField("ETD")
    cutoff = DateTimeField("Cut-off")
    # Sửa đồng thời (AD-17): tăng ở mỗi lần sửa có thay đổi; lưu với version cũ thì 409
    # STALE_VERSION.
    version = PositiveIntegerField("Phiên bản", default=1)
    # Hủy chuyến (story 6.6): rỗng là chuyến còn dùng được. Đặt một lần, không bỏ hủy.
    cancelled_at = DateTimeField("Thời điểm hủy", null=True, blank=True)

    class Meta:
        verbose_name = "Tàu/chuyến"
        verbose_name_plural = "Tàu/chuyến"
        constraints = [
            # Tên ràng buộc được services đọc khi hai lần thêm hay sửa đồng thời cùng
            # ghi một cặp (lần ghi sau trả 422 ở `voyage_no`, không 500).
            UniqueConstraint(
                fields=["vessel_name", "voyage_no"],
                name="catalog_vesselvisit_vessel_voyage_unique",
            ),
            CheckConstraint(
                condition=Q(voyage_no__regex=VOYAGE_NO_REGEX),
                name="catalog_vesselvisit_voyage_no_valid",
            ),
            CheckConstraint(
                condition=Q(vessel_name=Upper("vessel_name")),
                name="catalog_vesselvisit_vessel_name_upper",
            ),
            CheckConstraint(
                condition=~Q(vessel_name__regex=SPACES_NOT_CLEANED_REGEX),
                name="catalog_vesselvisit_vessel_name_spaces",
            ),
            CheckConstraint(
                condition=~Q(vessel_name__regex=BLANK_REGEX)
                & ~Q(line__regex=BLANK_REGEX),
                name="catalog_vesselvisit_names_not_empty",
            ),
            CheckConstraint(
                condition=Q(berth__in=BERTHS),
                name="catalog_vesselvisit_berth_valid",
            ),
            CheckConstraint(
                condition=Q(
                    eta__lte=F("etb"),
                    etb__lte=F("etd"),
                    cutoff__lt=F("etb"),
                ),
                name="catalog_vesselvisit_schedule_order",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.vessel_name} / {self.voyage_no}"


class Lane(Model):
    """Một làn cổng (AD-18, AD-24; story 5.1 phần A): 4 làn vào `IN-1`…`IN-4` và 4 làn
    ra `OUT-1`…`OUT-4` `[GIẢ ĐỊNH]`.

    v1 không có API sửa làn: lệnh `seed_demo` (phần `catalog.seed.DEMO_LANES`) và lệnh
    `seed_lanes` tạo làn qua `catalog.services.create_lanes_core` (nhật ký
    `LANE_CREATE`). GATE chọn làn mình trực; làn đang chọn lưu trong phiên phía máy chủ
    (`gate.services`), không lưu theo người dùng trong CSDL. Epic 5 sau này ghi làn vào
    TruckVisit (5.4, 5.8).

    Luật ở `catalog/rules/lane.py` (tên hiển thị "Làn IN 3" tính từ mã, không lưu).
    CSDL giữ phần không được sai dù ghi không qua service: mã thuộc 8 mã và duy nhất,
    chiều trong enum và khớp phần đầu của mã.
    """

    code = CharField("Mã làn", max_length=LANE_CODE_MAX_LENGTH)
    direction = CharField(
        "Chiều",
        max_length=4,
        choices=[(value, value) for value in LANE_DIRECTIONS],
    )

    class Meta:
        verbose_name = "Làn cổng"
        verbose_name_plural = "Làn cổng"
        constraints = [
            # Tên ràng buộc được services đọc khi hai lần tạo làn chạy đồng thời (lần
            # ghi sau bỏ qua làn đã có, không 500).
            UniqueConstraint(fields=["code"], name="catalog_lane_code_unique"),
            CheckConstraint(
                condition=Q(code__in=LANE_CODES),
                name="catalog_lane_code_valid",
            ),
            CheckConstraint(
                condition=Q(direction__in=LANE_DIRECTIONS),
                name="catalog_lane_direction_valid",
            ),
            CheckConstraint(
                condition=Q(direction="IN", code__startswith="IN-")
                | Q(direction="OUT", code__startswith="OUT-"),
                name="catalog_lane_direction_matches_code",
            ),
        ]

    def __str__(self) -> str:
        return self.code
