from __future__ import annotations

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.db import transaction

from mis.common.roles import Role
from mis.identity.models import User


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
    user = User.objects.create(username=f"u-{role.value.lower()}", role=role)

    assert User.objects.get(pk=user.pk).role == role.value


@pytest.mark.django_db
def test_must_change_password_defaults_to_false():
    user = User.objects.create(username="moi", role=Role.MANAGER)

    assert user.must_change_password is False
