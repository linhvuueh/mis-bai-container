"""Schema vào/ra của API `gate` (JSON snake_case, enum chữ HOA).

Nghĩa của trường ghi trong `description` để OpenAPI và client sinh ra mang theo. Luật
đăng ký giao dịch (trường theo loại, chứng từ, ngày dự kiến, số container, thuộc tính
hàng) kiểm ở `gate/rules/transaction.py` và services; lỗi theo tên trường.
"""

from datetime import date
from datetime import datetime
from typing import Annotated
from typing import Any

from ninja import Field
from ninja import P
from ninja import PathEx
from ninja import Schema
from pydantic import StrictInt
from pydantic import ValidationError
from pydantic import ValidatorFunctionWrapHandler
from pydantic import field_validator
from pydantic_core import PydanticCustomError

from mis.catalog.rules.lane import LaneDirection
from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import MAX_LIMIT
from mis.common.schemas import SlotSchema
from mis.containers.rules.eligibility import HoldCode
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.visit import AlertKind
from mis.containers.rules.visit import CustomsStatus
from mis.gate.rules import gate_in as gate_in_rules
from mis.gate.rules.gate_in import GateInStage
from mis.gate.rules.gate_in import LaneAttemptKind
from mis.gate.rules.gate_in import LaneAttemptStatus
from mis.gate.rules.gate_in import PlacementSource
from mis.gate.rules.photos import PhotoSource
from mis.gate.rules.transaction import DOCUMENT_MAX_LENGTH
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TransactionOrdering
from mis.gate.rules.transaction import TransactionStatus
from mis.gate.rules.transaction import TruckVisitStatus

# Cận trên của `offset`: `offset + limit` phải vừa bigint của PostgreSQL (vượt thì 422,
# không 500), như các danh sách khác.
MAX_OFFSET = 2**63 - 1 - MAX_LIMIT
# Id trên đường dẫn và id chuyến trong body: số dương vừa bigint của PostgreSQL. Ngoài
# khoảng thì 422, không 500.
MAX_ID = 2**63 - 1
TransactionIdPath = PathEx[int, P(ge=1, le=MAX_ID)]
ContainerIdPath = PathEx[int, P(ge=1, le=MAX_ID)]
AlertIdPath = PathEx[int, P(ge=1, le=MAX_ID)]
VesselVisitId = Annotated[StrictInt, Field(ge=1, le=MAX_ID)]

NOT_FOR_KIND_NOTE = (
    " Gửi kèm (khác rỗng) với loại không dùng trường này: 422 ở chính trường."
)
DOCUMENT_DESCRIPTION = (
    f"Bỏ khoảng trắng đầu/cuối, chuẩn hóa Unicode NFC, 1-{DOCUMENT_MAX_LENGTH} ký tự."
)


