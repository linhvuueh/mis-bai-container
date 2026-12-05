"""I/O Matrix story 2.3 phần A: `GET /api/vessel-visits` (`list_vessel_visits`),
`POST /api/vessel-visits` (`create_vessel_visit`) và `PATCH /api/vessel-visits/{id}`
(`update_vessel_visit`).

Mỗi dòng I/O Matrix (trừ "Meta", ở `mis/common/tests/test_meta.py`) có test ở đây, kèm
tiêu chí chấp nhận "thêm với giờ +07:00 thì GET trả cùng khoảnh khắc". Gọi qua
`django.test.Client` (chuỗi middleware thật). Ca đồng thời chạy thật trên PostgreSQL:
`django_db(transaction=True)`, hai luồng (mỗi luồng một kết nối), gọi vỏ `@entrypoint`.
"""

from __future__ import annotations

import threading
import unicodedata
from dataclasses import replace
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import IntegrityError

from mis.audit.models import AuditEntry
from mis.catalog import services as catalog_services
from mis.catalog.models import VesselVisit
from mis.catalog.rules.vessel_visit import NewVesselVisit
from mis.catalog.rules.vessel_visit import VesselSchedule
from mis.catalog.rules.vessel_visit import VesselVisitChanges
from mis.catalog.tests.factories import SAMPLE_SCHEDULE
from mis.catalog.tests.factories import create_vessel_visit
from mis.catalog.tests.factories import schedule_with_cutoff
from mis.common.actors import user_actor
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes
from mis.operations import services
from mis.operations.schemas import MAX_OFFSET
from mis.operations.tests.helpers import client_for

if TYPE_CHECKING:
    from django.test import Client

    from mis.common.actors import Actor

pytestmark = pytest.mark.django_db

URL = "/api/vessel-visits"

REQUIRED = "Bắt buộc nhập."
VOYAGE_NO_INVALID = (
    "Số chuyến dài 1 đến 20 ký tự, chỉ gồm chữ không dấu, số, dấu gạch ngang và dấu "
    "gạch chéo, có ít nhất một chữ hoặc số (vd. 245N, 2611-S)."
)
BERTH_INVALID = "Bến là 1 hoặc 2."
MOMENT_INVALID = (
    "Nhập ngày giờ dạng ISO-8601 có múi giờ (vd. 2026-11-15T14:00:00+07:00)."
)
WITHOUT_TIMEZONE = "Thiếu múi giờ. Ghi kèm múi giờ (vd. 2026-11-15T14:00:00+07:00)."
ETB_BEFORE_ETA = "ETB phải bằng hoặc sau ETA."
ETD_BEFORE_ETB = "ETD phải bằng hoặc sau ETB."
CUTOFF_NOT_BEFORE_ETB = "Cut-off phải trước ETB."
VISIT_TAKEN = "Tàu này đã có chuyến cùng số chuyến. Nhập số chuyến khác."

READERS = (Role.DISPATCHER_ADMIN, Role.MANAGER, Role.CUSTOMER, Role.GATE)
WRITE_ROLES_DENIED = [role for role in Role if role is not Role.DISPATCHER_ADMIN]
ITEM_FIELDS = {
    "id",
    "vessel_name",
    "voyage_no",
    "line",
    "berth",
    "eta",
    "etb",
    "etd",
    "cutoff",
    "version",
    "cancelled_at",
}

# Thân thêm chuyến hợp lệ, giờ Việt Nam (+07:00): cùng khoảnh khắc với
# `SAMPLE_SCHEDULE` (UTC).
BODY: dict[str, Any] = {
    "vessel_name": "msc  anna",
    "voyage_no": "245n",
    "line": "MSC",
    "berth": 1,
    "eta": "2026-11-15T12:00:00+07:00",
    "etb": "2026-11-15T14:00:00+07:00",
    "etd": "2026-11-16T08:00:00+07:00",
    "cutoff": "2026-11-15T08:00:00+07:00",
}
# `after` của `VESSEL_VISIT_CREATE` cho `BODY`.
CREATED_AUDIT = {
    "vessel_name": "MSC ANNA",
    "voyage_no": "245N",
    "line": "MSC",
    "berth": 1,
    "eta": "2026-11-15T05:00:00+00:00",
    "etb": "2026-11-15T07:00:00+00:00",
    "etd": "2026-11-16T01:00:00+00:00",
    "cutoff": "2026-11-15T01:00:00+00:00",
}


def send(client: Client, method: str, path: str, body: Any):
    return getattr(client, method)(
        f"{URL}{path}",
        data=body,
        content_type="application/json",
    )


def create(client: Client, **overrides: Any):
    return send(client, "post", "", {**BODY, **overrides})


def patch(client: Client, visit_id: object, body: dict[str, Any]):
    return send(client, "patch", f"/{visit_id}", body)


def moment(value: str) -> datetime:
    """Thời điểm trong phản hồi: ISO-8601 ở UTC (`Z` hoặc `+00:00`), như mô tả
    OpenAPI."""
    assert value.endswith(("Z", "+00:00")), value
    parsed = datetime.fromisoformat(value)
    assert parsed.utcoffset() == timedelta(0), value
    return parsed


def visit_state() -> list[dict[str, Any]]:
    """Mọi dòng VesselVisit (để so "không đổi gì")."""
    return [dict(row) for row in VesselVisit.objects.order_by("pk").values()]


