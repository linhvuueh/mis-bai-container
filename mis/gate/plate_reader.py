"""Đọc biển số xe trên ảnh gate bằng hai mô hình ONNX chạy tại chỗ (không gọi mạng).

1. Tìm biển: mô hình YOLOv9-t ở hai cỡ ảnh, 384 bắt biển gần, 640 bắt biển xa. Gộp kết
   quả của cả hai: một cỡ bỏ sót thì cỡ kia bù.
2. Đọc chữ trên từng biển: mô hình CCT-S, biển một dòng và hai dòng.

File mô hình, nguồn và giấy phép: `plate_models/README.md`. Bộ đọc không so gì với lượt
xe (`mis/gate/rules/plates.py` so) và không ghi chữ đọc được ra log.

`onnxruntime` và mô hình chỉ nạp ở lần đọc đầu tiên của tiến trình (khoảng nửa giây):
worker, lệnh quản trị và test không phải trả giá này.
"""

from __future__ import annotations

import hashlib
import io
import logging
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from PIL import Image

from mis.gate.rules.plates import PlateRead
from mis.gate.rules.plates import plate_key

if TYPE_CHECKING:
    import numpy as np

logger = logging.getLogger(__name__)

MODEL_DIR = Path(__file__).resolve().parent / "plate_models"
DETECTORS = {
    384: "yolo-v9-t-384-license-plates-end2end.onnx",
    640: "yolo-v9-t-640-license-plates-end2end.onnx",
}
READER = "cct_s_v2_global.onnx"
# Điểm thấp nhất để coi là biển số, và số biển đọc tối đa mỗi cỡ ảnh: ảnh cổng có đầu
# kéo, rơ moóc, vài xe phía sau.
MIN_SCORE = 0.25
MAX_PLATES = 4
MIN_PLATE_EDGE = 8
PAD_COLOR = (114, 114, 114)
# Đầu vào, đầu ra của mô hình đọc chữ: ảnh 128x64, 10 ô ký tự.
READER_SIZE = (128, 64)
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_"
BLANK = "_"
READER_SLOTS = 10
THREADS = 2

type Box = tuple[int, int, int, int]


class PlateReaderUnavailable(Exception):  # noqa: N818 (trạng thái, không phải lỗi ảnh)
    """Không chạy được bộ đọc: thiếu thư viện, thiếu mô hình, hoặc lỗi lúc chạy."""


@dataclass(frozen=True, slots=True)
class _Models:
    detectors: dict[int, Any]
    reader: Any


_loading = threading.Lock()


@lru_cache(maxsize=1)
def _load_models() -> _Models:
    import onnxruntime as ort  # noqa: PLC0415 (nặng, chỉ nạp khi cần)

    options = ort.SessionOptions()
    options.intra_op_num_threads = THREADS

    def session(name: str) -> Any:
        return ort.InferenceSession(
            str(MODEL_DIR / name),
            options,
            providers=["CPUExecutionProvider"],
        )

    return _Models(
        detectors={size: session(name) for size, name in DETECTORS.items()},
        reader=session(READER),
    )


def _models() -> _Models:
    # Hai luồng cùng đọc lần đầu thì chỉ nạp một bản.
    with _loading:
        return _load_models()


def _run(session: Any, data: np.ndarray) -> np.ndarray:
    return session.run(None, {session.get_inputs()[0].name: data})[0]


