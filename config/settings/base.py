# ruff: noqa: E501
"""Base settings to build other settings files upon."""

import os
from pathlib import Path

import environ

# Luật thuần (không import Django), an toàn khi nạp settings.
from mis.common.rules.settle import merge_pg_options

BASE_DIR = Path(__file__).resolve(strict=True).parent.parent.parent
# mis/
APPS_DIR = BASE_DIR / "mis"
env = environ.Env()

READ_DOT_ENV_FILE = env.bool("DJANGO_READ_DOT_ENV_FILE", default=False)
if READ_DOT_ENV_FILE:
    # OS environment variables take precedence over variables from .env
    env.read_env(str(BASE_DIR / ".env"))

# GENERAL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#debug
DEBUG = env.bool("DJANGO_DEBUG", False)
# Local time zone. Choices are
# http://en.wikipedia.org/wiki/List_of_tz_zones_by_name
# though not all of them may be available with every OS.
# In Windows, this must be set to your system time zone.
TIME_ZONE = "UTC"
# https://docs.djangoproject.com/en/dev/ref/settings/#language-code
LANGUAGE_CODE = "vi"
# https://docs.djangoproject.com/en/dev/ref/settings/#languages
# Chỉ tiếng Việt, để LocaleMiddleware không theo Accept-Language của trình duyệt.
LANGUAGES = [("vi", "Tiếng Việt")]
# https://docs.djangoproject.com/en/dev/ref/settings/#site-id
SITE_ID = 1
# https://docs.djangoproject.com/en/dev/ref/settings/#use-i18n
USE_I18N = True
# https://docs.djangoproject.com/en/dev/ref/settings/#use-tz
USE_TZ = True

# DATABASES
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#databases

if os.getenv("DATABASE_URL", default=None):
    DATABASES = {"default": env.db("DATABASE_URL")}
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": env.str("POSTGRES_DB"),
            "USER": env.str("POSTGRES_USER"),
            "PASSWORD": env.str("POSTGRES_PASSWORD"),
            "HOST": env.str("POSTGRES_HOST", default="postgres"),
            "PORT": env.str("POSTGRES_PORT", default="5432"),
        },
    }

# AD-28: chỉ service @entrypoint ngoài cùng mở transaction, không bọc cả request.
DATABASES["default"]["ATOMIC_REQUESTS"] = False

# Cửa sổ ổn định và giới hạn transaction (story 8.6 phần A; mis/common/settle.py).
# AD-11: cửa sổ hoàn tác của server (giây): trần của `POST /api/work-orders/{id}/undo`
# (story 4.11) và `POST /api/truck-visits/{code}/undo` (story 5.11). Phải lớn hơn mọi
# cửa sổ hoàn tác trên giao diện (kiểm lúc khởi động).
MIS_UNDO_WINDOW_SECONDS = env.int("MIS_UNDO_WINDOW_SECONDS", default=300)
# UX-DR36 (story 4.11): nút "Hoàn tác" ở cabin hiện chừng này giây sau khi "Hoàn thành"
# thành công (`/api/meta` trả `cabin_undo_seconds`). Phải nhỏ hơn
# MIS_UNDO_WINDOW_SECONDS.
MIS_CABIN_UNDO_SECONDS = env.int("MIS_CABIN_UNDO_SECONDS", default=5)
# UX-DR36 (story 5.11): nút "Hoàn tác" ở G3 hiện chừng này giây sau khi gate-in thành
# công (`/api/meta` trả `gate_undo_seconds`). Phải nhỏ hơn MIS_UNDO_WINDOW_SECONDS.
MIS_GATE_UNDO_SECONDS = env.int("MIS_GATE_UNDO_SECONDS", default=5)
# AD-10: thời lượng tối đa của mọi transaction (mili giây), đặt bằng
# `transaction_timeout` của PostgreSQL cho mọi kết nối (OPTIONS bên dưới). Quá giới hạn
# thì PostgreSQL ngắt phiên. Cần PostgreSQL ≥ 17 (repo dùng 18).
MIS_TRANSACTION_TIMEOUT_MS = env.int("MIS_TRANSACTION_TIMEOUT_MS", default=60000)
# Giới hạn dài (mili giây) cho các đường chạy dài có chủ đích, đặt trên kết nối của
# chúng bằng `common.settle.long_transaction_timeout()` (danh sách ở README). Vẫn hữu
# hạn: tắt hẳn thì một lần xuất kẹt chặn mãi hàng đợi tuần tự của worker-tasks (thread
# nhịp vẫn gia hạn lease) và `migrate` chờ khóa mãi. 1 giờ dư cho mọi transaction đơn lẻ
# của các đường đó (giới hạn tính theo từng transaction, không theo cả lệnh).
MIS_LONG_TRANSACTION_TIMEOUT_MS = env.int(
    "MIS_LONG_TRANSACTION_TIMEOUT_MS",
    default=3_600_000,
)
# AD-10, FR-27: replay cho Unity chỉ trả khoảng có `đến` ≤ giờ hiện tại trừ chừng này
# giây (`settle.settled_until()`). Phải ≥ MIS_UNDO_WINDOW_SECONDS +
# MIS_TRANSACTION_TIMEOUT_MS (làm tròn lên giây) + 60 giây dự trữ lệch giờ
# (`rules.settle.SETTLE_MARGIN_SECONDS`): `ReportingConfig.ready()` kiểm lúc khởi động
# (ImproperlyConfigured). Mặc định 10 phút như đề xuất của hợp đồng.
MIS_SETTLE_WINDOW_SECONDS = env.int("MIS_SETTLE_WINDOW_SECONDS", default=600)
# Gộp với `options` có sẵn (vd. `?options=...` trong DATABASE_URL), không ghi đè.
_db_options = DATABASES["default"].setdefault("OPTIONS", {})
_db_options["options"] = merge_pg_options(
    _db_options.get("options", ""),
    MIS_TRANSACTION_TIMEOUT_MS,
)