def assert_validation(response, fields: dict) -> None:
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.json()
    assert response.json() == {
        "code": "VALIDATION_ERROR",
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": fields,
    }


def assert_stale(response) -> None:
    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "STALE_VERSION",
        "message": ERROR_MESSAGES[ErrorCode.STALE_VERSION],
        "fields": {},
    }


@pytest.fixture
def schedule_calls(monkeypatch) -> list[tuple[int, VesselSchedule, VesselSchedule]]:
    """Ghi lại mỗi lần `after_vessel_schedule_change` (hook của Epic 6) được gọi."""
    calls: list[tuple[int, VesselSchedule, VesselSchedule]] = []

    def record(
        actor: Actor,
        visit_id: int,
        before: VesselSchedule,
        after: VesselSchedule,
        **_: object,
    ) -> None:
        calls.append((visit_id, before, after))

    monkeypatch.setattr(services, "after_vessel_schedule_change", record)
    return calls


# ---------------------------------------------------------------------------
# Thêm.
# ---------------------------------------------------------------------------


def test_create_stores_uppercase_names_utc_moments_version_1(admin, dispatcher):
    response = create(admin)

    assert response.status_code == HTTPStatus.OK, response.json()
    body = response.json()
    visit = VesselVisit.objects.get()
    assert set(body) == ITEM_FIELDS
    assert body["id"] == visit.pk
    assert (body["vessel_name"], body["voyage_no"], body["line"], body["berth"]) == (
        "MSC ANNA",
        "245N",
        "MSC",
        1,
    )
    assert body["version"] == 1
    for name, expected in SAMPLE_SCHEDULE.items():
        assert moment(body[name]) == expected
        assert getattr(visit, name) == expected
    assert (visit.vessel_name, visit.voyage_no, visit.version) == (
        "MSC ANNA",
        "245N",
        1,
    )
    entry = AuditEntry.objects.get()
    assert entry.action == "VESSEL_VISIT_CREATE"
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "VesselVisit",
        visit.pk,
        "MSC ANNA / 245N",
    )
    assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
        "USER",
        dispatcher.pk,
        "dieu.do",
    )
    assert entry.before is None
    assert entry.after == CREATED_AUDIT


def test_line_keeps_its_letters_and_unknown_fields_are_ignored(admin):
    response = create(admin, line="  Maersk Line ", id=99, version=7)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["line"] == "Maersk Line"
    assert response.json()["version"] == 1
    assert response.json()["id"] != 99  # noqa: PLR2004


def test_acceptance_moments_sent_at_plus_7_come_back_as_the_same_instant(admin):
    """Tiêu chí chấp nhận: thêm với giờ +07:00; GET trả cùng khoảnh khắc, dạng ISO-8601
    có múi giờ."""
    created = create(admin)

    items = client_for(Role.CUSTOMER).get(URL).json()["items"]

    assert created.status_code == HTTPStatus.OK
    [item] = items
    for name in ("eta", "etb", "etd", "cutoff"):
        sent = datetime.fromisoformat(BODY[name])
        assert moment(item[name]) == sent, name
    assert moment(item["etb"]).astimezone(UTC) == datetime(
        2026,
        11,
        15,
        7,
        0,
        tzinfo=UTC,
    )


# ---------------------------------------------------------------------------
# Thiếu, sai định dạng.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "fields"),
    [
        ({"eta": "2026-11-15T12:00:00"}, {"eta": [WITHOUT_TIMEZONE]}),
        ({"cutoff": "2026-11-15"}, {"cutoff": [WITHOUT_TIMEZONE]}),
        ({"etb": "15/11/2026 14:00"}, {"etb": [MOMENT_INVALID]}),
        ({"etd": ""}, {"etd": [REQUIRED]}),
        ({"berth": 3}, {"berth": [BERTH_INVALID]}),
        ({"berth": 0}, {"berth": [BERTH_INVALID]}),
        ({"voyage_no": "245#N"}, {"voyage_no": [VOYAGE_NO_INVALID]}),
        ({"voyage_no": "245 N"}, {"voyage_no": [VOYAGE_NO_INVALID]}),
        ({"voyage_no": "A" * 21}, {"voyage_no": [VOYAGE_NO_INVALID]}),
        ({"voyage_no": "--//"}, {"voyage_no": [VOYAGE_NO_INVALID]}),
        ({"voyage_no": "  "}, {"voyage_no": [REQUIRED]}),
        ({"vessel_name": " "}, {"vessel_name": [REQUIRED]}),
        ({"vessel_name": "A" * 61}, {"vessel_name": ["Tối đa 60 ký tự."]}),
        ({"vessel_name": "MSC\x00ANNA"}, {"vessel_name": ["Có ký tự không hợp lệ."]}),
        ({"line": ""}, {"line": [REQUIRED]}),
        ({"line": "x" * 61}, {"line": ["Tối đa 60 ký tự."]}),
    ],
    ids=[
        "eta-khong-mui-gio",
        "cutoff-chi-ngay",
        "etb-sai-dinh-dang",
        "etd-rong",
        "ben-3",
        "ben-0",
        "so-chuyen-ky-tu-la",
        "so-chuyen-dau-cach",
        "so-chuyen-21",
        "so-chuyen-chi-dau",
        "so-chuyen-rong",
        "ten-tau-rong",
        "ten-tau-61",
        "ten-tau-nul",
        "hang-tau-rong",
        "hang-tau-61",
    ],
)
def test_wrong_field_is_422_on_that_field_and_creates_nothing(admin, overrides, fields):
    response = create(admin, **overrides)

    assert_validation(response, fields)
    assert not VesselVisit.objects.exists()
    assert not AuditEntry.objects.exists()


