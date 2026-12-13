"""I/O Matrix story 1.9: lệnh `seed_demo` sinh 5 tài khoản demo.

Mỗi dòng backend của I/O Matrix có ít nhất một test (đánh dấu bằng tiêu đề mục). Gọi
lệnh bằng `call_command`; đăng nhập tài khoản demo qua endpoint allauth headless.
"""

from __future__ import annotations

import json
from dataclasses import replace
from http import HTTPStatus
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.utils.module_loading import import_string

from mis.audit.models import AuditEntry
from mis.common import services as common_services
from mis.common.actors import SYSTEM
from mis.common.roles import Role
from mis.identity import seed
from mis.identity import services
from mis.identity.models import Company
from mis.identity.models import User
from mis.identity.tests.factories import CompanyFactory
from mis.identity.tests.factories import UserFactory

pytestmark = pytest.mark.django_db

PASSWORD = "Demo-mat-khau-test-1"  # noqa: S105
ROOT = "quantri"
ROOT_PASSWORD = "Mat-khau-goc-1"  # noqa: S105
LOGIN_URL = "/api/_allauth/browser/v1/auth/login"
ME_URL = "/api/me"
ACCOUNTS_URL = "/api/accounts"
DEMO_REASON = "Dữ liệu mẫu (giả lập)"

# Tên đăng nhập -> (họ tên hiển thị, vai trò). Khách hàng lấy tên doanh nghiệp làm tên.
EXPECTED = {
    "milu": ("Milu (giả lập)", Role.CUSTOMER),
    "miko": ("Miko", Role.GATE),
    "milo": ("Milo", Role.RTG_OPERATOR),
    "misu": ("Misu", Role.DISPATCHER_ADMIN),
    "mina": ("Mina", Role.MANAGER),
}


@pytest.fixture(autouse=True)
def _local(settings):
    """Lệnh chỉ chạy khi DEBUG=True (pytest-django đặt DEBUG=False)."""
    settings.DEBUG = True


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("MIS_DEMO_PASSWORD", PASSWORD)


@pytest.fixture
def root_env(monkeypatch):
    monkeypatch.setenv("MIS_ROOT_USERNAME", ROOT)
    monkeypatch.setenv("MIS_ROOT_PASSWORD", ROOT_PASSWORD)


@pytest.fixture
def root() -> User:
    """CSDL mới: chỉ có tài khoản gốc (và nhật ký tạo nó), như sau lần khởi động đầu."""
    assert services.ensure_root_admin(SYSTEM, username=ROOT, password=ROOT_PASSWORD)
    return User.objects.get(username=ROOT)


def _run() -> str:
    out = StringIO()
    call_command("seed_demo", stdout=out)
    return out.getvalue()


def _demo_users():
    return User.objects.filter(username__in=EXPECTED)


def login(client: Client, username: str, password: str):
    # Tài khoản Khách hàng chỉ vào được ở lối khách hàng (header lối vào của form C2).
    customer = username in EXPECTED and EXPECTED[username][1] == Role.CUSTOMER
    return client.post(
        LOGIN_URL,
        data={"username": username, "password": password},
        content_type="application/json",
        HTTP_X_MIS_LOI_VAO="khach-hang" if customer else "noi-bo",
    )


def assert_nothing_written(root: User | None = None) -> None:
    expected_users = [root.username] if root is not None else []
    assert list(User.objects.values_list("username", flat=True)) == expected_users
    assert not Company.objects.exists()
    assert not AuditEntry.objects.filter(reason=DEMO_REASON).exists()


# ---------------------------------------------------------------------------
# Sinh dữ liệu.
# ---------------------------------------------------------------------------


def test_creates_the_five_demo_accounts_with_their_roles(root, demo_env):
    output = _run()

    users = _demo_users()
    assert {user.username: (user.name, user.role) for user in users} == EXPECTED
    assert all(user.must_change_password is False for user in users)
    assert all(user.is_active for user in users)
    assert all(user.check_password(PASSWORD) for user in users)
    assert all(PASSWORD not in user.password for user in users)
    assert User.objects.count() == len(EXPECTED) + 1
    for username in EXPECTED:
        assert username in output
    assert PASSWORD not in output


