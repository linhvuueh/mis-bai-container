# Quét bảo mật và kiểm lại trên production (story 10.3)

Ngày quét: 18/12/2026 (UTC). Lệnh: `bash scripts/security_scan.sh` (xem đầu script). Báo cáo
JSON thô nằm trong `docs/security/raw/` (gitignore, không commit); file này là bản tóm tắt
và quyết định.

| Công cụ | Phiên bản | Phạm vi |
|---|---|---|
| pip-audit | 2.10.1 (image `ghcr.io/astral-sh/uv:python3.14-bookworm-slim`) | Thư viện Python production: `uv export --frozen --no-dev` từ `uv.lock`, `--no-deps --disable-pip` |
| npm audit | npm 11.20.0 (image `node:26-bookworm-slim`) | Thư viện frontend production: `--package-lock-only --omit=dev` |
| trivy fs `--scanners secret` | 0.77.0 | Bí mật trong cây mã nguồn của repo, bỏ qua `.envs/` (env thật, gitignored), `.prod-backups/`, `.prod-status/`, `.git`, `frontend/dist`, `node_modules`, `.venv`, `docs/security/raw` (`bash scripts/security_scan.sh secrets`) |
| trivy | 0.77.0 (image `aquasec/trivy:0.77.0`) | 5 image của stack `mis_prod`: `mis_prod_django`, `mis_prod_postgres`, `mis_prod_spa`, `mis_prod_traefik`, `cloudflare/cloudflared:2026.12.2`; chỉ HIGH, CRITICAL, chỉ lỗi đã có bản vá (`--ignore-unfixed`) |

Quy tắc xử lý (spec 10.3): phát hiện HIGH/CRITICAL được sửa nếu sửa rẻ (nâng bản patch/minor,
không phá test); còn lại ghi lý do chấp nhận.

## Kết quả

| Nguồn | Lần đầu | Sau khi sửa |
|---|---|---|
| pip-audit | 7 lỗ hổng, đều ở Django 6.0.10 | 0 |
| npm audit (production) | 1 critical, 4 moderate | 1 critical, 4 moderate (chấp nhận, xem dưới) |
| trivy `mis_prod_django` | 1 CRITICAL, 16 HIGH | 0 CRITICAL, 1 HIGH (chấp nhận) |
| trivy `mis_prod_postgres` | 1 CRITICAL, 32 HIGH | như cũ (chấp nhận, xem dưới) |
| trivy `mis_prod_spa` | 23 HIGH | 0 |
| trivy `mis_prod_traefik` | 23 HIGH | 0 |
| trivy `cloudflared:2026.12.2` | 0 | 0 |
| trivy fs, bí mật trong mã nguồn (19/12/2026) | 0 | 0 (đã thử bộ quét bằng một khóa AWS giả trong thư mục tạm: phát hiện đúng, nên 0 là kết quả thật) |

## Đã sửa

| Phát hiện | Sửa |
|---|---|
| Django 6.0.10: CVE-2026-132092 (CRITICAL theo trivy, SQL injection qua lookup `range`/`in`), CVE-2026-124827, CVE-2026-132809, CVE-2026-115868, CVE-2026-127929, CVE-2026-119642, CVE-2026-125673 | Nâng `django==6.0.11` (bản patch) trong `pyproject.toml`, `uv.lock`. Stack production đã build lại và chạy 6.0.11. Stack dev dùng lại image cũ tới lần build sau (không đụng stack dev trong story này) |
| Gói Debian 12 trong `mis_prod_django`: `libpam*` (CVE-2025-6020), `login`/`passwd` (CVE-2026-150246), `util-linux` và thư viện đi kèm (CVE-2026-53613) | `apt-get upgrade -y` trong stage chạy của `compose/production/django/Dockerfile` (chỉ production; bản dev dùng `compose/local/django/Dockerfile`) |
| Gói Alpine trong `mis_prod_spa`, `mis_prod_traefik`: OpenSSL `libcrypto3`/`libssl3`, `busybox`, `libxml2`, `libxslt` | `apk upgrade --no-cache` trong `compose/production/spa/Dockerfile` và `compose/production/traefik/Dockerfile` |
| Thư viện Go trong binary Traefik v3.7.16: `go-jose/v4`, `klauspost/compress`, `golang.org/x/net`, Go stdlib 1.26.10 | Nâng `traefik:v3.7.16` lên `v3.7.23` (bản patch); kiểm lại header, định tuyến bên dưới vẫn đạt |

## Chấp nhận, kèm lý do

