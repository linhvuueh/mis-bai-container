"""I/O Matrix story 4.1 phần A: phân công RTG theo ca.

`POST /api/shift-assignments` (`assign_shift`), `GET /api/shift-assignments`
(`list_shift_assignments`), `POST /api/shift-assignments/{id}/remove`
(`remove_shift_assignment`), và phạm vi "(r)" của Lái RTG trên `GET /api/equipment`,
`GET /api/equipment/{code}` (`get_equipment`). Dòng `/api/me` ở
`reporting/tests/test_me.py`.

Giờ máy chủ cố định (`timezone.now`) ở 07:00 ngày 20/11/2026 giờ Việt Nam (ca ngày
ngày 20), trừ khi test đặt khác; giờ cố định trước giờ thật để bản ghi
`Idempotency-Key` (giờ CSDL) không bị coi là quá hạn. Gọi qua `django.test.Client`
(chuỗi middleware thật). Ca đồng thời chạy thật trên PostgreSQL:
`django_db(transaction=True)`, hai luồng, gọi vỏ `@entrypoint`.
"""

from __future__ import annotations

from datetime import date
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any
from uuid import uuid4

import pytest
from django.db import IntegrityError
from django.test import Client

from mis.audit.models import AuditEntry
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.common.rules.shifts import Shift
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes
from mis.operations import services
from mis.operations.models import ShiftAssignment
from mis.operations.rules.shift_assignment import NewShiftAssignment
from mis.operations.tests.helpers import client_for
from mis.operations.tests.helpers import freeze
from mis.operations.tests.helpers import make_assignment
from mis.operations.tests.helpers import vn

if TYPE_CHECKING:
    from mis.catalog.models import Equipment
    from mis.identity.models import User
    from mis.operations.tests.helpers import Clock

pytestmark = pytest.mark.django_db

URL = "/api/shift-assignments"
EQUIPMENT_URL = "/api/equipment"
TODAY = date(2026, 11, 20)
TOMORROW = date(2026, 11, 21)
YESTERDAY = date(2026, 11, 19)


@pytest.fixture(autouse=True)
def clock(monkeypatch) -> Clock:
    return freeze(monkeypatch, vn(20, 7))


@pytest.fixture
def an(db) -> User:
    return UserFactory.create(
        username="rtg001",
        name="Nguyễn Quang Minh",
        role=Role.RTG_OPERATOR,
    )


@pytest.fixture
def binh(db) -> User:
    return UserFactory.create(
        username="rtg002",
        name="Nguyễn Quang Tùng",
        role=Role.RTG_OPERATOR,
    )


@pytest.fixture
def rtg07(blocks) -> Equipment:
    return create_equipment("RTG-07", blocks=("F5", "F6"))


@pytest.fixture
def rtg03(blocks) -> Equipment:
    return create_equipment("RTG-03", blocks=("H2",))


