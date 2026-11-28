"""Lớp api của `common`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.

Cũng chứa phần HTTP của `Idempotency-Key` (AD-26) cho lớp api của mọi module: kiểu
header `IdempotencyKeyHeader` và hàm dựng `idempotency(...)` (phần chạy trong
transaction ở `mis/common/idempotency.py`).
"""

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import UUID

from django.http import HttpResponse
from ninja import File
from ninja import Form
from ninja import HeaderEx
from ninja import P
from ninja import PathEx
from ninja import Router
from ninja import Schema
from ninja import Status
from ninja import UploadedFile

from mis.common import services
from mis.common.actors import user_actor
from mis.common.auth import OPERATION_ID_ATTR
from mis.common.idempotency import Idempotency
from mis.common.idempotency import IdempotentRequest
from mis.common.imports import pipeline
from mis.common.imports.workbook import XLSX_CONTENT_TYPE
from mis.common.rules import idempotency as idempotency_rules
from mis.common.schemas import HealthOut
from mis.common.schemas import ImportKindListOut
from mis.common.schemas import ImportOut
from mis.common.schemas import ImportSummaryOut
from mis.common.schemas import MetaOut
from mis.common.schemas import SessionOut

if TYPE_CHECKING:
    from collections.abc import Callable

    from mis.common.imports.pipeline import Download
    from mis.common.imports.pipeline import ImportView

router = Router(tags=["meta"])

IDEMPOTENCY_KEY_HEADER = "Idempotency-Key"

# Kiểu của tham số header trong endpoint: `idempotency_key: IdempotencyKeyHeader`.
IdempotencyKeyHeader = HeaderEx[
    UUID,
    P(
        alias=IDEMPOTENCY_KEY_HEADER,
        description=(
            "UUID do client sinh cho mỗi lần bấm; gửi lại (vd. sau lỗi mạng) thì giữ "
            "nguyên. Key tính theo người gửi + thao tác + đối tượng (vd. tài khoản): "
            "cùng key, cùng nội dung trong 24 giờ thì trả lại phản hồi đã lưu, không "
            "làm lần hai; cùng key, khác nội dung thì 422 IDEMPOTENCY_MISMATCH."
        ),
    ),
]


def idempotency[R](  # noqa: PLR0913 (mỗi phần của Idempotency một tham số, gọi bằng tên)
    request,
    key: UUID,
    payload: Schema | None,
    *,
    target: int,
    body: Callable[[R], Any],
    replay_body: Callable[[R], Any] | None = None,
    status: int = HTTPStatus.OK,
) -> Idempotency[R]:
    """Dựng `Idempotency` cho một endpoint ghi (thành công là `status`, mặc định 200;
    202 cho lệnh xếp việc nền).

    - Người gửi là `request.user`.
    - `route` là `operation_id` của endpoint + id đối tượng đã phân tích (`target`), vd.
      `lock_account/12`; không lấy đường dẫn thô, nên cùng key viết id khác (`007`) vẫn
      là một key, và độ dài có cận.
    - `request_hash` băm method + `route` + body đã qua schema (`payload`, None khi
      endpoint không có body).
    """
    operation_id = getattr(request, OPERATION_ID_ATTR, None)
    if not operation_id:
        msg = (
            "Không biết operation_id của request: endpoint phải đi qua ma trận quyền "
            "(register_permission_matrix) của API nội bộ."
        )
        raise AssertionError(msg)
    route = f"{operation_id}/{target}"
    data = None if payload is None else payload.model_dump(mode="json")
    return Idempotency(
        request=IdempotentRequest(
            user_id=request.user.pk,
            route=route,
            key=key,
            request_hash=idempotency_rules.request_hash(
                request.method or "",
                route,
                data,
            ),
        ),
        body=body,
        replay_body=replay_body,
        status=status,
    )


# Công khai vì ma trận quyền khai `get_meta` là PUBLIC (mis/common/permissions.py).
@router.get("/meta", response=MetaOut, operation_id="get_meta")
def get_meta(request):
    """Cấu hình runtime công khai cho SPA (giờ máy chủ, ngưỡng phiên, luật mật khẩu,
    ngưỡng cảnh báo cut-off `cutoff_warning_hours` của màn Tàu/chuyến)."""
    return services.get_meta()


