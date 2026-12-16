"""
With these settings, tests run faster.
"""

from .base import *  # noqa: F403
from .base import TEMPLATES
from .base import env

# GENERAL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#secret-key
# Giá trị mặc định chỉ để chạy test/lệnh build, không phải bí mật thật.
SECRET_KEY = env("DJANGO_SECRET_KEY", default="insecure-test-only-not-a-secret")
# https://docs.djangoproject.com/en/dev/ref/settings/#test-runner
TEST_RUNNER = "django.test.runner.DiscoverRunner"

# PASSWORDS
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#password-hashers
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# EMAIL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#email-backend
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

# DEBUGGING FOR TEMPLATES
# ------------------------------------------------------------------------------
TEMPLATES[0]["OPTIONS"]["debug"] = True  # type: ignore[index]

# MEDIA
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#media-url
MEDIA_URL = "http://media.testserver/"
# Your stuff...
# ------------------------------------------------------------------------------
# Test cổng dùng ảnh nhỏ không có xe; test của bộ đọc biển số tự bật lại.
MIS_GATE_PLATE_CHECK_ENABLED = False
# Bãi mẫu của seed_demo thu nhỏ (mỗi nhóm vẫn ít nhất một container): test của
# tài khoản demo gọi seed_demo nhiều lần. Test của bãi mẫu tự đặt quy mô.
MIS_SEED_YARD_SCALE = 0.01