class TransactionCreateIn(Schema):
    """Đăng ký một giao dịch cổng. Trường dùng được tùy `kind`; doanh nghiệp lấy từ tài
    khoản đang đăng nhập, không nhận từ body."""

    kind: TransactionKind = Field(
        description=(
            "Loại: EXPORT_DROP (hạ hàng xuất), IMPORT_PICKUP (lấy hàng nhập), "
            "EMPTY_DROP (hạ rỗng), EMPTY_PICKUP (lấy rỗng)."
        ),
    )
    container_number: str | None = Field(
        None,
        description=(
            "Số container ISO 6346 (nhận khoảng trắng và chữ thường, vd. "
            "`tcxu 075954 3`). Bắt buộc với mọi loại. Lấy hàng: container phải đang "
            "trong bãi, đúng hướng (hàng nhập hoặc rỗng), sai thì 422 chỉ `message`."
        ),
    )
    cargo_kind: CargoKind | None = Field(
        None,
        description=(
            "Loại hàng GP, RF, DG. Bắt buộc với EXPORT_DROP và EMPTY_DROP (hạ rỗng "
            "chỉ GP hoặc RF). Lấy hàng: lấy từ lượt container, không khai."
            + NOT_FOR_KIND_NOTE
        ),
    )
    vessel_visit_id: VesselVisitId | None = Field(
        None,
        description=(
            "Id chuyến xếp hàng (danh sách `GET /api/vessel-visits?open=true`). Bắt "
            "buộc với EXPORT_DROP: chuyến phải tồn tại và còn trước cut-off, sai thì "
            "422 chỉ `message`." + NOT_FOR_KIND_NOTE
        ),
    )
    booking_no: str | None = Field(
        None,
        description="Số booking, bắt buộc với EXPORT_DROP. "
        + DOCUMENT_DESCRIPTION
        + NOT_FOR_KIND_NOTE,
    )
    declaration_no: str | None = Field(
        None,
        description="Số tờ khai hải quan, bắt buộc với EXPORT_DROP. "
        + DOCUMENT_DESCRIPTION
        + NOT_FOR_KIND_NOTE,
    )
    document_no: str | None = Field(
        None,
        description=(
            "Chứng từ, bắt buộc với IMPORT_PICKUP (lệnh giao hàng), EMPTY_DROP (số "
            "chứng từ), EMPTY_PICKUP (lệnh trả rỗng). "
        )
        + DOCUMENT_DESCRIPTION
        + NOT_FOR_KIND_NOTE,
    )
    vgm_kg: StrictInt | None = Field(
        None,
        description=(
            "VGM (kg), số nguyên 1-99.999, bắt buộc với EXPORT_DROP. Vượt "
            "`max_vgm_kg` của `/api/meta` thì 422 ở `vgm_kg`." + NOT_FOR_KIND_NOTE
        ),
    )
    imdg_class: str | None = Field(
        None,
        description=(
            "Lớp IMDG dạng chuẩn (vd. 3, 2.1); chỉ EXPORT_DROP hàng DG, và bắt buộc "
            "khi đó." + NOT_FOR_KIND_NOTE
        ),
    )
    set_temperature_c: float | None = Field(
        None,
        description=(
            "Nhiệt độ cài đặt (°C), -40,0 đến 30,0, một chữ số thập phân; chỉ "
            "EXPORT_DROP hàng RF, và bắt buộc khi đó." + NOT_FOR_KIND_NOTE
        ),
    )
    seal_no: str | None = Field(
        None,
        description=(
            "Số seal, 1-20 ký tự chữ không dấu, số, `-`; lưu chữ hoa. Bắt buộc với "
            "EXPORT_DROP." + NOT_FOR_KIND_NOTE
        ),
    )
    line: str | None = Field(
        None,
        description=(
            "Hãng tàu (chỉ để hiển thị), tối đa 60 ký tự; tùy chọn, chỉ EMPTY_DROP."
            + NOT_FOR_KIND_NOTE
        ),
    )
    expected_date: date | None = Field(
        None,
        description=(
            "Ngày dự kiến xe tới (YYYY-MM-DD), bắt buộc. Từ hôm nay (giờ Việt Nam của "
            "máy chủ) tới hôm nay + `transaction_max_days_ahead` ngày của `/api/meta`. "
            "EXPORT_DROP: không sau ngày cut-off của chuyến."
        ),
    )


def first_error_only(value: Any, handler: ValidatorFunctionWrapHandler) -> Any:
    """Thân của validator `mode="wrap"` cho trường danh sách lặp được: lỗi đầu tiên, báo
    ở chính trường (không `status.1`), giữ loại lỗi và `ctx` để có câu tiếng Việt."""
    try:
        return handler(value)
    except ValidationError as error:
        first = error.errors()[0]
        raise PydanticCustomError(
            first["type"],
            "{msg}",
            {**(first.get("ctx") or {}), "msg": first["msg"]},
        ) from None


