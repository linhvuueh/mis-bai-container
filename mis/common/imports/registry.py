"""Handler import của module chủ và bảng đăng ký (AD-20, story 2.10 phần B).

Module chủ dựng một `ImportHandler` rồi đăng ký từ `AppConfig.ready()` của mình
(`common` không import module nghiệp vụ nào, nên không tự tìm handler):

```python
def ready(self) -> None:
    from mis.common import imports
    from mis.operations.imports import VESSEL_VISITS

    imports.register(VESSEL_VISITS)
```

Handler cấp:
- `kind` (mã chữ HOA, vd. VESSEL_VISITS) và `label` (tên cho người đọc, vd. Tàu/chuyến);
  `template_name` (tùy chọn) là tên trong câu sai mẫu "File không đúng mẫu {tên}. Tải
  file mẫu.", mặc định bằng `label`;
- `columns`: các cột của file mẫu (trường API, tiêu đề tiếng Việt, kiểu, bắt buộc);
- `snapshot()`: đọc dữ liệu hiện có mà `validate` cần (vd. các chuyến đã có). Gọi trong
  transaction của pha kiểm, và lại một lần trong transaction của pha ghi (mỗi lô một
  lần khi ghi theo lô). `wants_context` True thì pipeline gọi `snapshot(context)` với
  `ImportContext` (id và tên file của lần import, vd. để gắn nhật ký với lần import);
  mặc định False: `snapshot()` như cũ;
- `validate(rows, snapshot)`: kiểm mọi dòng (đã đổi kiểu ô), trả đúng một `RowCheck` cho
  mỗi dòng, theo thứ tự: hợp lệ kèm `action` (`CREATE`/`UPDATE`/`UNCHANGED`), hoặc các
  lỗi theo trường. Không ghi gì;
- `commit_row(actor, row, snapshot)`: ghi một dòng hợp lệ bằng hàm lõi của services
  (đang ở trong transaction và savepoint của dòng đó, không gọi vỏ `@entrypoint`); trả
  `action` đã làm. Ném `DomainError` thì dòng bị bỏ (savepoint rollback) và kết quả nêu
  câu của lỗi; lỗi khác dừng cả lần ghi;
- `batches` (tùy chọn, `CommitBatches`): ghi theo lô thay vì một transaction (handler
  chạm `yard`, AD-20); kèm hai hook tùy chọn: `begin` đầu mỗi lô (vd. tạo hoặc khóa
  bản ghi gốc của lần import) và `finish` sau lô cuối (vd. tạo job cho cả lần import);
- `extra_roles` (tùy chọn): vai trò ngoài Điều độ/Quản trị được dùng loại này (vd. GATE
  với cờ hải quan, story 3.5). Điều độ/Quản trị dùng mọi loại; ma trận quyền chặn
  vai trò không được gọi API import, pipeline chặn loại theo vai trò (`usable_by`).
- `refuse_commit` (tùy chọn, story 4.2 phần B): gọi lúc bấm ghi (`commit_import`, trong
  transaction của lời gọi đó, trước khi xếp task ghi) với các dòng hợp lệ của lần kiểm;
  ném `DomainError` để từ chối ngay (vd. 409 `BLOCKS_BUSY` của tồn bãi), không xếp gì.
  Không thay cho kiểm lại lúc ghi: tình trạng có thể đổi trước khi task chạy.

Python thuần: không import django.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any

from mis.common.imports.cells import CellType
from mis.common.roles import Role

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Mapping
    from collections.abc import Sequence

    from mis.common.actors import Actor

# Mã lỗi của một trường khi kiểm dòng (giống mã của form: `ErrorCode.VALIDATION_ERROR`).
FIELD_ERROR_CODE = "VALIDATION_ERROR"


class RowAction(StrEnum):
    CREATE = "CREATE"
    UPDATE = "UPDATE"
    UNCHANGED = "UNCHANGED"


@dataclass(frozen=True, slots=True)
class Column:
    """Một cột của file mẫu. `field` là tên trường của API (cũng là tiêu đề được
    nhận), `header` là tiêu đề tiếng Việt của file mẫu. `hint` thêm vào sheet
    "Hướng dẫn" (vd. "1 hoặc 2")."""

    field: str
    header: str
    type: CellType = CellType.TEXT
    required: bool = True
    hint: str = ""


@dataclass(frozen=True, slots=True)
class FieldError:
    """Một lỗi của dòng: trường (None khi lỗi không thuộc trường nào), mã, câu."""

    field: str | None
    message: str
    code: str = FIELD_ERROR_CODE


@dataclass(frozen=True, slots=True)
class ImportRow:
    """Một dòng dữ liệu đã đổi kiểu ô. `row` là số dòng trong file (dòng dữ liệu đầu là
    2). `values`: trường -> giá trị JSON (None khi ô trống hoặc đổi kiểu lỗi; lỗi đổi
    kiểu do `common` báo, handler không cần báo lại)."""

    row: int
    values: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class RowCheck:
    """Kết quả kiểm một dòng. Hợp lệ: `action` khác None, `errors` rỗng."""

    row: int
    action: RowAction | None
    errors: tuple[FieldError, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.errors


@dataclass(frozen=True, slots=True)
class ImportContext:
    """Lần import đang chạy, cho `snapshot(context)` của handler có `wants_context`:
    `import_id` là id của lần import (id task kiểm), `file_name` là tên file đã tải
    lên (như trong payload, có thể rỗng)."""

    import_id: int
    file_name: str


@dataclass(frozen=True, slots=True)
class CommitBatches:
    """Tùy chọn ghi theo lô (AD-20, story 2.11 phần B) cho handler chạm `yard`.

    - `order(row)`: khóa sắp xếp các dòng hợp lệ trước khi chia lô (vd. theo ô block,
      bay, row, tier); cùng dòng luôn cho cùng khóa, nên lần chạy lại chia lô như cũ.
    - `lock(rows)`: gọi đầu tiên trong transaction của mỗi lô, trước `snapshot()`, với
      mọi dòng hợp lệ của file (vd. khóa mọi block của file).

    - `begin(actor, rows, context)` (tùy chọn, story 6.1 phần A): gọi đầu tiên trong
      transaction của mỗi lô, ngay sau khóa dòng task kiểm và trước `lock`, với mọi
      dòng hợp lệ của file và lần import (`ImportContext`); vd. tạo (lô đầu) hoặc khóa
      (các lô sau, lần chạy lại) bản ghi gốc của lần import, mà thứ tự khóa toàn cục
      đặt trước khóa block (VesselPlan của danh sách dỡ/xếp).
    - `finish(actor, context)` (tùy chọn, story 6.1 phần A): gọi một lần sau khi mọi lô
      đã ghi, trong transaction riêng (khóa dòng task kiểm trước); cũng gọi khi chạy lại
      một lần import đã ghi hết lô (lần chạy trước dừng ở chính hook này). Phải
      idempotent: chạy hai lần không ghi thêm gì. Lỗi của hook làm lần ghi `FAILED`,
      "Thử lại" chỉ chạy lại hook.

    Mỗi lô `MIS_IMPORT_COMMIT_BATCH` dòng là một transaction, ghi kèm một bản ghi
    `committed_at` (`ImportCommitBatch`); lỗi bất ngờ dừng ở lô đang ghi, chạy lại thì bỏ
    qua các dòng đã nằm trong lô đã ghi.
    """

    order: Callable[[ImportRow], Any]
    lock: Callable[[Sequence[ImportRow]], None]
    begin: Callable[[Actor, Sequence[ImportRow], ImportContext], None] | None = None
    finish: Callable[[Actor, ImportContext], None] | None = None


@dataclass(frozen=True, slots=True)
class ImportHandler:
    """Một loại import (docstring module). `batches` None (mặc định): cả lần ghi là một
    transaction, theo thứ tự file."""

    kind: str
    label: str
    columns: tuple[Column, ...]
    # `snapshot()`, hoặc `snapshot(context)` khi `wants_context` (docstring module).
    snapshot: Callable[..., Any]
    validate: Callable[[Sequence[ImportRow], Any], Sequence[RowCheck]]
    commit_row: Callable[[Actor, ImportRow, Any], RowAction]
    batches: CommitBatches | None = None
    template_name: str = ""
    wants_context: bool = False
    extra_roles: frozenset[Role] = frozenset()
    refuse_commit: Callable[[Sequence[ImportRow]], None] | None = None

    def __post_init__(self) -> None:
        if not self.kind or not self.kind.replace("_", "").isalnum():
            msg = f"Loại import phải là mã chữ HOA, số và `_`: {self.kind!r}."
            raise ValueError(msg)
        if self.kind != self.kind.upper():
            msg = f"Loại import phải viết HOA: {self.kind!r}."
            raise ValueError(msg)
        fields = [column.field for column in self.columns]
        if not fields or len(set(fields)) != len(fields):
            msg = f"Import {self.kind}: cần ít nhất một cột, tên trường không trùng."
            raise ValueError(msg)

    def column(self, field: str) -> Column | None:
        return next((col for col in self.columns if col.field == field), None)

    @property
    def mismatch_name(self) -> str:
        """Tên trong câu sai mẫu: `template_name`, không có thì `label`."""
        return self.template_name or self.label

    def take_snapshot(self, context: ImportContext) -> Any:
        """`snapshot(context)` khi `wants_context`, không thì `snapshot()`."""
        if self.wants_context:
            return self.snapshot(context)
        return self.snapshot()

    def usable_by(self, role: object) -> bool:
        """Vai trò `role` (chuỗi chữ HOA hoặc `Role`) có được dùng loại này không:
        Điều độ/Quản trị dùng mọi loại, vai trò khác chỉ khi có trong `extra_roles`.
        Giá trị lạ (hay None) thì False."""
        if not isinstance(role, str):
            return False
        try:
            current = Role(role)
        except ValueError:
            return False
        return current == Role.DISPATCHER_ADMIN or current in self.extra_roles


# kind -> handler. Điền lúc nạp app (`AppConfig.ready()` của module chủ), sau đó chỉ
# đọc.
_HANDLERS: dict[str, ImportHandler] = {}


def register(handler: ImportHandler) -> ImportHandler:
    """Đăng ký một loại import. Loại đã có handler khác là lỗi cấu hình; đăng ký lại
    đúng handler đó (module nạp hai lần) thì không sao."""
    existing = _HANDLERS.get(handler.kind)
    if existing is not None and existing is not handler:
        msg = f"Loại import {handler.kind!r} đã có handler."
        raise ValueError(msg)
    _HANDLERS[handler.kind] = handler
    return handler


def unregister(kind: str) -> None:
    """Gỡ một loại import (chỉ test dùng, cho handler giả)."""
    _HANDLERS.pop(kind, None)


def handler_for(kind: str) -> ImportHandler | None:
    return _HANDLERS.get(kind)


def registered() -> list[ImportHandler]:
    """Mọi loại import đã đăng ký, theo `kind`."""
    return [_HANDLERS[kind] for kind in sorted(_HANDLERS)]
