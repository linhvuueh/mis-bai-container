"""I/O Matrix story 2.2 phần A: `PUT /api/equipment/{code}/blocks`
(`assign_rtg_blocks`).

Dòng "Gán", "Chuyển block", "Bỏ gán", "Gán sai", "Gán đồng thời" và "Quyền" (gán), cùng
thứ tự khóa (advisory `(RTG_ASSIGNMENT, 0)` trước dòng Equipment, Equipment trước Block)
và chỗ gắn phản ứng của Epic 4. Gọi qua `django.test.Client` (chuỗi middleware thật)
bằng phiên Điều độ/Quản trị; bãi có 24 block mặc định ghi thẳng bằng ORM. Ca đồng thời
chạy thật trên PostgreSQL: `django_db(transaction=True)`, hai luồng (mỗi luồng một kết
nối), gọi vỏ `@entrypoint`.
"""

from __future__ import annotations

import threading
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from mis.audit.models import AuditEntry
from mis.catalog import services as catalog_services
from mis.catalog.models import Block
from mis.catalog.models import Equipment
from mis.catalog.rules.equipment import BlockAssignment
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import user_actor
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.locks import LockNamespace
from mis.common.roles import Role
from mis.common.tests.test_locks import other_connection_can_take
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes
from mis.operations import services
from mis.operations.tests.helpers import URL
from mis.operations.tests.helpers import block_rtg_state
from mis.operations.tests.helpers import blocks_of
from mis.operations.tests.helpers import client_for
from mis.operations.tests.helpers import equipment_state
from mis.operations.tests.helpers import send

if TYPE_CHECKING:
    from django.test import Client

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("blocks")]


def assign(client: Client, code: str, blocks: Any, version: Any = 1):
    return send(
        client,
        "put",
        f"/{code}/blocks",
        {"version": version, "blocks": blocks},
    )


def version_of(code: str) -> int:
    return Equipment.objects.get(code=code).version


def rtg_versions() -> dict[str, int]:
    """Mã block -> `rtg_version`."""
    return {code: version for code, (_, version) in block_rtg_state().items()}


def block_entries() -> list[tuple[str, Any, Any]]:
    """Nhật ký `EQUIPMENT_BLOCKS` theo thứ tự ghi: (mã RTG, before, after)."""
    return [
        (entry.object_code, entry.before, entry.after)
        for entry in AuditEntry.objects.filter(action="EQUIPMENT_BLOCKS").order_by("pk")
    ]


# ---------------------------------------------------------------------------
# Gán.
# ---------------------------------------------------------------------------


def test_assign_free_blocks(admin, dispatcher):
    rtg = create_equipment("RTG-07")
    create_equipment("QC15", "STS")
    others = {code: v for code, v in rtg_versions().items() if code not in {"F5", "F6"}}

    response = assign(admin, "RTG-07", ["F6", "F5"])

    assert response.status_code == HTTPStatus.OK, response.json()
    # Trả danh sách như GET.
    assert response.json() == admin.get(URL).json()
    assert response.json()["items"][1] == {
        "id": rtg.pk,
        "code": "RTG-07",
        "type": "RTG",
        "status": "ACTIVE",
        "version": 2,
        "blocks": ["F5", "F6"],
    }
    assert blocks_of("RTG-07") == ["F5", "F6"]
    versions = rtg_versions()
    assert (versions["F5"], versions["F6"]) == (2, 2)
    assert {code: versions[code] for code in others} == others
    entry = AuditEntry.objects.get()
    assert entry.action == "EQUIPMENT_BLOCKS"
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "Equipment",
        rtg.pk,
        "RTG-07",
    )
    assert entry.actor_id == dispatcher.pk
    assert (entry.before, entry.after) == ({"blocks": []}, {"blocks": ["F5", "F6"]})


