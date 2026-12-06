"""Schema vào/ra của API `optimization` (JSON snake_case, enum chữ HOA).

Story 7.3 phần A: giao thức job của bộ tối ưu trên API ngoài `/api/ext/v1/optimizer`
(`ext_api.py`). Đã công bố thì không đổi phá vỡ (thêm trường mới vào response thì được).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from typing import Literal

from ninja import Field
from ninja import Schema

from mis.optimization.rules.job import JobKind
from mis.optimization.rules.job import JobStatus
from mis.optimization.rules.job import SuggestionSource
from mis.optimization.rules.outcome import ReasonKind

CLAIM_TOKEN_DESCRIPTION = "Mã nhận job (UUID) trả về lúc claim."


# Loại job viết thẳng (không qua enum) để schema của body claim không có `$defs`: body
# này khai báo tay trong OpenAPI (`ext_api.CLAIM_REQUEST_BODY`).
ClaimJobKind = Literal["SINGLE", "VESSEL_BATCH", "RESHUFFLE"]


class OptimizerClaimIn(Schema):
    """Body của claim (không bắt buộc): loại job bộ tối ưu nhận (bỏ trống: mọi loại)."""

    types: list[ClaimJobKind] | None = Field(
        default=None,
        description=(
            "Các loại job muốn nhận (SINGLE, VESSEL_BATCH, RESHUFFLE). Bỏ trống hoặc "
            "rỗng: nhận mọi loại."
        ),
    )


class OptimizerClaimOut(Schema):
    """Job vừa nhận (200). Không có job: 204 không body."""

    job_code: str = Field(description="Mã job dạng J-000123.")
    kind: JobKind = Field(description="Loại job: SINGLE, VESSEL_BATCH hay RESHUFFLE.")
    deadline_at: datetime = Field(
        description="Hạn nộp kết quả (UTC). Nộp sau hạn: 409 JOB_EXPIRED.",
    )
    claim_token: str = Field(
        description="Mã nhận job (UUID), phải gửi kèm khi nộp kết quả hay báo lỗi.",
    )
    snapshot: dict[str, Any] = Field(
        description="Ảnh chụp bãi lúc tạo job: block, claim, container (hợp đồng mục 3).",
    )
    request: dict[str, Any] = Field(
        description=(
            "Yêu cầu của job: `place` (container cần xếp, theo thứ tự) và `retrieve` "
            "(container cần lấy, chỉ job RESHUFFLE)."
        ),
    )


class OptimizerPlacementIn(Schema):
    """Một đề xuất ô cho job SINGLE hay VESSEL_BATCH."""

    container_number: str = Field(
        description="Số container, phải thuộc request.place của job (mỗi số một lần).",
    )
    slot: str = Field(description="Mã ô đích dạng block-bay-row-tier, vd. F5-12-3-1.")


class OptimizerMoveIn(Schema):
    """Một bước của chuỗi đảo chuyển (job RESHUFFLE)."""

    seq: int = Field(
        ge=1,
        le=32767,
        description="Thứ tự bước, số nguyên dương (1 đến 32767), không trùng.",
    )
    container_number: str = Field(
        description="Số container, phải thuộc request.place của job (mỗi số một lần).",
    )
    from_slot: str = Field(
        description="Ô hiện tại của container (sau các bước trước), vd. F5-12-3-4.",
    )
    to_slot: str = Field(description="Ô đích của bước, vd. F5-13-1-2.")


class OptimizerResultIn(Schema):
    """Kết quả của job: `placements` cho SINGLE/VESSEL_BATCH, `moves` cho RESHUFFLE."""

    claim_token: str = Field(description=CLAIM_TOKEN_DESCRIPTION)
    placements: list[OptimizerPlacementIn] | None = Field(
        default=None,
        description=(
            "Đề xuất ô cho job SINGLE/VESSEL_BATCH, đánh giá cộng dồn theo thứ tự gửi. "
            "Container không có đề xuất dùng luật dự phòng."
        ),
    )
    moves: list[OptimizerMoveIn] | None = Field(
        default=None,
        description=(
            "Chuỗi đảo chuyển cho job RESHUFFLE, đánh giá theo seq tăng dần; một bước vi "
            "phạm thì cả chuỗi bị loại."
        ),
    )


class OptimizerViolationOut(Schema):
    """Một vi phạm của đề xuất bị loại."""

    code: str = Field(
        description=(
            "Mã vi phạm: HC-1 … HC-8, hoặc mã riêng của chuỗi đảo chuyển "
            "(MOVE_SOURCE_MISMATCH, MOVE_INTO_RETRIEVE_STACK, MOVE_INTO_SERVED_TARGET)."
        ),
    )
    message: str = Field(description="Câu giải thích tiếng Việt.")


class OptimizerAcceptedOut(Schema):
    """Một đề xuất được nhận (MIS ghi gợi ý nguồn MIP)."""

    container_number: str = Field(description="Số container.")
    slot: str | None = Field(
        default=None,
        description="Ô đích (job SINGLE/VESSEL_BATCH).",
    )
    to_slot: str | None = Field(
        default=None,
        description="Ô đích của bước (job RESHUFFLE).",
    )
    seq: int | None = Field(default=None, description="Thứ tự bước (job RESHUFFLE).")


class OptimizerRejectedOut(OptimizerAcceptedOut):
    """Một đề xuất bị loại: container đó dùng luật dự phòng."""

    hc_violations: list[OptimizerViolationOut] = Field(
        description=(
            "Vi phạm của đề xuất (rỗng với bước khác của chuỗi bị loại vì một bước vi "
            "phạm)."
        ),
    )
    note: str | None = Field(
        default=None,
        description="chain_rejected: bước này bị loại vì một bước khác của chuỗi vi phạm.",
    )


class OptimizerResultOut(Schema):
    """Kết quả nộp đúng hạn (200). Nộp lại cùng body trả lại đúng kết quả này."""

    status: Literal["SUCCEEDED"] = Field(description="Trạng thái job: SUCCEEDED.")
    accepted: list[OptimizerAcceptedOut] = Field(
        description="Đề xuất đạt ràng buộc cứng, MIS dùng (nguồn MIP).",
    )
    rejected: list[OptimizerRejectedOut] = Field(
        description="Đề xuất bị loại kèm vi phạm; container đó dùng luật dự phòng.",
    )


class OptimizerFailIn(Schema):
    """Báo không giải được job."""

    claim_token: str = Field(description=CLAIM_TOKEN_DESCRIPTION)
    reason: str = Field(
        min_length=1,
        max_length=500,
        description="Lý do không giải được, 1 đến 500 ký tự.",
    )


class OptimizerFailOut(Schema):
    """Kết quả báo lỗi đúng hạn (200): MIS dùng luật dự phòng ngay."""

    status: Literal["FAILED"] = Field(description="Trạng thái job: FAILED.")


# ---------------------------------------------------------------------------
# API nội bộ (story 7.3 phần B): job, nguồn cuối cùng và lý do của một lệnh qua bộ tối
# ưu, cho D5 (hàng đợi) và D3 (chi tiết kế hoạch tàu). `operations.schemas` dùng.
# ---------------------------------------------------------------------------


class JobViolationOut(Schema):
    """Một vi phạm của đề xuất MIP bị loại."""

    code: str = Field(
        description=(
            "Mã vi phạm: HC-1 … HC-8, mã riêng của chuỗi đảo chuyển (vd. "
            "MOVE_SOURCE_MISMATCH), hoặc CHAIN_REJECTED (bước này bị loại vì bước "
            "khác của chuỗi vi phạm)."
        ),
    )
    message: str = Field(description="Câu giải thích tiếng Việt.")


class OptimizerInfoOut(Schema):
    """Job tối ưu của lệnh, nguồn cuối cùng và lý do (máy chủ phân loại)."""

    job_code: str = Field(description="Mã job tối ưu, vd. J-000123.")
    job_status: JobStatus = Field(
        description="Trạng thái job: NEW, CLAIMED, SUCCEEDED, EXPIRED, FAILED.",
    )
    final_source: SuggestionSource | None = Field(
        description=(
            "Nguồn cuối cùng của ô đích: MIP (bộ tối ưu), FALLBACK (luật dự phòng), "
            "MANUAL; null khi chưa có."
        ),
    )
    reason_kind: ReasonKind = Field(
        description=(
            "Lý do: MIP_ACCEPTED (dùng đề xuất), MIP_REJECTED (đề xuất bị loại, xem "
            "hc_violations), LATE (kết quả về muộn), FAILED (bộ tối ưu báo lỗi, xem "
            "fail_reason), EXPIRED (hết hạn, không có kết quả), NO_MIP_RESULT (không "
            "đề xuất cho container này), PENDING (đang chờ bộ tối ưu), MANUAL_OVERRIDE "
            "(Điều độ đã đặt ô tay sau khi tối ưu)."
        ),
    )
    hc_violations: list[JobViolationOut] = Field(
        description=(
            "Vi phạm của đề xuất bị loại (chỉ khi MIP_REJECTED); rỗng khi bị loại lúc "
            "áp dụng hay lý do khác."
        ),
    )
    fail_reason: str | None = Field(
        description="Lý do bộ tối ưu báo không giải được; không có thì null.",
    )


class OptimizerJobOut(Schema):
    """Job tối ưu hiện hành của một kế hoạch tàu (đầu trang D3)."""

    code: str = Field(description="Mã job tối ưu, vd. J-000123.")
    status: JobStatus = Field(
        description="Trạng thái job: NEW, CLAIMED, SUCCEEDED, EXPIRED, FAILED.",
    )
    late: bool = Field(description="Kết quả (hay báo lỗi) của bộ tối ưu về sau hạn.")
    fail_reason: str | None = Field(
        description="Lý do bộ tối ưu báo không giải được; không có thì null.",
    )
    finished_at: datetime | None = Field(
        description="Lúc job vào trạng thái cuối; job còn mở thì null.",
    )
