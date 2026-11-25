#!/usr/bin/env bash
# Kiểm thử tải tra cứu container (NFR-01; story 2.9): k6 chạy loadtest/tra-cuu-container.js
# với 10 người dùng đồng thời trên dữ liệu `seed_demo` quy mô 1.0. Không nằm trong
# `check.sh all` hay CI. Xem README, mục "Kiểm thử tải".
#
#   bash scripts/loadtest.sh
#
# CSDL đang dùng hằng ngày không bị đụng tới: script đo trên một CSDL riêng
# (MIS_LOADTEST_DB, mặc định mis_loadtest) cùng máy chủ postgres của compose.
# 1. Chưa có CSDL thì tạo; luôn chạy migrate, createcachetable, ensure_root_admin.
# 2. CSDL chưa có container nào thì chạy seed_demo (khoảng 75 giây); đã có thì dùng lại.
# 3. Bật một máy chủ django riêng (gunicorn, MIS_LOADTEST_WORKERS worker, mặc định 4) nối
#    CSDL đó, không mở cổng ra máy host; chờ /api/meta trả lời.
# 4. Chạy image grafana/k6 (phiên bản cố định, không cài exe lên máy) trên cùng mạng
#    compose, gọi máy chủ đó theo tên container; header Host là localhost vì ALLOWED_HOSTS
#    của settings local không có tên container.
# 5. In tóm tắt của k6 (p95, p99, số request, đạt hay không), dừng máy chủ riêng. Mã thoát
#    là mã của k6: 0 khi mọi threshold đạt, 99 khi có threshold trượt, 108 khi k6 dừng sớm
#    (thiếu biến, đăng nhập lỗi). Lỗi ở các bước trước k6 thoát mã 1.
#
# Biến tùy chọn: MIS_LOADTEST_DB, MIS_LOADTEST_WORKERS, VUS (mặc định 10), DURATION
# (mặc định 60s). Muốn seed lại từ đầu: xóa CSDL đo rồi chạy lại script:
#   docker compose -f docker-compose.local.yml exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" dropdb --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" --username="$POSTGRES_USER" mis_loadtest'

set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck source=scripts/_postgres.sh
source scripts/_postgres.sh

K6_IMAGE="grafana/k6:1.8.2"
LOADTEST_DB="${MIS_LOADTEST_DB:-mis_loadtest}"
WORKERS="${MIS_LOADTEST_WORKERS:-4}"
SERVER="mis-loadtest-django"
SCRIPT="loadtest/tra-cuu-container.js"

step() {
  printf '\n==> %s\n' "$1"
}

if [[ ! "$LOADTEST_DB" =~ ^[a-z_][a-z0-9_]{0,62}$ ]]; then
  fail "Tên CSDL '$LOADTEST_DB' không hợp lệ: chỉ gồm chữ thường không dấu, số, gạch dưới."
fi
# Lệnh xóa CSDL đo, in nguyên văn: biến POSTGRES_* được đọc trong container postgres.
# shellcheck disable=SC2016
DROP_COMMAND='docker compose -f docker-compose.local.yml exec -T postgres sh -c '\''PGPASSWORD="$POSTGRES_PASSWORD" dropdb --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" --username="$POSTGRES_USER" '"$LOADTEST_DB"\'
if [[ ! "$WORKERS" =~ ^[1-9][0-9]?$ ]]; then
  fail "MIS_LOADTEST_WORKERS phải là số nguyên 1-99, đang là '$WORKERS'."
fi

require_postgres
main_db="$(main_database)"
if [[ "$LOADTEST_DB" == "$main_db" ]]; then
  fail "MIS_LOADTEST_DB trùng CSDL đang dùng ($main_db). Chọn tên khác: script có thể seed vào CSDL này."
fi

# dc_loadtest <lệnh...>: chạy một lệnh trong một container django dùng một lần, nối CSDL đo.
dc_loadtest() {
  dc run --rm -T --no-deps -e POSTGRES_DB="$LOADTEST_DB" django "$@"
}

stop_server() {
  docker rm -f "$SERVER" >/dev/null 2>&1 || true
}
trap stop_server EXIT

