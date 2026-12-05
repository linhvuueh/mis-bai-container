"""I/O Matrix story 5.3 phần A: ảnh gate và kho file riêng.

`POST /api/gate/truck-visits/{code}/photos` (`upload_gate_photo`), `GET` cùng đường dẫn
(`list_gate_photos`), `GET /api/gate/photos/{id}/file` (`download_gate_photo`),
`DELETE /api/gate/photos/{id}` (`delete_gate_photo`), và việc dọn ảnh chưa xác nhận của
`worker-tasks` (`purge_expired`).

Kho riêng (`STORAGES["private"]`) trỏ về một thư mục tạm của mỗi test (fixture
`private_files_root` ở `mis/conftest.py`). Test chạy trong transaction của pytest-django
nên `on_commit` chỉ chạy khi gọi qua `django_capture_on_commit_callbacks`.
"""

from __future__ import annotations

import io
import json
from datetime import timedelta
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.utils import timezone
from PIL import Image

from mis.audit.models import AuditEntry
from mis.common import worker
from mis.common.roles import Role
from mis.gate import services
from mis.gate.apps import PHOTO_PURGE
from mis.gate.models import GatePhoto
from mis.gate.models import TruckVisit
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_api import logged_in
from mis.gate.tests.test_approve_reject import import_pickup
from mis.gate.tests.test_photo_rules import camera_jpeg
from mis.gate.tests.test_truck_visits import approved_code
from mis.identity.tests.factories import UserFactory
from mis.operations.models import WorkOrder

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

PHOTO_FIELDS = {
    "id",
    "truck_visit_code",
    "source",
    "captured_at",
    "confirmed",
    "width",
    "height",
    "size_bytes",
}
AUDIT_KEYS = {"photo_id", "truck_visit", "source"}
NOT_ALLOWED = (Role.MANAGER, Role.CUSTOMER, Role.RTG_OPERATOR)
PDF = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"


@pytest.fixture(autouse=True)
def _limits(settings):
    settings.MIS_MAX_VGM_KG = 30_480
    settings.MIS_TRANSACTION_MAX_DAYS_AHEAD = 30
    settings.MIS_GATE_PHOTO_MAX_BYTES = 10 * 1024 * 1024
    settings.MIS_GATE_PHOTO_MAX_EDGE_PX = 1600
    settings.MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS = 24


@pytest.fixture(scope="module")
def big_photo() -> bytes:
    """JPEG 4000x3000 có EXIF GPS (dựng một lần cho cả module)."""
    return camera_jpeg()


def small_photo() -> bytes:
    return camera_jpeg((800, 600))


def visit_code(serial: int = 1) -> str:
    """Một lượt xe APPROVED (lấy hàng nhập) mới; trả mã `LX-`."""
    return approved_code(import_pickup(serial)[1])


def set_status(code: str, status: str) -> None:
    """Đổi thẳng trạng thái lượt; lượt đã vào cổng thì kèm giờ vào cổng và làn vào,
    lượt đã ra cổng kèm thêm giờ ra và làn ra (story 5.8 phần A), lượt chờ ô thì kèm
    một lệnh cổng ghi thẳng bằng ORM (ràng buộc CSDL của story 5.4 phần A)."""
    gated = status in {"GATED_IN", "GATED_OUT"}
    visit = TruckVisit.objects.select_related("transaction").get(code=code)
    gate_order = None
    if status == "GATE_IN_PENDING":
        gate_order = WorkOrder.objects.create(
            code=f"L-T{visit.pk}",
            kind="YARD_IN",
            container_id=visit.transaction.container_id,
            status="PLANNING",
            origin="GATE",
        )
    TruckVisit.objects.filter(pk=visit.pk).update(
        status=status,
        gated_in_at=timezone.now() if gated else None,
        lane_in="IN-1" if gated else "",
        gated_out_at=timezone.now() if status == "GATED_OUT" else None,
        lane_out="OUT-1" if status == "GATED_OUT" else "",
        gate_order=gate_order,
    )


