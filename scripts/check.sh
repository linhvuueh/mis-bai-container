#!/usr/bin/env bash
# Kiểm luật kiến trúc và test, dùng chung cho máy local và GitHub Actions
# (.github/workflows/ci.yml chỉ gọi script này). Xem README, mục "Kiểm tra trước khi commit".
#
#   bash scripts/check.sh backend    migration, import-linter (AD-2, AD-4), pytest (gồm AD-29)
#   bash scripts/check.sh frontend   tsc 6.0.x, ESLint (gồm AD-27), test đơn vị, build, route tree,
#                                    tự kiểm luật three
#   bash scripts/check.sh client     schema OpenAPI (nội bộ, và snapshot API ngoài ext-v1.json) và
#                                    src/client đã commit khớp backend
#   bash scripts/check.sh e2e        dọn lệnh tác nghiệp của container e2e
#                                    (reset_e2e_work_orders), tạo lại tài khoản e2e
#                                    (reset_e2e_accounts), dọn thiết bị,
#                                    container import, chuyến và tài khoản do e2e tạo
#                                    (reset_e2e_equipment, reset_e2e_containers,
#                                    reset_e2e_vessel_visits, reset_e2e_created_accounts), đặt
#                                    container e2e (seed_e2e_containers), tạo làn cổng
#                                    (seed_lanes), khởi động lại
#                                    worker-tasks (luồng import thật) và worker-realtime,
#                                    Playwright, dọn lại các dữ liệu e2e đó
#   bash scripts/check.sh all        cả bốn, theo thứ tự trên
#
# Mọi lệnh Python/Node chạy qua docker compose, không cần cài trên máy. Dừng ở lỗi đầu tiên.

set -euo pipefail

# Git Bash trên Windows: không đổi tham số dạng đường dẫn khi gọi docker.
export MSYS_NO_PATHCONV=1

cd "$(dirname "$0")/.."

CLIENT_PATHS=(frontend/openapi frontend/src/client)

dc() {
  docker compose -f docker-compose.local.yml "$@"
}

step() {
  printf '\n==> %s\n' "$1"
}

fail() {
  printf '\nLỖI: %s\n' "$1" >&2
  exit 1
}

# Cài node_modules (named volume) khi package-lock.json đổi; cùng cách và cùng file
# đánh dấu với lệnh của dịch vụ `frontend` trong docker-compose.local.yml.
# Container trả 0 khi không cần cài, 3 khi vừa chạy npm ci.
ensure_node_modules() {
  step "Thư viện frontend: npm ci nếu package-lock.json đổi so với lần cài trước"
  local status=0
  dc run --rm -T --no-deps frontend sh -c '
    set -e
    lock_hash="$(sha256sum package-lock.json | cut -d " " -f 1)"
    if [ "$(cat node_modules/.package-lock.sha256 2>/dev/null)" = "$lock_hash" ]; then
      echo "Không đổi, bỏ qua npm ci."
      exit 0
    fi
    npm ci
    echo "$lock_hash" > node_modules/.package-lock.sha256
    exit 3
  ' || status=$?
  case "$status" in
    0) ;;
    3)
      # npm ci xóa rồi cài lại node_modules dưới chân Vite đang chạy; khởi động lại
      # để Vite nạp lại thư viện (lệnh của dịch vụ thấy dấu khớp nên không cài lại).
      if [[ -n "$(dc ps -q --status running frontend)" ]]; then
        echo "Khởi động lại dịch vụ frontend để Vite nạp thư viện vừa cài."
        dc restart frontend
      fi
      ;;
    *) fail "npm ci lỗi. Xem log ở trên (mạng, hoặc package-lock.json lệch package.json)." ;;
  esac
}

check_backend() {
  step "Backend 1/3: model và migration khớp nhau (makemigrations --check)"
  dc run --rm -T django python manage.py makemigrations --check --dry-run ||
    fail "Model đổi mà thiếu migration. Chạy: dc run --rm django python manage.py makemigrations, rồi commit file migration."

  step "Backend 2/3: luật import AD-2 (lớp trong app) và AD-4 (mũi tên module) bằng import-linter"
  dc run --rm -T django lint-imports ||
    fail "Có hợp đồng import-linter BROKEN (tên hợp đồng nêu luật bị phá, ngay dưới là import vi phạm và cách sửa)."

  step "Backend 3/3: pytest (gồm test khóa ngoại AD-29 và schema OpenAPI đã commit)"
  dc run --rm -T django pytest ||
    fail "pytest có test fail (xem tên test và thông báo ở trên)."
}