# URLS
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#root-urlconf
ROOT_URLCONF = "config.urls"
# https://docs.djangoproject.com/en/dev/ref/settings/#wsgi-application
WSGI_APPLICATION = "config.wsgi.application"

# APPS
# ------------------------------------------------------------------------------
DJANGO_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.sites",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # "django.contrib.humanize", # Handy template tags
    "django.contrib.admin",
    "django.forms",
]
THIRD_PARTY_APPS = [
    "allauth",
    "allauth.account",
    "allauth.headless",
    "corsheaders",
    # Lệnh `export_openapi_schema` để sinh client frontend (AD-15).
    "ninja",
]

# AD-3/AD-4: mỗi phân hệ một Django app; nhóm dùng chung common ← audit ← identity.
LOCAL_APPS = [
    "mis.common",
    "mis.audit",
    "mis.identity",
    "mis.catalog",
    "mis.containers",
    "mis.yard",
    "mis.gate",
    "mis.operations",
    "mis.optimization",
    "mis.reporting",
]
# https://docs.djangoproject.com/en/dev/ref/settings/#installed-apps
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

# MIGRATIONS
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#migration-modules
MIGRATION_MODULES = {"sites": "mis.contrib.sites.migrations"}

# AUTHENTICATION
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#authentication-backends
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
# https://docs.djangoproject.com/en/dev/ref/settings/#auth-user-model
AUTH_USER_MODEL = "identity.User"

# PASSWORDS
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#password-hashers
PASSWORD_HASHERS = [
    # https://docs.djangoproject.com/en/dev/topics/auth/passwords/#using-argon2-with-django
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.BCryptSHA256PasswordHasher",
]
# Luật mật khẩu mới (EXPERIENCE.md, [GIẢ ĐỊNH]): dài tối thiểu PASSWORD_MIN_LENGTH và khác
# mật khẩu tạm (luật này kiểm ở mis/identity/rules/passwords.py). Không thêm validator nào
# khác, để luật hiện trên màn hình là đủ luật thật. SPA đọc số tối thiểu qua GET /api/meta.
PASSWORD_MIN_LENGTH = 10
# https://docs.djangoproject.com/en/dev/ref/settings/#auth-password-validators
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": PASSWORD_MIN_LENGTH},
    },
]

