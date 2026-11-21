from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('identity', '0001_initial'),
    ]

    operations = [
        # Model không có vai trò mặc định; hàng có sẵn (nếu có) nhận Điều độ/Quản trị.
        migrations.AddField(
            model_name='user',
            name='role',
            field=models.CharField(choices=[('CUSTOMER', 'Khách hàng'), ('GATE', 'GATE'), ('RTG_OPERATOR', 'Lái RTG'), ('DISPATCHER_ADMIN', 'Điều độ/Quản trị'), ('MANAGER', 'Quản lý')], default='DISPATCHER_ADMIN', max_length=32, verbose_name='Vai trò'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='user',
            name='must_change_password',
            field=models.BooleanField(default=False, verbose_name='Phải đổi mật khẩu'),
        ),
        migrations.AddConstraint(
            model_name='user',
            constraint=models.CheckConstraint(condition=models.Q(('role__in', ['CUSTOMER', 'GATE', 'RTG_OPERATOR', 'DISPATCHER_ADMIN', 'MANAGER'])), name='identity_user_role_valid'),
        ),
    ]
