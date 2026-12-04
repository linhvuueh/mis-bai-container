"""Luật đổi dữ kiện container qua điểm vào `gate.services.update_container_facts` (AD-4,
FR-05, FR-06; story 3.4 phần A).

- `SetCustoms`, `ResolveAlert`, `OpenAlert`: các thay đổi điểm vào nhận (`FactChange`).
  Epic sau thêm loại mới (VGM, reefer, IMDG) vào `FactChange` mà không đổi chữ ký điểm
  vào. `OpenAlert` (story 5.5 phần A) là cảnh báo MIS tự mở (sai số container, sai seal
  ở làn cổng), không cần lý do người dùng.
- `customs_problem`: cờ hải quan chỉ đổi khi lượt còn mở (EXPECTED, IN_YARD).
- Nhật ký: `customs_audit`, `alert_resolve_audit`, `alert_open_audit`.
- Import cờ hải quan (story 3.5): `import_reason` là lý do hệ thống tự sinh cho mỗi
  container; `SetCustoms.import_id` gắn nhật ký với lần import (`after.import_id`).

Python thuần: không import django.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mis.common.rules.reason import NUL
from mis.common.rules.reason import REASON_MAX_LENGTH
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
# Khóa của `after` trong nhật ký đổi cờ khi đổi qua import (story 3.5).
AUDIT_IMPORT_ID = "import_id"
IMPORT_REASON = "Import cờ hải quan từ file {file_name} (lần import #{import_id})"
# Tên file trống (hay trống sau khi làm sạch): bỏ phần "từ file …".
IMPORT_REASON_NO_FILE = "Import cờ hải quan (lần import #{import_id})"
ELLIPSIS = "…"


@dataclass(frozen=True, slots=True)
class SetCustoms:
    """Đặt cờ hải quan của lượt. `import_id`: lần import cờ hải quan đã đổi cờ (story
    3.5), ghi vào `after.import_id` của nhật ký; None khi đổi bằng tay."""

    status: CustomsStatus
    import_id: int | None = None


@dataclass(frozen=True, slots=True)
class ResolveAlert:
    """Gỡ một cảnh báo đang mở của lượt."""

    alert_id: int


@dataclass(frozen=True, slots=True)
class OpenAlert:
    """Mở một cảnh báo cho lượt (story 5.5 phần A: "Cho xe chờ", gỡ sai seal ở làn).
    `detail` và `data` do MIS sinh (`gate.rules.gate_in.lane_alert_detail`,
    `lane_alert_data`), không phải chữ người dùng gõ, nên điểm vào không đòi lý do. Đã
    có Alert OPEN cùng `kind` và cùng `data` thì không mở thêm."""

    kind: AlertKind
    detail: str
    data: dict[str, Any]


type FactChange = SetCustoms | ResolveAlert | OpenAlert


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
    *,
    import_id: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """`before`, `after` của nhật ký `CONTAINER_CUSTOMS_UPDATE` (lý do ở
    `AuditEntry.reason`); đổi qua import thì `after` có thêm `import_id`."""
    extra = {} if import_id is None else {AUDIT_IMPORT_ID: import_id}
    return (
        {"customs_status": CustomsStatus(before).value},
        {"customs_status": CustomsStatus(after).value, **extra},
    )


def import_reason(file_name: str, import_id: int) -> str:
    """Lý do hệ thống tự sinh cho mỗi container đổi cờ qua import: "Import cờ hải quan
    từ file <tên file> (lần import #<id>)". Tên file bỏ ký tự NUL và khoảng trắng thừa;
    quá dài thì cắt, kết thúc "…", để cả câu không quá `REASON_MAX_LENGTH` ký tự (lý do
    luôn hợp lệ với `common.rules.reason`). Tên trống sau khi làm sạch: "Import cờ hải
    quan (lần import #<id>)"."""
    name = " ".join(file_name.replace(NUL, "").split())
    if not name:
        return IMPORT_REASON_NO_FILE.format(import_id=import_id)
    reason = IMPORT_REASON.format(file_name=name, import_id=import_id)
    overflow = len(reason) - REASON_MAX_LENGTH
    if overflow > 0:
        name = name[: max(len(name) - overflow - len(ELLIPSIS), 0)] + ELLIPSIS
        reason = IMPORT_REASON.format(file_name=name, import_id=import_id)
    return reason


def alert_resolve_audit(alert_id: int, kind: AlertKind, detail: str) -> dict[str, Any]:
    """`after` của nhật ký `ALERT_RESOLVE`: id, loại và câu của cảnh báo đã gỡ (lý do ở
    `AuditEntry.reason`)."""
    return {"alert_id": alert_id, "kind": AlertKind(kind).value, "detail": detail}


def alert_open_audit(alert_id: int, kind: AlertKind, detail: str) -> dict[str, Any]:
    """`after` của nhật ký `ALERT_OPEN`: id, loại và câu của cảnh báo vừa mở (không có
    lý do: MIS tự mở)."""
    return {"alert_id": alert_id, "kind": AlertKind(kind).value, "detail": detail}
