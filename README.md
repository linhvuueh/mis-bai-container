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
   - `MIS_ROOT_USERNAME`, `MIS_ROOT_PASSWORD`: tên đăng nhập và mật khẩu của tài khoản Điều độ/Quản trị gốc (xem mục "Tài khoản gốc" bên dưới). Giá trị trong file mẫu chỉ dùng local.
   - `MIS_E2E_PASSWORD`: mật khẩu của các tài khoản test e2e (xem mục "Lệnh thường dùng"). Chỉ dùng local.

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

   `frontend` chỉ chạy `npm ci` khi `package-lock.json` khác lần cài thành công trước (lần đầu mất khoảng một phút); các lần sau khởi động Vite ngay. `django` tự chạy `migrate`, `createcachetable` và `ensure_root_admin` mỗi lần khởi động.

3. Mở <http://localhost:5173>: trang gốc chuyển tới màn đăng nhập (`/dang-nhap`). Đăng nhập lần đầu bằng tài khoản gốc thì sang bước "Đặt mật khẩu mới" (`/dang-nhap/mat-khau-moi`); lưu xong thì vào màn đầu của vai trò (tài khoản gốc là Điều độ/Quản trị: `/bai`, top bar có nút Sáng/Tối và menu tài khoản có "Đăng xuất").

Viết tắt dùng bên dưới: `dc` = `docker compose -f docker-compose.local.yml`.

## Tài khoản gốc

Hệ thống không cho tự đăng ký. Tài khoản đầu tiên là tài khoản Điều độ/Quản trị gốc, tạo từ hai biến trong `.envs/.local/.django`:

```bash
MIS_ROOT_USERNAME=quantri
MIS_ROOT_PASSWORD=<mật khẩu tạm, chỉ dùng local>
```

- Mỗi lần container `django` khởi động, `python manage.py ensure_root_admin` tạo tài khoản này nếu CSDL chưa có Điều độ/Quản trị nào. Log ghi `Đã tạo tài khoản gốc '…'`; các lần sau ghi `Đã có tài khoản Điều độ/Quản trị, không tạo tài khoản gốc.`
- Đã có tài khoản thì đổi biến cũng không tạo thêm và không đổi mật khẩu. Muốn tạo lại từ đầu: `dc down -v` (xóa cả dữ liệu CSDL local) rồi `dc up -d`.
- Thiếu một trong hai biến thì lệnh báo `Thiếu biến môi trường <tên biến>`, container `django` dừng lại (xem `dc logs django`).
- Tài khoản gốc mang cờ phải đổi mật khẩu: đăng nhập lần đầu thì sang bước "Đặt mật khẩu mới" (ít nhất `PASSWORD_MIN_LENGTH` = 10 ký tự, khác mật khẩu tạm). Khi cờ còn bật, máy chủ chỉ cho gọi: `POST /api/password/initial` (bước này), `GET /api/me`, `GET /api/meta`, `GET /api/session`, `POST /api/session/extend`, và của allauth `GET`/`DELETE …/auth/session` (xem phiên, đăng xuất), `POST …/auth/login`. Mọi API khác dưới `/api/` trả 403 `PASSWORD_CHANGE_REQUIRED`. Lưu xong thì `MIS_ROOT_PASSWORD` không đăng nhập được nữa; muốn trả lại mật khẩu trong env thì `dc down -v` rồi `dc up -d` (xóa cả dữ liệu CSDL local).
- Đăng nhập sai 5 lần trong 5 phút thì tên đăng nhập đó bị khóa tạm (cả khi nhập đúng mật khẩu), hết khóa sau tối đa 5 phút; 10 lần sai mỗi phút từ cùng một IP cũng bị chặn 1 phút. Sau proxy, đặt `ALLAUTH_TRUSTED_PROXY_COUNT` bằng số proxy tin cậy để đếm theo IP thật.
- Sửa `compose/local/django/start` thì phải dựng lại image: `dc up -d --build django`.

## Lệnh thường dùng