def gate_client() -> Client:
    return client_for(Role.GATE)


def photos_url(code: str) -> str:
    return f"/api/gate/truck-visits/{code}/photos"


def file_url(photo_id: int) -> str:
    return f"/api/gate/photos/{photo_id}/file"


def photo_url(photo_id: int) -> str:
    return f"/api/gate/photos/{photo_id}"


def upload(  # noqa: PLR0913 (các phần của một lần tải, gọi bằng tên)
    client: Client,
    code: str,
    data: bytes,
    *,
    source: str = "CAMERA",
    key: str | None = None,
    name: str = "anh.jpg",
):
    return client.post(
        photos_url(code),
        data={
            "source": source,
            "file": SimpleUploadedFile(name, data, content_type="image/jpeg"),
        },
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def uploaded(client: Client, code: str, data: bytes | None = None) -> dict:
    response = upload(client, code, data if data is not None else small_photo())
    assert response.status_code == HTTPStatus.CREATED, response.json()
    return response.json()


def stored_files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file())


def entries(action: str) -> list[AuditEntry]:
    return list(AuditEntry.objects.filter(action=action).order_by("pk"))


# ---------------------------------------------------------------------------
# Tải lên.
# ---------------------------------------------------------------------------


def test_camera_upload_reencodes_without_exif_into_the_private_store(
    big_photo: bytes,
    private_files_root: Path,
    settings,
):
    code = visit_code()

    response = upload(gate_client(), code, big_photo)

    assert response.status_code == HTTPStatus.CREATED, response.json()
    body = response.json()
    assert set(body) == PHOTO_FIELDS
    assert body["source"] == "CAMERA"
    assert body["truck_visit_code"] == code
    assert body["confirmed"] is False
    assert body["captured_at"]
    assert (body["width"], body["height"]) == (1600, 1200)
    [path] = stored_files(private_files_root)
    assert path.relative_to(private_files_root).parts[0] == "gate-photos"
    assert not path.is_relative_to(Path(settings.MEDIA_ROOT))
    assert path.stat().st_size == body["size_bytes"]
    image = Image.open(io.BytesIO(path.read_bytes()))
    assert image.format == "JPEG"
    assert len(image.getexif()) == 0
    assert max(image.size) <= 1600  # noqa: PLR2004
    row = GatePhoto.objects.get()
    assert row.pk == body["id"]
    assert row.confirmed_at is None
    assert row.storage_name == path.relative_to(private_files_root).as_posix()


def test_upload_writes_an_audit_entry_with_identifier_keys_only():
    code = visit_code()

    body = uploaded(gate_client(), code)

    [entry] = entries(services.ACTION_GATE_PHOTO_UPLOAD)
    assert entry.object_type == "GatePhoto"
    assert entry.object_id == body["id"]
    assert entry.object_code == code
    assert entry.after == {
        "photo_id": body["id"],
        "truck_visit": code,
        "source": "CAMERA",
    }
    assert "gate-photos" not in json.dumps(entry.after)


def test_library_upload_keeps_the_source():
    response = upload(gate_client(), visit_code(), small_photo(), source="LIBRARY")

    assert response.status_code == HTTPStatus.CREATED
    assert response.json()["source"] == "LIBRARY"


def test_gated_in_visit_accepts_photos_for_gate_out():
    code = visit_code()
    set_status(code, "GATED_IN")

    response = upload(gate_client(), code, small_photo())

    assert response.status_code == HTTPStatus.CREATED


@pytest.mark.parametrize("status", ["GATE_IN_PENDING", "GATED_OUT"])
def test_visit_not_open_for_photos_is_409_and_leaves_no_file(
    status: str,
    private_files_root: Path,
):
    code = visit_code()
    set_status(code, status)

    response = upload(gate_client(), code, small_photo())

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "TRUCK_VISIT_NOT_OPEN"
    assert stored_files(private_files_root) == []
    assert not GatePhoto.objects.exists()
    assert entries(services.ACTION_GATE_PHOTO_UPLOAD) == []


