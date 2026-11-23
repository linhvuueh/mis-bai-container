from __future__ import annotations

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.db import transaction
from django.db.models import ProtectedError

from mis.common.roles import Role
from mis.identity.models import Company
from mis.identity.models import User
from mis.identity.tests.factories import CompanyFactory


def test_auth_user_model_is_identity_user():
    assert settings.AUTH_USER_MODEL == "identity.User"
    assert get_user_model() is User


def test_user_str_is_username(user: User):
    assert str(user) == user.username


def test_role_has_no_default_and_is_required():
    field = User._meta.get_field("role")  # noqa: SLF001

    assert not field.has_default()
    assert not field.blank
    assert "role" in User.REQUIRED_FIELDS
    assert field.choices == Role.choices()


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["", "ADMIN", "dispatcher_admin"])
def test_database_rejects_invalid_or_empty_role(role):
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create(username="sai-vai-tro", role=role)


@pytest.mark.django_db
@pytest.mark.parametrize("role", list(Role))
def test_database_accepts_every_role(role):
    company = CompanyFactory.create() if role is Role.CUSTOMER else None
    user = User.objects.create(
        username=f"u-{role.value.lower()}",
        role=role,
        company=company,
    )

    assert User.objects.get(pk=user.pk).role == role.value


@pytest.mark.django_db
def test_must_change_password_defaults_to_false():
    user = User.objects.create(username="moi", role=Role.MANAGER)

    assert user.must_change_password is False


@pytest.mark.django_db
def test_version_defaults_to_one():
    user = User.objects.create(username="moi", role=Role.MANAGER)

    assert user.version == 1


@pytest.mark.django_db
def test_database_rejects_customer_without_company():
    with (
        pytest.raises(IntegrityError, match="identity_user_company_iff_customer"),
        transaction.atomic(),
    ):
        User.objects.create(username="khach", role=Role.CUSTOMER)


@pytest.mark.django_db
@pytest.mark.parametrize("role", [role for role in Role if role is not Role.CUSTOMER])
def test_database_rejects_staff_with_company(role):
    with (
        pytest.raises(IntegrityError, match="identity_user_company_iff_customer"),
        transaction.atomic(),
    ):
        User.objects.create(
            username="nhan-vien",
            role=role,
            company=CompanyFactory.create(),
        )


@pytest.mark.django_db
def test_database_rejects_duplicate_tax_code():
    CompanyFactory.create(tax_code="0101234567")

    with (
        pytest.raises(IntegrityError, match="identity_company_tax_code_unique"),
        transaction.atomic(),
    ):
        CompanyFactory.create(tax_code="0101234567")


@pytest.mark.django_db
def test_database_rejects_a_company_shared_by_two_users():
    """Mỗi tài khoản Khách hàng có doanh nghiệp riêng: CSDL giữ một doanh nghiệp cho
    tối đa một tài khoản."""
    company = CompanyFactory.create()
    User.objects.create(username="khach-1", role=Role.CUSTOMER, company=company)

    with (
        pytest.raises(IntegrityError, match="identity_user_company_id_key"),
        transaction.atomic(),
    ):
        User.objects.create(username="khach-2", role=Role.CUSTOMER, company=company)


@pytest.mark.django_db
def test_company_of_a_user_cannot_be_deleted_from_under_it():
    company = CompanyFactory.create()
    User.objects.create(username="khach", role=Role.CUSTOMER, company=company)

    with pytest.raises(ProtectedError):
        company.delete()

    assert Company.objects.filter(pk=company.pk).exists()
