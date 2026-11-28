# Viết tay (story 4.2 phần A): sequence PostgreSQL cấp `SlotClaim.seq` cho claim
# `RESERVED` (`yard.services.reserve`). `seq` tăng theo thứ tự giữ chỗ; nhân HC dùng nó
# cho HC-2 (claim giữ chỗ chỉ đỡ claim giữ chỗ được tạo sau). `nextval` không rollback:
# số bị bỏ qua là chấp nhận được, không bao giờ trùng. Tên chép cứng ở
# `yard.services.SEQ_SEQUENCE`.

from django.db import migrations

CREATE_SQL = "CREATE SEQUENCE yard_slotclaim_seq START WITH 1 INCREMENT BY 1 NO CYCLE;"
DROP_SQL = "DROP SEQUENCE IF EXISTS yard_slotclaim_seq;"


class Migration(migrations.Migration):
    dependencies = [
        ("yard", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(sql=CREATE_SQL, reverse_sql=DROP_SQL),
    ]
