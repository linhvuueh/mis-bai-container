"""Vẽ ảnh đầu xe có biển số, để test bộ đọc biển số thật mà không cần ảnh xe của ai."""

from __future__ import annotations

import io

from PIL import Image
from PIL import ImageDraw
from PIL import ImageFont

INK = (10, 10, 10)
DARK = (40, 48, 56)


def _plate(text: str, *, two_lines: bool) -> Image.Image:
    height = 150
    lines = text.split("-", 1) if two_lines else [text]
    width = int(height * (1.35 if two_lines else 4.2))
    font = ImageFont.load_default(size=height * (0.40 if two_lines else 0.72))
    image = Image.new("RGB", (width, height), (245, 245, 240))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((3, 3, width - 4, height - 4), 10, outline=INK, width=4)
    for index, line in enumerate(lines):
        middle = height * (index * 2 + 1) / (2 * len(lines))
        draw.text(
            (width / 2, middle),
            line,
            font=font,
            fill=INK,
            anchor="mm",
            stroke_width=2,
            stroke_fill=INK,
        )
    return image


def truck_jpeg(plate: str | None, *, two_lines: bool = False) -> bytes:
    """Ảnh JPEG 1280x960 một đầu kéo chụp thẳng; `plate` None là xe không thấy biển."""
    width, height = 1280, 960
    image = Image.new("RGB", (width, height), (188, 202, 214))
    draw = ImageDraw.Draw(image)

    def box(left: float, top: float, right: float, bottom: float) -> tuple[float, ...]:
        return (width * left, height * top, width * right, height * bottom)

    draw.rectangle(box(0, 0.72, 1, 1), fill=(120, 120, 120))
    draw.rectangle(box(0.2, 0.06, 0.8, 0.6), fill=(36, 84, 128))
    draw.rounded_rectangle(box(0.24, 0.16, 0.76, 0.8), 36, fill=(176, 42, 42))
    draw.rounded_rectangle(box(0.28, 0.21, 0.72, 0.44), 18, fill=DARK)
    draw.rounded_rectangle(box(0.24, 0.655, 0.76, 0.82), 14, fill=(58, 60, 64))
    for left in (0.265, 0.655):
        lamp = box(left, 0.675, left + 0.08, 0.735)
        draw.rounded_rectangle(lamp, 10, fill=(250, 244, 214))
        draw.rectangle(box(left, 0.82, left + 0.07, 0.9), fill=(20, 20, 22))
    if plate is not None:
        sign = _plate(plate, two_lines=two_lines)
        scale = width * (0.155 if two_lines else 0.24) / sign.width
        sign = sign.resize((int(sign.width * scale), int(sign.height * scale)))
        image.paste(
            sign,
            (int((width - sign.width) / 2), int(height * 0.735 - sign.height / 2)),
        )
    out = io.BytesIO()
    image.save(out, "JPEG", quality=88)
    return out.getvalue()
