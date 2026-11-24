"""I/O Matrix story 2.1 phần A: `PATCH /api/blocks/{code}` (`update_block_layout`).

Dòng "Sửa", "Không đổi gì", "Sửa trùng lúc", "Giá trị sai", "Quyền ghi" (sửa) và "Khóa
block". Gọi qua `django.test.Client` (chuỗi middleware thật) bằng phiên Điều độ/Quản
trị; bãi có 24 block mặc định ghi thẳng bằng ORM (không nhật ký). Ca đồng thời chạy
thật trên PostgreSQL: `django_db(transaction=True)`, hai luồng (mỗi luồng một kết
nối), gọi vỏ `@entrypoint`.

Story 2.5 thêm các dòng "D9 hạ giới hạn tier", "D9 thu nhỏ", "D9 không đụng claim":
claim ghi thẳng bằng ORM (`yard.tests.factories.create_claim`).
"""

from __future__ import annotations

import threading
from http import HTTPStatus
from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.test import Client

from mis.audit.models import AuditEntry
from mis.catalog import services as catalog_services
from mis.catalog.models import Block
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.rules.layout import BlockLayout
from mis.catalog.rules.layout import LayoutChanges
from mis.catalog.rules.layout import SpecialZone
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import user_actor
from mis.common.entrypoint import entrypoint
from mis.common.errors import ERROR_MESSAGES
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.locks import LockNamespace
from mis.common.roles import Role
from mis.common.tests.test_locks import other_connection_can_take
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.identity.tests.test_accounts import run_together
from mis.identity.tests.test_accounts import split_outcomes
from mis.yard import services
from mis.yard.tests.factories import create_claim

if TYPE_CHECKING:
    from mis.identity.models import User

pytestmark = pytest.mark.django_db

URL = "/api/blocks"
DIMENSION_RANGE = "Nhập số nguyên từ 1 đến 99."
NOT_REEFER = (
    "Chỉ block khu Reefer có ổ cắm reefer. Nhập 0, hoặc đổi khu đặc biệt sang Reefer."
)
REEFER_BOUND_1800 = (
    "Số ổ cắm reefer phải từ 0 đến 1.800 (số row nhân số bay nhân giới hạn tier)."
)
NEGATIVE_PLUGS = "Số ổ cắm reefer không được âm."
LAYOUT_FIELDS = (
    "rows",
    "bays",
    "tiers",
    "tier_limit",
    "direction",
    "special_zone",
    "reefer_plugs",
)


@pytest.fixture(autouse=True)
def blocks(db) -> dict[str, Block]:
    return {block.code: block for block in create_default_blocks()}


@pytest.fixture
def dispatcher() -> User:
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def admin(dispatcher) -> Client:
    client = Client()
    client.force_login(dispatcher)
    return client


def patch(client: Client, code: str, body: dict[str, Any]):
    return client.patch(f"{URL}/{code}", data=body, content_type="application/json")


def layout_of(code: str) -> dict[str, Any]:
    block = Block.objects.get(code=code)
    return {name: getattr(block, name) for name in (*LAYOUT_FIELDS, "layout_version")}


def all_layouts() -> list[dict[str, Any]]:
    return [dict(row) for row in Block.objects.order_by("pk").values()]


