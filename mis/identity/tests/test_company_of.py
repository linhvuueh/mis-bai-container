"""`identity.services.company_id_of` (story 3.1 phần A): id doanh nghiệp của một tài
khoản, để module khác lọc phạm vi "(r)" của Khách hàng; `actor_of_username` (story 3.2):
tác nhân của một tài khoản demo cho dữ liệu mẫu."""

from __future__ import annotations

import pytest

from mis.common.roles import Role
from mis.identity import services
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db


def test_customer_has_the_id_of_its_company():
    customer = UserFactory.create(role=Role.CUSTOMER)

    assert services.company_id_of(customer.pk) == customer.company_id
    assert customer.company_id is not None


@pytest.mark.parametrize(
    "role",
    [Role.GATE, Role.DISPATCHER_ADMIN, Role.MANAGER, Role.RTG_OPERATOR],
    ids=str,
)
def test_staff_has_no_company(role: Role):
    staff = UserFactory.create(role=role)

    assert services.company_id_of(staff.pk) is None


def test_missing_user_and_system_actor_have_no_company():
    assert services.company_id_of(999_999) is None
    assert services.company_id_of(None) is None


def test_each_customer_reads_its_own_company():
    first = UserFactory.create(role=Role.CUSTOMER)
    second = UserFactory.create(role=Role.CUSTOMER)

    assert services.company_id_of(first.pk) != services.company_id_of(second.pk)


def test_actor_of_username_is_the_user_actor_of_that_account():
    customer = UserFactory.create(role=Role.CUSTOMER, username="milu")

    actor = services.actor_of_username("milu")

    assert actor is not None
    assert (actor.kind, actor.id, actor.label) == ("USER", customer.pk, "milu")
    assert services.actor_of_username("khong-co") is None
