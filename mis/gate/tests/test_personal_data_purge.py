"""I/O Matrix story 5.10 phần A: `worker-tasks` dọn dữ liệu cá nhân của lượt xe quá
`MIS_GATE_PERSONAL_DATA_RETENTION_DAYS` ngày (`purge_personal_data`, đăng ký tên
`gate_personal_data` qua `common.purges`), và nhật ký, sổ sự kiện, log không có biển số
hay tên tài xế.

Thời gian giả lập bằng `.update(updated_at=..., gated_out_at=...)` (như `make_old` của
`test_photos.py`). `on_commit` (xóa file) chỉ chạy khi gọi qua
`django_capture_on_commit_callbacks(execute=True)`.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.forms.models import model_to_dict
from django.utils import timezone

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.common import worker
from mis.common.roles import Role
from mis.gate import services
from mis.gate.apps import PERSONAL_DATA_PURGE
from mis.gate.models import GatePhoto
from mis.gate.models import LaneAttempt
from mis.gate.models import TruckVisit
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_photos import gate_client
from mis.gate.tests.test_photos import set_status
from mis.gate.tests.test_photos import stored_files
from mis.gate.tests.test_photos import uploaded
from mis.gate.tests.test_photos import visit_code
from mis.gate.tests.test_truck_visit_monitor import DRIVER
from mis.gate.tests.test_truck_visit_monitor import PLATE
from mis.gate.tests.test_truck_visit_monitor import SEAL
from mis.gate.tests.test_truck_visit_monitor import detail_url
from mis.gate.tests.test_truck_visit_monitor import personal_visit

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _limits(settings):
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 30
    settings.MIS_GATE_PHOTO_MAX_BYTES = 10 * 1024 * 1024
    settings.MIS_GATE_PHOTO_MAX_EDGE_PX = 1600
    settings.MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS = 24
    settings.MIS_GATE_PERSONAL_DATA_RETENTION_DAYS = 90


def visit(code: str) -> TruckVisit:
    return TruckVisit.objects.get(code=code)


def gated_out(serial: int, age: timedelta) -> tuple[str, list[int], int]:
    """Lượt có dữ liệu cá nhân và 3 ảnh, đã ra cổng cách đây `age`; `updated_at` cũng
    cũ như vậy."""
    code, confirmed, draft = personal_visit(serial)
    set_status(code, "GATED_OUT")
    TruckVisit.objects.filter(code=code).update(
        plate_no=PLATE,
        driver_name=DRIVER,
        seal_observed=SEAL,
        gated_out_at=timezone.now() - age,
        updated_at=timezone.now() - age,
    )
    return code, confirmed, draft


def purge(django_capture_on_commit_callbacks) -> worker.Purged:
    with django_capture_on_commit_callbacks(execute=True):
        return worker.purge_expired()


def assert_untouched(code: str) -> None:
    row = visit(code)
    assert (row.plate_no, row.driver_name, row.seal_observed) == (PLATE, DRIVER, SEAL)
    assert GatePhoto.objects.filter(truck_visit=row).count() == 3  # noqa: PLR2004


def test_io_purge_after_90_days_removes_photos_files_and_personal_fields(
    private_files_root: Path,
    django_capture_on_commit_callbacks,
):
    old, _, old_draft = gated_out(1, timedelta(days=91))
    kept, _, _ = gated_out(2, timedelta(days=89))
    before = visit(old)
    old_names = set(
        GatePhoto.objects.filter(
            truck_visit=before,
            confirmed_at__isnull=False,
        ).values_list("storage_name", flat=True),
    )
    assert len(old_names) == 2  # noqa: PLR2004
    assert len(stored_files(private_files_root)) == 6  # noqa: PLR2004

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[PERSONAL_DATA_PURGE] == 1
    after = visit(old)
    assert (after.plate_no, after.driver_name, after.seal_observed) == ("", "", "")
    # Ảnh đã xác nhận bị xóa; ảnh nháp vừa chụp còn (hạn riêng của ảnh nháp).
    assert list(
        GatePhoto.objects.filter(truck_visit=after).values_list("pk", flat=True),
    ) == [old_draft]
    # Trạng thái, làn, giờ gate và giờ hoạt động cuối giữ nguyên.
    assert after.status == "GATED_OUT"
    assert (after.lane_in, after.lane_out) == (before.lane_in, before.lane_out)
    assert (after.gated_in_at, after.gated_out_at) == (
        before.gated_in_at,
        before.gated_out_at,
    )
    assert after.updated_at == before.updated_at
    remaining = {
        path.relative_to(private_files_root).as_posix()
        for path in stored_files(private_files_root)
    }
    assert len(remaining) == 4  # noqa: PLR2004
    assert not remaining & old_names
    # Lượt còn hạn (89 ngày) không đổi.
    assert_untouched(kept)


def test_io_long_stuck_gated_in_visit_is_purged(django_capture_on_commit_callbacks):
    code, confirmed, _ = personal_visit()
    TruckVisit.objects.filter(code=code).update(
        updated_at=timezone.now() - timedelta(days=91),
    )
    assert visit(code).gated_out_at is None

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[PERSONAL_DATA_PURGE] == 1
    row = visit(code)
    assert row.status == "GATED_IN"
    assert (row.plate_no, row.driver_name) == ("", "")
    assert row.gated_in_at is not None
    assert not GatePhoto.objects.filter(pk__in=confirmed).exists()


def test_recent_gate_out_wins_over_an_old_updated_at(
    django_capture_on_commit_callbacks,
):
    """`gated_out_at` có giá trị thì so theo nó, không theo `updated_at`."""
    code, _, _ = gated_out(1, timedelta(days=10))
    TruckVisit.objects.filter(code=code).update(
        updated_at=timezone.now() - timedelta(days=200),
    )

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[PERSONAL_DATA_PURGE] == 0
    assert_untouched(code)


def test_purged_visit_is_not_counted_again(django_capture_on_commit_callbacks):
    gated_out(1, timedelta(days=91))
    old_plain = visit_code(2)
    TruckVisit.objects.filter(code=old_plain).update(
        updated_at=timezone.now() - timedelta(days=200),
    )

    first = purge(django_capture_on_commit_callbacks)
    second = purge(django_capture_on_commit_callbacks)

    # Lượt cũ không có dữ liệu cá nhân nào không được đếm.
    assert first.registered[PERSONAL_DATA_PURGE] == 1
    assert second.registered[PERSONAL_DATA_PURGE] == 0


def test_purge_follows_the_retention_setting(
    settings,
    django_capture_on_commit_callbacks,
):
    settings.MIS_GATE_PERSONAL_DATA_RETENTION_DAYS = 120
    code, _, _ = gated_out(1, timedelta(days=91))

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[PERSONAL_DATA_PURGE] == 0
    assert_untouched(code)


def test_purge_takes_one_batch_per_run(monkeypatch, django_capture_on_commit_callbacks):
    monkeypatch.setattr(services, "PERSONAL_DATA_PURGE_BATCH", 2)
    codes = [visit_code(serial) for serial in (1, 2, 3)]
    TruckVisit.objects.filter(code__in=codes).update(
        plate_no=PLATE,
        updated_at=timezone.now() - timedelta(days=100),
    )

    first = purge(django_capture_on_commit_callbacks)
    second = purge(django_capture_on_commit_callbacks)

    assert first.registered[PERSONAL_DATA_PURGE] == 2  # noqa: PLR2004
    assert second.registered[PERSONAL_DATA_PURGE] == 1
    assert not TruckVisit.objects.exclude(plate_no="").exists()


def test_purge_outside_a_transaction_is_an_error():
    with pytest.raises(AssertionError, match="transaction"):
        services.purge_personal_data()


def test_purge_keeps_lane_attempts(django_capture_on_commit_callbacks):
    code, _, _ = gated_out(1, timedelta(days=91))
    LaneAttempt.objects.create(
        truck_visit=visit(code),
        lane="OUT-1",
        kind="HELD",
        status="RESOLVED",
        closed_at=timezone.now(),
    )

    purge(django_capture_on_commit_callbacks)

    assert LaneAttempt.objects.filter(truck_visit=visit(code)).count() == 1


def test_personal_data_never_reaches_audit_events_or_logs(
    caplog,
    django_capture_on_commit_callbacks,
):
    """Mở chi tiết (Điều độ/Quản trị, đầy đủ) rồi dọn: AuditEntry, OperationEvent và
    log không có biển số, tên tài xế."""
    caplog.set_level(logging.DEBUG)
    code, _, _ = gated_out(1, timedelta(days=91))
    before = AuditEntry.objects.order_by("-pk").values_list("pk", flat=True).first()
    response = client_for(Role.DISPATCHER_ADMIN).get(detail_url(code))
    assert response.json()["plate_no"] == PLATE

    purge(django_capture_on_commit_callbacks)

    entries = list(AuditEntry.objects.filter(pk__gt=before or 0))
    assert [entry.action for entry in entries] == [
        services.ACTION_TRUCK_VISIT_VIEW_FULL,
    ]
    dumps = [
        json.dumps(model_to_dict(row), default=str, ensure_ascii=False)
        for row in [*entries, *OperationEvent.objects.all()]
    ]
    dumps.append(caplog.text)
    for text in dumps:
        for secret in (PLATE, DRIVER, "Tấn Dũng", SEAL):
            assert secret not in text, text


def test_old_visit_keeps_a_fresh_unconfirmed_photo(django_capture_on_commit_callbacks):
    """Xe của lượt cũ đang ở làn với ảnh vừa chụp (chưa xác nhận): dọn dữ liệu cá nhân
    không xóa ảnh nháp, xác nhận gate-in/gate-out sau đó vẫn có ảnh."""
    code = visit_code()
    draft = uploaded(gate_client(), code)["id"]
    TruckVisit.objects.filter(code=code).update(
        plate_no=PLATE,
        updated_at=timezone.now() - timedelta(days=100),
    )

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[PERSONAL_DATA_PURGE] == 1
    assert visit(code).plate_no == ""
    assert GatePhoto.objects.filter(pk=draft, confirmed_at__isnull=True).exists()


def test_visit_with_only_drafts_is_not_selected(django_capture_on_commit_callbacks):
    code = visit_code()
    draft = uploaded(gate_client(), code)["id"]
    TruckVisit.objects.filter(code=code).update(
        updated_at=timezone.now() - timedelta(days=100),
    )

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[PERSONAL_DATA_PURGE] == 0
    assert GatePhoto.objects.filter(pk=draft).exists()


def test_visit_with_only_a_seal_is_purged(django_capture_on_commit_callbacks):
    code = visit_code()
    TruckVisit.objects.filter(code=code).update(
        seal_observed=SEAL,
        updated_at=timezone.now() - timedelta(days=100),
    )

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[PERSONAL_DATA_PURGE] == 1
    assert visit(code).seal_observed == ""


def test_visit_with_only_confirmed_photos_is_purged(django_capture_on_commit_callbacks):
    code = visit_code()
    photo_id = uploaded(gate_client(), code)["id"]
    GatePhoto.objects.filter(pk=photo_id).update(confirmed_at=timezone.now())
    TruckVisit.objects.filter(code=code).update(
        updated_at=timezone.now() - timedelta(days=100),
    )
    assert visit(code).plate_no == ""

    purged = purge(django_capture_on_commit_callbacks)

    assert purged.registered[PERSONAL_DATA_PURGE] == 1
    assert not GatePhoto.objects.filter(pk=photo_id).exists()


@pytest.mark.parametrize("days", [0, -1, "90", 1.5, True, None])
def test_a_bad_retention_setting_purges_nothing(settings, days):
    settings.MIS_GATE_PERSONAL_DATA_RETENTION_DAYS = days
    code, _, _ = gated_out(1, timedelta(days=91))

    with (
        pytest.raises(ImproperlyConfigured, match="RETENTION_DAYS"),
        transaction.atomic(),
    ):
        services.purge_personal_data()

    assert_untouched(code)


def test_locked_visits_are_skipped_not_waited_for(django_capture_on_commit_callbacks):
    """Lượt đang bị khóa (vd. đang gate-out) thì `SKIP LOCKED` bỏ qua: không chờ, không
    đổi gì."""
    code, _, _ = gated_out(1, timedelta(days=91))
    calls: list[int] = []
    real = TruckVisit.objects.select_for_update

    def skip_everything(**kwargs):
        calls.append(1)
        assert kwargs == {"skip_locked": True}
        return real(**kwargs).none()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(TruckVisit.objects, "select_for_update", skip_everything)
        purged = purge(django_capture_on_commit_callbacks)

    assert calls == [1]
    assert purged.registered[PERSONAL_DATA_PURGE] == 0
    assert_untouched(code)
