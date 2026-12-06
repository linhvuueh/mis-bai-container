"""Giao thức job của bộ tối ưu trên API ngoài `/api/ext/v1/optimizer` (AD-13, AD-16,
FR-26; story 7.3 phần A). `config/api_ext.py` gắn router này vào `/optimizer`.

Mỗi endpoint gọi một hàm service `@entrypoint` với tác nhân `API_KEY`
(`common.actors.api_key_actor`), không chứa luật nghiệp vụ, không truy vấn ORM:
- `GET /ping`: kiểm kết nối (chuyển từ `common/ext_api.py`, giữ đường dẫn, operation_id
  và response);
- `POST /jobs/claim`: nhận job kế tiếp; 204 không body khi không có job;
- `POST /jobs/{job_code}/result`: nộp kết quả;
- `POST /jobs/{job_code}/fail`: báo không giải được.
Nộp hay báo lỗi muộn: service đã lưu (transaction đã commit) và trả `late`, lớp này mới
trả 409 `JOB_EXPIRED`: ném `DomainError` trong `@entrypoint` sẽ rollback cả kết quả
muộn. Lỗi khác theo dạng chung (404, 409 `JOB_TOKEN_INVALID`/`JOB_PAYLOAD_MISMATCH`,
422).
"""

import json
from http import HTTPStatus
from typing import Annotated

from django.http import HttpRequest
from ninja import Path
from ninja import Status
from pydantic import ValidationError

from mis.common.actors import api_key_actor
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.errors import validation_fields
from mis.common.ext import ExtScope
from mis.common.ext import ext_router
from mis.common.ext import ping_payload
from mis.common.schemas import ExtPingOut
from mis.optimization import services
from mis.optimization.schemas import OptimizerClaimIn
from mis.optimization.schemas import OptimizerClaimOut
from mis.optimization.schemas import OptimizerFailIn
from mis.optimization.schemas import OptimizerFailOut
from mis.optimization.schemas import OptimizerResultIn
from mis.optimization.schemas import OptimizerResultOut

optimizer_router = ext_router(ExtScope.OPTIMIZER)

# Body của claim không bắt buộc (bộ tối ưu có thể POST không body): Ninja không nhận
# body rỗng cho một tham số schema, nên endpoint tự đọc body và khai báo schema của nó
# trong OpenAPI.
CLAIM_BODY_INVALID = "JSON không hợp lệ, cần một object."
CLAIM_REQUEST_BODY = {
    "required": False,
    "content": {"application/json": {"schema": OptimizerClaimIn.model_json_schema()}},
}

JobCodePath = Annotated[
    str,
    Path(description="Mã job dạng J-000123 (trả về lúc claim)."),
]


@optimizer_router.get("/ping", response=ExtPingOut, operation_id="ping_optimizer")
def ping_optimizer(request: HttpRequest):
    """Kiểm kết nối bằng key `optimizer`: trả phạm vi, prefix của key, giờ máy chủ."""
    return ping_payload(request)


def _claim_body(request: HttpRequest) -> OptimizerClaimIn:
    """Body của claim; rỗng là mọi loại. Sai dạng: 422 `VALIDATION_ERROR`."""
    if not request.body:
        return OptimizerClaimIn()
    try:
        data = json.loads(request.body)
    except ValueError as error:
        raise _claim_body_error() from error
    if not isinstance(data, dict):
        raise _claim_body_error()
    try:
        return OptimizerClaimIn.model_validate(data)
    except ValidationError as error:
        raise DomainError(
            ErrorCode.VALIDATION_ERROR,
            fields=validation_fields(
                [
                    {**item, "loc": ("body", "payload", *item["loc"])}
                    for item in error.errors()
                ],
            ),
        ) from error


def _claim_body_error() -> DomainError:
    return DomainError(
        ErrorCode.VALIDATION_ERROR,
        fields={"body": [CLAIM_BODY_INVALID]},
    )


@optimizer_router.post(
    "/jobs/claim",
    response={HTTPStatus.OK: OptimizerClaimOut, HTTPStatus.NO_CONTENT: None},
    operation_id="claim_optimizer_job",
    openapi_extra={"requestBody": CLAIM_REQUEST_BODY},
)
def claim_optimizer_job(request: HttpRequest):
    """Nhận job kế tiếp (claim nguyên tử: hai bộ tối ưu không nhận trùng job): job
    `NEW` còn hạn cũ nhất, loại thuộc `types` nếu có (body không bắt buộc). Trả 200
    kèm `claim_token`, `snapshot`, `request`; không có job thì 204 không body."""
    kinds = _claim_body(request).types
    claimed = services.claim_next_job(
        api_key_actor(request.auth),  # type: ignore[attr-defined]
        kinds,
    )
    if claimed is None:
        return Status(HTTPStatus.NO_CONTENT, None)
    return {
        "job_code": claimed.code,
        "kind": claimed.kind,
        "deadline_at": claimed.deadline_at,
        "claim_token": str(claimed.claim_token),
        "snapshot": claimed.payload.get("snapshot", {}),
        "request": claimed.payload.get("request", {}),
    }


@optimizer_router.post(
    "/jobs/{job_code}/result",
    response=OptimizerResultOut,
    operation_id="submit_optimizer_result",
    exclude_none=True,
)
def submit_optimizer_result(
    request: HttpRequest,
    job_code: JobCodePath,
    payload: OptimizerResultIn,
):
    """Nộp kết quả của job (kèm đúng `claim_token`). Đúng hạn: MIS đánh giá mọi đề xuất
    bằng ràng buộc cứng, trả 200 `{status, accepted, rejected}`. Nộp lại cùng body trả
    lại đúng kết quả cũ; khác body 409 JOB_PAYLOAD_MISMATCH. Sau hạn: kết quả được lưu
    là kết quả muộn (không dùng) và trả 409 JOB_EXPIRED."""
    outcome = services.submit_result(
        api_key_actor(request.auth),  # type: ignore[attr-defined]
        job_code,
        payload.claim_token,
        payload.model_dump(exclude={"claim_token"}, exclude_none=True),
    )
    if outcome.late:
        raise DomainError(ErrorCode.JOB_EXPIRED)
    evaluation = outcome.evaluation or {}
    return {
        "status": outcome.status.value,
        "accepted": evaluation.get("accepted", []),
        "rejected": evaluation.get("rejected", []),
    }


@optimizer_router.post(
    "/jobs/{job_code}/fail",
    response=OptimizerFailOut,
    operation_id="fail_optimizer_job",
)
def fail_optimizer_job(
    request: HttpRequest,
    job_code: JobCodePath,
    payload: OptimizerFailIn,
):
    """Báo không giải được job (kèm đúng `claim_token` và lý do): 200 `FAILED`, MIS dùng
    luật dự phòng ngay. Gửi lại cùng lý do trả lại kết quả cũ; khác lý do 409
    JOB_PAYLOAD_MISMATCH. Sau hạn: lý do được lưu và trả 409 JOB_EXPIRED."""
    outcome = services.fail_job(
        api_key_actor(request.auth),  # type: ignore[attr-defined]
        job_code,
        payload.claim_token,
        payload.reason,
    )
    if outcome.late:
        raise DomainError(ErrorCode.JOB_EXPIRED)
    return {"status": outcome.status.value}
