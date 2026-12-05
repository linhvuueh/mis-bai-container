"""Schema của API thiết bị (story 2.2) và tàu/chuyến (story 2.3) khớp dataclass của
`catalog/rules/` và DTO của `catalog.services`.

`mis/operations/api.py` dựng `NewEquipment`, `EquipmentChanges`, `BlockAssignment`,
`NewVesselVisit`, `VesselVisitChanges` từ body, và `EquipmentOut`, `VesselVisitOut` đọc
`EquipmentView`, `VesselVisitView`; `VesselVisitRowOut`, `VesselVisitRowPageOut` (D4,
story 6.1) đọc `VesselVisitRow`, `VesselVisitRowPage`: hai bên phải cùng tập trường.
"""

from __future__ import annotations

from dataclasses import fields

from mis.catalog.rules.equipment import BlockAssignment
from mis.catalog.rules.equipment import EquipmentChanges
from mis.catalog.rules.equipment import NewEquipment
from mis.catalog.rules.vessel_visit import NewVesselVisit
from mis.catalog.rules.vessel_visit import VesselVisitChanges
from mis.catalog.schemas import EquipmentListOut
from mis.catalog.schemas import EquipmentOut
from mis.catalog.schemas import VesselVisitOut
from mis.catalog.services import EquipmentList
from mis.catalog.services import EquipmentView
from mis.catalog.services import VesselVisitView
from mis.operations.schemas import EquipmentCreateIn
from mis.operations.schemas import EquipmentStatusIn
from mis.operations.schemas import EquipmentUpdateIn
from mis.operations.schemas import RtgBlocksIn
from mis.operations.schemas import VesselVisitCreateIn
from mis.operations.schemas import VesselVisitRowOut
from mis.operations.schemas import VesselVisitRowPageOut
from mis.operations.schemas import VesselVisitUpdateIn
from mis.operations.services import VesselVisitRow
from mis.operations.services import VesselVisitRowPage


def names(dataclass_type: type) -> set[str]:
    return {field.name for field in fields(dataclass_type)}


def test_input_schemas_match_the_rules_dataclasses():
    assert set(EquipmentCreateIn.model_fields) == names(NewEquipment)
    assert set(EquipmentUpdateIn.model_fields) == names(EquipmentChanges)
    assert set(RtgBlocksIn.model_fields) == names(BlockAssignment)
    assert set(EquipmentStatusIn.model_fields) == {"status"}
    assert set(VesselVisitCreateIn.model_fields) == names(NewVesselVisit)
    assert set(VesselVisitUpdateIn.model_fields) == names(VesselVisitChanges)


def test_output_schemas_match_the_service_views():
    assert set(EquipmentOut.model_fields) == names(EquipmentView)
    assert set(EquipmentListOut.model_fields) == names(EquipmentList)
    assert set(VesselVisitOut.model_fields) == names(VesselVisitView)
    assert set(VesselVisitRowOut.model_fields) == names(VesselVisitRow)
    assert set(VesselVisitRowPageOut.model_fields) == names(VesselVisitRowPage)
