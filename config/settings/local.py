from .base import *  # noqa: F403
from .base import ACCOUNT_RATE_LIMITS
from .base import INSTALLED_APPS
from .base import MIDDLEWARE
from .base import env

# GENERAL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#debug
DEBUG = True
# https://docs.djangoproject.com/en/dev/ref/settings/#secret-key
# Bí mật chỉ lấy từ biến môi trường (.envs/.local/.django), không có giá trị mặc định.
SECRET_KEY = env("DJANGO_SECRET_KEY")
# https://docs.djangoproject.com/en/dev/ref/settings/#allowed-hosts
# Mở bản demo trên điện thoại cùng Wi-Fi (http://<IP máy>:5173): thêm IP LAN của máy
# vào DJANGO_LAN_HOSTS (phân cách bằng dấu phẩy) trong .envs/.local/.django. Vite chuyển
# nguyên Host của điện thoại sang Django (changeOrigin: false), nên Django phải nhận
# IP đó.
ALLOWED_HOSTS = [
    "localhost",
    "0.0.0.0",  # noqa: S104
    "127.0.0.1",
    # Tên dịch vụ trong mạng compose: `optimizer-stub`, `optimizer-mip` gọi
    # http://django:8000/api/ext/v1.
    "django",
    *env.list("DJANGO_LAN_HOSTS", default=[]),
]

# WSGI
# ------------------------------------------------------------------------------
# runserver_plus (debugger Werkzeug) bỏ lại kết nối CSDL khi trình duyệt hủy request
# hoặc view ném lỗi; bản bọc này đóng kết nối như `runserver` của Django (xem
# config/wsgi_local.py).
WSGI_APPLICATION = "config.wsgi_local.application"

# EMAIL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#email-backend
EMAIL_BACKEND = env(
    "DJANGO_EMAIL_BACKEND",
    default="django.core.mail.backends.console.EmailBackend",
)

# WhiteNoise
# ------------------------------------------------------------------------------
# http://whitenoise.evans.io/en/latest/django.html#using-whitenoise-in-development
INSTALLED_APPS = ["whitenoise.runserver_nostatic", *INSTALLED_APPS]


# django-debug-toolbar
# ------------------------------------------------------------------------------
# https://django-debug-toolbar.readthedocs.io/en/latest/installation.html#prerequisites
INSTALLED_APPS += ["debug_toolbar"]
# https://django-debug-toolbar.readthedocs.io/en/latest/installation.html#middleware
MIDDLEWARE += ["debug_toolbar.middleware.DebugToolbarMiddleware"]
# https://django-debug-toolbar.readthedocs.io/en/latest/configuration.html#debug-toolbar-config
DEBUG_TOOLBAR_CONFIG = {
    "DISABLE_PANELS": [
        "debug_toolbar.panels.redirects.RedirectsPanel",
        # Disable profiling panel due to an issue with Python 3.12+:
        # https://github.com/jazzband/django-debug-toolbar/issues/1875
        "debug_toolbar.panels.profiling.ProfilingPanel",
    ],
    "SHOW_TEMPLATE_CONTEXT": True,
}
# https://django-debug-toolbar.readthedocs.io/en/latest/installation.html#internal-ips
INTERNAL_IPS = ["127.0.0.1", "10.0.2.2"]
if env("USE_DOCKER") == "yes":
    import socket

    hostname, _, ips = socket.gethostbyname_ex(socket.gethostname())
    INTERNAL_IPS += [".".join([*ip.split(".")[:-1], "1"]) for ip in ips]

# django-extensions
# ------------------------------------------------------------------------------
# https://django-extensions.readthedocs.io/en/latest/installation_instructions.html#configuration
INSTALLED_APPS += ["django_extensions"]

# allauth
# ------------------------------------------------------------------------------
# Mọi lần đăng nhập của e2e (khoảng 27 lần mỗi lượt chạy) đi từ cùng một IP (container
# `frontend`), nên mức mặc định "login" 30/m/ip của allauth làm lượt chạy lại ngay bị
# chặn. Chỉ nới ở local; production giữ mặc định của allauth. Giữ nguyên `login_failed`
# của base (NFR-15).
ACCOUNT_RATE_LIMITS = {**ACCOUNT_RATE_LIMITS, "login": "300/m/ip"}

# Your stuff...
# ------------------------------------------------------------------------------
