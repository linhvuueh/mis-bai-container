"""Điều kiện xếp, giao và "bị giữ" của một container (PRD §3; story 2.5).

Một hàm duy nhất kết luận: `evaluate()`. `containers.services.annotate_eligibility()`
tính cùng kết luận bằng SQL (test đối chiếu trên cùng ma trận).

- Đủ điều kiện xếp: đã thông quan (CLEARED), có VGM và VGM không vượt mức tối đa,
  không có Alert SEAL_MISMATCH đang mở, hàng DG có lớp IMDG, không có Alert
  ATTRIBUTE_MISMATCH đang mở ghi lệch ở loại hàng, lớp IMDG hoặc VGM.
- Đủ điều kiện giao: đã thông quan, không còn Alert nào đang mở.
- Bị giữ: xét theo bước tiếp theo của container. Hàng xuất (EXPORT) bị giữ khi không đủ
  điều kiện xếp; hàng nhập và rỗng (IMPORT, EMPTY) bị giữ khi không đủ điều kiện giao.
  Lý do bị giữ là lý do của điều kiện tương ứng.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from mis.catalog.rules.layout import BlockDirection
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.visit import ALERT_KIND_LABELS
from mis.containers.rules.visit import ATTRIBUTE_LABELS
from mis.containers.rules.visit import SAFETY_FIELDS
from mis.containers.rules.visit import AlertKind
from mis.containers.rules.visit import CustomsStatus


class HoldCode(StrEnum):
    """Mã lý do không đủ điều kiện."""

    NOT_CLEARED = "NOT_CLEARED"
    VGM_MISSING = "VGM_MISSING"
    VGM_EXCEEDED = "VGM_EXCEEDED"
    IMDG_MISSING = "IMDG_MISSING"
    OPEN_ALERT = "OPEN_ALERT"
    ATTRIBUTE_MISMATCH = "ATTRIBUTE_MISMATCH"


NOT_CLEARED = "Chưa đủ điều kiện qua khu vực giám sát."
VGM_MISSING = "Chưa có VGM."
VGM_EXCEEDED = "VGM vượt mức tối đa {max_vgm_kg} kg."
IMDG_MISSING = "Hàng DG chưa có lớp IMDG."
OPEN_ALERT = "Container còn cảnh báo mở: {label}."
ATTRIBUTE_MISMATCH = "Thông tin khai lệch: {fields}."


@dataclass(frozen=True, slots=True)
class EligibilityFacts:
    """Dữ kiện của một container cho điều kiện xếp/giao."""

    customs_status: CustomsStatus
    direction: BlockDirection
    kind: CargoKind
    vgm_kg: int | None
    imdg_class: str | None
    open_alert_kinds: frozenset[AlertKind]
    # Trường an toàn (`SAFETY_FIELDS`: loại hàng, lớp IMDG, VGM) được ghi lệch trong các
    # Alert ATTRIBUTE_MISMATCH đang mở.
    mismatched_safety_fields: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class HoldReason:
    """Một lý do không đủ điều kiện: mã, câu tiếng Việt, loại Alert (với OPEN_ALERT)."""

    code: HoldCode
    message: str
    alert_kind: AlertKind | None = None


@dataclass(frozen=True, slots=True)
class Eligibility:
    """Kết luận điều kiện của một container. Danh sách lý do rỗng khi đủ điều kiện."""

    load_ok: bool
    load_reasons: tuple[HoldReason, ...]
    deliver_ok: bool
    deliver_reasons: tuple[HoldReason, ...]
    held: bool
    held_reasons: tuple[HoldReason, ...]


def _format_kg(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _alert_reason(kind: AlertKind) -> HoldReason:
    return HoldReason(
        HoldCode.OPEN_ALERT,
        OPEN_ALERT.format(label=ALERT_KIND_LABELS[kind]),
        kind,
    )


def _not_cleared(facts: EligibilityFacts) -> list[HoldReason]:
    if facts.customs_status == CustomsStatus.CLEARED:
        return []
    return [HoldReason(HoldCode.NOT_CLEARED, NOT_CLEARED)]


def load_reasons(facts: EligibilityFacts, *, max_vgm_kg: int) -> list[HoldReason]:
    """Lý do không đủ điều kiện xếp, theo thứ tự: hải quan, VGM, cảnh báo sai seal, lớp
    IMDG, thông tin an toàn khai lệch (Alert ATTRIBUTE_MISMATCH đang mở ghi lệch ở loại
    hàng, lớp IMDG hoặc VGM; lệch ở trường khác chỉ cảnh báo, không chặn xếp)."""
    reasons = _not_cleared(facts)
    if facts.vgm_kg is None:
        reasons.append(HoldReason(HoldCode.VGM_MISSING, VGM_MISSING))
    elif facts.vgm_kg > max_vgm_kg:
        reasons.append(
            HoldReason(
                HoldCode.VGM_EXCEEDED,
                VGM_EXCEEDED.format(max_vgm_kg=_format_kg(max_vgm_kg)),
            ),
        )
    if AlertKind.SEAL_MISMATCH in facts.open_alert_kinds:
        reasons.append(_alert_reason(AlertKind.SEAL_MISMATCH))
    if facts.kind == CargoKind.DG and not facts.imdg_class:
        reasons.append(HoldReason(HoldCode.IMDG_MISSING, IMDG_MISSING))
    if mismatched := [f for f in SAFETY_FIELDS if f in facts.mismatched_safety_fields]:
        fields = ", ".join(ATTRIBUTE_LABELS[name] for name in mismatched)
        reasons.append(
            HoldReason(
                HoldCode.ATTRIBUTE_MISMATCH,
                ATTRIBUTE_MISMATCH.format(fields=fields),
                AlertKind.ATTRIBUTE_MISMATCH,
            ),
        )
    return reasons


def deliver_reasons(facts: EligibilityFacts) -> list[HoldReason]:
    """Lý do không đủ điều kiện giao: hải quan, rồi mỗi loại Alert đang mở một lý do
    (theo thứ tự `AlertKind`)."""
    reasons = _not_cleared(facts)
    reasons.extend(
        _alert_reason(kind) for kind in AlertKind if kind in facts.open_alert_kinds
    )
    return reasons


def evaluate(facts: EligibilityFacts, *, max_vgm_kg: int) -> Eligibility:
    """Kết luận đủ điều kiện xếp, giao và bị giữ (kèm lý do) của một container."""
    load = tuple(load_reasons(facts, max_vgm_kg=max_vgm_kg))
    deliver = tuple(deliver_reasons(facts))
    held_reasons = load if facts.direction == BlockDirection.EXPORT else deliver
    return Eligibility(
        load_ok=not load,
        load_reasons=load,
        deliver_ok=not deliver,
        deliver_reasons=deliver,
        held=bool(held_reasons),
        held_reasons=held_reasons,
    )
