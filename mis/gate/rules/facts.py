"""Luật đổi dữ kiện container qua điểm vào `gate.services.update_container_facts` (AD-4,
FR-05, FR-06; story 3.4 phần A).

- `SetCustoms`, `ResolveAlert`: các thay đổi điểm vào nhận (`FactChange`). Epic sau thêm
  loại mới (VGM, reefer, IMDG) vào `FactChange` mà không đổi chữ ký điểm vào.
- `customs_problem`: cờ hải quan chỉ đổi khi lượt còn mở (EXPECTED, IN_YARD).
- Nhật ký: `customs_audit`, `alert_resolve_audit`.

Python thuần: không import django.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mis.containers.rules.iso6346 import format_number_display
from mis.containers.rules.visit import STAGE_LABELS
from mis.containers.rules.visit import AlertKind
from mis.containers.rules.visit import CustomsStatus
from mis.containers.rules.visit import Stage

# Giai đoạn lượt còn đổi được cờ hải quan.
CUSTOMS_EDITABLE_STAGES = frozenset({Stage.EXPECTED, Stage.IN_YARD})
CUSTOMS_CLOSED_VISIT = (
    "Container {number} đang ở giai đoạn {stage}; chỉ đổi cờ hải quan khi lượt còn "
    "Dự kiến hoặc Trong bãi."
)


@dataclass(frozen=True, slots=True)
class SetCustoms:
    """Đặt cờ hải quan của lượt."""

    status: CustomsStatus


@dataclass(frozen=True, slots=True)
class ResolveAlert:
    """Gỡ một cảnh báo đang mở của lượt."""

    alert_id: int


type FactChange = SetCustoms | ResolveAlert


def customs_problem(number: str, stage: Stage) -> str | None:
    """Câu 409 `INVALID_TRANSITION` khi lượt không còn mở (không phải EXPECTED hay
    IN_YARD); None khi đổi cờ được."""
    stage = Stage(stage)
    if stage in CUSTOMS_EDITABLE_STAGES:
        return None
    return CUSTOMS_CLOSED_VISIT.format(
        number=format_number_display(number),
        stage=STAGE_LABELS[stage],
    )


def customs_audit(
    before: CustomsStatus,
    after: CustomsStatus,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """`before`, `after` của nhật ký `CONTAINER_CUSTOMS_UPDATE` (lý do ở
    `AuditEntry.reason`)."""
    return (
        {"customs_status": CustomsStatus(before).value},
        {"customs_status": CustomsStatus(after).value},
    )


def alert_resolve_audit(alert_id: int, kind: AlertKind, detail: str) -> dict[str, Any]:
    """`after` của nhật ký `ALERT_RESOLVE`: id, loại và câu của cảnh báo đã gỡ (lý do ở
    `AuditEntry.reason`)."""
    return {"alert_id": alert_id, "kind": AlertKind(kind).value, "detail": detail}