step "1/5: CSDL '$LOADTEST_DB': tạo nếu chưa có, migrate"
exists="$(psql_query postgres "SELECT 1 FROM pg_database WHERE datname = '$LOADTEST_DB'")"
if [[ -z "$exists" ]]; then
  dc exec -T postgres sh -c '
    PGPASSWORD="$POSTGRES_PASSWORD" createdb --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" \
      --username="$POSTGRES_USER" --owner="$POSTGRES_USER" "$1"
  ' sh "$LOADTEST_DB"
  echo "Đã tạo CSDL '$LOADTEST_DB'."
fi
dc_loadtest sh -c 'python manage.py migrate --noinput && python manage.py createcachetable && python manage.py ensure_root_admin' ||
  fail "Không migrate được CSDL '$LOADTEST_DB' (xem lỗi ở trên)."

step "2/5: dữ liệu seed_demo quy mô 1.0"
containers="$(psql_query "$LOADTEST_DB" "SELECT count(*) FROM containers_container")"
if [[ "$containers" == "0" ]]; then
  echo "CSDL chưa có container: chạy seed_demo (khoảng 75 giây, không in gì tới khi xong)."
  dc_loadtest python manage.py seed_demo ||
    fail "seed_demo lỗi (xem ở trên). CSDL '$LOADTEST_DB' phải mới (chỉ có tài khoản gốc); xóa nó rồi chạy lại script: $DROP_COMMAND"
else
  echo "Đã có dữ liệu, dùng lại."
fi
psql_query "$LOADTEST_DB" "SELECT 'Container: ' || count(*) FILTER (WHERE stage = 'IN_YARD') || ' trong bãi, ' || count(*) FILTER (WHERE stage = 'DEPARTED') || ' lượt đã rời cảng, ' || count(*) || ' lượt; sự kiện vị trí: ' || (SELECT count(*) FROM audit_operationevent) FROM containers_container"

step "3/5: bật máy chủ đo (gunicorn, $WORKERS worker) nối CSDL '$LOADTEST_DB'"
stop_server
# Settings local như dịch vụ django (config/wsgi.py mặc định là settings production).
dc run -d --no-deps --name "$SERVER" -e POSTGRES_DB="$LOADTEST_DB" \
  -e DJANGO_SETTINGS_MODULE=config.settings.local django \
  gunicorn config.wsgi --bind 0.0.0.0:8000 --workers "$WORKERS" --chdir=/app >/dev/null
deadline=$((SECONDS + 120))
until docker exec "$SERVER" python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/meta', timeout=3)" >/dev/null 2>&1; do
  if ((SECONDS >= deadline)); then
    docker logs --tail 50 "$SERVER" >&2 || true
    fail "Máy chủ đo chưa trả lời /api/meta sau 120 giây (log ở trên)."
  fi
  sleep 2
done
network="$(docker inspect -f '{{range $name, $_ := .NetworkSettings.Networks}}{{$name}} {{end}}' "$SERVER" | awk '{print $1}')"
# printenv thoát 1 khi biến không có: `|| true` để câu báo thiếu ở dưới được in.
MIS_DEMO_PASSWORD="$(docker exec "$SERVER" printenv MIS_DEMO_PASSWORD | tr -d '\r' || true)"
export MIS_DEMO_PASSWORD
if [[ -z "$MIS_DEMO_PASSWORD" ]]; then
  fail "Thiếu MIS_DEMO_PASSWORD trong .envs/.local/.django (mật khẩu của tài khoản demo)."
fi
echo "Sẵn sàng: http://$SERVER:8000 trên mạng $network."

step "4/5: k6 ($K6_IMAGE): ${VUS:-10} VU, ${DURATION:-60s}"
k6_status=0
docker run --rm -i --network "$network" \
  -e BASE_URL="http://$SERVER:8000" \
  -e HOST_HEADER=localhost \
  -e MIS_DEMO_PASSWORD \
  -e VUS="${VUS:-10}" \
  -e DURATION="${DURATION:-60s}" \
  "$K6_IMAGE" run --quiet - <"$SCRIPT" || k6_status=$?

step "5/5: dừng máy chủ đo"
stop_server
if ((k6_status != 0)); then
  printf '\nLỖI: %s\n' "k6 thoát mã $k6_status (99: có threshold trượt; 108: k6 dừng sớm; xem tóm tắt ở trên)." >&2
  exit "$k6_status"
fi
printf '\nXONG: mọi threshold đạt. Ghi kết quả vào docs/loadtest/2-9-tra-cuu-container.md.\n'
