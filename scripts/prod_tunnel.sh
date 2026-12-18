#!/usr/bin/env bash
# Stack production trên laptop, ra Internet qua Cloudflare quick tunnel (story 10.1).
# Xem README, mục "Production trên laptop (Cloudflare Tunnel)".
#
#   bash scripts/prod_tunnel.sh init-env        tạo .envs/.production/.django, .postgres từ
#                                               file .example với bí mật ngẫu nhiên mới (có
#                                               rồi thì giữ nguyên)
#   bash scripts/prod_tunnel.sh up              init-env, build, bật stack, chờ /api/health
#                                               200 qua cửa local, in URL công khai
#   bash scripts/prod_tunnel.sh url             in URL https://….trycloudflare.com hiện tại
#   bash scripts/prod_tunnel.sh status          trạng thái container, /api/health, tuổi bản
#                                               sao lưu mới nhất
#   bash scripts/prod_tunnel.sh seed [N]        dừng hai worker, seed_demo --allow-non-local
#                                               --history N (mặc định 28), bật lại worker
#   bash scripts/prod_tunnel.sh logs [dịch vụ]  200 dòng log cuối (thêm -f để theo dõi)
#   bash scripts/prod_tunnel.sh down            dừng mọi container mis_prod, giữ volume
#   bash scripts/prod_tunnel.sh backup          sao lưu ngay CSDL + kho file vào
#                                               .prod-backups/ (dịch vụ `backup`, giữ 7 bản)
#   bash scripts/prod_tunnel.sh backups         liệt kê bản sao lưu
#   bash scripts/prod_tunnel.sh restore <file> [--db <CSDL>]
#                                               khôi phục (MIS_STACK=prod scripts/restore.sh),
#                                               in thời gian khôi phục
#   bash scripts/prod_tunnel.sh uptime [giờ]    tỷ lệ % /api/health trả 200 trong N giờ gần
#                                               nhất (mặc định 24), từ .prod-status/uptime.jsonl
#
# Mọi lệnh docker chạy qua `docker compose -p mis_prod -f docker-compose.production.yml`;
# không đụng stack dev (mis_local_*).

set -euo pipefail

# Git Bash trên Windows: không đổi tham số dạng đường dẫn khi gọi docker.
export MSYS_NO_PATHCONV=1
if ! command -v docker >/dev/null 2>&1; then
  export PATH="/c/Program Files/Docker/Docker/resources/bin:$PATH"
fi

cd "$(dirname "$0")/.."

ENV_DIR=.envs/.production
ENV_NAMES=(.django .postgres)
PLACEHOLDER=thay-bang-gia-tri-ngau-nhien
LOCAL_PORT="${MIS_PROD_LOCAL_PORT:-8090}"
HEALTH_URL="http://127.0.0.1:${LOCAL_PORT}/api/health"
HEALTH_TIMEOUT_SECONDS="${MIS_PROD_HEALTH_TIMEOUT:-600}"
URL_TIMEOUT_SECONDS=90
DEFAULT_HISTORY_DAYS=28
SEED_CONTAINER=mis_prod-seed
BACKUP_DIR="${MIS_PROD_BACKUP_DIR:-./.prod-backups}"
UPTIME_SCRIPT=/app/compose/production/uptime/uptime.py

dc() {
  docker compose -p mis_prod -f docker-compose.production.yml "$@"
}

step() {
  printf '\n==> %s\n' "$1"
}

fail() {
  printf '\nLỖI: %s\n' "$1" >&2
  exit 1
}

