#!/usr/bin/env bash
# Khôi phục CSDL PostgreSQL local từ một bản sao lưu (story 1.9) bằng lệnh `restore` của
# starter (compose/production/postgres/maintenance/restore): xóa CSDL đích, tạo lại, nạp
# bản sao lưu. MIS_STACK=prod: stack production trên laptop (story 10.3; dùng qua
# `bash scripts/prod_tunnel.sh restore ...`), dừng thêm dịch vụ `backup` khi khôi phục CSDL
# đang dùng.
#
#   bash scripts/restore.sh <tên file>                  khôi phục vào CSDL đang dùng
#   bash scripts/restore.sh <tên file> --db <tên CSDL>  khôi phục vào CSDL khác, không đụng
#                                                      CSDL đang dùng (vd. mis_restore_check)
#
# <tên file> là tên một file CSDL trong /backups (xem: dc exec postgres backups). Kho file
# riêng (volume private_files, ảnh gate; story 5.3 phần A) khôi phục từ bản cùng mốc
# <tên file bỏ .sql.gz>.private_files.tar.gz do scripts/backup.sh tạo cùng lần.
# - Trước khi đổi gì: kiểm file CSDL bằng gzip -t (starter xóa CSDL rồi mới giải nén) và
#   bản sao lưu kho file cùng mốc bằng gzip -t, tar -t. Thiếu bản kho file (bản sao lưu
#   tạo trước story 5.3): khôi phục CSDL đang dùng thì dừng, không đổi gì; chế độ --db
#   chỉ cảnh báo rồi khôi phục CSDL tạm.
# - Bước nạp dừng ở lỗi SQL đầu tiên và trả mã khác 0 (psql của starter đọc PSQLRC có
#   ON_ERROR_STOP). Lỗi thì script in CSDL đích đang ở trạng thái nào.
# - CSDL đang dùng (POSTGRES_DB): tự sao lưu an toàn CSDL và kho file trước (in tên file
#   để hoàn tác), tạm dừng các dịch vụ đang nối CSDL (django, worker-tasks,
#   worker-realtime, và `backup` ở stack prod; dropdb lỗi khi còn kết nối), khôi phục CSDL, thay nội dung kho file
#   bằng bản cùng mốc, rồi bật lại.
# - CSDL khác (--db): chưa có thì tạo trước (restore của starter chạy dropdb trước
#   createdb); django vẫn chạy. Kho file chỉ có một (volume dùng chung), nên chế độ này
#   chỉ kiểm bản sao lưu kho file, không ghi đè /private_files.
# Xong thì in số tài khoản và số bản ghi nhật ký của CSDL vừa khôi phục (và của CSDL đang
# dùng, khi khôi phục vào CSDL khác), số file của bản kho file và của volume. Lỗi của lệnh
# starter hiện nguyên. Xem README, mục "Sao lưu và khôi phục".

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
  fail "Tên file '$backup_file' không hợp lệ: chỉ ghi tên file trong /backups (xem: $BACKUPS_HINT). Không đổi gì."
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
  fail "Không có bản sao lưu '$backup_file' trong /backups. Xem danh sách: $BACKUPS_HINT. Không đổi gì."
fi
check_backup_file "$backup_file" "Không đổi gì."
files_backup_file="$(files_backup_name "$backup_file")"
files_backup_present=1
if [[ "$target" != "$main_db" ]] && ! dc exec -T postgres test -f "/backups/$files_backup_file"; then
  # Chế độ --db không đụng /private_files: bản sao lưu tạo trước story 5.3 (không có kho
  # file) vẫn khôi phục thử được phần CSDL.
  files_backup_present=""
  printf "CẢNH BÁO: không có bản sao lưu kho file '%s' (bản sao lưu tạo trước story 5.3?). Chế độ --db chỉ khôi phục CSDL, tiếp tục.\n" "$files_backup_file" >&2
else
  check_files_backup "$files_backup_file" "Không đổi gì."
fi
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
  echo "Khôi phục vào CSDL đang dùng '$target': sao lưu an toàn trước (CSDL và kho file)."
  make_backup
  safety_file="$BACKUP_FILE"
  make_files_backup "$safety_file"
  printf 'Bản sao an toàn: %s và %s (hoàn tác: bash scripts/restore.sh %s)\n' "$safety_file" "$FILES_BACKUP_FILE" "$safety_file"

  # Dịch vụ nối CSDL đang chạy; dừng hết trước khi xóa CSDL, bật lại đúng các dịch vụ này.
  # worker-tasks (story 2.10) chờ việc đang chạy tối đa 1 phút rồi mới dừng; worker-realtime
  # (story 5.2 phần B) chạy xong vòng đang chạy rồi dừng.
  stopped=()
  for service in "${DB_SERVICES[@]}"; do
    if [[ -n "$(dc ps -q --status running "$service")" ]]; then
      stopped+=("$service")
    fi
  done
  if ((${#stopped[@]} > 0)); then
    echo "Tạm dừng dịch vụ ${stopped[*]}."
    dc stop "${stopped[@]}"
  fi
  start_hint="$DC_COMMAND start ${stopped[*]:-django}"
  if ! run_restore "$target" "$backup_file"; then
    if [[ -n "$RESTORE_INTACT" ]]; then
      fail "Khôi phục lỗi. $RESTORE_STATE Bật lại dịch vụ: $start_hint"
    fi
    fail "Khôi phục lỗi. $RESTORE_STATE Dịch vụ ${stopped[*]:-django} vẫn đang dừng. Lấy lại dữ liệu trước khi khôi phục: bash scripts/restore.sh $safety_file, rồi bật lại: $start_hint"
  fi
  # Dịch vụ dùng kho file vẫn đang dừng: thay nội dung volume private_files bằng bản
  # cùng mốc (container tạm, không cần django chạy).
  echo "Khôi phục kho file từ $files_backup_file."
  if ! restore_files "$files_backup_file"; then
    fail "Khôi phục kho file lỗi (xem ở trên). CSDL '$target' đã khôi phục xong; kho file còn nội dung cũ nếu lỗi ở bước giải nén, hoặc thiếu một phần nếu lỗi ở bước thay. Dịch vụ ${stopped[*]:-django} vẫn đang dừng. Lấy lại cả hai như trước khi khôi phục: bash scripts/restore.sh $safety_file, rồi bật lại: $start_hint"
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

print_counts "$target"
if [[ "$target" != "$main_db" ]]; then
  print_counts "$main_db"
  if [[ -n "$files_backup_present" ]]; then
    printf "Kho file: chỉ kiểm '%s' (%s file), không ghi đè /private_files (chế độ --db).\n" \
      "$files_backup_file" "$(files_backup_count "$files_backup_file")"
  else
    printf "Kho file: không có bản sao lưu '%s'; /private_files không bị đụng tới (chế độ --db).\n" \
      "$files_backup_file"
  fi
else
  printf "Kho file: '%s' có %s file; /private_files hiện có %s file.\n" \
    "$files_backup_file" "$(files_backup_count "$files_backup_file")" "$(private_files_count)"
fi