# Công khai (PUBLIC) và gọi được khi cờ bắt đổi mật khẩu đang bật: công cụ giám sát
# gọi không cần đăng nhập.
@router.get(
    "/health",
    response={HTTPStatus.OK: HealthOut, HTTPStatus.SERVICE_UNAVAILABLE: HealthOut},
    operation_id="get_health",
    tags=["health"],
)
def get_health(request):
    """Tuổi heartbeat của mỗi worker (AD-12). 200 khi mọi worker còn tươi; 503 (cùng
    body) khi có worker chưa từng ghi heartbeat hoặc heartbeat cũ hơn
    MIS_WORKER_STALE_SECONDS."""
    health = services.get_health()
    status = HTTPStatus.OK if health.healthy else HTTPStatus.SERVICE_UNAVAILABLE
    return Status(status, health)


# Hai endpoint phiên (AD-17). Middleware luôn coi GET /api/session là poll (không gia
# hạn) và POST /api/session/extend không bao giờ là poll (mis/common/middleware.py).
@router.get(
    "/session",
    response=SessionOut,
    operation_id="get_session",
    tags=["session"],
)
def get_session(request):
    """Hạn phiên hiện tại, không gia hạn. Phiên vừa quá hạn: 401 SESSION_EXPIRED."""
    return services.get_session_status(request.session)


@router.post(
    "/session/extend",
    response=SessionOut,
    operation_id="extend_session",
    tags=["session"],
)
def extend_session(request):
    """Gia hạn phiên (nút "Gia hạn", heartbeat màn hiện trường) rồi trả hạn mới."""
    return services.extend_session(request.session)


# ---------------------------------------------------------------------------
# Pipeline import chung (FR-25, AD-20; story 2.10 phần B; `mis/common/imports/`). Chỉ
# Điều độ/Quản trị (ma trận quyền); lần import của ai thì mọi Điều độ/Quản trị cũng
# đọc được. Id không phải lần import: 404.
#
# Thứ tự khai báo là thứ tự URL: `/imports/kinds` và `/imports/templates/{kind}` đứng
# trước `/imports/{import_id}`.
# ---------------------------------------------------------------------------

# Id lần import (id BackgroundTask) trên đường dẫn: số dương vừa bigint. Ngoài khoảng
# thì 422, không 500.
MAX_IMPORT_ID = 2**63 - 1
ImportIdPath = PathEx[int, P(ge=1, le=MAX_IMPORT_ID)]

# OpenAPI của hai endpoint tải file: thân là file xlsx.
XLSX_RESPONSE: dict[str, Any] = {
    "responses": {
        HTTPStatus.OK: {
            "description": "File xlsx (Content-Disposition: attachment).",
            "content": {
                XLSX_CONTENT_TYPE: {"schema": {"type": "string", "format": "binary"}},
            },
        },
    },
}


def _attachment(download: Download) -> HttpResponse:
    response = HttpResponse(download.content, content_type=download.content_type)
    response["Content-Disposition"] = f'attachment; filename="{download.file_name}"'
    return response


def _role(request) -> object:
    """Vai trò của người gọi (`common` không import `identity`: đọc như
    `common.auth`). Pipeline import lọc loại theo vai trò này."""
    return getattr(request.user, "role", None)


def _summary_body(view: ImportView) -> dict[str, Any]:
    """Body JSON của `ImportSummaryOut` (lưu được cho lần gửi lại cùng key)."""
    return ImportSummaryOut.model_validate(view).model_dump(mode="json")


@router.get(
    "/imports/kinds",
    response=ImportKindListOut,
    operation_id="list_import_kinds",
    tags=["imports"],
)
def list_import_kinds(request):
    """Các loại import đã đăng ký mà vai trò của người gọi dùng được (`kind`, `label`,
    `columns`), theo `kind`. Điều độ/Quản trị thấy mọi loại; GATE chỉ thấy
    CUSTOMS_STATUS."""
    return {"items": pipeline.list_kinds(_role(request))}