```bash
dc up -d --build                                  # chạy nền
dc logs -f django                                 # xem log một dịch vụ
dc down                                           # dừng
dc run --rm django pytest                         # test backend
dc run --rm django lint-imports                   # luật import AD-2, AD-4
dc run --rm django python manage.py check
dc run --rm django python manage.py makemigrations
dc run --rm django python manage.py createsuperuser  # hỏi cả vai trò: chỉ nhân viên (GATE, RTG_OPERATOR, DISPATCHER_ADMIN, MANAGER); Khách hàng cần doanh nghiệp nên tạo qua API tài khoản (POST /api/accounts) hoặc trang admin kèm doanh nghiệp
dc run --rm frontend npm run build                # tsc + vite build
dc run --rm frontend npm run lint
dc run --rm frontend npm install --save-exact <gói>@<phiên bản>
dc exec django python manage.py reset_e2e_accounts  # tạo lại tài khoản e2e, chạy trước mỗi lần e2e
dc run --rm e2e                                   # test e2e Playwright (cần stack đang chạy: dc up -d)
```

Không chạy `npm` trên máy host: `node_modules` nằm trong named volume của container `frontend` (bản Linux), không trộn với máy host.

Test e2e chạy trong image `mcr.microsoft.com/playwright:v1.65.1-noble`, dùng chung mạng với `frontend` và gọi Vite tại `http://localhost:5173`. Test chờ tối đa 120 giây cho Vite và `/api/meta` sẵn sàng. `bash scripts/check.sh e2e` chạy được ngay sau `dc up -d`: nó chờ container `django` migrate xong (tối đa 120 giây) rồi mới tạo lại tài khoản e2e. Chạy tay thì đợi `django` lên hẳn (`dc logs django` có dòng của `runserver_plus`), chạy lệnh tạo lại tài khoản bên dưới, rồi mới `dc run --rm e2e`; chỉ chạy một file: `dc run --rm e2e npx playwright test e2e/home.spec.ts`.

Test e2e không dùng tài khoản gốc (bước đặt mật khẩu mới sẽ đổi mật khẩu của nó trong CSDL local). Thay vào đó có sáu tài khoản cố định, cùng mật khẩu `MIS_E2E_PASSWORD`: năm tài khoản không có cờ, mỗi vai trò một, đăng nhập là vào màn đầu của vai trò (`e2e-khach-hang`, `e2e-vao-thang` vai trò Cổng, `e2e-rtg`, `e2e-dieu-do`, `e2e-quan-ly`), và `e2e-doi-mat-khau` (vai trò Quản lý, mang cờ phải đổi mật khẩu). Test lưu mật khẩu mới cho `e2e-doi-mat-khau`, nên trước mỗi lần chạy phải tạo lại các tài khoản bằng `dc exec django python manage.py reset_e2e_accounts` (xóa rồi tạo, chỉ chạy khi `DEBUG=True`; thiếu biến hoặc mật khẩu ngắn hơn `PASSWORD_MIN_LENGTH` thì báo lỗi). Vừa thêm biến vào `.envs/.local/.django` thì chạy `dc up -d django` trước để container nhận biến mới. `bash scripts/check.sh e2e` tự chạy lệnh này; chạy `dc run --rm e2e` bằng tay thì chạy lệnh này trước. Dịch vụ `e2e` đọc `.envs/.local/.django` để lấy `MIS_E2E_PASSWORD`; test khóa tạm dùng tên đăng nhập ngẫu nhiên nên không khóa tài khoản nào. Mỗi lần chạy có vài lần đăng nhập sai từ cùng một IP (container `frontend`), nên chạy lại `e2e/login.spec.ts` ngay sau lần trước thì file test đó tự chờ cho đủ một phút (in `Chờ n giây…`) để không chạm ngưỡng 10 lần sai mỗi phút theo IP. allauth còn giới hạn tổng số lần đăng nhập (đúng hay sai) theo IP: mặc định 30 lần mỗi phút, mà mỗi lượt e2e đã có khoảng 27 lần, nên `config/settings/local.py` nới lên 300 lần mỗi phút (chỉ ở local; production giữ mặc định 30). `e2e/shell.spec.ts` vẫn chỉ đăng nhập mỗi vai trò một lần rồi dùng lại phiên; test mới nên làm tương tự thay vì đăng nhập lại ở từng test.

## Sinh lại client API cho frontend