def test_take_a_block_from_another_rtg(admin):
    """RTG-08 chọn F6 đang của RTG-07: F6 sang RTG-08; version của cả hai RTG + 1; hai
    nhật ký `EQUIPMENT_BLOCKS`."""
    create_equipment("RTG-07", blocks=("F5", "F6"))
    create_equipment("RTG-08")

    response = assign(admin, "RTG-08", ["F6"])

    assert response.status_code == HTTPStatus.OK, response.json()
    items = {item["code"]: item for item in response.json()["items"]}
    assert (items["RTG-07"]["blocks"], items["RTG-07"]["version"]) == (["F5"], 2)
    assert (items["RTG-08"]["blocks"], items["RTG-08"]["version"]) == (["F6"], 2)
    state = block_rtg_state()
    assert state["F6"] == ("RTG-08", 2)
    # F5 không đổi RTG: `rtg_version` giữ nguyên.
    assert state["F5"] == ("RTG-07", 1)
    assert block_entries() == [
        ("RTG-07", {"blocks": ["F5", "F6"]}, {"blocks": ["F5"]}),
        ("RTG-08", {"blocks": []}, {"blocks": ["F6"]}),
    ]


def test_take_blocks_from_two_rtgs_at_once(admin):
    create_equipment("RTG-07", blocks=("F5",))
    create_equipment("RTG-08", blocks=("H1", "H2"))
    create_equipment("RTG-09", blocks=("F1",))

    response = assign(admin, "RTG-09", ["F5", "H2", "F1"])

    assert response.status_code == HTTPStatus.OK
    assert blocks_of("RTG-09") == ["F1", "F5", "H2"]
    assert blocks_of("RTG-07") == []
    assert blocks_of("RTG-08") == ["H1"]
    assert [version_of(code) for code in ("RTG-07", "RTG-08", "RTG-09")] == [2, 2, 2]
    assert block_entries() == [
        ("RTG-07", {"blocks": ["F5"]}, {"blocks": []}),
        ("RTG-08", {"blocks": ["H1", "H2"]}, {"blocks": ["H1"]}),
        ("RTG-09", {"blocks": ["F1"]}, {"blocks": ["F1", "F5", "H2"]}),
    ]


def test_empty_set_unassigns_every_block(admin):
    create_equipment("RTG-07", blocks=("F5", "F6"))
    create_equipment("RTG-08", blocks=("F7",))

    response = assign(admin, "RTG-07", [])

    assert response.status_code == HTTPStatus.OK
    assert blocks_of("RTG-07") == []
    state = block_rtg_state()
    assert (state["F5"], state["F6"]) == ((None, 2), (None, 2))
    assert state["F7"] == ("RTG-08", 1)
    assert version_of("RTG-07") == 2  # noqa: PLR2004
    assert version_of("RTG-08") == 1
    assert block_entries() == [
        ("RTG-07", {"blocks": ["F5", "F6"]}, {"blocks": []}),
    ]


def test_new_set_replaces_the_old_one(admin):
    create_equipment("RTG-07", blocks=("F5", "F6"))

    assign(admin, "RTG-07", ["F6", "F7"])

    assert blocks_of("RTG-07") == ["F6", "F7"]
    versions = rtg_versions()
    assert (versions["F5"], versions["F6"], versions["F7"]) == (2, 1, 2)
    assert block_entries() == [
        ("RTG-07", {"blocks": ["F5", "F6"]}, {"blocks": ["F6", "F7"]}),
    ]


@pytest.mark.parametrize(
    "chosen",
    [["F5", "F6"], ["F6", "F5", "F6"]],
    ids=["cung-tap", "trung-ma"],
)
def test_same_set_is_200_without_version_bump_or_audit(admin, monkeypatch, chosen):
    create_equipment("RTG-07", blocks=("F5", "F6"))
    before = (equipment_state(), block_rtg_state())
    calls: list[Any] = []
    monkeypatch.setattr(
        services,
        "after_rtg_blocks_change",
        lambda actor, block_rtgs, orders: calls.append(block_rtgs),
    )

    response = assign(admin, "RTG-07", chosen)

    assert response.status_code == HTTPStatus.OK
    assert (equipment_state(), block_rtg_state()) == before
    assert not AuditEntry.objects.exists()
    assert calls == []


def test_duplicate_codes_count_once(admin):
    create_equipment("RTG-07")

    response = assign(admin, "RTG-07", ["F5", "F5", "F5"])

    assert response.status_code == HTTPStatus.OK
    assert blocks_of("RTG-07") == ["F5"]
    assert rtg_versions()["F5"] == 2  # noqa: PLR2004


