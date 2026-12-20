"""I/O Matrix story 2.11 phần B: import tồn bãi ban đầu `YARD_INVENTORY`.

Gọi API qua `django.test.Client` (chuỗi middleware thật); worker chạy bằng
`claim_next` + `run_task` (`import_helpers.run_worker`). Phần đọc dòng dùng chung với
import container (nhãn, chuyến, trùng số) đã có test ở
`mis/containers/tests/test_container_import.py`; ghi theo lô dùng chung ở
`mis/common/tests/test_imports_batches.py`.
"""

from __future__ import annotations

import dataclasses
import time
from http import HTTPStatus
from typing import Any

import pytest
from django.test import Client

from mis.audit.models import SOURCE_SLOT
from mis.audit.models import TARGET_SLOT
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventCause
from mis.audit.rules.events import EventKind
from mis.catalog.rules.layout import BlockDirection
from mis.catalog.tests.factories import create_default_blocks
from mis.common.actors import SYSTEM
from mis.common.actors import ActorKind
from mis.common.entrypoint import entrypoint
from mis.common.imports import registry
from mis.common.models import ImportCommitBatch
from mis.common.roles import Role
from mis.common.rules.slot import FORMAT_ERROR
from mis.common.rules.slot import Slot
from mis.common.tests.import_helpers import URL
from mis.common.tests.import_helpers import commit
from mis.common.tests.import_helpers import get_import
from mis.common.tests.import_helpers import read_xlsx
from mis.common.tests.import_helpers import run_worker
from mis.common.tests.import_helpers import upload
from mis.common.tests.import_helpers import xlsx_bytes
from mis.containers.models import Container
from mis.containers.rules.facts import CargoKind
from mis.containers.rules.facts import ContainerFacts
from mis.containers.rules.visit import Stage
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.yard import imports as yard_imports
from mis.yard import services
from mis.yard.models import CLAIM_SLOT
from mis.yard.models import SlotClaim
from mis.yard.rules import hc
from mis.yard.rules.replay import PositionEvent
from mis.yard.rules.replay import occupancy
from mis.yard.tests.factories import create_claim

pytestmark = pytest.mark.django_db

