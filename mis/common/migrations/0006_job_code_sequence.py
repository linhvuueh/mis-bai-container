# Viết tay (story 5.2 phần A): sequence PostgreSQL của tiền tố `J` (job tối ưu,
# `optimization.OptimizationJob.code`), cùng mẫu với `0004_code_sequences`. Tên chép
# cứng (migration không import code đang chạy); `common/tests/test_codes.py` kiểm mọi
# `CodePrefix` đều có sequence.

from django.db import migrations

PREFIXES = ("j",)

CREATE_SQL = "\n".join(
    f"CREATE SEQUENCE common_code_{prefix}_seq START WITH 1 INCREMENT BY 1 NO CYCLE;"
    for prefix in PREFIXES
)
DROP_SQL = "\n".join(
    f"DROP SEQUENCE IF EXISTS common_code_{prefix}_seq;" for prefix in PREFIXES
)


class Migration(migrations.Migration):
    dependencies = [
        ("common", "0005_work_order_code_sequence"),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_SQL, reverse_sql=DROP_SQL),
    ]
