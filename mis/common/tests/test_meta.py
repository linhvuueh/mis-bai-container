from __future__ import annotations

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

META_URL = "/api/meta"


def test_meta_anonymous_returns_runtime_config(client: Client):
    before = datetime.now(UTC)
    response = client.get(META_URL)
    after = datetime.now(UTC)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert set(body) == {
        "server_now",
        "session_idle_timeout_seconds",
        "session_expiry_warning_seconds",
        "session_heartbeat_interval_seconds",
        "password_min_length",
        "cutoff_warning_hours",
        "import_max_rows",
        "import_max_bytes",
        "max_vgm_kg",
        "transaction_max_days_ahead",
        "job_deadline_single_seconds",
        "job_deadline_reshuffle_seconds",
        "job_deadline_vessel_batch_seconds",
        "gate_photo_max_bytes",
        "gate_personal_data_retention_days",
        "gate_photo_unconfirmed_ttl_hours",
        "support_phone",
        "support_email",
        "support_contact_assumed",
        "cabin_undo_seconds",
        "gate_undo_seconds",
    }
    assert body["session_idle_timeout_seconds"] == 1800  # noqa: PLR2004
    assert body["session_expiry_warning_seconds"] == 120  # noqa: PLR2004
    assert body["session_heartbeat_interval_seconds"] == 60  # noqa: PLR2004
    assert body["password_min_length"] == 10  # noqa: PLR2004
    # Story 2.3: cut-off còn ≤ 6 giờ thì D4 cảnh báo [GIẢ ĐỊNH].
    assert body["cutoff_warning_hours"] == 6  # noqa: PLR2004
    # Story 2.10 phần B: file import tối đa 5.000 dòng / 5 MB.
    assert body["import_max_rows"] == 5000  # noqa: PLR2004
    assert body["import_max_bytes"] == 5 * 1024 * 1024
    # Story 3.1 phần A: ngưỡng VGM 30.480 kg, ngày dự kiến tới hôm nay + 30 [GIẢ ĐỊNH].
    assert body["max_vgm_kg"] == 30480  # noqa: PLR2004
    assert body["transaction_max_days_ahead"] == 30  # noqa: PLR2004
    # Story 5.2 phần A: hạn job SINGLE/RESHUFFLE 5 giây, VESSEL_BATCH 120 giây.
    assert body["job_deadline_single_seconds"] == 5  # noqa: PLR2004
    assert body["job_deadline_reshuffle_seconds"] == 5  # noqa: PLR2004
    assert body["job_deadline_vessel_batch_seconds"] == 120  # noqa: PLR2004
    # Story 5.3 phần A: ảnh gate tối đa 10 MB.
    assert body["gate_photo_max_bytes"] == 10 * 1024 * 1024
    # Trang "Chính sách dữ liệu cá nhân": dữ liệu cá nhân của lượt xe giữ 90 ngày, ảnh
    # chưa xác nhận 24 giờ (story 5.10 phần A).
    assert body["gate_personal_data_retention_days"] == 90  # noqa: PLR2004
    assert body["gate_photo_unconfirmed_ttl_hours"] == 24  # noqa: PLR2004
    # Kênh hỗ trợ đến từ env của máy chạy test (bản local có giá trị giả định): chỉ kiểm
    # kiểu ở đây, giá trị kiểm ở test đặt setting bên dưới.
    assert body["support_phone"] is None or isinstance(body["support_phone"], str)
    assert body["support_email"] is None or isinstance(body["support_email"], str)
    assert isinstance(body["support_contact_assumed"], bool)
    # Story 4.11: nút Hoàn tác ở cabin hiện 5 giây.
    assert body["cabin_undo_seconds"] == 5  # noqa: PLR2004
    # Story 5.11: nút Hoàn tác ở G3 hiện 5 giây.
    assert body["gate_undo_seconds"] == 5  # noqa: PLR2004

    server_now = datetime.fromisoformat(body["server_now"])
    assert server_now.tzinfo is not None
    assert before - timedelta(seconds=1) <= server_now <= after + timedelta(seconds=1)


def test_meta_sets_no_session_cookie(client: Client):
    response = client.get(META_URL)

    assert response.status_code == HTTPStatus.OK
    assert "sessionid" not in response.cookies