def test_rtg_in_maintenance_can_still_get_blocks(admin):
    """RTG bảo trì vẫn giữ block; spec không cấm gán thêm cho RTG bảo trì."""
    create_equipment("RTG-07", status="MAINTENANCE", blocks=("F5",))

    response = assign(admin, "RTG-07", ["F5", "F6"])

    assert response.status_code == HTTPStatus.OK
    assert blocks_of("RTG-07") == ["F5", "F6"]


def test_two_assignments_in_a_row_need_the_new_version(admin):
    create_equipment("RTG-07")

    first = assign(admin, "RTG-07", ["F5"], version=1)
    second = assign(admin, "rtg-07", ["F5", "F6"], version=2)

    assert first.status_code == second.status_code == HTTPStatus.OK
    assert version_of("RTG-07") == 3  # noqa: PLR2004
    assert blocks_of("RTG-07") == ["F5", "F6"]


# ---------------------------------------------------------------------------
# Gán sai.
# ---------------------------------------------------------------------------


def test_sts_is_409_and_changes_nothing(admin):
    create_equipment("QC15", "STS")
    create_equipment("RTG-07", blocks=("F5",))
    before = (equipment_state(), block_rtg_state())

    response = assign(admin, "qc15", ["F5", "F6"])

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "INVALID_TRANSITION",
        "message": "Chỉ RTG phụ trách block. QC15 là STS.",
        "fields": {},
    }
    assert (equipment_state(), block_rtg_state()) == before
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize(
    ("chosen", "message"),
    [
        (["F5", "Z9"], "Bãi không có block Z9."),
        (["f5"], "Bãi không có block f5."),
        (["F13", "F5", "H0", "F13"], "Bãi không có block F13, H0."),
        (
            ["F5", *(f"Z{n}" for n in range(1, 8))],
            "Bãi không có block Z1, Z2, Z3, Z4, Z5, …",
        ),
    ],
    ids=["ma-la", "chu-thuong", "nhieu-ma", "chi-neu-5-ma-dau"],
)
def test_unknown_block_is_422_and_changes_nothing(admin, chosen, message):
    create_equipment("RTG-07", blocks=("F6",))
    before = (equipment_state(), block_rtg_state())

    response = assign(admin, "RTG-07", chosen)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json() == {
        "code": "VALIDATION_ERROR",
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": {"blocks": [message]},
    }
    assert (equipment_state(), block_rtg_state()) == before
    assert not AuditEntry.objects.exists()


def test_block_missing_from_the_yard_is_422(admin):
    """Mã thuộc 24 mã nhưng bãi không có block đó (vd. chưa nạp cấu hình)."""
    Block.objects.filter(code="F5").delete()
    create_equipment("RTG-07")

    response = assign(admin, "RTG-07", ["F5"])

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["fields"] == {"blocks": ["Bãi không có block F5."]}


def test_stale_version_is_409_and_changes_nothing(admin):
    create_equipment("RTG-07")
    assign(admin, "RTG-07", ["F5"], version=1)
    before = (equipment_state(), block_rtg_state())

    response = assign(admin, "RTG-07", ["F6"], version=1)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "STALE_VERSION",
        "message": ERROR_MESSAGES[ErrorCode.STALE_VERSION],
        "fields": {},
    }
    assert (equipment_state(), block_rtg_state()) == before
    assert AuditEntry.objects.count() == 1


def test_losing_a_block_bumps_the_version_seen_by_the_other_rtg(admin):
    """RTG-07 mất F6 về RTG-08 nên version của RTG-07 tăng: lưu RTG-07 với version đọc
    trước đó là 409."""
    create_equipment("RTG-07", blocks=("F5", "F6"))
    create_equipment("RTG-08")
    assign(admin, "RTG-08", ["F6"])

    response = assign(admin, "RTG-07", ["F5", "F6", "F7"], version=1)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "STALE_VERSION"
    assert blocks_of("RTG-08") == ["F6"]


def test_type_and_version_are_checked_before_the_block_codes(admin):
    create_equipment("QC15", "STS")
    create_equipment("RTG-07")

    sts = assign(admin, "QC15", ["Z9"], version=9)
    stale = assign(admin, "RTG-07", ["Z9"], version=9)

    assert sts.json()["code"] == "INVALID_TRANSITION"
    assert stale.json()["code"] == "STALE_VERSION"