def test_milu_belongs_to_a_simulated_company(root, demo_env):
    _run()

    milu = User.objects.select_related("company").get(username="milu")
    company = milu.company
    assert company is not None
    assert (
        company.name,
        company.tax_code,
        company.contact_person,
        company.contact_phone,
    ) == (
        "Milu (giả lập)",
        "0000000001",
        "Người liên hệ giả lập",
        "0900000001",
    )
    assert Company.objects.count() == 1
    staff = _demo_users().exclude(role=Role.CUSTOMER)
    assert all(user.company_id is None for user in staff)


def test_each_account_has_a_user_create_entry_by_system_with_the_demo_reason(
    root,
    demo_env,
):
    _run()

    entries = AuditEntry.objects.filter(object_code__in=EXPECTED)
    assert entries.count() == len(EXPECTED)
    for entry in entries:
        user = User.objects.get(username=entry.object_code)
        assert entry.action == "USER_CREATE"
        assert (entry.actor_kind, entry.actor_id, entry.actor_label) == (
            "SYSTEM",
            None,
            "Hệ thống",
        )
        assert (entry.object_type, entry.object_id) == ("User", user.pk)
        assert entry.reason == DEMO_REASON
        assert entry.before is None
        assert entry.after["role"] == user.role
        assert entry.after["must_change_password"] is False
    # Cả lần chạy là một lời gọi `@entrypoint`: cùng một correlation_id.
    assert entries.values("correlation_id").distinct().count() == 1


def test_audit_entries_have_no_password_or_personal_data(root, demo_env):
    """Luật nhật ký của 1.7: họ tên, người liên hệ, số điện thoại chỉ ghi tên trường."""
    _run()

    milu_after = AuditEntry.objects.get(object_code="milu").after
    assert milu_after == {
        "role": "CUSTOMER",
        "company": "Milu (giả lập)",
        "tax_code": "0000000001",
        "must_change_password": False,
        "changed_personal_fields": ["contact_person", "contact_phone"],
    }
    assert AuditEntry.objects.get(object_code="miko").after == {
        "role": "GATE",
        "must_change_password": False,
        "changed_personal_fields": ["name"],
    }
    stored = json.dumps(list(AuditEntry.objects.values()), default=str)
    for secret in (PASSWORD, "Người liên hệ giả lập", "0900000001", '"Miko"'):
        assert secret not in stored
    for user in _demo_users():
        assert user.password not in stored


def test_fully_empty_database_gets_the_root_account_first(demo_env, root_env):
    """Chưa có cả tài khoản gốc: lệnh tạo tài khoản gốc trước (như ensure_root_admin),
    để misu không thành Điều độ/Quản trị duy nhất làm ensure_root_admin bỏ qua mãi."""
    output = _run()

    assert set(User.objects.values_list("username", flat=True)) == {*EXPECTED, ROOT}
    root = User.objects.get(username=ROOT)
    assert root.role == Role.DISPATCHER_ADMIN
    assert root.must_change_password is True
    assert root.check_password(ROOT_PASSWORD)
    assert root.pk < User.objects.get(username="misu").pk
    root_entry = AuditEntry.objects.get(object_code=ROOT)
    assert (root_entry.action, root_entry.actor_kind, root_entry.reason) == (
        "USER_CREATE",
        "SYSTEM",
        "",
    )
    assert f"{ROOT} (tài khoản gốc, phải đổi mật khẩu ở lần đăng nhập đầu)" in output
    assert ROOT_PASSWORD not in output
    # Khởi động lại container: ensure_root_admin thấy đã có quản trị, không tạo thêm.
    assert not services.ensure_root_admin(
        SYSTEM,
        username="khac",
        password=ROOT_PASSWORD,
    )