def test_missing_truck_visit_is_404_and_leaves_no_file(private_files_root: Path):
    response = upload(gate_client(), "LX-9999", small_photo())

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert stored_files(private_files_root) == []
    assert not GatePhoto.objects.exists()


def test_code_is_trimmed_and_case_insensitive():
    code = visit_code()

    response = upload(gate_client(), code.lower(), small_photo())

    assert response.status_code == HTTPStatus.CREATED
    assert response.json()["truck_visit_code"] == code


@pytest.mark.parametrize(
    ("data", "name"),
    [(PDF, "giay-to.pdf"), (b"rac" * 500, "anh.jpg"), (b"", "rong.jpg")],
    ids=["pdf", "rac-ten-jpg", "rong"],
)
def test_not_an_image_is_400_invalid_image_without_row_or_file(
    data: bytes,
    name: str,
    private_files_root: Path,
):
    response = upload(gate_client(), visit_code(), data, name=name)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json()["code"] == "INVALID_IMAGE"
    assert stored_files(private_files_root) == []
    assert not GatePhoto.objects.exists()


def test_decompression_bomb_is_400_invalid_image(monkeypatch, private_files_root):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)

    response = upload(gate_client(), visit_code(), camera_jpeg((100, 100)))

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json()["code"] == "INVALID_IMAGE"
    assert stored_files(private_files_root) == []


def test_too_large_is_400_photo_too_large(settings, private_files_root: Path):
    photo = small_photo()
    settings.MIS_GATE_PHOTO_MAX_BYTES = len(photo) - 1

    response = upload(gate_client(), visit_code(), photo)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.json()["code"] == "PHOTO_TOO_LARGE"
    assert stored_files(private_files_root) == []
    assert not GatePhoto.objects.exists()


