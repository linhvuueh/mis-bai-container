"""Bảng của `catalog`. Story nào cần bảng thì mới tạo (AD-3)."""

from django.db.models import PROTECT
from django.db.models import AutoField
from django.db.models import CharField
from django.db.models import CheckConstraint
from django.db.models import F
from django.db.models import ForeignKey
from django.db.models import IntegerField
from django.db.models import Model
from django.db.models import PositiveIntegerField
from django.db.models import PositiveSmallIntegerField
from django.db.models import Q
from django.db.models import UniqueConstraint
from django.db.models.functions import Cast

# Giá trị chép từ `catalog/rules/layout.py` (`BLOCK_CODES`, `BlockDirection`,
# `SpecialZone`) và `catalog/rules/equipment.py` (`EquipmentType`, `EquipmentStatus`,
# `CODE_PATTERN`): models là lớp dưới cùng nên không import rules (AD-2).
# `catalog/tests/test_models.py` giữ hai bên khớp nhau.
BLOCK_CODES = tuple(f"{side}{number}" for side in ("F", "H") for number in range(1, 13))
DIRECTIONS = ("EXPORT", "IMPORT", "EMPTY")
SPECIAL_ZONES = ("NONE", "REEFER", "DG")
EQUIPMENT_TYPES = ("STS", "RTG")
EQUIPMENT_STATUSES = ("ACTIVE", "MAINTENANCE")
# Regex POSIX của PostgreSQL: `$` chỉ khớp cuối chuỗi (không khớp trước dấu xuống dòng).
EQUIPMENT_CODE_REGEX = r"^[A-Z0-9-]{2,20}$"
EQUIPMENT_RTG = "RTG"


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
