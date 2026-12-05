"""I/O Matrix story 2.11 phần A: import container `CONTAINERS` qua pipeline chung.

Gọi API qua `django.test.Client` (chuỗi middleware thật); worker chạy bằng
`claim_next` + `run_task` (`import_helpers.run_worker`). Ca dùng chung của pipeline
(đọc file, commit hai lần, lỗi bất ngờ, quyền) ở
`mis/common/tests/test_imports_pipeline.py`.
"""

from __future__ import annotations

import io
from datetime import timedelta
from decimal import Decimal
from http import HTTPStatus
from typing import Any

import pytest
from django.test import Client
from openpyxl import load_workbook

from mis.audit.models import AuditEntry
from mis.catalog.models import VesselVisit
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.tests.factories import SAMPLE_SCHEDULE
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.pagination import MAX_LIMIT
from mis.common.roles import Role
from mis.common.tests.import_helpers import URL
from mis.common.tests.import_helpers import commit
from mis.common.tests.import_helpers import get_import
from mis.common.tests.import_helpers import read_xlsx
from mis.common.tests.import_helpers import run_worker
from mis.common.tests.import_helpers import upload
from mis.common.tests.import_helpers import xlsx_bytes
from mis.containers import services
from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.rules.iso6346 import CHECK_DIGIT_WRONG
from mis.containers.rules.visit import IMDG_REQUIRED
from mis.containers.rules.visit import NOT_IN_LIST
from mis.containers.rules.visit import TEMPERATURE_NOT_REEFER
from mis.containers.rules.visit import Stage
from mis.containers.rules.visit import visit_conflict_message
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

KIND = "CONTAINERS"
HEADER = [
    "Số container",
    "Hướng hàng",
    "Loại hàng",
    "Lớp IMDG",
    "VGM (kg)",
    "Nhiệt độ cài đặt (°C)",
    "Số seal",
    "Tên tàu",
    "Số chuyến",
    "Cảng đích (POD)",
    "Hãng tàu",
]
FIELDS = [
    "number",
    "direction",
    "kind",
    "imdg_class",
    "vgm_kg",
    "set_temperature_c",
    "seal_no",
    "vessel_name",
    "voyage_no",
    "pod",
    "line",
]
MAX_VGM = 30_480
NUMBER_A = container_number(1, "EZI")
NUMBER_B = container_number(2, "EZI")
NUMBER_C = container_number(3, "EZI")


@pytest.fixture(autouse=True)
def _max_vgm(settings):
    settings.MIS_MAX_VGM_KG = MAX_VGM


@pytest.fixture
def dispatcher(db):
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def admin(dispatcher) -> Client:
    """Phiên Điều độ/Quản trị, qua chuỗi middleware thật."""
    client = Client()
    client.force_login(dispatcher)
    return client


def row(number: str, **overrides: Any) -> list[Any]:
    """Một dòng của file mẫu: mặc định hàng xuất GP, các cột khác trống."""
    values: dict[str, Any] = {
        "number": number,
        "direction": "EXPORT",
        "kind": "GP",
        **overrides,
    }
    return [values.get(field) for field in FIELDS]


def start(client, rows: list[list[Any]], data: bytes | None = None) -> int:
    if data is None:
        data = xlsx_bytes([HEADER, *rows])
    response = upload(client, KIND, "container.xlsx", data)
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


def counts() -> tuple[int, int, int]:
    return Container.objects.count(), AuditEntry.objects.count(), Alert.objects.count()


def new_entries(before: int) -> list[AuditEntry]:
    return list(AuditEntry.objects.order_by("id")[before:])


# ---------------------------------------------------------------------------
# Luồng thật và tiêu chí chấp nhận.
# ---------------------------------------------------------------------------


