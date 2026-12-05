"""I/O Matrix story 2.10 phần B: import tàu/chuyến `VESSEL_VISITS` qua pipeline chung.

Gọi API qua `django.test.Client` (chuỗi middleware thật); worker chạy bằng
`claim_next` + `run_task` (`import_helpers.run_worker`). Ca dùng chung của pipeline
(commit hai lần, kiểm lại thấy lỗi, lỗi bất ngờ, quyền) ở
`mis/common/tests/test_imports_pipeline.py`.
"""

from __future__ import annotations

import io
from datetime import UTC
from datetime import datetime
from http import HTTPStatus
from typing import Any

import pytest
from openpyxl import load_workbook

from mis.audit.models import AuditEntry
from mis.catalog.models import VesselVisit
from mis.catalog.tests.factories import SAMPLE_SCHEDULE
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import ActorKind
from mis.common.imports.cells import MOMENT_INVALID
from mis.common.pagination import MAX_LIMIT
from mis.common.tests.import_helpers import URL
from mis.common.tests.import_helpers import commit
from mis.common.tests.import_helpers import csv_bytes
from mis.common.tests.import_helpers import get_import
from mis.common.tests.import_helpers import read_xlsx
from mis.common.tests.import_helpers import run_worker
from mis.common.tests.import_helpers import upload
from mis.common.tests.import_helpers import xlsx_bytes
from mis.operations import services

pytestmark = pytest.mark.django_db

KIND = "VESSEL_VISITS"
HEADER = ["Tên tàu", "Số chuyến", "Hãng tàu", "Bến", "ETA", "ETB", "ETD", "Cut-off"]
MISMATCH = "File không đúng mẫu Tàu/chuyến. Tải file mẫu."
# Câu của luật 2.3 (`mis/catalog/rules/vessel_visit.py`), giống form D4.
ETB_BEFORE_ETA = "ETB phải bằng hoặc sau ETA."
BERTH_INVALID = "Bến là 1 hoặc 2."
REQUIRED = "Bắt buộc nhập."

# Lịch của `SAMPLE_SCHEDULE` viết theo giờ Việt Nam, như ô ngày giờ của Excel (không
# múi giờ).
ETA = datetime(2026, 11, 15, 12, 0)  # noqa: DTZ001
ETB = datetime(2026, 11, 15, 14, 0)  # noqa: DTZ001
ETD = datetime(2026, 11, 16, 8, 0)  # noqa: DTZ001
CUTOFF = datetime(2026, 11, 15, 8, 0)  # noqa: DTZ001


def row(name: str, voyage: str, **overrides: Any) -> list[Any]:
    values = {
        "line": "MSC",
        "berth": 1,
        "eta": ETA,
        "etb": ETB,
        "etd": ETD,
        "cutoff": CUTOFF,
        **overrides,
    }
    return [
        name,
        voyage,
        values["line"],
        values["berth"],
        values["eta"],
        values["etb"],
        values["etd"],
        values["cutoff"],
    ]


def start(client, rows: list[list[Any]], name: str = "chuyen.xlsx", data=None) -> int:
    if data is None:
        data = xlsx_bytes([HEADER, *rows])
    response = upload(client, KIND, name, data)
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    return response.json()["id"]


def validated(client, rows: list[list[Any]], **kwargs: Any) -> dict[str, Any]:
    import_id = start(client, rows, **kwargs)
    assert run_worker() == 1
    return get_import(client, import_id)


def committed(client, import_id: int) -> dict[str, Any]:
    response = commit(client, import_id)
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert run_worker() == 1
    return get_import(client, import_id)


def statuses(rows: list[dict[str, Any]]) -> list[tuple[int, str, str | None]]:
    return [(item["row"], item["status"], item["action"]) for item in rows]


def field_errors(item: dict[str, Any]) -> list[tuple[str | None, str]]:
    return [(error["field"], error["message"]) for error in item["errors"]]


def assert_refused(response, code: str, message: str) -> None:
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.json()
    assert response.json()["code"] == code
    assert response.json()["message"] == message