def test_missing_fields_are_422_on_each_field(admin):
    response = send(admin, "post", "", {"vessel_name": "MSC ANNA"})

    assert_validation(
        response,
        {
            name: [REQUIRED]
            for name in (
                "voyage_no",
                "line",
                "berth",
                "eta",
                "etb",
                "etd",
                "cutoff",
            )
        },
    )
    assert not VesselVisit.objects.exists()


@pytest.mark.parametrize(
    ("overrides", "fields"),
    [
        ({"berth": "1"}, {"berth": ["Phải là số nguyên."]}),
        ({"berth": True}, {"berth": ["Phải là số nguyên."]}),
        ({"berth": 1.0}, {"berth": ["Phải là số nguyên."]}),
        ({"eta": 1763182800}, {"eta": ["Phải là chuỗi ký tự."]}),
        ({"vessel_name": None}, {"vessel_name": ["Phải là chuỗi ký tự."]}),
        ({"voyage_no": 245}, {"voyage_no": ["Phải là chuỗi ký tự."]}),
    ],
    ids=[
        "ben-chuoi",
        "ben-true",
        "ben-so-thuc",
        "eta-so-giay",
        "ten-null",
        "so-chuyen-so",
    ],
)
def test_wrong_json_type_is_422(admin, overrides, fields):
    response = create(admin, **overrides)

    assert_validation(response, fields)
    assert not VesselVisit.objects.exists()


def test_every_wrong_field_is_listed_at_once(admin):
    response = create(
        admin,
        voyage_no="245 N",
        berth=3,
        eta="2026-11-15T12:00:00",
        cutoff="2026-11-15T15:00:00+07:00",
    )

    assert_validation(
        response,
        {
            "voyage_no": [VOYAGE_NO_INVALID],
            "berth": [BERTH_INVALID],
            "eta": [WITHOUT_TIMEZONE],
            "cutoff": [CUTOFF_NOT_BEFORE_ETB],
        },
    )


def test_service_checks_the_rules_itself(dispatcher):
    """Hàm lõi tự kiểm luật (không dựa vào schema của API)."""
    with pytest.raises(DomainError) as caught:
        services.create_vessel_visit(
            user_actor(dispatcher),
            NewVesselVisit(**{**BODY, "berth": 3}),
        )

    assert caught.value.code == ErrorCode.VALIDATION_ERROR
    assert caught.value.fields == {"berth": [BERTH_INVALID]}


# ---------------------------------------------------------------------------
# Sai thứ tự.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "fields"),
    [
        ({"etb": "2026-11-15T11:00:00+07:00"}, {"etb": [ETB_BEFORE_ETA]}),
        ({"etd": "2026-11-15T13:59:00+07:00"}, {"etd": [ETD_BEFORE_ETB]}),
        ({"cutoff": "2026-11-15T14:00:00+07:00"}, {"cutoff": [CUTOFF_NOT_BEFORE_ETB]}),
        # Cùng khoảnh khắc với ETB, viết bằng UTC.
        ({"cutoff": "2026-11-15T07:00:00Z"}, {"cutoff": [CUTOFF_NOT_BEFORE_ETB]}),
        ({"cutoff": "2026-11-15T16:00:00+07:00"}, {"cutoff": [CUTOFF_NOT_BEFORE_ETB]}),
    ],
    ids=[
        "etb-truoc-eta",
        "etd-truoc-etb",
        "cutoff-bang-etb",
        "cutoff-bang-etb-utc",
        "cutoff-sau-etb",
    ],
)
def test_wrong_order_is_422_on_the_later_field(admin, overrides, fields):
    response = create(admin, **overrides)

    assert_validation(response, fields)
    assert not VesselVisit.objects.exists()
    assert not AuditEntry.objects.exists()


def test_eta_etb_etd_may_be_equal(admin):
    same = "2026-11-15T14:00:00+07:00"

    response = create(admin, eta=same, etb=same, etd=same)

    assert response.status_code == HTTPStatus.OK, response.json()


# ---------------------------------------------------------------------------
# Trùng.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("vessel_name", "voyage_no"),
    [("MSC ANNA", "245N"), ("msc anna", "245n"), ("  Msc   Anna ", " 245N ")],
    ids=["dung-chu", "chu-thuong", "khoang-trang"],
)
def test_taken_pair_is_422_on_voyage_no_even_with_another_case(
    admin,
    vessel_name,
    voyage_no,
):
    create_vessel_visit("MSC ANNA", "245N")
    before = visit_state()

    response = create(admin, vessel_name=vessel_name, voyage_no=voyage_no)

    assert_validation(response, {"voyage_no": [VISIT_TAKEN]})
    assert visit_state() == before
    assert not AuditEntry.objects.exists()


def test_decomposed_and_precomposed_names_are_one_vessel(admin):
    """Tên tàu tiếng Việt gõ dạng tổ hợp (NFD) lưu ra chuỗi NFC; lần thêm sau bằng dạng
    dựng sẵn (NFC) là trùng: 422 ở `voyage_no`."""
    decomposed = unicodedata.normalize("NFD", "tân cảng")
    precomposed = unicodedata.normalize("NFC", "TÂN CẢNG")

    first = create(admin, vessel_name=decomposed)
    second = create(admin, vessel_name=precomposed)

    assert first.status_code == HTTPStatus.OK, first.json()
    assert first.json()["vessel_name"] == precomposed
    assert VesselVisit.objects.get().vessel_name == precomposed
    assert_validation(second, {"voyage_no": [VISIT_TAKEN]})
    assert VesselVisit.objects.count() == 1