def test_filled_template_creates_two_expected_visits_logged_as_system(
    admin,
    dispatcher,
):
    visit = create_vessel_visit("E2E ANNA", "245N")
    template = admin.get(f"{URL}/templates/{KIND}")
    assert template.status_code == HTTPStatus.OK
    workbook = load_workbook(io.BytesIO(template.content))
    sheet = workbook.worksheets[0]
    assert [cell.value for cell in sheet[1]] == HEADER
    sheet.append(row(NUMBER_A, vgm_kg=20_400, pod="sgsin", line="MSC"))
    sheet.append(
        row(
            NUMBER_B,
            direction="IMPORT",
            vessel_name="e2e  anna",
            voyage_no="245n",
        ),
    )
    buffer = io.BytesIO()
    workbook.save(buffer)
    before = counts()

    import_id = start(admin, [], data=buffer.getvalue())
    assert run_worker() == 1
    checked = get_import(admin, import_id)

    # Pha kiểm không ghi gì.
    assert counts() == before
    assert checked["validation"] == {
        "total": 2,
        "valid": 2,
        "errors": 0,
        "create": 2,
        "update": 0,
        "unchanged": 0,
    }
    assert statuses(checked["rows"]) == [(2, "VALID", "CREATE"), (3, "VALID", "CREATE")]

    done = committed(admin, import_id)

    assert done["commit"] == {
        "total": 2,
        "create": 2,
        "update": 0,
        "unchanged": 0,
        "skipped": 0,
    }
    first = Container.objects.get(number=NUMBER_A)
    assert (first.stage, first.direction, first.kind, first.vgm_kg, first.pod) == (
        "EXPECTED",
        "EXPORT",
        "GP",
        20_400,
        "SGSIN",
    )
    second = Container.objects.get(number=NUMBER_B)
    assert (second.stage, second.direction, second.vessel_visit_id) == (
        "EXPECTED",
        "IMPORT",
        visit.pk,
    )
    # D7 tìm thấy.
    for number in (NUMBER_A, NUMBER_B):
        lookup = admin.get(f"/api/containers/{number}")
        assert lookup.status_code == HTTPStatus.OK, lookup.json()
        assert [item["stage"] for item in lookup.json()["visits"]] == ["EXPECTED"]
    # S3: hai dòng CONTAINER_VISIT_CREATE, "Hệ thống" thay mặt người import.
    audit = admin.get("/api/audit-entries", {"object_type": "Container"}).json()
    assert sorted(
        (
            entry["action"],
            entry["object_code"],
            entry["actor_kind"],
            entry["actor_label"],
            entry["on_behalf_of"],
        )
        for entry in audit["items"]
    ) == [
        ("CONTAINER_VISIT_CREATE", NUMBER_A, "SYSTEM", "Hệ thống", dispatcher.pk),
        ("CONTAINER_VISIT_CREATE", NUMBER_B, "SYSTEM", "Hệ thống", dispatcher.pk),
    ]
    entry = AuditEntry.objects.get(object_code=NUMBER_A)
    assert entry.object_id == first.pk
    assert entry.before is None
    assert entry.after["stage"] == "EXPECTED"
    assert entry.after["vgm_kg"] == 20_400  # noqa: PLR2004


def test_template_has_eleven_columns_in_order_with_hints(admin):
    response = admin.get(f"{URL}/templates/{KIND}")

    assert response.status_code == HTTPStatus.OK
    assert response["Content-Disposition"] == (
        'attachment; filename="mau-import-containers.xlsx"'
    )
    sheets = read_xlsx(response.content)
    assert sheets["Dữ liệu"] == [HEADER]
    guide = sheets["Hướng dẫn"]
    assert [line[0] for line in guide[1:12]] == HEADER
    assert [line[1] for line in guide[1:12]] == FIELDS
    assert [line[2] for line in guide[1:12]] == ["Có"] * 3 + ["Không"] * 8
    assert guide[5][3] == "Số nguyên"
    assert "EXPORT (Xuất), IMPORT (Nhập) hoặc EMPTY (Rỗng)" in guide[2][4]
    assert "GP, RF hoặc DG." in guide[3][4]
    assert "-18,5" in guide[6][4]
    # Mỗi cột có gợi ý giá trị nhận, ngoài câu chung của kiểu ô.
    for line in guide[1:12]:
        assert len(line[4]) > len("Chữ tự do. "), line