class TransactionListQuery(Schema):
    """Tham số query của `GET /api/gate-transactions`."""

    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    offset: int = Field(0, ge=0, le=MAX_OFFSET)
    status: list[TransactionStatus] = Field(
        default_factory=list,
        max_length=len(TransactionStatus),
        description=(
            "Trạng thái, lặp được (vd. `?status=PENDING&status=APPROVED`); không "
            "truyền thì mọi trạng thái. Giá trị lạ: 422 ở `status`."
        ),
    )
    ordering: TransactionOrdering = Field(
        TransactionOrdering.CREATED_AT_DESC,
        description=(
            "`-created_at` (mặc định): mới nhất trước; `created_at`: cũ nhất trước "
            "(hàng chờ duyệt của GATE); `-decided_at`: mới duyệt/từ chối trước, giao "
            "dịch chưa quyết đứng cuối (màn Đã xử lý của GATE). Giá trị lạ: 422 ở "
            "`ordering`."
        ),
    )
    mine: bool = Field(
        default=False,
        description=(
            "true: chỉ giao dịch do chính người gọi duyệt hoặc từ chối (`decided_by` "
            "là người gọi). Mặc định false: không lọc."
        ),
    )

    @field_validator("status", mode="wrap")
    @classmethod
    def one_error_per_field(
        cls,
        value: Any,
        handler: ValidatorFunctionWrapHandler,
    ) -> Any:
        """Lỗi đầu tiên, ở chính trường (`first_error_only`)."""
        return first_error_only(value, handler)


class CompanyRefOut(Schema):
    id: int
    name: str = Field(description="Tên doanh nghiệp.")


class VesselVisitRefOut(Schema):
    id: int
    label: str = Field(description="`TÊN TÀU / SỐ CHUYẾN`.")


class UserRefOut(Schema):
    id: int
    label: str = Field(description="Tên hiển thị của tài khoản.")


class TransactionHoldReasonOut(Schema):
    """Một lý do container bị giữ: mã và câu tiếng Việt."""

    code: HoldCode
    message: str


class ContainerConditionOut(Schema):
    """Điều kiện hiện tại của container của giao dịch (đọc lúc gọi API)."""

    customs_status: CustomsStatus = Field(
        description="Cờ hải quan: CLEARED (đã thông quan), NOT_CLEARED (chưa đủ).",
    )
    held: bool = Field(description='Container đang "Bị giữ".')
    held_reasons: list[TransactionHoldReasonOut] = Field(
        description="Lý do bị giữ; rỗng khi không bị giữ.",
    )


class TransactionOut(Schema):
    """Một giao dịch cổng. Trường không dùng cho loại giao dịch là null."""

    id: int = Field(description="Id giao dịch; dùng trên đường dẫn chi tiết.")
    code: str | None = Field(
        description="Mã giao dịch `GD-` cấp khi GATE duyệt; chưa duyệt thì null.",
    )
    kind: TransactionKind
    status: TransactionStatus = Field(
        description="PENDING (chờ duyệt), APPROVED (đã duyệt), REJECTED (từ chối).",
    )
    company: CompanyRefOut = Field(description="Doanh nghiệp đăng ký.")
    container_number: str = Field(description="Số container dạng lưu: liền, chữ hoa.")
    container_number_display: str = Field(
        description="Dạng hiển thị, vd. `TCXU 075954 3`.",
    )
    cargo_kind: CargoKind = Field(
        description="Loại hàng: khai khi hạ hàng, lấy từ lượt container khi lấy hàng.",
    )
    vessel_visit: VesselVisitRefOut | None = Field(
        description="Chuyến xếp (chỉ EXPORT_DROP); loại khác là null.",
    )
    booking_no: str | None
    declaration_no: str | None
    document_no: str | None
    vgm_kg: int | None
    imdg_class: str | None
    set_temperature_c: float | None = Field(description="Nhiệt độ cài đặt (°C).")
    seal_no: str | None
    line: str | None
    expected_date: date
    truck_visit_code: str | None = Field(
        description="Mã lượt xe `LX-` cấp khi GATE duyệt; chưa duyệt thì null.",
    )
    reject_reason: str | None = Field(description="Lý do từ chối; chưa có thì null.")
    container_condition: ContainerConditionOut = Field(
        description='Điều kiện hiện tại của container ("Bị giữ" kèm lý do).',
    )
    decided_at: datetime | None = Field(
        description="Thời điểm GATE duyệt hoặc từ chối (UTC); còn chờ thì null.",
    )
    decided_by: UserRefOut | None = Field(
        description=(
            "Nhân viên GATE đã duyệt hoặc từ chối; còn chờ thì null. Khách hàng luôn "
            "nhận null (không lộ tên nhân viên cảng)."
        ),
    )
    created_at: datetime = Field(description="Thời điểm đăng ký (UTC).")


