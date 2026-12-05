"""Việc dọn dữ liệu hết hạn của module khác, chạy trong `worker-tasks` (AD-12; story
5.3 phần A).

`common` không import module nghiệp vụ nào, nên module chủ tự đăng ký việc dọn của mình
từ `AppConfig.ready()` (cùng cách với `mis/common/tasks.py`):

```python
purges.register("gate_photos")(services.purge_unconfirmed_photos)
```

Việc dọn là một hàm lõi không tham số, trả số dòng đã dọn (xóa hoặc xóa dữ liệu bên
trong, vd. số lượt xe đã xóa dữ liệu cá nhân): chạy trong transaction của
`mis.common.worker.purge_expired` (`require_transaction()` ở đầu), file hay thứ khác
ngoài CSDL chỉ xóa sau commit (`transaction.on_commit`). Worker ghi số dòng của từng
việc vào log, theo tên đăng ký.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mis.common.entrypoint import require_transaction

if TYPE_CHECKING:
    from collections.abc import Callable

type Purge = Callable[[], int]

# tên -> việc dọn. Điền lúc nạp app (`AppConfig.ready()` của module chủ), sau đó chỉ
# đọc.
_PURGES: dict[str, Purge] = {}


def register(name: str) -> Callable[[Purge], Purge]:
    """Decorator đăng ký việc dọn `name` (vd. "gate_photos").

    Một tên chỉ có một việc dọn: đăng ký hàm khác cho tên đã có là lỗi cấu hình. Đăng
    ký lại đúng hàm đó (module bị nạp hai lần) thì không sao.
    """
    if not name or any(char.isspace() for char in name):
        msg = f"Tên việc dọn phải là chuỗi không rỗng, không có khoảng trắng: {name!r}."
        raise ValueError(msg)

    def decorator(purge: Purge) -> Purge:
        existing = _PURGES.get(name)
        if existing is not None and existing is not purge:
            msg = (
                f"Việc dọn {name!r} đã có hàm "
                f"{existing.__module__}.{existing.__qualname__}."
            )
            raise ValueError(msg)
        _PURGES[name] = purge
        return purge

    return decorator


def run_registered() -> dict[str, int]:
    """Chạy mọi việc dọn đã đăng ký theo thứ tự tên, trong transaction của người gọi;
    trả tên -> số dòng đã dọn."""
    require_transaction()
    return {name: _PURGES[name]() for name in sorted(_PURGES)}
