"""Lớp api của `catalog`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from ninja import Router

from mis.catalog import services
from mis.catalog.schemas import BlockListOut

router = Router(tags=["blocks"])


# ---------------------------------------------------------------------------
# Cấu hình bãi (FR-02; story 2.1). Đọc ở `catalog`; nạp mặc định và sửa bố cục ở
# `yard` (`mis/yard/api.py`).
# ---------------------------------------------------------------------------


@router.get("/blocks", response=BlockListOut, operation_id="list_blocks")
def list_blocks(request):
    """Mọi block của bãi kèm bố cục, sắp theo vị trí F1…F12 rồi H1…H12. Bãi chưa nạp
    cấu hình thì danh sách rỗng."""
    return services.list_blocks()