check_frontend() {
  ensure_node_modules

  step "Frontend 1/6: TypeScript phải là 6.0.x (AD-1)"
  local version
  version="$(dc run --rm -T --no-deps frontend ./node_modules/.bin/tsc -v | tr -d '\r')" ||
    fail "Không chạy được tsc."
  echo "$version"
  if [[ ! "$version" =~ ^Version\ 6\.0\.[0-9]+$ ]]; then
    fail "TypeScript phải là 6.0.x (AD-1), đang là '$version'. Chạy: dc run --rm frontend npm install --save-exact typescript@6.0.3 (cập nhật cả package-lock.json), rồi chạy lại."
  fi

  step "Frontend 2/6: ESLint (gồm luật AD-27: chỉ import three trong src/features/landing/)"
  dc run --rm -T --no-deps frontend npm run lint ||
    fail "ESLint báo lỗi (tên luật ở cuối mỗi dòng)."

  step "Frontend 3/6: test đơn vị (npm test: node --test tests/unit, hàm thuần của src/lib)"
  dc run --rm -T --no-deps frontend npm test ||
    fail "Test đơn vị frontend fail (tên test và giá trị mong đợi ở trên)."

  step "Frontend 4/6: build (tsc -b && vite build)"
  dc run --rm -T --no-deps frontend npm run build ||
    fail "Build lỗi (lỗi kiểu TypeScript hoặc lỗi Vite ở trên)."

  step "Frontend 5/6: src/routeTree.gen.ts đã commit khớp bản build vừa sinh (so với index)"
  git update-index -q --refresh
  # git diff so nội dung đã chuẩn hóa xuống dòng: khác biệt chỉ do CRLF trên Windows không tính.
  git -c core.safecrlf=false --no-pager diff --exit-code --stat -- frontend/src/routeTree.gen.ts ||
    fail "frontend/src/routeTree.gen.ts đã commit lệch các route trong src/routes/ (plugin TanStack Router vừa sinh lại khi build). Xem git diff, rồi git add frontend/src/routeTree.gen.ts."

  step "Frontend 6/6: tự kiểm luật AD-27: ESLint chặn three ngoài src/features/landing/, cho phép trong đó"
  local probe expect file code output status
  for probe in \
    "chặn|src/features/yard/__probe.tsx|import 'three'" \
    "chặn|src/routes/__probe.tsx|import 'three/addons/x.js'" \
    "chặn|src/routes/__probe.tsx|export const load = () => import('three')" \
    "chặn|src/routes/__probe.jsx|import 'three'" \
    "cho phép|src/features/landing/__probe.tsx|import 'three'"; do
    IFS='|' read -r expect file code <<<"$probe"
    status=0
    output="$(printf '%s\n' "$code" |
      dc run --rm -T --no-deps frontend ./node_modules/.bin/eslint --stdin --stdin-filename "$file" 2>&1)" ||
      status=$?
    if [[ "$expect" == "chặn" ]]; then
      # ESLint trả 1 khi có lỗi lint; 0 là luật không chạy, 2 là cấu hình hỏng.
      if [[ "$status" -ne 1 || "$output" != *AD-27* ]]; then
        printf '%s\n' "$output"
        fail "ESLint không chặn \"$code\" ở $file (exit $status). Luật AD-27 trong frontend/eslint.config.js đã bị gỡ, tắt hoặc thu hẹp."
      fi
    elif [[ "$status" -ne 0 ]]; then
      printf '%s\n' "$output"
      fail "ESLint báo lỗi \"$code\" ở $file (exit $status), nhưng src/features/landing/ phải được import three."
    fi
    echo "Đúng ($expect): $file :: $code"
  done
}