def test_kinds_lists_containers(admin):
    items = {item["kind"]: item for item in admin.get(f"{URL}/kinds").json()["items"]}

    assert items[KIND]["label"] == "Container"
    assert [column["header"] for column in items[KIND]["columns"]] == HEADER
    assert [column["required"] for column in items[KIND]["columns"]] == [True] * 3 + [
        False,
    ] * 8


# ---------------------------------------------------------------------------
# Dòng lỗi.
# ---------------------------------------------------------------------------


def test_row_errors_are_reported_on_their_column(admin):
    create_vessel_visit("MSC ANNA", "245N")
    before = counts()

    checked = validated(
        admin,
        [
            row("TCXU0759540"),
            row(NUMBER_A, kind="DG"),
            row(NUMBER_B, vessel_name="MSC ZZZ", voyage_no="1N"),
            row(NUMBER_C, vessel_name="MSC ANNA"),
            row(container_number(4, "EZI"), direction="Ngang", kind="XX"),
            row(container_number(5, "EZI"), set_temperature_c="5"),
            row(container_number(6, "EZI"), vgm_kg="nặng"),
            row(container_number(7, "EZI"), voyage_no="245N"),
        ],
    )

    assert counts() == before
    assert checked["validation"]["valid"] == 0
    rows = checked["rows"]
    assert field_errors(rows[0]) == [("number", CHECK_DIGIT_WRONG)]
    assert field_errors(rows[1]) == [("imdg_class", IMDG_REQUIRED)]
    assert field_errors(rows[2]) == [
        ("vessel_name", "Không có chuyến MSC ZZZ / 1N ở Tàu/chuyến."),
    ]
    pair = "Nhập cả Tên tàu và Số chuyến, hoặc để trống cả hai."
    assert field_errors(rows[3]) == [("voyage_no", pair)]
    assert field_errors(rows[4]) == [("direction", NOT_IN_LIST), ("kind", NOT_IN_LIST)]
    assert field_errors(rows[5]) == [("set_temperature_c", TEMPERATURE_NOT_REEFER)]
    assert field_errors(rows[6]) == [("vgm_kg", "Phải là số nguyên.")]
    assert field_errors(rows[7]) == [("vessel_name", pair)]


def test_cancelled_vessel_visit_is_a_row_error(admin):
    """Story 6.6 phần B: chuyến đã hủy bị báo ở "Tên tàu"; không ghi gì."""
    visit = create_vessel_visit("MSC ANNA", "245N")
    VesselVisit.objects.filter(pk=visit.pk).update(cancelled_at=visit.eta)
    before = counts()

    checked = validated(
        admin,
        [row(NUMBER_A, vessel_name="msc anna", voyage_no="245n")],
    )

    assert counts() == before
    assert field_errors(checked["rows"][0]) == [
        ("vessel_name", "Chuyến MSC ANNA / 245N đã hủy."),
    ]


def test_vessel_visit_cancelled_between_phases_skips_the_row(admin):
    visit = create_vessel_visit("MSC ANNA", "245N")
    checked = validated(
        admin,
        [row(NUMBER_A, vessel_name="MSC ANNA", voyage_no="245N"), row(NUMBER_B)],
    )
    assert statuses(checked["rows"]) == [
        (2, "VALID", "CREATE"),
        (3, "VALID", "CREATE"),
    ]
    VesselVisit.objects.filter(pk=visit.pk).update(cancelled_at=visit.eta)

    done = committed(admin, checked["id"])

    skipped, written = done["commit_rows"]
    assert skipped["status"] == "ERROR"
    assert [error["field"] for error in skipped["errors"]] == ["vessel_name"]
    assert "đã hủy" in skipped["errors"][0]["message"]
    assert written["action"] == "CREATE"
    assert not Container.objects.filter(number=NUMBER_A).exists()


def test_missing_required_cells(admin):
    checked = validated(admin, [row(NUMBER_A, direction=None, kind=None)])

    assert field_errors(checked["rows"][0]) == [
        ("direction", "Bắt buộc nhập."),
        ("kind", "Bắt buộc nhập."),
    ]