def test_missing_idempotency_key_is_422():
    response = gate_client().post(
        photos_url(visit_code()),
        data={
            "source": "CAMERA",
            "file": SimpleUploadedFile("a.jpg", small_photo(), "image/jpeg"),
        },
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert not GatePhoto.objects.exists()


def test_replay_with_the_same_key_returns_the_same_photo(private_files_root: Path):
    client = gate_client()
    code = visit_code()
    photo = small_photo()
    key = str(uuid4())

    first = upload(client, code, photo, key=key)
    second = upload(client, code, photo, key=key)

    assert first.status_code == second.status_code == HTTPStatus.CREATED
    assert second.json() == first.json()
    assert GatePhoto.objects.count() == 1
    assert len(stored_files(private_files_root)) == 1
    assert len(entries(services.ACTION_GATE_PHOTO_UPLOAD)) == 1


def test_same_key_with_another_file_is_422_and_leaves_no_extra_file(
    private_files_root: Path,
):
    client = gate_client()
    code = visit_code()
    key = str(uuid4())
    upload(client, code, small_photo(), key=key)

    other = upload(client, code, camera_jpeg((700, 500)), key=key)

    assert other.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert other.json()["code"] == "IDEMPOTENCY_MISMATCH"
    assert GatePhoto.objects.count() == 1
    assert len(stored_files(private_files_root)) == 1


def test_database_error_after_writing_the_file_leaves_no_orphan(
    monkeypatch,
    private_files_root: Path,
):
    code = visit_code()
    client = gate_client()

    def broken(*args, **kwargs):
        """Lỗi CSDL khi ghi dòng GatePhoto, sau khi file đã nằm trong kho."""
        assert len(stored_files(private_files_root)) == 1
        msg = "lỗi CSDL giả lập"
        raise IntegrityError(msg)

    monkeypatch.setattr(services, "create_photo_core", broken)

    with pytest.raises(IntegrityError):
        upload(client, code, small_photo())

    assert stored_files(private_files_root) == []
    assert not GatePhoto.objects.exists()


def test_list_returns_the_visits_photos_oldest_first():
    code = visit_code()
    client = gate_client()
    first = uploaded(client, code)
    second = uploaded(client, code)
    uploaded(client, visit_code(2))

    response = client_for(Role.DISPATCHER_ADMIN).get(photos_url(code))

    assert response.status_code == HTTPStatus.OK
    assert [item["id"] for item in response.json()["items"]] == [
        first["id"],
        second["id"],
    ]
    assert set(response.json()["items"][0]) == PHOTO_FIELDS
    # Liệt kê không phải "xem đầy đủ".
    assert entries(services.ACTION_GATE_PHOTO_VIEW_FULL) == []


def test_list_of_a_missing_visit_is_404():
    assert gate_client().get(photos_url("LX-9999")).status_code == HTTPStatus.NOT_FOUND


# ---------------------------------------------------------------------------
# Tải file.
# ---------------------------------------------------------------------------


def test_dispatcher_downloads_the_file_and_it_is_logged_as_full_view(
    private_files_root: Path,
):
    code = visit_code()
    body = uploaded(gate_client(), code)

    response = client_for(Role.DISPATCHER_ADMIN).get(file_url(body["id"]))

    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"] == "image/jpeg"
    assert response["Cache-Control"] == "private, no-store"
    assert response["X-Content-Type-Options"] == "nosniff"
    [path] = stored_files(private_files_root)
    assert response.content == path.read_bytes()
    [entry] = entries(services.ACTION_GATE_PHOTO_VIEW_FULL)
    assert entry.object_id == body["id"]
    assert entry.object_code == code
    assert entry.after is not None
    assert set(entry.after) == AUDIT_KEYS


def test_uploader_viewing_own_draft_is_not_logged():
    user = UserFactory.create(role=Role.GATE)
    client = logged_in(user)
    body = uploaded(client, visit_code())

    response = client.get(file_url(body["id"]))

    assert response.status_code == HTTPStatus.OK
    assert entries(services.ACTION_GATE_PHOTO_VIEW_FULL) == []


def test_another_gate_viewing_a_draft_is_logged():
    body = uploaded(gate_client(), visit_code())

    response = gate_client().get(file_url(body["id"]))

    assert response.status_code == HTTPStatus.OK
    assert len(entries(services.ACTION_GATE_PHOTO_VIEW_FULL)) == 1


def test_uploader_viewing_own_confirmed_photo_is_logged():
    client = gate_client()
    body = uploaded(client, visit_code())
    GatePhoto.objects.filter(pk=body["id"]).update(confirmed_at=timezone.now())

    response = client.get(file_url(body["id"]))

    assert response.status_code == HTTPStatus.OK
    assert len(entries(services.ACTION_GATE_PHOTO_VIEW_FULL)) == 1


def test_download_of_a_missing_photo_is_404():
    response = gate_client().get(file_url(999_999))

    assert response.status_code == HTTPStatus.NOT_FOUND


def test_download_when_the_file_is_gone_is_404_and_not_logged(
    private_files_root: Path,
):
    body = uploaded(gate_client(), visit_code())
    for path in stored_files(private_files_root):
        path.unlink()

    response = client_for(Role.DISPATCHER_ADMIN).get(file_url(body["id"]))

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert entries(services.ACTION_GATE_PHOTO_VIEW_FULL) == []


# ---------------------------------------------------------------------------
# Xóa ảnh nháp.
# ---------------------------------------------------------------------------


def test_delete_draft_removes_the_row_now_and_the_file_after_commit(
    private_files_root: Path,
    django_capture_on_commit_callbacks,
):
    code = visit_code()
    client = gate_client()
    body = uploaded(client, code)

    with django_capture_on_commit_callbacks() as callbacks:
        response = client.delete(photo_url(body["id"]))
        assert response.status_code == HTTPStatus.NO_CONTENT
        assert not GatePhoto.objects.exists()
        assert len(stored_files(private_files_root)) == 1

    for callback in callbacks:
        callback()
    assert stored_files(private_files_root) == []
    [entry] = entries(services.ACTION_GATE_PHOTO_DELETE)
    assert entry.object_id == body["id"]
    assert entry.object_code == code
    assert entry.before == {
        "photo_id": body["id"],
        "truck_visit": code,
        "source": "CAMERA",
    }
    assert entry.after is None


def test_delete_confirmed_photo_is_409_and_keeps_row_and_file(
    private_files_root: Path,
    django_capture_on_commit_callbacks,
):
    client = gate_client()
    body = uploaded(client, visit_code())
    GatePhoto.objects.filter(pk=body["id"]).update(confirmed_at=timezone.now())

    with django_capture_on_commit_callbacks(execute=True):
        response = client.delete(photo_url(body["id"]))

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "PHOTO_CONFIRMED"
    assert GatePhoto.objects.filter(pk=body["id"]).exists()
    assert len(stored_files(private_files_root)) == 1
    assert entries(services.ACTION_GATE_PHOTO_DELETE) == []


def test_delete_missing_photo_is_404():
    assert gate_client().delete(photo_url(999_999)).status_code == HTTPStatus.NOT_FOUND


# ---------------------------------------------------------------------------
# Quyền.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", NOT_ALLOWED, ids=str)
def test_manager_customer_and_rtg_operator_get_403_on_every_photo_endpoint(role: Role):
    code = visit_code()
    body = uploaded(gate_client(), code)
    client = client_for(role)

    responses = [
        upload(client, code, small_photo()),
        client.get(photos_url(code)),
        client.get(file_url(body["id"])),
        client.delete(photo_url(body["id"])),
    ]

    assert [response.status_code for response in responses] == [
        HTTPStatus.FORBIDDEN,
    ] * 4
    assert GatePhoto.objects.count() == 1
    assert entries(services.ACTION_GATE_PHOTO_VIEW_FULL) == []


def test_dispatcher_cannot_upload_or_delete():
    code = visit_code()
    body = uploaded(gate_client(), code)
    client = client_for(Role.DISPATCHER_ADMIN)

    assert upload(client, code, small_photo()).status_code == HTTPStatus.FORBIDDEN
    assert client.delete(photo_url(body["id"])).status_code == HTTPStatus.FORBIDDEN


# ---------------------------------------------------------------------------
# Dọn ảnh nháp quá hạn (worker-tasks).
# ---------------------------------------------------------------------------


def make_old(photo_id: int, age: timedelta) -> None:
    GatePhoto.objects.filter(pk=photo_id).update(created_at=timezone.now() - age)


def test_purge_removes_unconfirmed_photos_older_than_the_ttl(
    private_files_root: Path,
    django_capture_on_commit_callbacks,
):
    code = visit_code()
    client = gate_client()
    expired = uploaded(client, code)
    recent = uploaded(client, code)
    confirmed = uploaded(client, code)
    make_old(expired["id"], timedelta(hours=25))
    make_old(recent["id"], timedelta(hours=23))
    make_old(confirmed["id"], timedelta(hours=25))
    GatePhoto.objects.filter(pk=confirmed["id"]).update(confirmed_at=timezone.now())
    expired_name = GatePhoto.objects.get(pk=expired["id"]).storage_name

    with django_capture_on_commit_callbacks(execute=True):
        purged = worker.purge_expired()

    assert purged.registered == {PHOTO_PURGE: 1}
    assert sorted(GatePhoto.objects.values_list("pk", flat=True)) == sorted(
        [recent["id"], confirmed["id"]],
    )
    remaining = {
        path.relative_to(private_files_root).as_posix()
        for path in stored_files(private_files_root)
    }
    assert len(remaining) == 2  # noqa: PLR2004
    assert expired_name not in remaining


def test_purge_follows_the_ttl_setting(settings, django_capture_on_commit_callbacks):
    settings.MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS = 48
    body = uploaded(gate_client(), visit_code())
    make_old(body["id"], timedelta(hours=25))

    with django_capture_on_commit_callbacks(execute=True):
        purged = worker.purge_expired()

    assert purged.registered == {PHOTO_PURGE: 0}
    assert GatePhoto.objects.filter(pk=body["id"]).exists()