@pytest.mark.parametrize(
    ("env", "missing"),
    [
        ({"MIS_ROOT_USERNAME": ROOT}, "MIS_ROOT_PASSWORD"),
        ({"MIS_ROOT_PASSWORD": ROOT_PASSWORD}, "MIS_ROOT_USERNAME"),
        ({}, "MIS_ROOT_USERNAME, MIS_ROOT_PASSWORD"),
    ],
    ids=["thieu-mat-khau", "thieu-ten", "thieu-ca-hai"],
)
def test_fully_empty_database_without_root_variables_writes_nothing(
    demo_env,
    monkeypatch,
    env,
    missing,
):
    monkeypatch.delenv("MIS_ROOT_USERNAME", raising=False)
    monkeypatch.delenv("MIS_ROOT_PASSWORD", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(CommandError) as excinfo:
        _run()

    assert str(excinfo.value) == (
        "CSDL chưa có tài khoản Điều độ/Quản trị gốc nên seed_demo tạo nó trước, nhưng "
        f"thiếu biến môi trường {missing}. Không ghi gì."
    )
    assert excinfo.value.returncode != 0
    assert_nothing_written()
    assert not AuditEntry.objects.exists()


def test_root_variables_are_not_needed_when_the_root_exists(
    root,
    demo_env,
    monkeypatch,
):
    monkeypatch.delenv("MIS_ROOT_USERNAME", raising=False)
    monkeypatch.delenv("MIS_ROOT_PASSWORD", raising=False)

    _run()

    assert User.objects.count() == len(EXPECTED) + 1
    assert User.objects.filter(role=Role.DISPATCHER_ADMIN).count() == 2  # noqa: PLR2004


# ---------------------------------------------------------------------------
# Chỉ chạy ở local (DEBUG=True), trừ khi có cờ tường minh.
# ---------------------------------------------------------------------------


def test_refuses_when_debug_is_false(root, demo_env, settings):
    settings.DEBUG = False

    with pytest.raises(CommandError) as excinfo:
        _run()

    assert str(excinfo.value) == (
        "Lệnh seed_demo chỉ chạy khi DEBUG=True (môi trường local): tài khoản demo "
        "dùng chung một mật khẩu và không phải đổi mật khẩu. Chắc chắn đây là CSDL "
        "demo "
        "thì chạy lại với --allow-non-local. Không ghi gì."
    )
    assert excinfo.value.returncode != 0
    assert_nothing_written(root)


def test_allow_non_local_flag_runs_when_debug_is_false(root, demo_env, settings):
    settings.DEBUG = False

    call_command("seed_demo", "--allow-non-local", stdout=StringIO())

    assert _demo_users().count() == len(EXPECTED)


# ---------------------------------------------------------------------------
# Đăng nhập demo.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("username", list(EXPECTED))
def test_each_demo_account_logs_in_with_its_role_and_no_flag(root, demo_env, username):
    _run()
    client = Client()

    response = login(client, username, PASSWORD)

    assert response.status_code == HTTPStatus.OK, response.content
    assert response.json()["data"]["user"]["role"] == EXPECTED[username][1]
    me = client.get(ME_URL)
    assert me.status_code == HTTPStatus.OK
    assert me.json()["role"] == EXPECTED[username][1]
    assert me.json()["must_change_password"] is False


def test_misu_sees_the_five_demo_accounts_and_the_root_on_the_accounts_screen(
    root,
    demo_env,
):
    """Tiêu chí nghiệm thu: misu vào thẳng (không cờ); D11 có 5 tài khoản demo cùng
    tài khoản gốc."""
    _run()
    client = Client()
    assert login(client, "misu", PASSWORD).status_code == HTTPStatus.OK

    response = client.get(ACCOUNTS_URL)

    assert response.status_code == HTTPStatus.OK
    body = response.json()
    assert body["count"] == len(EXPECTED) + 1
    assert {item["username"] for item in body["items"]} == {*EXPECTED, ROOT}
    demo_statuses = {
        item["status"] for item in body["items"] if item["username"] in EXPECTED
    }
    assert demo_statuses == {"ACTIVE"}


# ---------------------------------------------------------------------------
# CSDL có dữ liệu.
# ---------------------------------------------------------------------------


def test_refuses_when_another_account_exists(root, demo_env):
    UserFactory.create(username="e2e-vao-thang", role=Role.GATE)

    with pytest.raises(CommandError) as excinfo:
        _run()

    message = str(excinfo.value)
    assert excinfo.value.returncode != 0
    assert "CSDL đã có dữ liệu" in message
    assert "1 tài khoản ngoài tài khoản gốc (e2e-vao-thang)" in message
    assert "không ghi gì" in message
    assert set(User.objects.values_list("username", flat=True)) == {
        ROOT,
        "e2e-vao-thang",
    }
    assert not AuditEntry.objects.filter(reason=DEMO_REASON).exists()


def test_refuses_when_a_company_exists(root, demo_env):
    CompanyFactory.create(name="Doanh nghiệp có sẵn")

    with pytest.raises(CommandError) as excinfo:
        _run()

    assert "1 doanh nghiệp" in str(excinfo.value)
    assert list(User.objects.values_list("username", flat=True)) == [ROOT]
    assert Company.objects.count() == 1
    assert not AuditEntry.objects.filter(reason=DEMO_REASON).exists()


def test_a_second_admin_counts_as_existing_data(root, demo_env):
    """Tài khoản gốc là Điều độ/Quản trị tạo sớm nhất; quản trị thứ hai là dữ liệu."""
    UserFactory.create(username="quantri2", role=Role.DISPATCHER_ADMIN)

    with pytest.raises(CommandError, match=r"\(quantri2\)"):
        _run()

    assert not _demo_users().exists()


def test_message_lists_a_few_usernames_and_the_total(root, demo_env):
    for index in range(7):
        UserFactory.create(username=f"nguoi-dung-{index}", role=Role.GATE)

    with pytest.raises(CommandError) as excinfo:
        _run()

    message = str(excinfo.value)
    assert "7 tài khoản ngoài tài khoản gốc (nguoi-dung-0" in message
    assert "nguoi-dung-4, …)" in message
    assert "nguoi-dung-5" not in message


# ---------------------------------------------------------------------------
# Chạy lại.
# ---------------------------------------------------------------------------


def test_second_run_is_refused_and_writes_nothing(root, demo_env):
    _run()
    users_before = list(User.objects.order_by("pk").values_list("pk", "password"))
    entries_before = AuditEntry.objects.count()

    with pytest.raises(CommandError) as excinfo:
        _run()

    message = str(excinfo.value)
    assert excinfo.value.returncode != 0
    assert "5 tài khoản ngoài tài khoản gốc (miko, milo, milu, mina, misu)" in message
    assert "1 doanh nghiệp" in message
    assert list(User.objects.order_by("pk").values_list("pk", "password")) == (
        users_before
    )
    assert AuditEntry.objects.count() == entries_before


# ---------------------------------------------------------------------------
# Thiếu mật khẩu demo.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [None, "", "   "],
    ids=["thieu", "rong", "khoang-trang"],
)
def test_refuses_without_the_password_variable(root, monkeypatch, value):
    monkeypatch.delenv("MIS_DEMO_PASSWORD", raising=False)
    if value is not None:
        monkeypatch.setenv("MIS_DEMO_PASSWORD", value)

    with pytest.raises(CommandError) as excinfo:
        _run()

    assert "Thiếu biến môi trường MIS_DEMO_PASSWORD" in str(excinfo.value)
    assert excinfo.value.returncode != 0
    assert_nothing_written(root)