# ---------------------------------------------------------------------------
# Sửa.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "case",
    [
        ("F1", {"direction": "IMPORT"}, {"direction": "EXPORT"}),
        ("F1", {"tier_limit": 3}, {"tier_limit": 4}),
        (
            "F1",
            {"rows": 8, "bays": 60, "tiers": 5},
            {"rows": 6, "bays": 75, "tiers": 4},
        ),
        ("H11", {"reefer_plugs": 200}, {"reefer_plugs": 150}),
        (
            "F7",
            {"special_zone": "REEFER", "reefer_plugs": 100},
            {"special_zone": "NONE", "reefer_plugs": 0},
        ),
        (
            "H12",
            {"special_zone": "DG", "reefer_plugs": 0},
            {"special_zone": "REEFER", "reefer_plugs": 150},
        ),
        (
            "F1",
            {
                "rows": 8,
                "bays": 60,
                "tiers": 5,
                "tier_limit": 5,
                "direction": "IMPORT",
                "special_zone": "REEFER",
                "reefer_plugs": 100,
            },
            {
                "rows": 6,
                "bays": 75,
                "tiers": 4,
                "tier_limit": 4,
                "direction": "EXPORT",
                "special_zone": "NONE",
                "reefer_plugs": 0,
            },
        ),
    ],
    ids=[
        "huong-hang",
        "gioi-han-tier",
        "kich-thuoc",
        "o-reefer",
        "thanh-reefer",
        "bo-reefer",
        "tat-ca-truong",
    ],
)
def test_change_bumps_the_version_and_logs_only_changed_keys(admin, dispatcher, case):
    """`case`: (mã block, trường gửi đổi, giá trị trước của các trường đó)."""
    code, changes, before = case
    block_id = Block.objects.get(code=code).pk

    response = patch(admin, code, {"layout_version": 1, **changes})

    assert response.status_code == HTTPStatus.OK, response.json()
    body = response.json()
    assert body["code"] == code
    assert body["layout_version"] == 2  # noqa: PLR2004
    assert body["is_code_locked"] is False
    for name, value in changes.items():
        assert body[name] == value
    stored = layout_of(code)
    assert stored == {name: body[name] for name in stored}
    entry = AuditEntry.objects.get()
    assert entry.action == "BLOCK_UPDATE"
    assert (entry.object_type, entry.object_id, entry.object_code) == (
        "Block",
        block_id,
        code,
    )
    assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
        "USER",
        dispatcher.pk,
        "dieu.do",
    )
    assert entry.before == before
    assert entry.after == changes
    assert entry.reason == ""


def test_untouched_fields_and_other_blocks_stay_the_same(admin):
    others = [row for row in all_layouts() if row["code"] != "F1"]
    old = layout_of("F1")

    patch(admin, "F1", {"layout_version": 1, "tier_limit": 2})

    assert layout_of("F1") == {**old, "tier_limit": 2, "layout_version": 2}
    assert [row for row in all_layouts() if row["code"] != "F1"] == others


def test_two_changes_in_a_row_need_the_new_version(admin):
    first = patch(admin, "F1", {"layout_version": 1, "tier_limit": 3})
    second = patch(admin, "F1", {"layout_version": 2, "direction": "EMPTY"})

    assert first.status_code == second.status_code == HTTPStatus.OK
    assert second.json()["layout_version"] == 3  # noqa: PLR2004
    assert second.json()["tier_limit"] == 3  # noqa: PLR2004
    assert AuditEntry.objects.filter(action="BLOCK_UPDATE").count() == 2  # noqa: PLR2004


def test_lowering_tiers_together_with_tier_limit_is_valid(admin):
    response = patch(admin, "F1", {"layout_version": 1, "tiers": 3, "tier_limit": 3})

    assert response.status_code == HTTPStatus.OK
    assert (response.json()["tiers"], response.json()["tier_limit"]) == (3, 3)


def test_code_in_the_body_is_ignored(admin):
    """Không sửa được mã block: `code` gửi kèm bị bỏ qua (cách chọn của story 2.1)."""
    response = patch(admin, "F1", {"layout_version": 1, "code": "Z9", "tier_limit": 3})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["code"] == "F1"
    assert Block.objects.filter(code="F1", tier_limit=3).exists()
    assert not Block.objects.filter(code="Z9").exists()
    assert AuditEntry.objects.get().after == {"tier_limit": 3}


def test_only_code_in_the_body_changes_nothing(admin):
    response = patch(admin, "F1", {"layout_version": 1, "code": "F2"})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["code"] == "F1"
    assert response.json()["layout_version"] == 1
    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Không đổi gì.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {
            "rows": 6,
            "bays": 75,
            "tiers": 4,
            "tier_limit": 4,
            "direction": "EXPORT",
            "special_zone": "NONE",
            "reefer_plugs": 0,
        },
        {"direction": "EXPORT"},
        {},
        {"rows": None, "direction": None},
    ],
    ids=["du-truong", "mot-truong", "chi-version", "null"],
)
def test_same_values_are_200_without_version_bump_or_audit(admin, body):
    old = all_layouts()

    response = patch(admin, "F1", {"layout_version": 1, **body})

    assert response.status_code == HTTPStatus.OK
    assert response.json()["layout_version"] == 1
    assert all_layouts() == old
    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Sửa trùng lúc (version cũ).
# ---------------------------------------------------------------------------


