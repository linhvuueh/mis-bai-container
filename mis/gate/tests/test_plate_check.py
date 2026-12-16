"""AI đọc biển số trên ảnh cổng: `POST /api/gate/truck-visits/{code}/plate-check` và
phần chặn trong xác nhận gate-in (hạ hàng, lấy hàng), gate-out.

Bộ đọc được thay bằng kết quả cho sẵn (`Reader`); mô hình thật có test riêng ở
`test_plate_reader.py`, và một test cuối file chạy cả chuỗi với ảnh vẽ.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile

from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.containers.models import Container
from mis.gate import plate_reader
from mis.gate import services
from mis.gate.models import GatePhoto
from mis.gate.models import TruckVisit
from mis.gate.plate_reader import PlateReaderUnavailable
from mis.gate.rules.plates import NO_PLATE_IN_REASON
from mis.gate.rules.plates import NOT_FOUND_MESSAGE
from mis.gate.rules.plates import PlateRead
from mis.gate.tests import test_gate_in as gate_in
from mis.gate.tests import test_gate_in_pickup as pickup
from mis.gate.tests import test_gate_out as gate_out
from mis.gate.tests.test_api import client_for
from mis.gate.tests.test_gate_in import entries
from mis.gate.tests.test_gate_in import gate_at
from mis.gate.tests.test_gate_in import ok
from mis.gate.tests.test_gate_in import photo
from mis.gate.tests.test_gate_in import refused
from mis.gate.tests.test_gate_in import visit
from mis.gate.tests.truck_pictures import truck_jpeg
from mis.operations.models import WorkOrder
from mis.operations.tests.orders import assert_claims_match_orders

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

PLATE = "51C-123.45"
OTHER = "29A-999.99"
SEEN = (PlateRead("51C12345", (0.99,) * 8),)
SEEN_OTHER = (PlateRead("29A99999", (0.99,) * 8),)
# Xe 51C-123.46, số cuối mờ ở ảnh này.
BLURRED = (PlateRead("51C12346", (0.99,) * 7 + (0.6,)),)
SHARP = (PlateRead("51C12346", (0.99,) * 8),)
MISMATCH_MESSAGE = (
    "Biển số trong ảnh là 29A-999.99, khác biển số đã nhập. Chụp lại hoặc sửa biển số, "
    "hoặc chọn lý do để cho qua."
)
REASON = "Biển số bẩn hoặc mờ, đã nhìn tận mắt"
BAD_READS = [
    pytest.param((), "NOT_FOUND", NOT_FOUND_MESSAGE, id="khong-thay"),
    pytest.param(SEEN_OTHER, "MISMATCH", MISMATCH_MESSAGE, id="bien-khac"),
]


class Reader:
    """Bộ đọc giả: mỗi lần đọc trả `reads`, hoặc báo hỏng khi `reads` là None.
    `queue`: kết quả riêng cho từng ảnh theo thứ tự đọc."""

    def __init__(self) -> None:
        self.reads: tuple[PlateRead, ...] | None = SEEN
        self.queue: list[tuple[PlateRead, ...]] = []
        self.calls = 0

    def __call__(self, data: bytes) -> tuple[PlateRead, ...]:
        assert data.startswith(b"\xff\xd8")
        self.calls += 1
        if self.reads is None:
            raise PlateReaderUnavailable
        return self.queue.pop(0) if self.queue else self.reads


@pytest.fixture(autouse=True)
def _gate_yard(settings):
    gate_in._settings(settings)  # noqa: SLF001
    gate_in._yard()  # noqa: SLF001
    yield
    assert_claims_match_orders()


@pytest.fixture(autouse=True)
def reader(settings, monkeypatch) -> Reader:
    settings.MIS_GATE_PLATE_CHECK_ENABLED = True
    fake = Reader()
    monkeypatch.setattr(services, "read_plates", fake)
    return fake


# ---------------------------------------------------------------------------
# Ba cách xác nhận, chạy chung một bộ test.
# ---------------------------------------------------------------------------


class Confirm:
    """Một lượt sẵn sàng xác nhận: `send(**thêm vào body)`."""

    def __init__(self, way: str) -> None:
        self.action = "GATE_OUT_CONFIRM" if way == "ra" else "GATE_IN_CONFIRM"
        if way == "ha":
            self.code = gate_in.drop_code()
            self.client = gate_at()
            self._post = gate_in.confirm
            self.data = gate_in.body([])
        elif way == "lay":
            self.code, _ = pickup.pickup_code(customs_status="CLEARED")
            self.client = gate_at()
            self._post = gate_in.confirm
            self.data = pickup.pickup_body_of([])
        else:
            self.code, box, _ = gate_out.pickup_on_truck()
            self.client = gate_at("OUT-1")
            self._post = gate_out.gate_out
            self.data = gate_out.out_body([], box)
        self.photo_id = photo(self.client, self.code)
        self.data["photo_ids"] = [self.photo_id]

    def send(self, **extra: Any):
        return self._post(self.client, self.code, {**self.data, **extra})

    def audit(self) -> AuditEntry:
        return entries(self.action)[-1]


@pytest.fixture(params=["ha", "lay", "ra"])
def confirm(request, reader) -> Confirm:
    made = Confirm(request.param)
    reader.calls = 0
    return made


def written() -> dict[str, Any]:
    return {
        "visits": list(TruckVisit.objects.order_by("pk").values()),
        "photos": list(GatePhoto.objects.order_by("pk").values()),
        "stages": list(Container.objects.order_by("pk").values_list("stage")),
        "orders": WorkOrder.objects.count(),
        "events": OperationEvent.objects.count(),
        "audit": AuditEntry.objects.count(),
    }


def test_io_matching_photo_confirms(confirm):
    ok(confirm.send())

    entry = confirm.audit()
    assert entry.after["photo_check"] == "MATCH"
    assert entry.reason == ""


@pytest.mark.parametrize(("reads", "status", "message"), BAD_READS)
def test_io_bad_photo_is_refused_without_writing(
    confirm,
    reader,
    reads,
    status,
    message,
):
    reader.reads = reads
    before = written()

    payload = refused(confirm.send(), ErrorCode.PLATE_NOT_VERIFIED)

    assert payload["message"] == message
    assert written() == before


@pytest.mark.parametrize(("reads", "status", "message"), BAD_READS)
def test_io_a_reason_lets_the_truck_through(confirm, reader, reads, status, message):
    reader.reads = reads

    ok(confirm.send(plate_override_reason=f"  {REASON} "))

    entry = confirm.audit()
    assert entry.after["photo_check"] == status
    assert entry.reason == REASON
    for row in AuditEntry.objects.all():
        text = f"{row.before} {row.after} {row.reason}"
        assert PLATE not in text
        assert OTHER not in text


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("   ", ErrorCode.REASON_REQUIRED),
        ("x" * 501, ErrorCode.VALIDATION_ERROR),
        ("Máy đọc nhầm, đúng là 51C 123.45", ErrorCode.VALIDATION_ERROR),
    ],
)
def test_io_a_bad_reason_is_refused_at_its_field(confirm, reader, reason, code):
    reader.reads = ()
    before = written()

    payload = refused(confirm.send(plate_override_reason=reason), code)

    assert set(payload["fields"]) == {"plate_override_reason"}
    assert written() == before


def test_a_reason_may_not_name_the_plate_in_the_photo(confirm, reader):
    reader.reads = SEEN_OTHER

    payload = refused(
        confirm.send(plate_override_reason="Máy đọc ra 29A99999"),
        ErrorCode.VALIDATION_ERROR,
    )

    assert payload["message"] == NO_PLATE_IN_REASON


def test_a_reason_that_is_not_needed_is_not_recorded(confirm):
    ok(confirm.send(plate_override_reason=REASON))

    assert confirm.audit().reason == ""


def test_io_a_broken_reader_does_not_stop_the_gate(confirm, reader):
    reader.reads = None

    ok(confirm.send())

    assert confirm.audit().after["photo_check"] == "UNAVAILABLE"


def test_io_switched_off_does_not_read(confirm, reader, settings):
    settings.MIS_GATE_PLATE_CHECK_ENABLED = False

    ok(confirm.send())

    assert confirm.audit().after["photo_check"] == "UNAVAILABLE"
    assert reader.calls == 0


def test_a_lost_photo_file_counts_as_no_plate(confirm, reader):
    row = GatePhoto.objects.get(pk=confirm.photo_id)
    services._private_storage().delete(row.storage_name)  # noqa: SLF001

    refused(confirm.send(), ErrorCode.PLATE_NOT_VERIFIED)

    assert reader.calls == 0


def test_an_unreadable_photo_store_does_not_stop_the_gate(confirm, monkeypatch):
    def broken(*args: Any) -> None:
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(FileSystemStorage, "open", broken)
        ok(confirm.send())

    assert confirm.audit().after["photo_check"] == "UNAVAILABLE"


def test_seal_and_plate_reasons_go_to_their_own_entries(reader):
    """Sai seal và ảnh không rõ biển số cùng lúc: hai lý do không lẫn vào nhau."""
    reader.reads = ()
    confirm = Confirm("ha")

    ok(
        confirm.send(
            seal_no="SEAL-KHAC",
            seal_override_reason="Hãng tàu đã đổi seal",
            plate_override_reason=REASON,
        ),
    )

    assert confirm.audit().reason == REASON
    others = AuditEntry.objects.exclude(pk=confirm.audit().pk)
    assert not others.filter(reason=REASON).exists()
    assert others.filter(reason="Hãng tàu đã đổi seal").exists()


# ---------------------------------------------------------------------------
# So trước ở bước Ảnh.
# ---------------------------------------------------------------------------


def check(client: Client, code: str, plate: str, photo_ids: list[int]):
    return client.post(
        f"/api/gate/truck-visits/{code}/plate-check",
        data={"plate_no": plate, "photo_ids": photo_ids},
        content_type="application/json",
    )


@pytest.fixture
def arrived() -> tuple[Client, str, int]:
    code = gate_in.drop_code()
    client = gate_at()
    return client, code, photo(client, code)


def test_check_says_match_without_writing(arrived):
    client, code, photo_id = arrived
    before = written()

    payload = ok(check(client, code, " 51c-123.45 ", [photo_id]))

    assert payload == {"status": "MATCH", "message": None}
    assert written() == before


@pytest.mark.parametrize(("reads", "status", "message"), BAD_READS)
def test_check_says_why_the_photo_is_not_enough(
    arrived,
    reader,
    reads,
    status,
    message,
):
    client, code, photo_id = arrived
    reader.reads = reads

    payload = ok(check(client, code, PLATE, [photo_id]))

    assert payload == {"status": status, "message": message}


def test_check_stops_reading_at_the_first_match(arrived, reader):
    client, code, first = arrived
    second = photo(client, code)

    ok(check(client, code, PLATE, [first, second]))

    assert reader.calls == 1


def test_a_blurred_photo_does_not_hide_a_sharp_one(arrived, reader):
    """Gõ nhầm số cuối: ảnh mờ gần trùng, ảnh rõ đứng sau nói ngược lại."""
    client, code, first = arrived
    second = photo(client, code)
    reader.queue = [BLURRED, SHARP]

    payload = ok(check(client, code, PLATE, [first, second]))

    assert payload["status"] == "MISMATCH"
    assert reader.calls == 2  # noqa: PLR2004


def test_check_gives_up_after_its_time_budget(arrived, reader, monkeypatch):
    client, code, photo_id = arrived
    monkeypatch.setattr(services, "PLATE_CHECK_BUDGET_S", -1)

    assert ok(check(client, code, PLATE, [photo_id]))["status"] == "UNAVAILABLE"
    assert reader.calls == 0


def test_check_refuses_a_visit_that_no_longer_takes_photos(reader):
    """Không dò biển số từ ảnh cũ của lượt đã xong."""
    confirm = Confirm("ra")
    ok(confirm.send())
    reader.calls = 0

    response = check(confirm.client, confirm.code, OTHER, [confirm.photo_id])

    refused(response, ErrorCode.TRUCK_VISIT_NOT_OPEN)
    assert reader.calls == 0


@pytest.mark.parametrize("off", [True, False])
def test_check_is_unavailable_when_off_or_broken(arrived, reader, settings, off):
    client, code, photo_id = arrived
    settings.MIS_GATE_PLATE_CHECK_ENABLED = not off
    reader.reads = None

    payload = ok(check(client, code, PLATE, [photo_id]))

    assert payload == {"status": "UNAVAILABLE", "message": None}


def test_check_refuses_photos_that_are_not_of_this_visit(arrived):
    client, code, _ = arrived
    other = gate_in.drop_code(container_number="MSKU 123456 5")

    refused(check(client, code, PLATE, []), ErrorCode.PHOTO_REQUIRED)
    refused(
        check(client, code, PLATE, [photo(client, other)]),
        ErrorCode.PHOTO_REQUIRED,
    )


def test_check_refuses_a_bad_plate_and_an_unknown_visit(arrived):
    client, code, photo_id = arrived

    payload = refused(check(client, code, "  ", [photo_id]), ErrorCode.VALIDATION_ERROR)
    assert set(payload["fields"]) == {"plate_no"}
    refused(check(client, "LX-999999", PLATE, [photo_id]), ErrorCode.NOT_FOUND)


@pytest.mark.parametrize("role", [r for r in Role if r is not Role.GATE])
def test_only_gate_may_check(role, arrived):
    _, code, photo_id = arrived

    refused(
        check(client_for(role), code, PLATE, [photo_id]),
        ErrorCode.PERMISSION_DENIED,
    )


def test_real_reader_from_upload_to_gate_in(monkeypatch):
    """Cả chuỗi với mô hình thật: ảnh đầu xe tải lên, so, rồi vào cổng."""
    monkeypatch.setattr(services, "read_plates", plate_reader.read_plates)
    code = gate_in.drop_code()
    client = gate_at()
    response = client.post(
        f"/api/gate/truck-visits/{code}/photos",
        data={
            "source": "LIBRARY",
            "file": SimpleUploadedFile("xe.jpg", truck_jpeg(PLATE), "image/jpeg"),
        },
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == HTTPStatus.CREATED, response.json()
    photo_id = response.json()["id"]

    assert ok(check(client, code, PLATE, [photo_id]))["status"] == "MATCH"
    assert ok(check(client, code, OTHER, [photo_id]))["message"] == (
        "Biển số trong ảnh là 51C-123.45, khác biển số đã nhập. Chụp lại hoặc sửa biển "
        "số, hoặc chọn lý do để cho qua."
    )
    ok(gate_in.confirm(client, code, gate_in.body([photo_id])))
    assert visit(code).status == "GATE_IN_PENDING"