class LaneRefOut(Schema):
    """Một làn cổng: mã và tên hiển thị."""

    code: str = Field(description="Mã làn, vd. `IN-3`.")
    label: str = Field(description='Tên hiển thị, vd. "Làn IN 3".')


class TruckVisitOut(Schema):
    """Một lượt xe (story 3.3): tạo khi GATE duyệt giao dịch; tài xế đọc mã ở cổng."""

    code: str = Field(description="Mã lượt xe `LX-`, vd. `LX-000457`.")
    status: TruckVisitStatus = Field(
        description=(
            "APPROVED (đã duyệt, chờ xe tới); GATE_IN_PENDING, GATED_IN, GATED_OUT "
            "do Epic 5 thêm."
        ),
    )
    created_at: datetime = Field(description="Thời điểm cấp mã lượt (UTC).")
    transaction: TransactionOut = Field(description="Giao dịch của lượt xe.")
    gated_in_at: datetime | None = Field(
        description="Giờ xe vào cổng (UTC, giờ CSDL lúc giữ được ô); chưa vào: null.",
    )
    lane_in: LaneRefOut | None = Field(
        description="Làn vào lúc xác nhận gate-in; chưa xác nhận: null.",
    )


class TransactionPageOut(Schema):
    items: list[TransactionOut]
    count: int = Field(description="Tổng số giao dịch khớp lọc (mọi trang).")


class TransactionRejectIn(Schema):
    """Body của từ chối giao dịch. Không gửi body (hoặc body null) cũng là thiếu lý do:
    422 REASON_REQUIRED."""

    # Không đặt ràng buộc ở schema: thiếu hay rỗng là 422 REASON_REQUIRED, quá dài là
    # 422 VALIDATION_ERROR ở `reason`, cả hai do services kiểm, sau bước giành
    # Idempotency-Key.
    reason: str | None = Field(
        None,
        description=(
            "Lý do từ chối, bắt buộc, tối đa 500 ký tự (bỏ khoảng trắng đầu/cuối); "
            "thiếu hoặc rỗng thì 422 REASON_REQUIRED. Ghi vào nhật ký kiểm toán và "
            "hiện cho Khách hàng."
        ),
    )


# Không đặt ràng buộc ở schema cho `reason`: thiếu hay rỗng là 422 REASON_REQUIRED, quá
# dài là 422 VALIDATION_ERROR ở `reason`, cả hai do services kiểm (như từ chối).
REASON_DESCRIPTION = (
    "Lý do, bắt buộc, tối đa 500 ký tự (bỏ khoảng trắng đầu/cuối); thiếu hoặc rỗng "
    "thì 422 REASON_REQUIRED. Ghi vào nhật ký kiểm toán."
)


class CustomsStatusIn(Schema):
    """Body của đổi cờ hải quan (story 3.4)."""

    status: CustomsStatus = Field(
        description="Cờ mới: CLEARED (đã thông quan), NOT_CLEARED (chưa đủ).",
    )
    reason: str | None = Field(None, description=REASON_DESCRIPTION)


