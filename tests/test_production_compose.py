"""Stack production trên laptop + Cloudflare quick tunnel (story 10.1), sao lưu, uptime,
log (story 10.3).

Đọc docker-compose.production.yml, traefik.yml, frontend/index.html và .gitignore; không
chạy docker. PyYAML khai báo trong nhóm `dev` của pyproject.toml.
"""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import importlib.util
import json
import re
from datetime import UTC
from datetime import datetime
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "docker-compose.production.yml"
TRAEFIK_FILE = ROOT / "compose" / "production" / "traefik" / "traefik.yml"
INDEX_HTML = ROOT / "frontend" / "index.html"
GITIGNORE = ROOT / ".gitignore"
DOCKERIGNORE = ROOT / ".dockerignore"
UPTIME_SCRIPT = ROOT / "compose" / "production" / "uptime" / "uptime.py"
BACKUP_MOUNT = "${MIS_PROD_BACKUP_DIR:-./.prod-backups}:/backups"

DJANGO_ENV = "./.envs/.production/.django"
POSTGRES_ENV = "./.envs/.production/.postgres"
SERVICES = (
    "postgres",
    "django",
    "worker-tasks",
    "worker-realtime",
    "spa",
    "traefik",
    "cloudflared",
    "backup",
    "uptime",
)
DJANGO_SERVICES = ("django", "worker-tasks", "worker-realtime")
HEALTHCHECKED = ("postgres", "django", "spa", "traefik")
PRIVATE_FILES_PATH = "/private_files"
SECURITY_HEADERS = (
    "Strict-Transport-Security",
    "X-Content-Type-Options",
    "X-Frame-Options",
    "Referrer-Policy",
    "Permissions-Policy",
    "Cross-Origin-Opener-Policy",
    "Content-Security-Policy",
)


def _compose() -> dict:
    return yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))


def _services() -> dict:
    return _compose()["services"]


def _traefik() -> dict:
    return yaml.safe_load(TRAEFIK_FILE.read_text(encoding="utf-8"))


def _env_file_entries(service: dict) -> list[dict]:
    raw = service.get("env_file", [])
    if isinstance(raw, str):
        raw = [raw]
    return [{"path": item} if isinstance(item, str) else item for item in raw]


def test_project_is_separate_from_the_dev_stack():
    compose = _compose()

    assert compose["name"] == "mis_prod"
    images = [s["image"] for s in compose["services"].values() if "image" in s]
    built = [s["image"] for s in compose["services"].values() if "build" in s]
    assert all(image.startswith("mis_prod_") for image in built)
    assert not any(
        image.startswith(("mis_local_", "mis_production_")) for image in images
    )


def test_all_services_are_present():
    assert set(_services()) == set(SERVICES)


@pytest.mark.parametrize("service_name", SERVICES)
def test_service_restarts_unless_stopped(service_name):
    assert _services()[service_name]["restart"] == "unless-stopped"


@pytest.mark.parametrize("service_name", HEALTHCHECKED)
def test_service_has_a_healthcheck(service_name):
    assert _services()[service_name]["healthcheck"]["test"]


def test_only_traefik_publishes_a_port_and_only_on_loopback():
    published = {
        name: service["ports"]
        for name, service in _services().items()
        if service.get("ports")
    }

    assert list(published) == ["traefik"]
    for entry in published["traefik"]:
        assert isinstance(entry, str)
        assert entry.startswith("127.0.0.1:"), entry
        assert entry == "127.0.0.1:${MIS_PROD_LOCAL_PORT:-8090}:8080"
    assert all("expose" not in s for s in _services().values())
    assert all(s.get("network_mode") != "host" for s in _services().values())


@pytest.mark.parametrize(
    ("service_name", "expected_paths"),
    [
        ("django", [DJANGO_ENV, POSTGRES_ENV]),
        ("worker-tasks", [DJANGO_ENV, POSTGRES_ENV]),
        ("worker-realtime", [DJANGO_ENV, POSTGRES_ENV]),
        ("postgres", [POSTGRES_ENV]),
        ("backup", [POSTGRES_ENV]),
    ],
)
def test_service_reads_required_production_env_files(service_name, expected_paths):
    entries = _env_file_entries(_services()[service_name])

    assert [entry["path"] for entry in entries] == expected_paths
    assert all(entry.get("required", True) is True for entry in entries)


