"""Bảng ShiftAssignment (story 4.1 phần A), WorkOrder và OrderDependency (story 4.2 phần
A): ràng buộc CSDL giữ dữ liệu đúng cả khi ghi
không qua service. Giá trị chép trong `operations/models.py` (models không import rules,
AD-2) phải khớp luật."""

from __future__ import annotations

import itertools
import re
from datetime import date

import pytest
from django.db import IntegrityError
from django.db import transaction
from django.db.models import ProtectedError

from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.common.roles import Role
from mis.common.rules.shifts import Shift
from mis.containers.tests.factories import container_number
from mis.containers.tests.factories import create_container
from mis.identity.tests.factories import UserFactory
from mis.operations import models
from mis.operations.models import OrderDependency
from mis.operations.models import ShiftAssignment
from mis.operations.models import WorkOrder
from mis.operations.rules import vessel_plan as plan_rules
from mis.operations.rules import work_order as order_rules
from mis.optimization.models import PlacementSuggestion

pytestmark = pytest.mark.django_db

DAY = date(2026, 11, 29)


def violates(name: str) -> str:
    return re.escape(f'constraint "{name}"')


def test_copied_values_match_the_rules():
    assert tuple(shift.value for shift in Shift) == models.SHIFTS


def test_copied_vessel_plan_values_match_the_rules():
    assert tuple(status.value for status in plan_rules.PlanStatus) == (
        models.PLAN_STATUSES
    )
    assert tuple(kind.value for kind in plan_rules.ListKind) == models.LIST_ITEM_KINDS


def test_one_operator_per_rtg_and_one_rtg_per_operator_in_a_shift():
    rtg07 = create_equipment("RTG-07")
    rtg03 = create_equipment("RTG-03")
    an = UserFactory.create(role=Role.RTG_OPERATOR)
    binh = UserFactory.create(role=Role.RTG_OPERATOR)
    ShiftAssignment.objects.create(rtg=rtg07, user=an, date=DAY, shift="DAY")

    with (
        pytest.raises(IntegrityError, match=violates(models.SHIFT_RTG_UNIQUE)),
        transaction.atomic(),
    ):
        ShiftAssignment.objects.create(rtg=rtg07, user=binh, date=DAY, shift="DAY")
    with (
        pytest.raises(IntegrityError, match=violates(models.SHIFT_USER_UNIQUE)),
        transaction.atomic(),
    ):
        ShiftAssignment.objects.create(rtg=rtg03, user=an, date=DAY, shift="DAY")
    # Ca khác thì được.
    ShiftAssignment.objects.create(rtg=rtg07, user=binh, date=DAY, shift="NIGHT")


def test_shift_outside_the_enum_is_rejected():
    rtg = create_equipment("RTG-07")
    user = UserFactory.create(role=Role.RTG_OPERATOR)

    with pytest.raises(
        IntegrityError,
        match=violates("operations_shiftassignment_shift_valid"),
    ):
        ShiftAssignment.objects.create(rtg=rtg, user=user, date=DAY, shift="EVENING")


def test_deleting_a_user_or_rtg_removes_their_assignments():
    """Lệnh dọn e2e xóa thẳng tài khoản và thiết bị: phân công đi theo (CASCADE), người
    gán bị xóa thì `created_by` về null (SET_NULL)."""
    rtg07 = create_equipment("RTG-07")
    rtg03 = create_equipment("RTG-03")
    an = UserFactory.create(role=Role.RTG_OPERATOR)
    binh = UserFactory.create(role=Role.RTG_OPERATOR)
    dispatcher = UserFactory.create(role=Role.DISPATCHER_ADMIN)
    of_an = ShiftAssignment.objects.create(rtg=rtg07, user=an, date=DAY, shift="DAY")
    of_rtg03 = ShiftAssignment.objects.create(
        rtg=rtg03,
        user=binh,
        date=DAY,
        shift="DAY",
    )
    kept = ShiftAssignment.objects.create(
        rtg=rtg07,
        user=binh,
        date=DAY,
        shift="NIGHT",
        created_by=dispatcher,
    )

    an.delete()
    rtg03.delete()
    dispatcher.delete()

    assert not ShiftAssignment.objects.filter(pk__in=[of_an.pk, of_rtg03.pk]).exists()
    kept.refresh_from_db()
    assert kept.created_by_id is None


def test_created_at_is_set_by_the_database():
    row = ShiftAssignment.objects.create(
        rtg=create_equipment("RTG-07"),
        user=UserFactory.create(role=Role.RTG_OPERATOR),
        date=DAY,
        shift="DAY",
    )
    row.refresh_from_db()

    assert row.created_at is not None
    assert row.created_by_id is None


