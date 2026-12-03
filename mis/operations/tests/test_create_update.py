"""I/O Matrix story 2.2 phần A: `POST /api/equipment` (`create_equipment`) và
`PATCH /api/equipment/{code}` (`update_equipment`).

Dòng "Thêm", "Mã trùng" (gồm hai lần thêm đồng thời), "Mã sai", "Sửa mã" và "Quyền"
(ghi). Gọi qua `django.test.Client` (chuỗi middleware thật) bằng phiên Điều độ/Quản
trị. Ca đồng thời chạy thật trên PostgreSQL: `django_db(transaction=True)`, hai luồng
(mỗi luồng một kết nối), gọi vỏ `@entrypoint`.
"""

from __future__ import annotations

import threading
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from django.db import IntegrityError

from mis.audit.models import AuditEntry
from mis.catalog import services as catalog_services
from mis.catalog.models import Equipment
from mis.catalog.rules.equipment import EquipmentChanges
from mis.catalog.rules.equipment import EquipmentType
from mis.catalog.rules.equipment import NewEquipment
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes
from mis.operations import services
from mis.operations.tests.helpers import client_for
from mis.operations.tests.helpers import equipment_state
from mis.operations.tests.helpers import send

if TYPE_CHECKING:
    from django.test import Client

pytestmark = pytest.mark.django_db

CODE_INVALID = (
    "Mã thiết bị dài 2 đến 20 ký tự, chỉ gồm chữ không dấu, số và dấu gạch ngang "
    "(vd. QC15, RTG-07)."
)
CODE_TAKEN = "Mã thiết bị đã có. Chọn mã khác."
WRITE_ROLES_DENIED = [role for role in Role if role is not Role.DISPATCHER_ADMIN]


def create(client: Client, code: object, kind: object = "RTG"):
    return send(client, "post", "", {"code": code, "type": kind})


def patch(client: Client, code: str, body: dict):
    return send(client, "patch", f"/{code}", body)


def assert_validation(response, fields: dict) -> None:
    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.json()
    assert response.json() == {
        "code": "VALIDATION_ERROR",
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": fields,
    }


# ---------------------------------------------------------------------------
# Thêm.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "kind", "stored"),
    [("rtg-07", "RTG", "RTG-07"), ("  Qc15 ", "STS", "QC15")],
    ids=["rtg-chu-thuong", "sts-khoang-trang"],
)
def test_create_stores_the_uppercase_code_active_version_1(
    admin,
    dispatcher,
    raw,
    kind,
    stored,
):
    response = create(admin, raw, kind)

    assert response.status_code == HTTPStatus.OK, response.json()
    assert response.json() == {
        "id": Equipment.objects.get().pk,
        "code": stored,
        "type": kind,
        "status": "ACTIVE",
        "version": 1,
        "blocks": [],
    }
    equipment = Equipment.objects.get()
    assert (equipment.code, equipment.type, equipment.status, equipment.version) == (
        stored,
        kind,
        "ACTIVE",
        1,
    )
    entry = AuditEntry.objects.get()
    assert entry.action == "EQUIPMENT_CREATE"
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "Equipment",
        equipment.pk,
        stored,
    )
    assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
        "USER",
        dispatcher.pk,
        "dieu.do",
    )
    assert entry.before is None
    assert entry.after == {"code": stored, "type": kind, "status": "ACTIVE"}


