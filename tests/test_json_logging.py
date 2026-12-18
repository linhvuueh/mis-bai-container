"""Formatter log JSON một dòng của production (story 10.1, config/logging.py)."""

from __future__ import annotations

import json
import logging
import sys
import uuid

from config.logging import JsonFormatter
from mis.common.correlation import correlation_scope


def _record(message: str, *args, exc_info=None) -> logging.LogRecord:
    return logging.LogRecord(
        "mis.test",
        logging.WARNING,
        __file__,
        1,
        message,
        args,
        exc_info,
    )


def test_formats_one_json_line_without_correlation_id_outside_entrypoint():
    line = JsonFormatter().format(_record("Xe %s\nvào cổng", "51C"))

    assert "\n" not in line
    entry = json.loads(line)
    assert entry["level"] == "WARNING"
    assert entry["logger"] == "mis.test"
    assert entry["message"] == "Xe 51C\nvào cổng"
    assert entry["time"].endswith("+00:00")
    assert "correlation_id" not in entry


def test_includes_correlation_id_and_exception_on_one_line():
    correlation_id = uuid.uuid4()
    try:
        raise ValueError("hỏng")  # noqa: EM101, TRY301
    except ValueError:
        exc_info = sys.exc_info()
    with correlation_scope(correlation_id):
        line = JsonFormatter().format(_record("Lỗi", exc_info=exc_info))

    assert "\n" not in line
    entry = json.loads(line)
    assert entry["correlation_id"] == str(correlation_id)
    assert "ValueError: hỏng" in entry["exc_info"]