def test_refuses_a_password_shorter_than_the_minimum(root, monkeypatch, settings):
    monkeypatch.setenv("MIS_DEMO_PASSWORD", "x" * (settings.PASSWORD_MIN_LENGTH - 1))

    with pytest.raises(CommandError) as excinfo:
        _run()

    message = str(excinfo.value)
    assert "MIS_DEMO_PASSWORD" in message
    assert f"ít nhất {settings.PASSWORD_MIN_LENGTH} ký tự" in message
    assert_nothing_written(root)


def test_password_of_exactly_the_minimum_length_is_accepted(
    root,
    monkeypatch,
    settings,
):
    password = "x" * settings.PASSWORD_MIN_LENGTH
    monkeypatch.setenv("MIS_DEMO_PASSWORD", password)

    _run()

    assert all(user.check_password(password) for user in _demo_users())


# ---------------------------------------------------------------------------
# Lỗi giữa chừng.
# ---------------------------------------------------------------------------


def test_failure_on_one_account_leaves_no_demo_account(root, demo_env, monkeypatch):
    real = services.create_seed_account_core

    def fail_on_misu(actor, new, **kwargs):
        if new.username == "misu":
            msg = "Lỗi giả lập khi ghi misu"
            raise RuntimeError(msg)
        return real(actor, new, **kwargs)

    monkeypatch.setattr(services, "create_seed_account_core", fail_on_misu)

    with pytest.raises(RuntimeError, match="Lỗi giả lập khi ghi misu"):
        _run()

    assert_nothing_written(root)