class AlertResolveIn(Schema):
    """Body của gỡ cảnh báo (story 3.4). Không gửi body (hoặc body null) cũng là thiếu
    lý do: 422 REASON_REQUIRED."""

    reason: str | None = Field(None, description=REASON_DESCRIPTION)


class ContainerFactsAlertOut(Schema):
    """Một cảnh báo đang mở của container."""

    id: int = Field(description="Id cảnh báo; dùng để gỡ.")
    kind: AlertKind
    detail: str = Field(description="Câu tiếng Việt cho người đọc.")


class ContainerFactsOut(Schema):
    """Cờ hải quan, điều kiện và cảnh báo đang mở của một lượt container, sau khi đổi
    (đọc lúc trả lời)."""

    container_id: int = Field(description="Id lượt container.")
    number: str = Field(description="Số container dạng lưu: liền, chữ hoa.")
    number_display: str = Field(description="Dạng hiển thị, vd. `TCXU 075954 3`.")
    customs_status: CustomsStatus = Field(
        description="Cờ hải quan: CLEARED (đã thông quan), NOT_CLEARED (chưa đủ).",
    )
    held: bool = Field(description='Container đang "Bị giữ".')
    held_reasons: list[TransactionHoldReasonOut] = Field(
        description="Lý do bị giữ; rỗng khi không bị giữ.",
    )
    open_alerts: list[ContainerFactsAlertOut] = Field(
        description="Cảnh báo đang mở, theo thứ tự mở.",
    )


# ---------------------------------------------------------------------------
# Làn cổng đang chọn (story 5.1 phần A): POST /api/gate/lane; `lane` của GET /api/me.
# ---------------------------------------------------------------------------

# Cận độ dài của mã làn gửi lên (mã thật dài nhất 5 ký tự), để câu lỗi không lớn theo
# thân yêu cầu.
LANE_CODE_INPUT_MAX_LENGTH = 20


class LaneSelectIn(Schema):
    """Body của chọn làn cổng."""

    lane_code: str = Field(
        max_length=LANE_CODE_INPUT_MAX_LENGTH,
        description=(
            "Mã làn, vd. `IN-3`, `OUT-1`. Bỏ khoảng trắng đầu/cuối, không phân biệt "
            "hoa thường (`in-3` như `IN-3`). Rỗng hoặc không có làn này: 422 "
            "VALIDATION_ERROR ở `lane_code`, làn đang chọn giữ nguyên."
        ),
    )


class LaneOut(Schema):
    """Một làn cổng: mã, chiều, tên hiển thị."""

    code: str = Field(description="Mã làn, vd. `IN-3`.")
    direction: LaneDirection = Field(
        description="Chiều của làn: IN (làn vào), OUT (làn ra).",
    )
    label: str = Field(description='Tên hiển thị, vd. "Làn IN 3".')


class LaneListOut(Schema):
    """Mọi làn cổng GATE chọn được: IN-1…IN-4 rồi OUT-1…OUT-4 (IN trước OUT, mỗi chiều
    theo số)."""

    items: list[LaneOut]


# ---------------------------------------------------------------------------
# Ảnh gate (story 5.3 phần A): /api/gate/truck-visits/{code}/photos,
# /api/gate/photos/{photo_id}.
# ---------------------------------------------------------------------------

PhotoIdPath = PathEx[int, P(ge=1, le=MAX_ID)]