def test_meta_reads_thresholds_from_settings(client: Client, settings):
    settings.SESSION_IDLE_TIMEOUT_SECONDS = 600
    settings.SESSION_EXPIRY_WARNING_SECONDS = 30
    settings.SESSION_HEARTBEAT_INTERVAL_SECONDS = 15
    settings.PASSWORD_MIN_LENGTH = 12
    settings.MIS_CUTOFF_WARNING_HOURS = 3
    settings.MIS_IMPORT_MAX_ROWS = 100
    settings.MIS_IMPORT_MAX_BYTES = 2048
    settings.MIS_MAX_VGM_KG = 25000
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 7
    settings.MIS_JOB_DEADLINE_SINGLE_SECONDS = 8
    settings.MIS_JOB_DEADLINE_RESHUFFLE_SECONDS = 9
    settings.MIS_JOB_DEADLINE_VESSEL_BATCH_SECONDS = 300
    settings.MIS_GATE_PHOTO_MAX_BYTES = 4096
    settings.MIS_GATE_PERSONAL_DATA_RETENTION_DAYS = 30
    settings.MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS = 12
    settings.MIS_SUPPORT_PHONE = "0900 000 000"
    settings.MIS_SUPPORT_EMAIL = "hotro@example.com"
    settings.MIS_SUPPORT_CONTACT_ASSUMED = False
    settings.MIS_CABIN_UNDO_SECONDS = 7
    settings.MIS_GATE_UNDO_SECONDS = 4

    body = client.get(META_URL).json()

    assert body["session_idle_timeout_seconds"] == 600  # noqa: PLR2004
    assert body["session_expiry_warning_seconds"] == 30  # noqa: PLR2004
    assert body["session_heartbeat_interval_seconds"] == 15  # noqa: PLR2004
    assert body["password_min_length"] == 12  # noqa: PLR2004
    assert body["cutoff_warning_hours"] == 3  # noqa: PLR2004
    assert body["import_max_rows"] == 100  # noqa: PLR2004
    assert body["import_max_bytes"] == 2048  # noqa: PLR2004
    assert body["max_vgm_kg"] == 25000  # noqa: PLR2004
    assert body["transaction_max_days_ahead"] == 7  # noqa: PLR2004
    assert body["job_deadline_single_seconds"] == 8  # noqa: PLR2004
    assert body["job_deadline_reshuffle_seconds"] == 9  # noqa: PLR2004
    assert body["job_deadline_vessel_batch_seconds"] == 300  # noqa: PLR2004
    assert body["gate_photo_max_bytes"] == 4096  # noqa: PLR2004
    assert body["gate_personal_data_retention_days"] == 30  # noqa: PLR2004
    assert body["gate_photo_unconfirmed_ttl_hours"] == 12  # noqa: PLR2004
    assert body["support_phone"] == "0900 000 000"
    assert body["support_email"] == "hotro@example.com"
    assert body["support_contact_assumed"] is False
    assert body["cabin_undo_seconds"] == 7  # noqa: PLR2004
    assert body["gate_undo_seconds"] == 4  # noqa: PLR2004


@pytest.mark.parametrize("blank", ["", "   ", None])
def test_meta_blank_support_contact_is_null(client: Client, settings, blank):
    """Biến hỗ trợ rỗng (hoặc chỉ có khoảng trắng): meta trả null, màn chỉ ghi "liên hệ
    bộ phận Điều độ của cảng"."""
    settings.MIS_SUPPORT_PHONE = blank
    settings.MIS_SUPPORT_EMAIL = blank

    body = client.get(META_URL).json()

    assert body["support_phone"] is None
    assert body["support_email"] is None


def test_password_validators_are_only_the_min_length_shown_on_screen(settings):
    """Luật hiện trên màn hình là đủ luật thật: chỉ một validator độ dài tối thiểu."""
    assert settings.AUTH_PASSWORD_VALIDATORS == [
        {
            "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
            "OPTIONS": {"min_length": settings.PASSWORD_MIN_LENGTH},
        },
    ]
    assert settings.PASSWORD_MIN_LENGTH == 10  # noqa: PLR2004


def test_meta_operation_id_is_get_meta():
    from config.api import api  # noqa: PLC0415

    schema = api.get_openapi_schema()

    assert schema["paths"]["/api/meta"]["get"]["operationId"] == "get_meta"
