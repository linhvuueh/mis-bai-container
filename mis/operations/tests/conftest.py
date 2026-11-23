"""Fixture dùng chung cho test API thiết bị (story 2.2)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from django.test import Client

from mis.catalog.tests.factories import create_default_blocks
from mis.common.roles import Role
from mis.identity.tests.factories import UserFactory

if TYPE_CHECKING:
    from mis.catalog.models import Block
    from mis.identity.models import User


@pytest.fixture
def dispatcher(db) -> User:
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def admin(dispatcher) -> Client:
    """Phiên Điều độ/Quản trị, qua chuỗi middleware thật."""
    client = Client()
    client.force_login(dispatcher)
    return client


@pytest.fixture
def blocks(db) -> dict[str, Block]:
    """24 block mặc định (ghi thẳng bằng ORM, không nhật ký), theo mã."""
    return {block.code: block for block in create_default_blocks()}