def _find_plates(session: Any, image: Image.Image, size: int) -> list[Box]:
    """Khung các biển số trong ảnh, chắc nhất trước. Ảnh thu về `size`x`size` giữ tỉ lệ,
    phần thừa tô xám, như lúc mô hình được huấn luyện."""
    import numpy as np  # noqa: PLC0415

    width, height = image.size
    scale = min(size / width, size / height)
    inner = (max(round(width * scale), 1), max(round(height * scale), 1))
    left, top = (size - inner[0]) // 2, (size - inner[1]) // 2
    canvas = Image.new("RGB", (size, size), PAD_COLOR)
    canvas.paste(image.resize(inner, Image.Resampling.BILINEAR), (left, top))
    pixels = np.asarray(canvas, np.float32).transpose(2, 0, 1)[None] / 255
    boxes: list[Box] = []
    # Mỗi dòng: ảnh thứ mấy, x1, y1, x2, y2, loại, điểm.
    rows = sorted(_run(session, pixels), key=lambda row: -float(row[6]))
    for row in rows[:MAX_PLATES]:
        if float(row[6]) < MIN_SCORE:
            break
        x1, x2 = ((float(value) - left) / scale for value in (row[1], row[3]))
        y1, y2 = ((float(value) - top) / scale for value in (row[2], row[4]))
        box = (
            max(int(x1), 0),
            max(int(y1), 0),
            min(int(x2), width),
            min(int(y2), height),
        )
        if box[2] - box[0] >= MIN_PLATE_EDGE and box[3] - box[1] >= MIN_PLATE_EDGE:
            boxes.append(box)
    return boxes


def _slot_letter(slot: np.ndarray) -> tuple[str, float]:
    """Ký tự của một ô và độ chắc. Ký tự dễ lẫn (0 và O…) khi so được coi là một nên độ
    chắc cộng lại: phân vân giữa 0 và O không phải là đọc không rõ."""
    letter = ALPHABET[int(slot.argmax())]
    key = plate_key(letter)
    sure = sum(
        float(score)
        for other, score in zip(ALPHABET, slot, strict=True)
        if plate_key(other) == key
    )
    return letter, sure


def _read_text(session: Any, plate: Image.Image) -> PlateRead | None:
    import numpy as np  # noqa: PLC0415

    resized = plate.resize(READER_SIZE, Image.Resampling.BILINEAR)
    pixels = np.asarray(resized, np.uint8)[None]
    slots = _run(session, pixels).reshape(READER_SLOTS, len(ALPHABET))
    letters = [found for slot in slots if (found := _slot_letter(slot))[0] != BLANK]
    if not letters:
        return None
    return PlateRead(
        text="".join(letter for letter, _ in letters),
        scores=tuple(score for _, score in letters),
    )


def _read(data: bytes) -> tuple[PlateRead, ...]:
    models = _models()
    with Image.open(io.BytesIO(data)) as source:
        image = source.convert("RGB")
    boxes = [
        box
        for size, session in models.detectors.items()
        for box in _find_plates(session, image, size)
    ]
    best: dict[str, PlateRead] = {}
    for box in dict.fromkeys(boxes):
        read = _read_text(models.reader, image.crop(box))
        if read is None:
            continue
        known = best.get(read.text)
        if known is None or min(known.scores) < min(read.scores):
            best[read.text] = read
    return tuple(best.values())


# Kết quả của vài chục ảnh gần nhất, trong bộ nhớ tiến trình: bước Ảnh vừa đọc xong thì
# lần xác nhận ngay sau không chạy lại mô hình. Khóa là sha256 của file.
_recent: dict[str, tuple[PlateRead, ...]] = {}
_recent_lock = threading.Lock()
RECENT_LIMIT = 64


def read_plates(data: bytes) -> tuple[PlateRead, ...]:
    """Mọi biển số đọc được trên một ảnh đã lưu (JPEG do MIS mã hóa lại). Không chạy
    được: `PlateReaderUnavailable`, và một dòng log không có nội dung ảnh."""
    key = hashlib.sha256(data).hexdigest()
    known = _recent.get(key)
    if known is not None:
        return known
    try:
        reads = _read(data)
    except Exception as error:
        logger.exception("Bộ đọc biển số không chạy được.")
        raise PlateReaderUnavailable from error
    with _recent_lock:
        while len(_recent) >= RECENT_LIMIT:
            _recent.pop(next(iter(_recent)))
        _recent[key] = reads
    return reads