def test_stale_version_is_409_and_saves_nothing(admin):
    patch(admin, "F1", {"layout_version": 1, "tier_limit": 3})
    after_first = all_layouts()

    response = patch(admin, "F1", {"layout_version": 1, "direction": "IMPORT"})

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "STALE_VERSION",
        "message": ERROR_MESSAGES[ErrorCode.STALE_VERSION],
        "fields": {},
    }
    assert all_layouts() == after_first
    assert AuditEntry.objects.count() == 1


def test_version_is_checked_before_the_values(admin):
    response = patch(admin, "F1", {"layout_version": 7, "tier_limit": 9})

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["code"] == "STALE_VERSION"


# ---------------------------------------------------------------------------
# Giá trị sai.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "body", "fields"),
    [
        (
            "F1",
            {"tier_limit": 5},
            {"tier_limit": ["Giới hạn tier phải từ 1 đến số tier (4)."]},
        ),
        (
            "F1",
            {"tiers": 3},
            {"tier_limit": ["Giới hạn tier phải từ 1 đến số tier (3)."]},
        ),
        ("F1", {"rows": -1}, {"rows": [DIMENSION_RANGE]}),
        ("F1", {"bays": 0}, {"bays": [DIMENSION_RANGE]}),
        ("F1", {"tiers": 100, "tier_limit": 4}, {"tiers": [DIMENSION_RANGE]}),
        ("F1", {"rows": 10**30}, {"rows": [DIMENSION_RANGE]}),
        (
            "F1",
            {"tier_limit": 0},
            {"tier_limit": ["Giới hạn tier phải từ 1 đến số tier (4)."]},
        ),
        ("F1", {"reefer_plugs": 5}, {"reefer_plugs": [NOT_REEFER]}),
        ("H11", {"special_zone": "NONE"}, {"reefer_plugs": [NOT_REEFER]}),
        (
            "H11",
            {"reefer_plugs": 1801},
            {"reefer_plugs": [REEFER_BOUND_1800]},
        ),
        (
            "H11",
            {"reefer_plugs": -3},
            {"reefer_plugs": [NEGATIVE_PLUGS]},
        ),
        ("F1", {"rows": "6"}, {"rows": ["Phải là số nguyên."]}),
        ("F1", {"rows": 6.5}, {"rows": ["Phải là số nguyên."]}),
        ("F1", {"bays": True}, {"bays": ["Phải là số nguyên."]}),
        (
            "F1",
            {"direction": "SIDEWAYS"},
            {"direction": ["Giá trị không nằm trong danh sách cho phép."]},
        ),
        (
            "F1",
            {"special_zone": "OOG"},
            {"special_zone": ["Giá trị không nằm trong danh sách cho phép."]},
        ),
        (
            "F1",
            {"rows": 0, "tier_limit": 9, "reefer_plugs": 2},
            {
                "rows": [DIMENSION_RANGE],
                "tier_limit": ["Giới hạn tier phải từ 1 đến số tier (4)."],
                "reefer_plugs": [NOT_REEFER],
            },
        ),
    ],
    ids=[
        "gioi-han-tren-tier",
        "ha-tier-duoi-gioi-han",
        "am",
        "bang-0",
        "vuot-can",
        "so-rat-lon",
        "gioi-han-0",
        "o-reefer-ngoai-khu",
        "bo-khu-reefer-con-o",
        "o-reefer-vuot-can",
        "o-reefer-am",
        "chuoi",
        "so-thuc",
        "bool",
        "huong-hang-la",
        "khu-la",
        "nhieu-loi",
    ],
)
def test_invalid_values_are_422_with_fields_and_save_nothing(admin, code, body, fields):
    old = all_layouts()

    response = patch(admin, code, {"layout_version": 1, **body})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, response.json()
    assert response.json() == {
        "code": "VALIDATION_ERROR",
        "message": ERROR_MESSAGES[ErrorCode.VALIDATION_ERROR],
        "fields": fields,
    }
    assert all_layouts() == old
    assert not AuditEntry.objects.exists()


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({}, {"layout_version": ["Bắt buộc nhập."]}),
        ({"tier_limit": 3}, {"layout_version": ["Bắt buộc nhập."]}),
        ({"layout_version": "1"}, {"layout_version": ["Phải là số nguyên."]}),
        ({"layout_version": None}, {"layout_version": ["Phải là số nguyên."]}),
    ],
    ids=["rong", "thieu-version", "version-chuoi", "version-null"],
)
def test_missing_or_wrong_layout_version_is_422(admin, body, fields):
    old = all_layouts()

    response = patch(admin, "F1", body)

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert response.json()["fields"] == fields
    assert all_layouts() == old