def test_same_vessel_with_another_voyage_is_a_new_visit(admin):
    create_vessel_visit("MSC ANNA", "245N")

    response = create(admin, voyage_no="246N")

    assert response.status_code == HTTPStatus.OK
    assert VesselVisit.objects.count() == 2  # noqa: PLR2004


def test_renaming_to_a_taken_pair_is_422_on_voyage_no(admin):
    create_vessel_visit("MSC ANNA", "245N")
    other = create_vessel_visit("MSC ANNA", "246N")
    before = visit_state()

    response = patch(admin, other.pk, {"version": 1, "voyage_no": "245n"})

    assert_validation(response, {"voyage_no": [VISIT_TAKEN]})
    assert visit_state() == before
    assert not AuditEntry.objects.exists()


@pytest.fixture
def meet_after_checks(monkeypatch):
    """Hai yêu cầu cùng đi qua bước kiểm trùng (cả hai thấy "chưa có") rồi mới ghi: lần
    ghi sau gặp ràng buộc duy nhất của CSDL thay vì bị bước kiểm trùng chặn trước."""
    barrier = threading.Barrier(2)
    original = catalog_services.vessel_visit_taken

    def taken(vessel_name: str, voyage_no: str, *, except_id: int | None = None):
        result = original(vessel_name, voyage_no, except_id=except_id)
        barrier.wait(timeout=10)
        return result

    monkeypatch.setattr(catalog_services, "vessel_visit_taken", taken)


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("meet_after_checks")
def test_concurrent_creates_of_the_same_pair_one_wins_other_is_422():
    actor = user_actor(UserFactory.create(username="dieu.do"))
    calls = [
        lambda line=line: services.create_vessel_visit(
            actor,
            NewVesselVisit(**{**BODY, "line": line}),
        )
        for line in ("MSC", "Khác")
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert len(errors) == 1
    assert errors[0].code == ErrorCode.VALIDATION_ERROR
    assert errors[0].fields == {"voyage_no": [VISIT_TAKEN]}
    # 422 đến từ ràng buộc duy nhất của CSDL, không từ bước kiểm trùng.
    assert isinstance(errors[0].__cause__, IntegrityError)
    assert VesselVisit.objects.count() == 1
    assert AuditEntry.objects.filter(action="VESSEL_VISIT_CREATE").count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("meet_after_checks")
def test_concurrent_renames_to_the_same_pair_one_wins_other_is_422():
    actor = user_actor(UserFactory.create(username="dieu.do"))
    first = create_vessel_visit("MSC ANNA", "245N")
    second = create_vessel_visit("MSC ANNA", "246N")
    calls = [
        lambda visit_id=visit_id: services.update_vessel_visit(
            actor,
            visit_id,
            VesselVisitChanges(version=1, voyage_no="247N"),
        )
        for visit_id in (first.pk, second.pk)
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert [error.fields for error in errors] == [{"voyage_no": [VISIT_TAKEN]}]
    assert isinstance(errors[0].__cause__, IntegrityError)
    assert sorted(VesselVisit.objects.values_list("voyage_no", flat=True)) in (
        ["245N", "247N"],
        ["246N", "247N"],
    )
    assert AuditEntry.objects.filter(action="VESSEL_VISIT_UPDATE").count() == 1


# ---------------------------------------------------------------------------
# Sửa lịch, sửa không lịch, không đổi.
# ---------------------------------------------------------------------------


def test_schedule_change_bumps_version_logs_before_after_and_runs_the_hook(
    admin,
    dispatcher,
    schedule_calls,
):
    visit = create_vessel_visit()
    new_cutoff = datetime(2026, 11, 15, 3, 30, tzinfo=UTC)

    response = patch(
        admin,
        visit.pk,
        {"version": 1, "cutoff": "2026-11-15T10:30:00+07:00"},
    )

    assert response.status_code == HTTPStatus.OK, response.json()
    assert response.json()["version"] == 2  # noqa: PLR2004
    assert moment(response.json()["cutoff"]) == new_cutoff
    visit.refresh_from_db()
    assert (visit.cutoff, visit.version) == (new_cutoff, 2)
    entry = AuditEntry.objects.get()
    assert entry.action == "VESSEL_VISIT_UPDATE"
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "VesselVisit",
        visit.pk,
        "MSC ANNA / 245N",
    )
    assert entry.actor_id == dispatcher.pk
    assert (entry.before, entry.after) == (
        {"cutoff": "2026-11-15T01:00:00+00:00"},
        {"cutoff": "2026-11-15T03:30:00+00:00"},
    )
    before = VesselSchedule(**SAMPLE_SCHEDULE)
    assert schedule_calls == [(visit.pk, before, replace(before, cutoff=new_cutoff))]


def test_non_schedule_change_bumps_version_without_the_hook(admin, schedule_calls):
    visit = create_vessel_visit()

    response = patch(admin, visit.pk, {"version": 1, "line": "Maersk", "berth": 2})

    assert response.status_code == HTTPStatus.OK, response.json()
    assert (response.json()["line"], response.json()["berth"]) == ("Maersk", 2)
    assert response.json()["version"] == 2  # noqa: PLR2004
    entry = AuditEntry.objects.get()
    assert (entry.before, entry.after) == (
        {"line": "MSC", "berth": 1},
        {"line": "Maersk", "berth": 2},
    )
    assert schedule_calls == []


def test_renaming_logs_the_new_pair_as_object_code(admin, schedule_calls):
    visit = create_vessel_visit()

    response = patch(
        admin,
        visit.pk,
        {"version": 1, "vessel_name": "msc bella", "voyage_no": "301s"},
    )

    assert response.status_code == HTTPStatus.OK
    entry = AuditEntry.objects.get()
    assert entry.object_code == "MSC BELLA / 301S"
    assert (entry.before, entry.after) == (
        {"vessel_name": "MSC ANNA", "voyage_no": "245N"},
        {"vessel_name": "MSC BELLA", "voyage_no": "301S"},
    )
    assert schedule_calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"version": 1},
        {"version": 1, "vessel_name": None, "eta": None},
        {"version": 1, "vessel_name": "msc   anna", "voyage_no": " 245n "},
        {"version": 1, "line": "MSC", "berth": 1},
        # Cùng khoảnh khắc, viết bằng múi giờ khác.
        {"version": 1, "etb": "2026-11-15T14:00:00+07:00", "eta": "2026-11-15T05:00Z"},
        {"version": 1, "id": 999},
    ],
    ids=[
        "chi-version",
        "null",
        "khac-hoa-thuong",
        "nhu-cu",
        "mui-gio-khac",
        "id-bi-bo-qua",
    ],
)
def test_nothing_to_change_is_200_without_version_bump_audit_or_hook(
    admin,
    schedule_calls,
    body,
):
    visit = create_vessel_visit()
    before = visit_state()

    response = patch(admin, visit.pk, body)

    assert response.status_code == HTTPStatus.OK, response.json()
    assert response.json()["version"] == 1
    assert response.json()["id"] == visit.pk
    assert visit_state() == before
    assert not AuditEntry.objects.exists()
    assert schedule_calls == []


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        # Rules kiểm trên bản sau khi sửa: lỗi ở `etb` dù `etb` không gửi.
        ({"eta": "2026-11-15T15:00:00+07:00"}, {"etb": [ETB_BEFORE_ETA]}),
        (
            {"etb": "2026-11-15T07:30:00+07:00"},
            {
                "etb": [ETB_BEFORE_ETA],
                "cutoff": [CUTOFF_NOT_BEFORE_ETB],
            },
        ),
        ({"etd": "2026-11-15T13:00:00+07:00"}, {"etd": [ETD_BEFORE_ETB]}),
        ({"cutoff": "2026-11-15T14:00:00+07:00"}, {"cutoff": [CUTOFF_NOT_BEFORE_ETB]}),
        ({"eta": "2026-11-15T12:00:00"}, {"eta": [WITHOUT_TIMEZONE]}),
        ({"berth": 3}, {"berth": [BERTH_INVALID]}),
        ({"voyage_no": "24/5 N"}, {"voyage_no": [VOYAGE_NO_INVALID]}),
        ({"vessel_name": ""}, {"vessel_name": [REQUIRED]}),
    ],
    ids=[
        "eta-sau-etb",
        "etb-truoc-eta-va-cutoff",
        "etd-truoc-etb",
        "cutoff-bang-etb",
        "eta-khong-mui-gio",
        "ben-3",
        "so-chuyen-sai",
        "ten-tau-rong",
    ],
)
def test_invalid_change_is_422_and_saves_nothing(admin, schedule_calls, body, fields):
    visit = create_vessel_visit()
    before = visit_state()

    response = patch(admin, visit.pk, {"version": 1, **body})

    assert_validation(response, fields)
    assert visit_state() == before
    assert not AuditEntry.objects.exists()
    assert schedule_calls == []


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({}, {"version": [REQUIRED]}),
        ({"line": "Maersk"}, {"version": [REQUIRED]}),
        ({"version": "1"}, {"version": ["Phải là số nguyên."]}),
        ({"version": 1, "berth": "2"}, {"berth": ["Phải là số nguyên."]}),
        ({"version": 1, "etd": 5}, {"etd": ["Phải là chuỗi ký tự."]}),
    ],
    ids=["rong", "thieu-version", "version-chuoi", "ben-chuoi", "etd-so"],
)
def test_wrong_update_body_is_422(admin, body, fields):
    visit = create_vessel_visit()
    before = visit_state()

    response = patch(admin, visit.pk, body)

    assert_validation(response, fields)
    assert visit_state() == before


