"""Schema vào/ra của API `common` (JSON snake_case, enum chữ HOA).

`SlotSchema` (AD-6, AD-29) là dạng JSON duy nhất của một ô: mọi API trả ô dùng nó.
"""

from datetime import datetime
from typing import TYPE_CHECKING
from typing import Any
from typing import Literal

from ninja import Field
from ninja import Schema

if TYPE_CHECKING:
    from mis.common.rules.slot import Slot


class MetaOut(Schema):
    server_now: datetime
    session_idle_timeout_seconds: int
    session_expiry_warning_seconds: int
    session_heartbeat_interval_seconds: int
    password_min_length: int
    cutoff_warning_hours: int = Field(
        description=(
            "Cut-off của chuyến còn ≤ chừng này giờ thì màn Tàu/chuyến cảnh báo "
            "(setting MIS_CUTOFF_WARNING_HOURS)."
        ),
    )
    import_max_rows: int = Field(
        description=(
            "Số dòng dữ liệu tối đa của một file import (setting MIS_IMPORT_MAX_ROWS); "
            "quá thì 422 IMPORT_TOO_LARGE."
        ),
    )
    import_max_bytes: int = Field(
        description=(
            "Dung lượng tối đa của một file import, byte (setting "
            "MIS_IMPORT_MAX_BYTES); quá thì 422 IMPORT_TOO_LARGE."
        ),
    )
    max_vgm_kg: int = Field(
        description=(
            "VGM tối đa (kg) của một container (setting MIS_MAX_VGM_KG). Đăng ký giao "
            "dịch hạ hàng xuất khai VGM vượt số này thì 422 ở `vgm_kg`."
        ),
    )
    transaction_max_days_ahead: int = Field(
        description=(
            "Ngày dự kiến của giao dịch cổng từ hôm nay tới hôm nay + chừng này ngày "
            "(giờ máy chủ, Asia/Ho_Chi_Minh; setting MIS_TRANSACTION_MAX_DAYS_AHEAD)."
        ),
    )
    job_deadline_single_seconds: int = Field(
        description=(
            "Hạn của job tối ưu SINGLE (gate-in hạ hàng), giây tính từ lúc tạo job "
            "(setting MIS_JOB_DEADLINE_SINGLE_SECONDS). Quá hạn thì dùng luật dự phòng."
        ),
    )
    job_deadline_reshuffle_seconds: int = Field(
        description=(
            "Hạn của job tối ưu RESHUFFLE (chuỗi đảo chuyển), giây tính từ lúc tạo job "
            "(setting MIS_JOB_DEADLINE_RESHUFFLE_SECONDS)."
        ),
    )
    job_deadline_vessel_batch_seconds: int = Field(
        description=(
            "Hạn của job tối ưu VESSEL_BATCH (kế hoạch tàu), giây tính từ lúc tạo job "
            "(setting MIS_JOB_DEADLINE_VESSEL_BATCH_SECONDS)."
        ),
    )
    gate_photo_max_bytes: int = Field(
        description=(
            "Dung lượng tối đa của một ảnh gate tải lên, byte (setting "
            "MIS_GATE_PHOTO_MAX_BYTES); quá thì 400 PHOTO_TOO_LARGE."
        ),
    )
    gate_personal_data_retention_days: int = Field(
        description=(
            "Dữ liệu cá nhân của lượt xe (biển số, tên tài xế, seal nhập, ảnh) bị xóa "
            "sau chừng này ngày kể từ lúc xe ra cổng; xe chưa ra cổng thì từ lần cập "
            "nhật cuối của lượt (setting MIS_GATE_PERSONAL_DATA_RETENTION_DAYS)."
        ),
    )
    gate_photo_unconfirmed_ttl_hours: int = Field(
        description=(
            "Ảnh gate chưa xác nhận (chưa gắn vào gate-in) bị xóa sau chừng này giờ "
            "(setting MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS)."
        ),
    )
    support_phone: str | None = Field(
        description=(
            "Số điện thoại hỗ trợ khách hàng (setting MIS_SUPPORT_PHONE); null khi "
            "chưa đặt."
        ),
    )
    support_email: str | None = Field(
        description=(
            "Email hỗ trợ khách hàng (setting MIS_SUPPORT_EMAIL); null khi chưa đặt."
        ),
    )
    support_contact_assumed: bool = Field(
        description=(
            "Số và email hỗ trợ là giá trị giả định, màn ghi kèm \"(giả định)\" "
            "(setting MIS_SUPPORT_CONTACT_ASSUMED)."
        ),
    )
    cabin_undo_seconds: int = Field(
        description=(
            'Nút "Hoàn tác" ở cabin hiện chừng này giây sau khi "Hoàn thành" thành '
            "công (setting MIS_CABIN_UNDO_SECONDS); luôn nhỏ hơn cửa sổ hoàn tác của "
            "máy chủ."
        ),
    )
    gate_undo_seconds: int = Field(
        description=(
            'Nút "Hoàn tác" ở G3 hiện chừng này giây sau khi gate-in thành công '
            "(setting MIS_GATE_UNDO_SECONDS); luôn nhỏ hơn cửa sổ hoàn tác của máy chủ."
        ),
    )


