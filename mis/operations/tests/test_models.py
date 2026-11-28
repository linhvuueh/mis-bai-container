"""Bảng ShiftAssignment (story 4.1 phần A): ràng buộc CSDL giữ dữ liệu đúng cả khi ghi
không qua service. Giá trị chép trong `operations/models.py` (models không import rules,
AD-2) phải khớp luật."""

from __future__ import annotations

import re
from datetime import date

import pytest
from django.db import IntegrityError
from django.db import transaction

from mis.catalog.tests.factories import create_equipment
from mis.common.roles import Role
from mis.common.rules.shifts import Shift
from mis.identity.tests.factories import UserFactory
from mis.operations import models
from mis.operations.models import ShiftAssignment

pytestmark = pytest.mark.django_db

DAY = date(2026, 11, 29)


def violates(name: str) -> str:
    return re.escape(f'constraint "{name}"')


def test_copied_values_match_the_rules():
    assert tuple(shift.value for shift in Shift) == models.SHIFTS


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
