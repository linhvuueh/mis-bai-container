#!/usr/bin/env bash
# Chạy thử MIS với bộ tối ưu MIP thật của nhóm (SM-4; story 7.5): service `optimizer-mip`
# nhận và nộp job qua /api/ext/v1, kịch bản tools/optimizer_trial tạo đủ ba loại job.
# Không nằm trong `check.sh all` hay CI. Xem README, mục "Bộ tối ưu".
#
#   bash scripts/optimizer_trial.sh
#
# CSDL và kho ảnh đang dùng hằng ngày không bị đụng tới: script dùng một CSDL riêng
# (MIS_SM4_DB, mặc định mis_sm4, phải bắt đầu bằng mis_sm4) cùng máy chủ postgres của
# compose, XÓA VÀ TẠO LẠI ở đầu mỗi lần chạy, và kho ảnh tạm trong container.
# Kết quả ghi vào thư mục MIS_SM4_OUT (mặc định một thư mục tạm, in ở cuối):
#   ket-qua.json    số liệu từng job, tóm tắt theo loại, kết quả kiểm bãi, đạt hay không
#   optimizer.log   log JSON của bộ tối ưu (phương pháp, thời gian giải)
# Mã thoát: 0 khi đạt SM-4, khác 0 khi không đạt (lý do in ra) hoặc kịch bản lỗi.
# Biến tùy chọn khác: MIS_OPTIMIZER_DIR (thư mục code bộ tối ưu, xem compose).

set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck source=scripts/_postgres.sh
source scripts/_postgres.sh

SM4_DB="${MIS_SM4_DB:-mis_sm4}"
OUT="${MIS_SM4_OUT:-$(mktemp -d)}"
SERVER="mis-sm4-django"
OPTIMIZER="mis-sm4-optimizer"
# Trong container, không phải volume private_files của stack.
PRIVATE_FILES=/tmp/mis_sm4_private_files

step() {
  printf '\n==> %s\n' "$1"
}

if [[ ! "$SM4_DB" =~ ^mis_sm4[a-z0-9_]{0,50}$ ]]; then
  fail "MIS_SM4_DB '$SM4_DB' phải bắt đầu bằng mis_sm4 (chữ thường, số, gạch dưới): script xóa và tạo lại CSDL này."
fi
require_postgres
if [[ "$SM4_DB" == "$(main_database)" ]]; then
  fail "MIS_SM4_DB trùng CSDL đang dùng."
fi
mkdir -p "$OUT"

# trial_run <tham số của `docker compose run`...>: container dùng một lần, nối CSDL thử.
trial_run() {
  dc run --no-deps -e POSTGRES_DB="$SM4_DB" -e MIS_PRIVATE_FILES_ROOT="$PRIVATE_FILES" \
    -e DJANGO_SETTINGS_MODULE=config.settings.local "$@"
}

postgres_tool() {
  # shellcheck disable=SC2016
  dc exec -T postgres sh -c '
    tool="$1"; shift
    PGPASSWORD="$POSTGRES_PASSWORD" "$tool" --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" \
      --username="$POSTGRES_USER" "$@"
  ' sh "$@"
}

stop_trial() {
  docker rm -f "$SERVER" "$OPTIMIZER" >/dev/null 2>&1 || true
}
trap stop_trial EXIT
stop_trial

# Build trước: thiếu code bộ tối ưu thì dừng ngay, chưa xóa CSDL thử cũ.
export MIS_OPTIMIZER_DIR="${MIS_OPTIMIZER_DIR:-../MIS_optimizer_v2/MIS_optimizer_v2/mis_optimizer}"
if [[ ! -f "$MIS_OPTIMIZER_DIR/optimizer/worker.py" ]]; then
  fail "Không thấy code bộ tối ưu ở '$MIS_OPTIMIZER_DIR'. Đặt MIS_OPTIMIZER_DIR (README, mục \"Bộ tối ưu\")."
fi
dc --profile optimizer-mip build --quiet optimizer-mip

step "1/5: CSDL '$SM4_DB' mới, migrate, seed_demo (khoảng 75 giây)"
postgres_tool dropdb --if-exists --force "$SM4_DB"
postgres_tool createdb "$SM4_DB"
trial_run --rm -T django sh -c '
  set -e
  python manage.py migrate --noinput >/dev/null
  python manage.py createcachetable
  python manage.py ensure_root_admin
  python manage.py seed_demo
'

step "2/5: bật máy chủ MIS nối CSDL thử"
trial_run -d --name "$SERVER" -e DJANGO_LAN_HOSTS="$SERVER" django \
  gunicorn config.wsgi --bind 0.0.0.0:8000 --workers 4 --chdir=/app >/dev/null
deadline=$((SECONDS + 120))
until docker exec "$SERVER" python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/meta', timeout=3)" >/dev/null 2>&1; do
  if ((SECONDS >= deadline)); then
    docker logs --tail 50 "$SERVER" >&2 || true
    fail "Máy chủ MIS thử chưa trả lời sau 120 giây (log ở trên)."
  fi
  sleep 2
done

step "3/5: cấp key, bật bộ tối ưu thật"
MIS_OPTIMIZER_KEY="$(trial_run --rm -T django python -m tools.optimizer_trial key | tr -d '\r' | tail -n 1)"
export MIS_OPTIMIZER_KEY
export MIS_EXT_BASE_URL="http://$SERVER:8000/api/ext/v1"
dc --profile optimizer-mip run -d --no-deps --name "$OPTIMIZER" optimizer-mip >/dev/null
sleep 3
if [[ "$(docker inspect -f '{{.State.Running}}' "$OPTIMIZER")" != "true" ]]; then
  docker logs "$OPTIMIZER" >&2 || true
  fail "Bộ tối ưu dừng ngay sau khi bật (log ở trên)."
fi

step "4/5: kịch bản ba loại job"
status=0
trial_run --rm -T django python -m tools.optimizer_trial run >"$OUT/ket-qua.json" || status=$?
docker logs "$OPTIMIZER" >"$OUT/optimizer.log" 2>&1

step "5/5: dừng máy chủ và bộ tối ưu thử"
stop_trial
echo "Kết quả: $OUT (ket-qua.json, optimizer.log). CSDL '$SM4_DB' còn lại để xem; lần chạy sau tạo lại."
if ((status != 0)); then
  fail "Không đạt SM-4 hoặc kịch bản dừng giữa chừng (mã $status, lý do ở trên)."
fi