@pytest.fixture
def schedule_calls(monkeypatch) -> list[int]:
    """Id chuyến của mỗi lần `after_vessel_schedule_change` (hook Epic 6) được gọi."""
    calls: list[int] = []
    monkeypatch.setattr(
        services,
        "after_vessel_schedule_change",
        lambda actor, visit_id, before, after, **_: calls.append(visit_id),
    )
    return calls


@pytest.fixture
def existing() -> dict[str, VesselVisit]:
    """Hai chuyến đã có, lịch `SAMPLE_SCHEDULE`."""
    return {
        "anna": create_vessel_visit("MSC ANNA", "245N"),
        "ever": create_vessel_visit("EVER GIVEN", "1A"),
    }


# ---------------------------------------------------------------------------
# File đúng mẫu: tạo, sửa, giữ nguyên.
# ---------------------------------------------------------------------------


def test_create_update_unchanged_through_both_phases(
    admin,
    dispatcher,
    existing,
    schedule_calls,
):
    rows = [
        row("cosco  star", "88s"),
        # Chuyến đã có, ETB khác (15:00 giờ Việt Nam).
        row("ever given", "1a", etb=datetime(2026, 11, 15, 15, 0)),  # noqa: DTZ001
        # Chuyến đã có, giống hệt (khác hoa thường, khoảng trắng).
        row(" MSC ANNA ", "245n"),
    ]
    visits_before = VesselVisit.objects.count()
    audit_before = AuditEntry.objects.count()

    checked = validated(admin, rows)

    # Pha kiểm không ghi gì.
    assert VesselVisit.objects.count() == visits_before
    assert AuditEntry.objects.count() == audit_before
    assert checked["validation"] == {
        "total": 3,
        "valid": 3,
        "errors": 0,
        "create": 1,
        "update": 1,
        "unchanged": 1,
    }
    assert statuses(checked["rows"]) == [
        (2, "VALID", "CREATE"),
        (3, "VALID", "UPDATE"),
        (4, "VALID", "UNCHANGED"),
    ]
    assert checked["rows"][0]["values"]["eta"] == "2026-11-15T12:00:00+07:00"

    done = committed(admin, checked["id"])

    assert done["phase"] == "COMMITTED"
    assert done["commit"] == {
        "total": 3,
        "create": 1,
        "update": 1,
        "unchanged": 1,
        "skipped": 0,
    }
    created = VesselVisit.objects.get(vessel_name="COSCO STAR")
    assert (created.voyage_no, created.line, created.berth, created.version) == (
        "88S",
        "MSC",
        1,
        1,
    )
    for name, expected in SAMPLE_SCHEDULE.items():
        assert getattr(created, name) == expected
    existing["ever"].refresh_from_db()
    assert existing["ever"].etb == datetime(2026, 11, 15, 8, 0, tzinfo=UTC)
    assert existing["ever"].version == 2  # noqa: PLR2004
    existing["anna"].refresh_from_db()
    assert existing["anna"].version == 1
    entries = list(AuditEntry.objects.order_by("id")[audit_before:])
    assert [entry.action for entry in entries] == [
        "VESSEL_VISIT_CREATE",
        "VESSEL_VISIT_UPDATE",
    ]
    assert {
        (entry.actor_kind, entry.actor_id, entry.on_behalf_of) for entry in entries
    } == {(ActorKind.SYSTEM, None, dispatcher.pk)}
    assert entries[1].before == {"etb": "2026-11-15T07:00:00+00:00"}
    assert entries[1].after == {"etb": "2026-11-15T08:00:00+00:00"}
    # Hook lịch chạy đúng một lần (chuyến đổi ETB).
    assert schedule_calls == [existing["ever"].pk]


def test_csv_utf8_bom_with_uppercase_padded_headers_reads_like_xlsx(admin, existing):
    header = [
        "  TÊN TÀU ",
        "số chuyến",
        "HÃNG TÀU",
        " bến",
        "eta",
        "ETB ",
        "etd",
        "cutoff",
    ]
    lines = [
        [
            *("Cosco Star", "88S", "COSCO", "2", "15/11/2026 12:00"),
            *("15/11/2026 14:00", "16/11/2026 08:00", "2026-11-15T08:00:00+07:00"),
        ],
        [
            *("MSC ANNA", "245N", "MSC", "1", "2026-11-15T05:00:00Z"),
            *("15/11/2026 14:00", "16/11/2026 08:00", "15/11/2026 08:00"),
        ],
    ]
    data = b"\xef\xbb\xbf" + csv_bytes([header, *lines])

    checked = validated(admin, [], name="chuyen.csv", data=data)

    assert statuses(checked["rows"]) == [
        (2, "VALID", "CREATE"),
        (3, "VALID", "UNCHANGED"),
    ]
    assert checked["rows"][0]["values"]["berth"] == 2  # noqa: PLR2004