def test_vietnamese_labels_and_comma_decimal_are_accepted(admin):
    checked = validated(
        admin,
        [
            row(NUMBER_A, direction="xuất", kind="rf", set_temperature_c="-18,5"),
            row(NUMBER_B, direction=" NHẬP ", kind="Dg", imdg_class=3),
            row(NUMBER_C, direction="Rỗng", kind="gp"),
            # Ô số của Excel ở cột chữ: TEXT đổi -18.5 thành "-18.5".
            row(
                container_number(4, "EZI"),
                direction="export",
                kind="RF",
                set_temperature_c=-18.5,
            ),
            # Gõ không dấu.
            row(container_number(5, "EZI"), direction="Nhap"),
        ],
    )

    assert statuses(checked["rows"]) == [
        (2, "VALID", "CREATE"),
        (3, "VALID", "CREATE"),
        (4, "VALID", "CREATE"),
        (5, "VALID", "CREATE"),
        (6, "VALID", "CREATE"),
    ]
    committed(admin, checked["id"])
    stored = {
        item["number"]: item
        for item in Container.objects.values(
            "number",
            "direction",
            "kind",
            "imdg_class",
            "set_temperature_c",
        )
    }
    assert stored[NUMBER_A]["direction"] == "EXPORT"
    assert stored[NUMBER_A]["kind"] == "RF"
    assert stored[NUMBER_A]["set_temperature_c"] == Decimal("-18.5")
    assert (stored[NUMBER_B]["direction"], stored[NUMBER_B]["kind"]) == (
        "IMPORT",
        "DG",
    )
    assert stored[NUMBER_B]["imdg_class"] == "3"
    assert stored[NUMBER_C]["direction"] == "EMPTY"
    assert stored[container_number(4, "EZI")]["set_temperature_c"] == Decimal("-18.5")
    assert stored[container_number(5, "EZI")]["direction"] == "IMPORT"


def test_vessel_visit_beyond_the_first_page_is_found(admin):
    """Snapshot đọc mọi trang chuyến (`list_vessel_visits` theo trang MAX_LIMIT): chuyến
    có ETA muộn nhất nằm ở trang sau vẫn tìm được."""
    VesselVisit.objects.bulk_create(
        VesselVisit(
            vessel_name=f"MSC BULK {index}",
            voyage_no="1N",
            line="MSC",
            berth=1,
            **SAMPLE_SCHEDULE,
        )
        for index in range(MAX_LIMIT)
    )
    later = {
        name: moment + timedelta(days=1) for name, moment in SAMPLE_SCHEDULE.items()
    }
    last = create_vessel_visit("ZIM LAST", "9S", **later)

    checked = validated(
        admin,
        [row(NUMBER_A, vessel_name="Zim Last", voyage_no="9s")],
    )

    assert statuses(checked["rows"]) == [(2, "VALID", "CREATE")]
    committed(admin, checked["id"])
    assert Container.objects.get(number=NUMBER_A).vessel_visit_id == last.pk


def test_duplicate_number_in_file_only_valid_rows_hold_the_number(admin):
    checked = validated(
        admin,
        [
            row(NUMBER_A),
            row(NUMBER_B, kind="DG"),  # lỗi: thiếu lớp IMDG
            row(NUMBER_B),  # bản sửa của dòng 3: hợp lệ
            # Cùng số dòng 2, viết khác (khoảng trắng, chữ thường).
            row(" ezi u 000001 " + NUMBER_A[-1]),
        ],
    )

    assert statuses(checked["rows"]) == [
        (2, "VALID", "CREATE"),
        (3, "ERROR", None),
        (4, "VALID", "CREATE"),
        (5, "ERROR", None),
    ]
    assert field_errors(checked["rows"][3]) == [
        ("number", "Trùng số container với dòng 2."),
    ]


# ---------------------------------------------------------------------------
# Lượt đang mở cùng số.
# ---------------------------------------------------------------------------


