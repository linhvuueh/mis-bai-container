"""Phần giao dịch cổng mẫu `gate.seed.DEMO_GATE` của `seed_demo` (story 3.2 phần A).

Chạy cả lệnh `manage.py seed_demo` (đủ `MIS_SEED_PARTS`: tài khoản demo, bãi mẫu quy mô
nhỏ, giao dịch cổng mẫu) rồi đọc lại qua API như GATE.
"""

from __future__ import annotations

from http import HTTPStatus
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.utils import timezone
from django.utils.module_loading import import_string

from mis.audit.models import AuditEntry
from mis.catalog.models import VesselVisit
from mis.common import services as common_services
from mis.common.actors import SYSTEM
from mis.common.roles import Role
from mis.containers.models import Container
from mis.gate import seed
from mis.gate.models import GateTransaction
from mis.gate.rules import transaction as rules
from mis.identity import services as identity_services
from mis.identity.models import User
from mis.identity.seed import ACCOUNTS
from mis.identity.seed import DEMO_ACCOUNTS
from mis.identity.tests.factories import UserFactory
from mis.operations.seed import DEMO_YARD

pytestmark = pytest.mark.django_db

DEMO_PASSWORD = "Demo-mat-khau-test-1"  # noqa: S105
SCALE = 0.05


@pytest.fixture
def demo_env(settings, monkeypatch):
    settings.DEBUG = True
    settings.MIS_SEED_YARD_SCALE = SCALE
    monkeypatch.setenv("MIS_DEMO_PASSWORD", DEMO_PASSWORD)
    identity_services.ensure_root_admin(
        SYSTEM,
        username="quantri",
        password="Mat-khau-goc-1",  # noqa: S106
    )


def _run() -> str:
    out = StringIO()
    call_command("seed_demo", stdout=out)
    return out.getvalue()


def _gate_client() -> Client:
    client = Client()
    client.force_login(UserFactory.create(role=Role.GATE))
    return client


def test_gate_part_runs_after_the_accounts_and_the_yard(settings):
    parts = [import_string(path) for path in settings.MIS_SEED_PARTS]

    assert parts.index(seed.DEMO_GATE) > parts.index(DEMO_ACCOUNTS)
    assert parts.index(seed.DEMO_GATE) > parts.index(DEMO_YARD)
    assert seed.CUSTOMER_USERNAME in {new.username for new in ACCOUNTS}


@pytest.mark.usefixtures("demo_env")
def test_seed_demo_creates_pending_transactions_of_milu_once():
    output = _run()

    milu = User.objects.get(username="milu")
    body = _gate_client().get(
        "/api/gate-transactions",
        {"status": "PENDING", "ordering": "created_at"},
    )
    assert body.status_code == HTTPStatus.OK
    items = body.json()["items"]
    # Bãi mẫu có đủ container cho cả bốn giao dịch đã lên kế hoạch.
    assert sorted(item["kind"] for item in items) == [
        "EMPTY_DROP",
        "EXPORT_DROP",
        "IMPORT_PICKUP",
        "IMPORT_PICKUP",
    ]
    assert {item["company"]["id"] for item in items} == {milu.company_id}
    assert any(item["container_condition"]["held"] for item in items)
    # Hạ hàng xuất trên chuyến còn trước cut-off có cut-off xa nhất.
    [export] = [item for item in items if item["kind"] == "EXPORT_DROP"]
    farthest = (
        VesselVisit.objects.filter(cutoff__gt=timezone.now()).order_by("cutoff").last()
    )
    assert export["vessel_visit"]["id"] == farthest.pk
    today = rules.vietnam_date(timezone.now())
    assert all(item["expected_date"] >= today.isoformat() for item in items)
    # Ghi qua hàm lõi: mỗi giao dịch một nhật ký, do `milu` đăng ký.
    entries = AuditEntry.objects.filter(action="GATE_TRANSACTION_CREATE")
    assert entries.count() == len(items)
    assert set(entries.values_list("actor_id", flat=True)) == {milu.pk}
    assert f"{len(items)} giao dịch chờ duyệt của milu" in output

    assert seed.existing_gate_data() == ["4 giao dịch cổng"]
    with pytest.raises(CommandError, match="4 giao dịch cổng"):
        _run()
    assert GateTransaction.objects.count() == len(items)


@pytest.mark.usefixtures("demo_env")
def test_both_import_pickups_are_seeded_on_the_demo_yard():
    _run()

    pickups = GateTransaction.objects.filter(kind="IMPORT_PICKUP")
    held = {
        item["id"]: item["container_condition"]["held"]
        for item in _gate_client().get("/api/gate-transactions").json()["items"]
    }
    assert sorted(held[row.pk] for row in pickups) == [False, True]
    assert all(row.container.stage == "IN_YARD" for row in pickups)
    drops = GateTransaction.objects.filter(kind__in=["EXPORT_DROP", "EMPTY_DROP"])
    assert all(row.visit_created for row in drops)
    assert all(row.container.number.startswith("MLU") for row in drops)


def test_no_existing_transactions_on_an_empty_database():
    assert seed.existing_gate_data() == []


def test_missing_demo_customer_is_a_seed_error():
    """Chỉ phần giao dịch cổng, khi chưa có tài khoản demo: SeedError (lệnh in câu lỗi,
    rollback)."""
    with pytest.raises(common_services.SeedError, match="milu"):
        common_services.seed_demo(
            SYSTEM,
            (seed.DEMO_GATE,),
            common_services.SeedOptions(demo_password=DEMO_PASSWORD),
        )


def test_skips_drops_numbers_that_have_an_open_visit():
    first = seed._new_numbers(1)[0]  # noqa: SLF001
    Container.objects.create(
        number=first,
        stage="EXPECTED",
        direction="EMPTY",
        kind="GP",
    )

    numbers = seed._new_numbers(2)  # noqa: SLF001

    assert first not in numbers
    assert len(set(numbers)) == 2  # noqa: PLR2004