class WorkerHealthOut(Schema):
    name: str = Field(description="Tên worker, một mục của MIS_EXPECTED_WORKERS.")
    last_beat_at: datetime | None = Field(
        description="Heartbeat mới nhất (giờ CSDL); null khi worker chưa từng ghi.",
    )
    age_seconds: float | None = Field(
        description="Tuổi heartbeat mới nhất, giây; null khi chưa từng ghi.",
    )
    stale: bool = Field(
        description=(
            "Worker coi như chết: chưa từng ghi heartbeat, hoặc heartbeat cũ hơn "
            "MIS_WORKER_STALE_SECONDS."
        ),
    )


class HealthOut(Schema):
    """Sức khỏe của các tiến trình worker (AD-12). HTTP 200 khi `status` là OK, 503
    (cùng body) khi STALE."""

    status: Literal["OK", "STALE"]
    server_now: datetime = Field(description="Giờ CSDL lúc đo tuổi heartbeat.")
    workers: list[WorkerHealthOut]


# ------------------------------------------------------------------------------------
# Pipeline import chung (story 2.10 phần B; `mis/common/imports/`).
# ------------------------------------------------------------------------------------

ImportPhaseLiteral = Literal[
    "VALIDATING",
    "VALIDATED",
    "COMMITTING",
    "COMMITTED",
    "FAILED",
]


class ImportKindColumnOut(Schema):
    field: str = Field(description="Tên trường API của cột, vd. vessel_name.")
    header: str = Field(description="Tiêu đề cột của file mẫu, vd. Tên tàu.")
    required: bool = Field(
        description=(
            "Cột bắt buộc: file thiếu cột này thì 422 IMPORT_TEMPLATE_MISMATCH. Ô trống ở "
            'cột này do handler kiểm theo luật của nó (vd. tàu/chuyến báo "Bắt buộc nhập.").'
        ),
    )


class ImportKindOut(Schema):
    kind: str = Field(description="Mã loại import, vd. VESSEL_VISITS.")
    label: str = Field(description="Tên loại cho người đọc, vd. Tàu/chuyến.")
    columns: list[ImportKindColumnOut] = Field(
        description="Các cột của file mẫu, theo thứ tự mẫu.",
    )


class ImportKindListOut(Schema):
    items: list[ImportKindOut]


class ImportTaskErrorOut(Schema):
    code: str = Field(description="Mã lỗi (ErrorCode), vd. IMPORT_ABORTED.")
    message: str


class ImportRowErrorOut(Schema):
    field: str | None = Field(
        description="Tên trường (tên API của cột); null khi lỗi không thuộc cột nào.",
    )
    code: str = Field(description="Mã lỗi, vd. VALIDATION_ERROR.")
    message: str


class ImportRowOut(Schema):
    row: int = Field(description="Số dòng trong file (dòng dữ liệu đầu là 2).")
    status: Literal["VALID", "ERROR"]
    action: Literal["CREATE", "UPDATE", "UNCHANGED"] | None = Field(
        description=(
            "Pha kiểm: việc sẽ làm; pha ghi: việc đã làm. Null khi dòng lỗi (pha ghi: "
            "dòng bị bỏ)."
        ),
    )
    values: dict[str, Any] = Field(
        description=(
            "Giá trị đã đổi kiểu theo tên trường; giờ là ISO-8601 có múi giờ; null khi "
            "ô trống hoặc sai kiểu."
        ),
    )
    errors: list[ImportRowErrorOut]


