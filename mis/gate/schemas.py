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

from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import MAX_LIMIT
from mis.containers.rules.facts import CargoKind
from mis.gate.rules.transaction import DOCUMENT_MAX_LENGTH
from mis.gate.rules.transaction import TransactionKind
from mis.gate.rules.transaction import TransactionStatus

# Cận trên của `offset`: `offset + limit` phải vừa bigint của PostgreSQL (vượt thì 422,
# không 500), như các danh sách khác.
MAX_OFFSET = 2**63 - 1 - MAX_LIMIT
# Id trên đường dẫn và id chuyến trong body: số dương vừa bigint của PostgreSQL. Ngoài
# khoảng thì 422, không 500.
MAX_ID = 2**63 - 1
TransactionIdPath = PathEx[int, P(ge=1, le=MAX_ID)]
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


class TransactionOut(Schema):
    """Một giao dịch cổng. Trường không dùng cho loại giao dịch là null."""

    id: int = Field(description="Id giao dịch; dùng trên đường dẫn chi tiết.")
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
        description="Mã lượt xe `LX-` cấp khi duyệt (story 3.2); chưa có thì null.",
    )
    reject_reason: str | None = Field(description="Lý do từ chối; chưa có thì null.")
    created_at: datetime = Field(description="Thời điểm đăng ký (UTC).")


class TransactionPageOut(Schema):
    items: list[TransactionOut]
    count: int = Field(description="Tổng số giao dịch khớp lọc (mọi trang).")
