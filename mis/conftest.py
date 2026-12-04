from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory

if TYPE_CHECKING:
    from pathlib import Path

    from mis.identity.models import User


@pytest.fixture(autouse=True)
def _media_storage(settings, tmpdir) -> None:
    settings.MEDIA_ROOT = tmpdir.strpath


@pytest.fixture(autouse=True)
def private_files_root(settings, tmp_path_factory) -> Path:
    """Kho file riêng (`STORAGES["private"]`, story 5.3 phần A) về một thư mục tạm riêng
    của mỗi test, ngoài MEDIA_ROOT. Gán lại cả `STORAGES` để Django nạp lại `storages`
    (tín hiệu `setting_changed`)."""
    root = tmp_path_factory.mktemp("private_files")
    private = settings.STORAGES["private"]
    settings.STORAGES = {
        **settings.STORAGES,
        "private": {
            **private,
            "OPTIONS": {**private.get("OPTIONS", {}), "location": str(root)},
        },
    }
    return root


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
