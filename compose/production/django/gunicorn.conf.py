# ruff: noqa: INP001
"""Cấu hình gunicorn của stack production (story 10.1).

Số tiến trình, luồng, timeout truyền bằng tham số trong /start (WEB_CONCURRENCY,
GUNICORN_THREADS, GUNICORN_TIMEOUT). File này chỉ lo log: log của gunicorn ra stdout
dạng JSON một dòng như log của Django (config/logging.py), và không ghi access log
(access log chứa IP và query, có thể có biển số).
"""

accesslog = None

logconfig_dict = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "json": {"()": "config.logging.JsonFormatter"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "json",
            "stream": "ext://sys.stdout",
        },
        "error_console": {
            "class": "logging.StreamHandler",
            "formatter": "json",
            "stream": "ext://sys.stdout",
        },
    },
    "loggers": {
        "gunicorn.error": {
            "level": "INFO",
            "handlers": ["error_console"],
            "propagate": False,
            "qualname": "gunicorn.error",
        },
        # Không có handler: access log tắt (accesslog = None) và không ra đâu cả.
        "gunicorn.access": {
            "level": "INFO",
            "handlers": [],
            "propagate": False,
            "qualname": "gunicorn.access",
        },
    },
}
