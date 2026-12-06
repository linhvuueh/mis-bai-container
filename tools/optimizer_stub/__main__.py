"""CLI của bộ tối ưu giả: `python -m tools.optimizer_stub` (chạy từ `/app`).

Key lấy từ biến môi trường `MIS_OPTIMIZER_KEY` (không nhận qua tham số để key không lộ
trong danh sách tiến trình). Thiếu key thì thoát kèm hướng dẫn cấp key.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import TYPE_CHECKING

from tools.optimizer_stub.stub import KINDS
from tools.optimizer_stub.stub import HttpTransport
from tools.optimizer_stub.stub import Mode
from tools.optimizer_stub.stub import Stub

if TYPE_CHECKING:
    from collections.abc import Sequence

DEFAULT_BASE_URL = "http://django:8000/api/ext/v1"
EXIT_MISSING_KEY = 2
MISSING_KEY = (
    "Thiếu key của bộ tối ưu (biến môi trường MIS_OPTIMIZER_KEY).\n"
    "Cấp key phạm vi `optimizer` ở màn Quản trị › API key (/quan-tri/api-key, tài "  # noqa: RUF001
    "khoản Điều độ/Quản trị), sao chép chuỗi key (chỉ hiện một lần), rồi chạy lại "
    "với MIS_OPTIMIZER_KEY=<key>.\n"
)


def _kinds(value: str) -> list[str]:
    kinds = [part.strip().upper() for part in value.split(",") if part.strip()]
    unknown = [kind for kind in kinds if kind not in KINDS]
    if unknown:
        msg = (
            f"loại job không hợp lệ: {', '.join(unknown)} "
            f"(chọn trong {', '.join(KINDS)})"
        )
        raise argparse.ArgumentTypeError(msg)
    return kinds


def parser() -> argparse.ArgumentParser:
    built = argparse.ArgumentParser(
        prog="python -m tools.optimizer_stub",
        description="Bộ tối ưu giả: nhận job và nộp kết quả qua /api/ext/v1.",
    )
    built.add_argument(
        "--base-url",
        default=os.environ.get("MIS_EXT_BASE_URL") or DEFAULT_BASE_URL,
        help=f"Gốc API ngoài (mặc định: env MIS_EXT_BASE_URL hoặc {DEFAULT_BASE_URL}).",
    )
    built.add_argument(
        "--mode",
        default=os.environ.get("OPTIMIZER_STUB_MODE") or Mode.CORRECT.value,
        help=(
            "Chế độ trả lời: correct, violate, late, fail (mặc định: env "
            "OPTIMIZER_STUB_MODE hoặc correct)."
        ),
    )
    built.add_argument(
        "--kinds",
        type=_kinds,
        default=None,
        help=(
            "Loại job nhận, cách nhau dấu phẩy (vd. SINGLE,RESHUFFLE); bỏ trống: mọi "
            "loại."
        ),
    )
    built.add_argument(
        "--interval",
        type=float,
        default=0.5,
        help="Số giây chờ giữa hai lần hỏi khi không có job (mặc định 0,5).",
    )
    return built


def main(argv: Sequence[str] | None = None) -> int:
    built = parser()
    args = built.parse_args(argv)
    args.mode = str(args.mode).strip().lower()
    modes = [mode.value for mode in Mode]
    if args.mode not in modes:
        built.error(
            f"chế độ không hợp lệ: {args.mode!r} (chọn trong {', '.join(modes)}; "
            "kiểm --mode hoặc env OPTIMIZER_STUB_MODE)",
        )
    if args.interval <= 0:
        built.error("--interval phải lớn hơn 0.")
    key = os.environ.get("MIS_OPTIMIZER_KEY", "").strip()
    if not key:
        sys.stderr.write(MISSING_KEY)
        return EXIT_MISSING_KEY
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("optimizer_stub").info(
        "Bộ tối ưu giả chạy: %s, chế độ %s, loại %s.",
        args.base_url,
        args.mode,
        ", ".join(args.kinds) if args.kinds else "mọi loại",
    )
    stub = Stub(HttpTransport(args.base_url, key), args.mode, args.kinds)
    try:
        stub.run_forever(args.interval)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