KIND = "YARD_INVENTORY"
HEADER = [
    "Số container",
    "Ô",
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
    "slot",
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
A = container_number(1, "EZY")
B = container_number(2, "EZY")
C = container_number(3, "EZY")
# Theo cấu hình mặc định: F1-F6 khu xuất, F7-F9 khu nhập.
EXPORT_BLOCKS = ("F1", "F2", "F3", "F4", "F5", "F6")


@pytest.fixture(autouse=True)
def _yard(settings):
    settings.MIS_MAX_VGM_KG = MAX_VGM
    create_default_blocks()


@pytest.fixture
def dispatcher(db):
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def admin(dispatcher) -> Client:
    client = Client()
    client.force_login(dispatcher)
    return client


def row(number: str, slot: str, **overrides: Any) -> list[Any]:
    """Một dòng của file mẫu: mặc định hàng xuất GP, các cột khác trống."""
    values: dict[str, Any] = {
        "number": number,
        "slot": slot,
        "direction": "Xuất",
        "kind": "GP",
        **overrides,
    }
    return [values.get(field) for field in FIELDS]


def validated(client: Client, rows: list[list[Any]]) -> dict[str, Any]:
    response = upload(client, KIND, "ton-bai.xlsx", xlsx_bytes([HEADER, *rows]))
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert run_worker() == 1
    return get_import(client, response.json()["id"])


def committed(client: Client, import_id: int) -> dict[str, Any]:
    response = commit(client, import_id)
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    assert run_worker() == 1
    return get_import(client, import_id)


def statuses(rows: list[dict[str, Any]]) -> list[tuple[int, str, str | None]]:
    return [(item["row"], item["status"], item["action"]) for item in rows]


def errors(item: dict[str, Any]) -> list[tuple[str | None, str, str]]:
    return [
        (error["field"], error["code"], error["message"]) for error in item["errors"]
    ]


def slot_of(number: str) -> Slot | None:
    claim = (
        SlotClaim.objects.filter(container__number=number, kind="OCCUPIED")
        .select_related("block")
        .first()
    )
    return None if claim is None else CLAIM_SLOT.to_slot(claim, claim.block.code)


def logged_events() -> list[PositionEvent]:
    return [
        PositionEvent(
            id=event.pk,
            occurred_at=event.occurred_at,
            kind=EventKind(event.kind),
            container_id=event.container_id,
            source=SOURCE_SLOT.to_slot(event, event.src_block_code),
            target=TARGET_SLOT.to_slot(event, event.dst_block_code),
        )
        for event in OperationEvent.objects.all()
    ]


def occupied() -> dict[int, Slot]:
    return {
        claim.container_id: CLAIM_SLOT.to_slot(claim, claim.block.code)
        for claim in SlotClaim.objects.filter(kind="OCCUPIED").select_related("block")
    }


@pytest.fixture
def system_place():
    """Đặt một lượt vào bãi qua `yard.services.place` (tác nhân SYSTEM, `cause = SEED`,
    có OperationEvent như dữ liệu mẫu)."""

    @entrypoint
    def _place(number: str, slot: str, **values: Any) -> Container:
        container = create_container(number, **values)
        services.place(
            SYSTEM,
            container_id=container.pk,
            slot=Slot.parse(slot),
            cause=EventCause.SEED,
        )
        return container

    return _place


# ---------------------------------------------------------------------------
# File mẫu.
# ---------------------------------------------------------------------------


def test_template_has_twelve_columns_number_slot_then_container_columns(admin):
    response = admin.get(f"{URL}/templates/{KIND}")

    assert response.status_code == HTTPStatus.OK
    sheets = read_xlsx(response.content)
    data_sheet = next(iter(sheets.values()))
    assert data_sheet[0] == HEADER
    kinds = admin.get(f"{URL}/kinds").json()["items"]
    inventory = next(item for item in kinds if item["kind"] == KIND)
    assert inventory["label"] == "Tồn bãi ban đầu"
    assert [column["field"] for column in inventory["columns"]] == FIELDS


# ---------------------------------------------------------------------------
# Luồng thật.
# ---------------------------------------------------------------------------


def test_three_rows_in_empty_slots_are_placed_with_import_events(admin, dispatcher):
    checked = validated(
        admin,
        [
            row(A, "F1-10-1-1", vgm_kg=20_400),
            row(B, "F1-10-2-1"),
            row(C, "f7-3-1-1", direction="nhap"),
        ],
    )

    assert statuses(checked["rows"]) == [
        (2, "VALID", "CREATE"),
        (3, "VALID", "CREATE"),
        (4, "VALID", "CREATE"),
    ]
    assert checked["validation"]["create"] == 3  # noqa: PLR2004
    # Xem trước không ghi gì.
    assert not Container.objects.exists()
    assert not OperationEvent.objects.exists()

    body = committed(admin, checked["id"])

    assert body["phase"] == "COMMITTED", body["error"]
    assert body["commit"] == {
        "total": 3,
        "create": 3,
        "update": 0,
        "unchanged": 0,
        "skipped": 0,
    }
    assert set(Container.objects.values_list("stage", flat=True)) == {"IN_YARD"}
    assert slot_of(A) == Slot.parse("F1-10-1-1")
    assert slot_of(C) == Slot.parse("F7-3-1-1")
    events = list(OperationEvent.objects.order_by("id"))
    assert [(event.kind, event.cause) for event in events] == [("PLACE", "IMPORT")] * 3
    assert {(event.actor_kind, event.on_behalf_of) for event in events} == {
        (ActorKind.SYSTEM.value, dispatcher.pk),
    }
    assert ImportCommitBatch.objects.filter(import_task_id=checked["id"]).count() == 1
    # Gộp mọi OperationEvent vị trí từ bãi rỗng ra đúng tập claim OCCUPIED.
    assert occupancy(logged_events()) == occupied()


def test_tier_two_listed_before_tier_one_is_valid_and_tier_one_is_written_first(
    admin,
):
    checked = validated(admin, [row(A, "F2-5-1-2"), row(B, "F2-5-1-1")])

    assert statuses(checked["rows"]) == [(2, "VALID", "CREATE"), (3, "VALID", "CREATE")]

    committed(admin, checked["id"])

    events = list(OperationEvent.objects.order_by("id"))
    assert [event.container_number for event in events] == [B, A]
    assert occupancy(logged_events()) == occupied()


# ---------------------------------------------------------------------------
# HC ở xem trước.
# ---------------------------------------------------------------------------


def test_export_goods_in_an_import_block_is_hc4_at_the_slot_column(admin):
    checked = validated(admin, [row(A, "F7-1-1-1")])

    [item] = checked["rows"]
    # Câu lấy từ nhân HC (rules), không chép ở handler.
    expected = hc.check(
        services.projected_yard(),
        hc.Place(
            target=Slot.parse("F7-1-1-1"),
            container=ContainerFacts(
                container_id=-1,
                kind=CargoKind.GP,
                direction=BlockDirection.EXPORT,
                vgm_kg=None,
                imdg_class=None,
            ),
            kind=hc.ClaimKind.OCCUPIED,
        ),
        max_vgm_kg=MAX_VGM,
    ).violations
    assert [violation.code for violation in expected] == [hc.HcCode.HC_4]
    assert errors(item) == [("slot", "HC-4", expected[0].message)]
    assert not Container.objects.exists()


def test_hc_inside_the_file_same_slot_is_hc1_and_floating_tier_is_hc2(admin):
    checked = validated(
        admin,
        [
            row(A, "F3-8-2-1"),
            row(B, "F3-8-2-1"),  # cùng ô với dòng 2
            row(C, "F3-9-1-2"),  # tier 2, không có tier 1
        ],
    )

    first, second, third = checked["rows"]
    assert first["status"] == "VALID"
    assert errors(second) == [
        ("slot", "HC-1", "Vi phạm HC-1: ô F3-8-2-1 đã có container."),
    ]
    assert errors(third) == [
        (
            "slot",
            "HC-2",
            "Vi phạm HC-2: ô dưới F3-9-1-1 đang trống, ô F3-9-1-2 sẽ lơ lửng.",
        ),
    ]


def test_every_violated_hc_is_one_error_with_its_code(admin):
    # DG, VGM vượt, tier 5: HC-3, HC-6, HC-8 cùng lúc ở khu xuất thường.
    checked = validated(
        admin,
        [row(A, "F4-1-1-5", kind="DG", imdg_class="3", vgm_kg=MAX_VGM + 1)],
    )

    [item] = checked["rows"]
    codes = [error["code"] for error in item["errors"]]
    assert "HC-3" in codes
    assert "HC-6" in codes
    assert "HC-8" in codes
    assert {error["field"] for error in item["errors"]} == {"slot"}


@pytest.mark.parametrize(
    ("slot", "expected"),
    [
        ("F5-31-2", FORMAT_ERROR),
        ("Z9-1-1-1", "Block Z9 không có trong bãi."),
        ("F5-99-1-1", None),  # câu của hc.slot_error, tính trong test
        ("", "Bắt buộc nhập."),
    ],
    ids=["sai-dang", "block-khong-co", "ngoai-block", "trong"],
)
def test_wrong_slot_is_an_error_at_the_slot_column(admin, slot, expected):
    checked = validated(admin, [row(A, slot)])

    [item] = checked["rows"]
    if expected is None:
        expected = hc.slot_error(services.projected_yard(), Slot.parse(slot))
    assert errors(item) == [("slot", "VALIDATION_ERROR", expected)]


# ---------------------------------------------------------------------------
# Lượt đang mở.
# ---------------------------------------------------------------------------


def test_container_already_in_that_slot_is_unchanged_without_a_new_event(
    admin,
    system_place,
):
    system_place(A, "F1-20-1-1")
    events_before = OperationEvent.objects.count()

    checked = validated(admin, [row(A, "F1-20-1-1")])

    assert statuses(checked["rows"]) == [(2, "VALID", "UNCHANGED")]
    body = committed(admin, checked["id"])
    assert body["commit"]["unchanged"] == 1
    assert OperationEvent.objects.count() == events_before


def test_container_in_another_slot_is_an_error_at_the_slot_column(admin, system_place):
    system_place(A, "F1-20-1-1")

    checked = validated(admin, [row(A, "F1-21-1-1")])

    [item] = checked["rows"]
    assert errors(item) == [
        (
            "slot",
            "VALIDATION_ERROR",
            "Container đang ở ô F1-20-1-1. Đổi vị trí dùng Sửa tồn bãi.",
        ),
    ]


def test_expected_visit_is_updated_placed_and_keeps_its_attributes(admin):
    container = create_container(A, seal_no="SEAL1", line="MSC")

    checked = validated(admin, [row(A, "F1-30-1-1", seal_no="OTHER", pod="SGSIN")])

    assert statuses(checked["rows"]) == [(2, "VALID", "UPDATE")]
    body = committed(admin, checked["id"])
    assert body["commit"]["update"] == 1
    container.refresh_from_db()
    assert container.stage == Stage.IN_YARD
    assert container.seal_no == "SEAL1"
    assert container.pod == "SGSIN"
    assert slot_of(A) == Slot.parse("F1-30-1-1")


def test_other_open_visit_is_a_visit_conflict_like_container_import(admin):
    create_container(A, stage="ON_TRUCK")
    create_container(B, direction="IMPORT")

    checked = validated(admin, [row(A, "F1-1-1-1"), row(B, "F1-1-2-1")])

    assert [item["errors"][0]["code"] for item in checked["rows"]] == [
        "VISIT_CONFLICT",
        "VISIT_CONFLICT",
    ]
    assert {item["errors"][0]["field"] for item in checked["rows"]} == {"number"}


# ---------------------------------------------------------------------------
# Lúc ghi.
# ---------------------------------------------------------------------------


def test_slot_taken_between_the_two_phases_skips_only_that_row(admin, system_place):
    checked = validated(admin, [row(A, "F2-24-1-1"), row(B, "F2-25-1-1")])
    system_place(C, "F2-24-1-1")

    body = committed(admin, checked["id"])

    assert body["phase"] == "COMMITTED"
    assert statuses(body["commit_rows"]) == [(2, "ERROR", None), (3, "VALID", "CREATE")]
    assert errors(body["commit_rows"][0]) == [
        ("slot", "HC-1", "Vi phạm HC-1: ô F2-24-1-1 đã có container."),
    ]
    assert slot_of(B) == Slot.parse("F2-25-1-1")
    assert not Container.objects.filter(number=A).exists()


def test_place_is_the_last_guard_and_keeps_every_hc_code(
    admin,
    system_place,
    monkeypatch,
):
    checked = validated(admin, [row(A, "F2-24-1-1"), row(B, "F2-25-1-1")])
    stale = services.projected_yard()
    system_place(C, "F2-24-1-1")
    # Kiểm lại vẫn thấy bãi cũ: chỉ `place` bắt được ô đã có container.
    monkeypatch.setattr(services, "projected_yard", lambda: stale)

    body = committed(admin, checked["id"])

    assert statuses(body["commit_rows"]) == [(2, "ERROR", None), (3, "VALID", "CREATE")]
    assert errors(body["commit_rows"][0]) == [
        ("slot", "HC-1", "Vi phạm HC-1: ô F2-24-1-1 đã có container."),
    ]
    # Savepoint của dòng rollback cả lượt vừa tạo.
    assert not Container.objects.filter(number=A).exists()
    assert occupancy(logged_events()) == occupied()


def test_stack_split_across_two_batches_places_both_tiers(admin, settings):
    settings.MIS_IMPORT_COMMIT_BATCH = 1
    checked = validated(admin, [row(A, "F2-34-1-2"), row(B, "F2-34-1-1")])

    body = committed(admin, checked["id"])

    assert body["commit"]["create"] == 2  # noqa: PLR2004
    assert ImportCommitBatch.objects.filter(import_task_id=checked["id"]).count() == 2  # noqa: PLR2004
    assert slot_of(B) == Slot.parse("F2-34-1-1")
    assert slot_of(A) == Slot.parse("F2-34-1-2")
    assert occupancy(logged_events()) == occupied()


def test_tier_one_refused_at_commit_leaves_tier_two_floating_hc2(admin, settings):
    settings.MIS_IMPORT_COMMIT_BATCH = 1
    checked = validated(admin, [row(A, "F2-35-1-2"), row(B, "F2-35-1-1")])
    # Giữa hai pha, số của dòng tier 1 có lượt mở khác hướng: lô 1 bỏ dòng đó
    # (VISIT_CONFLICT), ô tier 1 vẫn trống.
    create_container(B, direction="IMPORT")

    body = committed(admin, checked["id"])

    tier_two, tier_one = body["commit_rows"]
    assert tier_one["errors"][0]["code"] == "VISIT_CONFLICT"
    assert errors(tier_two) == [
        (
            "slot",
            "HC-2",
            "Vi phạm HC-2: ô dưới F2-35-1-1 đang trống, ô F2-35-1-2 sẽ lơ lửng.",
        ),
    ]
    assert body["commit"]["skipped"] == 2  # noqa: PLR2004
    assert not SlotClaim.objects.exists()
    assert not OperationEvent.objects.exists()


def rows_in(count: int, blocks: tuple[str, ...] = EXPORT_BLOCKS) -> list[list[Any]]:
    """`count` dòng hợp lệ ở tier 1 các block xuất (6 row x 38 bay mỗi block)."""
    slots = (
        f"{code}-{bay}-{position}-1"
        for code in blocks
        for bay in range(1, 39)
        for position in range(1, 7)
    )
    return [
        row(container_number(serial, "EZY"), slot)
        for serial, slot in zip(range(1, count + 1), slots, strict=False)
    ]


def test_unexpected_error_in_batch_two_then_retry_places_everything_once(
    admin,
    monkeypatch,
):
    checked = validated(admin, rows_in(250))
    handler = registry.handler_for(KIND)
    assert handler is not None
    calls = {"n": 0}

    def crash_on_201(actor, item, snap):
        calls["n"] += 1
        if calls["n"] == 201:  # noqa: PLR2004 (dòng đầu của lô 2)
            msg = "lỗi bất ngờ"
            raise RuntimeError(msg)
        return yard_imports.commit_row(actor, item, snap)

    monkeypatch.setitem(
        registry._HANDLERS,  # noqa: SLF001
        KIND,
        dataclasses.replace(handler, commit_row=crash_on_201),
    )

    first = committed(admin, checked["id"])

    assert first["phase"] == "FAILED"
    assert first["error"]["code"] == "IMPORT_ABORTED"
    assert first["error"]["message"].endswith(
        "Đã ghi 200 dòng, bấm Thử lại để ghi tiếp.",
    )
    assert first["error"]["message"].startswith("Import dừng ở dòng ")
    assert Container.objects.filter(stage="IN_YARD").count() == 200  # noqa: PLR2004
    [batch] = ImportCommitBatch.objects.filter(import_task_id=checked["id"])
    assert batch.committed_at is not None

    second = committed(admin, checked["id"])

    assert second["phase"] == "COMMITTED", second["error"]
    assert second["commit"]["create"] == 250  # noqa: PLR2004
    assert Container.objects.filter(stage="IN_YARD").count() == 250  # noqa: PLR2004
    # Không container nào đặt hai lần.
    assert OperationEvent.objects.count() == 250  # noqa: PLR2004
    assert occupancy(logged_events()) == occupied()


# ---------------------------------------------------------------------------
# Block bận: 409 BLOCKS_BUSY (story 4.2 phần B).
# ---------------------------------------------------------------------------


def test_io_commit_is_refused_when_a_block_of_the_file_has_a_reservation(admin):
    checked = validated(admin, [row(A, "F5-24-1-1"), row(B, "F2-25-1-1")])
    held = create_container(container_number(9), vgm_kg=20_000)
    create_claim(held, "F5-10-1-1", "RESERVED", seq=1, holder_order_id=77)

    response = commit(admin, checked["id"])

    assert response.status_code == HTTPStatus.CONFLICT
    body = response.json()
    assert body["code"] == "BLOCKS_BUSY"
    assert body["message"] == (
        "Block F5 đang có lệnh chưa xong, chưa import tồn bãi được. Chờ lệnh xong "
        "hoặc hủy lệnh rồi thử lại."
    )
    # Không xếp task ghi, không ghi gì.
    assert run_worker() == 0
    after = get_import(admin, checked["id"])
    assert after["phase"] == "VALIDATED"
    assert after["can_commit"] is True
    assert not Container.objects.filter(number__in=[A, B]).exists()


def test_leaving_container_makes_its_block_busy_and_codes_follow_the_map(
    admin,
    system_place,
):
    checked = validated(admin, [row(A, "F5-24-1-1"), row(B, "F2-25-1-1")])
    leaving = system_place(C, "F2-10-1-1")
    SlotClaim.objects.filter(container=leaving).update(leaving_order_id=55)
    held = create_container(container_number(9), vgm_kg=20_000)
    create_claim(held, "F5-10-1-1", "RESERVED", seq=1, holder_order_id=77)

    response = commit(admin, checked["id"])

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["message"].startswith("Block F2, F5 đang có lệnh chưa xong")


def test_block_busy_when_the_batch_locks_fails_the_commit_and_writes_nothing(admin):
    checked = validated(admin, [row(A, "F5-24-1-1"), row(B, "F2-25-1-1")])
    response = commit(admin, checked["id"])
    assert response.status_code == HTTPStatus.ACCEPTED, response.json()
    # Lệnh giữ ô ở F5 sau lúc bấm ghi, trước khi worker chạy lô.
    held = create_container(container_number(9), vgm_kg=20_000)
    create_claim(held, "F5-10-1-1", "RESERVED", seq=1, holder_order_id=77)

    assert run_worker() == 1

    body = get_import(admin, checked["id"])
    assert body["phase"] == "FAILED"
    assert body["error"]["code"] == "BLOCKS_BUSY"
    assert "F5" in body["error"]["message"]
    assert not Container.objects.filter(number__in=[A, B]).exists()
    assert not ImportCommitBatch.objects.exists()


def test_one_thousand_rows_are_written_within_thirty_seconds(admin):
    checked = validated(admin, rows_in(1000))
    assert checked["validation"]["valid"] == 1000  # noqa: PLR2004

    started = time.monotonic()
    body = committed(admin, checked["id"])
    elapsed = time.monotonic() - started

    assert body["phase"] == "COMMITTED", body["error"]
    assert body["commit"]["create"] == 1000  # noqa: PLR2004
    assert elapsed <= 30, f"ghi 1.000 dòng mất {elapsed:.1f} giây"  # noqa: PLR2004
    assert occupancy(logged_events()) == occupied()
    assert hc.existing_violations(services.projected_yard(), max_vgm_kg=MAX_VGM) == {}
