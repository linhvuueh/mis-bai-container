"""`manage.py migrate` của Django, với `transaction_timeout` dài (story 8.6 A).

Mọi kết nối mang `transaction_timeout` (`MIS_TRANSACTION_TIMEOUT_MS`, AD-10). Hiện chưa
có migration dữ liệu dài (chỉ `identity/0004` gán công ty cho vài tài khoản khách),
nhưng thao tác lược đồ trên bảng lớn (tạo index, thêm ràng buộc trên sổ chỉ ghi thêm)
lớn dần theo dữ liệu và chờ khóa của tiến trình khác. Dịch vụ `django` chạy `migrate`
trong `/start`: migration bị ngắt giữa chừng thì django không khởi động được.
Migration không ghi OperationEvent, nên nâng ở đây không ảnh hưởng cửa sổ ổn định.
Lệnh nâng lên `MIS_LONG_TRANSACTION_TIMEOUT_MS` (vẫn hữu hạn: migration chờ khóa mãi
thì cũng dừng) trên kết nối của `--database` trước khi chạy và trả lại khi xong (cả
khi test runner tạo CSDL test).
"""

from django.core.management.commands.migrate import Command as MigrateCommand

from mis.common.settle import long_transaction_timeout


class Command(MigrateCommand):
    def handle(self, *args, **options):
        with long_transaction_timeout(options["database"]):
            return super().handle(*args, **options)