def test_sending_back_the_moments_read_from_get_changes_nothing(admin):
    """Thời điểm có phần lẻ dưới mili-giây được cắt khi lưu, nên gửi lại đúng giá trị
    vừa đọc từ GET (tới mili-giây) thì không tính là đổi."""
    created = create(
        admin,
        eta="2026-11-15T05:00:00.000100Z",
        etb="2026-11-15T07:00:00.000100Z",
        etd="2026-11-16T01:00:00.000100Z",
        cutoff="2026-11-15T01:00:00.000100Z",
    )
    assert created.status_code == HTTPStatus.OK, created.json()
    [item] = admin.get(URL).json()["items"]
    before = visit_state()

    response = patch(
        admin,
        item["id"],
        {
            "version": item["version"],
            **{name: item[name] for name in ("eta", "etb", "etd", "cutoff")},
        },
    )

    assert response.status_code == HTTPStatus.OK, response.json()
    assert response.json()["version"] == 1
    assert visit_state() == before
    assert VesselVisit.objects.get().eta == SAMPLE_SCHEDULE["eta"]
    assert not AuditEntry.objects.filter(action="VESSEL_VISIT_UPDATE").exists()


def test_schedule_hook_runs_after_the_write_in_the_same_transaction(
    admin,
    monkeypatch,
):
    """Lúc hook chạy, dòng VesselVisit đã có cut-off mới, version 2 và nhật ký
    `VESSEL_VISIT_UPDATE` (cùng transaction)."""
    visit = create_vessel_visit()
    seen: list[Any] = []

    def hook(
        actor: Actor,
        visit_id: int,
        before: VesselSchedule,
        after: VesselSchedule,
        **_: object,
    ) -> None:
        row = VesselVisit.objects.get(pk=visit_id)
        seen.append(
            (
                row.cutoff,
                row.version,
                AuditEntry.objects.filter(action="VESSEL_VISIT_UPDATE").count(),
                after.cutoff,
            ),
        )

    monkeypatch.setattr(services, "after_vessel_schedule_change", hook)
    new_cutoff = datetime(2026, 11, 15, 3, 30, tzinfo=UTC)

    response = patch(
        admin,
        visit.pk,
        {"version": 1, "cutoff": "2026-11-15T10:30:00+07:00"},
    )

    assert response.status_code == HTTPStatus.OK, response.json()
    assert seen == [(new_cutoff, 2, 1, new_cutoff)]


