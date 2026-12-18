#!/usr/bin/env bash
# Sao lưu CSDL PostgreSQL local (story 1.9) bằng lệnh `backup` của starter
# (compose/production/postgres/maintenance/backup): pg_dump nén gzip vào volume
# mis_local_postgres_data_backups (/backups trong container postgres), tên file
# backup_<năm>_<tháng>_<ngày>T<giờ>_<phút>_<giây>.sql.gz theo giờ UTC của container.
# Cùng lần chạy, sao lưu kho file riêng (volume private_files, ảnh gate; story 5.3 phần A)
# thành backup_<cùng mốc>.private_files.tar.gz, cũng trong /backups.
#
#   bash scripts/backup.sh
#
# Cần stack đang chạy (dc up -d). Tên file lấy từ dòng lệnh starter in ra; file CSDL được
# kiểm bằng gzip -t, file kho bằng gzip -t và tar -t. CSDL sao lưu trước, kho file sau:
# ảnh tải lên xen giữa hai bước để lại file thừa, ảnh bị xóa xen giữa có thể để lại dòng
# thiếu file; nên sao lưu lúc vắng. Xong
# thì in hai tên file, số tài khoản và số bản ghi nhật ký của CSDL, số file của kho (để so
# với kết quả của scripts/restore.sh). Lỗi của lệnh starter hiện nguyên. MIS_STACK=prod
# chạy trên stack production (story 10.3); ở đó thường dùng `bash scripts/prod_tunnel.sh
# backup` (dịch vụ `backup`, giữ 7 bản). Xem README, mục "Sao lưu và khôi phục".

set -euo pipefail

cd "$(dirname "$0")/.."
# shellcheck source=scripts/_postgres.sh
source scripts/_postgres.sh

if [[ $# -ne 0 ]]; then
  echo "Dùng: bash scripts/backup.sh" >&2
  exit 2
fi

require_postgres
database="$(main_database)"

make_backup
make_files_backup "$BACKUP_FILE"

printf 'Bản sao lưu: %s\n' "$BACKUP_FILE"
printf 'Bản sao lưu kho file: %s (%s file)\n' "$FILES_BACKUP_FILE" "$(files_backup_count "$FILES_BACKUP_FILE")"
# Đếm ngay sau pg_dump: có thao tác ghi xen giữa thì số này có thể lệch bản sao lưu.
print_counts "$database"
