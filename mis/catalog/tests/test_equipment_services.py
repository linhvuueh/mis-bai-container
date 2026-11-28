"""Hàm của `catalog.services` cho thiết bị (story 2.2), gọi thẳng, không qua API.

- `list_equipment` đọc Equipment trước, chủ block sau (version cũ kèm tập block mới thì
  lần gán sau nhận 409; ngược lại thì ghi đè im lặng).
- Chốt chặn của `write_rtg_assignment_core`: block chỉ gán được cho RTG đã khóa và có
  trong `changes`.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.db import connection
from django.db import transaction
from django.test.utils import CaptureQueriesContext

from mis.audit.models import AuditEntry
from mis.catalog import services
from mis.catalog.models import Block
from mis.catalog.models import Equipment
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.actors import SYSTEM

pytestmark = pytest.mark.django_db

GUARD = "Block chỉ gán được cho RTG đã khóa"


def test_list_equipment_reads_equipment_before_block_owners():
    create_default_blocks()
    create_equipment("RTG-07", blocks=("F5",))

    with CaptureQueriesContext(connection) as queries:
        services.list_equipment()

    sql = [query["sql"] for query in queries.captured_queries]
    equipment = next(
        i for i, text in enumerate(sql) if 'FROM "catalog_equipment"' in text
    )
    blocks = next(i for i, text in enumerate(sql) if 'FROM "catalog_block"' in text)
    assert equipment < blocks


def state() -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    return (
        [dict(row) for row in Equipment.objects.order_by("pk").values()],
        [dict(row) for row in Block.objects.order_by("pk").values()],
        AuditEntry.objects.count(),
    )


@pytest.fixture
def yard() -> dict[str, int]:
    """24 block, một STS và hai RTG; trả id theo mã."""
    blocks = {block.code: block.pk for block in create_default_blocks()}
    equipment = {
        code: create_equipment(code, kind).pk
        for code, kind in (("QC15", "STS"), ("RTG-07", "RTG"), ("RTG-08", "RTG"))
    }
    return blocks | equipment


def test_assignment_guard_refuses_an_sts_in_changes(yard):
    before = state()

    with transaction.atomic():
        locked = services.lock_equipment_rows([yard["QC15"]])
        block = services.lock_block_rtg_rows([yard["F5"]])[yard["F5"]]
        # Bắt lỗi trong atomic: nếu hàm ghi trước khi ném, rollback không che được.
        with pytest.raises(ValueError, match=GUARD):
            services.write_rtg_assignment_core(
                SYSTEM,
                [services.BlockRtgMove(block=block, rtg_id=yard["QC15"])],
                [
                    services.RtgBlocksChange(
                        rtg=locked[yard["QC15"]],
                        before=(),
                        after=("F5",),
                    ),
                ],
            )

    assert state() == before


def test_assignment_guard_refuses_a_new_rtg_missing_from_changes(yard):
    before = state()

    with transaction.atomic():
        locked = services.lock_equipment_rows([yard["RTG-07"], yard["RTG-08"]])
        block = services.lock_block_rtg_rows([yard["F5"]])[yard["F5"]]
        with pytest.raises(ValueError, match=GUARD):
            services.write_rtg_assignment_core(
                SYSTEM,
                # F5 sang RTG-08, nhưng `changes` chỉ có RTG-07.
                [services.BlockRtgMove(block=block, rtg_id=yard["RTG-08"])],
                [
                    services.RtgBlocksChange(
                        rtg=locked[yard["RTG-07"]],
                        before=(),
                        after=("F5",),
                    ),
                ],
            )

    assert state() == before


# ---------------------------------------------------------------------------
# RTG phụ trách kèm trạng thái, Equipment `FOR SHARE` (story 4.2 phần B).
# ---------------------------------------------------------------------------


def test_share_block_rtgs_reads_rtg_and_status_for_share():
    create_default_blocks()
    rtg07 = create_equipment("RTG-07", blocks=("F5",))
    rtg08 = create_equipment("RTG-08", status="MAINTENANCE", blocks=("F6",))
    ids = dict(Block.objects.values_list("code", "pk"))

    with CaptureQueriesContext(connection) as queries, transaction.atomic():
        found = services.share_block_rtgs([ids["F5"], ids["F6"], ids["F7"]])

    assert found == {
        ids["F5"]: (rtg07.pk, services.equipment_rules.EquipmentStatus.ACTIVE),
        ids["F6"]: (rtg08.pk, services.equipment_rules.EquipmentStatus.MAINTENANCE),
        ids["F7"]: (None, None),
    }
    shared = [
        query["sql"]
        for query in queries.captured_queries
        if "FOR SHARE" in query["sql"]
    ]
    assert len(shared) == 1
    assert '"catalog_equipment"' in shared[0]
    assert "ORDER BY id" in shared[0]


def test_share_block_rtgs_without_rtgs_takes_no_lock():
    create_default_blocks()
    ids = dict(Block.objects.values_list("code", "pk"))

    with CaptureQueriesContext(connection) as queries, transaction.atomic():
        found = services.share_block_rtgs([ids["F5"]])

    assert found == {ids["F5"]: (None, None)}
    assert not [q for q in queries.captured_queries if "FOR SHARE" in q["sql"]]


def test_share_block_rtgs_retries_when_the_block_changes_rtg(monkeypatch):
    create_default_blocks()
    rtg07 = create_equipment("RTG-07")
    rtg08 = create_equipment("RTG-08", blocks=("F5",))
    block = Block.objects.get(code="F5").pk
    # Đọc trước khóa thấy RTG-07; đọc lại trong khóa thấy RTG-08 (vừa gán lại).
    reads = iter([{block: rtg07.pk}, *[{block: rtg08.pk}] * 3])
    monkeypatch.setattr(services, "_rtg_of_blocks", lambda ids: next(reads))

    with transaction.atomic():
        found = services.share_block_rtgs([block])

    assert found == {block: (rtg08.pk, services.equipment_rules.EquipmentStatus.ACTIVE)}

    moving = iter(range(1, 1000))
    monkeypatch.setattr(services, "_rtg_of_blocks", lambda ids: {block: next(moving)})
    with pytest.raises(services.DomainError) as caught, transaction.atomic():
        services.share_block_rtgs([block])
    assert caught.value.code == services.ErrorCode.CONFLICT_RETRY
