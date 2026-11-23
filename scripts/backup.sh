#!/usr/bin/env bash
# Sao lưu CSDL PostgreSQL local (story 1.9) bằng lệnh `backup` của starter
# (compose/production/postgres/maintenance/backup): pg_dump nén gzip vào volume
# mis_local_postgres_data_backups (/backups trong container postgres), tên file
# backup_<năm>_<tháng>_<ngày>T<giờ>_<phút>_<giây>.sql.gz theo giờ UTC của container.
#
#   bash scripts/backup.sh
#
# Cần stack đang chạy (dc up -d). Tên file lấy từ dòng lệnh starter in ra; file được kiểm
# bằng gzip -t. Xong thì in tên file, rồi số tài khoản và số bản ghi nhật ký của CSDL (để
# so với kết quả của scripts/restore.sh). Lỗi của lệnh starter hiện nguyên. Chỉ sao lưu
# local; sao lưu production thuộc Epic 10. Xem README, mục "Sao lưu và khôi phục".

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

# Epic 5: sao lưu thêm volume private_files ở đây, trong cùng lần chạy và cùng mốc thời
# gian với file CSDL ở trên, rồi in cả tên file đó. Story 1.9 chỉ sao lưu CSDL.

printf 'Bản sao lưu: %s\n' "$BACKUP_FILE"
# Đếm ngay sau pg_dump: có thao tác ghi xen giữa thì số này có thể lệch bản sao lưu.
print_counts "$database"
