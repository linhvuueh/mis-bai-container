"""`common.slots.SlotFields` (story 2.5): ba cột ô có tiền tố, ràng buộc, đổi qua lại
với `common.rules.slot.Slot`.

Kiểm trên model thật dùng helper (`yard.SlotClaim` không tiền tố, `audit.OperationEvent`
tiền tố `src_`/`dst_`, ô có thể trống); ràng buộc CSDL của từng model ở test của model
đó.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.db.models import CheckConstraint
from django.db.models import Model
from django.db.models import SmallIntegerField
from django.test.utils import isolate_apps

from mis.audit.models import SOURCE_SLOT
from mis.audit.models import OperationEvent
from mis.common.rules.slot import MAX_NUMBER
from mis.common.rules.slot import MIN_NUMBER
from mis.common.rules.slot import Slot
from mis.common.slots import SlotFields
from mis.yard.models import CLAIM_SLOT
from mis.yard.models import SlotClaim

SLOT = Slot.parse("F5-31-2-3")


def test_columns_are_smallint_with_the_prefix():
    for model, helper, columns in (
        (SlotClaim, CLAIM_SLOT, ("bay", "row", "tier")),
        (OperationEvent, SOURCE_SLOT, ("src_bay", "src_row", "src_tier")),
    ):
        assert helper.columns == columns
        for column in columns:
            field = model._meta.get_field(column)  # noqa: SLF001
            assert type(field) is SmallIntegerField
            assert field.null is helper.null


def test_the_model_attribute_is_the_helper():
    assert SlotClaim.slot is CLAIM_SLOT
    assert OperationEvent.source is SOURCE_SLOT


def test_values_and_to_slot_round_trip():
    assert CLAIM_SLOT.values(SLOT) == {"bay": 31, "row": 2, "tier": 3}
    assert SOURCE_SLOT.values(SLOT) == {"src_bay": 31, "src_row": 2, "src_tier": 3}
    row = SimpleNamespace(src_bay=31, src_row=2, src_tier=3)
    assert SOURCE_SLOT.to_slot(row, "F5") == SLOT
    assert SOURCE_SLOT.to_slot({"src_bay": 31, "src_row": 2, "src_tier": 3}, "F5") == (
        SLOT
    )


def test_an_empty_slot_is_none_only_when_nullable():
    assert SOURCE_SLOT.values(None) == {
        "src_bay": None,
        "src_row": None,
        "src_tier": None,
    }
    empty = SimpleNamespace(src_bay=None, src_row=None, src_tier=None)
    assert SOURCE_SLOT.to_slot(empty, "") is None
    with pytest.raises(ValueError, match="không được trống"):
        CLAIM_SLOT.values(None)


@pytest.mark.parametrize(
    ("numbers", "block_code"),
    [((31, None, 3), "F5"), ((31, 2, 3), ""), ((None, None, None), "F5")],
)
def test_a_partial_slot_is_a_value_error(numbers, block_code):
    bay, row, tier = numbers
    with pytest.raises(ValueError, match="thiếu phần"):
        SOURCE_SLOT.to_slot(
            SimpleNamespace(src_bay=bay, src_row=row, src_tier=tier),
            block_code,
        )


def test_lookup_and_presence_conditions():
    assert CLAIM_SLOT.lookup(SLOT) == {"bay": 31, "row": 2, "tier": 3}
    assert dict(SOURCE_SLOT.present().children) == {
        "src_bay__isnull": False,
        "src_row__isnull": False,
        "src_tier__isnull": False,
    }
    assert dict(SOURCE_SLOT.absent().children) == {
        "src_bay__isnull": True,
        "src_row__isnull": True,
        "src_tier__isnull": True,
    }


def test_constraints_bound_every_column_from_1_to_99():
    (required,) = CLAIM_SLOT.constraints("x")
    assert required.name == "x_slot_range"
    lookups = dict(required.condition.children)
    for column in ("bay", "row", "tier"):
        assert lookups[f"{column}__gte"] == MIN_NUMBER
        assert lookups[f"{column}__lte"] == MAX_NUMBER

    nullable = SOURCE_SLOT.constraints("x")
    assert [constraint.name for constraint in nullable] == [
        "x_src_slot_range",
        "x_src_slot_all_or_none",
    ]
    assert all(isinstance(constraint, CheckConstraint) for constraint in nullable)


@isolate_apps("mis.common")
def test_helper_adds_columns_in_the_declared_place():
    helper = SlotFields("dst_", null=True, label="đích")

    class Probe(Model):  # noqa: DJ008
        target = helper

        class Meta:
            app_label = "common"

    names = [field.name for field in Probe._meta.get_fields()]  # noqa: SLF001
    assert names == ["id", "dst_bay", "dst_row", "dst_tier"]
    assert Probe._meta.get_field("dst_tier").verbose_name == "Tier đích"  # noqa: SLF001