SPA chỉ gọi API qua client sinh từ OpenAPI (`frontend/src/client/`, không sửa tay). Sau khi đổi endpoint hay schema ở backend:

```bash
dc run --rm django python manage.py export_openapi_schema --api config.api.api --indent 2 --sorted --output frontend/openapi/internal.json
dc run --rm frontend npm run gen:client
```

Commit cả `frontend/openapi/internal.json` lẫn `frontend/src/client/`. Chạy lại hai lệnh trên khi không đổi gì thì `git diff` phải rỗng.

## Kiểm tra trước khi commit

Luật kiến trúc được kiểm tự động bằng một script. Máy local và GitHub Actions (`.github/workflows/ci.yml`) chạy cùng các lệnh này. Chạy từ gốc repo (Windows: dùng Git Bash), khi stack đang chạy (`dc up -d`):

```bash
bash scripts/check.sh all
```

Script dừng ở lỗi đầu tiên; mọi bước qua thì in `XONG` và trả exit 0. Chạy riêng một phần: `bash scripts/check.sh backend` (hoặc `frontend`, `client`, `e2e`).

| Lệnh con | Bước | Luật được kiểm |
|---|---|---|
| `backend` | `makemigrations --check` | Model đổi thì phải có migration |
| | `lint-imports` | AD-2: trong mỗi app chỉ gọi xuống `api`/`schemas` → `services` → `rules` → `models`; `rules` không import django hay gói xây trên django (ninja, allauth…), kể cả gián tiếp; `api`, `schemas` không import `models`. `mis` không import `config`. AD-4, chỉ phần chiều mũi tên: module nào được import module nào (khai trong `[tool.importlinter]` của `pyproject.toml`) |
| | `pytest` | Toàn bộ test, gồm AD-29 (`mis/common/tests/test_architecture.py`: khóa ngoại giữa hai app chỉ trỏ xuôi mũi tên, kể cả khi trỏ tới `identity`), `mis/common/tests/test_import_contracts.py` (các hợp đồng import-linter vẫn bắt được vi phạm và cấu hình nhất quán), AD-18 (`mis/common/tests/test_permissions.py`: mỗi operation của API nội bộ có đúng một dòng ma trận quyền, gọi bằng phiên của cả 5 vai trò khớp ma trận) và schema `internal.json` khớp backend |
| `frontend` | `tsc -v` | TypeScript phải là 6.0.x |
| | `npm run lint` | ESLint, gồm AD-27: chỉ `src/features/landing/` được import `three`, `three/*`, `three-*`, `@react-three/*` (cả `import()` động và file `.js`/`.jsx`) |
| | `npm run build` | `tsc -b` và `vite build` qua |
| | `git diff` route tree | `frontend/src/routeTree.gen.ts` đúng như bản plugin TanStack Router vừa sinh khi build |
| | tự kiểm ESLint | ESLint phải chặn `three` ở vài file giả ngoài landing (import tĩnh, đường dẫn con, `import()`, file `.jsx`) và cho phép trong `src/features/landing/`, để luật không bị tắt hay thu hẹp mà không ai biết |
| `client` | export schema, `gen:client`, `git diff` | `frontend/openapi/` và `frontend/src/client/` đúng như bản sinh lại từ backend |
| `e2e` | chờ migrate, `reset_e2e_accounts`, `dc run --rm e2e` | Tạo lại tài khoản e2e, rồi chạy luồng chính qua Playwright; trên CI (biến `CI` được chuyển vào container) `test.only` bị cấm |

import-linter chỉ thấy chiều import. Phần còn lại của AD-4 ("chỉ gọi hàm `services` hoặc hàm truy vấn công khai của module kia, không đọc ORM của module khác") không kiểm tự động, để code review.

Luật chỉ áp cho code chạy thật: import-linter bỏ qua import trong `tests/`, `conftest.py`, `migrations/`. `frontend`, `client` và `e2e` tự chạy `npm ci` khi `package-lock.json` đổi, rồi khởi động lại dịch vụ `frontend` nếu nó đang chạy (để Vite nạp thư viện mới).

Lỗi thường gặp:

