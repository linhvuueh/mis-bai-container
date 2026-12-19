"""Lớp api của `yard`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from typing import TYPE_CHECKING
from typing import Any

from ninja import Router
from ninja import Status

from mis.catalog.rules.layout import LayoutChanges
from mis.catalog.schemas import BlockListOut
from mis.catalog.schemas import BlockOut
from mis.common.actors import user_actor
from mis.common.api import IdempotencyKeyHeader
from mis.common.api import idempotency
from mis.yard import services

# Ninja đọc annotation của endpoint lúc chạy: schema body phải import thật.
from mis.yard.schemas import BlockLayoutPatchIn  # noqa: TC001

if TYPE_CHECKING:
    from mis.catalog.services import BlockList

router = Router(tags=["blocks"])

# ---------------------------------------------------------------------------
# Cấu hình bãi (FR-02; story 2.1): nạp cấu hình mặc định, sửa bố cục một block. Chỉ
# Điều độ/Quản trị (ma trận quyền). Danh sách block đọc ở `catalog` (GET /api/blocks).
# ---------------------------------------------------------------------------

# Nạp mặc định không có đối tượng cụ thể: `route` của Idempotency-Key là
# `load_default_blocks/0`.
LOAD_DEFAULTS_TARGET = 0


def _block_list_body(blocks: BlockList) -> dict[str, Any]:
    """Body JSON của `BlockListOut` (lưu được vào CSDL cho lần gửi lại)."""
    return BlockListOut.model_validate(blocks).model_dump(mode="json")


@router.post(
    "/blocks/load-defaults",
    response=BlockListOut,
    operation_id="load_default_blocks",
)
def load_default_blocks(request, idempotency_key: IdempotencyKeyHeader):
    """Nạp cấu hình mặc định: 24 block F1-F12, H1-H12, mỗi block 6 row x 38 bay x 4
    tier, loại khu theo bảng mặc định; trả danh sách block như GET /api/blocks.

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận lại phản hồi đã lưu,
    không nạp lần hai. Bãi đã có block: 409 INVALID_TRANSITION.
    """
    reply = services.load_default_blocks.idempotent(
        idempotency(
            request,
            idempotency_key,
            None,
            target=LOAD_DEFAULTS_TARGET,
            body=_block_list_body,
        ),
        user_actor(request.user),
    )
    return Status(reply.status, reply.body)


@router.patch(
    "/blocks/{code}",
    response=BlockOut,
    operation_id="update_block_layout",
)
def update_block_layout(request, code: str, payload: BlockLayoutPatchIn):
    """Sửa bố cục một block (kèm `layout_version`); không cần lý do, không sửa được mã.

    Không có block: 404. `layout_version` cũ: 409 STALE_VERSION. Giá trị sai luật: 422
    VALIDATION_ERROR theo trường. Không có gì thay đổi: 200, `layout_version` giữ
    nguyên.

    Bố cục mới không khớp container (hay ô giữ chỗ) đang có trong block thì không ghi
    gì: thu nhỏ row hay bay xuống dưới một container là 409 INVALID_TRANSITION (vd.
    "Block F5 còn container ở bay 31–38, không thu nhỏ còn 30 bay được."); vi phạm
    ràng buộc cứng (giới hạn tier HC-3, hướng hàng HC-4, khu và ổ reefer HC-5, khu DG
    HC-6) là 409 HC_VIOLATION, `message` nêu từng vi phạm và các ô, kèm danh sách
    `hc_violations` (`{code, message}`).
    """  # noqa: RUF002 (gạch nối khoảng số, đúng câu API trả)
    # Schema và `LayoutChanges` có cùng tập trường (test giữ khớp), nên không chép tay
    # từng trường.
    changes = LayoutChanges(**payload.model_dump())
    return services.update_block_layout(user_actor(request.user), code, changes)
