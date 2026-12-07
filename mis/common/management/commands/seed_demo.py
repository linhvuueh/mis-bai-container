"""Sinh dữ liệu mẫu để demo (FR-23; story 1.9), tùy chọn kèm lịch sử giả lập (story 8.7
phần B). Chỉ chạy tay, không chạy khi container khởi động.

- Chỉ chạy khi DEBUG=True (môi trường local): tài khoản demo dùng chung một mật khẩu và
  không phải đổi mật khẩu. Môi trường khác phải thêm cờ `--allow-non-local`.
- Chỉ chạy khi CSDL rỗng: chưa có tài khoản nào ngoài tài khoản gốc và chưa có doanh
  nghiệp nào (nhật ký kiểm toán không được xét). Có dữ liệu thì in đã có gì, trả mã khác
  0 và không ghi gì.
- Các phần dữ liệu lấy từ `MIS_SEED_PARTS` (config/settings/base.py), theo thứ tự đó.
  Mọi phần ghi qua services với tác nhân SYSTEM trong một `@entrypoint`
  (`common.services.seed_demo`): lỗi giữa chừng thì không còn gì.
- Mật khẩu chung của các tài khoản demo lấy từ MIS_DEMO_PASSWORD; thiếu hoặc ngắn hơn
  PASSWORD_MIN_LENGTH thì báo lỗi và không ghi gì. Tài khoản demo không mang cờ phải
  đổi mật khẩu.

`--history [N]` (N ngày, mặc định 28, từ 1 đến 90) và `--history-scale S` (số thực > 0,
tối đa 5, mặc định 1.0, nhân số xe mỗi ngày và số container dỡ mỗi chuyến tàu): nạp
lịch sử vận hành giả lập
(`mis/common/history.py`). Lưu ý:
- chỉ dùng trên CSDL mới: ngoài các điều kiện trên, CSDL chưa có lần nạp nào
  (`SimulationRun`); điều kiện nào sai thì không ghi gì;
- phải dừng `worker-realtime` và `worker-tasks` khi chạy (lệnh tự chạy vòng
  `worker-realtime` trong tiến trình, theo đồng hồ mô phỏng);
- lệnh chạy dữ liệu mẫu tại 00:00 giờ Việt Nam của ngày (hôm nay - N), rồi dời đồng hồ
  mô phỏng từng bước tới trước giờ thật ít nhất 1 giờ, chạy luồng thật qua services
  (ca trực, xe vào/ra cổng, lệnh hạ bãi, lấy hàng kèm đảo chuyển, tàu dỡ/xếp, RTG xác
  nhận). Mọi OperationEvent và AuditEntry có `simulated = true`; cuối cùng ghi một
  `SimulationRun` và in tóm tắt;
- không thể làm cả lệnh trong một transaction: lỗi giữa chừng (cả Ctrl+C) thì lệnh
  dừng, báo luồng và giờ mô phỏng lúc dừng; CSDL đã có một phần lịch sử giả lập: tạo
  lại CSDL (và xóa kho file riêng, nơi có ảnh cổng của xe giả lập) rồi chạy lại;
- hết mỗi ngày mô phỏng lệnh in một dòng tiến độ;
- việc dọn dữ liệu cá nhân theo hạn lưu (purge) coi lịch sử giả lập là cũ theo giờ mô
  phỏng và dọn như dữ liệu cũ thật: hợp lý, vì lịch sử đó đại diện cho quá khứ;
- ước tính ở quy mô 1 với N = 28: khoảng 24 xe mỗi ngày (hơn 500 lượt xe đã ra cổng),
  một chuyến tàu mỗi 2 ngày (24 lệnh dỡ, xếp các container xuất của chuyến), hơn 1.000
  sự kiện vị trí cause=ORDER, tổng hơn 10.000 OperationEvent kể cả dữ liệu mẫu; số
  container trong bãi cuối lần chạy xấp xỉ bãi mẫu (khoảng 1.000). Mỗi job đọc cả bãi,
  nên một lần chạy mất cỡ chục phút (chạy thử 07/12/2026 trong pytest: 9 phút; 11.784
  OperationEvent, 2.684 cause=ORDER, 679 lượt xe ra cổng, bãi 1.000 -> 1.021).

Lệnh nằm ở `common` vì gom phần của nhiều module: nó nạp từng phần theo chuỗi đường dẫn
trong settings (như config ghép router), không import module nào khác.
"""

from __future__ import annotations

import os

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.utils.module_loading import import_string

from mis.common import history
from mis.common import services
from mis.common import settle
from mis.common.actors import SYSTEM
from mis.common.errors import DomainError