def test_status_in_the_create_body_is_ignored(admin):
    """Thêm mới luôn ACTIVE: trường lạ (`status`) gửi kèm bị bỏ qua."""
    response = send(
        admin,
        "post",
        "",
        {"code": "RTG-07", "type": "RTG", "status": "MAINTENANCE"},
    )

    assert response.status_code == HTTPStatus.OK
    assert response.json()["status"] == "ACTIVE"


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({}, {"code": ["Bắt buộc nhập."], "type": ["Bắt buộc nhập."]}),
        ({"code": "RTG-07"}, {"type": ["Bắt buộc nhập."]}),
        (
            {"code": "RTG-07", "type": "CRANE"},
            {"type": ["Giá trị không nằm trong danh sách cho phép."]},
        ),
        (
            {"code": "RTG-07", "type": "rtg"},
            {"type": ["Giá trị không nằm trong danh sách cho phép."]},
        ),
        ({"code": 7, "type": "RTG"}, {"code": ["Phải là chuỗi ký tự."]}),
        ({"code": None, "type": "RTG"}, {"code": ["Phải là chuỗi ký tự."]}),
    ],
    ids=["rong", "thieu-loai", "loai-la", "loai-chu-thuong", "ma-so", "ma-null"],
)
def test_wrong_body_is_422_and_creates_nothing(admin, body, fields):
    response = send(admin, "post", "", body)

    assert_validation(response, fields)
    assert not Equipment.objects.exists()
    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Mã sai.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("", "Bắt buộc nhập."),
        ("   ", "Bắt buộc nhập."),
        ("RTG 07", CODE_INVALID),
        ("RTG_07", CODE_INVALID),
        ("RTG#7", CODE_INVALID),
        ("RTGĐ7", CODE_INVALID),
        ("rtgß", CODE_INVALID),
        ("R", CODE_INVALID),
        ("A" * 21, CODE_INVALID),
        ("RTG\x0007", CODE_INVALID),
    ],
    ids=[
        "rong",
        "chi-khoang-trang",
        "dau-cach-giua",
        "gach-duoi",
        "ky-tu-la",
        "co-dau",
        "ky-tu-unicode-viet-hoa-thanh-ascii",
        "mot-ky-tu",
        "qua-20",
        "nul",
    ],
)
def test_invalid_code_is_422_on_create_and_on_rename(admin, code, message):
    create_equipment("RTG-07")
    before = equipment_state()

    created = create(admin, code)
    renamed = patch(admin, "RTG-07", {"version": 1, "code": code})

    assert_validation(created, {"code": [message]})
    assert_validation(renamed, {"code": [message]})
    assert equipment_state() == before
    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Mã trùng.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("code", ["RTG-07", "Rtg-07", " rtg-07 "])
def test_taken_code_is_422_on_create_even_with_another_case(admin, code):
    create_equipment("RTG-07")
    before = equipment_state()

    response = create(admin, code, "STS")

    assert_validation(response, {"code": [CODE_TAKEN]})
    assert equipment_state() == before
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize("code", ["RTG-08", "Rtg-08"])
def test_taken_code_is_422_on_rename_even_with_another_case(admin, code):
    create_equipment("RTG-07")
    create_equipment("RTG-08")
    before = equipment_state()

    response = patch(admin, "RTG-07", {"version": 1, "code": code})

    assert_validation(response, {"code": [CODE_TAKEN]})
    assert equipment_state() == before
    assert not AuditEntry.objects.exists()


