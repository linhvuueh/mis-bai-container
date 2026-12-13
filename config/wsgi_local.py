"""WSGI của máy chủ dev local (`runserver_plus`, compose/local/django/start).

`config.settings.local` trỏ WSGI_APPLICATION vào đây. Production (gunicorn) vẫn dùng
`config.wsgi`.

Vì sao cần: Django chỉ đóng kết nối CSDL của một request khi máy chủ gọi `close()` của
response (tín hiệu `request_finished`). `runserver_plus` bọc app trong debugger của
Werkzeug (`DebuggedApplication`), và debugger đó không gọi `close()` trong hai trường
hợp:
- trình duyệt bỏ request khi phản hồi đang gửi (vd. chuyển trang lúc GET /api/me còn
  dở; Werkzeug gặp BrokenPipe rồi đóng generator của debugger, mà generator đó chỉ gọi
  `close()` khi chạy hết hoặc gặp `Exception`, không gặp `GeneratorExit`);
- view ném lỗi (runserver_plus để lỗi đi thẳng tới debugger, không thành response 500).
Mỗi lần như vậy một kết nối PostgreSQL bị bỏ lại và mở mãi. Một lượt e2e/shell.spec.ts
bỏ lại khoảng 70 kết nối; tới `max_connections` (100) thì mọi request lỗi 500 "too many
clients already", và C2 tưởng chưa đăng nhập. `runserver` của Django tự đóng kết nối sau
mỗi request nên không bị.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.wsgi import get_wsgi_application
from django.db import connections

if TYPE_CHECKING:
    from collections.abc import Iterable
    from collections.abc import Iterator
    from wsgiref.types import StartResponse
    from wsgiref.types import WSGIApplication
    from wsgiref.types import WSGIEnvironment


def close_db_after_request(app: WSGIApplication) -> WSGIApplication:
    """Bọc app WSGI: response luôn được `close()`, kể cả khi bị bỏ dở, và kết nối CSDL
    của thread luôn đóng khi request kết thúc, kể cả khi app ném lỗi."""

    def wrapped(
        environ: WSGIEnvironment,
        start_response: StartResponse,
    ) -> Iterator[bytes]:
        response: Iterable[bytes] | None = None
        try:
            response = app(environ, start_response)
            # Debugger đóng generator này khi client bỏ request: `finally` vẫn chạy.
            yield from response
        finally:
            try:
                close = getattr(response, "close", None)
                if close is not None:
                    close()
            finally:
                connections.close_all()

    return wrapped


application = close_db_after_request(get_wsgi_application())