@pytest.mark.parametrize("code", ["Z9", "f1", "F13", "F0", "load"])
def test_unknown_block_is_404(admin, code):
    response = patch(admin, code, {"layout_version": 1, "tier_limit": 3})

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"
    assert not AuditEntry.objects.exists()


def test_known_code_without_a_block_is_404(admin):
    Block.objects.filter(code="F5").delete()

    response = patch(admin, "F5", {"layout_version": 1, "tier_limit": 3})

    assert response.status_code == HTTPStatus.NOT_FOUND


# ---------------------------------------------------------------------------
# Quyền ghi.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    [role for role in Role if role is not Role.DISPATCHER_ADMIN],
    ids=str,
)
def test_other_roles_are_403_and_change_nothing(role):
    client = Client()
    client.force_login(UserFactory.create(role=role))
    old = all_layouts()

    response = patch(client, "F1", {"layout_version": 1, "tier_limit": 3})

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.json()["code"] == "PERMISSION_DENIED"
    assert all_layouts() == old
    assert not AuditEntry.objects.exists()


# ---------------------------------------------------------------------------
# Khóa block và chỗ gắn kiểm claim (story 2.5).
# ---------------------------------------------------------------------------


def test_update_takes_the_block_lock_before_the_row_lock(admin, blocks, monkeypatch):
    """Thứ tự khóa (`common/locks.py`): khóa advisory `(BLOCK, id)` rồi mới khóa dòng
    Block. Khóa dòng một mình cũng tuần tự hóa hai lần sửa, nên test đồng thời không
    bắt được việc bỏ khóa advisory; test này bắt."""
    calls: list[tuple[Any, ...]] = []
    original_lock = services.advisory_xact_lock
    original_row = catalog_services.lock_block_row

    def spy_lock(namespace, key):
        calls.append(("advisory", namespace, key))
        original_lock(namespace, key)

    def spy_row(block_id):
        calls.append(("row", block_id))
        return original_row(block_id)

    monkeypatch.setattr(services, "advisory_xact_lock", spy_lock)
    monkeypatch.setattr(catalog_services, "lock_block_row", spy_row)

    patch(admin, "F1", {"layout_version": 1, "tier_limit": 3})

    block_id = blocks["F1"].pk
    assert calls == [("advisory", LockNamespace.BLOCK, block_id), ("row", block_id)]


def test_lock_blocks_locks_each_id_once_in_ascending_order(monkeypatch):
    locked: list[tuple[LockNamespace, int]] = []
    monkeypatch.setattr(
        services,
        "advisory_xact_lock",
        lambda namespace, key: locked.append((namespace, key)),
    )

    @entrypoint
    def lock() -> None:
        services.lock_blocks([7, 3, 7, 1, 3])

    lock()

    assert locked == [
        (LockNamespace.BLOCK, 1),
        (LockNamespace.BLOCK, 3),
        (LockNamespace.BLOCK, 7),
    ]


def test_lock_blocks_outside_a_transaction_is_an_assertion_error():
    with pytest.raises(AssertionError, match="@entrypoint"):
        services.lock_blocks([1])


def test_update_holds_the_block_lock_before_the_claim_check(admin, blocks, monkeypatch):
    """Khi tới bước kiểm claim, khóa advisory `(BLOCK, id)` đang bị giữ: kết nối khác
    không lấy được. Hook nhận id block và bố cục mới."""
    seen: list[Any] = []

    def check(block_id, layout):
        seen.append(
            (
                block_id,
                layout.tier_limit,
                other_connection_can_take(LockNamespace.BLOCK, block_id),
            ),
        )

    monkeypatch.setattr(services, "check_claims_fit_layout", check)

    patch(admin, "F1", {"layout_version": 1, "tier_limit": 3})

    assert seen == [(blocks["F1"].pk, 3, False)]


