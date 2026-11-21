"""I/O Matrix story 1.1, dòng "Thiếu file env".

Chưa chép `.envs/.local/.django` hoặc `.postgres` thì `docker compose` phải dừng ngay
và báo thiếu file, không khởi động bằng giá trị mặc định (NFR-13). Điều đó đúng khi
mọi `env_file` trong `docker-compose.local.yml` là bắt buộc
(không có `required: false`).

PyYAML khai báo trong nhóm `dev` của pyproject.toml.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

COMPOSE_FILE = Path(__file__).resolve().parent.parent / "docker-compose.local.yml"
DJANGO_ENV = "./.envs/.local/.django"
POSTGRES_ENV = "./.envs/.local/.postgres"


def _services() -> dict:
    return yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))["services"]


def _env_file_entries(service: dict) -> list[dict]:
    """Chuẩn hóa `env_file` (chuỗi, danh sách chuỗi hoặc danh sách dict) về dict."""
    raw = service.get("env_file", [])
    if isinstance(raw, str):
        raw = [raw]
    return [{"path": item} if isinstance(item, str) else item for item in raw]


@pytest.mark.parametrize(
    ("service_name", "expected_paths"),
    [
        ("django", {DJANGO_ENV, POSTGRES_ENV}),
        ("postgres", {POSTGRES_ENV}),
        # e2e đăng nhập bằng tài khoản gốc lấy từ .django (story 1.2).
        ("e2e", {DJANGO_ENV}),
    ],
)
def test_service_reads_local_env_files(service_name, expected_paths):
    entries = _env_file_entries(_services()[service_name])

    assert {entry["path"] for entry in entries} >= expected_paths


def test_every_env_file_is_required():
    optional = [
        f"{name}: {entry['path']}"
        for name, service in _services().items()
        for entry in _env_file_entries(service)
        if entry.get("required", True) is not True
    ]

    assert optional == [], f"env_file không được để required: false -> {optional}"