@pytest.mark.parametrize("code", ["RTG-99", "R", "x" * 300])
def test_unknown_equipment_is_404(admin, code):
    create_equipment("RTG-07")

    response = assign(admin, code, ["F5"])

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({}, {"version": ["Bắt buộc nhập."], "blocks": ["Bắt buộc nhập."]}),
        ({"version": 1}, {"blocks": ["Bắt buộc nhập."]}),
        ({"blocks": ["F5"]}, {"version": ["Bắt buộc nhập."]}),
        ({"version": "1", "blocks": ["F5"]}, {"version": ["Phải là số nguyên."]}),
        ({"version": 1, "blocks": "F5"}, {"blocks": ["Giá trị không hợp lệ."]}),
        ({"version": 1, "blocks": [5]}, {"blocks.0": ["Phải là chuỗi ký tự."]}),
        # Cận 100 mã: quá thì 422 ở schema, không tới service.
        ({"version": 1, "blocks": ["F5"] * 101}, {"blocks": ["Giá trị không hợp lệ."]}),
        # Cận 10 ký tự mỗi mã.
        (
            {"version": 1, "blocks": ["F5", "X" * 11]},
            {"blocks.1": ["Tối đa 10 ký tự."]},
        ),
    ],
    ids=[
        "rong",
        "thieu-blocks",
        "thieu-version",
        "version-chuoi",
        "blocks-chuoi",
        "so",
        "qua-100-ma",
        "ma-qua-10-ky-tu",
    ],
)
def test_wrong_body_is_422(admin, body, fields):
    create_equipment("RTG-07")
    before = block_rtg_state()

    response = send(admin, "put", "/RTG-07/blocks", body)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["fields"] == fields
    assert block_rtg_state() == before


def test_service_refuses_sts_by_itself(dispatcher):
    """Hàm lõi tự kiểm loại (không dựa vào API)."""
    create_equipment("QC15", "STS")

    with pytest.raises(DomainError) as caught:
        services.assign_rtg_blocks(
            user_actor(dispatcher),
            "QC15",
            BlockAssignment(version=1, blocks=("F5",)),
        )

    assert caught.value.code == ErrorCode.INVALID_TRANSITION
    assert not Block.objects.filter(rtg__isnull=False).exists()


# ---------------------------------------------------------------------------
# Thứ tự khóa.
# ---------------------------------------------------------------------------


def test_assignment_lock_comes_before_equipment_rows_then_block_rows(
    admin,
    monkeypatch,
):
    """Khóa advisory `(RTG_ASSIGNMENT, 0)` trước, rồi dòng Equipment (RTG này và RTG mất
    block), rồi dòng Block đổi RTG (AD-28). Khóa dòng một mình cũng tuần tự hóa hai lần
    gán cùng RTG, nên test đồng thời một RTG không bắt được việc bỏ khóa advisory; test
    này bắt."""
    rtg_07 = create_equipment("RTG-07", blocks=("F5", "F6"))
    rtg_08 = create_equipment("RTG-08", blocks=("F1",))
    calls: list[tuple[Any, ...]] = []
    original_lock = services.advisory_xact_lock
    original_equipment = catalog_services.lock_equipment_rows
    original_blocks = catalog_services.lock_block_rtg_rows

    def spy_lock(namespace, key):
        calls.append(("advisory", namespace, key))
        original_lock(namespace, key)

    def spy_equipment(ids):
        ids = list(ids)
        calls.append(("equipment", sorted(ids)))
        return original_equipment(ids)

    def spy_blocks(ids):
        ids = list(ids)
        calls.append(("blocks", sorted(ids)))
        return original_blocks(ids)

    monkeypatch.setattr(services, "advisory_xact_lock", spy_lock)
    monkeypatch.setattr(catalog_services, "lock_equipment_rows", spy_equipment)
    monkeypatch.setattr(catalog_services, "lock_block_rtg_rows", spy_blocks)

    assign(admin, "RTG-08", ["F1", "F6"])

    block_ids = Block.objects.filter(code__in=["F6"]).values_list("pk", flat=True)
    assert calls == [
        ("advisory", LockNamespace.RTG_ASSIGNMENT, 0),
        ("equipment", sorted([rtg_07.pk, rtg_08.pk])),
        ("blocks", list(block_ids)),
    ]


