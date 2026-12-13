"""Máy chủ dev local không bỏ lại kết nối CSDL (config/wsgi_local.py).

`runserver_plus` bọc app trong `DebuggedApplication` của Werkzeug. Khi trình duyệt bỏ
request lúc phản hồi đang gửi, Werkzeug đóng generator của debugger mà không gọi
`close()` của response Django, nên `request_finished` không chạy và kết nối PostgreSQL
của request mở mãi. Các test dưới đây dựng lại đúng đường đó (debugger của Werkzeug, bỏ
dở sau byte đầu) bằng app thật của Django và bằng app giả.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from django.core.signals import request_finished
from django.db import connections
from werkzeug.debug import DebuggedApplication
from werkzeug.test import EnvironBuilder

from config import wsgi_local

ROOT = Path(__file__).resolve().parent.parent
LOCAL_SETTINGS = ROOT / "config" / "settings" / "local.py"


def _start_response(status, headers, exc_info=None):
    return lambda data: None


@pytest.fixture
def closed_all(monkeypatch) -> list[bool]:
    """Ghi lại các lần đóng mọi kết nối CSDL, không đóng thật kết nối của test."""
    calls: list[bool] = []
    monkeypatch.setattr(connections, "close_all", lambda: calls.append(True))
    return calls


def test_local_settings_use_wrapped_application():
    text = LOCAL_SETTINGS.read_text(encoding="utf-8")

    assert 'WSGI_APPLICATION = "config.wsgi_local.application"' in text


def test_dropped_request_still_finishes_django_request(closed_all):
    """Client bỏ request sau byte đầu: Django vẫn nhận `request_finished` (đóng kết nối
    CSDL của request), và mọi kết nối của thread được đóng."""
    finished: list[object] = []

    def on_finished(sender, **kwargs):
        finished.append(sender)

    request_finished.connect(on_finished, dispatch_uid="test_wsgi_local")
    try:
        app = DebuggedApplication(wsgi_local.application, evalex=False)
        body = app(EnvironBuilder(path="/api/meta").get_environ(), _start_response)
        assert next(iter(body))
        # Như Werkzeug khi ghi phản hồi gặp BrokenPipe: đóng app giữa chừng.
        body.close()  # type: ignore[attr-defined]
    finally:
        request_finished.disconnect(dispatch_uid="test_wsgi_local")

    assert finished
    assert closed_all == [True]


class _Response:
    def __init__(self) -> None:
        self.closed = 0

    def __iter__(self):
        return iter([b"a", b"b"])

    def close(self) -> None:
        self.closed += 1


def test_response_closed_once_when_read_to_end(closed_all):
    response = _Response()
    wrapped = wsgi_local.close_db_after_request(lambda environ, start: response)
    app = DebuggedApplication(wrapped, evalex=False)

    body = app(EnvironBuilder(path="/").get_environ(), _start_response)
    assert list(body) == [b"a", b"b"]
    body.close()  # type: ignore[attr-defined]

    assert response.closed == 1
    assert closed_all == [True]


def test_app_error_still_closes_connections(closed_all):
    """View ném lỗi (runserver_plus để lỗi đi tới debugger): kết nối vẫn được đóng, lỗi
    vẫn tới debugger."""

    def failing(environ, start_response):
        msg = "lỗi thử"
        raise RuntimeError(msg)

    wrapped = wsgi_local.close_db_after_request(failing)

    with pytest.raises(RuntimeError, match="lỗi thử"):
        list(wrapped(EnvironBuilder(path="/").get_environ(), _start_response))
    assert closed_all == [True]
