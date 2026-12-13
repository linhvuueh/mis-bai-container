"""Lệnh dev `reset_e2e_accounts`: tạo lại các tài khoản e2e, chỉ khi DEBUG=True."""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from mis.common.actors import SYSTEM
from mis.common.roles import Role
from mis.common.scopes import ExtScope
from mis.identity import services
from mis.identity.models import ApiKey
from mis.identity.models import Company
from mis.identity.models import User
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

PASSWORD = "E2e-mat-khau-test-1"  # noqa: S105

# Tên đăng nhập -> (vai trò, cờ phải đổi mật khẩu). e2e dựa vào đúng các tên này.
EXPECTED_ACCOUNTS = {
    "e2e-vao-thang": (Role.GATE, False),
    "e2e-khach-hang": (Role.CUSTOMER, False),
    "e2e-rtg": (Role.RTG_OPERATOR, False),
    "e2e-dieu-do": (Role.DISPATCHER_ADMIN, False),
    "e2e-quan-ly": (Role.MANAGER, False),
    "e2e-doi-mat-khau": (Role.MANAGER, True),
}


@pytest.fixture
def e2e_env(monkeypatch, settings):
    settings.DEBUG = True
    monkeypatch.setenv("MIS_E2E_PASSWORD", PASSWORD)


def _run() -> str:
    out = StringIO()
    call_command("reset_e2e_accounts", stdout=out)
    return out.getvalue()


def test_creates_the_fixed_accounts(e2e_env):
    output = _run()

    users = User.objects.filter(username__startswith="e2e-")
    assert {
        user.username: (user.role, user.must_change_password) for user in users
    } == EXPECTED_ACCOUNTS
    assert all(user.check_password(PASSWORD) for user in users)
    assert "Đã tạo lại tài khoản e2e" in output


def test_every_role_has_an_account_without_the_flag(e2e_env):
    """e2e kiểm màn đầu của từng vai trò bằng tài khoản không có cờ."""
    _run()

    roles = set(
        User.objects.filter(
            username__startswith="e2e-",
            must_change_password=False,
        ).values_list("role", flat=True),
    )
    assert roles == {role.value for role in Role}


def test_rerun_restores_state_changed_by_a_previous_run(e2e_env):
    _run()
    flagged = User.objects.get(username="e2e-doi-mat-khau")
    flagged.set_password("Da-doi-o-lan-truoc-1")
    flagged.must_change_password = False
    flagged.save()

    _run()

    flagged = User.objects.get(username="e2e-doi-mat-khau")
    assert flagged.must_change_password is True
    assert flagged.check_password(PASSWORD)
    assert User.objects.filter(username__startswith="e2e-").count() == len(
        EXPECTED_ACCOUNTS,
    )


def test_customer_account_has_its_own_company_and_rerun_restores_it(e2e_env):
    """Khách hàng khi và chỉ khi có doanh nghiệp (story 1.7): tài khoản e2e Khách hàng
    có một doanh nghiệp giả lập; chạy lại thì giữ doanh nghiệp đó, ghi lại thông tin."""
    _run()
    customer = User.objects.select_related("company").get(username="e2e-khach-hang")
    first_company_id = customer.company_id
    assert first_company_id is not None
    customer.company.name = "Đã sửa ở lần trước"
    customer.company.save()
    customer.name = "Tên đã sửa"
    customer.save()

    _run()

    customer = User.objects.select_related("company").get(username="e2e-khach-hang")
    assert customer.company_id == first_company_id
    assert customer.company.name == "Doanh nghiệp giả lập e2e-khach-hang"
    assert Company.objects.count() == 1
    # Tên hiển thị vẫn là tên đăng nhập (e2e đọc tên này ở top bar).
    assert customer.name == ""
    staff = User.objects.filter(username__startswith="e2e-").exclude(role=Role.CUSTOMER)
    assert all(user.company_id is None for user in staff)


def test_rerun_keeps_accounts_referenced_by_their_history(e2e_env):
    """Lịch sử trỏ tới user bằng PROTECT (vd. API key do e2e-dieu-do tạo): chạy lại vẫn
    được, user giữ nguyên id, khóa hay cờ do test trước đặt được gỡ."""
    _run()
    admin = User.objects.get(username="e2e-dieu-do")
    ApiKey.objects.create(
        scope=next(iter(ExtScope)).value,
        prefix="mis_e2etest0",
        digest="x" * 64,
        created_by=admin,
    )
    admin.is_active = False
    admin.save()

    _run()

    again = User.objects.get(username="e2e-dieu-do")
    assert again.pk == admin.pk
    assert again.is_active is True
    assert again.check_password(PASSWORD)


def test_other_accounts_are_untouched(e2e_env):
    root = UserFactory.create(username="quantri", must_change_password=True)

    _run()

    root.refresh_from_db()
    assert root.must_change_password is True


def test_refuses_when_debug_is_false(monkeypatch, settings):
    settings.DEBUG = False
    monkeypatch.setenv("MIS_E2E_PASSWORD", PASSWORD)
    existing = UserFactory.create(
        username="e2e-doi-mat-khau",
        must_change_password=False,
    )

    with pytest.raises(CommandError) as excinfo:
        _run()

    assert "DEBUG=True" in str(excinfo.value)
    existing.refresh_from_db()
    assert existing.must_change_password is False
    assert not User.objects.filter(username="e2e-vao-thang").exists()


@pytest.mark.parametrize(
    "value",
    [None, "", "   "],
    ids=["thieu", "rong", "khoang-trang"],
)
def test_refuses_without_password_variable(monkeypatch, settings, value):
    settings.DEBUG = True
    monkeypatch.delenv("MIS_E2E_PASSWORD", raising=False)
    if value is not None:
        monkeypatch.setenv("MIS_E2E_PASSWORD", value)

    with pytest.raises(CommandError) as excinfo:
        _run()

    assert str(excinfo.value) == "Thiếu biến môi trường MIS_E2E_PASSWORD"
    assert not User.objects.exists()


def test_refuses_password_shorter_than_the_minimum(monkeypatch, settings):
    settings.DEBUG = True
    monkeypatch.setenv("MIS_E2E_PASSWORD", "x" * (settings.PASSWORD_MIN_LENGTH - 1))

    with pytest.raises(CommandError) as excinfo:
        _run()

    message = str(excinfo.value)
    assert "MIS_E2E_PASSWORD" in message
    assert f"ít nhất {settings.PASSWORD_MIN_LENGTH} ký tự" in message
    assert not User.objects.exists()


def test_service_refuses_when_debug_is_false(settings):
    """Service xóa hẳn user, nên tự chặn khi DEBUG=False (không chỉ nhờ lệnh)."""
    settings.DEBUG = False
    existing = UserFactory.create(username="e2e-vao-thang", role=Role.GATE)
    spec = services.AccountSpec(
        username="e2e-vao-thang",
        role=Role.GATE,
        must_change_password=False,
    )

    with pytest.raises(RuntimeError, match="DEBUG=True"):
        services.recreate_accounts(SYSTEM, [spec], PASSWORD)

    assert User.objects.get(username="e2e-vao-thang").pk == existing.pk