def logged_in(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def assign(client: Client, body: dict[str, Any], key: str | None = None):
    return client.post(
        URL,
        data=body,
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def remove(client: Client, assignment_id: int, body: Any, key: str | None = None):
    return client.post(
        f"{URL}/{assignment_id}/remove",
        data=body,
        content_type="application/json",
        headers={"Idempotency-Key": key or str(uuid4())},
    )


def body_for(user: User, rtg_code: str, day: date, shift: str = "DAY") -> dict:
    return {
        "user_id": user.pk,
        "rtg_code": rtg_code,
        "date": day.isoformat(),
        "shift": shift,
    }


def rows() -> list[tuple[str, str, date, str]]:
    return list(
        ShiftAssignment.objects.order_by("pk").values_list(
            "rtg__code",
            "user__username",
            "date",
            "shift",
        ),
    )


def item(row: ShiftAssignment, user: User, *, removable: bool = True) -> dict:
    shift = Shift(row.shift)
    return {
        "id": row.pk,
        "user": {"id": user.pk, "name": user.name},
        "rtg_code": row.rtg.code,
        "rtg_status": row.rtg.status,
        "date": row.date.isoformat(),
        "shift": shift.value,
        "shift_label": shift.label,
        "removable": removable,
    }


# ---------------------------------------------------------------------------
# Gán hợp lệ.
# ---------------------------------------------------------------------------


def test_valid_assignment_is_201_logged_and_listed(admin, dispatcher, an, rtg07):
    response = assign(admin, body_for(an, "rtg-07", TOMORROW))

    assert response.status_code == HTTPStatus.CREATED, response.json()
    row = ShiftAssignment.objects.get()
    assert response.json() == item(row, an)
    assert (row.rtg_id, row.user_id, row.date, row.shift) == (
        rtg07.pk,
        an.pk,
        TOMORROW,
        "DAY",
    )
    assert row.created_by_id == dispatcher.pk
    entry = AuditEntry.objects.get()
    assert entry.action == "SHIFT_ASSIGNMENT_CREATE"
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "ShiftAssignment",
        row.pk,
        "RTG-07 2026-11-21 DAY",
    )
    assert entry.actor_id == dispatcher.pk
    assert entry.before is None
    assert entry.after == {
        "rtg_code": "RTG-07",
        "user_id": an.pk,
        "username": "rtg001",
        "date": "2026-11-21",
        "shift": "DAY",
    }
    listed = admin.get(URL)
    assert listed.status_code == HTTPStatus.OK
    assert listed.json() == {"items": [item(row, an)], "count": 1}


def test_current_shift_and_later_shifts_are_assignable(admin, an, binh, rtg07):
    """Ca đang diễn ra (ca ngày hôm nay lúc 07:00) và ca đêm hôm nay vẫn gán được."""
    current = assign(admin, body_for(an, "RTG-07", TODAY))
    tonight = assign(admin, body_for(binh, "RTG-07", TODAY, "NIGHT"))

    assert current.status_code == tonight.status_code == HTTPStatus.CREATED
    assert rows() == [
        ("RTG-07", "rtg001", TODAY, "DAY"),
        ("RTG-07", "rtg002", TODAY, "NIGHT"),
    ]


def test_rtg_in_maintenance_is_still_assignable(admin, an, blocks):
    create_equipment("RTG-09", status="MAINTENANCE")

    response = assign(admin, body_for(an, "RTG-09", TOMORROW))

    assert response.status_code == HTTPStatus.CREATED, response.json()
    assert response.json()["rtg_status"] == "MAINTENANCE"


def test_resend_with_the_same_key_replays_the_first_response(admin, an, rtg07):
    key = str(uuid4())

    first = assign(admin, body_for(an, "RTG-07", TOMORROW), key)
    second = assign(admin, body_for(an, "RTG-07", TOMORROW), key)

    assert first.status_code == second.status_code == HTTPStatus.CREATED
    assert first.json() == second.json()
    assert ShiftAssignment.objects.count() == 1
    assert AuditEntry.objects.count() == 1


def test_missing_idempotency_key_is_422_and_nothing_is_written(admin, an, rtg07):
    response = admin.post(
        URL,
        data=body_for(an, "RTG-07", TOMORROW),
        content_type="application/json",
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert "Idempotency-Key" in response.json()["fields"]
    assert not ShiftAssignment.objects.exists()


# ---------------------------------------------------------------------------
# Trùng ca.
# ---------------------------------------------------------------------------


def test_rtg_taken_in_the_shift_is_409_naming_the_holder(admin, an, binh, rtg07):
    make_assignment(rtg07, an, TOMORROW)
    before = rows()

    response = assign(admin, body_for(binh, "RTG-07", TOMORROW))

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "SHIFT_TAKEN",
        "message": "RTG-07 đã có Nguyễn Quang Minh trong Ca ngày 21/11/2026.",
        "fields": {},
    }
    assert rows() == before
    assert not AuditEntry.objects.exists()


def test_operator_taken_in_the_shift_is_409_naming_the_rtg(
    admin,
    an,
    rtg07,
    rtg03,
):
    make_assignment(rtg03, an, TOMORROW, "NIGHT")
    before = rows()

    response = assign(admin, body_for(an, "RTG-07", TOMORROW, "NIGHT"))

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "SHIFT_TAKEN",
        "message": "Nguyễn Quang Minh đã được gán RTG-03 trong ca đó.",
        "fields": {},
    }
    assert rows() == before
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize("same", ["rtg", "user"])
@pytest.mark.usefixtures("rtg03")
def test_holder_gone_before_the_reread_gets_the_default_message(  # noqa: PLR0913, PLR0917 (fixture và tham số của parametrize)
    monkeypatch,
    admin,
    an,
    binh,
    rtg07,
    same,
):
    """Phân công đang giữ ca bị bỏ gán ngay sau khi lần ghi gặp ràng buộc duy nhất: đọc
    lại không thấy ai giữ, nên 409 SHIFT_TAKEN mang câu mặc định."""
    make_assignment(rtg07, an, TOMORROW)
    before = rows()
    original = services._taken_error  # noqa: SLF001

    def holder_removed(*args, **kwargs):
        # Xóa trong transaction của lần gán; transaction rollback (409) trả lại dòng.
        ShiftAssignment.objects.all().delete()
        return original(*args, **kwargs)

    monkeypatch.setattr(services, "_taken_error", holder_removed)
    body = (
        body_for(binh, "RTG-07", TOMORROW)
        if same == "rtg"
        else body_for(an, "RTG-03", TOMORROW)
    )

    response = assign(admin, body)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "SHIFT_TAKEN",
        "message": ERROR_MESSAGES[ErrorCode.SHIFT_TAKEN],
        "fields": {},
    }
    assert rows() == before
    assert not AuditEntry.objects.exists()