random_secret() {
  # 40 ký tự chữ và số: đủ mạnh, không cần thoát trong file env hay URL.
  local value
  value="$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 40)" || true
  [[ ${#value} -eq 40 ]] || fail "Không sinh được chuỗi ngẫu nhiên từ /dev/urandom."
  printf '%s' "$value"
}

# Khóa (tên biến) của một file env, mỗi dòng một khóa.
env_keys() {
  sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' "$1" | sort -u
}

init_env() {
  step "Env production: ${ENV_DIR}/.django, ${ENV_DIR}/.postgres (gitignored)"
  local name target example missing line secret
  for name in "${ENV_NAMES[@]}"; do
    target="${ENV_DIR}/${name}"
    example="${target}.example"
    [[ -f "$example" ]] || fail "Thiếu ${example}."
    if [[ -f "$target" ]]; then
      missing="$(comm -23 <(env_keys "$example") <(env_keys "$target"))"
      if [[ -n "$missing" ]]; then
        fail "${target} đã có nhưng thiếu biến: $(echo "$missing" | tr '\n' ' ')
Thêm các biến đó (xem ${example}), hoặc đổi tên file cũ rồi chạy lại để tạo file mới.
Chú ý: volume CSDL mis_prod đã có thì mật khẩu trong .postgres phải giữ như cũ."
      fi
      if grep -q "$PLACEHOLDER" "$target"; then
        fail "${target} còn giá trị mẫu '${PLACEHOLDER}'. Thay bằng giá trị thật."
      fi
      echo "Giữ nguyên ${target} (đã có)."
      continue
    fi
    # Mỗi lần gặp giá trị mẫu thì thay bằng một chuỗi ngẫu nhiên mới (mỗi biến một giá trị).
    # Ghi ra file tạm rồi mới đổi tên: lỗi giữa chừng không để lại file env dở.
    : >"${target}.tmp"
    while IFS= read -r line || [[ -n "$line" ]]; do
      line="${line%$'\r'}"
      while [[ "$line" == *"$PLACEHOLDER"* ]]; do
        secret="$(random_secret)"
        line="${line/"$PLACEHOLDER"/$secret}"
      done
      printf '%s\n' "$line" >>"${target}.tmp"
    done <"$example"
    mv "${target}.tmp" "$target"
    echo "Đã tạo ${target} với bí mật ngẫu nhiên mới."
  done
}

wait_health() {
  step "Chờ ${HEALTH_URL} trả 200 (django migrate xong, hai worker ghi heartbeat; tối đa ${HEALTH_TIMEOUT_SECONDS} giây)"
  local deadline=$((SECONDS + HEALTH_TIMEOUT_SECONDS)) code
  while true; do
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$HEALTH_URL" || true)"
    if [[ "$code" == 200 ]]; then
      echo "/api/health: 200."
      return 0
    fi
    if ((SECONDS >= deadline)); then
      dc ps
      fail "/api/health chưa trả 200 sau ${HEALTH_TIMEOUT_SECONDS} giây (lần cuối: ${code:-không kết nối được}). Xem log:
  bash scripts/prod_tunnel.sh logs django
  bash scripts/prod_tunnel.sh logs worker-tasks
  bash scripts/prod_tunnel.sh logs worker-realtime"
    fi
    sleep 3
  done
}

# URL quick tunnel của lần chạy hiện tại của container cloudflared (rỗng nếu chưa có).
# Chỉ đọc log từ lúc container bật gần nhất: cloudflared chạy lại trong cùng container
# (khởi động lại máy, crash) thì log cũ vẫn còn URL đã chết. Bỏ api.trycloudflare.com
# (địa chỉ API cloudflared gọi, cũng có thể hiện trong log).
current_url() {
  local id started
  id="$(dc ps -q cloudflared 2>/dev/null || true)"
  [[ -n "$id" ]] || return 0
  started="$(docker inspect -f '{{.State.StartedAt}}' "$id" 2>/dev/null || true)"
  [[ -n "$started" ]] || return 0
  dc logs --no-log-prefix --since "$started" cloudflared 2>&1 |
    grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' |
    grep -v '^https://api\.trycloudflare\.com$' | tail -n 1 || true
}

print_url() {
  local deadline=$((SECONDS + URL_TIMEOUT_SECONDS)) url
  until url="$(current_url)" && [[ -n "$url" ]]; do
    if ((SECONDS >= deadline)); then
      fail "cloudflared chưa in URL sau ${URL_TIMEOUT_SECONDS} giây. Xem: bash scripts/prod_tunnel.sh logs cloudflared"
    fi
    sleep 2
  done
  printf '\nURL công khai: %s\n' "$url"
  echo "(URL đổi mỗi lần container cloudflared chạy lại; cửa kiểm trên máy: http://127.0.0.1:${LOCAL_PORT})"
}

cmd_up() {
  init_env
  step "Build và bật stack mis_prod"
  dc up -d --build
  wait_health
  print_url
}

cmd_status() {
  dc ps
  step "${HEALTH_URL}"
  curl -s --max-time 5 -w '\nHTTP %{http_code}\n' "$HEALTH_URL" || echo "Không kết nối được."
  local url code
  url="$(current_url)"
  printf '\nURL công khai: %s\n' "${url:-(chưa có, cloudflared chưa chạy?)}"
  if [[ -n "$url" ]]; then
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "${url}/api/health" || true)"
    if [[ -z "$code" || "$code" == 000 ]]; then
      echo "${url}/api/health: chưa phân giải/không tới được."
    else
      echo "${url}/api/health: HTTP ${code}"
    fi
  fi
  print_backup_age
}

# Tên và tuổi bản sao lưu mới nhất trong thư mục sao lưu trên máy (chỉ tên đúng dạng
# backup_YYYY_MM_DDTHH_MM_SS.sql.gz, như backup-loop). Chưa có bản nào, hoặc bản mới nhất
# cũ hơn MIS_BACKUP_INTERVAL_HOURS + 1 giờ (lịch sao lưu không chạy), thì in CẢNH BÁO.
print_backup_age() {
  local newest age limit_hours="${MIS_BACKUP_INTERVAL_HOURS:-24}"
  [[ "$limit_hours" =~ ^[1-9][0-9]*$ ]] || limit_hours=24
  newest="$(find "$BACKUP_DIR" -maxdepth 1 -type f -name 'backup_*.sql.gz' 2>/dev/null |
    grep -E '/backup_[0-9]{4}_[0-9]{2}_[0-9]{2}T[0-9]{2}_[0-9]{2}_[0-9]{2}\.sql\.gz$' |
    sort -r | head -n 1 || true)"
  if [[ -z "$newest" ]]; then
    printf '\nCẢNH BÁO: chưa có bản sao lưu nào trong %s. Xem: bash scripts/prod_tunnel.sh logs backup\n' "$BACKUP_DIR"
    return 0
  fi
  age=$(($(date +%s) - $(stat -c %Y "$newest")))
  printf '\nBản sao lưu mới nhất: %s, cách đây %d giờ %d phút.\n' \
    "$(basename "$newest")" $((age / 3600)) $((age % 3600 / 60))
  if ((age > (limit_hours + 1) * 3600)); then
    printf 'CẢNH BÁO: bản sao lưu mới nhất cũ hơn %d giờ (lịch %d giờ + 1 giờ): dịch vụ backup có chạy không? Xem: bash scripts/prod_tunnel.sh logs backup\n' \
      $((limit_hours + 1)) "$limit_hours"
  fi
}

require_running() {
  [[ -n "$(dc ps -q --status running "$1")" ]] ||
    fail "Dịch vụ $1 của mis_prod chưa chạy. Chạy trước: bash scripts/prod_tunnel.sh up"
}

cmd_backup() {
  require_running backup
  step "Sao lưu CSDL + kho file vào ${BACKUP_DIR} (giữ ${MIS_BACKUP_KEEP:-7} bản mới nhất)"
  dc exec -T backup bash /usr/local/bin/backup-loop once
}

cmd_backups() {
  require_running postgres
  dc exec -T postgres backups
}

cmd_restore() {
  local started=$SECONDS status=0
  MIS_STACK=prod bash scripts/restore.sh "$@" || status=$?
  printf '\nThời gian chạy: %d phút %d giây (mã thoát %d).\n' \
    $(((SECONDS - started) / 60)) $(((SECONDS - started) % 60)) "$status"
  return "$status"
}

cmd_uptime() {
  if [[ -n "$(dc ps -q --status running uptime)" ]]; then
    dc exec -T uptime python "$UPTIME_SCRIPT" report "$@"
  else
    dc run --rm --no-deps -T uptime python "$UPTIME_SCRIPT" report "$@"
  fi
}

cmd_seed() {
  local days="${1:-$DEFAULT_HISTORY_DAYS}"
  if [[ ! "$days" =~ ^[0-9]+$ ]] || ((10#$days < 1 || 10#$days > 90)); then
    fail "Số ngày lịch sử phải là số nguyên từ 1 tới 90, nhận '${days}'."
  fi
  [[ -n "$(dc ps -q --status running django)" ]] ||
    fail "django của mis_prod chưa chạy. Chạy trước: bash scripts/prod_tunnel.sh up"

  step "Dừng worker-tasks, worker-realtime (lịch sử giả lập không chạy song song với worker)"
  dc stop worker-tasks worker-realtime
  # Lỗi hay Ctrl+C giữa chừng: dừng container seed trước (Ctrl+C không chắc dừng được tiến
  # trình trong container), rồi mới bật lại hai worker.
  trap 'docker stop "$SEED_CONTAINER" >/dev/null 2>&1 || true; step "Bật lại worker-tasks, worker-realtime"; dc start worker-tasks worker-realtime' EXIT

  step "seed_demo --allow-non-local --history ${days} (bằng role chủ; có thể mất 10–30 phút)"
  local started=$SECONDS status=0
  # Container một lần có tên riêng (env của django: role chủ), để trap dừng được nó.
  dc run --rm --no-deps -T --name "$SEED_CONTAINER" django \
    python manage.py seed_demo --allow-non-local --history "$days" || status=$?
  if ((status != 0)); then
    fail "seed_demo không chạy xong (mã ${status}). Nếu báo CSDL đã có dữ liệu: lệnh không ghi gì; muốn nạp lại thì tạo lại CSDL production (README). Nếu báo đã có một phần lịch sử giả lập: tạo lại CSDL rồi chạy lại."
  fi
  echo "Nạp xong sau $(((SECONDS - started) / 60)) phút."
}

cmd_logs() {
  dc logs --tail 200 "$@"
}

cmd_down() {
  step "Dừng stack mis_prod (giữ volume CSDL và kho file riêng)"
  dc down
}

usage() {
  echo "Dùng: bash scripts/prod_tunnel.sh {init-env|up|url|status|seed [N]|logs [dịch vụ]|down|backup|backups|restore <file> [--db <CSDL>]|uptime [giờ]}" >&2
  exit 2
}

[[ $# -ge 1 ]] || usage
command="$1"
shift

case "$command" in
  init-env) init_env ;;
  up) cmd_up ;;
  url) print_url ;;
  status) cmd_status ;;
  seed) cmd_seed "$@" ;;
  logs) cmd_logs "$@" ;;
  down) cmd_down ;;
  backup) cmd_backup ;;
  backups) cmd_backups ;;
  restore) cmd_restore "$@" ;;
  uptime) cmd_uptime "$@" ;;
  *) usage ;;
esac
