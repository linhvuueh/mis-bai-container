# ruff: noqa: E501
from .base import *  # noqa: F403
from .base import DATABASES
from .base import INSTALLED_APPS
from .base import MIS_PRIVATE_FILES_ROOT
from .base import env

# GENERAL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#secret-key
SECRET_KEY = env("DJANGO_SECRET_KEY")
# https://docs.djangoproject.com/en/dev/ref/settings/#allowed-hosts
# Story 10.1: production chạy trên laptop, ra Internet qua Cloudflare quick tunnel; URL
# `https://<ngẫu nhiên>.trycloudflare.com` đổi mỗi lần bật tunnel, nên nhận mọi tên con.
# localhost, 127.0.0.1: cửa kiểm trên máy (127.0.0.1:MIS_PROD_LOCAL_PORT) và healthcheck.
# Đánh đổi: mọi quick tunnel *.trycloudflare.com (kể cả của người khác) đều qua kiểm Host
# và Origin. trycloudflare.com nằm trong Public Suffix List nên tunnel khác là khác site:
# cookie SameSite=Lax không đi theo request POST của nó, và request ghi vẫn cần token CSRF.
ALLOWED_HOSTS = env.list(
    "DJANGO_ALLOWED_HOSTS",
    default=[".trycloudflare.com", "localhost", "127.0.0.1"],
)

# DATABASES
# ------------------------------------------------------------------------------
DATABASES["default"]["CONN_MAX_AGE"] = env.int("CONN_MAX_AGE", default=60)

# SECURITY
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#secure-proxy-ssl-header
# TLS kết thúc ở Cloudflare; Traefik đặt cứng `X-Forwarded-Proto: https` cho mọi request
# (compose/production/traefik/traefik.yml), client không tự đặt được.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
# https://docs.djangoproject.com/en/dev/ref/settings/#secure-ssl-redirect
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=True)
# https://docs.djangoproject.com/en/dev/ref/settings/#session-cookie-secure
SESSION_COOKIE_SECURE = True
# https://docs.djangoproject.com/en/dev/ref/settings/#session-cookie-name
SESSION_COOKIE_NAME = "__Secure-sessionid"
# IP thật cho giới hạn đăng nhập theo IP (NFR-15): Cloudflare luôn ghi đè
# `CF-Connecting-IP` bằng IP của client; cửa kiểm trên máy thì Traefik đặt cứng
# `127.0.0.1`. allauth đọc header này trước X-Forwarded-For (TRUSTED_PROXY_COUNT không dùng
# được: cửa local chỉ có một IP trong X-Forwarded-For, allauth ném ImproperlyConfigured).
ALLAUTH_TRUSTED_CLIENT_IP_HEADER = env(
    "ALLAUTH_TRUSTED_CLIENT_IP_HEADER",
    default="CF-Connecting-IP",
)
# https://docs.djangoproject.com/en/dev/ref/settings/#csrf-trusted-origins
# Origin của URL tunnel, và của cửa kiểm trên máy (HTTP nhưng Django thấy HTTPS qua
# X-Forwarded-Proto, nên Origin `http://…` phải được tin riêng).
MIS_PROD_LOCAL_PORT = env.int("MIS_PROD_LOCAL_PORT", default=8090)
CSRF_TRUSTED_ORIGINS = env.list(
    "DJANGO_CSRF_TRUSTED_ORIGINS",
    default=[
        "https://*.trycloudflare.com",
        f"http://127.0.0.1:{MIS_PROD_LOCAL_PORT}",
        f"http://localhost:{MIS_PROD_LOCAL_PORT}",
    ],
)
# https://docs.djangoproject.com/en/dev/ref/settings/#csrf-cookie-secure
# Tên cookie CSRF giữ mặc định `csrftoken` như mọi môi trường (AD-17): SPA đọc theo tên.
CSRF_COOKIE_SECURE = True
# https://docs.djangoproject.com/en/dev/ref/settings/#secure-hsts-seconds
# HSTS và các header bảo mật khác do Traefik đặt cho mọi route (cả SPA), mỗi header một
# lần (AD-22); Django không đặt HSTS.
SECURE_HSTS_SECONDS = 0
# https://docs.djangoproject.com/en/dev/ref/middleware/#x-content-type-options-nosniff
SECURE_CONTENT_TYPE_NOSNIFF = env.bool(
    "DJANGO_SECURE_CONTENT_TYPE_NOSNIFF",
    default=True,
)

# STATIC & MEDIA
# ------------------------
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
    # Kho file riêng (story 5.3 phần A): volume `private_files` (`mis_prod_private_files`), không URL
    # công khai; xem config/settings/base.py.
    "private": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": MIS_PRIVATE_FILES_ROOT, "base_url": ""},
    },
}

# EMAIL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#default-from-email
DEFAULT_FROM_EMAIL = env(
    "DJANGO_DEFAULT_FROM_EMAIL",
    default="MIS <noreply@mina.nentang.com>",
)
# https://docs.djangoproject.com/en/dev/ref/settings/#server-email
SERVER_EMAIL = env("DJANGO_SERVER_EMAIL", default=DEFAULT_FROM_EMAIL)
# https://docs.djangoproject.com/en/dev/ref/settings/#email-subject-prefix
EMAIL_SUBJECT_PREFIX = env(
    "DJANGO_EMAIL_SUBJECT_PREFIX",
    default="[MIS] ",
)
ACCOUNT_EMAIL_SUBJECT_PREFIX = EMAIL_SUBJECT_PREFIX

# ADMIN
# ------------------------------------------------------------------------------
# Django Admin URL regex.
ADMIN_URL = env("DJANGO_ADMIN_URL")

# Anymail
# ------------------------------------------------------------------------------
# https://anymail.readthedocs.io/en/stable/installation/#installing-anymail
INSTALLED_APPS += ["anymail"]
# https://docs.djangoproject.com/en/dev/ref/settings/#email-backend
# https://anymail.readthedocs.io/en/stable/installation/#anymail-settings-reference
# https://anymail.readthedocs.io/en/stable/esps
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
ANYMAIL = {}


# LOGGING
# ------------------------------------------------------------------------------
# Story 10.1 (AD-22): log ra stdout, mỗi bản ghi một dòng JSON có `correlation_id` khi
# đang trong một lời gọi @entrypoint (config/logging.py). Không gửi email cho admin. Không
# có access log (gunicorn tắt, Traefik không bật): tránh IP và query chứa biển số.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "json": {"()": "config.logging.JsonFormatter"},
    },
    "handlers": {
        "console": {
            "level": "DEBUG",
            "class": "logging.StreamHandler",
            "formatter": "json",
            "stream": "ext://sys.stdout",
        },
    },
    "root": {"level": "INFO", "handlers": ["console"]},
    "loggers": {
        "django.security.DisallowedHost": {
            "level": "ERROR",
            "handlers": ["console"],
            "propagate": False,
        },
    },
}


# Your stuff...
# ------------------------------------------------------------------------------
