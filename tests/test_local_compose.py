"""I/O Matrix story 1.1, dòng "Thiếu file env".

Chưa chép `.envs/.local/.django` hoặc `.postgres` thì `docker compose` phải dừng ngay
và báo thiếu file, không khởi động bằng giá trị mặc định (NFR-13). Điều đó đúng khi
mọi `env_file` trong `docker-compose.local.yml` là bắt buộc
(không có `required: false`).

PyYAML khai báo trong nhóm `dev` của pyproject.toml.
"""

from __future__ import annotations

import ast
from pathlib import Path
from pathlib import PurePosixPath

import pytest
import yaml

COMPOSE_FILE = Path(__file__).resolve().parent.parent / "docker-compose.local.yml"
PRODUCTION_COMPOSE_FILE = COMPOSE_FILE.with_name("docker-compose.production.yml")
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


# Story 5.3 phần A: kho file riêng (STORAGES["private"]) trên một volume tên, mount cùng
# đường dẫn vào mọi dịch vụ chạy code Django (máy chủ và hai worker), ngoài MEDIA_ROOT
# (mis/media) và ngoài cây repo (/app).
PRIVATE_FILES_VOLUME = "mis_local_private_files"
PRIVATE_FILES_PATH = "/private_files"
DJANGO_SERVICES = ("django", "worker-tasks", "worker-realtime")


def _named_volume_targets(service: dict) -> dict[str, str]:
    """Volume tên -> đường dẫn mount, từ cú pháp ngắn `nguồn:đích[:tùy chọn]`."""
    targets = {}
    for entry in service.get("volumes", []):
        if isinstance(entry, dict):
            targets[entry["source"]] = entry["target"]
            continue
        source, target = entry.split(":")[:2]
        targets[source] = target
    return targets


def test_private_files_volume_is_declared():
    compose = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))

    assert PRIVATE_FILES_VOLUME in compose["volumes"]


@pytest.mark.parametrize("service_name", DJANGO_SERVICES)
def test_django_services_mount_private_files_at_the_same_path(service_name):
    targets = _named_volume_targets(_services()[service_name])

    assert targets.get(PRIVATE_FILES_VOLUME) == PRIVATE_FILES_PATH


def test_private_files_path_is_outside_media_root_and_the_repo():
    """Repo bind mount ở /app (MEDIA_ROOT là /app/mis/media trong container)."""
    path = PurePosixPath(PRIVATE_FILES_PATH)
    repo = PurePosixPath(_repo_mount_target(_services()["django"]))

    assert not path.is_relative_to(repo)
    assert not path.is_relative_to(repo / "mis" / "media")


def _repo_mount_target(service: dict) -> str:
    """Đích của bind mount cây repo (`.:/app:z`)."""
    for entry in service.get("volumes", []):
        if isinstance(entry, str) and entry.startswith(".:"):
            return entry.split(":")[1]
    msg = "Dịch vụ không bind mount cây repo."
    raise AssertionError(msg)


def test_production_django_mounts_a_named_volume_at_private_files():
    compose = yaml.safe_load(PRODUCTION_COMPOSE_FILE.read_text(encoding="utf-8"))
    targets = _named_volume_targets(compose["services"]["django"])

    named = {
        source
        for source, target in targets.items()
        if target == PRIVATE_FILES_PATH and source in compose["volumes"]
    }
    assert named, "django production phải mount một volume tên tại /private_files"


# Story 7.3 phần C: bộ tối ưu giả là dịch vụ tùy chọn (hồ sơ `optimizer-stub`), cùng
# image với django, chỉ gọi /api/ext/v1 (không env CSDL, bỏ entrypoint chờ postgres).
def test_optimizer_stub_runs_only_under_its_profile():
    services = _services()
    stub = services["optimizer-stub"]

    assert stub["profiles"] == ["optimizer-stub"]
    assert stub["image"] == services["django"]["image"]
    assert stub["working_dir"] == _repo_mount_target(stub)
    assert stub["command"] == "python -m tools.optimizer_stub"
    assert stub["entrypoint"] == []
    assert stub["depends_on"] == ["django"]
    assert stub["environment"]["MIS_EXT_BASE_URL"] == "http://django:8000/api/ext/v1"
    assert stub["environment"]["MIS_OPTIMIZER_KEY"] == "${MIS_OPTIMIZER_KEY:-}"
    assert (
        stub["environment"]["OPTIMIZER_STUB_MODE"] == "${OPTIMIZER_STUB_MODE:-correct}"
    )
    assert "env_file" not in stub
    # Không dịch vụ nào khác phụ thuộc bộ tối ưu giả: tắt nó thì stack vẫn chạy.
    assert all(
        "optimizer-stub" not in (service.get("depends_on") or [])
        for name, service in services.items()
        if name != "optimizer-stub"
    )


# Story 7.5: bộ tối ưu thật là dịch vụ tùy chọn (hồ sơ `optimizer-mip`), image riêng
# build từ code của nhóm ngoài repo, chỉ gọi /api/ext/v1.
def test_optimizer_mip_runs_only_under_its_profile():
    services = _services()
    mip = services["optimizer-mip"]

    assert mip["profiles"] == ["optimizer-mip"]
    assert mip["build"]["additional_contexts"]["optimizer"].startswith(
        "${MIS_OPTIMIZER_DIR:-",
    )
    assert mip["image"] != services["django"]["image"]
    assert mip["depends_on"] == ["django"]
    assert mip["restart"].startswith("on-failure:")
    assert mip["environment"] == {
        "MIS_OPTIMIZER_KEY": "${MIS_OPTIMIZER_KEY:-}",
        "MIS_EXT_BASE_URL": "${MIS_EXT_BASE_URL:-http://django:8000/api/ext/v1}",
    }
    assert "env_file" not in mip
    assert "volumes" not in mip
    assert all(
        "optimizer-mip" not in (service.get("depends_on") or [])
        for name, service in services.items()
        if name != "optimizer-mip"
    )


def test_local_django_accepts_the_compose_host_name():
    """Bộ tối ưu gọi http://django:8000: thiếu tên này thì mọi request bị 400."""
    # Đọc cú pháp, không import: settings local cần biến môi trường của stack.
    local = COMPOSE_FILE.parent / "config" / "settings" / "local.py"
    [hosts] = [
        node.value
        for node in ast.parse(local.read_text(encoding="utf-8")).body
        if isinstance(node, ast.Assign)
        and [ast.unparse(target) for target in node.targets] == ["ALLOWED_HOSTS"]
    ]

    assert isinstance(hosts, ast.List)
    assert "django" in [
        ast.literal_eval(i) for i in hosts.elts if isinstance(i, ast.Constant)
    ]