check_client() {
  ensure_node_modules

  step "Client 1/3: xuất schema OpenAPI từ backend vào frontend/openapi/internal.json và ext-v1.json (snapshot hợp đồng API ngoài, không sinh client)"
  dc run --rm -T django python manage.py export_openapi_schema --api config.api.api --indent 2 --sorted --output frontend/openapi/internal.json ||
    fail "Không xuất được schema OpenAPI."
  dc run --rm -T django python manage.py export_openapi_schema --api config.api_ext.ext_api --indent 2 --sorted --output frontend/openapi/ext-v1.json ||
    fail "Không xuất được schema OpenAPI của API ngoài."

  step "Client 2/3: sinh lại client (npm run gen:client)"
  dc run --rm -T --no-deps frontend npm run gen:client ||
    fail "Không sinh được client."

  step "Client 3/3: schema và client vừa sinh phải trùng bản trong git (so với index)"
  local untracked
  untracked="$(git ls-files --others --exclude-standard -- "${CLIENT_PATHS[@]}")"
  # core.safecrlf=false: bỏ cảnh báo "LF will be replaced by CRLF" trên Windows.
  if ! git -c core.safecrlf=false --no-pager diff --exit-code --name-status -- "${CLIENT_PATHS[@]}" ||
    [[ -n "$untracked" ]]; then
    if [[ -n "$untracked" ]]; then
      printf '%s\n' "$untracked" | sed 's/^/?? (file mới)\t/'
    fi
    fail "Schema hoặc client đã commit lệch backend (các file liệt kê ở trên vừa được sinh lại). Kiểm lại thay đổi bằng git diff, rồi git add hai thư mục frontend/openapi và frontend/src/client."
  fi
  # Nội dung đã trùng index; chỉ làm mới thông tin stat trong index, không ghi file nào.
  # (update-index không nhận thư mục làm tham số nên làm mới cả index.)
  git update-index -q --refresh
  echo "Khớp."
}

