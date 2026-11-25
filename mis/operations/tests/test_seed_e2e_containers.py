"""Lệnh dev `seed_e2e_containers` (story 2.9 phần B): container e2e cố định, qua
`ensure_visit` + `place`/`move`/`remove`; chạy lại không tạo thêm; chỉ khi
DEBUG=True."""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from mis.audit.models import OperationEvent
from mis.catalog.models import Block
from mis.containers import services as containers_services
from mis.containers.models import Container
from mis.containers.rules.iso6346 import check_number
from mis.containers.rules.visit import Stage
from mis.containers.tests.factories import create_container
from mis.operations.management.commands import seed_e2e_containers as command
from mis.yard.models import SlotClaim

pytestmark = pytest.mark.django_db


def _run() -> str:
    out = StringIO()
    call_command("seed_e2e_containers", stdout=out)
    return out.getvalue()


def _events(number: str) -> list[tuple[str, str, str]]:
    return list(
        OperationEvent.objects.filter(container_number=number)
        .order_by("id")
        .values_list("kind", "cause", "exit_via"),
    )


@pytest.fixture(autouse=True)
def _debug(settings):
    settings.DEBUG = True


def test_numbers_are_valid_iso6346():
    assert check_number(command.NUMBER_A) is None
    assert check_number(command.NUMBER_B) is None


def test_writes_the_e2e_containers(blocks):
    output = _run()

    visits_a = containers_services.visits_of_number(command.NUMBER_A)
    # Mới nhất trước: lượt đang ở bãi, rồi lượt cũ đã rời lên tàu.
    assert [visit.stage for visit in visits_a] == [Stage.IN_YARD, Stage.DEPARTED]
    current, old = visits_a
    assert old.exit_via == "VESSEL"
    assert current.held is False
    assert current.load_eligible is True
    events_a = _events(command.NUMBER_A)
    assert events_a == [
        ("PLACE", "SEED", ""),
        ("MOVE", "SEED", ""),
        ("REMOVE", "SEED", "VESSEL"),
        ("PLACE", "SEED", ""),
    ]

    (held,) = containers_services.visits_of_number(command.NUMBER_B)
    assert held.stage == Stage.IN_YARD
    assert held.held is True
    assert [reason.code for reason in held.held_reasons] == ["NOT_CLEARED"]
    assert _events(command.NUMBER_B) == [("PLACE", "SEED", "")]

    # Hai container cùng một bay, ở block hàng xuất được chọn (không phải block D9 sửa).
    claims = list(
        SlotClaim.objects.filter(container_id__in=[current.id, held.id]).values_list(
            "block__code",
            "bay",
            "row",
            "tier",
        ),
    )
    assert len(claims) == 2  # noqa: PLR2004
    assert {(code, bay) for code, bay, _, _ in claims} == {
        (claims[0][0], claims[0][1]),
    }
    assert claims[0][0] in command.PREFERRED_BLOCKS
    assert {tier for *_, tier in claims} == {1}
    assert "Đã ghi container e2e" in output


def test_running_twice_writes_nothing_more(blocks):
    _run()
    containers = Container.objects.count()
    events = OperationEvent.objects.count()

    output = _run()

    assert Container.objects.count() == containers
    assert OperationEvent.objects.count() == events
    assert "đã có đủ" in output


def test_places_a_missing_open_visit_only(blocks):
    """Số A đã có lượt đã rời nhưng chưa có lượt mở (vd. lượt mở đã rời sau đó): chỉ tạo
    lượt mới, không tạo lại lượt cũ."""
    _run()
    current = containers_services.visits_of_number(command.NUMBER_A)[0]
    SlotClaim.objects.filter(container_id=current.id).delete()
    Container.objects.filter(pk=current.id).update(stage="DEPARTED", exit_via="GATE")

    _run()

    stages = [
        visit.stage for visit in containers_services.visits_of_number(command.NUMBER_A)
    ]
    assert stages == [Stage.IN_YARD, Stage.DEPARTED, Stage.DEPARTED]


def test_places_an_open_expected_visit_instead_of_creating_one(blocks):
    """Số B đã có lượt mở còn EXPECTED: đặt chính lượt đó vào bãi, không tạo lượt."""
    expected = create_container(command.NUMBER_B, vgm_kg=command.VGM_KG)

    _run()

    (visit,) = containers_services.visits_of_number(command.NUMBER_B)
    assert visit.id == expected.pk
    assert visit.stage == Stage.IN_YARD
    assert visit.held is True
    assert _events(command.NUMBER_B) == [("PLACE", "SEED", "")]


def test_open_visit_at_another_stage_is_an_error_and_writes_nothing(blocks):
    """Số B có lượt mở ở giai đoạn khác (Trên xe): báo lỗi, không ghi gì (cả số A)."""
    create_container(command.NUMBER_B, stage="ON_TRUCK", vgm_kg=command.VGM_KG)

    with pytest.raises(CommandError, match="Trên xe"):
        _run()

    assert Container.objects.count() == 1
    assert not OperationEvent.objects.exists()
    assert containers_services.visits_of_number(command.NUMBER_A) == []


def test_loads_default_blocks_when_the_yard_has_none(db):
    output = _run()

    assert Block.objects.count() == 24  # noqa: PLR2004
    assert "nạp 24 block mặc định" in output
    assert len(containers_services.visits_of_number(command.NUMBER_B)) == 1


def test_no_suitable_block_is_a_clear_error_and_writes_nothing(blocks):
    Block.objects.filter(code__in=command.PREFERRED_BLOCKS).update(direction="IMPORT")

    with pytest.raises(CommandError, match="Không tìm được ô trống"):
        _run()

    assert not Container.objects.exists()
    assert not OperationEvent.objects.exists()


def test_refuses_when_debug_is_off(settings, blocks):
    settings.DEBUG = False

    with pytest.raises(CommandError, match="DEBUG=True"):
        _run()

    assert not Container.objects.exists()
