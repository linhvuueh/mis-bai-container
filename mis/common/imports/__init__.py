"""Pipeline import chung (AD-20, FR-25; story 2.10 phần B).

Mọi loại import (tàu/chuyến, container, tồn bãi, dỡ/xếp, cờ hải quan) đi chung một cách
đọc file, đổi kiểu ô và báo lỗi từng dòng; module chủ chỉ cấp một `ImportHandler`
(`registry.py`) và đăng ký nó từ `AppConfig.ready()` của mình.

- `cells.py`: đổi kiểu một ô (`TEXT`, `INTEGER`, `MOMENT`), Python thuần.
- `registry.py`: `ImportHandler`, `Column`, `ImportRow`, `RowCheck`, bảng đăng ký.
- `reader.py`: đọc xlsx/CSV, ánh xạ tiêu đề, giới hạn dung lượng và số dòng.
- `pipeline.py`: hai pha `IMPORT_VALIDATE`, `IMPORT_COMMIT` (BackgroundTask), đọc trạng
  thái, file tải về.
- `workbook.py`: sinh file mẫu và file lỗi (xlsx) trong bộ nhớ.

Gói đứng ngoài các lớp `api > services > rules > models` của `common` (như
`tasks.py`): lớp api gọi `pipeline`; `rules` và `models` không import gói này.
"""

from mis.common.imports.cells import CellType
from mis.common.imports.registry import Column
from mis.common.imports.registry import CommitBatches
from mis.common.imports.registry import FieldError
from mis.common.imports.registry import ImportContext
from mis.common.imports.registry import ImportHandler
from mis.common.imports.registry import ImportRow
from mis.common.imports.registry import RowAction
from mis.common.imports.registry import RowCheck
from mis.common.imports.registry import register

__all__ = [
    "CellType",
    "Column",
    "CommitBatches",
    "FieldError",
    "ImportContext",
    "ImportHandler",
    "ImportRow",
    "RowAction",
    "RowCheck",
    "register",
]