@pytest.fixture
def meet_after_checks(monkeypatch):
    """Hai yêu cầu cùng đi qua bước kiểm trùng (cả hai thấy "chưa có") rồi mới ghi: lần
    ghi sau gặp ràng buộc duy nhất của CSDL thay vì bị bước kiểm trùng chặn trước."""
    barrier = threading.Barrier(2)
    original = catalog_services.equipment_code_taken

    def taken(code: str, *, except_id: int | None = None) -> bool:
        result = original(code, except_id=except_id)
        barrier.wait(timeout=10)
        return result

    monkeypatch.setattr(catalog_services, "equipment_code_taken", taken)


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("meet_after_checks")
def test_concurrent_creates_with_the_same_code_one_wins_other_is_422():
    actor = user_actor(UserFactory.create(username="dieu.do"))
    calls = [
        lambda code=code, kind=kind: services.create_equipment(
            actor,
            NewEquipment(code=code, type=kind),
        )
        for code, kind in (("RTG-07", EquipmentType.RTG), ("rtg-07", EquipmentType.STS))
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert successes[0].code == "RTG-07"
    assert len(errors) == 1
    assert errors[0].code == ErrorCode.VALIDATION_ERROR
    assert errors[0].fields == {"code": [CODE_TAKEN]}
    # 422 đến từ ràng buộc duy nhất của CSDL, không từ bước kiểm trùng.
    assert isinstance(errors[0].__cause__, IntegrityError)
    assert Equipment.objects.filter(code="RTG-07").count() == 1
    assert AuditEntry.objects.filter(action="EQUIPMENT_CREATE").count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("meet_after_checks")
def test_concurrent_renames_to_the_same_code_one_wins_other_is_422():
    actor = user_actor(UserFactory.create(username="dieu.do"))
    create_equipment("RTG-07")
    create_equipment("RTG-08")
    calls = [
        lambda code=code: services.update_equipment(
            actor,
            code,
            EquipmentChanges(version=1, code="RTG-09"),
        )
        for code in ("RTG-07", "RTG-08")
    ]

    successes, errors = split_outcomes(run_together(*calls))

    assert len(successes) == 1
    assert [error.fields for error in errors] == [{"code": [CODE_TAKEN]}]
    assert isinstance(errors[0].__cause__, IntegrityError)
    assert sorted(Equipment.objects.values_list("code", flat=True)) in (
        ["RTG-07", "RTG-09"],
        ["RTG-08", "RTG-09"],
    )
    assert AuditEntry.objects.filter(action="EQUIPMENT_UPDATE").count() == 1


# ---------------------------------------------------------------------------
# Sửa mã.
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("blocks")
def test_rename_bumps_the_version_and_logs_before_after(admin, dispatcher):
    rtg = create_equipment("RTG-07", blocks=("F5",))

    response = patch(admin, "RTG-07", {"version": 1, "code": "rtg-70"})

    assert response.status_code == HTTPStatus.OK, response.json()
    assert response.json() == {
        "id": rtg.pk,
        "code": "RTG-70",
        "type": "RTG",
        "status": "ACTIVE",
        "version": 2,
        "blocks": ["F5"],
    }
    rtg.refresh_from_db()
    assert (rtg.code, rtg.version) == ("RTG-70", 2)
    entry = AuditEntry.objects.get()
    assert entry.action == "EQUIPMENT_UPDATE"
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "Equipment",
        rtg.pk,
        "RTG-70",
    )
    assert entry.actor_id == dispatcher.pk
    assert (entry.before, entry.after) == ({"code": "RTG-07"}, {"code": "RTG-70"})


def test_two_renames_in_a_row_need_the_new_version(admin):
    create_equipment("RTG-07")

    first = patch(admin, "RTG-07", {"version": 1, "code": "RTG-70"})
    second = patch(admin, "rtg-70", {"version": 2, "code": "RTG-77"})

    assert first.status_code == second.status_code == HTTPStatus.OK
    assert second.json()["version"] == 3  # noqa: PLR2004
    assert Equipment.objects.get().code == "RTG-77"


def test_stale_version_is_409_and_saves_nothing(admin):
    create_equipment("RTG-07")
    patch(admin, "RTG-07", {"version": 1, "code": "RTG-70"})
    before = equipment_state()

    response = patch(admin, "RTG-70", {"version": 1, "code": "RTG-77"})

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "STALE_VERSION",
        "message": ERROR_MESSAGES[ErrorCode.STALE_VERSION],
        "fields": {},
    }
    assert equipment_state() == before
    assert AuditEntry.objects.count() == 1


def test_version_is_checked_before_the_code(admin):
    create_equipment("RTG-07")

    response = patch(admin, "RTG-07", {"version": 9, "code": "R"})

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "STALE_VERSION"