@router.get(
    "/imports/templates/{kind}",
    operation_id="download_import_template",
    tags=["imports"],
    openapi_extra=XLSX_RESPONSE,
)
def download_import_template(request, kind: str):
    """File mẫu xlsx của một loại import: sheet đầu chỉ có dòng tiêu đề, sheet "Hướng
    dẫn" ghi kiểu và định dạng từng cột. Loại chưa đăng ký: 404. Vai trò không dùng
    được loại này (GATE chỉ dùng CUSTOMS_STATUS): 403 PERMISSION_DENIED."""
    return _attachment(pipeline.template_workbook(kind, role=_role(request)))


@router.post(
    "/imports",
    response={HTTPStatus.ACCEPTED: ImportSummaryOut},
    operation_id="start_import",
    tags=["imports"],
)
def start_import(request, kind: Form[str], file: File[UploadedFile]):
    """Tải file lên (multipart: `kind`, `file`): đọc file ngay, rồi xếp việc kiểm từng
    dòng; trả 202 kèm `id` của lần import (`phase` VALIDATING). Pha kiểm không ghi gì.

    Nhận `.xlsx` (sheet đầu) hoặc `.csv` UTF-8/UTF-8-BOM; dòng 1 là tiêu đề (tiêu đề
    tiếng Việt của mẫu hoặc tên trường API, không phân biệt hoa thường). Loại chưa đăng
    ký: 422 VALIDATION_ERROR ở `kind`. Vai trò không dùng được loại này (GATE chỉ dùng
    CUSTOMS_STATUS): 403 PERMISSION_DENIED. Đuôi khác, mã khác UTF-8, xlsx hỏng, thiếu
    cột bắt buộc: 422 IMPORT_TEMPLATE_MISMATCH. Quá MIS_IMPORT_MAX_BYTES hay
    MIS_IMPORT_MAX_ROWS dòng (GET /api/meta): 422 IMPORT_TOO_LARGE.
    """
    view = pipeline.start_import(
        user_actor(request.user),
        kind,
        file,
        role=_role(request),
    )
    return Status(HTTPStatus.ACCEPTED, view)


@router.get(
    "/imports/{import_id}",
    response=ImportOut,
    operation_id="get_import",
    tags=["imports"],
)
def get_import(request, import_id: ImportIdPath):
    """Một lần import: loại, tên file, `phase`, tiến độ, tổng, kết quả từng dòng của cả
    hai pha và lỗi của task. Không phải lần import, hay lần import của loại mà vai trò
    không dùng được: 404."""
    return pipeline.get_import(import_id, role=_role(request))


@router.post(
    "/imports/{import_id}/commit",
    response={HTTPStatus.ACCEPTED: ImportSummaryOut},
    operation_id="commit_import",
    tags=["imports"],
)
def commit_import(
    request,
    import_id: ImportIdPath,
    idempotency_key: IdempotencyKeyHeader,
):
    """Ghi các dòng hợp lệ: xếp việc ghi, trả 202 (`phase` COMMITTING).

    Bắt buộc header `Idempotency-Key`: gửi lại cùng key thì nhận lại phản hồi đã lưu.
    Kiểm chưa xong, hay đã có lần ghi đang chờ, đang chạy hoặc đã xong: 409
    IMPORT_NOT_READY. Không có dòng hợp lệ: 409 IMPORT_NO_VALID_ROWS. Lần ghi trước
    FAILED thì gọi lại để thử lại. Không phải lần import, hay lần import của loại mà
    vai trò không dùng được: 404.
    """
    reply = pipeline.commit_import.idempotent(
        idempotency(
            request,
            idempotency_key,
            None,
            target=import_id,
            body=_summary_body,
            status=HTTPStatus.ACCEPTED,
        ),
        user_actor(request.user),
        import_id,
        role=_role(request),
    )
    return Status(reply.status, reply.body)


@router.get(
    "/imports/{import_id}/errors",
    operation_id="download_import_errors",
    tags=["imports"],
    openapi_extra=XLSX_RESPONSE,
)
def download_import_errors(request, import_id: ImportIdPath):
    """File xlsx các dòng lỗi của cả hai pha: các cột gốc (như trong file đã tải lên),
    thêm "Dòng" và "Lỗi". Chưa kiểm xong: 409 IMPORT_NOT_READY. Không phải lần import,
    hay lần import của loại mà vai trò không dùng được: 404."""
    return _attachment(pipeline.error_workbook(import_id, role=_role(request)))