PASSWORD_VAR = "MIS_DEMO_PASSWORD"  # noqa: S105 (tên biến, không phải mật khẩu)
ALLOW_NON_LOCAL = "--allow-non-local"
HISTORY = "--history"
HISTORY_SCALE = "--history-scale"
PARTIAL_HISTORY = (
    "CSDL đã có một phần lịch sử giả lập; tạo lại CSDL rồi chạy lại. Xóa cả kho file "
    "riêng (ảnh cổng của xe giả lập), xem README."
)


def _sentence(text: str) -> str:
    """Câu kết thúc đúng một dấu chấm."""
    text = text.strip()
    return text if text.endswith((".", "?", "!", "…")) else f"{text}."


def _parts() -> tuple[services.SeedPart, ...]:
    parts = []
    for path in settings.MIS_SEED_PARTS:
        try:
            part = import_string(path)
        except ImportError as error:
            msg = (
                f"MIS_SEED_PARTS có đường dẫn '{path}' không nạp được ({error}). Sửa "
                "danh sách trong config/settings/base.py. Không ghi gì."
            )
            raise CommandError(msg) from error
        if not isinstance(part, services.SeedPart):
            msg = (
                f"MIS_SEED_PARTS có '{path}' không phải một SeedPart. Sửa danh sách "
                "trong config/settings/base.py. Không ghi gì."
            )
            raise CommandError(msg)
        parts.append(part)
    return tuple(parts)


def _flows() -> tuple[history.HistoryFlow, ...]:
    try:
        return history.flows()
    except (ImportError, TypeError) as error:
        msg = (
            f"MIS_HISTORY_FLOWS sai ({error}). Sửa danh sách trong "
            "config/settings/base.py. Không ghi gì."
        )
        raise CommandError(msg) from error


def _domain_error_message(error: DomainError) -> str:
    """Message của lỗi, từng lỗi theo trường ("trường: lỗi."), rồi "Không ghi gì."."""
    pieces = [_sentence(error.message)]
    pieces.extend(
        f"{name}: {' '.join(_sentence(message) for message in messages)}"
        for name, messages in error.fields.items()
    )
    pieces.append("Không ghi gì.")
    return " ".join(pieces)


def _not_empty_message(error: services.DatabaseNotEmptyError) -> str:
    return (
        "CSDL đã có dữ liệu nên không ghi gì. Đã có: "
        f"{'; '.join(error.existing)}. Lệnh seed_demo chỉ chạy trên CSDL mới "
        '(chỉ có tài khoản gốc), xem README mục "Dữ liệu demo".'
    )


