# Viết tay (story 8.7 phần A): ba hàm SQL của đồng hồ hệ thống (AD-10,
# `mis/common/clock.py`). Không đặt `mis.sim_now` thì `mis_now()` = `now()`,
# `mis_statement_now()` = `statement_timestamp()`, `mis_simulated()` = false.
# Migration `AlterField` của các app (db_default dùng `mis_now()`) phụ thuộc migration
# này.

from django.db import migrations

CREATE_SQL = """
CREATE FUNCTION mis_now() RETURNS timestamptz
    LANGUAGE sql STABLE
    AS $$
        SELECT coalesce(
            nullif(current_setting('mis.sim_now', true), '')::timestamptz,
            now()
        )
    $$;

CREATE FUNCTION mis_statement_now() RETURNS timestamptz
    LANGUAGE sql STABLE
    AS $$
        SELECT coalesce(
            nullif(current_setting('mis.sim_now', true), '')::timestamptz,
            statement_timestamp()
        )
    $$;

CREATE FUNCTION mis_simulated() RETURNS boolean
    LANGUAGE sql STABLE
    AS $$ SELECT coalesce(current_setting('mis.sim_now', true), '') <> '' $$;
"""

DROP_SQL = """
DROP FUNCTION IF EXISTS mis_simulated();
DROP FUNCTION IF EXISTS mis_statement_now();
DROP FUNCTION IF EXISTS mis_now();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("common", "0007_vessel_plan_code_sequence"),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_SQL, reverse_sql=DROP_SQL),
    ]
