"""Phần bãi mẫu `operations.seed.DEMO_YARD` của `seed_demo` (story 2.6), trên CSDL.

Quy mô nhỏ (`MIS_SEED_YARD_SCALE` = 0,05): khoảng 165 container trong bãi (mỗi block
dồn có ít nhất một bay 80-95%) và 135 lượt lịch sử, đi qua đúng các nhánh của quy mô
demo. Phần được chạy qua `common.services.seed_demo` (một `@entrypoint`, tác nhân
SYSTEM); vài ca chạy cả lệnh `manage.py seed_demo` với phần tài khoản.
"""

from __future__ import annotations

from collections import Counter
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from mis.audit.models import SOURCE_SLOT
from mis.audit.models import TARGET_SLOT
from mis.audit.models import AuditEntry
from mis.audit.models import OperationEvent
from mis.audit.rules.events import EventKind
from mis.catalog import services as catalog_services
from mis.catalog.models import Block
from mis.catalog.models import Equipment
from mis.catalog.models import VesselVisit
from mis.catalog.tests.factories import create_vessel_visit
from mis.common import services as common_services
from mis.common.actors import SYSTEM
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.rules.slot import Slot
from mis.containers import services as containers_services
from mis.containers.models import Container
from mis.containers.tests.factories import create_container
from mis.identity import services as identity_services
from mis.operations import seed
from mis.operations.rules import seed_plan
from mis.yard import services as yard_services
from mis.yard.models import CLAIM_SLOT
from mis.yard.models import SlotClaim
from mis.yard.rules import hc
from mis.yard.rules.replay import PositionEvent
from mis.yard.rules.replay import occupancy

pytestmark = pytest.mark.django_db

SCALE = 0.05
MAX_VGM_KG = 30_480
OPTIONS = common_services.SeedOptions(demo_password="Demo-mat-khau-test-1")  # noqa: S106


@pytest.fixture(autouse=True)
def _settings(settings):
    settings.MIS_SEED_YARD_SCALE = SCALE
    settings.MIS_MAX_VGM_KG = MAX_VGM_KG


def run_seed() -> list[common_services.SeedResult]:
    return common_services.seed_demo(SYSTEM, (seed.DEMO_YARD,), OPTIONS)


def expected_plan() -> seed_plan.SeedPlan:
    """Kế hoạch lệnh đã ghi: cùng seed, cùng quy mô (thời điểm chỉ dời lịch chuyến,
    không đổi lượt và bước)."""
    return seed_plan.build_plan(
        seed.RNG_SEED,
        timezone.now(),
        SCALE,
        max_vgm_kg=MAX_VGM_KG,
    )


def nothing_written() -> bool:
    return not any(
        model.objects.exists()
        for model in (
            Block,
            Equipment,
            VesselVisit,
            Container,
            SlotClaim,
            OperationEvent,
            AuditEntry,
        )
    )


def db_projection() -> hc.Projection:
    """Bãi dự kiến dựng từ CSDL: bố cục mọi block và mọi claim."""
    blocks = catalog_services.block_snapshots(
        Block.objects.values_list("pk", flat=True),
    )
    codes = {block_id: block.code for block_id, block in blocks.items()}
    rows = list(SlotClaim.objects.all())
    facts = containers_services.hc_facts_for(row.container_id for row in rows)
    return hc.project(
        {block.code: block.layout for block in blocks.values()},
        [
            hc.Claim(
                slot=CLAIM_SLOT.to_slot(row, codes[row.block_id]),
                container=facts[row.container_id],
                kind=hc.ClaimKind(row.kind),
                seq=row.seq,
                holder_order_id=row.holder_order_id,
                leaving_order_id=row.leaving_order_id,
            )
            for row in rows
        ],
    )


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


# ---------------------------------------------------------------------------
# Seed trên CSDL.
# ---------------------------------------------------------------------------


def test_seed_writes_the_plan_through_the_core_functions():
    [result] = run_seed()
    plan = expected_plan()
    replayed = seed_plan.replay(plan, max_vgm_kg=MAX_VGM_KG)
    planned = {
        slot: plan.visits[claim.container.container_id].number
        for slot, claim in replayed.projection.claims.items()
    }

    claims = {
        CLAIM_SLOT.to_slot(row, row.block.code): row.container.number
        for row in SlotClaim.objects.select_related("block", "container")
    }
    assert claims == planned
    assert set(SlotClaim.objects.values_list("kind", flat=True)) == {"OCCUPIED"}
    assert Container.objects.filter(stage="IN_YARD").count() == len(planned)
    assert result.label == "Bãi mẫu"
    assert f"{len(planned)} container trong bãi" in result.created
    per_bay = Counter((slot.block_code, slot.bay) for slot in claims)
    assert any(20 <= count <= 22 for count in per_bay.values())  # noqa: PLR2004
    assert Container.objects.filter(
        stage="IN_YARD",
        direction="EMPTY",
        kind="RF",
    ).exists()