@pytest.mark.parametrize(
    "body",
    [
        {"version": 1, "code": "RTG-07"},
        {"version": 1, "code": " rtg-07 "},
        {"version": 1},
        {"version": 1, "code": None},
        {"version": 1, "type": "STS"},
    ],
    ids=["cung-ma", "khac-hoa-thuong", "chi-version", "null", "doi-loai-bi-bo-qua"],
)
def test_nothing_to_change_is_200_without_version_bump_or_audit(admin, body):
    create_equipment("RTG-07")
    before = equipment_state()

    response = patch(admin, "RTG-07", body)

    assert response.status_code == HTTPStatus.OK
    assert response.json()["version"] == 1
    assert response.json()["type"] == "RTG"
    assert equipment_state() == before
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({}, {"version": ["Bắt buộc nhập."]}),
        ({"code": "RTG-70"}, {"version": ["Bắt buộc nhập."]}),
        ({"version": "1", "code": "RTG-70"}, {"version": ["Phải là số nguyên."]}),
        ({"version": 1, "code": 70}, {"code": ["Phải là chuỗi ký tự."]}),
    ],
    ids=["rong", "thieu-version", "version-chuoi", "ma-so"],
)
def test_wrong_update_body_is_422(admin, body, fields):
    create_equipment("RTG-07")
    before = equipment_state()

    response = patch(admin, "RTG-07", body)

    assert_validation(response, fields)
    assert equipment_state() == before


@pytest.mark.parametrize("code", ["RTG-99", "R", "RTG 07", "x" * 300])
def test_unknown_equipment_is_404(admin, code):
    create_equipment("RTG-07")

    response = patch(admin, code, {"version": 1, "code": "RTG-70"})

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"
    assert not AuditEntry.objects.exists()


def test_path_code_is_matched_without_case(admin):
    create_equipment("RTG-07")

    response = patch(admin, "rtg-07", {"version": 1, "code": "RTG-70"})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["code"] == "RTG-70"


@pytest.mark.django_db(transaction=True)
def test_concurrent_renames_of_one_equipment_go_one_after_another(monkeypatch):
    """Hai lần sửa cùng thiết bị, cùng `version` 1, bắt đầu cùng lúc (cả hai đã tìm
    thấy thiết bị): khóa dòng cho từng lần đi lần lượt; lần sau thấy version 2 nên nhận
    409 STALE_VERSION, không ghi đè lần trước."""
    rtg = create_equipment("RTG-07")
    actor = user_actor(UserFactory.create(username="dieu.do"))
    barrier = threading.Barrier(2)
    original = catalog_services.find_equipment_id

    def find_after_both_arrive(code: str) -> int | None:
        found = original(code)
        barrier.wait(timeout=10)
        return found

    monkeypatch.setattr(catalog_services, "find_equipment_id", find_after_both_arrive)

    successes, errors = split_outcomes(
        run_together(
            lambda: services.update_equipment(
                actor,
                "RTG-07",
                EquipmentChanges(version=1, code="RTG-70"),
            ),
            lambda: services.update_equipment(
                actor,
                "RTG-07",
                EquipmentChanges(version=1, code="RTG-77"),
            ),
        ),
    )

    assert len(successes) == 1
    assert [error.code for error in errors] == [ErrorCode.STALE_VERSION]
    rtg.refresh_from_db()
    assert (rtg.code, rtg.version) == (successes[0].code, 2)
    assert AuditEntry.objects.filter(action="EQUIPMENT_UPDATE").count() == 1


def test_service_checks_the_code_itself(dispatcher):
    """Hàm lõi tự kiểm luật mã (không dựa vào schema của API)."""
    with pytest.raises(DomainError) as caught:
        services.create_equipment(
            user_actor(dispatcher),
            NewEquipment(code="RTG 07", type=EquipmentType.RTG),
        )

    assert caught.value.code == ErrorCode.VALIDATION_ERROR
    assert caught.value.fields == {"code": [CODE_INVALID]}


# ---------------------------------------------------------------------------
# Quyền ghi.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", WRITE_ROLES_DENIED, ids=str)
def test_other_roles_cannot_create_or_rename(role):
    create_equipment("RTG-07")
    before = equipment_state()
    client = client_for(role)

    created = create(client, "RTG-08")
    renamed = patch(client, "RTG-07", {"version": 1, "code": "RTG-70"})

    for response in (created, renamed):
        assert response.status_code == HTTPStatus.FORBIDDEN
        assert response.json()["code"] == "PERMISSION_DENIED"
    assert equipment_state() == before
    assert not AuditEntry.objects.exists()