# ---------------------------------------------------------------------------
# File sai mẫu, quá giới hạn.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "data", "detail"),
    [
        (
            "chuyen.csv",
            "vessel_name,voyage_no\r\nCafé,1\r\n".encode("latin-1"),
            "File CSV phải lưu mã UTF-8.",
        ),
        ("chuyen.pdf", b"%PDF-1.7 ...", "Chỉ nhận file .xlsx hoặc .csv."),
        (
            "chuyen.xlsx",
            xlsx_bytes([[column for column in HEADER if column != "ETB"]]),
            "Thiếu cột: ETB.",
        ),
    ],
    ids=["csv-latin1", "pdf", "thieu-cot-etb"],
)
def test_wrong_file_is_template_mismatch(admin, name, data, detail):
    response = upload(admin, KIND, name, data)

    assert_refused(response, "IMPORT_TEMPLATE_MISMATCH", MISMATCH)
    assert response.json()["fields"] == {"file": [detail]}
    assert run_worker() == 0


def test_missing_etb_column_is_named(admin):
    data = xlsx_bytes([[column for column in HEADER if column != "ETB"]])

    response = upload(admin, KIND, "chuyen.xlsx", data)

    assert response.json()["fields"] == {"file": ["Thiếu cột: ETB."]}


def test_5001_rows_is_too_large(admin):
    line = ["MSC ANNA", "245N", "MSC", "1", "15/11/2026 12:00", "15/11/2026 14:00"]
    line += ["16/11/2026 08:00", "15/11/2026 08:00"]
    data = csv_bytes([HEADER, *([line] * 5001)])

    response = upload(admin, KIND, "chuyen.csv", data)

    assert_refused(response, "IMPORT_TOO_LARGE", "File vượt giới hạn 5.000 dòng.")


def test_5000_rows_is_accepted(admin):
    line = ["MSC ANNA", "245N", "MSC", "1", "15/11/2026 12:00", "15/11/2026 14:00"]
    line += ["16/11/2026 08:00", "15/11/2026 08:00"]

    response = upload(admin, KIND, "chuyen.csv", csv_bytes([HEADER, *([line] * 5000)]))

    assert response.status_code == HTTPStatus.ACCEPTED


def test_more_than_5_mb_is_too_large(admin):
    data = csv_bytes([HEADER]) + b"x" * (5 * 1024 * 1024)

    response = upload(admin, KIND, "chuyen.csv", data)

    assert_refused(response, "IMPORT_TOO_LARGE", "File vượt giới hạn 5 MB.")


# ---------------------------------------------------------------------------
# Dòng lỗi, trùng trong file, 0 dòng hợp lệ.
# ---------------------------------------------------------------------------


def test_row_errors_use_the_form_messages_and_other_rows_stay_valid(admin):
    checked = validated(
        admin,
        [
            row("A", "1", etb=datetime(2026, 11, 15, 11, 0)),  # noqa: DTZ001
            row("B", "2", berth="3"),
            row("C", "3", eta="31/02/2026 10:00"),
            row("D", "4"),
            row("E", "5", line=None),
        ],
    )

    assert statuses(checked["rows"]) == [
        (2, "ERROR", None),
        (3, "ERROR", None),
        (4, "ERROR", None),
        (5, "VALID", "CREATE"),
        (6, "ERROR", None),
    ]
    rows = checked["rows"]
    # ETB 11:00 trước ETA 12:00; cut-off 08:00 vẫn trước ETB.
    assert field_errors(rows[0]) == [("etb", ETB_BEFORE_ETA)]
    assert field_errors(rows[1]) == [("berth", BERTH_INVALID)]
    assert field_errors(rows[2]) == [("eta", MOMENT_INVALID)]
    assert field_errors(rows[4]) == [("line", REQUIRED)]
    assert {error["code"] for item in rows for error in item["errors"]} == {
        "VALIDATION_ERROR",
    }


