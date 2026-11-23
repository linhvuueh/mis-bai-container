"""Schema của API thiết bị khớp dataclass của `catalog/rules/equipment.py` và DTO của
`catalog.services` (story 2.2).

`mis/operations/api.py` dựng `NewEquipment`, `EquipmentChanges`, `BlockAssignment` từ
body, và `EquipmentOut` đọc `EquipmentView`: hai bên phải cùng tập trường.
"""

from __future__ import annotations

from dataclasses import fields

from mis.catalog.rules.equipment import BlockAssignment
from mis.catalog.rules.equipment import EquipmentChanges
from mis.catalog.rules.equipment import NewEquipment
from mis.catalog.schemas import EquipmentListOut
from mis.catalog.schemas import EquipmentOut
from mis.catalog.services import EquipmentList
from mis.catalog.services import EquipmentView
from mis.operations.schemas import EquipmentCreateIn
from mis.operations.schemas import EquipmentStatusIn
from mis.operations.schemas import EquipmentUpdateIn
from mis.operations.schemas import RtgBlocksIn


def names(dataclass_type: type) -> set[str]:
    return {field.name for field in fields(dataclass_type)}


def test_input_schemas_match_the_rules_dataclasses():
    assert set(EquipmentCreateIn.model_fields) == names(NewEquipment)
    assert set(EquipmentUpdateIn.model_fields) == names(EquipmentChanges)
    assert set(RtgBlocksIn.model_fields) == names(BlockAssignment)
    assert set(EquipmentStatusIn.model_fields) == {"status"}


def test_output_schemas_match_the_service_views():
    assert set(EquipmentOut.model_fields) == names(EquipmentView)
    assert set(EquipmentListOut.model_fields) == names(EquipmentList)
