"""Bảng của `yard`. Story nào cần bảng thì mới tạo (AD-3)."""

from django.db.models import PROTECT
from django.db.models import BigIntegerField
from django.db.models import CharField
from django.db.models import CheckConstraint
from django.db.models import DateTimeField
from django.db.models import ForeignKey
from django.db.models import Func
from django.db.models import Model
from django.db.models import Q
from django.db.models import UniqueConstraint

from mis.common.slots import SlotFields

# Giá trị chép từ `yard/rules/hc.py` (`ClaimKind`): models là lớp dưới cùng nên không
# import rules (AD-2). `yard/tests/test_models.py` giữ hai bên khớp nhau.
CLAIM_KINDS = ("OCCUPIED", "RESERVED")
KIND_OCCUPIED = "OCCUPIED"
KIND_RESERVED = "RESERVED"

# Tên ràng buộc được services đọc khi ghi claim chạm unique ô (409 SLOT_TAKEN).
SLOT_UNIQUE = "yard_slotclaim_slot_unique"
# Chốt chặn cuối: services đã khóa dòng Container và kiểm claim trước khi ghi, nên chạm
# ràng buộc này là lỗi lập trình (hoặc ghi không qua service); IntegrityError đi tiếp
# nguyên vẹn, không đổi thành 409.
OCCUPIED_CONTAINER_UNIQUE = "yard_slotclaim_one_occupied_per_container"

CLAIM_SLOT = SlotFields()


class SlotClaim(Model):
    """Một claim trên một ô (AD-6, AD-7; story 2.5): container đang nằm ở ô
    (`OCCUPIED`), hoặc ô được giữ cho một lệnh (`RESERVED`, tạo ở epic sau).

    Ô là giá trị ảo: block (khóa ngoại) và ba cột `bay`, `row`, `tier` (`SlotFields`).
    Chỉ `yard.services` ghi bảng này, sau khóa advisory `(BLOCK, id)`. CSDL giữ phần
    không được sai dù ghi không qua service:
    - mỗi ô tối đa một claim; mỗi lượt container tối đa một claim `OCCUPIED`;
    - `RESERVED` có `seq` (thứ tự giữ chỗ, nhân HC dùng cho HC-2) và `holder_order_id`;
    - `leaving_order_id` (lệnh dời hay lấy container đi đang chờ) chỉ có ở `OCCUPIED`.
    Lệnh (`holder_order_id`, `leaving_order_id`) là id trơn: bảng lệnh ở epic sau.

    `changed_at` (story 4.11): lần ghi gần nhất của dòng theo đồng hồ hệ thống
    `mis_now()` (giờ bắt đầu transaction, AD-10). Trigger CSDL `BEFORE INSERT OR UPDATE`
    (migration 0003) đặt cột này ở mọi lần ghi làm dòng đổi thật (ghi lại y nguyên thì
    giữ giờ cũ), không dựa vào chỗ gọi. Hoàn tác dùng nó để biết chồng có đổi sau thao
    tác gốc không.
    """

    block = ForeignKey(
        "catalog.Block",
        verbose_name="Block",
        on_delete=PROTECT,
        related_name="+",
    )
    slot = CLAIM_SLOT
    kind = CharField(
        "Loại claim",
        max_length=8,
        choices=[(value, value) for value in CLAIM_KINDS],
    )
    container = ForeignKey(
        "containers.Container",
        verbose_name="Container (lượt)",
        on_delete=PROTECT,
        related_name="+",
    )
    holder_order_id = BigIntegerField("Lệnh giữ ô (id)", null=True, blank=True)
    seq = BigIntegerField("Thứ tự giữ chỗ", null=True, blank=True)
    leaving_order_id = BigIntegerField("Lệnh lấy đi (id)", null=True, blank=True)
    changed_at = DateTimeField(
        "Thời điểm ghi",
        db_default=Func(function="mis_now", output_field=DateTimeField()),
    )

    class Meta:
        verbose_name = "Claim ô"
        verbose_name_plural = "Claim ô"
        constraints = [
            *CLAIM_SLOT.constraints("yard_slotclaim"),
            UniqueConstraint(
                fields=["block", *CLAIM_SLOT.columns],
                name=SLOT_UNIQUE,
            ),
            UniqueConstraint(
                fields=["container"],
                condition=Q(kind=KIND_OCCUPIED),
                name=OCCUPIED_CONTAINER_UNIQUE,
            ),
            CheckConstraint(
                condition=Q(kind__in=CLAIM_KINDS),
                name="yard_slotclaim_kind_valid",
            ),
            CheckConstraint(
                condition=~Q(kind=KIND_RESERVED)
                | Q(seq__isnull=False, holder_order_id__isnull=False),
                name="yard_slotclaim_reserved_has_seq_and_holder",
            ),
            CheckConstraint(
                condition=Q(kind=KIND_OCCUPIED) | Q(leaving_order_id__isnull=True),
                name="yard_slotclaim_leaving_only_occupied",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.block_id}-{self.bay}-{self.row}-{self.tier}"  # type: ignore[attr-defined]
