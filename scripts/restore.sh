#!/usr/bin/env bash
# Khôi phục CSDL PostgreSQL local từ một bản sao lưu (story 1.9) bằng lệnh `restore` của
# starter (compose/production/postgres/maintenance/restore): xóa CSDL đích, tạo lại, nạp
# bản sao lưu.
#
#   bash scripts/restore.sh <tên file>                  khôi phục vào CSDL đang dùng
#   bash scripts/restore.sh <tên file> --db <tên CSDL>  khôi phục vào CSDL khác, không đụng
#                                                      CSDL đang dùng (vd. mis_restore_check)
#
# <tên file> là tên một file trong /backups (xem: dc exec postgres backups).
# - Trước khi đổi gì: kiểm file nén bằng gzip -t (starter xóa CSDL rồi mới giải nén).
# - Bước nạp dừng ở lỗi SQL đầu tiên và trả mã khác 0 (psql của starter đọc PSQLRC có
#   ON_ERROR_STOP). Lỗi thì script in CSDL đích đang ở trạng thái nào.
# - CSDL đang dùng (POSTGRES_DB): tự sao lưu an toàn trước (in tên file để hoàn tác), tạm
#   dừng các dịch vụ đang nối CSDL (django, worker-tasks, worker-realtime; dropdb lỗi khi
#   còn kết nối), khôi phục, rồi bật lại.
# - CSDL khác: chưa có thì tạo trước (restore của starter chạy dropdb trước createdb);
#   django vẫn chạy.
# Xong thì in số tài khoản và số bản ghi nhật ký của CSDL vừa khôi phục (và của CSDL đang
# dùng, khi khôi phục vào CSDL khác). Lỗi của lệnh starter hiện nguyên. Xem README, mục
# "Sao lưu và khôi phục".

set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck source=scripts/_postgres.sh
source scripts/_postgres.sh

# File cấu hình psql trong container postgres, để `restore` của starter dừng ở lỗi đầu.
PSQLRC_PATH=/tmp/mis_restore.psqlrc

usage() {
  echo "Dùng: bash scripts/restore.sh <tên file> [--db <tên CSDL>]" >&2
  exit 2
}

backup_file=""
target=""
db_given=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --db)
      [[ $# -ge 2 ]] || usage
      db_given=1
      target="$2"
      shift 2
      ;;
    --db=*)
      db_given=1
      target="${1#--db=}"
      shift
      ;;
    -*) usage ;;
    *)
      [[ -z "$backup_file" ]] || usage
      backup_file="$1"
      shift
      ;;
  esac
done
[[ -n "$backup_file" ]] || usage
# --db rỗng không được rơi về CSDL đang dùng.
if [[ -n "$db_given" && -z "$target" ]]; then
  usage
fi

# Chỉ tên file trong /backups, không đường dẫn.
if [[ ! "$backup_file" =~ ^[A-Za-z0-9._-]+$ ]]; then
  fail "Tên file '$backup_file' không hợp lệ: chỉ ghi tên file trong /backups (xem: docker compose -f docker-compose.local.yml exec postgres backups). Không đổi gì."
fi

require_postgres
main_db="$(main_database)"
target="${target:-$main_db}"

if [[ ! "$target" =~ ^[a-z_][a-z0-9_]{0,62}$ ]]; then
  fail "Tên CSDL '$target' không hợp lệ: chỉ gồm chữ thường không dấu, số, gạch dưới, bắt đầu bằng chữ hoặc gạch dưới. Không đổi gì."
fi
case "$target" in
  postgres | template0 | template1)
    fail "Không khôi phục vào CSDL hệ thống '$target'. Không đổi gì."
    ;;
esac

if ! dc exec -T postgres test -f "/backups/$backup_file"; then
  fail "Không có bản sao lưu '$backup_file' trong /backups. Xem danh sách: docker compose -f docker-compose.local.yml exec postgres backups. Không đổi gì."
fi
check_backup_file "$backup_file" "Không đổi gì."
printf '\\set ON_ERROR_STOP on\n' | dc exec -T postgres sh -c "cat > $PSQLRC_PATH"

