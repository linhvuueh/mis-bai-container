"""Lệnh dev `reset_e2e_created_accounts`: xóa tài khoản do tài khoản `e2e-*` tạo (theo
nhật ký `USER_CREATE`), kèm doanh nghiệp không còn ai dùng; chỉ khi DEBUG=True."""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import ProtectedError

from mis.audit.models import AuditEntry
from mis.common.actors import SYSTEM
from mis.common.actors import user_actor
from mis.common.roles import Role
from mis.identity import services
from mis.identity.models import Company
from mis.identity.models import User
from mis.identity.rules.accounts import CompanyData
from mis.identity.rules.accounts import NewAccount
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db


def _run() -> str:
    out = StringIO()
    call_command("reset_e2e_created_accounts", stdout=out)
    return out.getvalue()


def _create(
    actor_user: User | None,
    username: str,
    role: Role,
    *,
    tax_code: str = "",
) -> None:
    """Tạo tài khoản qua `create_account` như màn Tài khoản (ghi `USER_CREATE`)."""
    actor = user_actor(actor_user) if actor_user is not None else SYSTEM
    if role == Role.CUSTOMER:
        new = NewAccount(
            username=username,
            role=role,
            company=CompanyData(
                name=f"Công ty {username}",
                tax_code=tax_code,
                contact_person="Nguyễn Thanh Trúc",
                contact_phone="0901234567",
            ),
        )
    else:
        new = NewAccount(username=username, role=role, name=f"Nhân viên {username}")
    services.create_account(actor, new)


@pytest.fixture
def accounts(settings):
    settings.DEBUG = True
    e2e_admin = UserFactory.create(username="e2e-dieu-do", role=Role.DISPATCHER_ADMIN)
    real_admin = UserFactory.create(username="quantri", role=Role.DISPATCHER_ADMIN)
    # Do test e2e tạo: nhân viên và khách hàng (kèm doanh nghiệp).
    _create(e2e_admin, "a27test0001abc", Role.GATE)
    _create(e2e_admin, "a27test0002abc", Role.RTG_OPERATOR)
    _create(e2e_admin, "a27test0003abc", Role.CUSTOMER, tax_code="0100000001")
    # Do người thật tạo, kể cả tên đăng nhập trông giống tên ngẫu nhiên: giữ.
    _create(real_admin, "gate001", Role.GATE)
    _create(real_admin, "a27nguoithat01", Role.CUSTOMER, tax_code="0100000002")
    # Tài khoản cố định e2e do hệ thống tạo: giữ.
    _create(None, "e2e-vao-thang", Role.GATE)
    return e2e_admin, real_admin


def test_deletes_accounts_created_by_e2e_accounts_and_their_companies(accounts):
    audit_before = AuditEntry.objects.count()

    output = _run()

    assert set(User.objects.values_list("username", flat=True)) == {
        "e2e-dieu-do",
        "quantri",
        "gate001",
        "a27nguoithat01",
        "e2e-vao-thang",
    }
    # Doanh nghiệp của khách hàng test bị xóa theo; của khách hàng thật còn.
    assert list(Company.objects.values_list("tax_code", flat=True)) == ["0100000002"]
    # Lệnh dev không ghi nhật ký; nhật ký cũ giữ nguyên.
    assert AuditEntry.objects.count() == audit_before
    created = "a27test0001abc, a27test0002abc, a27test0003abc"
    assert f"Đã xóa 3 tài khoản do e2e tạo ({created})." in output


def test_protected_account_is_kept_and_reported_others_still_deleted(
    accounts,
    monkeypatch,
):
    """Tài khoản bị dữ liệu khác giữ lại (PROTECT): bỏ qua và báo tên; doanh nghiệp của
    nó còn; các tài khoản khác vẫn bị xóa (mỗi tài khoản một transaction)."""
    original_delete = User.delete

    def delete(self, *args, **kwargs):
        if self.username == "a27test0003abc":
            msg = "Còn dữ liệu trỏ tới."
            raise ProtectedError(msg, set())
        return original_delete(self, *args, **kwargs)

    monkeypatch.setattr(User, "delete", delete)

    output = _run()

    usernames = set(User.objects.values_list("username", flat=True))
    assert "a27test0003abc" in usernames
    assert not usernames & {"a27test0001abc", "a27test0002abc"}
    assert set(Company.objects.values_list("tax_code", flat=True)) == {
        "0100000001",
        "0100000002",
    }
    assert "Giữ lại 1 tài khoản do e2e tạo (còn dữ liệu trỏ tới): a27test0003abc." in (
        output
    )
    assert "Đã xóa 2 tài khoản do e2e tạo" in output


def test_e2e_actor_changing_a_real_account_does_not_mark_it(accounts):
    """Chỉ `USER_CREATE` đánh dấu tài khoản: tác nhân e2e khóa tài khoản thật thì tài
    khoản đó vẫn còn."""
    e2e_admin, _ = accounts
    services.lock_account(
        user_actor(e2e_admin),
        User.objects.get(username="gate001").pk,
        "Thử khóa",
    )

    _run()

    assert User.objects.filter(username="gate001").exists()


def test_real_user_named_like_e2e_is_not_an_e2e_actor(accounts):
    """Tác nhân e2e là đúng các tên của `reset_e2e_accounts`, không theo tiền tố: người
    thật tên `e2e-nguoi-that` tạo tài khoản thì tài khoản đó còn."""
    real = UserFactory.create(username="e2e-nguoi-that", role=Role.DISPATCHER_ADMIN)
    _create(real, "gate009", Role.GATE)

    _run()

    assert User.objects.filter(username__in=["e2e-nguoi-that", "gate009"]).count() == 2  # noqa: PLR2004


def test_second_run_has_nothing_to_delete(accounts):
    _run()

    output = _run()

    assert "Không có tài khoản do e2e tạo nào để xóa." in output
    assert User.objects.count() == 5  # noqa: PLR2004


def test_refuses_when_debug_is_off(accounts, settings):
    settings.DEBUG = False

    with pytest.raises(CommandError, match="DEBUG=True"):
        _run()

    assert User.objects.filter(username__startswith="a27test").count() == 3  # noqa: PLR2004