class GatePhotoOut(Schema):
    """Một ảnh gate của lượt xe. Không có đường dẫn file: nội dung chỉ tải qua
    GET /api/gate/photos/{id}/file (có kiểm quyền)."""

    id: int = Field(description="Id ảnh; dùng để tải file hoặc xóa ảnh nháp.")
    truck_visit_code: str = Field(description="Mã lượt xe `LX-` của ảnh.")
    source: PhotoSource = Field(
        description="CAMERA (chụp bằng camera), LIBRARY (chọn từ thư viện ảnh).",
    )
    captured_at: datetime = Field(
        description="Giờ máy chủ lúc nhận ảnh (UTC), không lấy từ điện thoại.",
    )
    confirmed: bool = Field(
        description=(
            "Đã xác nhận làm bằng chứng gate (gắn lúc xác nhận gate-in). Chưa xác "
            "nhận thì xóa được và tự xóa sau MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS giờ."
        ),
    )
    width: int = Field(description="Chiều rộng sau khi mã hóa lại (px).")
    height: int = Field(description="Chiều cao sau khi mã hóa lại (px).")
    size_bytes: int = Field(description="Dung lượng file JPEG đã lưu (byte).")


class GatePhotoListOut(Schema):
    """Ảnh của một lượt xe, cũ nhất trước."""

    items: list[GatePhotoOut]


class PhotoUploadFingerprint(Schema):
    """Không phải body của endpoint: phần của yêu cầu tải ảnh đi vào `request_hash` của
    Idempotency-Key (mã lượt, nguồn, sha256 của byte gốc)."""

    code: str
    source: PhotoSource
    sha256: str


# ---------------------------------------------------------------------------
# Gate-in (story 5.4 phần A: hạ hàng; story 5.7 phần A: lấy hàng):
# /api/gate/truck-visits/{code}/gate-in.
# ---------------------------------------------------------------------------

# Số ảnh tối đa trong một lần xác nhận (chặn body quá lớn; G3 chụp vài ảnh).
MAX_GATE_IN_PHOTOS = 20
PhotoId = Annotated[StrictInt, Field(ge=1, le=MAX_ID)]


class GateInConfirmIn(Schema):
    """Xác nhận gate-in. Làn lấy từ làn GATE đang chọn trong phiên (phải là làn IN).
    Biển số, tên tài xế, seal nhập chỉ lưu trên lượt xe, không vào nhật ký.

    - Xe hạ hàng (EXPORT_DROP, EMPTY_DROP): mọi trường; `container_number` bắt buộc.
    - Xe lấy hàng (IMPORT_PICKUP, EMPTY_PICKUP; xe vào rỗng): chỉ `plate_no`,
      `driver_name`, `photo_ids` có tác dụng; `container_number`, `seal_no`,
      `seal_override_reason` bị bỏ qua."""

    container_number: str | None = Field(
        None,
        max_length=32,
        description=(
            "Hạ hàng: số container đọc ở cổng (nhận khoảng trắng và chữ thường), bắt "
            "buộc; thiếu hay rỗng: 422 VALIDATION_ERROR ở `container_number`; khác số "
            "của giao dịch: 409 GATE_IN_MISMATCH, `fields.container_number`. Lấy hàng: "
            "bỏ qua."
        ),
    )
    seal_no: str | None = Field(
        None,
        max_length=64,
        description=(
            "Hạ hàng: seal đọc ở cổng, so sau khi bỏ khoảng trắng và viết hoa. Giao "
            "dịch không có seal thì để trống. Lệch: 409 GATE_IN_MISMATCH, "
            "`fields.seal_no`. Lấy hàng: bỏ qua."
        ),
    )
    plate_no: str = Field(
        max_length=64,
        description=(
            "Biển số xe: bỏ khoảng trắng thừa, viết hoa, 1-"
            f"{gate_in_rules.PLATE_NO_MAX_LENGTH} ký tự."
        ),
    )
    driver_name: str = Field(
        max_length=256,
        description=(
            "Tên tài xế: bỏ khoảng trắng thừa, 1-"
            f"{gate_in_rules.DRIVER_NAME_MAX_LENGTH} ký tự."
        ),
    )
    photo_ids: list[PhotoId] = Field(
        max_length=MAX_GATE_IN_PHOTOS,
        description=(
            "Id các ảnh đã tải lên của chính lượt này (ít nhất một). Rỗng hoặc có id "
            "của lượt khác: 422 PHOTO_REQUIRED. Ảnh được gắn chính thức (không còn "
            "xóa được)."
        ),
    )
    seal_override_reason: str | None = Field(
        None,
        description=(
            "Hạ hàng: lý do gỡ cảnh báo sai seal (chấp nhận seal xe mang); lấy hàng: "
            "bỏ qua. Chỉ có tác dụng khi chỉ seal lệch hồ sơ: MIS mở rồi gỡ cảnh "
            "báo SEAL_MISMATCH của lượt kèm lý do này, rồi gate-in tiếp. Seal khớp: bỏ qua. Số container lệch: vẫn 409 "
            "GATE_IN_MISMATCH. Rỗng: 422 REASON_REQUIRED; quá 500 ký tự: 422 "
            "VALIDATION_ERROR (cả hai ở `seal_override_reason`). Null: không gỡ."
        ),
    )