def test_open_visit_in_yard_is_a_visit_conflict_at_preview(admin):
    create_container(NUMBER_A, stage="IN_YARD", direction="EXPORT")
    create_container(NUMBER_B, stage="EXPECTED", direction="IMPORT")

    checked = validated(admin, [row(NUMBER_A), row(NUMBER_B)])

    first, second = checked["rows"]
    assert first["status"] == "ERROR"
    assert first["errors"] == [
        {
            "field": "number",
            "code": "VISIT_CONFLICT",
            "message": visit_conflict_message(
                NUMBER_A,
                Stage.IN_YARD,
                BlockDirection.EXPORT,
            ),
        },
    ]
    # EXPECTED khác hướng hàng: cũng không dùng lại được.
    assert second["errors"][0]["code"] == "VISIT_CONFLICT"
    assert second["errors"][0]["message"] == visit_conflict_message(
        NUMBER_B,
        Stage.EXPECTED,
        BlockDirection.IMPORT,
    )


def test_closed_visit_does_not_block_a_new_one(admin):
    create_container(NUMBER_A, stage="DEPARTED", exit_via="GATE")

    checked = validated(admin, [row(NUMBER_A)])

    assert statuses(checked["rows"]) == [(2, "VALID", "CREATE")]
    committed(admin, checked["id"])
    assert sorted(Container.objects.values_list("stage", flat=True)) == [
        "DEPARTED",
        "EXPECTED",
    ]


def test_compatible_open_visit_update_and_unchanged(admin):
    """Seal khác: UPDATE, Alert ATTRIBUTE_MISMATCH, seal cũ giữ nguyên. Điền trường
    trống: UPDATE. Giống hệt: UNCHANGED, không nhật ký."""
    mismatch = create_container(NUMBER_A, seal_no="SEAL-1", pod="SGSIN")
    filled = create_container(NUMBER_B)
    same = create_container(NUMBER_C, seal_no="SEAL-3", vgm_kg=20_000)
    container_before, audit_before, _ = counts()

    checked = validated(
        admin,
        [
            row(NUMBER_A, seal_no="SEAL-9"),
            row(NUMBER_B, pod="vnsgn", line="MSC"),
            row(NUMBER_C, seal_no="seal-3", vgm_kg=20_000),
        ],
    )

    assert statuses(checked["rows"]) == [
        (2, "VALID", "UPDATE"),
        (3, "VALID", "UPDATE"),
        (4, "VALID", "UNCHANGED"),
    ]
    assert AuditEntry.objects.count() == audit_before

    done = committed(admin, checked["id"])

    assert statuses(done["commit_rows"]) == [
        (2, "VALID", "UPDATE"),
        (3, "VALID", "UPDATE"),
        (4, "VALID", "UNCHANGED"),
    ]
    assert Container.objects.count() == container_before
    mismatch.refresh_from_db()
    assert mismatch.seal_no == "SEAL-1"
    alert = Alert.objects.get(container=mismatch)
    assert alert.kind == "ATTRIBUTE_MISMATCH"
    assert alert.data == {"fields": {"seal_no": {"old": "SEAL-1", "new": "SEAL-9"}}}
    filled.refresh_from_db()
    assert (filled.pod, filled.line) == ("VNSGN", "MSC")
    assert not Alert.objects.filter(container__in=[filled, same]).exists()

    entries = new_entries(audit_before)
    assert [(entry.action, entry.object_code) for entry in entries] == [
        ("CONTAINER_VISIT_UPDATE", NUMBER_A),
        ("CONTAINER_VISIT_UPDATE", NUMBER_B),
    ]
    assert entries[0].before == {}
    assert entries[0].after == {"alerts_opened": ["ATTRIBUTE_MISMATCH"]}
    assert entries[1].before == {"pod": None, "line": None}
    assert entries[1].after == {"pod": "VNSGN", "line": "MSC"}

    # Nhập lại đúng file đó: Alert đã mở, không đổi gì nữa.
    again = committed(admin, validated(admin, [row(NUMBER_A, seal_no="SEAL-9")])["id"])
    assert statuses(again["commit_rows"]) == [(2, "VALID", "UNCHANGED")]
    assert Alert.objects.filter(container=mismatch).count() == 1
    assert len(new_entries(audit_before)) == 2  # noqa: PLR2004