def test_same_rtg_or_operator_in_another_shift_is_fine(admin, an, binh, rtg07):
    make_assignment(rtg07, an, TOMORROW, "DAY")

    night = assign(admin, body_for(binh, "RTG-07", TOMORROW, "NIGHT"))
    next_day = assign(admin, body_for(an, "RTG-07", date(2026, 11, 22)))

    assert night.status_code == next_day.status_code == HTTPStatus.CREATED


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("same", ["rtg", "user"])
def test_concurrent_duplicate_assignments_one_wins_other_is_409(same):
    dispatcher = UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)
    an = UserFactory.create(username="rtg001", name="Minh", role=Role.RTG_OPERATOR)
    binh = UserFactory.create(username="rtg002", name="Tùng", role=Role.RTG_OPERATOR)
    create_equipment("RTG-07")
    create_equipment("RTG-03")
    actor = user_actor(dispatcher)
    pairs = (
        [(an, "RTG-07"), (binh, "RTG-07")]
        if same == "rtg"
        else [(an, "RTG-07"), (an, "RTG-03")]
    )
    calls = [
        lambda user=user, code=code: services.assign_shift(
            actor,
            NewShiftAssignment(
                user_id=user.pk,
                rtg_code=code,
                date=TOMORROW,
                shift=Shift.DAY,
            ),
        )
        for user, code in pairs
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert len(errors) == 1
    assert errors[0].code == ErrorCode.SHIFT_TAKEN
    # 409 đến từ ràng buộc duy nhất của CSDL, không từ một bước kiểm trước.
    assert isinstance(errors[0].__cause__, IntegrityError)
    assert ShiftAssignment.objects.count() == 1
    assert AuditEntry.objects.filter(action="SHIFT_ASSIGNMENT_CREATE").count() == 1


# ---------------------------------------------------------------------------
# 422 theo trường.
# ---------------------------------------------------------------------------


def assert_field_error(response, fields: dict[str, list[str]]) -> None:
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.json()
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert body["fields"] == fields
    assert not ShiftAssignment.objects.exists()
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize("role", [Role.GATE, Role.MANAGER, Role.DISPATCHER_ADMIN])
def test_user_who_is_not_an_rtg_operator_is_422(admin, rtg07, role):
    other = UserFactory.create(role=role)

    response = assign(admin, body_for(other, "RTG-07", TOMORROW))

    assert_field_error(response, {"user_id": ["Tài khoản này không phải Lái RTG."]})


def test_unknown_user_is_422(admin, rtg07):
    response = assign(
        admin,
        {
            "user_id": 999999999,
            "rtg_code": "RTG-07",
            "date": "2026-11-21",
            "shift": "DAY",
        },
    )

    assert_field_error(response, {"user_id": ["Không có tài khoản này."]})


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("STS-01", "STS-01 không phải RTG."),
        ("RTG-99", "Không có RTG mang mã này."),
        ("sai mã!", "Không có RTG mang mã này."),
    ],
)
def test_not_an_rtg_is_422(admin, an, blocks, code, message):
    create_equipment("STS-01", "STS")

    response = assign(admin, body_for(an, code, TOMORROW))

    assert_field_error(response, {"rtg_code": [message]})


