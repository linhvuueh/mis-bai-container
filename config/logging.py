"""Formatter log JSON một dòng cho production (story 10.1; AD-22: log ra stdout).

Mỗi bản ghi thành một dòng JSON: `time` (UTC, ISO 8601), `level`, `logger`, `message`,
và `correlation_id` khi đang ở trong một lời gọi `@entrypoint` (AD-28), kèm `exc_info`
nếu có ngoại lệ. Tra log theo thao tác: `docker compose logs | grep <correlation_id>`.

Python thuần, không import Django: gunicorn (compose/production/django/gunicorn.conf.py)
dùng formatter này trước khi nạp Django.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC
from datetime import datetime

from mis.common.correlation import current_correlation_id


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, tz=UTC).isoformat(
                timespec="milliseconds",
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        correlation_id = current_correlation_id()
        if correlation_id is not None:
            entry["correlation_id"] = str(correlation_id)
        if record.exc_info:
            entry["exc_info"] = self.formatException(record.exc_info)
        if record.stack_info:
            entry["stack_info"] = self.formatStack(record.stack_info)
        # ensure_ascii=False: tiếng Việt đọc được trong `docker compose logs`;
        # json.dumps thoát ký tự xuống dòng nên mỗi bản ghi đúng một dòng.
        return json.dumps(entry, ensure_ascii=False, default=str)
