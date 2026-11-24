"""Sinh dữ liệu mẫu để demo (FR-23; story 1.9). Chỉ chạy tay, không chạy khi container
khởi động.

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

Lệnh nằm ở `common` vì gom phần của nhiều module: nó nạp từng phần theo chuỗi đường dẫn
trong settings (như config ghép router), không import module nào khác.
"""

from __future__ import annotations

import os

from django.conf import settings
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.utils.module_loading import import_string

from mis.common import services
from mis.common.actors import SYSTEM
from mis.common.errors import DomainError

PASSWORD_VAR = "MIS_DEMO_PASSWORD"  # noqa: S105 (tên biến, không phải mật khẩu)
ALLOW_NON_LOCAL = "--allow-non-local"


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


def _domain_error_message(error: DomainError) -> str:
    """Message của lỗi, từng lỗi theo trường ("trường: lỗi."), rồi "Không ghi gì."."""
    pieces = [_sentence(error.message)]
    pieces.extend(
        f"{name}: {' '.join(_sentence(message) for message in messages)}"
        for name, messages in error.fields.items()
    )
    pieces.append("Không ghi gì.")
    return " ".join(pieces)


class Command(BaseCommand):
    help = (
        "Sinh dữ liệu mẫu (5 tài khoản demo, mật khẩu MIS_DEMO_PASSWORD; bãi mẫu khoảng "
        "1.000 container) vào CSDL mới, chỉ khi CSDL chưa có gì ngoài tài khoản gốc. "
        "Chỉ chạy khi DEBUG=True, trừ khi có --allow-non-local."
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

    def handle(self, *args, **options):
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

        try:
            results = services.seed_demo(
                SYSTEM,
                _parts(),
                services.SeedOptions(demo_password=password),
            )
        except services.DatabaseNotEmptyError as error:
            msg = (
                "CSDL đã có dữ liệu nên không ghi gì. Đã có: "
                f"{'; '.join(error.existing)}. Lệnh seed_demo chỉ chạy trên CSDL mới "
                '(chỉ có tài khoản gốc), xem README mục "Dữ liệu demo".'
            )
            raise CommandError(msg) from error
        except services.SeedError as error:
            msg = f"{_sentence(str(error))} Không ghi gì."
            raise CommandError(msg) from error
        except DomainError as error:
            raise CommandError(_domain_error_message(error)) from error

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
