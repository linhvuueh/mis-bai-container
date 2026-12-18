# Hàm dùng chung của scripts/backup.sh và scripts/restore.sh (source, không chạy riêng).
#
# Mọi lệnh PostgreSQL chạy trong container `postgres` của stack được chọn bằng MIS_STACK:
# - mặc định (local): docker-compose.local.yml; image mis_production_postgres có sẵn lệnh
#   bảo trì của starter (backup, backups, restore, rmbackup;
#   compose/production/postgres/maintenance/) và volume mis_local_postgres_data_backups gắn
#   ở /backups.
# - MIS_STACK=prod (story 10.3): stack production trên laptop, `docker compose -p mis_prod
#   -f docker-compose.production.yml`; image mis_prod_postgres cùng lệnh starter, /backups
#   là thư mục trên ổ laptop (${MIS_PROD_BACKUP_DIR:-./.prod-backups}). Dùng qua
#   `bash scripts/prod_tunnel.sh backup|backups|restore`.
# Kho file riêng (story 5.3 phần A) có hàm riêng ở cuối file.

# Git Bash trên Windows: không đổi tham số dạng đường dẫn (vd. /backups) khi gọi docker.
export MSYS_NO_PATHCONV=1

case "${MIS_STACK:-local}" in
  local)
    DC_COMMAND="docker compose -f docker-compose.local.yml"
    # Lệnh xem danh sách bản sao lưu, in trong thông báo lỗi.
    BACKUPS_HINT="$DC_COMMAND exec postgres backups"
    # Dịch vụ nối CSDL, dừng khi khôi phục CSDL đang dùng.
    DB_SERVICES=(django worker-tasks worker-realtime)
    ;;
  prod)
    DC_COMMAND="docker compose -p mis_prod -f docker-compose.production.yml"
    BACKUPS_HINT="bash scripts/prod_tunnel.sh backups"
    # `backup` (sao lưu theo lịch) cũng nối CSDL: dừng để pg_dump không chạy giữa lúc khôi
    # phục.
    DB_SERVICES=(django worker-tasks worker-realtime backup)
    ;;
  *)
    printf '\nLỖI: MIS_STACK phải là local hoặc prod, nhận %s.\n' "$MIS_STACK" >&2
    exit 2
    ;;
esac

dc() {
  $DC_COMMAND "$@"
}

fail() {
  printf '\nLỖI: %s\n' "$1" >&2
  exit 1
}

require_postgres() {
  if [[ -z "$(dc ps -q --status running postgres)" ]]; then
    fail "Dịch vụ postgres chưa chạy. Bật stack trước: $DC_COMMAND up -d"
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

# ------------------------------------------------------------------------------------
# Kho file riêng (story 5.3 phần A): volume mis_local_private_files, gắn ở /private_files
# trong django, worker-tasks, worker-realtime (STORAGES["private"], ảnh gate). Bản sao lưu
# file nằm cạnh file CSDL trong /backups của postgres, cùng mốc thời gian:
# <tên file CSDL bỏ đuôi .sql.gz>.private_files.tar.gz. Đọc, ghi volume bằng một container
# tạm của dịch vụ django (`dc run --rm --no-deps --entrypoint ...`: không cần django đang
# chạy, không chờ postgres); luồng tar.gz đi qua ống nối giữa hai lệnh docker.
# ------------------------------------------------------------------------------------

PRIVATE_FILES_PATH=/private_files
# Thư mục tạm trong volume khi khôi phục (giải nén xong mới thay nội dung cũ).
PRIVATE_FILES_STAGING=.restoring

# files_backup_name <tên file CSDL>: tên bản sao lưu kho file cùng mốc.
files_backup_name() {
  printf '%s.private_files.tar.gz' "${1%.sql.gz}"
}

# private_files_shell <lệnh sh> [tham số...]: chạy sh trong container tạm có volume
# private_files; stdin, stdout nối thẳng (dùng được cho luồng nhị phân).
private_files_shell() {
  dc run --rm --no-deps -T --entrypoint sh django -c "$@"
}

# check_files_backup <tên file> <câu thêm khi lỗi>: bản sao lưu kho file có trong
# /backups, nén đọc được trọn vẹn (gzip -t) và là tar đọc được (tar -t); sai thì dừng.
check_files_backup() {
  if ! dc exec -T postgres test -f "/backups/$1"; then
    fail "Không có bản sao lưu kho file '$1' trong /backups (bản sao lưu tạo trước story 5.3 không có kho file). $2"
  fi
  if ! dc exec -T postgres sh -c 'gzip -t "$1" && tar -tzf "$1" >/dev/null' sh "/backups/$1"; then
    fail "Bản sao lưu kho file '$1' hỏng: gzip -t hoặc tar -t báo lỗi (xem ở trên). $2"
  fi
}

# files_backup_count <tên file>: số file trong bản sao lưu kho file.
files_backup_count() {
  dc exec -T postgres sh -c 'tar -tzf "$1" | grep -vc "/$" || true' sh "/backups/$1" | tr -d '\r'
}

# private_files_count: số file đang có trong volume private_files.
private_files_count() {
  private_files_shell 'find "$1" -type f | wc -l' sh "$PRIVATE_FILES_PATH" | tr -d '\r '
}

# make_files_backup <tên file CSDL>: nén /private_files (trừ thư mục tạm của lần khôi
# phục dở) vào /backups của postgres dưới tên cùng mốc với file CSDL, rồi kiểm. Đặt tên
# file vào FILES_BACKUP_FILE. django và hai worker vẫn chạy trong lúc nén: file đổi hoặc
# bị xóa giữa chừng thì GNU tar thoát 1 (cảnh báo đã tắt), coi là thành công; thoát >= 2
# mới là lỗi.
make_files_backup() {
  local name
  name="$(files_backup_name "$1")"
  if ! private_files_shell '
      tar -czf - -C "$1" --exclude="./$2" \
        --warning=no-file-changed --warning=no-file-removed .
      status=$?
      [ "$status" -le 1 ] || exit "$status"
    ' sh "$PRIVATE_FILES_PATH" "$PRIVATE_FILES_STAGING" |
    dc exec -T postgres sh -c 'cat > "$1"' sh "/backups/$name"; then
    dc exec -T postgres rm -f "/backups/$name" || true
    fail "Không sao lưu được kho file riêng (xem lỗi ở trên). Bản sao lưu CSDL '$1' vẫn còn nhưng thiếu kho file: chạy lại lệnh sao lưu."
  fi
  check_files_backup "$name" "Chạy lại lệnh sao lưu."
  FILES_BACKUP_FILE="$name"
}

# restore_files <tên file>: thay toàn bộ nội dung /private_files bằng bản sao lưu kho
# file. Giải nén vào thư mục tạm trong volume trước; lỗi ở bước này thì nội dung cũ còn
# nguyên. Giải nén xong mới xóa nội dung cũ và chuyển nội dung mới vào.
restore_files() {
  dc exec -T postgres cat "/backups/$1" |
    private_files_shell '
      set -e
      root="$1"
      staging="$1/$2"
      rm -rf "$staging"
      mkdir "$staging"
      tar -xzf - -C "$staging"
      find "$root" -mindepth 1 -maxdepth 1 ! -name "$2" -exec rm -rf {} +
      find "$staging" -mindepth 1 -maxdepth 1 -exec mv {} "$root"/ \;
      rmdir "$staging"
    ' sh "$PRIVATE_FILES_PATH" "$PRIVATE_FILES_STAGING"
}
