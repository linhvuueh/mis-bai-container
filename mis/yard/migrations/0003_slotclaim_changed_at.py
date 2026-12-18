# Viết tay (story 4.11 phần A): `SlotClaim.changed_at`, lần ghi gần nhất của dòng theo
# đồng hồ hệ thống `mis_now()` (hàm SQL tạo ở common/0008_clock_functions). Trigger
# `BEFORE INSERT OR UPDATE` đặt cột ở mọi lần ghi làm dòng đổi thật, kể cả `.update()`
# của ORM, nên không chỗ gọi nào phải nhớ ghi; ghi lại y nguyên thì giữ giờ cũ. Dòng có sẵn nhận giờ của lần migrate (db_default).
# Hoàn tác "Hoàn thành" (`yard.services.undo_move`) so cột này với `occurred_at` của
# sự kiện gốc (cùng đồng hồ, kể cả khi mô phỏng).

from django.db import migrations
from django.db import models

CREATE_SQL = """
CREATE FUNCTION yard_slotclaim_touch() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        BEGIN
            -- Ghi lại y nguyên (không cột nào đổi) không tính là thay đổi.
            IF TG_OP = 'INSERT' OR ROW(NEW.*) IS DISTINCT FROM ROW(OLD.*) THEN
                NEW.changed_at := mis_now();
            END IF;
            RETURN NEW;
        END
    $$;

CREATE TRIGGER yard_slotclaim_changed_at
    BEFORE INSERT OR UPDATE ON yard_slotclaim
    FOR EACH ROW EXECUTE FUNCTION yard_slotclaim_touch();
"""

DROP_SQL = """
DROP TRIGGER IF EXISTS yard_slotclaim_changed_at ON yard_slotclaim;
DROP FUNCTION IF EXISTS yard_slotclaim_touch();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("common", "0008_clock_functions"),
        ("yard", "0002_slotclaim_seq_sequence"),
    ]

    operations = [
        migrations.AddField(
            model_name="slotclaim",
            name="changed_at",
            field=models.DateTimeField(
                db_default=models.Func(
                    function="mis_now",
                    output_field=models.DateTimeField(),
                ),
                verbose_name="Thời điểm ghi",
            ),
        ),
        migrations.RunSQL(sql=CREATE_SQL, reverse_sql=DROP_SQL),
    ]
