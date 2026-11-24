from .base import *  # noqa: F403
from .base import ACCOUNT_RATE_LIMITS
from .base import INSTALLED_APPS
from .base import MIS_LOGIN_FAILED_LIMIT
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
ALLOWED_HOSTS = ["localhost", "0.0.0.0", "127.0.0.1"]  # noqa: S104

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
# chặn. Chỉ nới ở local; production giữ mặc định của allauth.
# `login_failed`: giữ mức theo tên đăng nhập của base (NFR-15: 5 lần sai trong 5 phút),
# nhưng nới mức theo IP. e2e chạy song song có nhiều test cố tình đăng nhập sai (khóa tài
# khoản, sai thông tin) từ cùng một IP; vượt 10 lần mỗi phút thì allauth từ chối mọi lần
# đăng nhập của IP đó, kể cả mật khẩu đúng, làm các test khác fail ngẫu nhiên ở bước đăng
# nhập. Test backend (config/settings/test.py) vẫn dùng mức 10/m/ip của base.
ACCOUNT_RATE_LIMITS = {
    **ACCOUNT_RATE_LIMITS,
    "login": "300/m/ip",
    "login_failed": f"300/m/ip,{MIS_LOGIN_FAILED_LIMIT}/5m/key",
}

# Your stuff...
# ------------------------------------------------------------------------------
