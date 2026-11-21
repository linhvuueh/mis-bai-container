from django.contrib.auth.models import AbstractUser
from django.db.models import BooleanField
from django.db.models import CharField
from django.db.models import CheckConstraint
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from mis.common.roles import Role


class User(AbstractUser):
    """
    Tài khoản người dùng của MIS. Mỗi tài khoản có đúng một vai trò (FR-22), không có
    vai trò mặc định. Doanh nghiệp của Khách hàng được thêm ở story 1.7.
    """

    # First and last name do not cover name patterns around the globe
    name = CharField(_("Name of User"), blank=True, max_length=255)
    first_name = None  # type: ignore[assignment]
    last_name = None  # type: ignore[assignment]
    role = CharField("Vai trò", max_length=32, choices=Role.choices())
    # Tài khoản gốc và tài khoản cấp mật khẩu tạm phải đặt mật khẩu mới ở lần đăng
    # nhập đầu (FR-23); story 1.3 chặn API theo cờ này.
    must_change_password = BooleanField("Phải đổi mật khẩu", default=False)

    # `createsuperuser` hỏi cả vai trò.
    REQUIRED_FIELDS = ["email", "role"]

    class Meta(AbstractUser.Meta):
        constraints = [
            # CSDL từ chối vai trò rỗng hoặc ngoài enum, kể cả khi ghi không qua form.
            CheckConstraint(
                condition=Q(role__in=[role.value for role in Role]),
                name="identity_user_role_valid",
            ),
        ]