def test_schedule_hook_refusal_saves_nothing(admin, monkeypatch):
    """Epic 6 ném lỗi ở hook: PATCH trả lỗi đó, dòng không đổi, không nhật ký."""
    visit = create_vessel_visit()
    before = visit_state()
    message = "Kế hoạch tàu đang chờ duyệt."

    def refuse(
        actor: Actor,
        visit_id: int,
        before: VesselSchedule,
        after: VesselSchedule,
        **_: object,
    ) -> None:
        raise DomainError(ErrorCode.INVALID_TRANSITION, message=message)

    monkeypatch.setattr(services, "after_vessel_schedule_change", refuse)

    response = patch(
        admin,
        visit.pk,
        {"version": 1, "cutoff": "2026-11-15T10:30:00+07:00"},
    )

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "INVALID_TRANSITION",
        "message": message,
        "fields": {},
    }
    assert visit_state() == before
    assert not AuditEntry.objects.filter(action="VESSEL_VISIT_UPDATE").exists()


def test_two_changes_in_a_row_need_the_new_version(admin):
    visit = create_vessel_visit()

    first = patch(admin, visit.pk, {"version": 1, "line": "Maersk"})
    second = patch(admin, visit.pk, {"version": 2, "berth": 2})

    assert first.status_code == second.status_code == HTTPStatus.OK
    assert second.json()["version"] == 3  # noqa: PLR2004


# ---------------------------------------------------------------------------
# Sửa trùng lúc, không có chuyến.
# ---------------------------------------------------------------------------


def test_stale_version_is_409_and_saves_nothing(admin, schedule_calls):
    visit = create_vessel_visit()
    patch(admin, visit.pk, {"version": 1, "line": "Maersk"})
    before = visit_state()

    response = patch(
        admin,
        visit.pk,
        {"version": 1, "cutoff": "2026-11-15T10:30:00+07:00"},
    )

    assert_stale(response)
    assert visit_state() == before
    assert AuditEntry.objects.count() == 1
    assert schedule_calls == []


def test_version_is_checked_before_the_rules(admin):
    visit = create_vessel_visit()

    response = patch(admin, visit.pk, {"version": 9, "berth": 3})

    assert_stale(response)


@pytest.mark.django_db(transaction=True)
def test_concurrent_changes_of_one_visit_go_one_after_another(monkeypatch):
    """Hai lần sửa cùng chuyến, cùng `version` 1, tới bước khóa cùng lúc: khóa dòng cho
    từng lần đi lần lượt; lần sau thấy version 2 nên nhận 409 STALE_VERSION, không ghi
    đè lần trước."""
    visit = create_vessel_visit()
    actor = user_actor(UserFactory.create(username="dieu.do"))
    barrier = threading.Barrier(2)
    original = catalog_services.lock_vessel_visit_row

    def lock_after_both_arrive(visit_id: int):
        barrier.wait(timeout=10)
        return original(visit_id)

    monkeypatch.setattr(
        catalog_services,
        "lock_vessel_visit_row",
        lock_after_both_arrive,
    )

    successes, errors = split_outcomes(
        run_together(
            lambda: services.update_vessel_visit(
                actor,
                visit.pk,
                VesselVisitChanges(version=1, cutoff="2026-11-15T09:00:00+07:00"),
            ),
            lambda: services.update_vessel_visit(
                actor,
                visit.pk,
                VesselVisitChanges(version=1, cutoff="2026-11-15T10:00:00+07:00"),
            ),
        ),
    )

    assert len(successes) == 1
    assert [error.code for error in errors] == [ErrorCode.STALE_VERSION]
    visit.refresh_from_db()
    assert (visit.cutoff, visit.version) == (successes[0].cutoff, 2)
    assert AuditEntry.objects.filter(action="VESSEL_VISIT_UPDATE").count() == 1


