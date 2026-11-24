"""`common.schemas.SlotSchema` (story 2.8, AD-6): dạng JSON của một ô, dựng từ
`common.rules.slot.Slot`."""

from __future__ import annotations

from mis.common.rules.slot import Slot
from mis.common.schemas import SlotSchema

EXPECTED = {"code": "F5-31-2-3", "block_code": "F5", "bay": 31, "row": 2, "tier": 3}


def test_from_slot():
    schema = SlotSchema.from_slot(Slot.parse("f5-31-2-3"))

    assert schema.model_dump() == EXPECTED


def test_ninja_reads_a_slot_by_attribute():
    """Schema của API khai `slot: SlotSchema` nhận thẳng một `Slot` (service trả
    dataclass): `code` là thuộc tính của `Slot`."""
    assert SlotSchema.model_validate(Slot("F5", 31, 2, 3)).model_dump() == EXPECTED


def test_openapi_fields():
    properties = SlotSchema.model_json_schema()["properties"]

    assert list(properties) == ["code", "block_code", "bay", "row", "tier"]