# MIDDLEWARE
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#middleware
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # AD-17: đo thời gian không hoạt động của phiên, kết thúc phiên quá hạn; request poll
    # (`X-MIS-Poll: 1`) không gia hạn. Cần request.user nên đứng sau dòng trên; đứng trước
    # dòng dưới để phiên quá hạn không bị coi là còn cờ đổi mật khẩu.
    "mis.common.middleware.SessionActivityMiddleware",
    # AD-17: cờ bắt đổi mật khẩu chặn API. Cần request.user nên đứng sau
    # AuthenticationMiddleware; đứng sau SessionActivityMiddleware để phiên quá hạn đã bị
    # kết thúc trước khi xét cờ.
    "mis.common.middleware.PasswordChangeRequiredMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "allauth.account.middleware.AccountMiddleware",
]

# STATIC
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#static-root
STATIC_ROOT = str(BASE_DIR / "staticfiles")
# https://docs.djangoproject.com/en/dev/ref/settings/#static-url
STATIC_URL = "/static/"
# https://docs.djangoproject.com/en/dev/ref/contrib/staticfiles/#std:setting-STATICFILES_DIRS
STATICFILES_DIRS = [str(APPS_DIR / "static")]
# https://docs.djangoproject.com/en/dev/ref/contrib/staticfiles/#staticfiles-finders
STATICFILES_FINDERS = [
    "django.contrib.staticfiles.finders.FileSystemFinder",
    "django.contrib.staticfiles.finders.AppDirectoriesFinder",
]

# MEDIA
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#media-root
MEDIA_ROOT = str(APPS_DIR / "media")
# https://docs.djangoproject.com/en/dev/ref/settings/#media-url
MEDIA_URL = "/media/"

# STORAGES
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#storages
# `private` (story 5.3 phần A): kho file riêng (ảnh gate, FR-07, NFR-17) trên volume
# `private_files`, mount vào `django`, `worker-tasks`, `worker-realtime` ở cùng đường dẫn
# (mặc định /private_files). Nằm ngoài MEDIA_ROOT, STATIC_ROOT và cây repo, không có URL
# công khai (`base_url` rỗng): file chỉ ra ngoài qua API có kiểm quyền
# (GET /api/gate/photos/{id}/file). Không dùng FileField/ImageField gắn kho mặc định.
MIS_PRIVATE_FILES_ROOT = env("MIS_PRIVATE_FILES_ROOT", default="/private_files")
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
    "private": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": MIS_PRIVATE_FILES_ROOT, "base_url": ""},
    },
}

# TEMPLATES
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#templates
TEMPLATES = [
    {
        # https://docs.djangoproject.com/en/dev/ref/settings/#std:setting-TEMPLATES-BACKEND
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # https://docs.djangoproject.com/en/dev/ref/settings/#dirs
        "DIRS": [str(APPS_DIR / "templates")],
        # https://docs.djangoproject.com/en/dev/ref/settings/#app-dirs
        "APP_DIRS": True,
        "OPTIONS": {
            # https://docs.djangoproject.com/en/dev/ref/settings/#template-context-processors
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.template.context_processors.i18n",
                "django.template.context_processors.media",
                "django.template.context_processors.static",
                "django.template.context_processors.tz",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# https://docs.djangoproject.com/en/dev/ref/settings/#form-renderer
FORM_RENDERER = "django.forms.renderers.TemplatesSetting"

# FIXTURES
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#fixture-dirs
FIXTURE_DIRS = (str(APPS_DIR / "fixtures"),)

# SECURITY
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#session-cookie-httponly
SESSION_COOKIE_HTTPONLY = True
# https://docs.djangoproject.com/en/dev/ref/settings/#csrf-cookie-httponly
# AD-17: SPA đọc cookie `csrftoken` để gửi header X-CSRFToken; tên cookie giữ mặc
# định ở mọi môi trường. Cookie phiên vẫn httpOnly.
CSRF_COOKIE_HTTPONLY = False
# https://docs.djangoproject.com/en/dev/ref/settings/#x-frame-options
X_FRAME_OPTIONS = "DENY"

# EMAIL
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#email-backend
EMAIL_BACKEND = env(
    "DJANGO_EMAIL_BACKEND",
    default="django.core.mail.backends.smtp.EmailBackend",
)
# https://docs.djangoproject.com/en/dev/ref/settings/#email-timeout
EMAIL_TIMEOUT = 5

# ADMIN
# ------------------------------------------------------------------------------
# Django Admin URL.
ADMIN_URL = "admin/"
# https://docs.djangoproject.com/en/dev/ref/settings/#admins
ADMINS = ['"MIS TCTT" <admin@mina.nentang.com>']
# https://docs.djangoproject.com/en/dev/ref/settings/#managers
MANAGERS = ADMINS
# allauth chạy headless (SPA thay mọi trang HTML), nên admin giữ trang đăng nhập
# riêng của Django, không chuyển sang luồng HTML của allauth.
DJANGO_ADMIN_FORCE_ALLAUTH = False

# LOGGING
# ------------------------------------------------------------------------------
# https://docs.djangoproject.com/en/dev/ref/settings/#logging
# See https://docs.djangoproject.com/en/dev/topics/logging for
# more details on how to customize your logging configuration.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "%(levelname)s %(asctime)s %(module)s %(process)d %(thread)d %(message)s",
        },
    },
    "handlers": {
        "console": {
            "level": "DEBUG",
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {"level": "INFO", "handlers": ["console"]},
}

# CACHES
# ------------------------------------------------------------------------------
# AD-1/AD-17: PostgreSQL là CSDL duy nhất, không cache server. Bảng `django_cache`
# được tạo bằng `manage.py createcachetable` (chạy trong script start).
# https://docs.djangoproject.com/en/dev/ref/settings/#caches
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_cache",
    },
}


