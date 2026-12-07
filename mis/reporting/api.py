"""Lớp api của `reporting`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from ninja import Query
from ninja import Router

from mis.common.actors import user_actor
from mis.reporting import services
from mis.reporting.schemas import ContainerListQuery
from mis.reporting.schemas import ContainerLookupOut
from mis.reporting.schemas import ContainerPageOut
from mis.reporting.schemas import DashboardOut
from mis.reporting.schemas import KpiReportOut
from mis.reporting.schemas import KpiReportQuery
from mis.reporting.schemas import LaneAndAlertAttentionOut
from mis.reporting.schemas import MeOut
from mis.reporting.schemas import ReportEventPageOut
from mis.reporting.schemas import ReportEventQuery
from mis.reporting.schemas import YardBayOut
from mis.reporting.schemas import YardBlockOut
from mis.reporting.schemas import YardOverviewOut
from mis.reporting.schemas import YardOverviewQuery

router = Router(tags=["me"])


@router.get("/me", response=MeOut, operation_id="get_me")
def get_me(request):
    """Người dùng đang đăng nhập: tên, vai trò, cờ phải đặt mật khẩu mới, quyền, phân
    công ca (Lái RTG) và làn cổng đang chọn trong phiên (GATE)."""
    return services.get_me(request.user, request.session)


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


@router.get(
    "/containers",
    response=ContainerPageOut,
    operation_id="list_containers",
    tags=["containers"],
)
def list_containers(request, query: Query[ContainerListQuery]):
    """Danh sách lượt container cho D7, lọc theo chuyến, giai đoạn, bị giữ và đoạn số
    container (`q`), sắp theo số hoặc thời điểm tạo, phân trang `limit`/`offset`. Không
    truyền `stage` thì chỉ lượt chưa đóng. Mỗi dòng có ô hiện tại, điều kiện xếp/giao,
    cờ bị giữ, số cảnh báo đang mở. Chỉ đọc.

    Lọc hoặc thứ tự sai: 422 VALIDATION_ERROR ở chính trường.
    """
    return services.list_containers(
        stages=query.stage,
        vessel_visit_ids=query.vessel_visit_id,
        held=query.held,
        q=query.q,
        ordering=query.ordering,
        limit=query.limit,
        offset=query.offset,
    )


@router.get(
    "/containers/{number}",
    response=ContainerLookupOut,
    operation_id="get_container",
    tags=["containers"],
)
def get_container(request, number: str):
    """Tra cứu một số container: mọi lượt vào cảng (mới nhất trước), mỗi lượt có ô hiện
    tại, điều kiện xếp/giao, lý do bị giữ, cảnh báo đang mở và vòng đời (mọi sự kiện vị
    trí theo thứ tự ghi). Chỉ đọc.

    `number` nhận khoảng trắng và chữ thường (`tcxu 075954 3`). Sai mẫu hoặc sai chữ số
    kiểm tra: 422 VALIDATION_ERROR ở `number`; chưa từng có lượt nào: 404 NOT_FOUND.
    """
    return services.get_container(number)


@router.get(
    "/attention/lane-and-alerts",
    response=LaneAndAlertAttentionOut,
    operation_id="list_lane_and_alert_attention",
    tags=["attention"],
)
def list_lane_and_alert_attention(request):
    """Mục "Cần xử lý" của D1 ngoài lệnh: mọi lần thử ở làn cổng còn mở (xe chờ ở cổng,
    mọi làn) và mọi cảnh báo đang mở của container, mỗi nhóm cũ nhất trước. Cảnh báo
    HC_VIOLATION có `resolvable=false`. `plan_items` (story 6.2): kế hoạch tàu chờ
    duyệt, chờ lâu nhất trước; `replacement_items` (story 6.6): kế hoạch thay thế
    không có kết quả khi tàu đổi lịch (kế hoạch cũ vẫn chạy), cũ nhất trước; hai nhóm
    kế hoạch chỉ Điều độ/Quản trị nhận, Quản lý nhận danh sách rỗng. Chỉ đọc; poll
    (`X-MIS-Poll: 1`) không gia hạn phiên."""
    return services.list_lane_and_alert_attention(user_actor(request.user))


@router.get(
    "/reports/dashboard",
    response=DashboardOut,
    operation_id="get_reports_dashboard",
    tags=["reports"],
)
def get_reports_dashboard(request):
    """Dashboard vận hành S1 trong một lần gọi: sáu KPI hôm nay (00:00 giờ Việt Nam tới
    lúc đọc) và cả ngày hôm qua (cùng hàm với báo cáo S2), nâng hạ theo giờ của hai
    khoảng, lấp đầy theo block/khu hiện tại, cờ `simulated` (khoảng chạm dữ liệu giả
    lập). Chỉ đọc, tính lại mỗi lần gọi; poll (`X-MIS-Poll: 1`) không gia hạn phiên."""
    return services.dashboard()


def _kpi_filter(query: KpiReportQuery) -> services.KpiFilter:
    return services.KpiFilter(
        start=query.start,
        end=query.end,
        block_codes=frozenset(query.block_codes),
        zone=query.zone,
        vessel_visit_id=query.vessel_visit_id,
    )


@router.get(
    "/reports/kpi",
    response=KpiReportOut,
    operation_id="get_reports_kpi",
    tags=["reports"],
)
def get_reports_kpi(request, query: Query[KpiReportQuery]):
    """Báo cáo KPI S2: sáu KPI của bộ lọc (khoảng `[start, end)`, block/khu, chuyến
    tàu), cùng hàm với dashboard S1 nên cùng khoảng thì cùng số; mỗi KPI kèm định
    nghĩa, breakdown và các bộ lọc không áp dụng được. Tồn bãi theo block/khu là
    breakdown của YARD_FILL tại `end`. Có cờ `simulated`. Chỉ đọc.

    `end` ở tương lai thì khoảng KPI cắt ở giờ máy chủ (`period` trả khoảng đã cắt).
    Bộ lọc sai (`start >= end`, `start` không trước giờ máy chủ, khoảng quá 366 ngày ở
    `end`, thiếu múi giờ, khu ngoài F/H, block lạ, chuyến không có): 422
    VALIDATION_ERROR ở chính trường.
    """
    return services.kpi_report_page(_kpi_filter(query))


@router.get(
    "/reports/events",
    response=ReportEventPageOut,
    operation_id="list_report_events",
    tags=["reports"],
)
def list_report_events(request, query: Query[ReportEventQuery]):
    """Nhật ký tác nghiệp của báo cáo S2: sự kiện vị trí (đặt, dời, nhấc; mọi nguồn,
    kể cả đã bị hoàn tác) theo cùng bộ lọc với `GET /api/reports/kpi`, mới nhất trước,
    phân trang keyset theo (thời điểm, id). Lọc block/khu khớp block nguồn hoặc đích;
    lọc tàu theo container của chuyến. Chỉ đọc.

    Bộ lọc sai (kể cả khoảng quá 366 ngày, báo ở `end`): 422 VALIDATION_ERROR ở chính
    trường; cursor sai: 422 ở `cursor`.
    """
    return services.report_events(
        _kpi_filter(query),
        cursor=query.cursor,
        limit=query.limit,
    )
