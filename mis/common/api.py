"""Lớp api của `common`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from ninja import Router

from mis.common import services
from mis.common.schemas import MetaOut

router = Router(tags=["meta"])


# Công khai vì ma trận quyền khai `get_meta` là PUBLIC (mis/common/permissions.py).
@router.get("/meta", response=MetaOut, operation_id="get_meta")
def get_meta(request):
    """Cấu hình runtime công khai cho SPA (giờ máy chủ, ngưỡng phiên, luật mật khẩu)."""
    return services.get_meta()