@pytest.mark.parametrize(
    ("now", "day", "shift"),
    [
        (vn(20, 7), YESTERDAY, "DAY"),
        (vn(20, 7), YESTERDAY, "NIGHT"),
        (vn(20, 19), TODAY, "DAY"),
        (vn(20, 18), TODAY, "DAY"),
        (vn(20, 7), date(1, 1, 1), "DAY"),
    ],
    ids=["ca-ngay-hom-qua", "ca-dem-hom-qua", "19h", "18h", "nam-1"],
)
@pytest.mark.usefixtures("rtg07")
def test_ended_shift_is_422_on_date(clock, dispatcher, an, now, day, shift):  # noqa: PLR0913, PLR0917 (fixture và tham số của parametrize)
    clock.now = now
    client = logged_in(dispatcher)

    response = assign(client, body_for(an, "RTG-07", day, shift))

    assert_field_error(response, {"date": ["Không gán cho ca đã qua."]})


def test_night_shift_of_yesterday_is_still_open_before_6(clock, dispatcher, an, rtg07):
    clock.now = vn(20, 5, 59)
    client = logged_in(dispatcher)

    response = assign(client, body_for(an, "RTG-07", YESTERDAY, "NIGHT"))

    assert response.status_code == HTTPStatus.CREATED, response.json()


def test_every_field_error_is_reported_together(admin, blocks):
    gate = UserFactory.create(role=Role.GATE)

    response = assign(admin, body_for(gate, "RTG-99", YESTERDAY))

    assert_field_error(
        response,
        {
            "user_id": ["Tài khoản này không phải Lái RTG."],
            "rtg_code": ["Không có RTG mang mã này."],
            "date": ["Không gán cho ca đã qua."],
        },
    )


def test_far_future_date_is_accepted_without_overflow(admin, an, rtg07):
    response = assign(admin, body_for(an, "RTG-07", date.max, "NIGHT"))

    assert response.status_code == HTTPStatus.CREATED, response.json()


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({}, "user_id"),
        ({"user_id": 1, "rtg_code": "RTG-07", "date": "2026-11-21"}, "shift"),
        (
            {"user_id": 1, "rtg_code": "RTG-07", "date": "21/11", "shift": "DAY"},
            "date",
        ),
        (
            {"user_id": 1, "rtg_code": "RTG-07", "date": "2026-11-21", "shift": "X"},
            "shift",
        ),
        (
            {"user_id": 0, "rtg_code": "RTG-07", "date": "2026-11-21", "shift": "DAY"},
            "user_id",
        ),
        (
            {
                "user_id": 2**63,
                "rtg_code": "RTG-07",
                "date": "2026-11-21",
                "shift": "DAY",
            },
            "user_id",
        ),
    ],
)
def test_schema_errors_are_422_on_the_field(admin, body, field):
    response = assign(admin, body)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert field in response.json()["fields"]
    assert not ShiftAssignment.objects.exists()


# ---------------------------------------------------------------------------
# Xem.
# ---------------------------------------------------------------------------


def test_list_starts_at_the_current_shift_and_is_sorted(admin, an, binh, rtg07, rtg03):
    old = make_assignment(rtg07, an, YESTERDAY, "NIGHT")
    tomorrow_night = make_assignment(rtg03, an, TOMORROW, "NIGHT")
    tomorrow_day_07 = make_assignment(rtg07, binh, TOMORROW, "DAY")
    tomorrow_day_03 = make_assignment(rtg03, an, TOMORROW, "DAY")
    today = make_assignment(rtg07, an, TODAY, "DAY")

    default = admin.get(URL).json()
    from_yesterday = admin.get(URL, {"from_date": "2026-11-19"}).json()

    assert [entry["id"] for entry in default["items"]] == [
        today.pk,
        tomorrow_day_03.pk,
        tomorrow_day_07.pk,
        tomorrow_night.pk,
    ]
    assert default["count"] == 4  # noqa: PLR2004
    assert from_yesterday["items"][0] == item(old, an, removable=False)
    assert all(entry["removable"] for entry in default["items"])


def test_night_shift_after_midnight_is_still_current_in_the_list(
    clock,
    dispatcher,
    an,
    rtg07,
):
    """05:00 ngày 21 vẫn là ca đêm ngày 20: danh sách mặc định bắt đầu từ ngày 20."""
    clock.now = vn(21, 5)
    tonight = make_assignment(rtg07, an, TODAY, "NIGHT")

    listed = logged_in(dispatcher).get(URL).json()

    assert listed["items"] == [item(tonight, an)]


def test_list_filters_by_user(admin, an, binh, rtg07, rtg03):
    mine = make_assignment(rtg07, an, TOMORROW)
    make_assignment(rtg03, binh, TOMORROW)

    listed = admin.get(URL, {"user_id": an.pk}).json()

    assert listed == {"items": [item(mine, an)], "count": 1}


