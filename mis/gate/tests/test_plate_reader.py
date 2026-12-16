"""Bộ đọc biển số (`mis/gate/plate_reader.py`) chạy mô hình thật trên ảnh vẽ, và cách cư
xử khi không chạy được."""

from __future__ import annotations

import hashlib
import logging
import re

import pytest

from mis.gate import plate_reader
from mis.gate.plate_reader import MODEL_DIR
from mis.gate.plate_reader import PlateReaderUnavailable
from mis.gate.rules.plates import PlateCheckStatus
from mis.gate.rules.plates import compare
from mis.gate.tests.test_photo_rules import camera_jpeg
from mis.gate.tests.truck_pictures import truck_jpeg

PLATE = "51C-123.45"


@pytest.fixture(autouse=True)
def _empty_cache(monkeypatch):
    monkeypatch.setattr(plate_reader, "_recent", {})


@pytest.mark.parametrize("two_lines", [False, True])
@pytest.mark.parametrize("plate", [PLATE, "50H-678.90"])
def test_reads_the_plate_of_a_truck(plate, two_lines):
    reads = plate_reader.read_plates(truck_jpeg(plate, two_lines=two_lines))

    assert compare(plate, reads).status is PlateCheckStatus.MATCH
    assert compare("29A-999.99", reads).seen == (plate,)


@pytest.mark.parametrize("picture", [truck_jpeg(None), camera_jpeg((800, 600))])
def test_a_picture_without_a_plate_is_not_found(picture):
    reads = plate_reader.read_plates(picture)

    assert compare(PLATE, reads).status is PlateCheckStatus.NOT_FOUND


def test_the_same_picture_is_read_once(monkeypatch):
    picture = truck_jpeg(PLATE)
    first = plate_reader.read_plates(picture)
    monkeypatch.setattr(plate_reader, "_read", pytest.fail)

    assert plate_reader.read_plates(picture) == first


def test_the_cache_stays_small(monkeypatch):
    monkeypatch.setattr(plate_reader, "_read", lambda data: ())

    for index in range(plate_reader.RECENT_LIMIT + 5):
        plate_reader.read_plates(str(index).encode())

    assert len(plate_reader._recent) == plate_reader.RECENT_LIMIT  # noqa: SLF001


def test_a_broken_reader_is_unavailable_and_not_remembered(monkeypatch, caplog):
    def broken():
        message = "thiếu mô hình"
        raise RuntimeError(message)

    picture = truck_jpeg(PLATE)
    with monkeypatch.context() as patch, caplog.at_level(logging.ERROR):
        patch.setattr(plate_reader, "_models", broken)
        with pytest.raises(PlateReaderUnavailable):
            plate_reader.read_plates(picture)

    assert "Bộ đọc biển số không chạy được." in caplog.text
    assert plate_reader.read_plates(picture)


def test_model_files_are_the_ones_in_the_readme():
    """Đổi file mô hình thì phải ghi lại nguồn, giấy phép và mã kiểm."""
    readme = (MODEL_DIR / "README.md").read_text(encoding="utf-8")
    names = {*plate_reader.DETECTORS.values(), plate_reader.READER}

    assert {path.name for path in MODEL_DIR.glob("*.onnx")} == names
    for name in names:
        digest = hashlib.sha256((MODEL_DIR / name).read_bytes()).hexdigest()
        assert re.search(digest, readme), name