@pytest.mark.parametrize("service_name", DJANGO_SERVICES)
def test_django_services_mount_the_private_files_volume(service_name):
    compose = _compose()
    mounts = [
        entry.split(":")[:2]
        for entry in compose["services"][service_name]["volumes"]
        if isinstance(entry, str)
    ]

    assert ["private_files", PRIVATE_FILES_PATH] in mounts
    assert "private_files" in compose["volumes"]


def test_cloudflared_is_pinned_and_points_at_traefik():
    service = _services()["cloudflared"]

    assert re.fullmatch(
        r"docker\.io/cloudflare/cloudflared:\d{4}\.\d+\.\d+",
        service["image"],
    )
    assert service["command"] == [
        "tunnel",
        "--no-autoupdate",
        "--metrics",
        "0.0.0.0:2000",
        "--url",
        "http://traefik:80",
    ]


def test_traefik_routes_only_api_and_static_to_django():
    routers = _traefik()["http"]["routers"]
    to_django = {name: r for name, r in routers.items() if r["service"] == "django"}

    assert to_django
    for router in to_django.values():
        assert router["rule"] == "PathPrefix(`/api/`) || PathPrefix(`/static/`)"
    for router in routers.values():
        assert "admin" not in router["rule"].lower()
        assert "security-headers" in router["middlewares"]
    assert {r["service"] for r in routers.values()} == {"django", "spa"}


def test_traefik_sets_proto_and_client_ip_per_entrypoint():
    traefik = _traefik()
    middlewares = traefik["http"]["middlewares"]
    tunnel = middlewares["tunnel-proxy"]["headers"]["customRequestHeaders"]
    local = middlewares["local-proxy"]["headers"]["customRequestHeaders"]

    assert tunnel == {"X-Forwarded-Proto": "https"}
    assert local == {"X-Forwarded-Proto": "https", "CF-Connecting-IP": "127.0.0.1"}
    for router in traefik["http"]["routers"].values():
        [entrypoint] = router["entryPoints"]
        expected = "tunnel-proxy" if entrypoint == "web" else "local-proxy"
        assert expected in router["middlewares"]
    assert "certificatesResolvers" not in traefik
    assert traefik["entryPoints"]["web"]["address"] == ":80"
    assert traefik["entryPoints"]["local"]["address"] == ":8080"


def _security_headers() -> dict:
    return _traefik()["http"]["middlewares"]["security-headers"]["headers"][
        "customResponseHeaders"
    ]


def test_security_headers_are_set_once_for_every_route():
    headers = _security_headers()

    assert set(SECURITY_HEADERS) <= set(headers)
    hsts = headers["Strict-Transport-Security"].lower()
    assert "max-age=" in hsts
    assert "preload" not in hsts
    assert "includesubdomains" not in hsts
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert headers["Cross-Origin-Opener-Policy"] == "same-origin"


def _inline_script_hashes() -> list[str]:
    # Bản build chuẩn hóa index.html về LF (compose/production/spa/Dockerfile).
    html = INDEX_HTML.read_text(encoding="utf-8").replace("\r\n", "\n")
    scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL)
    return [
        "'sha256-"
        + base64.b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode()
        + "'"
        for s in scripts
    ]


def _csp_directives() -> dict[str, list[str]]:
    policy = _security_headers()["Content-Security-Policy"]
    directives = {}
    for part in policy.split(";"):
        if not part.strip():
            continue
        name, *values = part.split()
        directives[name] = values
    return directives


def test_csp_allows_the_inline_theme_script_by_hash():
    hashes = _inline_script_hashes()
    directives = _csp_directives()

    assert hashes, "frontend/index.html không còn script inline: bỏ hash khỏi CSP"
    assert directives["default-src"] == ["'self'"]
    script_src = directives["script-src"]
    assert "'unsafe-inline'" not in script_src
    assert sorted(v for v in script_src if v.startswith("'sha256-")) == sorted(hashes)
    assert "'unsafe-inline'" in directives["style-src"]
    assert directives["frame-ancestors"] == ["'none'"]


ENV_EXAMPLES = (
    ".envs/.production/.django.example",
    ".envs/.production/.postgres.example",
)