def test_manager_reads_every_assignment(an, binh, rtg07, rtg03):
    make_assignment(rtg07, an, TOMORROW)
    make_assignment(rtg03, binh, TOMORROW)

    response = client_for(Role.MANAGER).get(URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["count"] == 2  # noqa: PLR2004


def test_rtg_operator_only_gets_own_assignments_whatever_user_id(
    an,
    binh,
    rtg07,
    rtg03,
):
    mine = make_assignment(rtg07, an, TOMORROW)
    make_assignment(rtg03, binh, TOMORROW)
    client = logged_in(an)

    filtered_on_other = client.get(URL, {"user_id": binh.pk}).json()
    unfiltered = client.get(URL).json()

    assert filtered_on_other == {"items": [item(mine, an)], "count": 1}
    assert unfiltered == filtered_on_other


# ---------------------------------------------------------------------------
# Bỏ gán.
# ---------------------------------------------------------------------------


def test_remove_is_204_deletes_and_logs_the_reason(admin, dispatcher, an, rtg07):
    row = make_assignment(rtg07, an, TOMORROW, "NIGHT")

    response = remove(admin, row.pk, {"reason": "  Đổi người lái  "})

    assert response.status_code == HTTPStatus.NO_CONTENT
    assert response.content == b""
    assert not ShiftAssignment.objects.exists()
    entry = AuditEntry.objects.get()
    assert entry.action == "SHIFT_ASSIGNMENT_DELETE"
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "ShiftAssignment",
        row.pk,
        "RTG-07 2026-11-21 NIGHT",
    )
    assert entry.actor_id == dispatcher.pk
    assert entry.reason == "Đổi người lái"
    assert entry.before == {
        "rtg_code": "RTG-07",
        "user_id": an.pk,
        "username": "rtg001",
        "date": "2026-11-21",
        "shift": "NIGHT",
    }
    assert entry.after is None


def test_current_shift_can_be_removed(admin, an, rtg07):
    row = make_assignment(rtg07, an, TODAY)

    response = remove(admin, row.pk, {"reason": "Lái RTG ốm"})

    assert response.status_code == HTTPStatus.NO_CONTENT
    assert not ShiftAssignment.objects.exists()


def test_resend_remove_with_the_same_key_is_204_again(admin, an, rtg07):
    row = make_assignment(rtg07, an, TOMORROW)
    key = str(uuid4())

    first = remove(admin, row.pk, {"reason": "Đổi ca"}, key)
    second = remove(admin, row.pk, {"reason": "Đổi ca"}, key)

    assert first.status_code == second.status_code == HTTPStatus.NO_CONTENT
    assert AuditEntry.objects.count() == 1


# "" là không gửi body (như fetch không có body), "null" là body null.
@pytest.mark.parametrize("body", [{}, {"reason": "   "}, "", "null"])
def test_remove_without_a_reason_is_422_reason_required(admin, an, rtg07, body):
    row = make_assignment(rtg07, an, TOMORROW)

    response = remove(admin, row.pk, body)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "REASON_REQUIRED"
    assert ShiftAssignment.objects.filter(pk=row.pk).exists()
    assert not AuditEntry.objects.exists()


def test_remove_with_a_too_long_reason_is_422_on_reason(admin, an, rtg07):
    row = make_assignment(rtg07, an, TOMORROW)

    response = remove(admin, row.pk, {"reason": "x" * 501})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["fields"] == {"reason": ["Tối đa 500 ký tự."]}
    assert ShiftAssignment.objects.exists()


def test_remove_unknown_assignment_is_404(admin):
    response = remove(admin, 999999999, {"reason": "Nhầm"})

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize(
    ("day", "shift"),
    [(YESTERDAY, "DAY"), (YESTERDAY, "NIGHT")],
)
def test_remove_ended_shift_is_409(admin, an, rtg07, day, shift):
    row = make_assignment(rtg07, an, day, shift)

    response = remove(admin, row.pk, {"reason": "Dọn"})

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "INVALID_TRANSITION",
        "message": "Ca này đã kết thúc. Không bỏ gán được.",
        "fields": {},
    }
    assert ShiftAssignment.objects.filter(pk=row.pk).exists()
    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Phạm vi của Lái RTG trên thiết bị.
# ---------------------------------------------------------------------------


@pytest.fixture
def fleet(blocks) -> dict[str, Equipment]:
    return {
        "RTG-07": create_equipment("RTG-07", blocks=("F6", "F5")),
        "RTG-03": create_equipment("RTG-03"),
        "QC15": create_equipment("QC15", "STS"),
    }


