"""Lớp api của `reporting`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from ninja import Router

from mis.reporting import services
from mis.reporting.schemas import MeOut

router = Router(tags=["me"])


@router.get("/me", response=MeOut, operation_id="get_me")
def get_me(request):
    """Người dùng đang đăng nhập: tên, vai trò, cờ phải đặt mật khẩu mới, quyền."""
    return services.get_me(request.user)