def test_unknown_visit_is_404(admin):
    visit = create_vessel_visit()

    for visit_id in (visit.pk + 1, 999999999, 2**63 - 1):
        response = patch(admin, visit_id, {"version": 1, "line": "Maersk"})

        assert response.status_code == HTTPStatus.NOT_FOUND, visit_id
        assert response.json()["code"] == "NOT_FOUND"
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize(
    "visit_id",
    ["9" * 300, str(2**63), "0", "-1", "abc"],
    ids=["300-chu-so", "vuot-bigint", "khong", "am", "chu"],
)
def test_visit_id_out_of_range_is_422_not_500(admin, visit_id):
    response = patch(admin, visit_id, {"version": 1, "line": "Maersk"})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert list(response.json()["fields"]) == ["vessel_visit_id"]


# ---------------------------------------------------------------------------
# Đọc.
# ---------------------------------------------------------------------------


def later(hours: float) -> dict[str, datetime]:
    """Lịch mẫu dời đi `hours` giờ."""
    shift = timedelta(hours=hours)
    return {name: value + shift for name, value in SAMPLE_SCHEDULE.items()}


@pytest.mark.parametrize("role", READERS, ids=str)
def test_readers_get_visits_by_eta_then_vessel_then_voyage(role):
    create_vessel_visit("MSC BELLA", "100N", **later(2))
    create_vessel_visit("MSC ANNA", "245N", **later(0))
    create_vessel_visit("EVER GIVEN", "9S", **later(2))
    create_vessel_visit("EVER GIVEN", "10S", **later(2))
    create_vessel_visit("ZIM ASIA", "1", **later(-1))

    response = client_for(role).get(URL)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert set(body) == {"items", "count"}
    assert body["count"] == 5  # noqa: PLR2004
    # Danh sách thêm `order_count` (story 6.1 phần A): số với Điều độ/Quản trị, Quản lý;
    # null với vai trò khác.
    assert all(set(item) == {*ITEM_FIELDS, "order_count"} for item in body["items"])
    sees = role in {Role.DISPATCHER_ADMIN, Role.MANAGER}
    assert all(item["order_count"] == (0 if sees else None) for item in body["items"])
    assert [(i["vessel_name"], i["voyage_no"]) for i in body["items"]] == [
        ("ZIM ASIA", "1"),
        ("MSC ANNA", "245N"),
        # Cùng ETA: theo tên tàu, rồi số chuyến (so chuỗi).
        ("EVER GIVEN", "10S"),
        ("EVER GIVEN", "9S"),
        ("MSC BELLA", "100N"),
    ]
    first = body["items"][0]
    assert moment(first["eta"]) == SAMPLE_SCHEDULE["eta"] - timedelta(hours=1)
    assert (first["line"], first["berth"], first["version"]) == ("MSC", 1, 1)


def test_no_visit_is_an_empty_list():
    response = client_for(Role.GATE).get(URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"items": [], "count": 0}


def test_limit_and_offset_page_the_list():
    for hour in range(5):
        create_vessel_visit("MSC ANNA", f"{hour}N", **later(hour))
    client = client_for(Role.MANAGER)

    page = client.get(URL, {"limit": 2, "offset": 1}).json()
    rest = client.get(URL, {"offset": 4}).json()

    assert [item["voyage_no"] for item in page["items"]] == ["1N", "2N"]
    assert page["count"] == 5  # noqa: PLR2004
    assert [item["voyage_no"] for item in rest["items"]] == ["4N"]


def test_largest_offset_is_an_empty_page():
    create_vessel_visit()

    response = client_for(Role.MANAGER).get(URL, {"limit": 200, "offset": MAX_OFFSET})

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"items": [], "count": 1}


def test_default_limit_is_200():
    VesselVisit.objects.bulk_create(
        VesselVisit(
            vessel_name="MSC ANNA",
            voyage_no=f"{number}N",
            line="MSC",
            berth=1,
            **SAMPLE_SCHEDULE,
        )
        for number in range(201)
    )

    body = client_for(Role.MANAGER).get(URL).json()

    assert len(body["items"]) == 200  # noqa: PLR2004
    assert body["count"] == 201  # noqa: PLR2004


@pytest.mark.parametrize(
    ("query", "field"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": 201}, "limit"),
        ({"offset": -1}, "offset"),
        ({"offset": 99999999999999999999}, "offset"),
    ],
    ids=["limit-0", "limit-201", "offset-am", "offset-vuot-bigint"],
)
def test_wrong_paging_is_422(query, field):
    response = client_for(Role.MANAGER).get(URL, query)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert list(response.json()["fields"]) == [field]


# ---------------------------------------------------------------------------
# Quyền.
# ---------------------------------------------------------------------------


def test_rtg_operator_cannot_read():
    create_vessel_visit()

    response = client_for(Role.RTG_OPERATOR).get(URL)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"


@pytest.mark.parametrize("role", WRITE_ROLES_DENIED, ids=str)
def test_other_roles_cannot_create_or_change(role):
    visit = create_vessel_visit()
    before = visit_state()
    client = client_for(role)

    created = create(client, voyage_no="246N")
    changed = patch(client, visit.pk, {"version": 1, "line": "Maersk"})

    for response in (created, changed):
        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == "PERMISSION_DENIED"
    assert visit_state() == before
    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# `open=true` (story 3.1 phần A): chỉ chuyến còn trước cut-off, sắp theo cut-off.