# run_restore <CSDL> <tên file>: chạy `restore` của starter, output hiện nguyên. Lỗi thì
# trả 1 và đặt RESTORE_STATE (CSDL đích đang ở đâu, theo các dòng starter đã in: xóa,
# tạo lại, nạp) cùng RESTORE_INTACT=1 khi CSDL chưa bị đụng tới.
run_restore() {
  local output status=0
  output="$(dc exec -T -e POSTGRES_DB="$1" -e PSQLRC="$PSQLRC_PATH" postgres restore "$2" 2>&1 |
    tee /dev/stderr | tr -d '\r')" || status=$?
  [[ $status -ne 0 ]] || return 0
  RESTORE_INTACT=""
  if [[ "$output" == *"Applying the backup to the new database"* ]]; then
    RESTORE_STATE="CSDL '$1' đã bị xóa, tạo lại, rồi nạp bản sao lưu dừng ở lỗi đầu tiên: dữ liệu không đầy đủ, đừng dùng."
  elif [[ "$output" == *"Creating a new database"* ]]; then
    RESTORE_STATE="CSDL '$1' đã bị xóa và chưa tạo lại được."
  else
    RESTORE_INTACT=1
    RESTORE_STATE="CSDL '$1' chưa bị đổi (lỗi trước bước xóa CSDL)."
  fi
  return 1
}

if [[ "$target" == "$main_db" ]]; then
  echo "Khôi phục vào CSDL đang dùng '$target': sao lưu an toàn trước."
  make_backup
  safety_file="$BACKUP_FILE"
  printf 'Bản sao an toàn: %s (hoàn tác: bash scripts/restore.sh %s)\n' "$safety_file" "$safety_file"

  # Dịch vụ nối CSDL đang chạy; dừng hết trước khi xóa CSDL, bật lại đúng các dịch vụ này.
  # worker-tasks (story 2.10) chờ việc đang chạy tối đa 1 phút rồi mới dừng; worker-realtime
  # (story 5.2 phần B) chạy xong vòng đang chạy rồi dừng.
  stopped=()
  for service in django worker-tasks worker-realtime; do
    if [[ -n "$(dc ps -q --status running "$service")" ]]; then
      stopped+=("$service")
    fi
  done
  if ((${#stopped[@]} > 0)); then
    echo "Tạm dừng dịch vụ ${stopped[*]}."
    dc stop "${stopped[@]}"
  fi
  start_hint="docker compose -f docker-compose.local.yml start ${stopped[*]:-django}"
  if ! run_restore "$target" "$backup_file"; then
    if [[ -n "$RESTORE_INTACT" ]]; then
      fail "Khôi phục lỗi. $RESTORE_STATE Bật lại dịch vụ: $start_hint"
    fi
    fail "Khôi phục lỗi. $RESTORE_STATE Dịch vụ ${stopped[*]:-django} vẫn đang dừng. Lấy lại dữ liệu trước khi khôi phục: bash scripts/restore.sh $safety_file, rồi bật lại: $start_hint"
  fi
  if ((${#stopped[@]} > 0)); then
    echo "Bật lại dịch vụ ${stopped[*]} (/start của django chạy migrate, ensure_root_admin)."
    dc start "${stopped[@]}"
  fi
else
  if [[ -z "$(psql_query postgres "SELECT 1 FROM pg_database WHERE datname = '$target'")" ]]; then
    echo "Tạo CSDL '$target' để lệnh restore của starter xóa rồi tạo lại."
    dc exec -T postgres sh -c '
      PGPASSWORD="$POSTGRES_PASSWORD" createdb --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" \
        --username="$POSTGRES_USER" --owner="$POSTGRES_USER" "$1"
    ' sh "$target"
  fi
  if ! run_restore "$target" "$backup_file"; then
    fail "Khôi phục lỗi. $RESTORE_STATE CSDL đang dùng '$main_db' không bị đụng tới."
  fi
fi

# Epic 5: khôi phục volume private_files từ bản sao lưu cùng mốc thời gian ở đây, trong
# cùng lần chạy. Story 1.9 chỉ khôi phục CSDL.

print_counts "$target"
if [[ "$target" != "$main_db" ]]; then
  print_counts "$main_db"
fi
