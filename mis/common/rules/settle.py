"""Luật thuần của cửa sổ ổn định và giới hạn transaction (AD-10, AD-11; story 8.6 A).

Python thuần (AD-2): `config/settings/base.py` import được `merge_pg_options` mà không
kéo theo Django. Phần đụng CSDL và settings ở `mis/common/settle.py`.
"""

from __future__ import annotations

import math

# Dự trữ cho lệch giờ giữa máy ứng dụng và CSDL, và độ trễ commit (giây): cửa sổ ổn định
# phải lớn hơn hoàn tác + timeout ít nhất chừng này.
SETTLE_MARGIN_SECONDS = 60
# `transaction_timeout` là số nguyên 32 bit của PostgreSQL (mili giây).
PG_INT_MAX = 2_147_483_647
# Trần của cửa sổ ổn định và cửa sổ hoàn tác: 366 ngày (`settled_until()` không tràn).
MAX_WINDOW_SECONDS = 366 * 24 * 60 * 60


def merge_pg_options(existing: str, timeout_ms: int) -> str:
    """Chuỗi `options` của libpq: giữ `existing` (vd. `?options=...` trong
    DATABASE_URL), thêm `-c transaction_timeout=<ms>` ở cuối."""
    flag = f"-c transaction_timeout={timeout_ms}"
    existing = existing.strip()
    return f"{existing} {flag}" if existing else flag


def _bad_int(value: object, upper: int) -> bool:
    return (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value <= 0
        or value > upper
    )


def settle_window_problems(  # noqa: PLR0913, PLR0917 (mỗi setting một tham số)
    settle_s: int,
    undo_s: int,
    timeout_ms: int,
    long_timeout_ms: int | None = None,
    cabin_undo_s: int | None = None,
    gate_undo_s: int | None = None,
) -> list[str]:
    """Các lỗi của bộ setting (rỗng khi hợp lệ):

    - settle, undo (và cửa sổ hoàn tác của cabin, của G3 nếu truyền): số nguyên dương,
      tối đa `MAX_WINDOW_SECONDS`;
    - timeout (và long timeout nếu truyền): số nguyên dương, tối đa `PG_INT_MAX`;
    - `settle_s ≥ undo_s + ceil(timeout_ms / 1000) + SETTLE_MARGIN_SECONDS`;
    - long timeout ≥ timeout;
    - cửa sổ hoàn tác của cabin < undo (story 4.11, AD-11: mọi cửa sổ trên giao diện
      nhỏ hơn cửa sổ của server); cửa sổ hoàn tác gate-in ở G3 < undo (story 5.11).
    """
    values: list[tuple[str, object, int, str]] = [
        ("MIS_SETTLE_WINDOW_SECONDS", settle_s, MAX_WINDOW_SECONDS, "giây"),
        ("MIS_UNDO_WINDOW_SECONDS", undo_s, MAX_WINDOW_SECONDS, "giây"),
        ("MIS_TRANSACTION_TIMEOUT_MS", timeout_ms, PG_INT_MAX, "mili giây"),
    ]
    if long_timeout_ms is not None:
        values.append(
            (
                "MIS_LONG_TRANSACTION_TIMEOUT_MS",
                long_timeout_ms,
                PG_INT_MAX,
                "mili giây",
            ),
        )
    if cabin_undo_s is not None:
        values.append(
            ("MIS_CABIN_UNDO_SECONDS", cabin_undo_s, MAX_WINDOW_SECONDS, "giây"),
        )
    if gate_undo_s is not None:
        values.append(
            ("MIS_GATE_UNDO_SECONDS", gate_undo_s, MAX_WINDOW_SECONDS, "giây"),
        )
    problems = [
        f"{name} phải là số nguyên dương, tối đa {upper} {unit}, đang là {value!r}."
        for name, value, upper, unit in values
        if _bad_int(value, upper)
    ]
    if problems:
        return problems
    needed = undo_s + math.ceil(timeout_ms / 1000) + SETTLE_MARGIN_SECONDS
    if settle_s < needed:
        problems.append(
            f"MIS_SETTLE_WINDOW_SECONDS ({settle_s} giây) phải lớn hơn hoặc bằng "
            f"MIS_UNDO_WINDOW_SECONDS ({undo_s} giây) cộng MIS_TRANSACTION_TIMEOUT_MS "
            f"({timeout_ms} mili giây, làm tròn lên giây) cộng dự trữ "
            f"{SETTLE_MARGIN_SECONDS} giây, tức ít nhất {needed} giây.",
        )
    if long_timeout_ms is not None and long_timeout_ms < timeout_ms:
        problems.append(
            f"MIS_LONG_TRANSACTION_TIMEOUT_MS ({long_timeout_ms} mili giây) phải lớn "
            f"hơn hoặc bằng MIS_TRANSACTION_TIMEOUT_MS ({timeout_ms} mili giây).",
        )
    if cabin_undo_s is not None and cabin_undo_s >= undo_s:
        problems.append(
            f"MIS_CABIN_UNDO_SECONDS ({cabin_undo_s} giây) phải nhỏ hơn "
            f"MIS_UNDO_WINDOW_SECONDS ({undo_s} giây).",
        )
    if gate_undo_s is not None and gate_undo_s >= undo_s:
        problems.append(
            f"MIS_GATE_UNDO_SECONDS ({gate_undo_s} giây) phải nhỏ hơn "
            f"MIS_UNDO_WINDOW_SECONDS ({undo_s} giây).",
        )
    return problems
