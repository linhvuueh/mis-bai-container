"""Luật ảnh gate (story 5.3 phần A): `gate/rules/photos.py`, Python thuần.

Ảnh thử dựng bằng Pillow: JPEG có EXIF (hãng máy, orientation, GPS) và ICC, PNG trong
suốt, GIF, file rác. Đầu ra của `reencode` luôn là JPEG không EXIF/GPS/ICC.
"""

from __future__ import annotations

import io
from datetime import UTC
from datetime import datetime
from uuid import UUID

import pytest
from PIL import ExifTags
from PIL import Image
from PIL import ImageCms
from PIL import ImageOps

from mis.audit.rules.entries import is_forbidden_key
from mis.gate.rules import photos as rules
from mis.gate.rules.photos import PhotoSource
from mis.gate.rules.transaction import TruckVisitStatus

MAX_EDGE = 1600
RED = (220, 20, 20)
BLUE = (20, 20, 220)


def exif_with_gps(orientation: int = 1) -> Image.Exif:
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "MayAnhThu"
    exif[ExifTags.Base.Orientation] = orientation
    gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
    gps[ExifTags.GPS.GPSLatitudeRef] = "N"
    gps[ExifTags.GPS.GPSLatitude] = (10.0, 45.0, 30.0)
    gps[ExifTags.GPS.GPSLongitudeRef] = "E"
    gps[ExifTags.GPS.GPSLongitude] = (106.0, 42.0, 15.0)
    return exif


def srgb_profile() -> bytes:
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def camera_jpeg(
    size: tuple[int, int] = (4000, 3000),
    *,
    orientation: int = 1,
) -> bytes:
    """JPEG như ảnh chụp từ điện thoại: EXIF có GPS và orientation, kèm ICC. Góc trên
    trái (một phần tư ảnh) màu xanh, còn lại màu đỏ."""
    image = Image.new("RGB", size, RED)
    width, height = size
    image.paste(BLUE, (0, 0, width // 4, height // 4))
    out = io.BytesIO()
    image.save(
        out,
        format="JPEG",
        exif=exif_with_gps(orientation),
        icc_profile=srgb_profile(),
    )
    return out.getvalue()


def opened(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def close_to(pixel: object, color: tuple[int, int, int]) -> bool:
    assert isinstance(pixel, tuple)
    return all(abs(a - b) <= 40 for a, b in zip(pixel, color, strict=True))  # noqa: PLR2004


def test_camera_jpeg_fixture_really_has_exif_gps_and_icc():
    image = opened(camera_jpeg((400, 300)))

    assert image.getexif()[ExifTags.Base.Make] == "MayAnhThu"
    assert image.getexif().get_ifd(ExifTags.IFD.GPSInfo)
    assert "icc_profile" in image.info


def test_reencode_strips_exif_gps_and_icc_and_shrinks_the_long_edge():
    encoded = rules.reencode(camera_jpeg(), MAX_EDGE)

    image = opened(encoded.data)
    assert image.format == "JPEG"
    assert image.mode == "RGB"
    assert (encoded.width, encoded.height) == image.size == (1600, 1200)
    assert len(image.getexif()) == 0
    assert not image.getexif().get_ifd(ExifTags.IFD.GPSInfo)
    assert "exif" not in image.info
    assert "icc_profile" not in image.info


def test_reencode_never_returns_the_original_bytes():
    original = camera_jpeg((800, 600))

    encoded = rules.reencode(original, MAX_EDGE)

    assert encoded.data != original
    assert b"MayAnhThu" not in encoded.data


def test_reencode_rotates_by_exif_orientation_before_shrinking():
    # Orientation 6: ảnh lưu nằm ngang, phải xoay 90° theo chiều kim đồng hồ để xem.
    encoded = rules.reencode(camera_jpeg((3200, 1600), orientation=6), MAX_EDGE)

    image = opened(encoded.data)
    assert image.size == (800, 1600)
    # Góc trên trái (xanh) của ảnh lưu thành góc trên phải sau khi xoay.
    assert close_to(image.getpixel((790, 10)), BLUE)
    assert close_to(image.getpixel((10, 10)), RED)


def test_reencode_keeps_small_images_at_their_size():
    encoded = rules.reencode(camera_jpeg((640, 480)), MAX_EDGE)

    assert (encoded.width, encoded.height) == (640, 480)


def test_reencode_turns_a_transparent_png_into_rgb_jpeg():
    image = Image.new("RGBA", (300, 200), (0, 128, 0, 100))
    out = io.BytesIO()
    image.save(out, format="PNG")

    encoded = rules.reencode(out.getvalue(), MAX_EDGE)

    result = opened(encoded.data)
    assert result.format == "JPEG"
    assert result.mode == "RGB"
    assert result.size == (300, 200)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"day khong phai anh" * 100,
        b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n",
        camera_jpeg((400, 300))[:600],
    ],
    ids=["rong", "rac", "pdf", "jpeg-cut-ngang"],
)
def test_reencode_refuses_what_is_not_a_readable_image(data: bytes):
    with pytest.raises(rules.InvalidImage):
        rules.reencode(data, MAX_EDGE)


def test_reencode_refuses_formats_outside_the_allowed_list():
    out = io.BytesIO()
    Image.new("RGB", (50, 50), RED).save(out, format="GIF")

    with pytest.raises(rules.InvalidImage):
        rules.reencode(out.getvalue(), MAX_EDGE)


def test_reencode_refuses_a_decompression_bomb(monkeypatch):
    # Pillow ném DecompressionBombError khi số điểm ảnh vượt gấp đôi MAX_IMAGE_PIXELS.
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)

    with pytest.raises(rules.InvalidImage):
        rules.reencode(camera_jpeg((100, 100)), MAX_EDGE)