def test_same_visit_twice_in_the_file_marks_the_later_row(admin):
    checked = validated(
        admin,
        [
            row("MSC ANNA", "245N"),
            row("B", "2"),
            row("C", "3"),
            row("msc  anna", "245n"),
        ],
    )

    assert statuses(checked["rows"]) == [
        (2, "VALID", "CREATE"),
        (3, "VALID", "CREATE"),
        (4, "VALID", "CREATE"),
        (5, "ERROR", None),
    ]
    assert field_errors(checked["rows"][3]) == [
        ("voyage_no", "Trùng chuyến với dòng 2."),
    ]


def test_corrected_copy_of_a_broken_row_is_not_a_duplicate(admin):
    """Dòng lỗi không giữ cặp (tên tàu, số chuyến): bản sửa ngay dưới vẫn nhập được."""
    checked = validated(
        admin,
        [row("MSC ANNA", "245N", eta="31/02/2026 10:00"), row("MSC ANNA", "245N")],
    )

    assert statuses(checked["rows"]) == [
        (2, "ERROR", None),
        (3, "VALID", "CREATE"),
    ]
    assert field_errors(checked["rows"][0]) == [("eta", MOMENT_INVALID)]


def test_snapshot_reads_visits_past_the_first_page(admin):
    """Hơn một trang (`MAX_LIMIT`) chuyến đã có: dòng trùng chuyến ở trang sau vẫn được
    nhận ra (UPDATE/UNCHANGED, không CREATE)."""
    VesselVisit.objects.bulk_create(
        VesselVisit(
            vessel_name=f"V{index:03d}",
            voyage_no="1A",
            line="MSC",
            berth=1,
            **SAMPLE_SCHEDULE,
        )
        for index in range(MAX_LIMIT + 2)
    )
    # Danh sách xếp theo ETA rồi tên tàu: V200, V201 nằm ở trang thứ hai.
    last, before_last = f"V{MAX_LIMIT + 1:03d}", f"V{MAX_LIMIT:03d}"

    checked = validated(admin, [row(last, "1A"), row(before_last, "1A", line="ONE")])

    assert statuses(checked["rows"]) == [
        (2, "VALID", "UNCHANGED"),
        (3, "VALID", "UPDATE"),
    ]


def test_commit_without_valid_rows_is_refused(admin):
    checked = validated(admin, [row("B", "2", berth="3")])

    response = commit(admin, checked["id"])

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "IMPORT_NO_VALID_ROWS"
    assert not VesselVisit.objects.exists()


def test_visit_created_in_d4_between_phases_is_updated(admin, schedule_calls):
    checked = validated(admin, [row("COSCO STAR", "88S", line="COSCO")])
    assert statuses(checked["rows"]) == [(2, "VALID", "CREATE")]
    # Giữa hai pha, có người thêm đúng chuyến này ở D4 (hãng tàu khác).
    created = admin.post(
        "/api/vessel-visits",
        data={
            "vessel_name": "Cosco Star",
            "voyage_no": "88s",
            "line": "Khác",
            "berth": 2,
            "eta": "2026-11-15T12:00:00+07:00",
            "etb": "2026-11-15T14:00:00+07:00",
            "etd": "2026-11-16T08:00:00+07:00",
            "cutoff": "2026-11-15T08:00:00+07:00",
        },
        content_type="application/json",
    )
    assert created.status_code == HTTPStatus.OK, created.json()

    done = committed(admin, checked["id"])

    assert statuses(done["commit_rows"]) == [(2, "VALID", "UPDATE")]
    visit = VesselVisit.objects.get()
    assert (visit.line, visit.berth, visit.version) == ("COSCO", 1, 2)
    # Lịch không đổi: hook không chạy.
    assert schedule_calls == []


