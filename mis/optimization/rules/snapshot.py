"""Payload của job tối ưu theo hợp đồng EXT/V1 mục 3.4 (story 5.2 phần A).

Python thuần (AD-2). `optimization.services` đọc bãi dự kiến (`yard.services.
projected_yard()`, đầu ra của `yard.rules.hc.project()`) và dữ kiện container, rồi dựng
payload bằng `build_payload`. Payload là ảnh chụp lúc tạo job, lưu nguyên trong
`OptimizationJob.payload` (JSON):

    {"snapshot": {"taken_at", "blocks", "claims", "containers"},
     "request": {"place": [...]}}

- `blocks`: chỉ các block hợp khu (HC-4, HC-5, HC-6) với ít nhất một container được hỏi
  (`relevant_block_codes`): đúng hướng hàng; container cần ổ cắm reefer thì khu REEFER;
  container DG thì khu DG. Số ổ còn trống không xét ở đây (bộ tối ưu tự đếm từ claim).
  Mỗi block: `code`, `rows`, `bays`, `tiers`, `tier_limit`, `zone` (hướng hàng),
  `special_zone` (`NONE`/`REEFER`/`DG`, thêm ở bản 0.2 của hợp đồng), `reefer_plugs`.
- `claims`: mọi claim `OCCUPIED` và `RESERVED` của các block trên: `slot` (đủ `code`,
  `block_code`, `bay`, `row`, `tier`), `kind`, `container_number`, `seq` (null với
  `OCCUPIED` chưa có), `leaving` (claim `OCCUPIED` đang có lệnh lấy đi).
- `containers`: thuộc tính của mọi container có trong `claims`: `container_number`,
  `category` (GP/RF/DG), `direction`, `vgm_kg`, `imdg_class`, `reefer` (cần ổ cắm, cùng
  nghĩa HC-5: RF không phải hàng rỗng), `vessel_visit`, `pod`.
- `request.place`: các container cần xếp, theo thứ tự hỏi, cùng trường như `containers`
  trừ `pod` (đúng ví dụ của hợp đồng).
- `vessel_visit` = `"{vessel_name}-{voyage_no}"`, null khi lượt chưa gắn chuyến (bản
  0.2).
- Job `RESHUFFLE` (story 5.6; hợp đồng 0.2 chưa định nghĩa request của chuỗi đảo
  chuyển): `request.place` là các container phía trên container cần lấy, xếp từ trên
  xuống; thêm `request.retrieve` (container cần lấy, cùng dạng phần tử của `place`);
  `snapshot.blocks` chỉ gồm block đang chứa container cần lấy (`retrieve_block_codes`).
- Thời điểm theo ISO-8601 UTC, hậu tố `Z`.

Thứ tự ổn định để cùng đầu vào cho cùng payload: block theo sơ đồ (F1…F12, H1…H12),
claim theo (block, bay, row, tier), container theo số container.
"""

from __future__ import annotations

from datetime import UTC
from typing import TYPE_CHECKING
from typing import Any

from mis.catalog.rules.layout import BLOCK_CODES
from mis.catalog.rules.layout import SpecialZone
from mis.catalog.rules.layout import block_position
from mis.catalog.rules.layout import is_block_code
from mis.yard.rules.hc import ClaimKind

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Mapping
    from collections.abc import Sequence
    from datetime import datetime

    from mis.catalog.rules.layout import BlockLayout
    from mis.common.rules.slot import Slot
    from mis.containers.rules.facts import ContainerFacts
    from mis.containers.rules.facts import ShippingFacts
    from mis.yard.rules.hc import Projection


def block_order(code: str) -> tuple[int, str]:
    """Thứ tự block theo sơ đồ: F1…F12, H1…H12 (mã lạ xếp sau, theo chuỗi)."""
    position = block_position(code) if is_block_code(code) else len(BLOCK_CODES)
    return (position, code)


def fits_zone(layout: BlockLayout, container: ContainerFacts) -> bool:
    """Block hợp khu với container theo HC-4 (hướng hàng), HC-5 (cần ổ cắm thì khu
    REEFER) và HC-6 (DG thì khu DG). Không xét số ổ còn trống.

    Rộng hơn luật dự phòng có chủ ý: hàng GP hợp cả khu REEFER và DG cùng hướng (HC
    cho phép), vì bộ tối ưu được dùng mọi ô thỏa HC; luật dự phòng giữ khu đặc biệt cho
    hàng đặc biệt (`fallback.required_zone`, `[GIẢ ĐỊNH: chờ GVHD]`)."""
    if layout.direction != container.direction:
        return False
    if container.needs_reefer_plug and layout.special_zone != SpecialZone.REEFER:
        return False
    return not (container.is_dg and layout.special_zone != SpecialZone.DG)


def relevant_block_codes(
    projection: Projection,
    containers: Iterable[ContainerFacts],
) -> tuple[str, ...]:
    """Mã các block hợp khu với ít nhất một container trong `containers`, theo sơ đồ.
    Với GP gồm cả khu REEFER và DG cùng hướng (xem `fits_zone`), khác luật dự
    phòng."""
    wanted = list(containers)
    return tuple(
        sorted(
            (
                code
                for code, layout in projection.blocks.items()
                if any(fits_zone(layout, container) for container in wanted)
            ),
            key=block_order,
        ),
    )