check_e2e() {
  ensure_node_modules

  step "E2E 1/3: bật django, chờ /start chạy xong, dọn lệnh tác nghiệp e2e (reset_e2e_work_orders), dọn giao dịch cổng e2e (reset_e2e_gate_transactions), tạo lại tài khoản e2e (reset_e2e_accounts), dọn thiết bị, container import, chuyến và tài khoản do e2e tạo (reset_e2e_equipment, reset_e2e_containers, reset_e2e_vessel_visits, reset_e2e_created_accounts), đặt container e2e (seed_e2e_containers), tạo làn cổng (seed_lanes), khởi động lại worker-tasks và worker-realtime"
  # Bước đặt mật khẩu mới đổi trạng thái tài khoản e2e-doi-mat-khau, nên mỗi lần chạy
  # xóa rồi tạo lại các tài khoản e2e. `up -d` dựng lại container nếu .envs/.local/.django
  # đổi (để có MIS_E2E_PASSWORD). Script /start chạy migrate, createcachetable,
  # ensure_root_admin rồi mới bật máy chủ dev, nên chờ máy chủ trả lời HTTP: tạo tài khoản
  # e2e sớm hơn (CSDL mới, như trên CI) thì e2e-dieu-do (Điều độ/Quản trị) có trước và
  # ensure_root_admin không tạo tài khoản gốc nữa.
  dc up -d django
  local deadline=$((SECONDS + 120))
  until dc exec -T django python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/meta', timeout=3)" >/dev/null 2>&1; do
    if ((SECONDS >= deadline)); then
      fail "Máy chủ django chưa trả lời /api/meta sau 120 giây: /start chưa chạy xong migrate và ensure_root_admin (xem dc logs django)."
    fi
    sleep 2
  done
  # Lệnh tác nghiệp (story 4.3) trỏ tới container và thiết bị bằng PROTECT, giữ claim
  # RESERVED và đánh dấu lấy đi trên claim nguồn: dọn lệnh của container e2e trước mọi
  # lệnh dọn khác (giao dịch cổng, thiết bị, container).
  dc exec -T django python manage.py reset_e2e_work_orders ||
    fail "Không dọn được lệnh tác nghiệp e2e (manage.py reset_e2e_work_orders, xem lỗi ở trên)."
  # Test của K1/K2 đăng ký giao dịch thật bằng e2e-khach-hang. GateTransaction giữ doanh
  # nghiệp, người đăng ký và lượt container bằng PROTECT: dọn trước khi tạo lại tài khoản
  # e2e và trước các lệnh dọn container.
  dc exec -T django python manage.py reset_e2e_gate_transactions ||
    fail "Không dọn được giao dịch cổng e2e (manage.py reset_e2e_gate_transactions, xem lỗi ở trên)."
  dc exec -T django python manage.py reset_e2e_accounts ||
    fail "Không tạo lại được tài khoản e2e. Kiểm MIS_E2E_PASSWORD trong .envs/.local/.django (xem file .example; ít nhất PASSWORD_MIN_LENGTH ký tự)."
  # API không xóa được thiết bị hay chuyến: test của D10 thêm thiết bị E2E-…, test của D4 thêm
  # chuyến "E2E …" vào CSDL dev thật. Xóa phần còn sót của lần chạy trước (lần đó bị ngắt giữa
  # chừng) trước khi chạy.
  dc exec -T django python manage.py reset_e2e_equipment ||
    fail "Không dọn được thiết bị e2e (manage.py reset_e2e_equipment, xem lỗi ở trên)."
  # Test import container của D8 nhập lượt EXPECTED mã chủ EZI (có thể gắn chuyến "E2E …"):
  # dọn trước chuyến vì Container trỏ tới chuyến bằng PROTECT.
  dc exec -T django python manage.py reset_e2e_containers ||
    fail "Không dọn được container import e2e (manage.py reset_e2e_containers, xem lỗi ở trên)."
  dc exec -T django python manage.py reset_e2e_vessel_visits ||
    fail "Không dọn được chuyến e2e (manage.py reset_e2e_vessel_visits, xem lỗi ở trên)."
  # Test của màn Tài khoản tạo tài khoản nhân viên và Khách hàng (tên ngẫu nhiên) mà API không
  # xóa được: xóa các tài khoản do tài khoản e2e cố định tạo (theo nhật ký) của lần chạy trước.
  dc exec -T django python manage.py reset_e2e_created_accounts ||
    fail "Không dọn được tài khoản do e2e tạo (manage.py reset_e2e_created_accounts, xem lỗi ở trên)."
  # Container e2e cố định (EZEU 000001 6 có hai lượt, EZEU 000002 1 bị giữ) cho test API thật
  # của D2 và D7: CSDL e2e (và CI) không chạy seed_demo. OperationEvent không xóa được nên
  # lệnh chỉ tạo phần còn thiếu, không xóa gì, và không cần dọn sau Playwright.
  dc exec -T django python manage.py seed_e2e_containers ||
    fail "Không đặt được container e2e (manage.py seed_e2e_containers, xem lỗi ở trên)."
  # 8 làn cổng IN-1…IN-4, OUT-1…OUT-4 (story 5.1): v1 không có API sửa làn và CSDL e2e (cả
  # CI) không chạy seed_demo. Lệnh chỉ tạo làn còn thiếu, không xóa gì.
  dc exec -T django python manage.py seed_lanes ||
    fail "Không tạo được làn cổng (manage.py seed_lanes, xem lỗi ở trên)."
  # Luồng import thật của D8 (e2e/import.spec.ts) cần worker-tasks chạy các task kiểm và ghi;
  # worker-realtime (story 5.2 phần B) áp dụng job tối ưu, và /api/health chỉ trả 200 khi cả hai
  # còn ghi heartbeat. Worker nạp code một lần lúc khởi động (không tự nạp lại như máy chủ dev),
  # nên khởi động lại để chạy đúng code đang kiểm; CSDL đã migrate xong (django vừa trả lời
  # /api/meta). Chờ /api/health 200 (heartbeat của hai worker còn tươi) trước Playwright.
  dc up -d worker-tasks worker-realtime
  dc restart worker-tasks worker-realtime
  deadline=$((SECONDS + 120))
  until dc exec -T django python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health', timeout=3)" >/dev/null 2>&1; do
    if ((SECONDS >= deadline)); then
      fail "worker-tasks hoặc worker-realtime chưa ghi heartbeat sau 120 giây (/api/health chưa trả 200; xem dc logs worker-tasks worker-realtime)."
    fi
    sleep 2
  done
  # Vite dev biên dịch module lúc trình duyệt hỏi lần đầu. Bước `client` (chạy ngay trước
  # trong `all`) sinh lại frontend/src/client làm Vite bỏ cache và tải lại trang; khởi động lại
  # cũng vậy. Nếu 8 worker Playwright cùng tải hàng trăm module chưa biên dịch thì chuyển trang
  # sau đăng nhập vượt 5 giây, test fail ngẫu nhiên ở bước đăng nhập. Khởi động lại frontend
  # cho sạch trạng thái, rồi làm nóng mọi module (e2e/warm-vite.mjs) trước Playwright.
  dc up -d frontend
  dc restart frontend
  deadline=$((SECONDS + 180))
  until dc exec -T frontend node e2e/warm-vite.mjs; do
    if ((SECONDS >= deadline)); then
      fail "Không làm nóng được Vite sau 180 giây (node e2e/warm-vite.mjs trong dịch vụ frontend; xem dc logs frontend)."
    fi
    sleep 3
  done

  step "E2E 2/3: Playwright (dịch vụ e2e; tự bật frontend, django, postgres nếu chưa chạy)"
  # Chuyển biến CI vào container để `forbidOnly: !!process.env.CI` có hiệu lực trên CI
  # (test.only bị cấm); ở máy local CI rỗng, `!!""` là false. Test fail vẫn đi tiếp bước dọn
  # (thiết bị, giao dịch cổng, container import, chuyến, tài khoản do e2e tạo), rồi mới báo lỗi.
  local e2e_status=0
  dc run --rm -T -e CI="${CI:-}" e2e || e2e_status=$?

  step "E2E 3/3: dọn thiết bị, giao dịch cổng, container import, chuyến và tài khoản do e2e tạo sau Playwright (reset_e2e_equipment, reset_e2e_gate_transactions, reset_e2e_containers, reset_e2e_vessel_visits, reset_e2e_created_accounts, kể cả khi test fail)"
  # Chạy cả năm lệnh dọn dù có lệnh lỗi; ghi lại lệnh nào lỗi để báo sau. Giao dịch cổng
  # trước container (PROTECT).
  local cleanup_failed=()
  dc exec -T django python manage.py reset_e2e_equipment || cleanup_failed+=("thiết bị e2e (manage.py reset_e2e_equipment)")
  dc exec -T django python manage.py reset_e2e_gate_transactions || cleanup_failed+=("giao dịch cổng e2e (manage.py reset_e2e_gate_transactions)")
  dc exec -T django python manage.py reset_e2e_containers || cleanup_failed+=("container import e2e (manage.py reset_e2e_containers)")
  dc exec -T django python manage.py reset_e2e_vessel_visits || cleanup_failed+=("chuyến e2e (manage.py reset_e2e_vessel_visits)")
  dc exec -T django python manage.py reset_e2e_created_accounts || cleanup_failed+=("tài khoản do e2e tạo (manage.py reset_e2e_created_accounts)")
  local cleanup_message=""
  if ((${#cleanup_failed[@]} > 0)); then
    local joined
    joined="$(printf '%s, ' "${cleanup_failed[@]}")"
    cleanup_message="không dọn được ${joined%, } (xem lỗi ở trên)"
  fi

  if ((e2e_status != 0)); then
    if [[ -n "$cleanup_message" ]]; then
      echo "Thêm nữa: ${cleanup_message}." >&2
    fi
    fail "Test e2e fail (tên test ở trên; trace của test fail nằm trong frontend/test-results/)."
  fi
  if [[ -n "$cleanup_message" ]]; then
    fail "Sau Playwright, ${cleanup_message}."
  fi
}

usage() {
  echo "Dùng: bash scripts/check.sh {backend|frontend|client|e2e|all}" >&2
  exit 2
}

[[ $# -eq 1 ]] || usage

case "$1" in
  backend) check_backend ;;
  frontend) check_frontend ;;
  client) check_client ;;
  e2e) check_e2e ;;
  all)
    check_backend
    check_frontend
    check_client
    check_e2e
    ;;
  *) usage ;;
esac

printf '\nXONG: bước "%s" đều qua.\n' "$1"
