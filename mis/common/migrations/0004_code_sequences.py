# Viết tay (story 3.2): sequence PostgreSQL của mã nghiệp vụ `common.codes.next_code`,
# mỗi tiền tố một sequence. Tên chép cứng (migration không import code đang chạy);
# `common/tests/test_codes.py` kiểm mọi `CodePrefix` đều có sequence.

from django.db import migrations

PREFIXES = ("gd", "lx")

CREATE_SQL = "\n".join(
    f"CREATE SEQUENCE common_code_{prefix}_seq START WITH 1 INCREMENT BY 1 NO CYCLE;"
    for prefix in PREFIXES
)
DROP_SQL = "\n".join(
    f"DROP SEQUENCE IF EXISTS common_code_{prefix}_seq;" for prefix in PREFIXES
)


class Migration(migrations.Migration):
    dependencies = [
        ("common", "0003_import_commit_batch"),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_SQL, reverse_sql=DROP_SQL),
    ]
