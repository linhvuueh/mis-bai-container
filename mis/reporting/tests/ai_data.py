"""Bộ dữ liệu có đáp số biết trước cho dữ liệu lịch sử AI (story 8.5 phần A), dùng chung
cho test service và test API ngoài.

Sự kiện ghi thẳng bằng ORM với `occurred_at` tường minh. Khoảng xem `[06:00, 23:00)`
ngày 20/11/2026 (UTC):

- `out`: PLACE F1-1-1-1 08:00, MOVE F1-2-1-1 10:00, REMOVE TRUCK 12:30; đã ra,
  dwell 4,5 giờ.
- `still`: PLACE H2-1-1-1 (SEED) 19/11 10:00, không REMOVE, có chuyến; còn nằm bãi.
- `undone`: PLACE F2-1-1-1 07:00, MOVE F2-3-1-1 09:00 bị UNDO, MOVE (CORRECTION)
  F2-4-1-1 11:00; cặp hoàn tác không hiện.
- `gone`: PLACE 19/11 08:00, REMOVE 19/11 20:00; ra trước khoảng, không có.
- `moved`: PLACE F1-5-1-1 19/11 08:00, MOVE H3-1-1-1 19/11 12:00; trong khoảng chỉ
  ở H3.
- `later`: PLACE F1-9-1-1 21/11 08:00; đặt sau mốc cắt, không có.

Lượt `out` có một lượt xe chứa biển số và tên tài xế (không được lộ ra).
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import date
from datetime import datetime
from typing import Any
from uuid import uuid4

from mis.audit.models import OperationEvent
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.gate.models import GateTransaction
from mis.gate.models import TruckVisit
from mis.identity.tests.factories import UserFactory

_SERIALS = itertools.count(850_001)
_ORDER_IDS = itertools.count(1)

PLATE = "51C-999.88"
DRIVER = "Nguyễn Văn Tài Xế"
SEAL = "SEALAI123"


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """Giờ UTC trong tháng 11/2026."""
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


START = at(20, 6)
END = at(20, 23)


@dataclass
class AiYard:
    blocks: dict[str, int]
    vessel_id: int
    rtg_id: int
    out: int = 0
    still: int = 0
    undone: int = 0
    gone: int = 0
    moved: int = 0
    later: int = 0
    # Số container theo id lượt, ghi vào sự kiện như sổ thật.
    numbers: dict[int, str] = field(default_factory=dict)

    def container(self, **values: Any) -> int:
        fields: dict[str, Any] = {"stage": "IN_YARD", "seal_no": SEAL, **values}
        row = create_container(container_number(next(_SERIALS)), **fields)
        self.numbers[row.pk] = row.number
        return row.pk

    def _slot(self, prefix: str, code: str) -> dict[str, Any]:
        block, bay, row, tier = code.split("-")
        return {
            f"{prefix}block_id": self.blocks[block],
            f"{prefix}block_code": block,
            f"{prefix}bay": int(bay),
            f"{prefix}row": int(row),
            f"{prefix}tier": int(tier),
        }

    def event(  # noqa: PLR0913 (các phần của một sự kiện, gọi bằng tên)
        self,
        kind: str,
        container_id: int,
        when: datetime,
        *,
        source: str | None = None,
        target: str | None = None,
        cause: str = "ORDER",
        suggestion_source: str = "",
        fallback_version: str = "",
        reverses: OperationEvent | None = None,
        simulated: bool = False,
        exit_via: str = "TRUCK",
    ) -> OperationEvent:
        fields: dict[str, Any] = {
            "occurred_at": when,
            "kind": kind,
            "cause": cause,
            "container_id": container_id,
            "container_number": self.numbers[container_id],
            "actor_kind": "SYSTEM",
            "correlation_id": uuid4(),
            "exit_via": exit_via if kind == "REMOVE" else "",
            "simulated": simulated,
            **(self._slot("src_", source) if source else {}),
            **(self._slot("dst_", target) if target else {}),
        }
        if cause == "ORDER":
            fields |= {
                "order_id": next(_ORDER_IDS),
                "order_kind": "YARD_IN",
                "equipment_id": self.rtg_id,
                "suggestion_source": suggestion_source,
                "fallback_version": fallback_version,
            }
        if reverses is not None:
            fields["reverses_id"] = reverses.pk
        return OperationEvent.objects.create(**fields)


def _truck_visit(container_id: int) -> None:
    serial = next(_SERIALS)
    customer = UserFactory.create(role="CUSTOMER")
    assert customer.company is not None
    row = GateTransaction.objects.create(
        company=customer.company,
        created_by=customer,
        container_id=container_id,
        kind="IMPORT_PICKUP",
        cargo_kind="GP",
        document_no="DO-1",
        expected_date=date(2026, 11, 20),
        status="APPROVED",
        code=f"GD-{serial}",
        decided_at=at(20, 7),
        decided_by=UserFactory.create(role="GATE"),
    )
    TruckVisit.objects.create(
        code=f"LX-{serial}",
        transaction=row,
        status="GATED_OUT",
        gated_in_at=at(20, 12),
        lane_in="IN1",
        gated_out_at=at(20, 12, 45),
        lane_out="OUT1",
        plate_no=PLATE,
        driver_name=DRIVER,
        seal_observed=SEAL,
    )


def build() -> AiYard:
    """Bộ dữ liệu của docstring module."""
    data = AiYard(
        blocks={block.code: block.pk for block in create_default_blocks()},
        vessel_id=create_vessel_visit().pk,
        rtg_id=create_equipment("RTG01").pk,
    )
    event = data.event
    data.out = data.container(vgm_kg=24_100)
    data.still = data.container(
        vessel_visit_id=data.vessel_id,
        pod="SGSIN",
        direction="IMPORT",
        kind="RF",
        set_temperature_c=-18,
    )
    data.undone = data.container()
    data.gone = data.container()
    data.moved = data.container()
    data.later = data.container()

    event(
        "PLACE",
        data.out,
        at(20, 8),
        target="F1-1-1-1",
        suggestion_source="SUGGESTION",
    )
    event(
        "MOVE",
        data.out,
        at(20, 10),
        source="F1-1-1-1",
        target="F1-2-1-1",
        suggestion_source="FALLBACK",
        fallback_version="FB-1",
    )
    event("REMOVE", data.out, at(20, 12, 30), source="F1-2-1-1")
    _truck_visit(data.out)

    event("PLACE", data.still, at(19, 10), target="H2-1-1-1", cause="SEED")

    event(
        "PLACE",
        data.undone,
        at(20, 7),
        target="F2-1-1-1",
        suggestion_source="MANUAL",
    )
    move = event("MOVE", data.undone, at(20, 9), source="F2-1-1-1", target="F2-3-1-1")
    event(
        "MOVE",
        data.undone,
        at(20, 9, 1),
        source="F2-3-1-1",
        target="F2-1-1-1",
        cause="UNDO",
        reverses=move,
    )
    event(
        "MOVE",
        data.undone,
        at(20, 11),
        source="F2-1-1-1",
        target="F2-4-1-1",
        cause="CORRECTION",
    )

    event("PLACE", data.gone, at(19, 8), target="F3-1-1-1")
    event("REMOVE", data.gone, at(19, 20), source="F3-1-1-1")

    event("PLACE", data.moved, at(19, 8), target="F1-5-1-1")
    event("MOVE", data.moved, at(19, 12), source="F1-5-1-1", target="H3-1-1-1")

    event("PLACE", data.later, at(21, 8), target="F1-9-1-1")
    return data