def test_claim_check_is_skipped_when_nothing_changes(admin, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(
        services,
        "check_claims_fit_layout",
        lambda block_id, layout: calls.append(block_id),
    )

    patch(admin, "F1", {"layout_version": 1, "tier_limit": 4})

    assert calls == []


def test_claim_check_refusal_saves_nothing(admin, monkeypatch):
    """Story 2.5 sẽ ném 409 ở hook: không ghi gì, không nhật ký."""

    def refuse(block_id, layout):
        raise DomainError(ErrorCode.HC_VIOLATION)

    monkeypatch.setattr(services, "check_claims_fit_layout", refuse)
    old = all_layouts()

    response = patch(admin, "F1", {"layout_version": 1, "tier_limit": 3})

    assert response.status_code == HTTPStatus.CONFLICT
    assert all_layouts() == old
    assert not AuditEntry.objects.exists()


def test_the_empty_claim_check_accepts_any_layout(blocks):
    """Block không có claim: nhận mọi bố cục, kể cả thu nhỏ hết cỡ."""
    smallest = BlockLayout(
        rows=1,
        bays=1,
        tiers=1,
        tier_limit=1,
        direction=BlockDirection.EMPTY,
        special_zone=SpecialZone.NONE,
        reefer_plugs=0,
    )

    # Không ném lỗi.
    services.check_claims_fit_layout(blocks["F1"].pk, smallest)


# ---------------------------------------------------------------------------
# Claim đang có chặn bố cục mới (story 2.5).
# ---------------------------------------------------------------------------


def put(code: str, serial: int = 1, **values: Any) -> None:
    """Một container IN_YARD nằm ở ô `code` (ghi thẳng bằng ORM)."""
    box = create_container(container_number(serial), stage="IN_YARD", **values)
    create_claim(box, code)


def assert_unchanged(code: str, before: dict[str, Any]) -> None:
    assert layout_of(code) == before
    assert layout_of(code)["layout_version"] == 1
    assert not AuditEntry.objects.filter(action="BLOCK_UPDATE").exists()


def test_lowering_the_tier_limit_below_a_container_is_409_hc3(admin):
    put("F1-10-1-4")
    before = layout_of("F1")

    response = patch(admin, "F1", {"layout_version": 1, "tier_limit": 3})

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "HC_VIOLATION",
        "message": (
            "Bố cục mới không khớp container đang có trong block F1. Vi phạm HC-3: ô "
            "F1-10-1-4 vượt giới hạn tier 3 mới của block F1."
        ),
        "fields": {},
        "hc_violations": [
            {
                "code": "HC-3",
                "message": (
                    "Vi phạm HC-3: ô F1-10-1-4 vượt giới hạn tier 3 mới của block F1."
                ),
            },
        ],
    }
    assert_unchanged("F1", before)


def test_shrinking_below_a_container_is_409_invalid_transition(admin):
    put("F1-70-1-1")
    before = layout_of("F1")

    response = patch(admin, "F1", {"layout_version": 1, "bays": 60})

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "INVALID_TRANSITION",
        "message": "Block F1 còn container ở bay 70, không thu nhỏ còn 60 bay được.",
        "fields": {},
    }
    assert_unchanged("F1", before)


def test_changing_the_zone_under_containers_is_409_with_every_rule(admin):
    put("F1-1-1-1", 1)
    put("F1-2-1-1", 2)
    before = layout_of("F1")

    response = patch(admin, "F1", {"layout_version": 1, "direction": "IMPORT"})

    assert response.status_code == HTTPStatus.CONFLICT
    body = response.json()
    assert [item["code"] for item in body["hc_violations"]] == ["HC-4"]
    assert "các ô F1-1-1-1, F1-2-1-1" in body["hc_violations"][0]["message"]
    assert_unchanged("F1", before)


def test_the_message_lists_every_rule_and_at_most_five_slots_each(admin):
    """Màn D9 chỉ hiện `message`: câu chung nối câu của từng vi phạm, mỗi câu nêu tối
    đa 5 ô kèm "và n ô khác"."""
    for bay in range(1, 8):
        put(f"F1-{bay}-1-4", bay)

    response = patch(
        admin,
        "F1",
        {"layout_version": 1, "tier_limit": 3, "direction": "IMPORT"},
    )

    assert response.status_code == HTTPStatus.CONFLICT
    body = response.json()
    slots = "F1-1-1-4, F1-2-1-4, F1-3-1-4, F1-4-1-4, F1-5-1-4 và 2 ô khác"
    assert body["message"] == (
        "Bố cục mới không khớp container đang có trong block F1. "
        f"Vi phạm HC-3: các ô {slots} vượt giới hạn tier 3 mới của block F1. "
        f"Vi phạm HC-4: block F1 sẽ là khu nhập, nhưng các ô {slots} đang có hàng "
        "khác hướng."
    )
    assert [item["code"] for item in body["hc_violations"]] == ["HC-3", "HC-4"]


