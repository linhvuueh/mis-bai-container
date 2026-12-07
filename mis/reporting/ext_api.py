"""Dữ liệu lịch sử cho AI trên API ngoài `/api/ext/v1/ai` (FR-21, AD-15, AD-16; story
8.5 phần A). `config/api_ext.py` gắn router này vào `/ai`.

Mỗi endpoint chỉ gọi service và tuần tự hóa kết quả, không chứa luật nghiệp vụ, không
truy vấn ORM:
- `GET /ping`: kiểm kết nối (chuyển từ `common/ext_api.py`, giữ đường dẫn, operation_id
  và response);
- `GET /container-visits`: một trang lượt container của
  `reporting.services.ai_container_visits` (hàm truy vấn duy nhất của FR-21).
Lỗi bộ lọc báo theo tên tham số của API ngoài (`from`, `to`, `block`).
"""

from ninja import Query  # noqa: TC002 (Ninja đọc annotation lúc chạy)

from mis.common.errors import DomainError
from mis.common.ext import ExtScope
from mis.common.ext import ext_router
from mis.common.ext import ping_payload
from mis.common.schemas import ExtPingOut
from mis.reporting import services
from mis.reporting.schemas import AiContainerVisitPageOut
from mis.reporting.schemas import AiContainerVisitQuery

ai_router = ext_router(ExtScope.AI)

# Tên trường lỗi của service -> tên tham số của API ngoài, cho `fields` của lỗi 422 (mọi
# trường service có thể báo).
FIELD_NAMES = {
    "start": "from",
    "end": "to",
    "block_codes": "block",
    "zone": "zone",
    "vessel_visit_id": "vessel_visit_id",
    "cursor": "cursor",
}


@ai_router.get("/ping", response=ExtPingOut, operation_id="ping_ai")
def ping_ai(request):
    """Kiểm kết nối bằng key `ai`: trả phạm vi, prefix của key, giờ máy chủ."""
    return ping_payload(request)


@ai_router.get(
    "/container-visits",
    response=AiContainerVisitPageOut,
    operation_id="list_ai_container_visits",
    by_alias=True,
)
def list_ai_container_visits(request, query: Query[AiContainerVisitQuery]):
    """Dữ liệu lịch sử container cho AI: mỗi item một lượt container (vào/ra bãi, dwell
    time, các đoạn vị trí kèm nguồn gợi ý ô) có thời gian nằm bãi giao `[from, to)`,
    tăng dần theo `visit_id`, phân trang keyset (`cursor`, `limit`). `to` ở tương lai
    thì dữ liệu cắt ở giờ máy chủ; các trang sau dùng cùng mốc cắt với trang đầu. Lọc
    block/khu: lượt có một đoạn vị trí ở block đó trong khoảng; lọc tàu theo lượt của
    chuyến. Không có dữ liệu cá nhân. Chỉ đọc.

    Bộ lọc sai (`from >= to`, `from` không trước giờ máy chủ, khoảng quá 366 ngày ở
    `to`, thiếu múi giờ, khu ngoài F/H, block lạ, chuyến không có): 422
    VALIDATION_ERROR ở chính tham số; cursor sai: 422 ở `cursor`.
    """
    kpi_filter = services.KpiFilter(
        start=query.from_,
        end=query.to,
        block_codes=frozenset(query.block),
        zone=query.zone,
        vessel_visit_id=query.vessel_visit_id,
    )
    try:
        return services.ai_container_visits(
            kpi_filter,
            cursor=query.cursor,
            limit=query.limit,
        )
    except DomainError as error:
        if not error.fields:
            raise
        raise DomainError(
            error.code,
            message=error.message,
            fields={
                FIELD_NAMES.get(name, name): messages
                for name, messages in error.fields.items()
            },
        ) from error
