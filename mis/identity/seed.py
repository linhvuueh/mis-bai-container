"""Phần dữ liệu mẫu của `identity` cho lệnh `manage.py seed_demo` (story 1.9).

Năm tài khoản demo, mỗi vai trò một, cùng mật khẩu MIS_DEMO_PASSWORD và không mang cờ
phải đổi mật khẩu. Tên doanh nghiệp, người liên hệ không mang chữ "(giả lập)" (quyết
định của tác giả 14/12/2026); dữ liệu mẫu nhận ra qua `reason` "Dữ liệu mẫu" của nhật
ký `USER_CREATE` (tác nhân Hệ thống) và mã số thuế 0000000001.

CSDL chưa có Điều độ/Quản trị nào thì tạo tài khoản gốc trước (như lệnh
`ensure_root_admin`, từ MIS_ROOT_USERNAME, MIS_ROOT_PASSWORD), trong cùng transaction:
nếu không, `misu` thành Điều độ/Quản trị duy nhất và `ensure_root_admin` không bao giờ
tạo tài khoản gốc nữa.

`MIS_SEED_PARTS` trong `config/settings/base.py` trỏ tới `DEMO_ACCOUNTS`.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from mis.common.roles import Role
from mis.common.services import SeedError
from mis.common.services import SeedPart
from mis.identity import services
from mis.identity.rules import accounts as account_rules
from mis.identity.rules.accounts import CompanyData
from mis.identity.rules.accounts import NewAccount

if TYPE_CHECKING:
    from mis.common.actors import Actor
    from mis.common.services import SeedOptions

# `reason` của nhật ký `USER_CREATE` mỗi tài khoản demo.
DEMO_REASON = "Dữ liệu mẫu"

# Tên đăng nhập viết thường, họ tên viết hoa đầu. Tài khoản Khách hàng lấy tên doanh
# nghiệp làm tên tài khoản (luật của story 1.7, `identity/rules/accounts.py`).
ACCOUNTS: tuple[NewAccount, ...] = (
    NewAccount(
        username="milu",
        role=Role.CUSTOMER,
        company=CompanyData(
            name="Milu",
            tax_code="0000000001",
            contact_person="Nguyễn Thị Mai",
            contact_phone="0900000001",
        ),
    ),
    NewAccount(username="miko", role=Role.GATE, name="Miko"),
    NewAccount(username="milo", role=Role.RTG_OPERATOR, name="Milo"),
    NewAccount(username="misu", role=Role.DISPATCHER_ADMIN, name="Misu"),
    NewAccount(username="mina", role=Role.MANAGER, name="Mina"),
)


def _ensure_root(actor: Actor) -> list[str]:
    """Tạo tài khoản gốc khi chưa có Điều độ/Quản trị nào; thiếu biến thì
    `SeedError`."""
    if services.has_dispatcher_admin():
        return []
    if missing := account_rules.missing_root_variables(os.environ):
        names = ", ".join(missing)
        raise SeedError(account_rules.SEED_ROOT_MISSING.format(names=names))
    username = os.environ[account_rules.ROOT_USERNAME_VAR].strip()
    services.ensure_root_admin_core(
        actor,
        username=username,
        password=os.environ[account_rules.ROOT_PASSWORD_VAR],
    )
    return [f"{username} (tài khoản gốc, phải đổi mật khẩu ở lần đăng nhập đầu)"]


def _write_accounts(actor: Actor, options: SeedOptions) -> list[str]:
    created = _ensure_root(actor)
    for new in ACCOUNTS:
        account = services.create_seed_account_core(
            actor,
            new,
            password=options.demo_password,
            reason=DEMO_REASON,
        )
        created.append(f"{account.username} ({account.role.label})")
    return created


DEMO_ACCOUNTS = SeedPart(
    label="Tài khoản demo",
    existing_data=services.seed_existing_data,
    write=_write_accounts,
)
