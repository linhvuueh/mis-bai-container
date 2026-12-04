"""`GET /api/health` (story 2.10 phần A, AD-12): tuổi heartbeat của mỗi worker trong
`MIS_EXPECTED_WORKERS`. 200 khi mọi worker còn tươi; 503 (cùng body) khi có worker chưa
từng ghi heartbeat hoặc heartbeat cũ hơn `MIS_WORKER_STALE_SECONDS`.

Công khai; quyền và cờ bắt đổi mật khẩu được phủ ở `test_permissions.py` và
`test_password_change_middleware.py`.

Các test cơ chế dùng một worker (`worker-tasks`); test có nhiều worker tự đặt
`MIS_EXPECTED_WORKERS`. Danh sách mặc định (gồm `worker-realtime`, story 5.2 phần B)
kiểm ở `test_tasks.py`.
"""

from __future__ import annotations

from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.utils import timezone

from mis.common import worker
from mis.common.models import WorkerHeartbeat

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

URL = "/api/health"


@pytest.fixture(autouse=True)
def _one_worker(settings):
    settings.MIS_EXPECTED_WORKERS = ("worker-tasks",)


def beat(instance: str, age: timedelta, name: str = "worker-tasks") -> None:
    WorkerHeartbeat.objects.create(
        instance=instance,
        name=name,
        beat_at=timezone.now() - age,
    )


def test_no_heartbeat_is_503_stale(client: Client):
    response = client.get(URL)

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    body = response.json()
    assert set(body) == {"status", "server_now", "workers"}
    assert body["status"] == "STALE"
    assert body["workers"] == [
        {
            "name": "worker-tasks",
            "last_beat_at": None,
            "age_seconds": None,
            "stale": True,
        },
    ]
    server_now = datetime.fromisoformat(body["server_now"])
    assert abs(server_now - timezone.now()) < timedelta(seconds=5)


def test_fresh_heartbeat_is_200(client: Client):
    beat("worker-tasks@may:1", timedelta(seconds=5))

    response = client.get(URL)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["status"] == "OK"
    [entry] = body["workers"]
    assert entry["name"] == "worker-tasks"
    assert entry["stale"] is False
    assert 4 <= entry["age_seconds"] < 15  # noqa: PLR2004
    assert entry["last_beat_at"] is not None


def test_heartbeat_older_than_threshold_is_503_stale(client: Client):
    beat("worker-tasks@may:1", timedelta(seconds=90))

    response = client.get(URL)

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    body = response.json()
    assert body["status"] == "STALE"
    [entry] = body["workers"]
    assert entry["stale"] is True
    assert 89 <= entry["age_seconds"] < 95  # noqa: PLR2004


def test_newest_heartbeat_of_a_name_wins(client: Client):
    """Nhiều tiến trình cùng tên (hai bản worker-tasks, hoặc dòng của tiến trình cũ chưa
    bị dọn): lấy heartbeat mới nhất."""
    beat("worker-tasks@cu:1", timedelta(minutes=30))
    beat("worker-tasks@moi:2", timedelta(seconds=3))

    response = client.get(URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["workers"][0]["age_seconds"] < 10  # noqa: PLR2004


def test_only_expected_workers_are_reported_and_each_must_be_fresh(
    client: Client,
    settings,
):
    settings.MIS_EXPECTED_WORKERS = ("worker-tasks", "worker-realtime")
    beat("worker-tasks@may:1", timedelta(seconds=2))
    beat("worker-la@may:3", timedelta(seconds=1), name="worker-la")

    response = client.get(URL)

    assert response.status_code == HTTPStatus.SERVICE_UNAVAILABLE
    workers = response.json()["workers"]
    assert [entry["name"] for entry in workers] == ["worker-tasks", "worker-realtime"]
    assert [entry["stale"] for entry in workers] == [False, True]


def test_threshold_comes_from_settings(client: Client, settings):
    settings.MIS_WORKER_STALE_SECONDS = 120
    beat("worker-tasks@may:1", timedelta(seconds=90))

    assert client.get(URL).status_code == HTTPStatus.OK


def test_heartbeat_written_by_the_worker_makes_health_ok(client: Client):
    worker.beat("worker-tasks", worker.instance_name("worker-tasks"))

    response = client.get(URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["workers"][0]["age_seconds"] < 15  # noqa: PLR2004


def test_health_sets_no_session_cookie(client: Client):
    response = client.get(URL)

    assert "sessionid" not in response.cookies


def test_health_operation_id_and_both_statuses_are_in_the_schema():
    from config.api import api  # noqa: PLC0415

    operation = api.get_openapi_schema()["paths"]["/api/health"]["get"]

    assert operation["operationId"] == "get_health"
    assert {int(code) for code in operation["responses"]} >= {200, 503}
