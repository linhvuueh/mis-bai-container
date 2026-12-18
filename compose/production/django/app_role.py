# ruff: noqa: INP001, T201
"""Cấp quyền cho role app của PostgreSQL production (story 10.1; mục hoãn spec 1.6A).

/start của django chạy file này bằng role chủ (POSTGRES_USER) sau migrate, mỗi lần khởi
động; mọi câu lệnh đều chạy lại được (idempotent):

- tạo role app (POSTGRES_APP_USER) nếu chưa có, đặt lại mật khẩu theo env;
- cấp đọc ghi trên mọi bảng, sequence hiện có, và mặc định cho bảng, sequence role chủ
  tạo sau này;
- REVOKE UPDATE, DELETE, TRUNCATE trên hai sổ nhật ký chỉ ghi thêm (AD-10). Role app
  không sở hữu bảng nên không tắt được trigger chỉ-ghi-thêm.

Thiếu POSTGRES_APP_USER thì không làm gì (app chạy bằng role chủ như trước).
"""

import os
import sys

import psycopg
from psycopg import sql

APPEND_ONLY_TABLES = ("audit_auditentry", "audit_operationevent")


def apply(
    conn: psycopg.Connection,
    owner: str,
    app_user: str,
    app_password: str,
    db: str,
) -> None:
    """Tạo/đổi mật khẩu role app, cấp quyền, REVOKE trên hai sổ nhật ký, trên `conn`
    đang mở. Không commit: người gọi bọc trong một transaction, nên không có lúc nào
    role app còn UPDATE/DELETE trên sổ nhật ký giữa GRANT và REVOKE, và lỗi giữa chừng
    thì không đổi gì (CREATE/ALTER ROLE, GRANT, REVOKE đều theo transaction trong
    PostgreSQL)."""
    app = sql.Identifier(app_user)
    owner_id = sql.Identifier(owner)
    exists = conn.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = %s",
        [app_user],
    ).fetchone()
    verb = sql.SQL("ALTER ROLE") if exists else sql.SQL("CREATE ROLE")
    statements = [
        sql.SQL(
            "{} {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION",
        ).format(verb, app, sql.Literal(app_password)),
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(db), app),
        sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(app),
        sql.SQL(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}",
        ).format(app),
        sql.SQL(
            "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {}",
        ).format(app),
        sql.SQL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
            "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}",
        ).format(owner_id, app),
        sql.SQL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA public "
            "GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {}",
        ).format(owner_id, app),
        sql.SQL("REVOKE TRUNCATE ON ALL TABLES IN SCHEMA public FROM {}").format(app),
        sql.SQL("REVOKE UPDATE, DELETE, TRUNCATE ON {} FROM {}").format(
            sql.SQL(", ").join(sql.Identifier(t) for t in APPEND_ONLY_TABLES),
            app,
        ),
    ]
    for statement in statements:
        conn.execute(statement)


def main() -> int:
    app_user = os.environ.get("POSTGRES_APP_USER", "").strip()
    if not app_user:
        print("app_role: không có POSTGRES_APP_USER, app chạy bằng role chủ.")
        return 0
    app_password = os.environ.get("POSTGRES_APP_PASSWORD", "")
    if not app_password:
        print("app_role: thiếu POSTGRES_APP_PASSWORD.", file=sys.stderr)
        return 1
    owner = os.environ["POSTGRES_USER"]
    if app_user == owner:
        print("app_role: POSTGRES_APP_USER phải khác POSTGRES_USER.", file=sys.stderr)
        return 1

    db = os.environ["POSTGRES_DB"]
    with (
        psycopg.connect(
            host=os.environ.get("POSTGRES_HOST", "postgres"),
            port=os.environ.get("POSTGRES_PORT", "5432"),
            dbname=db,
            user=owner,
            password=os.environ["POSTGRES_PASSWORD"],
            autocommit=True,
        ) as conn,
        conn.transaction(),
    ):
        # Một transaction: role, GRANT và REVOKE cùng commit hoặc cùng không.
        apply(conn, owner, app_user, app_password, db)
    print(
        f"app_role: đã cấp quyền cho role app '{app_user}', REVOKE UPDATE, DELETE, "
        f"TRUNCATE trên {', '.join(APPEND_ONLY_TABLES)}.",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