def test_rtg_operator_lists_only_own_rtg_of_the_current_shift(an, fleet):
    make_assignment(fleet["RTG-07"], an, TODAY)
    make_assignment(fleet["RTG-03"], an, TOMORROW)

    response = logged_in(an).get(EQUIPMENT_URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {
        "items": [
            {
                "id": fleet["RTG-07"].pk,
                "code": "RTG-07",
                "type": "RTG",
                "status": "ACTIVE",
                "version": 1,
                "blocks": ["F5", "F6"],
            },
        ],
        "count": 1,
    }


def test_rtg_operator_without_current_assignment_gets_an_empty_list(an, fleet):
    # Chỉ có phân công ca sau: chưa phải RTG của mình.
    make_assignment(fleet["RTG-07"], an, TOMORROW)

    response = logged_in(an).get(EQUIPMENT_URL)

    assert response.status_code == HTTPStatus.OK
    assert response.json() == {"items": [], "count": 0}


def test_rtg_operator_reads_own_rtg_and_gets_404_for_others(an, binh, fleet):
    make_assignment(fleet["RTG-07"], an, TODAY)
    make_assignment(fleet["RTG-03"], binh, TODAY)
    client = logged_in(an)

    own = client.get(f"{EQUIPMENT_URL}/rtg-07")
    other = client.get(f"{EQUIPMENT_URL}/RTG-03")
    sts = client.get(f"{EQUIPMENT_URL}/QC15")
    missing = client.get(f"{EQUIPMENT_URL}/RTG-99")

    assert own.status_code == HTTPStatus.OK
    assert own.json()["code"] == "RTG-07"
    assert other.status_code == sts.status_code == HTTPStatus.NOT_FOUND
    assert missing.status_code == HTTPStatus.NOT_FOUND
    assert other.json() == missing.json()


def test_rtg_operator_without_assignment_gets_404_for_every_rtg(an, fleet):
    response = logged_in(an).get(f"{EQUIPMENT_URL}/RTG-07")

    assert response.status_code == HTTPStatus.NOT_FOUND


@pytest.mark.parametrize("role", [Role.DISPATCHER_ADMIN, Role.MANAGER])
def test_dispatcher_and_manager_read_any_equipment(fleet, role):
    client = client_for(role)

    rtg = client.get(f"{EQUIPMENT_URL}/RTG-07")
    sts = client.get(f"{EQUIPMENT_URL}/qc15")
    missing = client.get(f"{EQUIPMENT_URL}/RTG-99")

    assert rtg.status_code == sts.status_code == HTTPStatus.OK
    assert rtg.json() == {
        "id": fleet["RTG-07"].pk,
        "code": "RTG-07",
        "type": "RTG",
        "status": "ACTIVE",
        "version": 1,
        "blocks": ["F5", "F6"],
    }
    assert sts.json()["type"] == "STS"
    assert missing.status_code == HTTPStatus.NOT_FOUND


# ---------------------------------------------------------------------------
# Quyền.
# ---------------------------------------------------------------------------


def assert_denied(response) -> None:
    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"


@pytest.mark.parametrize("role", [Role.GATE, Role.CUSTOMER], ids=str)
def test_gate_and_customer_cannot_call_any_shift_api(an, rtg07, role):
    row = make_assignment(rtg07, an, TOMORROW)
    client = client_for(role)

    assert_denied(client.get(URL))
    assert_denied(assign(client, body_for(an, "RTG-07", TOMORROW, "NIGHT")))
    assert_denied(remove(client, row.pk, {"reason": "Thử"}))
    assert_denied(client.get(f"{EQUIPMENT_URL}/RTG-07"))
    assert rows() == [("RTG-07", "rtg001", TOMORROW, "DAY")]


@pytest.mark.parametrize("role", [Role.RTG_OPERATOR, Role.MANAGER], ids=str)
def test_rtg_operator_and_manager_cannot_assign_or_remove(an, rtg07, role):
    row = make_assignment(rtg07, an, TOMORROW)
    client = logged_in(an) if role is Role.RTG_OPERATOR else client_for(role)

    assert_denied(assign(client, body_for(an, "RTG-07", TOMORROW, "NIGHT")))
    assert_denied(remove(client, row.pk, {"reason": "Thử"}))
    assert rows() == [("RTG-07", "rtg001", TOMORROW, "DAY")]
    assert not AuditEntry.objects.exists()
