"""Luật ảnh gate (FR-07, NFR-17; story 5.3 phần A).

- `PhotoSource`: ảnh chụp bằng camera hay chọn từ thư viện của điện thoại.
- `OPEN_FOR_PHOTOS`: lượt xe nhận ảnh khi đã duyệt (gate-in, story 5.4) hoặc đã gate-in
  (gate-out, story 5.8). Lượt đang chờ gợi ý (`GATE_IN_PENDING`) hay đã ra cổng thì 409
  `TRUCK_VISIT_NOT_OPEN`.
- `reencode`: giải mã bằng Pillow, xoay theo EXIF orientation, chuyển RGB, thu cạnh dài
  về tối đa `max_edge`, lưu lại JPEG mới không kèm EXIF/GPS/ICC. Byte người dùng gửi
  không bao giờ được lưu nguyên. Không giải mã được, hoặc số điểm ảnh (rộng x cao, đọc
  từ phần đầu file trước khi giải mã) vượt `Image.MAX_IMAGE_PIXELS` của Pillow ("bom
  giải nén": Pillow tự ném lỗi chỉ khi vượt gấp đôi, từ 1 tới 2 lần thì chỉ cảnh báo
  rồi vẫn giải mã): `InvalidImage`.
- `is_too_large`: dung lượng file gửi lên so với `MIS_GATE_PHOTO_MAX_BYTES`.
- `storage_name`: tên file trong kho riêng, `gate-photos/<yyyy>/<mm>/<uuid4>.jpg`.
- Nhật ký: `photo_audit` chỉ có khóa định danh (`photo_id`, `truck_visit`, `source`),
  không có biển số, tên tài xế hay đường dẫn file.

Python thuần: không import django, không đọc giờ hệ thống (giờ và token truyền vào).
Pillow không phải gói Django.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any
from typing import NamedTuple

from PIL import Image
from PIL import ImageOps

from mis.gate.rules.transaction import TruckVisitStatus

if TYPE_CHECKING:
    from datetime import datetime
    from uuid import UUID


class PhotoSource(StrEnum):
    """Nguồn của ảnh: camera của điện thoại hay thư viện ảnh."""

    CAMERA = "CAMERA"
    LIBRARY = "LIBRARY"


OPEN_FOR_PHOTOS = frozenset({TruckVisitStatus.APPROVED, TruckVisitStatus.GATED_IN})

# Định dạng Pillow được phép giải mã. Giới hạn để Pillow không thử các plugin rủi ro
# (vd. EPS gọi Ghostscript) với file lạ.
ALLOWED_FORMATS = ("JPEG", "PNG", "WEBP")
# Chất lượng JPEG khi lưu lại.
JPEG_QUALITY = 85
STORAGE_PREFIX = "gate-photos"
STORAGE_NAME_MAX_LENGTH = 255

INVALID_IMAGE_MESSAGE = "File không phải ảnh đọc được. Chụp lại hoặc chọn ảnh khác."
NOT_OPEN_MESSAGE = (
    "Lượt xe này không nhận ảnh ở trạng thái hiện tại (đang chờ gợi ý vị trí hoặc đã "
    "ra cổng)."
)
CONFIRMED_MESSAGE = "Ảnh đã được xác nhận làm bằng chứng gate, không xóa được."


class InvalidImage(Exception):  # noqa: N818 (tên theo spec: ảnh không hợp lệ)
    """File không giải mã được thành ảnh (sai định dạng, hỏng, bom giải nén)."""


class Encoded(NamedTuple):
    """Ảnh đã mã hóa lại: byte JPEG và kích thước sau khi xoay, thu nhỏ."""

    data: bytes
    width: int
    height: int


def too_large_message(max_bytes: int) -> str:
    megabytes = max_bytes / (1024 * 1024)
    return f"Ảnh vượt {megabytes:g} MB. Chụp lại với độ phân giải thấp hơn."


def is_too_large(size: int | None, max_bytes: int) -> bool:
    """Dung lượng gửi lên vượt giới hạn. `size` None (không biết) thì chưa kết luận."""
    return size is not None and size > max_bytes


def accepts_photos(status: TruckVisitStatus) -> bool:
    return TruckVisitStatus(status) in OPEN_FOR_PHOTOS


def too_many_pixels(size: tuple[int, int], max_pixels: int | None) -> bool:
    """Rộng x cao vượt `max_pixels` (`Image.MAX_IMAGE_PIXELS`; None là không giới
    hạn)."""
    width, height = size
    return max_pixels is not None and width * height > max_pixels


def _refuse_too_many_pixels(size: tuple[int, int]) -> None:
    if too_many_pixels(size, Image.MAX_IMAGE_PIXELS):
        raise InvalidImage(INVALID_IMAGE_MESSAGE)


def reencode(data: bytes, max_edge: int) -> Encoded:
    """Giải mã `data`, xoay theo EXIF orientation, chuyển RGB, thu cạnh dài về tối đa
    `max_edge` (không phóng to ảnh nhỏ), rồi lưu JPEG mới.

    Ảnh đầu ra dựng từ điểm ảnh (không mang `info` của ảnh gốc), lưu với `exif=b""`
    và không `icc_profile`: không còn EXIF, GPS hay ICC.

    `InvalidImage` khi:
    - số điểm ảnh khai trong phần đầu file vượt `Image.MAX_IMAGE_PIXELS` (kiểm ngay
      sau khi mở, trước khi giải mã, nên ảnh lớn không chiếm bộ nhớ);
    - giải mã, xoay hay chuyển màu ném bất kỳ lỗi nào: plugin của Pillow và
      `ImageOps.exif_transpose` ném nhiều loại lỗi với file hỏng (OSError,
      SyntaxError, TypeError, KeyError, ZeroDivisionError...), nên mọi `Exception` ở
      bước này đều là ảnh không hợp lệ (400), không phải lỗi máy chủ.
    """
    if max_edge < 1:
        msg = f"max_edge phải >= 1, nhận {max_edge}."
        raise ValueError(msg)
    try:
        with Image.open(io.BytesIO(data), formats=ALLOWED_FORMATS) as source:
            _refuse_too_many_pixels(source.size)
            source.load()
            rotated = ImageOps.exif_transpose(source)
            rgb = rotated.convert("RGB")
            rgb.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            clean = Image.frombytes("RGB", rgb.size, rgb.tobytes())
    except InvalidImage:
        raise
    except Exception as error:
        raise InvalidImage(INVALID_IMAGE_MESSAGE) from error
    out = io.BytesIO()
    clean.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True, exif=b"")
    return Encoded(data=out.getvalue(), width=clean.width, height=clean.height)


def storage_name(now: datetime, token: UUID) -> str:
    """Tên file trong kho riêng: `gate-photos/<yyyy>/<mm>/<uuid4>.jpg` (năm, tháng của
    `now`). Không chứa dữ liệu nào của lượt xe."""
    return f"{STORAGE_PREFIX}/{now.year:04d}/{now.month:02d}/{token}.jpg"


@dataclass(frozen=True, slots=True)
class PhotoRef:
    """Những gì nhật ký được biết về một ảnh."""

    photo_id: int
    truck_visit: str
    source: PhotoSource


def photo_audit(photo: PhotoRef) -> dict[str, Any]:
    """`after` (tải lên, xem đầy đủ) hoặc `before` (xóa) của nhật ký ảnh: chỉ id ảnh,
    mã lượt `LX-` và nguồn."""
    return {
        "photo_id": photo.photo_id,
        "truck_visit": photo.truck_visit,
        "source": PhotoSource(photo.source).value,
    }
