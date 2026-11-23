"""Form cho Django admin. Giao diện người dùng là SPA, không có form HTML."""

from django.contrib.auth import forms as admin_forms
from django.utils.translation import gettext_lazy as _

from .models import User


class UserAdminChangeForm(admin_forms.UserChangeForm):
    class Meta(admin_forms.UserChangeForm.Meta):
        model = User


class UserAdminCreationForm(admin_forms.AdminUserCreationForm):
    """Form tạo User trong trang admin."""

    class Meta(admin_forms.UserCreationForm.Meta):
        model = User
        # Mỗi tài khoản có đúng một vai trò, không mặc định (FR-22); Khách hàng chọn
        # thêm doanh nghiệp.
        fields = ("username", "role", "company")
        error_messages = {
            "username": {"unique": _("This username has already been taken.")},
        }
