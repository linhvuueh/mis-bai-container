"""Lớp api của `reporting`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from ninja import Query
from ninja import Router

from mis.reporting import services
from mis.reporting.schemas import MeOut
from mis.reporting.schemas import YardBayOut
from mis.reporting.schemas import YardBlockOut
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


@router.get(
    "/yard/blocks/{code}",
    response=YardBlockOut,
    operation_id="get_yard_block",
    tags=["yard"],
)
def get_yard_block(request, code: str):
    """Dải bay của một block cho D2: lấp đầy của block và của từng bay 1..bays (số
    container đang nằm, số ô giữ chỗ). Chỉ đọc, đếm lại mỗi lần gọi; poll
    (`X-MIS-Poll: 1`) không gia hạn phiên.

    `code` không phân biệt hoa thường (`f5` như `F5`); mã lạ: 404 NOT_FOUND.
    """
    return services.get_yard_block(code)


@router.get(
    "/yard/blocks/{code}/bays/{bay}",
    response=YardBayOut,
    operation_id="get_yard_bay",
    tags=["yard"],
)
def get_yard_bay(request, code: str, bay: int):
    """Mặt cắt một bay cho D2: mọi ô có claim (sắp theo row rồi tier), kèm container
    (số, loại hàng, chuyến, VGM, điều kiện xếp/giao, lý do bị giữ, cảnh báo mở) và
    nguồn vị trí. Chỉ đọc; poll (`X-MIS-Poll: 1`) không gia hạn phiên.

    `code` không phân biệt hoa thường; mã lạ hoặc bay ngoài 1..bays: 404 NOT_FOUND.
    """
    return services.get_yard_bay(code, bay)