@pytest.mark.parametrize("path", ENV_EXAMPLES)
def test_production_env_example_exists(path):
    assert (ROOT / path).is_file()


def test_production_examples_list_the_required_variables():
    django = (ROOT / ENV_EXAMPLES[0]).read_text(encoding="utf-8")
    postgres = (ROOT / ENV_EXAMPLES[1]).read_text(encoding="utf-8")

    for key in (
        "DJANGO_SETTINGS_MODULE",
        "DJANGO_SECRET_KEY",
        "DJANGO_ADMIN_URL",
        "MIS_ROOT_USERNAME",
        "MIS_ROOT_PASSWORD",
        "MIS_DEMO_PASSWORD",
        "WEB_CONCURRENCY",
        "GUNICORN_THREADS",
        "GUNICORN_TIMEOUT",
    ):
        assert re.search(rf"^{key}=", django, flags=re.MULTILINE), key
    for key in (
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_APP_USER",
        "POSTGRES_APP_PASSWORD",
    ):
        assert re.search(rf"^{key}=", postgres, flags=re.MULTILINE), key


def _ignored(path: str) -> bool:
    """Áp các mẫu .gitignore dạng đơn giản (`*`, `!`, `/` cuối) theo thứ tự; mẫu sau
    thắng.

    Đủ cho các dòng `.envs/...` của repo; không phải bộ khớp gitignore đầy đủ.
    """
    ignored = False
    for raw in GITIGNORE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or not line.startswith(("!.envs", ".envs")):
            continue
        negate = line.startswith("!")
        pattern = line.removeprefix("!").rstrip("/")
        parts = path.split("/")
        prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
        if any(fnmatch.fnmatchcase(prefix, pattern) for prefix in prefixes):
            ignored = not negate
    return ignored


@pytest.mark.parametrize(
    "path",
    [".envs/.production/.django", ".envs/.production/.postgres"],
)
def test_real_production_env_files_are_ignored(path):
    assert _ignored(path)


@pytest.mark.parametrize("path", ENV_EXAMPLES)
def test_production_env_examples_are_not_ignored(path):
    assert not _ignored(path)


# Story 10.3: sao lưu, uptime, log.


@pytest.mark.parametrize("service_name", SERVICES)
def test_service_logs_are_size_limited(service_name):
    logging = _services()[service_name]["logging"]

    assert logging["driver"] == "json-file"
    assert logging["options"] == {"max-size": "10m", "max-file": "5"}


def _mounts(service_name: str) -> list[str]:
    return [m for m in _services()[service_name]["volumes"] if isinstance(m, str)]


def test_backups_go_to_a_host_directory_shared_by_postgres_and_backup():
    compose = _compose()

    assert BACKUP_MOUNT in _mounts("postgres")
    assert BACKUP_MOUNT in _mounts("backup")
    assert "postgres_data_backups" not in compose["volumes"]


def test_backup_service_reads_private_files_and_its_script_read_only():
    service = _services()["backup"]
    mounts = _mounts("backup")

    assert service["image"] == "mis_prod_postgres"
    assert service["pull_policy"] == "never"
    assert "private_files:/private_files:ro" in mounts
    assert (
        "./compose/production/postgres/backup-loop:/usr/local/bin/backup-loop:ro"
        in mounts
    )
    assert (ROOT / "compose" / "production" / "postgres" / "backup-loop").is_file()
    assert service["command"] == ["bash", "/usr/local/bin/backup-loop"]
    assert "ports" not in service


def test_uptime_service_writes_to_the_status_directory_only():
    service = _services()["uptime"]

    assert service["image"] == "mis_prod_django"
    assert service["pull_policy"] == "never"
    assert _mounts("uptime") == ["./.prod-status:/status"]
    assert service["command"] == [
        "python",
        "/app/compose/production/uptime/uptime.py",
    ]
    assert "ports" not in service
    assert "env_file" not in service


@pytest.mark.parametrize(
    "path",
    [".prod-backups/", ".prod-status/", "docs/security/raw/"],
)
def test_backup_status_and_raw_scan_dirs_are_ignored(path):
    for ignore_file in (GITIGNORE, DOCKERIGNORE):
        lines = ignore_file.read_text(encoding="utf-8").splitlines()
        assert path in (line.strip() for line in lines), (ignore_file.name, path)