class GateInFingerprint(Schema):
    """Không phải body của endpoint: phần của yêu cầu xác nhận gate-in đi vào
    `request_hash` của Idempotency-Key (mã lượt và body)."""

    code: str
    body: GateInConfirmIn


class GateInStatusOut(Schema):
    """Trạng thái gate-in của lượt xe cho G2. Không có biển số, tên tài xế hay seal."""

    code: str = Field(description="Mã lượt xe `LX-`.")
    kind: TransactionKind = Field(
        description=(
            "Loại giao dịch của lượt: EXPORT_DROP, EMPTY_DROP (hạ hàng), "
            "IMPORT_PICKUP, EMPTY_PICKUP (lấy hàng)."
        ),
    )
    status: TruckVisitStatus = Field(description="Trạng thái lượt xe.")
    stage: GateInStage = Field(
        description=(
            "WAITING_OPTIMIZER (đang chờ bộ tối ưu), FALLBACK (đang dùng luật dự "
            "phòng), PLACED (hạ hàng: đã có ô, xe vào được; lấy hàng: đã có lệnh lấy "
            "ra, xe vào được), NO_FEASIBLE_SLOT (không còn ô: lệnh cổng đã hủy, lượt "
            "về APPROVED, xác nhận lại khi có chỗ), HELD (xe lấy hàng chờ ở làn: "
            "container chưa đủ điều kiện giao; lượt vẫn APPROVED, MIS tự cho vào cổng "
            "khi container đủ điều kiện)."
        ),
    )
    lane_in: str | None = Field(description="Mã làn vào lúc xác nhận; chưa có: null.")
    order_code: str | None = Field(
        description=(
            "Hạ hàng: mã lệnh cổng `L-` đang xin ô; lấy hàng: mã lệnh lấy ra. Không có "
            "lệnh (chưa xác nhận lại, đang HELD): null."
        ),
    )
    slot: SlotSchema | None = Field(
        description=(
            "Hạ hàng: ô đích của lệnh cổng (block, bay, row, tier); lấy hàng: ô "
            "container đang nằm. Chưa có, hoặc container đã nhấc khỏi bãi: null."
        ),
    )
    source: PlacementSource | None = Field(
        description=(
            "Nguồn ô của hạ hàng: MIP (bộ tối ưu), FALLBACK (luật dự phòng), MANUAL "
            "(gán tay); chưa có ô, hoặc lượt lấy hàng: null."
        ),
    )
    rtg_code: str | None = Field(
        description=(
            "Mã RTG của lệnh; chưa có (vd. lệnh lấy ra còn chờ chuỗi đảo chuyển): null."
        ),
    )
    gated_in_at: datetime | None = Field(
        description=(
            "Giờ CSDL lúc vào cổng (UTC; hạ hàng: lúc giữ được ô); chưa vào cổng: null."
        ),
    )


# ---------------------------------------------------------------------------
# Lỗi ở làn cổng và "Xe đang chờ" (story 5.5 phần A).
# ---------------------------------------------------------------------------