| Phát hiện | Mức | Lý do chấp nhận | Khi nào xem lại |
|---|---|---|---|
| `cross-spawn` 7.0.6 (GHSA-ghv9-86vm-4v8m, GHSA-m6qr-m48x-3xhh, GHSA-w3gc-668g-rf8f), kéo vào qua `execa` của gói `shadcn` | critical (npm) | Cả ba lỗi chỉ xảy ra khi Node chạy tiến trình con **trên Windows**. `cross-spawn` chỉ dùng trong lúc build/CLI (`shadcn` là công cụ sinh component, nằm nhầm trong `dependencies`); image production `mis_prod_spa` chỉ có file tĩnh trên nginx, không có Node, không có `node_modules`. Build SPA chạy trong container Linux. Sửa cần đổi `package-lock.json`, kéo theo cài lại `node_modules` của container frontend dev đang chạy (không đụng stack dev trong story này) | Sau buổi bảo vệ: chuyển `shadcn` sang `devDependencies` và nâng `shadcn` 4.24.1, `npm audit fix` |
| `minimatch`, `ts-morph`, `@ts-morph/common`, `shadcn` | moderate (npm) | Cùng chuỗi phụ thuộc của CLI `shadcn` ở trên: không có trong bản chạy production. Dưới ngưỡng HIGH | Cùng lúc với dòng trên |
| `setuptools` 70.3.0 trong `mis_prod_django` (CVE-2025-47273) | HIGH | Không phải gói app cài: trivy thấy siêu dữ liệu `setuptools` mà `pip` bundle trong `ensurepip` của image Python gốc. Lỗi nằm ở `PackageIndex` (tải gói khi cài đặt); container production không cài gói lúc chạy | Khi image `python:3.14-slim-bookworm` cập nhật pip |
| `gosu` trong `mis_prod_postgres`: Go stdlib 1.24.6 (CVE-2025-68121 CRITICAL và 30 HIGH) | CRITICAL/HIGH | `gosu` chỉ chạy một lần lúc container khởi động để đổi từ root sang user `postgres`; không mở mạng, không đọc dữ liệu ngoài, nên các lỗi của `net/http`, `crypto/x509`, bộ phân tích… trong stdlib không có đường vào. Image gốc `postgres:18` mới nhất (18.7, build 16/12/2026) vẫn mang bản `gosu` này, nên chưa có bản sửa để nâng. `postgres` không publish cổng nào, chỉ trong mạng compose | Khi Docker Official Image `postgres:18` build lại `gosu`: `docker pull postgres:18` rồi build lại |
| `login.defs`, `passwd` trong `mis_prod_postgres` (CVE-2026-150246) | HIGH | Lỗi của bộ công cụ tài khoản hệ thống (shadow-utils), chỉ khai thác được khi đã có shell trong container. Dockerfile `compose/production/postgres/Dockerfile` dùng chung với stack dev (image `mis_production_postgres`), spec 10.1/10.3 không cho sửa; image gốc mới nhất cũng chưa có bản vá | Cùng lúc với dòng trên |

## Kiểm lại trên production

Chạy qua cửa kiểm trên máy `http://127.0.0.1:8090` (cùng Traefik và cùng middleware với
cửa tunnel), sau khi build lại với các bản sửa ở trên. Tất cả **đạt**:

| Kiểm | Kết quả |
|---|---|
| Header bảo mật (`/`, `/bai`, `/api/health`) | Đủ 7 header (HSTS, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`, CSP), mỗi header đúng một lần |
| Django admin | `GET /admin/` và `GET /<DJANGO_ADMIN_URL>` (đường admin thật trong env production) trả trang SPA (200, cùng nội dung với `/`), không tới django |
| Khóa tạm sau 5 lần đăng nhập sai (NFR-15) | Tên đăng nhập ngẫu nhiên không tồn tại: lần 1–5 trả 400 (sai thông tin), lần 6 trả 400 `too_many_login_attempts`. Không khóa tài khoản thật nào |
| API ngoài với key sai | `GET /api/ext/v1/ai/ping`, `/ai/container-visits`, `/unity/ping` với `Authorization: Bearer <key sai>`: 401, thân 160 byte (thông báo lỗi), không có dữ liệu; không có key: 401 |

Phần còn lại của NFR-15 đã kiểm ở các story trước: ma trận quyền (`mis/common/tests/test_permissions.py`)
và các test theo doanh nghiệp/vai trò trong `mis/*/tests` (chạy bằng `bash scripts/check.sh backend`);
kiểm lại ở đây không thử lại "sửa mã trên URL" trên production. Giới hạn
tần suất theo API key (AD-16) có test của story 7.1
(`mis/common/tests/test_ext_api.py::test_exceeding_the_rate_limit_is_429_and_other_keys_are_not_affected`).
Kiểm lại ở đây không gửi đủ số request để chạm giới hạn tần suất trên production.

## Giới hạn của lần quét và kiểm lại

- **Ngưỡng trivy:** chỉ HIGH và CRITICAL, và `--ignore-unfixed` (bỏ lỗi chưa có bản vá).
  Phát hiện MEDIUM trở xuống và lỗi chưa có bản vá không được xem xét ở đây.
- **Kiểm lại trên production không thử:** giới hạn tần suất theo API key (chỉ thử key sai
  trả 401) và "sửa mã trên URL không lộ dữ liệu doanh nghiệp khác" (chỉ có test tự động sẵn
  có ở trên). Khôi phục thử chạy trên chính laptop và chính stack `mis_prod`, không phải
  trên máy mới (README).
- **Log không chứa dữ liệu cá nhân:** không có kiểm tự động; dựa vào thiết kế (không access
  log, log JSON một dòng chỉ ghi id và `correlation_id`).
- **Chạy lại trong vòng 1 phút** có thể chạm giới hạn 10 lần đăng nhập sai/phút theo IP
  (cửa local luôn là 127.0.0.1), làm kiểm khóa tạm báo không đạt giả. Đợi 1 phút rồi chạy lại.
- **Bản vá hệ điều hành trong image:** lớp `apt-get upgrade`/`apk upgrade` được Docker cache,
  nên build lại bình thường không lấy bản vá mới. Trước khi quét lại, build không cache:
  `docker compose -p mis_prod -f docker-compose.production.yml build --pull --no-cache`, rồi
  `bash scripts/prod_tunnel.sh up`.

## Không làm (lệch NFR-15, có chủ đích)

OWASP ZAP baseline không nằm trong phạm vi đã chốt cho Epic 10 (spec 10.3): không chạy. Thay
bằng các kiểm lại có chủ đích ở trên. Ghi ở README và ARCHITECTURE-SPINE ("Lệch PRD có chủ
đích").
