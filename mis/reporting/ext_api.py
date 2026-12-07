"""Dữ liệu lịch sử cho AI trên API ngoài `/api/ext/v1/ai` (FR-21, AD-15, AD-16; story
8.5 phần A) và replay cho Unity trên `/api/ext/v1/unity` (FR-27; story 8.6 phần B).
`config/api_ext.py` gắn hai router này vào `/ai` và `/unity`.

Mỗi endpoint chỉ gọi service và tuần tự hóa kết quả, không chứa luật nghiệp vụ, không
truy vấn ORM:
- `GET /ping`: kiểm kết nối (chuyển từ `common/ext_api.py`, giữ đường dẫn, operation_id
  và response);
- `GET /container-visits`: một trang lượt container của
  `reporting.services.ai_container_visits` (hàm truy vấn duy nhất của FR-21);
- `GET /unity/ping`: kiểm kết nối (chuyển từ `common/ext_api.py`, giữ đường dẫn,
  operation_id và response);
- `GET /unity/replay`: một trang replay của `reporting.services.unity_replay` (hàm
  truy vấn duy nhất của FR-27).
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
from mis.reporting.schemas import UnityReplayPageOut
from mis.reporting.schemas import UnityReplayQuery

ai_router = ext_router(ExtScope.AI)
unity_router = ext_router(ExtScope.UNITY)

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
        raise _external_fields(error) from error


def _external_fields(error: DomainError) -> DomainError:
    """Lỗi mới (không sửa lỗi gốc) với `fields` theo tên tham số của API ngoài
    (`FIELD_NAMES`)."""
    return DomainError(
        error.code,
        message=error.message,
        fields={
            FIELD_NAMES.get(name, name): messages
            for name, messages in error.fields.items()
        },
    )


@unity_router.get("/ping", response=ExtPingOut, operation_id="ping_unity")
def ping_unity(request):
    """Kiểm kết nối bằng key `unity`: trả phạm vi, prefix của key, giờ máy chủ."""
    return ping_payload(request)


@unity_router.get(
    "/replay",
    response=UnityReplayPageOut,
    operation_id="get_unity_replay",
)
def get_unity_replay(request, query: Query[UnityReplayQuery]):
    """Replay nhật ký tác nghiệp của khoảng `[from, to)` để dựng lại hoạt động bãi.
    Trang đầu có ảnh chụp tồn bãi tại `from` (`snapshot`) và trang sự kiện đầu tiên;
    các trang sau (`cursor`) chỉ có sự kiện, `snapshot` null.

    Cắt và sắp theo `event_id` (thứ tự ghi), không theo `occurred_at`: sự kiện là mọi
    sự kiện có mốc cắt của `from` < `event_id` ≤ mốc cắt của `to` (mốc cắt của T là
    `event_id` lớn nhất có `occurred_at < T`), kể cả GATE_IN/GATE_OUT và cặp đã hoàn
    tác (UNDO có `reverses_id`). Gộp ảnh chụp với các sự kiện vị trí theo `event_id` ra
    đúng tồn bãi tại `to`. Chỉ phục vụ khoảng đã ổn định (`to` không sau giờ máy chủ
    trừ cửa sổ ổn định), nên gọi lại luôn ra cùng kết quả. Không có dữ liệu cá nhân.
    Chỉ đọc.

    Khoảng sai (thiếu múi giờ, `from >= to`, quá 31 ngày, `to` chưa ổn định): 422
    VALIDATION_ERROR ở `from`/`to`; cursor sai hoặc của khoảng khác: 422 ở `cursor`;
    đang nạp lịch sử giả lập: 409 CONFLICT_RETRY.
    """
    try:
        return services.unity_replay(
            query.from_,
            query.to,
            cursor=query.cursor,
            limit=query.limit,
        )
    except DomainError as error:
        if not error.fields:
            raise
        raise _external_fields(error) from error
