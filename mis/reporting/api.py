"""Lớp api của `reporting`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from ninja import Query
from ninja import Router

from mis.reporting import services
from mis.reporting.schemas import MeOut
from mis.reporting.schemas import YardOverviewOut
from mis.reporting.schemas import YardOverviewQuery

router = Router(tags=["me"])


@router.get("/me", response=MeOut, operation_id="get_me")
def get_me(request):
    """Người dùng đang đăng nhập: tên, vai trò, cờ phải đặt mật khẩu mới, quyền."""
    return services.get_me(request.user)


@router.get(
    "/yard/overview",
    response=YardOverviewOut,
    operation_id="get_yard_overview",
    tags=["yard"],
)
def get_yard_overview(request, query: Query[YardOverviewQuery]):
    """Tổng quan bãi cho heatmap D1, trong một lần gọi: lấp đầy và bay đầy nhất của
    từng block, tổng khu F/H, số container khớp bộ lọc tàu/POD/loại hàng, các lựa chọn
    lọc. Chỉ đọc, đếm lại mỗi lần gọi; poll (`X-MIS-Poll: 1`) không gia hạn phiên.

    `kind` ngoài GP/RF/DG: 422 VALIDATION_ERROR ở trường `kind`.
    """
    return services.get_yard_overview(
        vessel_visit_ids=query.vessel_visit_id,
        pods=query.pod,
        kinds=query.kind,
    )