class ImportValidationOut(Schema):
    total: int
    valid: int
    errors: int
    create: int
    update: int
    unchanged: int


class ImportCommitOut(Schema):
    total: int = Field(description="Số dòng hợp lệ của pha kiểm được đem ghi.")
    create: int
    update: int
    unchanged: int
    skipped: int = Field(
        description="Dòng bị bỏ khi ghi (kiểm lại thấy lỗi, hoặc hàm lõi từ chối).",
    )


class ImportSummaryOut(Schema):
    """Một lần import (id là id task kiểm), không kèm kết quả từng dòng."""

    id: int
    kind: str
    kind_label: str
    file_name: str
    phase: ImportPhaseLiteral = Field(
        description=(
            "VALIDATING: đang kiểm; VALIDATED: kiểm xong, chưa ghi; COMMITTING: đang "
            "ghi; COMMITTED: đã ghi; FAILED: kiểm hoặc lần ghi gần nhất thất bại "
            "(`error`)."
        ),
    )
    created_at: datetime
    progress_done: int = Field(description="Tiến độ của pha đang chạy hoặc vừa xong.")
    progress_total: int | None
    validation: ImportValidationOut | None = Field(
        description="Tổng của pha kiểm; null khi chưa kiểm xong.",
    )
    commit: ImportCommitOut | None = Field(
        description="Tổng của lần ghi gần nhất; null khi chưa ghi xong.",
    )
    can_commit: bool = Field(
        description=(
            "Ghi được ngay: kiểm xong, có dòng hợp lệ, chưa có lần ghi nào hoặc lần "
            'ghi gần nhất FAILED (nút "Thử lại").'
        ),
    )
    error: ImportTaskErrorOut | None = Field(
        description="Lỗi của task thất bại (phase FAILED); null nếu không.",
    )


class ImportOut(ImportSummaryOut):
    """Một lần import kèm kết quả từng dòng của cả hai pha."""

    rows: list[ImportRowOut] = Field(
        description="Kết quả pha kiểm, mỗi dòng dữ liệu một mục; rỗng khi chưa xong.",
    )
    commit_rows: list[ImportRowOut] = Field(
        description=(
            "Kết quả lần ghi gần nhất (các dòng hợp lệ đem ghi); rỗng khi chưa xong."
        ),
    )


class SessionOut(Schema):
    """Hạn phiên: SPA tính giờ còn lại theo `expires_at` trừ `server_now` (không lấy
    đồng hồ máy khách làm mốc)."""

    expires_at: datetime
    server_now: datetime


class SlotSchema(Schema):
    """Một ô của bãi (AD-6): mã `F5-31-2-3` (qua `common.rules.slot.Slot`) và bốn
    phần của nó, đánh số từ 1. Dựng từ `Slot` bằng `SlotSchema.from_slot`; Ninja cũng
    đọc thẳng được một `Slot` (cùng tên thuộc tính, `code` là thuộc tính của `Slot`)."""

    code: str = Field(description="Mã ô block-bay-row-tier, ví dụ F5-31-2-3.")
    block_code: str = Field(description="Mã block, ví dụ F5.")
    bay: int = Field(description="Bay, đánh số từ 1.")
    row: int = Field(description="Row, đánh số từ 1.")
    tier: int = Field(description="Tier, đánh số từ 1 (tier 1 ở dưới cùng).")

    @classmethod
    def from_slot(cls, slot: Slot) -> SlotSchema:
        return cls(
            code=slot.code,
            block_code=slot.block_code,
            bay=slot.bay,
            row=slot.row,
            tier=slot.tier,
        )


class ExtPingOut(Schema):
    """Kết quả kiểm kết nối của API ngoài (story 7.1)."""

    scope: str = Field(description="Phạm vi của key vừa dùng (optimizer, ai, unity).")
    key_prefix: str = Field(description="12 ký tự đầu của key vừa dùng.")
    server_time: datetime = Field(description="Giờ máy chủ MIS (UTC).")