USERNAME_TAKEN_MESSAGE = (
    "Không tạo được tài khoản mẫu 'mina': tên đăng nhập này đã có, thường là tài khoản "
    "gốc đặt bằng MIS_ROOT_USERNAME. Tên tài khoản mẫu cố định, nên đổi "
    "MIS_ROOT_USERNAME sang tên khác rồi chạy seed_demo trên một CSDL mới. Không ghi "
    "gì."
)


def test_demo_username_taken_by_the_root_is_a_clear_error(demo_env):
    """MIS_ROOT_USERNAME trùng một tên demo: báo rõ tên nào và cách sửa, không còn tài
    khoản demo nào (các tài khoản ghi trước đó cũng rollback)."""
    services.ensure_root_admin(SYSTEM, username="mina", password=ROOT_PASSWORD)
    root = User.objects.get()

    with pytest.raises(CommandError) as excinfo:
        _run()

    assert str(excinfo.value) == USERNAME_TAKEN_MESSAGE
    assert_nothing_written(root)
    root.refresh_from_db()
    assert root.role == Role.DISPATCHER_ADMIN


def test_username_taken_found_only_when_writing_gets_the_same_message(
    demo_env,
    monkeypatch,
):
    """Trùng do ghi đồng thời (đã qua bước kiểm trùng, CSDL mới báo): cùng ngữ cảnh."""
    services.ensure_root_admin(SYSTEM, username="mina", password=ROOT_PASSWORD)
    root = User.objects.get()
    monkeypatch.setattr(
        services,
        "_checked_new_account",
        services.account_rules.normalize_new_account,
    )

    with pytest.raises(CommandError) as excinfo:
        _run()

    assert str(excinfo.value) == USERNAME_TAKEN_MESSAGE
    assert_nothing_written(root)


def test_invalid_demo_data_names_the_account_and_the_field(
    root,
    demo_env,
    monkeypatch,
):
    bad_milu = replace(
        seed.ACCOUNTS[0],
        company=replace(seed.ACCOUNTS[0].company, tax_code="12345"),
    )
    monkeypatch.setattr(seed, "ACCOUNTS", (bad_milu, *seed.ACCOUNTS[1:]))

    with pytest.raises(CommandError) as excinfo:
        _run()

    assert str(excinfo.value) == (
        "Không tạo được tài khoản mẫu 'milu'. company.tax_code: Mã số thuế gồm 10 chữ "
        "số, hoặc 10 chữ số, dấu gạch ngang và 3 chữ số. Không ghi gì."
    )
    assert_nothing_written(root)


# ---------------------------------------------------------------------------
# Mở rộng: danh sách phần dữ liệu (Epic 2 trở đi thêm phần mới).
# ---------------------------------------------------------------------------


def test_seed_parts_setting_lists_the_demo_accounts_part(settings):
    parts = [import_string(path) for path in settings.MIS_SEED_PARTS]

    assert parts[0] is seed.DEMO_ACCOUNTS
    assert all(isinstance(part, common_services.SeedPart) for part in parts)


