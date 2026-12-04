"""Phần làn cổng của lệnh `manage.py seed_demo` (story 5.1 phần A).

Tạo các làn còn thiếu trong 8 làn chuẩn (`catalog.rules.lane.STANDARD_LANES`:
`IN-1`…`IN-4`, `OUT-1`…`OUT-4`) qua hàm lõi `services.create_lanes_core`, trong
transaction của `seed_demo` (tác nhân SYSTEM, mỗi làn mới một nhật ký `LANE_CREATE`).
CSDL đã có từ trước (không chạy `seed_demo`) thì tạo làn bằng lệnh idempotent
`seed_lanes`.

Làn là dữ liệu nền, không phải dữ liệu mẫu: `existing_data()` luôn rỗng, nên làn đã có
(do `seed_lanes` hay e2e tạo) không làm `seed_demo` từ chối; bước ghi chỉ tạo làn còn
thiếu, không tạo trùng.

`MIS_SEED_PARTS` trong `config/settings/base.py` trỏ tới `DEMO_LANES`, sau bãi mẫu và
trước giao dịch cổng (`gate.seed.DEMO_GATE`): lượt xe mẫu (story 5.4, 5.8) cần làn có
trước.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mis.catalog import services
from mis.catalog.rules.lane import STANDARD_LANES
from mis.common.services import SeedPart

if TYPE_CHECKING:
    from mis.common.actors import Actor
    from mis.common.services import SeedOptions

LABEL = "Làn cổng"


def existing_lane_data() -> list[str]:
    """Luôn rỗng: làn là dữ liệu nền, làn đã có không chặn `seed_demo` (bước ghi chỉ
    tạo làn còn thiếu)."""
    return []


def _write_lanes(actor: Actor, options: SeedOptions) -> list[str]:
    created = services.create_lanes_core(actor, STANDARD_LANES)
    if not created:
        return [f"0 làn (đã có đủ {len(STANDARD_LANES)} làn)"]
    return [f"{len(created)} làn ({', '.join(created)})"]


DEMO_LANES = SeedPart(
    label=LABEL,
    existing_data=existing_lane_data,
    write=_write_lanes,
)