# django-allauth
# ------------------------------------------------------------------------------
# Không tự đăng ký (AccountAdapter.is_open_for_signup cũng trả False), không khôi phục
# mật khẩu qua email, không bắt xác minh email: tài khoản do Điều độ/Quản trị cấp.
ACCOUNT_ALLOW_REGISTRATION = False
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_LOGIN_METHODS = {"username"}
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_SIGNUP_FIELDS = ["email*", "username*", "password1*", "password2*"]
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_EMAIL_VERIFICATION = "none"
# https://docs.allauth.org/en/latest/account/configuration.html
ACCOUNT_ADAPTER = "mis.identity.adapters.AccountAdapter"
# Tên hiển thị trong user của allauth: tên người dùng, chưa có thì tên đăng nhập.
ACCOUNT_USER_DISPLAY = "mis.identity.adapters.user_display"
# NFR-15: khóa tạm sau MIS_LOGIN_FAILED_LIMIT lần sai trong 5 phút theo tên đăng nhập,
# và 10 lần mỗi phút theo IP (mặc định của allauth). Lịch sử lần sai nằm trong CACHES
# (DatabaseCache). Lần bị chặn bị từ chối trước khi xác thực, kể cả mật khẩu đúng.
MIS_LOGIN_FAILED_LIMIT = 5
ACCOUNT_RATE_LIMITS = {
    "login_failed": f"10/m/ip,{MIS_LOGIN_FAILED_LIMIT}/5m/key",
}
# Số proxy tin cậy đứng trước django: IP thật lấy từ X-Forwarded-For theo số này.
# Mặc định 0: bỏ qua X-Forwarded-For (không ai giả được IP bằng header).
ALLAUTH_TRUSTED_PROXY_COUNT = env.int("ALLAUTH_TRUSTED_PROXY_COUNT", default=0)

# allauth headless: SPA gọi /api/_allauth/browser/v1/... (client `browser`, cookie phiên).
# https://docs.allauth.org/en/latest/headless/configuration.html
HEADLESS_ONLY = True
HEADLESS_CLIENTS = ("browser",)
HEADLESS_ADAPTER = "mis.identity.adapters.HeadlessAdapter"