def test_row_locks_are_taken_in_ascending_id_order(admin):
    """Câu lệnh khóa thật: advisory, rồi `SELECT … catalog_equipment … ORDER BY id …
    FOR UPDATE`, rồi `SELECT … catalog_block … ORDER BY id … FOR UPDATE`."""
    create_equipment("RTG-07", blocks=("F5",))
    create_equipment("RTG-08", blocks=("H1",))
    create_equipment("RTG-09")

    with CaptureQueriesContext(connection) as queries:
        response = assign(admin, "RTG-09", ["H1", "F5", "F2"])

    assert response.status_code == HTTPStatus.OK
    sql = [query["sql"] for query in queries.captured_queries]
    advisory = next(
        index
        for index, text in enumerate(sql)
        if "pg_advisory_xact_lock(3::int4, 0::int4)" in text
    )
    equipment = [
        index
        for index, text in enumerate(sql)
        if 'FROM "catalog_equipment"' in text and "FOR UPDATE" in text
    ]
    blocks = [
        index
        for index, text in enumerate(sql)
        if 'FROM "catalog_block"' in text and "FOR UPDATE" in text
    ]
    assert len(equipment) == len(blocks) == 1
    assert advisory < equipment[0] < blocks[0]
    assert 'ORDER BY "catalog_equipment"."id" ASC' in sql[equipment[0]]
    assert 'ORDER BY "catalog_block"."id" ASC' in sql[blocks[0]]


# ---------------------------------------------------------------------------
# Chỗ gắn phản ứng của Epic 4.
# ---------------------------------------------------------------------------


def test_blocks_hook_gets_old_and_new_rtg_while_the_lock_is_held(
    admin,
    dispatcher,
    monkeypatch,
):
    """Hook nhận tác nhân, id block -> (id RTG cũ, id RTG mới) của các block đổi RTG
    và các lệnh đã khóa (ở đây không có lệnh nào), khi khóa vẫn đang giữ."""
    rtg_07 = create_equipment("RTG-07", blocks=("F5", "F6"))
    rtg_08 = create_equipment("RTG-08")
    ids = dict(Block.objects.values_list("code", "pk"))
    seen: list[Any] = []

    def hook(actor, block_rtgs, orders):
        seen.append(
            (
                actor.id,
                dict(block_rtgs),
                dict(orders),
                blocks_of("RTG-08"),
                other_connection_can_take(LockNamespace.RTG_ASSIGNMENT, 0),
            ),
        )

    monkeypatch.setattr(services, "after_rtg_blocks_change", hook)

    assign(admin, "RTG-08", ["F6", "F7"])

    assert seen == [
        (
            dispatcher.pk,
            {ids["F6"]: (rtg_07.pk, rtg_08.pk), ids["F7"]: (None, rtg_08.pk)},
            {},
            ["F6", "F7"],
            False,
        ),
    ]


def test_blocks_hook_reports_unassigned_blocks_with_none_as_new(admin, monkeypatch):
    rtg = create_equipment("RTG-07", blocks=("F5",))
    calls: list[Any] = []
    monkeypatch.setattr(
        services,
        "after_rtg_blocks_change",
        lambda actor, block_rtgs, orders: calls.append(dict(block_rtgs)),
    )

    assign(admin, "RTG-07", [])

    assert calls == [{Block.objects.get(code="F5").pk: (rtg.pk, None)}]


def test_blocks_hook_refusal_saves_nothing(admin, monkeypatch):
    create_equipment("RTG-07", blocks=("F5",))
    before = (equipment_state(), block_rtg_state())

    def refuse(actor, block_rtgs, orders):
        raise DomainError(ErrorCode.BLOCKS_BUSY)

    monkeypatch.setattr(services, "after_rtg_blocks_change", refuse)

    response = assign(admin, "RTG-07", ["F6"])

    assert response.status_code == HTTPStatus.CONFLICT
    assert (equipment_state(), block_rtg_state()) == before
    assert not AuditEntry.objects.exists()


