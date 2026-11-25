"""Hàm trợ giúp cho test pipeline import (story 2.10 phần B): dựng file xlsx/CSV, gọi
API import, chạy worker cho tới khi hết việc, đọc lại file xlsx tải về."""

from __future__ import annotations

import csv
import io
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook
from openpyxl import load_workbook

from mis.common import worker

if TYPE_CHECKING:
    from collections.abc import Sequence

    from django.test import Client

URL = "/api/imports"
WORKER_ID = "w-import@may:1"


def xlsx_bytes(rows: Sequence[Sequence[Any]], *, sheets: int = 1) -> bytes:
    """File xlsx: `rows` ở sheet đầu (dòng 1 là tiêu đề); thêm sheet trống nếu cần."""
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(list(row))
    for index in range(1, sheets):
        workbook.create_sheet(f"Khac{index}")
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def csv_bytes(
    rows: Sequence[Sequence[Any]],
    *,
    encoding: str = "utf-8",
) -> bytes:
    buffer = io.StringIO()
    csv.writer(buffer).writerows(rows)
    return buffer.getvalue().encode(encoding)


def upload(client: Client, kind: str, name: str, data: bytes):
    """POST /api/imports (multipart)."""
    return client.post(
        URL,
        {"kind": kind, "file": SimpleUploadedFile(name, data)},
    )


def commit(client: Client, import_id: int, key: str | None = None):
    return client.post(
        f"{URL}/{import_id}/commit",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def get_import(client: Client, import_id: int) -> dict[str, Any]:
    response = client.get(f"{URL}/{import_id}")
    assert response.status_code == 200, response.json()  # noqa: PLR2004
    return response.json()


def run_worker() -> int:
    """Chạy mọi task đang chờ (như `worker_tasks --once`); trả số task đã chạy."""
    count = 0
    while (claimed := worker.claim_next(WORKER_ID)) is not None:
        worker.run_task(claimed, WORKER_ID)
        count += 1
    return count


def read_xlsx(content: bytes) -> dict[str, list[list[Any]]]:
    """Tên sheet -> các dòng (giá trị ô) của file xlsx tải về."""
    workbook = load_workbook(io.BytesIO(content))
    return {
        sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)]
        for sheet in workbook.worksheets
    }