def test_the_yard_after_seeding_has_no_violation_and_replays_from_events():
    run_seed()

    assert hc.existing_violations(db_projection(), max_vgm_kg=MAX_VGM_KG) == {}
    occupied = {
        row.container_id: CLAIM_SLOT.to_slot(row, row.block.code)
        for row in SlotClaim.objects.select_related("block")
    }
    assert occupancy(logged_events()) == occupied


def test_counts_of_blocks_equipment_and_voyages():
    [result] = run_seed()

    assert Block.objects.count() == 24  # noqa: PLR2004
    assert Equipment.objects.filter(type="STS").count() == 7  # noqa: PLR2004
    assert Equipment.objects.filter(type="RTG").count() == 20  # noqa: PLR2004
    assert list(
        Equipment.objects.filter(status="MAINTENANCE").values_list("code", flat=True),
    ) == ["RTG-20"]
    rtg_of = dict(Block.objects.values_list("code", "rtg__code"))
    assert rtg_of["F1"] == rtg_of["F2"] == "RTG-01"
    assert rtg_of["H11"] == rtg_of["H12"] == "RTG-12"
    assert None not in rtg_of.values()
    assert VesselVisit.objects.count() == 6  # noqa: PLR2004
    lines = set(VesselVisit.objects.values_list("line", flat=True))
    assert lines <= set(seed_plan.OWNERS)
    assert result.created[:4] == (
        "24 block",
        "7 STS (QC15 đến QC21)",
        "20 RTG (12 chiếc phụ trách block, RTG-20 đang bảo trì)",
        "6 chuyến tàu giả lập",
    )


def test_history_and_events_match_the_plan():
    [result] = run_seed()
    plan = expected_plan()
    kinds = Counter(type(step) for step in plan.steps)
    events = (
        kinds[seed_plan.PlaceVisit]
        + kinds[seed_plan.MoveVisit]
        + kinds[seed_plan.RemoveVisit]
    )

    assert OperationEvent.objects.count() == events
    assert set(OperationEvent.objects.values_list("cause", "actor_kind")) == {
        ("SEED", "SYSTEM"),
    }
    departed = Container.objects.filter(stage="DEPARTED")
    assert departed.count() == kinds[seed_plan.RemoveVisit]
    exits = set(departed.values_list("direction", "exit_via"))
    assert exits == {
        ("EXPORT", "VESSEL"),
        ("IMPORT", "GATE"),
        ("EMPTY", "GATE"),
    }
    assert not Container.objects.exclude(stage__in=["IN_YARD", "DEPARTED"]).exists()
    numbers = Counter(Container.objects.values_list("number", flat=True))
    assert any(count > 1 for count in numbers.values())
    assert f"{events} sự kiện vị trí" in result.created
    assert f"{departed.count()} lượt đã rời cảng" in result.created
    reused = sum(1 for count in numbers.values() if count > 1)
    assert result.created[-1] == f"{reused} số container có từ hai lượt trở lên"


def test_customs_flags_follow_the_plan():
    run_seed()

    in_yard = Container.objects.filter(stage="IN_YARD")
    held = in_yard.filter(customs_status="NOT_CLEARED").count()
    assert held >= 1
    assert in_yard.filter(customs_status="CLEARED").exists()
    assert not Container.objects.filter(
        stage="DEPARTED",
        customs_status="NOT_CLEARED",
    ).exists()


def test_exports_in_the_yard_have_an_open_voyage_pod_and_seal():
    run_seed()

    exports = Container.objects.filter(stage="IN_YARD", direction="EXPORT")
    assert exports.exists()
    for container in exports.select_related("vessel_visit"):
        assert container.vessel_visit is not None
        assert container.pod
        assert container.seal_no
        assert container.vessel_visit.etd > timezone.now()
        assert container.line == container.number[:3]


# ---------------------------------------------------------------------------
# Đã có dữ liệu.
# ---------------------------------------------------------------------------


def test_second_run_is_refused_and_writes_nothing():
    run_seed()
    before = {
        model: model.objects.count()
        for model in (Block, Equipment, VesselVisit, Container, OperationEvent)
    }

    with pytest.raises(common_services.DatabaseNotEmptyError) as caught:
        run_seed()

    plan = expected_plan()
    assert caught.value.existing == (
        "24 block",
        "27 thiết bị",
        "6 chuyến tàu",
        f"{len(plan.visits)} lượt container",
    )
    assert {model: model.objects.count() for model in before} == before


@pytest.mark.parametrize(
    ("make", "message"),
    [
        (create_vessel_visit, "1 chuyến tàu"),
        (create_container, "1 lượt container"),
    ],
    ids=["chuyen", "container"],
)
def test_any_yard_data_refuses_the_seed(make, message):
    make()

    with pytest.raises(common_services.DatabaseNotEmptyError) as caught:
        run_seed()

    assert caught.value.existing == (message,)
    assert not Block.objects.exists()
    assert not Equipment.objects.exists()