- **Hợp đồng import-linter `BROKEN`**: tên hợp đồng nêu luật bị phá (vd. `AD-4: mũi tên module, bảo vệ yard`), bên dưới là dòng import vi phạm và cách sửa. Sửa code cho đúng chiều: chuyển lời gọi về module được phép gọi, hoặc để module phía trên điều phối. Chỉ sửa `allowed_importers` khi kiến trúc AD-4 đã đổi, vì test AD-29 cũng đọc bảng này.
- **`test_cross_app_relations_follow_arrows` fail**: thông báo nêu model và field có khóa ngoại ngược mũi tên. Thay khóa ngoại bằng `<tên>_id` bigint trơn (không FK) kèm mã nghiệp vụ (AD-29).
- **`test_permissions.py` báo "Operation chưa có dòng trong ma trận quyền", thiếu cách gọi trong `REAL_CALLS`, hoặc `test_current_rows` fail**: mỗi API nội bộ mới phải sửa đủ ba chỗ: (1) một dòng trong `PERMISSIONS` (`mis/common/permissions.py`, theo cột vai trò ở PRD §6); (2) một mục trong `REAL_CALLS` (`mis/common/tests/test_permissions.py`) để test gọi nó bằng phiên của cả 5 vai trò; (3) dòng đó trong `test_current_rows` (cùng file). Endpoint phải khai `operation_id` và không đặt `auth=`: mọi API nội bộ đi qua `PermissionAuth` mặc định của API (đặt `auth=`, kể cả `auth=None` hay `PermissionAuth(csrf=False)`, là lỗi cấu hình). API công khai khai `PUBLIC` trong ma trận và chỉ nhận GET/HEAD/OPTIONS.
- **`makemigrations --check` fail**: chạy `dc run --rm django python manage.py makemigrations` rồi commit file migration.
- **ESLint báo `no-restricted-imports` hoặc `no-restricted-syntax` về `three`**: chuyển phần 3D vào `src/features/landing/`.
- **`TypeScript phải là 6.0.x`**: chạy `dc run --rm frontend npm install --save-exact typescript@6.0.3` (lệnh này cập nhật cả `package.json` lẫn `package-lock.json`; không lên 7), rồi chạy lại script. Chỉ sửa `package.json` thì không đủ, vì `npm ci` cài theo lockfile.
- **Bước route tree báo `frontend/src/routeTree.gen.ts` lệch**: đã thêm, đổi hoặc xóa route trong `src/routes/` mà chưa commit route tree mới. Build vừa sinh lại file; xem `git diff` rồi `git add frontend/src/routeTree.gen.ts`.
- **Bước `client` báo file lệch**: script đã sinh lại các file được liệt kê. Xem bằng `git diff`; nếu đúng là thay đổi API bạn vừa làm thì `git add frontend/openapi frontend/src/client` rồi chạy lại. Bước này so với index của git (không phải commit cuối), nên cần `git add` file sinh ra trước khi chạy.
- **E2E chờ quá 120 giây**: stack chưa lên hẳn hoặc đang `npm ci`; xem `dc logs frontend django`.
- **Windows báo `$'\r': command not found`**: `scripts/check.sh` bị đổi sang CRLF. `.gitattributes` ép `*.sh` dùng LF; checkout lại file (`git checkout -- scripts/check.sh`).

## Cấu trúc

```text
config/            settings (base/local/production/test), urls, NinjaAPI nội bộ (config/api.py)
mis/               các Django app: common, audit, identity, catalog, containers,
                   yard, gate, operations, optimization, reporting
                   mỗi app: api.py, schemas.py, services.py, rules/, models.py, tests/
compose/           Dockerfile và script khởi động của từng dịch vụ
scripts/check.sh   kiểm tra trước khi commit, CI gọi cùng script
frontend/          SPA React + TypeScript (Vite, TanStack Router/Query, Tailwind, shadcn/ui)
  openapi/         schema OpenAPI xuất từ Django
  src/client/      client sinh tự động
  src/lib/         lớp vỏ dùng chung (i18n, định dạng giờ, gọi allauth, chuyển lỗi…)
  src/components/ui/  nút, ô nhập dùng chung (token màu, chữ, bo góc ở src/index.css)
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