# ---------------------------------------------------------------------------


def test_open_lists_only_visits_before_their_cutoff_by_cutoff():
    now = datetime.now(tz=UTC)
    create_vessel_visit(
        "MSC ANNA",
        "1N",
        **schedule_with_cutoff(now + timedelta(hours=30)),
    )
    create_vessel_visit(
        "MSC ANNA",
        "2N",
        **schedule_with_cutoff(now - timedelta(hours=1)),
    )
    create_vessel_visit(
        "MSC BELLA",
        "3N",
        **schedule_with_cutoff(now + timedelta(hours=5)),
    )
    client = client_for(Role.CUSTOMER)

    open_body = client.get(URL, {"open": "true"}).json()
    all_body = client.get(URL).json()
    false_body = client.get(URL, {"open": "false"}).json()

    assert [item["voyage_no"] for item in open_body["items"]] == ["3N", "1N"]
    assert open_body["count"] == 2  # noqa: PLR2004
    # Không truyền `open` (hay `false`): mọi chuyến, theo ETA tăng, như trước.
    assert [item["voyage_no"] for item in all_body["items"]] == ["2N", "3N", "1N"]
    assert all_body == false_body


def test_open_compares_with_the_given_moment():
    moment_ = datetime(2026, 11, 15, 1, 0, tzinfo=UTC)
    create_vessel_visit("MSC ANNA", "1N", **schedule_with_cutoff(moment_))
    create_vessel_visit(
        "MSC ANNA",
        "2N",
        **schedule_with_cutoff(moment_ + timedelta(seconds=1)),
    )

    page = catalog_services.list_vessel_visits(cutoff_after=moment_)

    # Cut-off đúng bằng thời điểm so là đã quá cut-off.
    assert [item.voyage_no for item in page.items] == ["2N"]
    assert page.count == 1


def test_open_that_is_not_a_boolean_is_422():
    response = client_for(Role.CUSTOMER).get(URL, {"open": "maybe"})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert set(response.json()["fields"]) == {"open"}


def test_open_sorts_by_cutoff_not_by_eta():
    now = datetime.now(tz=UTC)
    # ETA sớm hơn nhưng cut-off muộn hơn: ETA và cut-off cho hai thứ tự ngược nhau.
    create_vessel_visit(
        "MSC ANNA",
        "EARLY-ETA",
        eta=now + timedelta(hours=1),
        cutoff=now + timedelta(hours=30),
        etb=now + timedelta(hours=32),
        etd=now + timedelta(hours=50),
    )
    create_vessel_visit(
        "MSC ANNA",
        "EARLY-CUT",
        eta=now + timedelta(hours=10),
        cutoff=now + timedelta(hours=5),
        etb=now + timedelta(hours=12),
        etd=now + timedelta(hours=20),
    )
    client = client_for(Role.CUSTOMER)

    open_body = client.get(URL, {"open": "true"}).json()
    all_body = client.get(URL).json()

    assert [item["voyage_no"] for item in open_body["items"]] == [
        "EARLY-CUT",
        "EARLY-ETA",
    ]
    assert [item["voyage_no"] for item in all_body["items"]] == [
        "EARLY-ETA",
        "EARLY-CUT",
    ]


# ---------------------------------------------------------------------------
# Chuyến đã hủy (story 6.6 phần B).
# ---------------------------------------------------------------------------


def test_open_hides_cancelled_visits_but_the_full_list_shows_them():
    """K2 (`open=true`) không thấy chuyến đã hủy, cả ở `count`; D4 (không `open`) vẫn
    thấy, kèm `cancelled_at`."""
    now = datetime.now(tz=UTC).replace(microsecond=0)
    live = create_vessel_visit(
        "MSC ANNA",
        "1N",
        **schedule_with_cutoff(now + timedelta(hours=30)),
    )
    gone = create_vessel_visit(
        "MSC ANNA",
        "2N",
        **schedule_with_cutoff(now + timedelta(hours=5)),
    )
    VesselVisit.objects.filter(pk=gone.pk).update(cancelled_at=now)
    client = client_for(Role.DISPATCHER_ADMIN)

    open_body = client.get(URL, {"open": "true"}).json()
    all_body = client.get(URL).json()

    assert [item["id"] for item in open_body["items"]] == [live.pk]
    assert open_body["count"] == 1
    by_id = {item["id"]: item for item in all_body["items"]}
    assert set(by_id) == {live.pk, gone.pk}
    assert by_id[live.pk]["cancelled_at"] is None
    assert moment(by_id[gone.pk]["cancelled_at"]) == now


def test_editing_a_cancelled_visit_is_409_and_saves_nothing(admin, schedule_calls):
    visit = create_vessel_visit()
    VesselVisit.objects.filter(pk=visit.pk).update(cancelled_at=visit.eta)
    before = visit_state()

    response = patch(
        admin,
        visit.pk,
        {"version": visit.version, "cutoff": "2026-11-15T07:00:00+07:00"},
    )

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "INVALID_TRANSITION",
        "message": "Chuyến MSC ANNA / 245N đã hủy, không sửa được.",
        "fields": {},
    }
    assert visit_state() == before
    assert schedule_calls == []
    assert not AuditEntry.objects.filter(action="VESSEL_VISIT_UPDATE").exists()