def _uptime_module():
    spec = importlib.util.spec_from_file_location("uptime", UPTIME_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PUBLIC_URL = "https://vi-du.trycloudflare.com"


def _uptime_line(time: str, internal, public, url: str | None = PUBLIC_URL) -> str:
    return json.dumps(
        {
            "time": time,
            "internal_status": internal,
            "public_url": url,
            "public_status": public,
        },
    )


def test_uptime_summary_counts_only_the_window_and_skips_broken_lines():
    uptime = _uptime_module()
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    line = _uptime_line

    lines = [
        line("2026-12-18T10:59:00+00:00", 200, 200),  # ngoài cửa sổ 1 giờ
        line("2026-12-18T11:01:00+00:00", 200, 200),
        line("2026-12-18T11:02:00+00:00", 200, None),
        line("2026-12-18T11:03:00+00:00", 503, 503),
        line("2026-12-18T11:04:00+00:00", 200, 200),
        '{"time": "2026-12-18T11:05',  # dòng ghi dở
    ]

    result = uptime.summarize(lines, 1, now)

    assert {
        key: result[key]
        for key in ("checks", "internal_ok", "public_ok", "internal_pct", "public_pct")
    } == {
        "checks": 4,
        "internal_ok": 3,
        "public_ok": 2,
        "internal_pct": 75.0,
        "public_pct": 50.0,
    }
    assert result["first"] == "2026-12-18T11:01:00+00:00"
    assert result["last"] == "2026-12-18T11:04:00+00:00"


def test_uptime_summary_treats_naive_timestamps_as_utc():
    uptime = _uptime_module()
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    lines = [
        _uptime_line("2026-12-18T11:30:00", 200, 200),  # trong cửa sổ
        _uptime_line("2026-12-18T09:00:00", 200, 200),  # ngoài cửa sổ
    ]

    result = uptime.summarize(lines, 1, now)

    assert result["checks"] == 1
    assert result["first"] == "2026-12-18T11:30:00+00:00"


def test_uptime_summary_excludes_checks_without_a_public_url_from_public_rate():
    uptime = _uptime_module()
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    lines = [
        _uptime_line("2026-12-18T11:01:00+00:00", 200, None, url=None),
        _uptime_line("2026-12-18T11:02:00+00:00", 200, None, url=None),
        _uptime_line("2026-12-18T11:03:00+00:00", 200, 200),
        _uptime_line("2026-12-18T11:04:00+00:00", 200, 530),
    ]

    result = uptime.summarize(lines, 1, now)

    assert result["checks"] == len(lines)
    assert result["public_unknown"] == len(lines) - 2
    assert result["public_known"] == len(lines) - 2
    assert result["public_ok"] == 1
    assert result["public_pct"] == 50.0  # noqa: PLR2004


@pytest.mark.parametrize("hours", ["0", "-1", "nan", "inf", "abc"])
def test_uptime_report_rejects_bad_hours(hours, capsys):
    uptime = _uptime_module()

    assert uptime.main(["report", hours]) == 2  # noqa: PLR2004
    assert "Dùng:" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, 60), ("", 60), ("0", 1), ("-5", 1), ("abc", 60), ("30", 30)],
)
def test_uptime_interval_falls_back_on_bad_values(raw, expected):
    assert _uptime_module()._interval_seconds(raw) == expected  # noqa: SLF001


def test_uptime_reads_the_metrics_port_cloudflared_listens_on():
    uptime = _uptime_module()
    command = _services()["cloudflared"]["command"]
    metrics = command[command.index("--metrics") + 1]
    metrics_port = metrics.rsplit(":", 1)[1]

    match = re.fullmatch(
        r"http://cloudflared:(\d+)/quicktunnel",
        uptime.QUICKTUNNEL_URL,
    )
    assert match, uptime.QUICKTUNNEL_URL
    assert match.group(1) == metrics_port


def test_uptime_summary_of_an_empty_window_has_no_percentages():
    uptime = _uptime_module()

    result = uptime.summarize([], 24, datetime(2026, 12, 18, tzinfo=UTC))

    assert result["checks"] == 0
    assert result["internal_pct"] is None
