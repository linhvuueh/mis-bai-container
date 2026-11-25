"""Tiến trình `worker-tasks` (AD-12, story 2.10 phần A): chạy BackgroundTask, ghi
heartbeat cho `/api/health`, dọn dữ liệu hết hạn. Vòng worker ở `mis/common/worker.py`.

- `--name`: tên worker trong heartbeat (mặc định `worker-tasks`, một mục của
  `MIS_EXPECTED_WORKERS`).
- `--once`: chạy tới khi hết việc rồi thoát (test, chạy tay).
- SIGTERM/SIGINT (`docker compose stop`, Ctrl+C): chạy xong task đang chạy rồi thoát 0.

Compose local chạy lệnh này trong dịch vụ `worker-tasks` (`compose/local/django/
start-worker-tasks`). Code được nạp một lần lúc khởi động: sửa handler thì
`docker compose restart worker-tasks`.
"""

from __future__ import annotations

import logging
import signal

from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from mis.common import worker

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        "Chạy worker-tasks: lấy và chạy việc nền (BackgroundTask), ghi heartbeat, dọn "
        "dữ liệu hết hạn. SIGTERM/SIGINT thì chạy xong task đang chạy rồi thoát."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--name",
            default=worker.DEFAULT_NAME,
            help=f"Tên worker trong heartbeat (mặc định {worker.DEFAULT_NAME}).",
        )
        parser.add_argument(
            "--once",
            action="store_true",
            help="Chạy tới khi hàng việc trống rồi thoát.",
        )

    def handle(self, *args, **options):
        name = options["name"].strip()
        if not name:
            msg = "--name không được rỗng."
            raise CommandError(msg)
        stop = worker.StopFlag()

        def request_stop(signum, frame) -> None:
            # Chỉ đặt cờ: task đang chạy chạy tiếp tới xong, vòng worker dừng sau đó.
            stop.set()

        previous = {
            signum: signal.signal(signum, request_stop)
            for signum in (signal.SIGTERM, signal.SIGINT)
        }
        try:
            processed = worker.run(name, once=options["once"], stop=stop)
        except ImproperlyConfigured as error:
            raise CommandError(str(error)) from error
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)
        reason = "nhận tín hiệu dừng" if stop.is_set() else "hết việc"
        self.stdout.write(f"{name} dừng ({reason}), đã chạy {processed} task.")