def test_blocks_alone_count_as_existing_data():
    common_services.seed_demo(
        SYSTEM,
        (
            common_services.SeedPart(
                label="Chỉ block",
                existing_data=list,
                write=lambda actor, options: [
                    str(yard_services.load_default_blocks_core(actor).count),
                ],
            ),
        ),
        OPTIONS,
    )

    assert seed.existing_yard_data() == ["24 block"]


# ---------------------------------------------------------------------------
# Lỗi giữa chừng.
# ---------------------------------------------------------------------------


def test_failure_in_a_history_step_rolls_everything_back(monkeypatch):
    real = yard_services.remove
    calls = []

    def fail_on_third(*args, **kwargs):
        calls.append(1)
        if len(calls) == 3:  # noqa: PLR2004
            msg = "Lỗi giả lập khi nhấc container"
            raise RuntimeError(msg)
        return real(*args, **kwargs)

    monkeypatch.setattr(yard_services, "remove", fail_on_third)

    with pytest.raises(RuntimeError, match="Lỗi giả lập khi nhấc container"):
        run_seed()

    assert len(calls) == 3  # noqa: PLR2004
    assert nothing_written()


def test_failure_of_the_hc_kernel_rolls_everything_back(monkeypatch):
    """Nhân HC từ chối lần đặt cuối (vd. bố cục khác kế hoạch): 409 HC_VIOLATION, không
    còn gì."""
    plan = expected_plan()
    places = sum(isinstance(step, seed_plan.PlaceVisit) for step in plan.steps)
    taken = seed_plan.replay(plan).projection.claims
    # Ô tier 4 mà tier 3 bên dưới trống trong bãi cuối: đặt vào đó là HC-2.
    floating = next(
        Slot("F1", bay, 1, 4)
        for bay in range(1, 76)
        if Slot("F1", bay, 1, 3) not in taken and Slot("F1", bay, 1, 4) not in taken
    )
    real = yard_services.place
    calls = []

    def reject_last(*args, **kwargs):
        calls.append(1)
        if len(calls) == places:
            kwargs["slot"] = floating
        return real(*args, **kwargs)

    monkeypatch.setattr(yard_services, "place", reject_last)

    with pytest.raises(DomainError) as caught:
        run_seed()

    assert caught.value.code == ErrorCode.HC_VIOLATION
    assert len(calls) == places
    assert nothing_written()


# ---------------------------------------------------------------------------
# Lệnh `manage.py seed_demo`.
# ---------------------------------------------------------------------------


def test_command_prints_the_yard_counts(settings, monkeypatch):
    settings.DEBUG = True
    monkeypatch.setenv("MIS_DEMO_PASSWORD", OPTIONS.demo_password)
    identity_services.ensure_root_admin(
        SYSTEM,
        username="quantri",
        password="Mat-khau-goc-1",  # noqa: S106
    )
    out = StringIO()

    call_command("seed_demo", stdout=out)

    output = out.getvalue()
    in_yard = Container.objects.filter(stage="IN_YARD").count()
    assert "Đã tạo Tài khoản demo:" in output
    assert "Đã tạo Bãi mẫu: 24 block, 7 STS (QC15 đến QC21), 20 RTG" in output
    assert f"{in_yard} container trong bãi" in output

    with pytest.raises(CommandError, match="24 block; 27 thiết bị; 6 chuyến tàu"):
        call_command("seed_demo", stdout=StringIO())


def _with_root(settings, monkeypatch) -> None:
    settings.DEBUG = True
    monkeypatch.setenv("MIS_DEMO_PASSWORD", OPTIONS.demo_password)
    identity_services.ensure_root_admin(
        SYSTEM,
        username="quantri",
        password="Mat-khau-goc-1",  # noqa: S106
    )


def test_a_plan_error_is_printed_without_traceback(settings, monkeypatch):
    """`build_plan` báo kế hoạch vi phạm HC (ValueError): lệnh in câu lỗi kèm "Không
    ghi gì.", không ghi gì (cả phần tài khoản)."""
    _with_root(settings, monkeypatch)
    message = "Kế hoạch dữ liệu mẫu vi phạm HC ở bước 3: Vi phạm HC-2: giả lập."

    def failing(*args, **kwargs):
        raise ValueError(message)

    monkeypatch.setattr(seed_plan, "build_plan", failing)

    with pytest.raises(CommandError) as caught:
        call_command("seed_demo", stdout=StringIO())

    assert str(caught.value) == f"{message} Không ghi gì."
    assert not Block.objects.exists()
    assert not Container.objects.exists()


def test_a_duplicate_open_visit_is_a_seed_error(monkeypatch):
    """`ensure_visit` trả lượt đang mở thay vì tạo lượt (kế hoạch trùng số): SeedError,
    rollback toàn bộ."""
    real = containers_services.ensure_visit
    calls = []

    def reuse_second(**kwargs):
        result = real(**kwargs)
        calls.append(1)
        if len(calls) == 2:  # noqa: PLR2004
            return result._replace(created=False)
        return result

    monkeypatch.setattr(containers_services, "ensure_visit", reuse_second)

    with pytest.raises(common_services.SeedError, match="trùng một lượt đang mở"):
        run_seed()

    assert nothing_written()
