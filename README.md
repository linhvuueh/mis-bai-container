# MIS Quản lý và Điều phối Bãi Container – TCTT

Repo code của MIS: backend Django + Django Ninja (sinh từ cookiecutter-django), SPA React trong `frontend/`, CSDL PostgreSQL 18. Mọi thứ chạy local bằng Docker Compose.

## Cần có

- Docker Desktop (Windows dùng backend WSL2). Không cần cài Python hay Node trên máy: lệnh `uv`, `python`, `npm`, `npx` đều chạy trong container.
- Windows: nếu lệnh `docker` báo không tìm thấy hoặc lỗi `docker-credential-desktop`, thêm `C:\Program Files\Docker\Docker\resources\bin` vào PATH của terminal.

## Chạy lần đầu

1. Chép file env mẫu rồi sửa giá trị giả (file thật đã nằm trong `.gitignore`, không commit). `cp -n` không ghi đè file đã có:

   ```bash
   cp -n .envs/.local/.django.example .envs/.local/.django
   cp -n .envs/.local/.postgres.example .envs/.local/.postgres
   ```

   - `DJANGO_SECRET_KEY`: một chuỗi ngẫu nhiên dài.
   - `POSTGRES_USER`, `POSTGRES_PASSWORD`: tên đăng nhập và mật khẩu tùy chọn cho CSDL local.

   Thiếu một trong hai file thì `docker compose` dừng ngay và báo thiếu file.

   `POSTGRES_*` chỉ có hiệu lực khi volume postgres được tạo lần đầu. Muốn đổi sau đó thì chạy `docker compose -f docker-compose.local.yml down -v` (xóa luôn dữ liệu CSDL local) rồi `up` lại; chỉ sửa file thì django sẽ báo `password authentication failed`.

2. Chạy cả hệ thống bằng một lệnh:

   ```bash
   docker compose -f docker-compose.local.yml up --build
   ```

   Lệnh này dựng ba dịch vụ:

   | Dịch vụ | Địa chỉ | Ghi chú |
   |---|---|---|
   | `frontend` | <http://localhost:5173> | Vite dev server; proxy `/api` tới `django` |
   | `django` | <http://localhost:8000> | API nội bộ tại `/api/`, admin tại `/admin/` |
   | `postgres` | (chỉ trong mạng compose) | PostgreSQL 18 |

   `frontend` chỉ chạy `npm ci` khi `package-lock.json` khác lần cài thành công trước (lần đầu mất khoảng một phút); các lần sau khởi động Vite ngay. `django` tự chạy `migrate` và `createcachetable` mỗi lần khởi động.

3. Mở <http://localhost:5173>: trang khởi đầu tiếng Việt hiện giờ máy chủ theo giờ Việt Nam.

Viết tắt dùng bên dưới: `dc` = `docker compose -f docker-compose.local.yml`.

## Lệnh thường dùng

```bash
dc up -d --build                                  # chạy nền
dc logs -f django                                 # xem log một dịch vụ
dc down                                           # dừng
dc run --rm django pytest                         # test backend
dc run --rm django python manage.py check
dc run --rm django python manage.py makemigrations
dc run --rm django python manage.py createsuperuser
dc run --rm frontend npm run build                # tsc + vite build
dc run --rm frontend npm run lint
dc run --rm frontend npm install --save-exact <gói>@<phiên bản>
dc run --rm e2e                                   # test e2e Playwright (cần stack đang chạy: dc up -d)
```

Không chạy `npm` trên máy host: `node_modules` nằm trong named volume của container `frontend` (bản Linux), không trộn với máy host.

Test e2e chạy trong image `mcr.microsoft.com/playwright:v1.65.1-noble`, dùng chung mạng với `frontend` và gọi Vite tại `http://localhost:5173`. Test chờ tối đa 120 giây cho Vite và `/api/meta` sẵn sàng, nên chạy được ngay sau `dc up -d`; chỉ chạy một file: `dc run --rm e2e npx playwright test e2e/home.spec.ts`.

## Sinh lại client API cho frontend

SPA chỉ gọi API qua client sinh từ OpenAPI (`frontend/src/client/`, không sửa tay). Sau khi đổi endpoint hay schema ở backend:

```bash
dc run --rm django python manage.py export_openapi_schema --api config.api.api --indent 2 --sorted --output frontend/openapi/internal.json
dc run --rm frontend npm run gen:client
```

Commit cả `frontend/openapi/internal.json` lẫn `frontend/src/client/`. Chạy lại hai lệnh trên khi không đổi gì thì `git diff` phải rỗng.

## Cấu trúc

```text
config/            settings (base/local/production/test), urls, NinjaAPI nội bộ (config/api.py)
mis/               các Django app: common, audit, identity, catalog, containers,
                   yard, gate, operations, optimization, reporting
                   mỗi app: api.py, schemas.py, services.py, rules/, models.py, tests/
compose/           Dockerfile và script khởi động của từng dịch vụ
frontend/          SPA React + TypeScript (Vite, TanStack Router/Query, Tailwind, shadcn/ui)
  openapi/         schema OpenAPI xuất từ Django
  src/client/      client sinh tự động
  src/lib/         lớp vỏ dùng chung (i18n, định dạng giờ…)
  src/routes/      route theo file của TanStack Router
  src/features/    màn hình theo bề mặt
  src/i18n/vi/     chữ giao diện tiếng Việt
```

Ràng buộc chính (chi tiết ở tài liệu kiến trúc): `rules/` không import django; chỉ PostgreSQL, không Redis hay broker; cache dùng `DatabaseCache` (bảng `django_cache`); bí mật chỉ lấy từ biến môi trường; chữ giao diện đi qua react-i18next.

## Tham số cookiecutter-django đã dùng

Sinh bằng cookiecutter-django 2026.11.6:

| Tham số | Giá trị |
|---|---|
| `project_name` / `project_slug` | MIS / `mis` |
| `description` | MIS Quan ly va Dieu phoi Bai Container - TCTT |
| `author_name` | MIS TCTT |
| `email` | admin@mina.nentang.com |
| `domain_name` | mina.nentang.com |
| `open_source_license` | Not open source |
| `username_type` | username |
| `timezone` | UTC |
| `editor` | None |
| `use_docker` | y |
| `postgresql_version` | 18 |
| `cloud_provider` | None |
| `mail_service` | Other SMTP |
| `use_async` | n |
| `rest_api` | Django Ninja |
| `frontend_pipeline` | None |
| `use_celery` | n |
| `mail_catcher` | None |
| `use_sentry` | n |
| `use_whitenoise` | y |
| `ci_tool` | Github |
| `keep_local_envs_in_vcs` | n |

Commit đầu tiên của repo là bản starter nguyên bản. Các bước sau sinh: gỡ Redis, `CACHES = DatabaseCache`, `ATOMIC_REQUESTS = False`, `django-allauth[headless]` (bỏ `mfa`, `socialaccount`), Django Ninja 1.8.0, `LANGUAGE_CODE = "vi"`, chuyển `users` thành `identity`, bỏ trang HTML, tài liệu Sphinx và `locale/` của starter.
