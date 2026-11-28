"""Lệnh dev `reset_e2e_equipment`: xóa thiết bị e2e (mã `E2E-…`), chỉ khi DEBUG=True."""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from mis.catalog.models import Block
from mis.catalog.models import Equipment
from mis.catalog.tests.factories import create_equipment
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.operations.models import WorkOrder
from mis.operations.tests.helpers import block_rtg_state

pytestmark = pytest.mark.django_db


def _run() -> str:
    out = StringIO()
    call_command("reset_e2e_equipment", stdout=out)
    return out.getvalue()


def _codes() -> set[str]:
    return set(Equipment.objects.values_list("code", flat=True))


def test_deletes_e2e_equipment_and_unassigns_their_blocks(settings, blocks):
    settings.DEBUG = True
    create_equipment("E2E-RTG-A1", blocks=("F5", "F6"))
    create_equipment("E2E-STS-B2", "STS", status="MAINTENANCE")
    create_equipment("RTG-07", blocks=("H1",))
    before = block_rtg_state()

    output = _run()

    assert _codes() == {"RTG-07"}
    after = block_rtg_state()
    # Block của thiết bị e2e: không còn RTG, `rtg_version` tăng 1.
    for code in ("F5", "F6"):
        assert after[code] == (None, before[code][1] + 1)
    # Block khác giữ nguyên, kể cả block của thiết bị không phải e2e.
    assert after["H1"] == ("RTG-07", before["H1"][1])
    untouched = set(after) - {"F5", "F6"}
    assert {code: after[code] for code in untouched} == {
        code: before[code] for code in untouched
    }
    assert "Đã xóa 2 thiết bị e2e (E2E-RTG-A1, E2E-STS-B2), bỏ gán 2 block." in output


def test_orders_given_to_e2e_equipment_lose_their_rtg(settings, blocks):
    """`WorkOrder.rtg` là PROTECT (story 4.3): lệnh giao cho thiết bị e2e còn lại, không
    RTG, bỏ gán tay; lệnh của thiết bị khác giữ nguyên."""
    settings.DEBUG = True
    e2e = create_equipment("E2E-RTG-A1", blocks=("F5",))
    kept = create_equipment("RTG-07", blocks=("F6",))
    on_e2e = _order(1, e2e)
    on_kept = _order(2, kept)

    output = _run()

    assert _codes() == {"RTG-07"}
    on_e2e.refresh_from_db()
    on_kept.refresh_from_db()
    assert (on_e2e.rtg_id, on_e2e.rtg_pinned) == (None, False)
    assert (on_kept.rtg_id, on_kept.rtg_pinned) == (kept.pk, True)
    assert (
        "Đã xóa 1 thiết bị e2e (E2E-RTG-A1), bỏ gán 1 block, gỡ RTG khỏi 1 lệnh tác "
        "nghiệp." in output
    )


def _order(serial: int, rtg: Equipment) -> WorkOrder:
    """Một lệnh RELEASED (không ô đích, không claim, RTG gán tay) ghi thẳng bằng ORM."""
    return WorkOrder.objects.create(
        code=f"L-{serial:04d}",
        kind="TRANSFER",
        container=create_container(container_number(serial)),
        status="RELEASED",
        origin="DISPATCHER",
        rtg=rtg,
        rtg_pinned=True,
    )


def test_only_the_e2e_prefix_matches(settings, blocks):
    """Mã chứa `E2E` mà không bắt đầu bằng `E2E-` không bị xóa."""
    settings.DEBUG = True
    create_equipment("E2E-1")
    create_equipment("XE2E-1")
    create_equipment("E2E1")
    create_equipment("RTG-E2E-1")

    _run()

    assert _codes() == {"XE2E-1", "E2E1", "RTG-E2E-1"}


def test_nothing_to_delete(settings, blocks):
    settings.DEBUG = True
    create_equipment("RTG-07", blocks=("F1",))
    before = block_rtg_state()

    output = _run()

    assert _codes() == {"RTG-07"}
    assert block_rtg_state() == before
    assert "Không có thiết bị E2E-… nào để xóa." in output


def test_refuses_when_debug_is_off(settings, blocks):
    settings.DEBUG = False
    create_equipment("E2E-RTG-A1", blocks=("F5",))

    with pytest.raises(CommandError, match="DEBUG=True"):
        _run()

    assert _codes() == {"E2E-RTG-A1"}
    assert Block.objects.get(code="F5").rtg is not None
