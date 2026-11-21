from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory

if TYPE_CHECKING:
    from mis.identity.models import User


@pytest.fixture(autouse=True)
def _media_storage(settings, tmpdir) -> None:
    settings.MEDIA_ROOT = tmpdir.strpath


@pytest.fixture
def user(db) -> User:
    return UserFactory.create()


@pytest.fixture
def admin_user(db, django_user_model) -> User:
    """Thay fixture của pytest-django: User bắt buộc có vai trò (không mặc định)."""
    return django_user_model.objects.create_superuser(
        username="admin",
        email="admin@example.com",
        password="password",  # noqa: S106
        role=Role.DISPATCHER_ADMIN,
    )