LaneAttemptIdPath = PathEx[int, P(ge=1, le=MAX_ID)]


class LaneHoldIn(Schema):
    """Body của "Cho xe chờ": số container và seal đọc ở cổng (như phần đối chiếu của
    xác nhận gate-in). Làn lấy từ làn GATE đang chọn trong phiên (phải là làn IN)."""

    container_number: str = Field(
        max_length=32,
        description="Số container đọc ở cổng (nhận khoảng trắng và chữ thường).",
    )
    seal_no: str | None = Field(
        None,
        max_length=64,
        description="Seal đọc ở cổng, so sau khi bỏ khoảng trắng và viết hoa.",
    )


class LaneHoldFingerprint(Schema):
    """Không phải body của endpoint: phần của yêu cầu "Cho xe chờ" đi vào
    `request_hash` của Idempotency-Key (mã lượt và body)."""

    code: str
    body: LaneHoldIn


class LaneHoldOut(Schema):
    """Kết quả "Cho xe chờ": lượt vẫn APPROVED, xe vào "Xe đang chờ" của làn."""

    outcome: gate_in_rules.HoldOutcome = Field(
        description="HELD_AT_LANE: xe chờ ở làn, lượt vẫn APPROVED.",
    )
    kind: LaneAttemptKind = Field(
        description=(
            "CONTAINER_MISMATCH (số container lệch, kể cả khi seal cũng lệch) hoặc "
            "SEAL_MISMATCH (chỉ seal lệch)."
        ),
    )
    lane_attempt_id: int = Field(description="Id lần thử ở làn đang mở.")
    alert_id: int = Field(description="Id cảnh báo đang mở trên container.")


class LaneAttemptOut(Schema):
    """Một lần thử ở làn (đang mở, hoặc đã đóng như phản hồi của "Bỏ khỏi danh sách").
    Không có biển số, tên tài xế hay seal xe mang."""

    id: int = Field(description="Id lần thử; dùng để bỏ khỏi danh sách.")
    kind: LaneAttemptKind = Field(
        description=(
            "Loại lần thử: SEAL_MISMATCH (sai seal), CONTAINER_MISMATCH (sai số "
            "container), NO_FEASIBLE_SLOT (không còn ô), HELD (xe lấy hàng chờ "
            "container đủ điều kiện giao). PICKUP_NOT_DONE có trong enum cho gate-out "
            "(story 5.8)."
        ),
    )
    lane: str = Field(description="Mã làn, vd. `IN-3`.")
    lane_label: str = Field(description='Tên làn, vd. "Làn IN 3".')
    status: LaneAttemptStatus = Field(
        description="OPEN (đang chờ), RESOLVED (đã vào cổng), DISMISSED (đã bỏ).",
    )
    created_at: datetime = Field(description="Thời điểm mở (UTC).")
    closed_at: datetime | None = Field(
        description="Thời điểm đóng (UTC); null khi còn OPEN.",
    )
    truck_visit_code: str = Field(description="Mã lượt xe `LX-`.")
    container_number: str = Field(description="Số container của giao dịch.")
    container_number_display: str = Field(
        description="Số container dạng hiển thị, vd. `TCXU 075954 3`.",
    )
    order_code: str | None = Field(
        description=(
            "Mã lệnh cổng `L-` của lượt khi lần thử đã RESOLVED (vd. lệnh lấy ra của "
            "xe HELD vừa vào cổng); còn lại null."
        ),
    )


class LaneAttemptListOut(Schema):
    """Danh sách "Xe đang chờ" của làn đang chọn trong ca hiện tại: lần thử còn mở và
    dòng HELD vừa RESOLVED (xe lấy hàng vừa vào cổng, trong 10 phút gần nhất), xếp
    chung theo thời điểm mở, cũ nhất trước."""

    items: list[LaneAttemptOut]