def test_row_for_a_cancelled_visit_is_an_error_when_changed_and_unchanged_otherwise(
    admin,
    existing,
    schedule_calls,
):
    """Story 6.6: chuyến đã hủy. Dòng đổi lịch là dòng lỗi ở cả pha kiểm và pha ghi
    (chuyến hủy giữa hai pha); dòng giống hệt vẫn UNCHANGED, không lỗi, không gọi hàm
    sửa."""
    cancelled_message = "Chuyến MSC ANNA / 245N đã hủy, không sửa được."
    changed = row("MSC ANNA", "245N", etb=datetime(2026, 11, 15, 15, 0))  # noqa: DTZ001
    anna = existing["anna"]

    # Pha ghi: dòng hợp lệ lúc kiểm (UPDATE), chuyến bị hủy trước khi ghi.
    checked = validated(admin, [changed])
    assert statuses(checked["rows"]) == [(2, "VALID", "UPDATE")]
    VesselVisit.objects.filter(pk=anna.pk).update(cancelled_at=datetime.now(tz=UTC))

    done = committed(admin, checked["id"])

    assert done["commit"]["update"] == 0
    assert done["commit"]["skipped"] == 1
    assert field_errors(done["commit_rows"][0]) == [("vessel_name", cancelled_message)]

    # Pha kiểm: chuyến đã hủy sẵn; dòng đổi lịch lỗi, dòng giống hệt UNCHANGED.
    checked = validated(admin, [changed, row(" msc anna ", "245n")])
    assert statuses(checked["rows"]) == [(2, "ERROR", None), (3, "VALID", "UNCHANGED")]
    assert field_errors(checked["rows"][0]) == [("vessel_name", cancelled_message)]
    assert field_errors(checked["rows"][1]) == []

    done = committed(admin, checked["id"])

    assert done["commit"]["unchanged"] == 1
    assert done["commit"]["skipped"] == 0
    anna.refresh_from_db()
    assert anna.version == 1
    for name, expected in SAMPLE_SCHEDULE.items():
        assert getattr(anna, name) == expected
    assert not AuditEntry.objects.filter(action="VESSEL_VISIT_UPDATE").exists()
    assert schedule_calls == []


# ---------------------------------------------------------------------------
# Tiêu chí chấp nhận.
# ---------------------------------------------------------------------------


def test_filled_template_imports_two_visits_logged_as_system(admin, dispatcher):
    template = admin.get(f"{URL}/templates/{KIND}")
    assert template.status_code == HTTPStatus.OK
    workbook = load_workbook(io.BytesIO(template.content))
    sheet = workbook.worksheets[0]
    assert [cell.value for cell in sheet[1]] == HEADER
    assert sheet.max_row == 1
    sheet.append(row("COSCO STAR", "88S"))
    sheet.append(row("ONE APUS", "012E", berth=2))
    buffer = io.BytesIO()
    workbook.save(buffer)

    import_id = start(admin, [], data=buffer.getvalue())
    run_worker()
    done = committed(admin, import_id)

    assert done["commit"]["create"] == 2  # noqa: PLR2004
    listed = admin.get("/api/vessel-visits").json()
    assert sorted(item["vessel_name"] for item in listed["items"]) == [
        "COSCO STAR",
        "ONE APUS",
    ]
    audit = admin.get("/api/audit-entries", {"object_type": "VesselVisit"}).json()
    assert [
        (entry["actor_kind"], entry["actor_label"], entry["on_behalf_of"])
        for entry in audit["items"]
    ] == [("SYSTEM", "Hệ thống", dispatcher.pk)] * 2


def test_errors_file_has_the_error_rows_with_row_number_and_message(admin):
    checked = validated(
        admin,
        [
            row("A", "1"),
            row("B", "2", berth="3"),
            row("C", "3", etb=datetime(2026, 11, 15, 11, 0)),  # noqa: DTZ001
        ],
    )

    response = admin.get(f"{URL}/{checked['id']}/errors")

    assert response.status_code == HTTPStatus.OK
    sheet = read_xlsx(response.content)["Dòng lỗi"]
    assert sheet[0] == [*HEADER, "Dòng", "Lỗi"]
    assert sheet[1] == [
        "B",
        "2",
        "MSC",
        "3",
        "2026-11-15T12:00:00",
        "2026-11-15T14:00:00",
        "2026-11-16T08:00:00",
        "2026-11-15T08:00:00",
        3,
        f"Bến: {BERTH_INVALID}",
    ]
    assert sheet[2][-2:] == [4, f"ETB: {ETB_BEFORE_ETA}"]
    assert len(sheet) == 3  # noqa: PLR2004