def test_shrinking_below_a_reservation_only_is_409(admin):
    box = create_container(container_number(1))
    create_claim(box, "F1-70-1-1", "RESERVED", seq=1, holder_order_id=4)
    before = layout_of("F1")

    response = patch(admin, "F1", {"layout_version": 1, "bays": 60})

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json() == {
        "code": "INVALID_TRANSITION",
        "message": "Block F1 còn container ở bay 70, không thu nhỏ còn 60 bay được.",
        "fields": {},
    }
    assert_unchanged("F1", before)


def test_a_change_that_fits_the_containers_is_200(admin):
    put("F1-10-1-1")

    response = patch(admin, "F1", {"layout_version": 1, "tier_limit": 3})

    assert response.status_code == HTTPStatus.OK, response.json()
    assert response.json()["layout_version"] == 2  # noqa: PLR2004
    assert layout_of("F1")["tier_limit"] == 3  # noqa: PLR2004


def test_claims_of_other_blocks_do_not_matter(admin):
    put("F2-10-1-4")

    response = patch(admin, "F1", {"layout_version": 1, "tier_limit": 3})

    assert response.status_code == HTTPStatus.OK, response.json()


def test_is_code_locked_shows_in_the_response(admin, blocks):
    Block.objects.filter(code="F1").update(code_used=True)

    body = patch(admin, "F1", {"layout_version": 1, "tier_limit": 3}).json()

    assert body["is_code_locked"] is True
    assert body["code"] == "F1"


@pytest.mark.django_db(transaction=True)
def test_concurrent_updates_of_one_block_go_one_after_another(monkeypatch):
    """Hai lần sửa cùng block, cùng `layout_version` 1, bắt đầu cùng lúc (cả hai đã
    tìm thấy block): khóa block cho từng lần đi lần lượt; lần sau thấy version 2 nên
    nhận 409 STALE_VERSION, không ghi đè lần trước."""
    block = Block.objects.get(code="F1")
    actor = user_actor(UserFactory.create(username="dieu.do"))
    barrier = threading.Barrier(2)
    original = catalog_services.find_block_id

    def find_after_both_arrive(code: str) -> int | None:
        barrier.wait(timeout=10)
        return original(code)

    monkeypatch.setattr(catalog_services, "find_block_id", find_after_both_arrive)

    results = run_together(
        lambda: services.update_block_layout(
            actor,
            "F1",
            LayoutChanges(layout_version=1, tier_limit=3),
        ),
        lambda: services.update_block_layout(
            actor,
            "F1",
            LayoutChanges(layout_version=1, direction=BlockDirection.EMPTY),
        ),
    )

    successes, errors = split_outcomes(results)
    assert len(successes) == 1
    assert successes[0].layout_version == 2  # noqa: PLR2004
    assert [error.code for error in errors] == [ErrorCode.STALE_VERSION]
    block.refresh_from_db()
    assert block.layout_version == 2  # noqa: PLR2004
    # Đúng một thay đổi được ghi, và chỉ một nhật ký.
    winner = successes[0]
    assert (block.tier_limit, block.direction) == (winner.tier_limit, winner.direction)
    assert (block.tier_limit == 3) != (block.direction == "EMPTY")  # noqa: PLR2004
    assert AuditEntry.objects.filter(action="BLOCK_UPDATE").count() == 1


def test_service_rejects_values_like_the_api(dispatcher):
    """Hàm lõi tự kiểm luật (không dựa vào schema của API)."""
    with pytest.raises(DomainError) as caught:
        services.update_block_layout(
            user_actor(dispatcher),
            "H11",
            LayoutChanges(layout_version=1, special_zone=SpecialZone.DG),
        )

    assert caught.value.code == ErrorCode.VALIDATION_ERROR
    assert caught.value.fields == {"reefer_plugs": [NOT_REEFER]}
