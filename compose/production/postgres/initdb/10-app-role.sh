#!/usr/bin/env bash
# Tạo role của ứng dụng khi PostgreSQL production khởi tạo volume rỗng (story 10.1; mục
# hoãn của spec 1.6A). Image postgres chạy file này một lần, bằng role chủ POSTGRES_USER
# (superuser), trước khi Django migrate.
#
# - Role app (POSTGRES_APP_USER) đăng nhập được, không superuser, không sở hữu bảng nào.
# - Bảng và sequence role chủ tạo sau này (migrate) tự cấp quyền đọc ghi cho role app
#   (ALTER DEFAULT PRIVILEGES). Không cấp TRUNCATE.
# - /start của django cấp lại và REVOKE UPDATE, DELETE, TRUNCATE trên hai sổ nhật ký mỗi lần
#   khởi động (compose/production/django/app_role.py), kể cả khi volume có từ trước.
#
# Image có thể `source` file này (khi không có quyền chạy): không dùng `exit`.

if [ -z "${POSTGRES_APP_USER:-}" ]; then
  echo "10-app-role: không có POSTGRES_APP_USER, bỏ qua tạo role app."
else
  psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --set app_user="$POSTGRES_APP_USER" \
    --set app_password="${POSTGRES_APP_PASSWORD:?Thiếu POSTGRES_APP_PASSWORD}" \
    --set owner="$POSTGRES_USER" \
    --set db="$POSTGRES_DB" <<'SQL'
CREATE ROLE :"app_user" LOGIN PASSWORD :'app_password'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;
GRANT CONNECT ON DATABASE :"db" TO :"app_user";
GRANT USAGE ON SCHEMA public TO :"app_user";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_user";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public
  GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO :"app_user";
SQL
  echo "10-app-role: đã tạo role app '$POSTGRES_APP_USER'."
fi
