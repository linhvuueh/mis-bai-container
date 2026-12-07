"""Ghi file xuất dùng chung (story 8.5 phần B).

- `csv_writer.py`: ghi các dòng ra bytes CSV (UTF-8 có BOM, `,`, `\r\n`), chống chèn
  công thức, Python thuần.

Gói đứng ngoài các lớp `api > services > rules > models` của `common` (như
`imports/`): handler việc nền của module gọi gói này; `rules` và `models` không import.
"""