# ---------------------------------------------------------------------------
# WorkOrder, OrderDependency (story 4.2 phần A).
# ---------------------------------------------------------------------------


def test_copied_work_order_values_match_the_rules():
    assert tuple(kind.value for kind in order_rules.OrderKind) == models.ORDER_KINDS
    assert (
        tuple(status.value for status in order_rules.OrderStatus)
        == models.ORDER_STATUSES
    )
    assert (
        tuple(origin.value for origin in order_rules.OrderOrigin)
        == models.ORDER_ORIGINS
    )
    assert (
        tuple(source.value for source in order_rules.TargetSource)
        == models.TARGET_SOURCES
    )
    assert (
        tuple(cause.value for cause in order_rules.DependencyCause)
        == models.DEPENDENCY_CAUSES
    )
    assert set(models.SUSPENDED_FROM) == set(order_rules.SUSPENDABLE)


_SERIALS = itertools.count(500)


def _order(code: str, **values) -> WorkOrder:
    fields = {
        "code": code,
        "kind": "TRANSFER",
        "status": "PLANNING",
        "origin": "DISPATCHER",
        "container": create_container(container_number(next(_SERIALS))),
        **values,
    }
    return WorkOrder.objects.create(**fields)


def test_work_order_constraints():
    first = _order("L-000001")
    first.refresh_from_db()
    assert first.created_at is not None
    assert first.version == 1
    assert first.target_version == 0
    assert first.blocked_reason == {}
    assert first.suspend_reasons == []

    with (
        pytest.raises(IntegrityError, match=violates(models.ORDER_CODE_UNIQUE)),
        transaction.atomic(),
    ):
        _order("L-000001")
    with (
        pytest.raises(IntegrityError, match="operations_workorder_status_valid"),
        transaction.atomic(),
    ):
        _order("L-000002", status="WAITING")
    with (
        pytest.raises(
            IntegrityError,
            match="operations_workorder_target_block_with_slot",
        ),
        transaction.atomic(),
    ):
        _order("L-000003", target_bay=1, target_row=1, target_tier=1)


def test_order_dependency_is_unique_and_not_self():
    first = _order("L-000001")
    second = _order("L-000002")
    OrderDependency.objects.create(order=second, depends_on=first, cause="STACK")
    # Cùng cặp, nguyên nhân khác: được.
    OrderDependency.objects.create(order=second, depends_on=first, cause="RESHUFFLE")

    with (
        pytest.raises(IntegrityError, match=violates(models.ORDER_DEPENDENCY_UNIQUE)),
        transaction.atomic(),
    ):
        OrderDependency.objects.create(order=second, depends_on=first, cause="STACK")
    with (
        pytest.raises(IntegrityError, match="operations_orderdependency_not_self"),
        transaction.atomic(),
    ):
        OrderDependency.objects.create(order=first, depends_on=first, cause="STACK")


# ---------------------------------------------------------------------------
# Trường gắn với job tối ưu (story 5.2 phần A).
# ---------------------------------------------------------------------------


def test_job_fields_default_to_empty():
    order = _order("L-000001")
    order.refresh_from_db()

    assert order.applied_suggestion_id is None
    assert order.fallback_version is None
    assert order.current_job_id is None


def test_fallback_version_only_with_a_fallback_target_source():
    with (
        pytest.raises(
            IntegrityError,
            match=violates("operations_workorder_fallback_version_source"),
        ),
        transaction.atomic(),
    ):
        _order("L-000001", fallback_version=1)
    with (
        pytest.raises(
            IntegrityError,
            match=violates("operations_workorder_fallback_version_source"),
        ),
        transaction.atomic(),
    ):
        _order("L-000002", fallback_version=1, target_source="SUGGESTION")

    order = _order("L-000003", fallback_version=1, target_source="FALLBACK")
    # Nguồn FALLBACK chưa có phiên bản (chưa nơi nào ghi) vẫn được.
    _order("L-000004", target_source="FALLBACK")
    assert order.fallback_version == 1


def test_applied_suggestion_is_protected():
    create_default_blocks()
    order = _order("L-000001")
    suggestion = PlacementSuggestion.objects.create(
        container=order.container,
        block=Block.objects.get(code="F1"),
        bay=1,
        row=1,
        tier=1,
        source="FALLBACK",
        fallback_version=1,
    )
    WorkOrder.objects.filter(pk=order.pk).update(
        applied_suggestion=suggestion,
        current_job_id=42,
    )

    with pytest.raises(ProtectedError), transaction.atomic():
        suggestion.delete()
