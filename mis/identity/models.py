from django.contrib.auth.models import AbstractUser
from django.db.models import PROTECT
from django.db.models import BooleanField
from django.db.models import CharField
from django.db.models import CheckConstraint
from django.db.models import DateTimeField
from django.db.models import ForeignKey
from django.db.models import Func
from django.db.models import Model
from django.db.models import OneToOneField
from django.db.models import PositiveIntegerField
from django.db.models import Q
from django.db.models import UniqueConstraint
from django.utils.translation import gettext_lazy as _

from mis.common.roles import Role
from mis.common.scopes import ExtScope


class Company(Model):
    """Doanh nghiệp của một tài khoản Khách hàng (FR-22, story 1.7).

    Mỗi tài khoản Khách hàng có doanh nghiệp riêng. Định dạng mã số thuế và số điện
    thoại kiểm ở `identity/rules/accounts.py`; CSDL giữ mã số thuế duy nhất.
    """

    name = CharField("Tên doanh nghiệp", max_length=255)
    tax_code = CharField("Mã số thuế", max_length=14)
    contact_person = CharField("Người liên hệ", max_length=255)
    contact_phone = CharField("Số điện thoại liên hệ", max_length=32)

    class Meta:
        verbose_name = "Doanh nghiệp"
        verbose_name_plural = "Doanh nghiệp"
        constraints = [
            # Tên ràng buộc được services đọc khi hai yêu cầu đồng thời cùng ghi một mã
            # số thuế (lỗi trùng trả 422 theo trường, không 500).
            UniqueConstraint(
                fields=["tax_code"],
                name="identity_company_tax_code_unique",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class User(AbstractUser):
    """
    Tài khoản người dùng của MIS. Mỗi tài khoản có đúng một vai trò (FR-22), không có
    vai trò mặc định. Tài khoản Khách hàng (và chỉ nó) gắn một doanh nghiệp.
    """

    # First and last name do not cover name patterns around the globe
    name = CharField(_("Name of User"), blank=True, max_length=255)
    first_name = None  # type: ignore[assignment]
    last_name = None  # type: ignore[assignment]
    role = CharField("Vai trò", max_length=32, choices=Role.choices())
    # Tài khoản gốc và tài khoản cấp mật khẩu tạm phải đặt mật khẩu mới ở lần đăng
    # nhập đầu (FR-23); story 1.3 chặn API theo cờ này.
    must_change_password = BooleanField("Phải đổi mật khẩu", default=False)
    # Mỗi tài khoản Khách hàng có doanh nghiệp riêng: một doanh nghiệp gắn tối đa một
    # tài khoản (OneToOne, CSDL giữ duy nhất).
    company = OneToOneField(
        Company,
        verbose_name="Doanh nghiệp",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="user",
    )
    # Sửa đồng thời (AD-17): tăng ở mỗi lần sửa có thay đổi qua service (kể cả khi chỉ
    # đổi thông tin doanh nghiệp); lưu với `version` cũ thì 409 STALE_VERSION. Đăng
    # nhập (ghi `last_login`) không làm tăng.
    version = PositiveIntegerField("Phiên bản", default=1)

    # `createsuperuser` hỏi cả vai trò.
    REQUIRED_FIELDS = ["email", "role"]

    class Meta(AbstractUser.Meta):
        constraints = [
            # CSDL từ chối vai trò rỗng hoặc ngoài enum, kể cả khi ghi không qua form.
            CheckConstraint(
                condition=Q(role__in=[role.value for role in Role]),
                name="identity_user_role_valid",
            ),
            # Khách hàng khi và chỉ khi có doanh nghiệp.
            CheckConstraint(
                condition=(
                    Q(role=Role.CUSTOMER.value, company__isnull=False)
                    | (~Q(role=Role.CUSTOMER.value) & Q(company__isnull=True))
                ),
                name="identity_user_company_iff_customer",
            ),
        ]


# Tên ràng buộc "mỗi phạm vi tối đa một key đang hoạt động"; services đọc tên này khi
# hai lần cấp đồng thời cùng qua bước kiểm (409, không 500).
API_KEY_ONE_ACTIVE_PER_SCOPE = "identity_apikey_one_active_per_scope"


class ApiKey(Model):
    """API key của một hệ thống ngoài (AD-16, FR-28; story 7.1).

    Chỉ lưu SHA-256 của chuỗi key (`digest`); chuỗi key chỉ trả một lần lúc cấp. Mỗi key
    đúng một phạm vi; mỗi phạm vi tối đa một key chưa thu hồi (CSDL giữ). Luật sinh key,
    băm, định dạng ở `identity/rules/api_keys.py`.
    """

    scope = CharField("Phạm vi", max_length=16, choices=ExtScope.choices())
    # Phần đầu công khai của chuỗi key (12 ký tự, `mis_…`), để nhận diện key.
    prefix = CharField("Tiền tố", max_length=16)
    digest = CharField("Bản băm SHA-256", max_length=64, unique=True)
    created_by = ForeignKey(
        User,
        verbose_name="Người cấp",
        on_delete=PROTECT,
        related_name="+",
    )
    # Đồng hồ hệ thống `mis_now()` (AD-10, `mis/common/clock.py`).
    created_at = DateTimeField(
        "Thời điểm cấp",
        db_default=Func(function="mis_now", output_field=DateTimeField()),
    )
    revoked_at = DateTimeField("Thời điểm thu hồi", null=True, blank=True)
    revoked_by = ForeignKey(
        User,
        verbose_name="Người thu hồi",
        on_delete=PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    # Lần dùng cuối, cập nhật tối đa mỗi 60 giây cho mỗi key (`resolve_api_key`).
    last_used_at = DateTimeField("Lần dùng cuối", null=True, blank=True)

    class Meta:
        verbose_name = "API key"
        verbose_name_plural = "API key"
        constraints = [
            CheckConstraint(
                condition=Q(scope__in=[scope.value for scope in ExtScope]),
                name="identity_apikey_scope_valid",
            ),
            UniqueConstraint(
                fields=["scope"],
                condition=Q(revoked_at__isnull=True),
                name=API_KEY_ONE_ACTIVE_PER_SCOPE,
            ),
        ]

    def __str__(self) -> str:
        return f"{self.scope} {self.prefix}…"
