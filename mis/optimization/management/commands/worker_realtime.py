"""Tiến trình `worker-realtime` (AD-12, AD-13; story 5.2 phần B): mỗi giây một vòng
đánh dấu job quá hạn, tính sẵn gợi ý dự phòng, áp dụng job đã xong, ghi heartbeat cho
`/api/health`. Vòng ở `mis/optimization/realtime.py`; không nhận BackgroundTask.

- `--name`: tên worker trong heartbeat (mặc định `worker-realtime`, một mục của
  `MIS_EXPECTED_WORKERS`).
- `--once`: chạy một vòng rồi thoát (test, chạy tay).
- SIGTERM/SIGINT (`docker compose stop`, Ctrl+C): chạy xong vòng đang chạy rồi thoát 0.

Compose local chạy lệnh này trong dịch vụ `worker-realtime` (`compose/local/django/
start-worker-realtime`). Code được nạp một lần lúc khởi động: sửa code áp dụng job thì
`docker compose restart worker-realtime`.
"""

from __future__ import annotations

import signal

from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError

from mis.common import worker
from mis.optimization import realtime


class Command(BaseCommand):
    help = (
        "Chạy worker-realtime: mỗi giây đánh dấu job tối ưu quá hạn, tính sẵn gợi ý "
        "dự phòng, áp dụng job đã xong, ghi heartbeat. SIGTERM/SIGINT thì chạy xong "
        "vòng đang chạy rồi thoát."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--name",
            default=realtime.DEFAULT_NAME,
            help=f"Tên worker trong heartbeat (mặc định {realtime.DEFAULT_NAME}).",
        )
        parser.add_argument(
            "--once",
            action="store_true",
            help="Chạy một vòng rồi thoát.",
        )

    def handle(self, *args, **options):
        name = options["name"].strip()
        if not name:
            msg = "--name không được rỗng."
            raise CommandError(msg)
        stop = worker.StopFlag()

        def request_stop(signum, frame) -> None:
            # Chỉ đặt cờ: vòng đang chạy chạy tiếp tới xong, rồi dừng.
            stop.set()

        previous = {
            signum: signal.signal(signum, request_stop)
            for signum in (signal.SIGTERM, signal.SIGINT)
        }
        try:
            totals = realtime.run(name, once=options["once"], stop=stop)
        except ImproperlyConfigured as error:
            raise CommandError(str(error)) from error
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)
        reason = "nhận tín hiệu dừng" if stop.is_set() else "chạy một vòng"
        self.stdout.write(
            f"{name} dừng ({reason}), đã chạy {totals.cycles} vòng, áp dụng "
            f"{totals.applied} job, bỏ hẳn {totals.abandoned} job.",
        )
