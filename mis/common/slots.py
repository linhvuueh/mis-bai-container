"""Cột ô của model: `SlotFields` (AD-6; story 2.5).

Ô là giá trị ảo (block, bay, row, tier), không có bảng ô. Model nào lưu một ô thì khai
một `SlotFields` làm thuộc tính lớp; helper sinh ba cột `bay`, `row`, `tier` (smallint,
từ 1 đến 99), kèm tiền tố khi model lưu nhiều ô (`src_bay`, `dst_bay`...):

    SLOT = SlotFields()

    class SlotClaim(Model):
        block = ForeignKey("catalog.Block", ...)
        slot = SLOT

        class Meta:
            constraints = [*SLOT.constraints("yard_slotclaim"), ...]

`common` không trỏ khóa ngoại tới `catalog` (AD-29), nên helper không sinh cột block:
model tự thêm cột block (khóa ngoại, hoặc id và mã trơn ở sổ không khóa ngoại) và truyền
mã block khi đổi cột sang `Slot` (`to_slot`). Chiều ngược lại `values(slot)` trả giá trị
ba cột của một `Slot` (mã block của `Slot` do model tự lưu).

Cận 1-99 trùng `common.rules.slot.MIN_NUMBER`/`MAX_NUMBER`, CheckConstraint giữ nó ngay
cả khi ghi không qua service.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

from django.db.models import CheckConstraint
from django.db.models import Q
from django.db.models import SmallIntegerField

from mis.common.rules.slot import MAX_NUMBER
from mis.common.rules.slot import MIN_NUMBER
from mis.common.rules.slot import Slot

if TYPE_CHECKING:
    from django.db.models import Model

PARTS = ("bay", "row", "tier")
_LABELS = {"bay": "Bay", "row": "Row", "tier": "Tier"}


class SlotFields:
    """Ba cột `bay`, `row`, `tier` của một ô, có tiền tố tùy chọn.

    - `prefix`: tiền tố tên cột ("" hoặc vd. "src_", "dst_").
    - `null`: ô có thể trống (cả ba cột cùng NULL); `constraints()` thêm ràng buộc "đủ
      ba hoặc không cột nào".
    - `label`: phần thêm vào tên hiển thị của cột (vd. "nguồn").

    Khai làm thuộc tính lớp của model: Django gọi `contribute_to_class`, helper thêm ba
    cột rồi đặt chính nó vào thuộc tính đó (đọc từ lớp hay từ bản ghi đều là helper).
    """

    def __init__(
        self,
        prefix: str = "",
        *,
        null: bool = False,
        label: str = "",
    ) -> None:
        self.prefix = prefix
        self.null = null
        self.bay = f"{prefix}bay"
        self.row = f"{prefix}row"
        self.tier = f"{prefix}tier"
        suffix = f" {label}" if label else ""
        # Tạo cột ngay ở đây để thứ tự cột theo đúng chỗ khai trong model.
        self._fields = {
            self.column(part): SmallIntegerField(
                f"{_LABELS[part]}{suffix}",
                null=null,
                blank=null,
            )
            for part in PARTS
        }

    def column(self, part: str) -> str:
        """Tên cột của `part` ("bay", "row", "tier")."""
        return f"{self.prefix}{part}"

    @property
    def columns(self) -> tuple[str, str, str]:
        return (self.bay, self.row, self.tier)

    def contribute_to_class(self, cls: type[Model], name: str) -> None:
        for column, field in self._fields.items():
            cls.add_to_class(column, field)
        setattr(cls, name, self)

    # -----------------------------------------------------------------------
    # Ràng buộc và điều kiện truy vấn.
    # -----------------------------------------------------------------------

    def constraints(self, name_prefix: str) -> list[CheckConstraint]:
        """Ràng buộc của ba cột: mỗi cột từ 1 đến 99 (hoặc NULL khi `null`), và khi
        `null` thì đủ ba cột hoặc không cột nào. Tên `{name_prefix}_{prefix}slot_…`."""
        stem = f"{name_prefix}_{self.prefix}slot"
        in_range = Q()
        for column in self.columns:
            bounds = {f"{column}__gte": MIN_NUMBER, f"{column}__lte": MAX_NUMBER}
            in_range &= Q(**bounds)
        if not self.null:
            return [CheckConstraint(condition=in_range, name=f"{stem}_range")]
        return [
            CheckConstraint(
                condition=self.absent() | in_range,
                name=f"{stem}_range",
            ),
            CheckConstraint(
                condition=self.absent() | self.present(),
                name=f"{stem}_all_or_none",
            ),
        ]

    def present(self) -> Q:
        """Điều kiện: cả ba cột có giá trị."""
        return Q(**{f"{column}__isnull": False for column in self.columns})

    def absent(self) -> Q:
        """Điều kiện: cả ba cột NULL."""
        return Q(**{f"{column}__isnull": True for column in self.columns})

    def lookup(self, slot: Slot) -> dict[str, int]:
        """Bộ lọc `filter(**lookup)` theo bay, row, tier của `slot` (không có block)."""
        return {self.bay: slot.bay, self.row: slot.row, self.tier: slot.tier}

    # -----------------------------------------------------------------------
    # Đổi qua lại với `Slot`.
    # -----------------------------------------------------------------------

    def values(self, slot: Slot | None) -> dict[str, int | None]:
        """Giá trị ba cột của `slot` (None: cả ba NULL, chỉ khi `null`)."""
        if slot is None:
            if not self.null:
                msg = f"Cột ô {self.prefix or '(không tiền tố)'} không được trống."
                raise ValueError(msg)
            return dict.fromkeys(self.columns)
        return {self.bay: slot.bay, self.row: slot.row, self.tier: slot.tier}

    def to_slot(self, obj: Any, block_code: str | None) -> Slot | None:
        """`Slot` từ ba cột của `obj` (bản ghi hoặc dict của `.values()`) và mã block.

        Ba cột NULL (hoặc mã block trống) thì None. Thiếu một phần là ValueError.
        """
        read = obj.get if isinstance(obj, dict) else lambda key: getattr(obj, key)
        numbers = [read(column) for column in self.columns]
        if all(number is None for number in numbers) and not block_code:
            return None
        if any(number is None for number in numbers) or not block_code:
            msg = f"Ô {block_code}-{numbers} thiếu phần (block, bay, row, tier)."
            raise ValueError(msg)
        bay, row, tier = numbers
        return Slot(block_code, bay, row, tier)