def test_vgm_over_limit_is_valid_and_opens_an_alert(admin):
    checked = validated(admin, [row(NUMBER_A, vgm_kg=31_000)])

    assert statuses(checked["rows"]) == [(2, "VALID", "CREATE")]
    assert not Alert.objects.exists()

    committed(admin, checked["id"])

    container = Container.objects.get(number=NUMBER_A)
    assert container.vgm_kg == 31_000  # noqa: PLR2004
    assert list(Alert.objects.filter(container=container).values_list("kind")) == [
        ("VGM_EXCEEDED",),
    ]
    entry = AuditEntry.objects.get(action="CONTAINER_VISIT_CREATE")
    assert entry.after["alerts_opened"] == ["VGM_EXCEEDED"]


# ---------------------------------------------------------------------------
# Dữ liệu đổi giữa hai pha.
# ---------------------------------------------------------------------------


def test_visit_changed_between_phases_is_skipped_others_written(admin):
    container = create_container(NUMBER_A)
    checked = validated(admin, [row(NUMBER_A), row(NUMBER_B)])
    assert statuses(checked["rows"]) == [
        (2, "VALID", "UNCHANGED"),
        (3, "VALID", "CREATE"),
    ]
    # Giữa hai pha, lượt vào bãi.
    Container.objects.filter(pk=container.pk).update(stage="IN_YARD")

    done = committed(admin, checked["id"])

    assert done["commit"]["skipped"] == 1
    skipped, written = done["commit_rows"]
    assert skipped["status"] == "ERROR"
    assert skipped["errors"][0]["code"] == "VISIT_CONFLICT"
    assert skipped["errors"][0]["field"] == "number"
    assert (written["status"], written["action"]) == ("VALID", "CREATE")
    assert Container.objects.filter(number=NUMBER_B, stage="EXPECTED").exists()


def test_ensure_visit_is_the_last_guard_at_commit(admin, monkeypatch):
    """Snapshot của lần ghi không thấy lượt đang mở (đổi đúng lúc kiểm lại và ghi):
    `ensure_visit` vẫn từ chối, dòng bị bỏ kèm câu VISIT_CONFLICT."""
    checked = validated(admin, [row(NUMBER_A), row(NUMBER_B)])
    create_container(NUMBER_A, stage="IN_YARD")
    monkeypatch.setattr(services, "open_visits", lambda numbers=None: {})

    done = committed(admin, checked["id"])

    skipped, written = done["commit_rows"]
    assert skipped["errors"] == [
        {
            "field": "number",
            "code": "VISIT_CONFLICT",
            "message": visit_conflict_message(
                NUMBER_A,
                Stage.IN_YARD,
                BlockDirection.EXPORT,
            ),
        },
    ]
    assert written["action"] == "CREATE"
    assert not AuditEntry.objects.filter(object_code=NUMBER_A).exists()


def test_errors_file_lists_container_error_rows(admin):
    checked = validated(admin, [row(NUMBER_A), row("TCXU0759540")])

    response = admin.get(f"{URL}/{checked['id']}/errors")

    assert response.status_code == HTTPStatus.OK
    sheet = read_xlsx(response.content)["Dòng lỗi"]
    assert sheet[0] == [*HEADER, "Dòng", "Lỗi"]
    assert sheet[1][0] == "TCXU0759540"
    assert sheet[1][-2:] == [3, f"Số container: {CHECK_DIGIT_WRONG}"]


# ---------------------------------------------------------------------------
# Hàm đọc của services.
# ---------------------------------------------------------------------------


def test_open_visits_reads_only_open_visits():
    create_container(NUMBER_A, stage="DEPARTED", exit_via="GATE")
    open_a = create_container(NUMBER_A, seal_no="S1", set_temperature_c=None)
    create_container(NUMBER_B, stage="VOID")
    create_container(NUMBER_C, stage="IN_YARD", direction="IMPORT", kind="RF")

    visits = services.open_visits()

    assert set(visits) == {NUMBER_A, NUMBER_C}
    assert visits[NUMBER_A].id == open_a.pk
    assert visits[NUMBER_A].stage == Stage.EXPECTED
    assert visits[NUMBER_A].attributes.seal_no == "S1"
    assert visits[NUMBER_A].attributes.pod is None
    assert visits[NUMBER_C].direction == BlockDirection.IMPORT
    assert set(services.open_visits([NUMBER_C])) == {NUMBER_C}