def retrieve_block_codes(
    projection: Projection,
    retrieve: ContainerFacts,
) -> tuple[str, ...]:
    """Block của job `RESHUFFLE` (story 5.6): chỉ block có claim `OCCUPIED` của
    container cần lấy (chuỗi đảo chuyển chỉ dời trong block đó). Container không nằm
    trong bãi dự kiến là ValueError (lỗi của bên gọi)."""
    for slot, claim in projection.claims.items():
        if (
            claim.kind is ClaimKind.OCCUPIED
            and claim.container.container_id == retrieve.container_id
        ):
            return (slot.block_code,)
    msg = f"Lượt {retrieve.container_id} không có ô trong bãi dự kiến."
    raise ValueError(msg)


def payload_block_codes(
    projection: Projection,
    place: Sequence[ContainerFacts],
    retrieve: ContainerFacts | None,
) -> tuple[str, ...]:
    """Block đưa vào `snapshot.blocks`: block của container cần lấy khi có `retrieve`
    (job `RESHUFFLE`), không thì các block hợp khu với `place`."""
    if retrieve is not None:
        return retrieve_block_codes(projection, retrieve)
    return relevant_block_codes(projection, place)


def vessel_visit_label(vessel_name: str | None, voyage_no: str | None) -> str | None:
    """Chuyến tàu trong payload: `"{vessel_name}-{voyage_no}"`, None khi chưa gắn."""
    if not vessel_name or not voyage_no:
        return None
    return f"{vessel_name}-{voyage_no}"


def iso_utc(moment: datetime) -> str:
    """ISO-8601 UTC hậu tố `Z`, vd. `2026-11-15T03:41:00.123456Z`."""
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def slot_json(slot: Slot) -> dict[str, Any]:
    """Đối tượng ô đầy đủ của hợp đồng: `{code, block_code, bay, row, tier}`."""
    return {
        "code": slot.code,
        "block_code": slot.block_code,
        "bay": slot.bay,
        "row": slot.row,
        "tier": slot.tier,
    }


def _block_json(code: str, layout: BlockLayout) -> dict[str, Any]:
    return {
        "code": code,
        "rows": layout.rows,
        "bays": layout.bays,
        "tiers": layout.tiers,
        "tier_limit": layout.tier_limit,
        "zone": layout.direction.value,
        "special_zone": layout.special_zone.value,
        "reefer_plugs": layout.reefer_plugs,
    }


def _shipping_of(
    shipping: Mapping[int, ShippingFacts],
    container_id: int,
) -> ShippingFacts:
    found = shipping.get(container_id)
    if found is None:
        msg = f"Thiếu số container và chuyến tàu của lượt {container_id}."
        raise ValueError(msg)
    return found


def _container_json(
    container: ContainerFacts,
    facts: ShippingFacts,
    *,
    with_pod: bool,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "container_number": facts.number,
        "category": container.kind.value,
        "direction": container.direction.value,
        "vgm_kg": container.vgm_kg,
        "imdg_class": container.imdg_class,
        "reefer": container.needs_reefer_plug,
        "vessel_visit": vessel_visit_label(facts.vessel_name, facts.voyage_no),
    }
    if with_pod:
        entry["pod"] = facts.pod
    return entry


def build_payload(
    projection: Projection,
    *,
    place: Sequence[ContainerFacts],
    shipping: Mapping[int, ShippingFacts],
    taken_at: datetime,
    retrieve: ContainerFacts | None = None,
) -> dict[str, Any]:
    """Payload của job (xem docstring module) cho các container `place`.

    `retrieve` (job `RESHUFFLE`): container cần lấy; thêm `request.retrieve` và chỉ đưa
    block của nó vào `snapshot.blocks`. `shipping` phải có mọi container của `place`,
    `retrieve` và của claim trong các block đưa vào; thiếu là ValueError. Không sửa
    `projection`.
    """
    if not place:
        msg = "Job phải có ít nhất một container cần xếp."
        raise ValueError(msg)
    codes = payload_block_codes(projection, place, retrieve)
    included = set(codes)
    claims = sorted(
        (
            claim
            for slot, claim in projection.claims.items()
            if slot.block_code in included
        ),
        key=lambda claim: (
            block_order(claim.slot.block_code),
            claim.slot.bay,
            claim.slot.row,
            claim.slot.tier,
        ),
    )
    claim_entries = []
    claim_containers: dict[int, ContainerFacts] = {}
    for claim in claims:
        container_id = claim.container.container_id
        claim_containers.setdefault(container_id, claim.container)
        claim_entries.append(
            {
                "slot": slot_json(claim.slot),
                "kind": claim.kind.value,
                "container_number": _shipping_of(shipping, container_id).number,
                "seq": claim.seq,
                "leaving": claim.kind is ClaimKind.OCCUPIED
                and claim.leaving_order_id is not None,
            },
        )
    containers = sorted(
        (
            _container_json(
                container,
                _shipping_of(shipping, container_id),
                with_pod=True,
            )
            for container_id, container in claim_containers.items()
        ),
        key=lambda entry: entry["container_number"],
    )
    request: dict[str, Any] = {
        "place": [
            _container_json(
                container,
                _shipping_of(shipping, container.container_id),
                with_pod=False,
            )
            for container in place
        ],
    }
    if retrieve is not None:
        request["retrieve"] = _container_json(
            retrieve,
            _shipping_of(shipping, retrieve.container_id),
            with_pod=False,
        )
    return {
        "snapshot": {
            "taken_at": iso_utc(taken_at),
            "blocks": [_block_json(code, projection.blocks[code]) for code in codes],
            "claims": claim_entries,
            "containers": containers,
        },
        "request": request,
    }