def test_a_later_part_runs_after_the_accounts_in_the_same_transaction(
    root,
    demo_env,
    settings,
    monkeypatch,
):
    calls: list[str] = []

    def write_after_accounts(actor, options):
        # Phần sau thấy dữ liệu của phần trước (cùng transaction).
        calls.append(f"{actor.kind}:{_demo_users().count()}")
        return ["phần thử"]

    monkeypatch.setattr(
        seed,
        "LATER_PART",
        common_services.SeedPart(
            label="Phần thử",
            existing_data=list,
            write=write_after_accounts,
        ),
        raising=False,
    )
    settings.MIS_SEED_PARTS = (
        "mis.identity.seed.DEMO_ACCOUNTS",
        "mis.identity.seed.LATER_PART",
    )

    output = _run()

    assert calls == [f"SYSTEM:{len(EXPECTED)}"]
    assert "Đã tạo Phần thử: phần thử." in output


def test_existing_data_of_any_part_blocks_every_part(
    root,
    demo_env,
    settings,
    monkeypatch,
):
    monkeypatch.setattr(
        seed,
        "BUSY_PART",
        common_services.SeedPart(
            label="Phần đã có dữ liệu",
            existing_data=lambda: ["3 block bãi"],
            write=lambda actor, options: [],
        ),
        raising=False,
    )
    settings.MIS_SEED_PARTS = (
        "mis.identity.seed.DEMO_ACCOUNTS",
        "mis.identity.seed.BUSY_PART",
    )

    with pytest.raises(CommandError, match="3 block bãi"):
        _run()

    assert_nothing_written(root)


def test_a_part_failing_after_the_accounts_rolls_them_back(
    root,
    demo_env,
    settings,
    monkeypatch,
):
    def write_then_fail(actor, options):
        msg = "Phần sau lỗi"
        raise RuntimeError(msg)

    monkeypatch.setattr(
        seed,
        "FAILING_PART",
        common_services.SeedPart(
            label="Phần lỗi",
            existing_data=list,
            write=write_then_fail,
        ),
        raising=False,
    )
    settings.MIS_SEED_PARTS = (
        "mis.identity.seed.DEMO_ACCOUNTS",
        "mis.identity.seed.FAILING_PART",
    )

    with pytest.raises(RuntimeError, match="Phần sau lỗi"):
        _run()

    assert_nothing_written(root)


def test_setting_entry_that_is_not_a_seed_part_is_a_configuration_error(
    root,
    demo_env,
    settings,
):
    settings.MIS_SEED_PARTS = ("mis.identity.seed.ACCOUNTS",)

    with pytest.raises(CommandError) as excinfo:
        _run()

    assert str(excinfo.value) == (
        "MIS_SEED_PARTS có 'mis.identity.seed.ACCOUNTS' không phải một SeedPart. Sửa "
        "danh sách trong config/settings/base.py. Không ghi gì."
    )
    assert_nothing_written(root)


def test_setting_entry_that_does_not_import_is_a_configuration_error(
    root,
    demo_env,
    settings,
):
    settings.MIS_SEED_PARTS = ("mis.identity.seed.KHONG_CO",)

    with pytest.raises(CommandError) as excinfo:
        _run()

    message = str(excinfo.value)
    assert message.startswith(
        "MIS_SEED_PARTS có đường dẫn 'mis.identity.seed.KHONG_CO' không nạp được (",
    )
    assert message.endswith(
        "). Sửa danh sách trong config/settings/base.py. Không ghi gì.",
    )
    assert_nothing_written(root)


def test_core_function_needs_the_entrypoint_transaction():
    with pytest.raises(AssertionError, match="@entrypoint"):
        common_services.seed_demo_core(
            SYSTEM,
            (seed.DEMO_ACCOUNTS,),
            common_services.SeedOptions(demo_password=PASSWORD),
        )

    assert not User.objects.exists()


def test_seed_options_do_not_show_the_password():
    assert PASSWORD not in repr(common_services.SeedOptions(demo_password=PASSWORD))