def test_blocks_hook_without_orders_writes_nothing(dispatcher):
    """Không có lệnh nào đã khóa thì hook không ghi gì (phản ứng thật của 4.10 có test
    ở `test_rtg_recompute.py`)."""
    services.after_rtg_blocks_change(
        user_actor(dispatcher),
        {1: (None, 2), 3: (2, None)},
        {},
    )

    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Gán đồng thời.
# ---------------------------------------------------------------------------


@pytest.fixture
def meet_at_the_lock(monkeypatch):
    """Hai lần gán cùng tới bước lấy khóa `(RTG_ASSIGNMENT, 0)` rồi mới lấy."""
    barrier = threading.Barrier(2)
    original = services.advisory_xact_lock

    def lock_after_both_arrive(namespace, key):
        barrier.wait(timeout=10)
        original(namespace, key)

    monkeypatch.setattr(services, "advisory_xact_lock", lock_after_both_arrive)


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("meet_at_the_lock")
def test_concurrent_assignments_of_one_rtg_go_one_after_another():
    """Hai lần gán cùng RTG, cùng `version` 1: đi lần lượt; lần sau thấy version 2 nên
    nhận 409 STALE_VERSION, không ghi đè lần trước."""
    rtg = create_equipment("RTG-07")
    actor = user_actor(UserFactory.create(username="dieu.do"))

    successes, errors = split_outcomes(
        run_together(
            lambda: services.assign_rtg_blocks(
                actor,
                "RTG-07",
                BlockAssignment(version=1, blocks=("F5",)),
            ),
            lambda: services.assign_rtg_blocks(
                actor,
                "RTG-07",
                BlockAssignment(version=1, blocks=("F6",)),
            ),
        ),
    )

    assert len(successes) == 1
    assert [error.code for error in errors] == [ErrorCode.STALE_VERSION]
    rtg.refresh_from_db()
    assert rtg.version == 2  # noqa: PLR2004
    assert blocks_of("RTG-07") in (["F5"], ["F6"])
    assert AuditEntry.objects.filter(action="EQUIPMENT_BLOCKS").count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("meet_at_the_lock")
def test_concurrent_assignments_of_one_block_to_two_rtgs_both_apply_in_turn():
    """RTG-07 và RTG-08 cùng chọn F5, mỗi bên đúng version của mình: khóa
    `(RTG_ASSIGNMENT, 0)` cho hai lần đi lần lượt, nên lần sau thấy F5 đã có RTG và
    chuyển nó sang mình. Không có khóa này, hai lần cùng đọc "F5 chưa có RTG" và lần sau
    thua ở `rtg_version` của F5."""
    create_equipment("RTG-07")
    create_equipment("RTG-08")
    actor = user_actor(UserFactory.create(username="dieu.do"))

    successes, errors = split_outcomes(
        run_together(
            lambda: services.assign_rtg_blocks(
                actor,
                "RTG-07",
                BlockAssignment(version=1, blocks=("F5",)),
            ),
            lambda: services.assign_rtg_blocks(
                actor,
                "RTG-08",
                BlockAssignment(version=1, blocks=("F5",)),
            ),
        ),
    )

    assert len(successes) == 2  # noqa: PLR2004
    assert errors == []
    owner, version = block_rtg_state()["F5"]
    assert owner in {"RTG-07", "RTG-08"}
    assert version == 3  # noqa: PLR2004
    loser = "RTG-08" if owner == "RTG-07" else "RTG-07"
    # Bên gán trước rồi mất F5: version 3; bên gán sau: version 2.
    assert (version_of(owner), version_of(loser)) == (2, 3)
    assert blocks_of(loser) == []
    assert AuditEntry.objects.filter(action="EQUIPMENT_BLOCKS").count() == 3  # noqa: PLR2004


# ---------------------------------------------------------------------------
# Quyền.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role is not Role.DISPATCHER_ADMIN],
    ids=str,
)
def test_other_roles_are_403_and_change_nothing(role):
    create_equipment("RTG-07")
    before = (equipment_state(), block_rtg_state())

    response = assign(client_for(role), "RTG-07", ["F5"])

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"
    assert (equipment_state(), block_rtg_state()) == before
    assert not AuditEntry.objects.exists()
