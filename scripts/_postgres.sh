# Hàm dùng chung của scripts/backup.sh và scripts/restore.sh (source, không chạy riêng).
#
# Mọi lệnh PostgreSQL chạy trong container `postgres` của docker-compose.local.yml: image
# mis_production_postgres có sẵn lệnh bảo trì của starter (backup, backups, restore,
# rmbackup; compose/production/postgres/maintenance/) và volume
# mis_local_postgres_data_backups gắn ở /backups.

# Git Bash trên Windows: không đổi tham số dạng đường dẫn (vd. /backups) khi gọi docker.
export MSYS_NO_PATHCONV=1

dc() {
  docker compose -f docker-compose.local.yml "$@"
}

fail() {
  printf '\nLỖI: %s\n' "$1" >&2
  exit 1
}

require_postgres() {
  if [[ -z "$(dc ps -q --status running postgres)" ]]; then
    fail "Dịch vụ postgres chưa chạy. Bật stack trước: docker compose -f docker-compose.local.yml up -d"
  fi
}

# Tên CSDL đang dùng (POSTGRES_DB trong .envs/.local/.postgres).
main_database() {
  dc exec -T postgres printenv POSTGRES_DB | tr -d '\r'
}

# psql_query <CSDL> <câu SQL>: chạy một câu SQL, in kết quả thô (không tiêu đề, không
# căn cột). Đăng nhập như lệnh của starter: POSTGRES_HOST/PORT/USER/PASSWORD.
psql_query() {
  dc exec -T postgres sh -c '
    PGPASSWORD="$POSTGRES_PASSWORD" psql --host="$POSTGRES_HOST" --port="$POSTGRES_PORT" \
      --username="$POSTGRES_USER" --dbname="$1" --no-psqlrc --tuples-only --no-align \
      --set=ON_ERROR_STOP=1 --command="$2"
  ' sh "$1" "$2" | tr -d '\r'
}

# print_counts <CSDL>: số tài khoản và số bản ghi nhật ký kiểm toán, để so CSDL khôi phục
# với CSDL lúc sao lưu.
print_counts() {
  local counts
  counts="$(psql_query "$1" "SELECT (SELECT count(*) FROM identity_user) || ' tài khoản, ' || (SELECT count(*) FROM audit_auditentry) || ' bản ghi nhật ký kiểm toán'")"
  printf "CSDL '%s': %s.\n" "$1" "$counts"
}

# check_backup_file <tên file> <câu thêm khi lỗi>: file nén trong /backups đọc được
# trọn vẹn (gzip -t); hỏng thì dừng.
check_backup_file() {
  if ! dc exec -T postgres gzip -t "/backups/$1"; then
    fail "Bản sao lưu '$1' hỏng: gzip -t báo lỗi (xem ở trên). $2"
  fi
}

# make_backup: chạy `backup` của starter (output hiện nguyên), lấy tên file từ chính dòng
# starter in ra, kiểm file nén, đặt tên file vào BACKUP_FILE.
make_backup() {
  local output
  output="$(dc exec -T postgres backup | tee /dev/stderr | tr -d '\r')"
  BACKUP_FILE="$(printf '%s\n' "$output" |
    sed -n "s/.*database backup '\(backup_[^']*\.sql\.gz\)' has been created.*/\1/p" |
    tail -n 1)"
  if [[ -z "$BACKUP_FILE" ]]; then
    fail "Không đọc được tên file từ output của lệnh backup ở trên."
  fi
  check_backup_file "$BACKUP_FILE" "Chạy lại lệnh sao lưu."
}