def test_reencode_refuses_pixels_between_one_and_two_times_the_limit(monkeypatch):
    # Từ 1 tới 2 lần MAX_IMAGE_PIXELS Pillow chỉ cảnh báo rồi vẫn giải mã: luật tự chặn.
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    data = camera_jpeg((40, 40))  # 1.600 điểm ảnh: trên 1.000, dưới 2.000

    with pytest.raises(rules.InvalidImage):
        rules.reencode(data, MAX_EDGE)


def test_reencode_accepts_pixels_at_the_limit(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1600)

    encoded = rules.reencode(camera_jpeg((40, 40)), MAX_EDGE)

    assert (encoded.width, encoded.height) == (40, 40)


def test_any_error_while_decoding_is_invalid_image(monkeypatch):
    def broken(*args, **kwargs):
        msg = "EXIF hỏng"
        raise TypeError(msg)

    monkeypatch.setattr(ImageOps, "exif_transpose", broken)

    with pytest.raises(rules.InvalidImage):
        rules.reencode(camera_jpeg((40, 40)), MAX_EDGE)


def test_reencode_needs_a_positive_max_edge():
    with pytest.raises(ValueError, match="max_edge"):
        rules.reencode(camera_jpeg((10, 10)), 0)


def test_only_approved_and_gated_in_visits_accept_photos():
    assert {status for status in TruckVisitStatus if rules.accepts_photos(status)} == {
        TruckVisitStatus.APPROVED,
        TruckVisitStatus.GATED_IN,
    }


def test_too_large_compares_with_the_limit():
    assert rules.is_too_large(11, 10)
    assert not rules.is_too_large(10, 10)
    assert not rules.is_too_large(None, 10)
    assert rules.too_large_message(10 * 1024 * 1024) == (
        "Ảnh vượt 10 MB. Chụp lại với độ phân giải thấp hơn."
    )


def test_storage_name_has_year_month_and_a_uuid_only():
    token = UUID("12345678-1234-4234-8234-123456789abc")

    name = rules.storage_name(datetime(2026, 3, 9, 1, 2, tzinfo=UTC), token)

    assert name == "gate-photos/2026/03/12345678-1234-4234-8234-123456789abc.jpg"
    assert len(name) <= rules.STORAGE_NAME_MAX_LENGTH


def test_photo_audit_has_only_identifier_keys():
    state = rules.photo_audit(
        rules.PhotoRef(photo_id=7, truck_visit="LX-000001", source=PhotoSource.CAMERA),
    )

    assert state == {"photo_id": 7, "truck_visit": "LX-000001", "source": "CAMERA"}
    assert not any(is_forbidden_key(key) for key in state)