class Command(BaseCommand):
    help = (
        "Sinh dữ liệu mẫu (5 tài khoản demo, mật khẩu MIS_DEMO_PASSWORD; bãi mẫu khoảng "
        "1.000 container) vào CSDL mới, chỉ khi CSDL chưa có gì ngoài tài khoản gốc. "
        "Chỉ chạy khi DEBUG=True, trừ khi có --allow-non-local. --history [N] nạp thêm "
        "N ngày lịch sử giả lập (dừng worker-realtime và worker-tasks trước khi chạy)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            ALLOW_NON_LOCAL,
            action="store_true",
            dest="allow_non_local",
            help=(
                "Cho chạy khi DEBUG=False (ngoài môi trường local). Tài khoản demo "
                "dùng "
                "chung một mật khẩu và không phải đổi mật khẩu: chỉ dùng cho CSDL demo."
            ),
        )
        parser.add_argument(
            HISTORY,
            nargs="?",
            const=str(history.DEFAULT_DAYS),
            default=None,
            dest="history",
            metavar="N",
            help=(
                "Nạp thêm N ngày lịch sử giả lập (mặc định "
                f"{history.DEFAULT_DAYS}, từ {history.MIN_DAYS} đến "
                f"{history.MAX_DAYS}) bằng luồng nghiệp vụ thật với đồng hồ mô phỏng. "
                "Chỉ trên CSDL mới; dừng worker-realtime và worker-tasks trước khi "
                "chạy."
            ),
        )
        parser.add_argument(
            HISTORY_SCALE,
            default=None,
            dest="history_scale",
            metavar="S",
            help=(
                "Quy mô của --history: nhân số xe mỗi ngày và số container dỡ mỗi "
                f"chuyến tàu (số thực > 0, tối đa {history.MAX_SCALE:g}, mặc định 1.0)."
            ),
        )

    def handle(self, *args, **options):
        days, scale = self._history_options(options)
        if not settings.DEBUG and not options["allow_non_local"]:
            msg = (
                "Lệnh seed_demo chỉ chạy khi DEBUG=True (môi trường local): tài khoản "
                "demo dùng chung một mật khẩu và không phải đổi mật khẩu. Chắc chắn "
                "đây "
                f"là CSDL demo thì chạy lại với {ALLOW_NON_LOCAL}. Không ghi gì."
            )
            raise CommandError(msg)
        password = os.environ.get(PASSWORD_VAR, "")
        if not password.strip():
            msg = f"Thiếu biến môi trường {PASSWORD_VAR}. Không ghi gì."
            raise CommandError(msg)
        if len(password) < settings.PASSWORD_MIN_LENGTH:
            msg = (
                f"{PASSWORD_VAR} cần ít nhất {settings.PASSWORD_MIN_LENGTH} ký tự "
                "(PASSWORD_MIN_LENGTH). Không ghi gì."
            )
            raise CommandError(msg)
        seed_options = services.SeedOptions(demo_password=password)

        if days is not None and scale is not None:
            self._history(days, scale, seed_options)
            return
        try:
            # Story 8.6 phần A: dữ liệu mẫu là một transaction lớn (cả bãi mẫu), có thể
            # vượt `transaction_timeout` thường ở quy mô 1 trên máy chậm; chỉ chạy trên
            # CSDL mới. Nâng lên giới hạn dài trên kết nối của lệnh, trả lại khi xong.
            with settle.long_transaction_timeout():
                results = services.seed_demo(SYSTEM, _parts(), seed_options)
        except services.DatabaseNotEmptyError as error:
            raise CommandError(_not_empty_message(error)) from error
        except services.SeedError as error:
            msg = f"{_sentence(str(error))} Không ghi gì."
            raise CommandError(msg) from error
        except DomainError as error:
            raise CommandError(_domain_error_message(error)) from error
        self._print_seed(results)

    def _history_options(self, options) -> tuple[int | None, float | None]:
        """(số ngày, quy mô) của `--history`; (None, None) khi không có `--history`.
        Sai thì CommandError, không ghi gì."""
        raw_days, raw_scale = options.get("history"), options.get("history_scale")
        if raw_days is None:
            if raw_scale is not None:
                msg = f"{HISTORY_SCALE} chỉ dùng cùng {HISTORY}. Không ghi gì."
                raise CommandError(msg)
            return None, None
        try:
            days = history.check_days(raw_days)
            scale = history.check_scale(
                history.DEFAULT_SCALE if raw_scale is None else raw_scale,
            )
        except ValueError as error:
            msg = f"{error} Không ghi gì."
            raise CommandError(msg) from error
        return days, scale

    def _progress(self, line: str) -> None:
        self.stdout.write(line)
        self.stdout.flush()

    def _print_seed(self, results: list[services.SeedResult]) -> None:
        for result in results:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Đã tạo {result.label}: {', '.join(result.created)}.",
                ),
            )
        self.stdout.write(
            f"Mật khẩu của các tài khoản demo là giá trị {PASSWORD_VAR}; "
            "không phải đổi ở lần đăng nhập đầu.",
        )

    def _history(
        self,
        days: int,
        scale: float,
        seed_options: services.SeedOptions,
    ) -> None:
        parts, flows = _parts(), _flows()
        try:
            result = history.run_history(
                days=days,
                scale=scale,
                parts=parts,
                options=seed_options,
                history_flows=flows,
                progress=self._progress,
            )
        except history.HistoryAlreadyLoadedError as error:
            msg = (
                f"{_sentence(str(error))} Lệnh seed_demo {HISTORY} chỉ chạy trên CSDL "
                "mới. Không ghi gì."
            )
            raise CommandError(msg) from error
        except services.DatabaseNotEmptyError as error:
            raise CommandError(_not_empty_message(error)) from error
        except services.SeedError as error:
            msg = f"{_sentence(str(error))} Không ghi gì."
            raise CommandError(msg) from error
        except history.PartialHistoryError as error:
            cause = error.cause
            if isinstance(cause, DomainError):
                detail = _domain_error_message(cause).removesuffix(" Không ghi gì.")
            elif isinstance(cause, KeyboardInterrupt):
                detail = "Người chạy lệnh đã dừng (Ctrl+C)."
            else:
                detail = _sentence(str(cause) or type(cause).__name__)
            where = f" ({error.where})" if error.where else ""
            msg = (
                f"Nạp lịch sử giả lập dừng giữa chừng{where}: {detail} "
                f"{PARTIAL_HISTORY}"
            )
            raise CommandError(msg) from error
        except DomainError as error:
            raise CommandError(_domain_error_message(error)) from error
        self._print_seed(result.seed)
        run = result.run
        self.stdout.write(
            self.style.SUCCESS(
                f"Đã nạp {run.days} ngày lịch sử giả lập (quy mô {run.scale:g}): "
                f"[{run.started_at.isoformat()}, {run.ended_at.isoformat()}), "
                f"SimulationRun #{run.id}.",
            ),
        )
        for key, value in result.counts.items():
            self.stdout.write(f"  {key}: {value}")
        for note in result.notes:
            self.stdout.write(note)
