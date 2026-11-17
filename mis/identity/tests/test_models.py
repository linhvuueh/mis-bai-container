from __future__ import annotations

from django.conf import settings
from django.contrib.auth import get_user_model

from mis.identity.models import User


def test_auth_user_model_is_identity_user():
    assert settings.AUTH_USER_MODEL == "identity.User"
    assert get_user_model() is User


def test_user_str_is_username(user: User):
    assert str(user) == user.username