# MIS
# ------------------------------------------------------------------------------
# Ngưỡng phiên (AD-17), SPA đọc qua GET /api/meta, không viết số cứng ở frontend.
# Hết phiên sau SESSION_IDLE_TIMEOUT_SECONDS không có request thường (request mang
# `X-MIS-Poll: 1` không tính, mis/common/middleware.py SessionActivityMiddleware); SPA báo
# trước SESSION_EXPIRY_WARNING_SECONDS. Màn hiện trường (GATE, Lái RTG) có tương tác thì
# gửi heartbeat POST /api/session/extend tối đa một lần mỗi
# SESSION_HEARTBEAT_INTERVAL_SECONDS.
SESSION_IDLE_TIMEOUT_SECONDS = 1800
SESSION_EXPIRY_WARNING_SECONDS = 120
SESSION_HEARTBEAT_INTERVAL_SECONDS = 60
# Màn Tàu/chuyến (D4) cảnh báo `chip-warning` khi cut-off của chuyến còn ≤ chừng này giờ
# [GIẢ ĐỊNH] (FR-01, UX-DR55). SPA đọc qua GET /api/meta (`cutoff_warning_hours`).
MIS_CUTOFF_WARNING_HOURS = 6
# Hàng đợi tác nghiệp (story 4.4, FR-11): lệnh xếp tàu của chuyến còn ≤ chừng này giờ tới
# cut-off (kể cả đã quá cut-off) đứng hạng 1. `operations.services` đọc rồi truyền vào
# `operations.rules.queue.order_queue`. Hạng 2 (lệnh cổng của xe đã gate-in) luôn trống
# tới Epic 5, khi lượt xe có giờ gate-in.
MIS_LOAD_PRIORITY_CUTOFF_HOURS = 6
# HC-8: VGM tối đa (kg) của một container [GIẢ ĐỊNH] theo PRD §5.3 (30.480 kg). Nhân HC
# (mis/yard/rules/hc.py) không đọc setting: từ story 2.5, `yard.services` đọc số này rồi
# truyền vào `check(..., max_vgm_kg=...)`.
MIS_MAX_VGM_KG = 30480
# Khách hàng đăng ký giao dịch (story 3.1) với ngày dự kiến từ hôm nay tới hôm nay +
# chừng này ngày (giờ máy chủ, Asia/Ho_Chi_Minh) [GIẢ ĐỊNH]. SPA đọc qua GET /api/meta
# (`transaction_max_days_ahead`).
MIS_TRANSACTION_MAX_DAYS_AHEAD = 30
# Hạn của job tối ưu, giây tính từ lúc tạo job (NFR-11, AD-13; story 5.2 phần A;
# hợp đồng EXT/V1 mục 3.2) [GIẢ ĐỊNH: cần chốt với nhóm MIP]. "Muộn" xét theo giờ CSDL
# (mis/optimization/rules/job.py). SPA đọc qua GET /api/meta (`job_deadline_*_seconds`).
MIS_JOB_DEADLINE_SINGLE_SECONDS = 5
MIS_JOB_DEADLINE_RESHUFFLE_SECONDS = 5
MIS_JOB_DEADLINE_VESSEL_BATCH_SECONDS = 120
# Giới hạn tần suất của API ngoài /api/ext/v1 theo phạm vi của API key (AD-16; story 7.1;
# mis/common/ext.py): (số request, cửa sổ giây), cửa sổ cố định, đếm riêng cho mỗi key
# (không theo IP). Vượt thì 429 RATE_LIMITED kèm `retry_after_s` và header Retry-After.
# [GIẢ ĐỊNH: đề xuất trong hợp đồng EXT/V1, cần chốt với nhóm.]
MIS_EXT_RATE_LIMITS = {"optimizer": (10, 1), "ai": (2, 1), "unity": (2, 1)}
# Ca làm việc (story 4.1, mis/common/rules/shifts.py): ca ngày từ MIS_DAY_SHIFT_START
# tới MIS_NIGHT_SHIFT_START, ca đêm từ MIS_NIGHT_SHIFT_START tới MIS_DAY_SHIFT_START hôm
# sau, theo giờ địa phương MIS_TIME_ZONE (CSDL và API vẫn lưu, trả UTC: TIME_ZONE ở
# trên). Ca đêm qua nửa đêm thuộc ngày bắt đầu ca [GIẢ ĐỊNH]. Giờ dạng "HH:MM";
# `common.services.shift_clock` đọc ba setting rồi truyền vào rules.
MIS_TIME_ZONE = "Asia/Ho_Chi_Minh"
MIS_DAY_SHIFT_START = "06:00"
MIS_NIGHT_SHIFT_START = "18:00"
# Các phần dữ liệu mẫu của lệnh `manage.py seed_demo` (story 1.9), ghi theo đúng thứ tự
# này trong một transaction. Mỗi mục là đường dẫn tới một `SeedPart`
# (mis/common/services.py) nằm trong module sở hữu dữ liệu đó. Epic sau thêm phần của
# module mình vào cuối danh sách, không sửa phần đã có. Riêng làn cổng (story 5.1) là
# dữ liệu nền nên đứng trước giao dịch cổng: lượt xe mẫu (5.4, 5.8) cần làn có trước.
MIS_SEED_PARTS = (
    "mis.identity.seed.DEMO_ACCOUNTS",
    "mis.operations.seed.DEMO_YARD",
    "mis.catalog.seed.DEMO_LANES",
    "mis.gate.seed.DEMO_GATE",
)
# Quy mô của bãi mẫu (mis/operations/seed.py, story 2.6): 1.0 là khoảng 1.000 container
# trong bãi và 2.700 lượt đã rời cảng. Settings test đặt nhỏ để các test gọi seed_demo
# chạy nhanh.
MIS_SEED_YARD_SCALE = 1.0
# Luồng của lệnh nạp lịch sử giả lập `seed_demo --history N` (story 8.7 phần B;
# mis/common/history.py): mỗi mục là đường dẫn tới một `HistoryFlow` trong `history.py`
# của module sở hữu luồng (`common` không import module nghiệp vụ, AD-4). Mỗi bước giờ
# gọi các luồng theo đúng thứ tự này: `operations` (ca trực, tàu, vòng worker) trước
# `gate` (xe giao, lấy container). Hàm ghi nhật ký của `SimulationRun` là
# `audit.services.record`, nạp theo đường dẫn vì cùng lý do.
MIS_HISTORY_FLOWS = (
    "mis.operations.history.FLOW",
    "mis.gate.history.FLOW",
)
MIS_HISTORY_AUDIT_RECORDER = "mis.audit.services.record"
# Hàng việc nền và tiến trình `worker-tasks` (AD-12, story 2.10 phần A;
# mis/common/worker.py). Tương quan giữa các số được kiểm lúc worker khởi động
# (mis/common/rules/tasks.py `timing_problems`).
# Worker nhận task thì giữ nó MIS_TASK_LEASE_SECONDS giây (theo giờ CSDL); thread nhịp
# của worker gia hạn lease mỗi MIS_WORKER_HEARTBEAT_SECONDS, nên lease chỉ hết khi tiến
# trình chết hoặc treo. Hết lease lần đầu thì task được xếp lại, lần sau thì FAILED.
MIS_TASK_LEASE_SECONDS = 60
# Nhịp ghi heartbeat (cho /api/health) và gia hạn lease của task đang chạy.
MIS_WORKER_HEARTBEAT_SECONDS = 10
# /api/health báo worker chết (HTTP 503, `stale: true`) khi heartbeat cuối cũ hơn chừng
# này giây hoặc worker chưa từng ghi heartbeat.
MIS_WORKER_STALE_SECONDS = 60
# Không có việc thì worker chờ chừng này giây rồi mới hỏi lại hàng việc.
MIS_TASK_POLL_SECONDS = 1
# Worker dọn dữ liệu hết hạn (IdempotencyRecord quá 24 giờ theo NFR-17, heartbeat cũ hơn
# một ngày) lúc khởi động và sau mỗi chừng này giây.
MIS_PURGE_INTERVAL_SECONDS = 3600
# Tên các worker phải đang chạy: /api/health báo mỗi tên một mục. "worker-realtime"
# (story 5.2 phần B) là vòng áp dụng job tối ưu.
MIS_EXPECTED_WORKERS = ("worker-tasks", "worker-realtime")
# Tiến trình `worker-realtime` (AD-12, AD-13; story 5.2 phần B; mis/optimization/
# realtime.py): mỗi MIS_REALTIME_POLL_SECONDS giây một vòng (đánh dấu job quá hạn, tính
# sẵn gợi ý dự phòng, áp dụng job đã xong, ghi heartbeat mỗi
# MIS_WORKER_HEARTBEAT_SECONDS). Nhận áp dụng một job thì giữ quyền đó
# MIS_JOB_APPLY_LEASE_SECONDS giây theo giờ CSDL: lần áp dụng lỗi (rollback) thì vòng sau
# thử lại khi hết hạn. Số không dương thì worker dừng lúc khởi động.
MIS_REALTIME_POLL_SECONDS = 1
MIS_JOB_APPLY_LEASE_SECONDS = 30
# Retro Epic 5 A4: mỗi lần nhận quyền áp dụng một job được đếm (`apply_attempts`). Lần
# thứ MIS_JOB_APPLY_MAX_ATTEMPTS vẫn lỗi thì worker bỏ cuộc: job đánh dấu đã áp dụng
# (`outcome = APPLY_FAILED`). Lệnh cổng của lượt còn chờ: như không còn ô (hủy lệnh, lượt
# về APPROVED). Kế hoạch thay thế đang mở: hủy như job không có kết quả. Lệnh và kế
# hoạch tàu khác: chỉ đánh dấu job, chủ thể không đổi, Điều độ xử lý.
# 3 lần với lease 30 giây là khoảng 1 phút. Số không dương thì worker dừng lúc khởi động.
MIS_JOB_APPLY_MAX_ATTEMPTS = 3
# Bước quét định kỳ của `worker-realtime` (story 6.5 phần A; `realtime.register_sweep`):
# mỗi chừng này giây quét lệnh xếp tàu và lệnh lấy ra (`YARD_OUT`) bị giữ đã hết vướng
# mà phản ứng gắn vào thao tác gốc bỏ qua (dòng bận), và lệnh bị đè (cả lệnh dời) mà
# chồng phía trên đã đổi (xếp cả chồng, retro Epic 6 B3) hay tới lúc thử lại
# (`MIS_BURIED_RETRY_SECONDS`), rồi phát hành, hay cho chạy tiếp khi lệnh đã tạm dừng
# (B4). Số không dương thì worker dừng lúc khởi động.
MIS_HELD_RELEASE_SWEEP_SECONDS = 30
# Số lượt tối đa mỗi lần quét (`sweep_held_loads`): lượt có lệnh bị đè trước, rồi lượt
# có lệnh bị giữ, mỗi nhóm id lượt tăng; lượt còn lại để lần quét sau.
MIS_HELD_RELEASE_SWEEP_BATCH = 200
# Lệnh bị đè mà lần đảo trước thất bại (hết ô, hay áp dụng lỗi) và chồng không đổi: bước
# quét xin chuỗi đảo mới khi lần áp dụng trước đã qua ít nhất chừng này giây (giờ CSDL).
# Phải là số dương: 0 hay số âm thì mọi lần quét đều xin lại.
MIS_BURIED_RETRY_SECONDS = 300
# Xác nhận gate-in (story 5.4 phần A; mis/gate/services.py `confirm_gate_in_core`) chạy
# dưới `SET LOCAL lock_timeout` chừng này mili giây: chờ khóa lâu hơn thì PostgreSQL bỏ
# câu lệnh (55P03), `@entrypoint` thử lại một lần rồi trả 409 CONFLICT_RETRY. GATE thấy
# lỗi ngay thay vì treo màn hình khi một tiến trình khác giữ khóa lâu. Phải là số nguyên
# dương: 0 hay số âm thì xác nhận gate-in báo ImproperlyConfigured.
MIS_GATE_IN_LOCK_TIMEOUT_MS = 2000
# Pipeline import chung (AD-20, story 2.10 phần B; mis/common/imports/): file tải lên
# tối đa MIS_IMPORT_MAX_BYTES và MIS_IMPORT_MAX_ROWS dòng dữ liệu (không tính dòng tiêu
# đề và dòng trống), quá thì 422 IMPORT_TOO_LARGE. Màn D8 đọc hai số qua GET /api/meta.
MIS_IMPORT_MAX_ROWS = 5000
MIS_IMPORT_MAX_BYTES = 5 * 1024 * 1024
# Handler import chạm `yard` (tồn bãi ban đầu, story 2.11 phần B) ghi theo lô chừng này
# dòng, mỗi lô một transaction có bản ghi `committed_at` (AD-20): import không giữ khóa
# block quá lâu, lỗi giữa chừng thì "Thử lại" ghi tiếp từ lô chưa ghi.
MIS_IMPORT_COMMIT_BATCH = 200
# File tải lên nhỏ hơn số này nằm trong bộ nhớ, không ghi ra file tạm trên đĩa: file
# import hợp lệ không bao giờ chạm đĩa (mặc định của Django là 2,5 MB).
FILE_UPLOAD_MAX_MEMORY_SIZE = MIS_IMPORT_MAX_BYTES + 64 * 1024
# Ảnh gate (story 5.3 phần A, FR-07; mis/gate/rules/photos.py): file tải lên tối đa
# MIS_GATE_PHOTO_MAX_BYTES, quá thì 400 PHOTO_TOO_LARGE (SPA đọc qua GET /api/meta,
# `gate_photo_max_bytes`). Máy chủ luôn mã hóa lại thành JPEG không EXIF/GPS, cạnh dài
# tối đa MIS_GATE_PHOTO_MAX_EDGE_PX. Ảnh chưa xác nhận (chưa gắn vào gate-in) tạo quá
# MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS giờ thì `worker-tasks` xóa cả dòng lẫn file
# (`purge_expired`, theo giờ CSDL) [GIẢ ĐỊNH].
MIS_GATE_PHOTO_MAX_BYTES = 10 * 1024 * 1024
MIS_GATE_PHOTO_MAX_EDGE_PX = 1600
MIS_GATE_PHOTO_UNCONFIRMED_TTL_HOURS = 24
# AI đọc biển số trên ảnh gate (FR-07; mis/gate/plate_reader.py), chạy tại chỗ. Tắt thì
# cổng nhận mọi ảnh như trước, nhật ký ghi `photo_check: UNAVAILABLE`.
MIS_GATE_PLATE_CHECK_ENABLED = env.bool("MIS_GATE_PLATE_CHECK_ENABLED", default=True)
# Dữ liệu cá nhân của lượt xe (story 5.10 phần A; AD-21, NFR-17; mis/gate/services.py
# `purge_personal_data`): lượt có giờ ra cổng (chưa ra thì giờ hoạt động cuối,
# `updated_at`) cũ hơn chừng này ngày thì `worker-tasks` xóa biển số, tên tài xế, seal
# nhập và mọi ảnh gate (dòng lẫn file), theo giờ CSDL.
MIS_GATE_PERSONAL_DATA_RETENTION_DAYS = 90
# Kênh "Hỗ trợ khách hàng" ở footer landing và trang "Chính sách dữ liệu cá nhân" (SPA
# đọc qua GET /api/meta, `support_*`). Biến rỗng hoặc không đặt thì None: màn chỉ ghi
# "liên hệ bộ phận Điều độ của cảng". MIS_SUPPORT_CONTACT_ASSUMED bật (mặc định) thì màn
# ghi "(giả định)" sau số và email: bản local dùng giá trị giả định, không phải kênh thật.
MIS_SUPPORT_PHONE = env.str("MIS_SUPPORT_PHONE", default="").strip() or None
MIS_SUPPORT_EMAIL = env.str("MIS_SUPPORT_EMAIL", default="").strip() or None
MIS_SUPPORT_CONTACT_ASSUMED = env.bool("MIS_SUPPORT_CONTACT_ASSUMED", default=True)
# File kết quả của việc nền (story 5.10 phần A; AD-21; mis/common/worker.py
# `purge_task_files`): file trong kho riêng dưới `task-files/` của task đã kết thúc quá
# chừng này ngày thì `worker-tasks` xóa (quy ước `result["file"]` ở
# mis/common/models.py `BackgroundTask`).
MIS_BACKGROUND_TASK_FILE_RETENTION_DAYS = 7
# Xuất báo cáo Excel/PDF (story 8.3 phần B; mis/reporting/export.py): nhật ký tác
# nghiệp trong file tối đa MIS_REPORT_EXPORT_MAX_EVENTS dòng (quá thì cắt, file ghi chú
# "đã cắt ở N dòng"); PDF chỉ in MIS_REPORT_PDF_MAX_EVENTS dòng đầu, phần còn lại xem
# trong file Excel.
MIS_REPORT_EXPORT_MAX_EVENTS = 20000
MIS_REPORT_PDF_MAX_EVENTS = 500
# "Xuất CSV cho AI" (story 8.5 phần B; mis/reporting/export.py `run_ai_csv_export`): file
# tối đa MIS_AI_EXPORT_MAX_VISITS lượt container (quá thì dừng, kết quả việc có
# `truncated` true); giá trị < 1 được kẹp về 1.
MIS_AI_EXPORT_MAX_VISITS = 20000
# Replay cho Unity (story 8.6 phần B; FR-27; mis/reporting/services.py `unity_replay`):
# khoảng `[from, to)` dài tối đa chừng này ngày (quá thì 422 ở `to`).
MIS_UNITY_REPLAY_MAX_SPAN_DAYS = 31
