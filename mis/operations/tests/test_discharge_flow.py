"""Retro Epic 6 B8: đi hết luồng dỡ tàu như khi vận hành.

Điều độ import file danh sách dỡ, bộ tối ưu nhận job qua API ngoài, `worker-realtime`
áp dụng gợi ý, Điều độ duyệt kế hoạch, Lái RTG bắt đầu và hoàn thành ở cabin, container
nằm đúng ô trong bãi. Mọi bước của người đi qua API; worker và bộ tối ưu giả chạy mã
thật, không dựng kế hoạch bằng ORM hay hàm lõi.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

import pytest
from django.test import Client

from mis.audit.models import OperationEvent
from mis.catalog.models import Block
from mis.catalog.tests.factories import create_default_blocks
from mis.catalog.tests.factories import create_equipment
from mis.catalog.tests.factories import create_vessel_visit
from mis.common.actors import user_actor
from mis.common.ext import ExtScope
from mis.common.roles import Role
from mis.identity import services as identity_services
from mis.identity.tests.factories import UserFactory
from mis.operations.models import VesselPlan
from mis.operations.tests.helpers import freeze
from mis.operations.tests.incidents import NOW
from mis.operations.tests.incidents import operator_on
from mis.operations.tests.orders import assert_claims_match_orders
from mis.operations.tests.test_cabin_api import CABIN
from mis.operations.tests.test_cabin_api import act
from mis.operations.tests.test_cabin_api import ok
from mis.operations.tests.test_vessel_list_import import DISCHARGE
from mis.operations.tests.test_vessel_list_import import VESSEL
from mis.operations.tests.test_vessel_list_import import VOYAGE
from mis.operations.tests.test_vessel_list_import import A
from mis.operations.tests.test_vessel_list_import import B
from mis.operations.tests.test_vessel_list_import import committed
from mis.operations.tests.test_vessel_list_import import row
from mis.operations.tests.test_vessel_list_import import validated
from mis.operations.tests.test_vessel_plan_approve import approve
from mis.optimization.models import OptimizationJob
from mis.optimization.tests.test_ext_jobs import overdue
from mis.optimization.tests.test_optimizer_stub import cycle
from mis.optimization.tests.test_optimizer_stub import run
from mis.yard.models import SlotClaim
from tools.optimizer_stub import Mode

if TYPE_CHECKING:
    from mis.identity.models import User

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _yard(db, settings, monkeypatch):
    settings.MIS_MAX_VGM_KG = 30_480
    freeze(monkeypatch, NOW)
    create_default_blocks()
    create_vessel_visit(VESSEL, VOYAGE)
    yield
    assert_claims_match_orders()


@pytest.fixture
def dispatcher(db) -> User:
    return UserFactory.create(username="dieu.do", role=Role.DISPATCHER_ADMIN)


@pytest.fixture
def admin(dispatcher) -> Client:
    client = Client()
    client.force_login(dispatcher)
    return client


@pytest.fixture
def driver() -> Client:
    """Lái RTG trong ca hiện tại, RTG phụ trách mọi block (ô do bộ tối ưu chọn)."""
    codes = tuple(Block.objects.values_list("code", flat=True))
    client, _ = operator_on(create_equipment("RTG-01", blocks=codes))
    return client


def imported_plan(admin: Client) -> dict[str, Any]:
    """Import danh sách dỡ hai container; chi tiết kế hoạch ở D3 ngay sau đó."""
    checked = validated(admin, DISCHARGE, [row(A), row(B)], "ds-do.xlsx")
    body = committed(admin, checked["id"])
    assert body["phase"] == "COMMITTED", body["error"]
    return detail(admin, VesselPlan.objects.get().code)


def detail(admin: Client, code: str) -> dict[str, Any]:
    return ok(admin.get(f"/api/vessel-plans/{code}"))


def targets(plan: dict[str, Any]) -> dict[str, str | None]:
    """Số container → ô đích của từng dòng kế hoạch ở D3."""
    return {
        item["container"]["number"]: None
        if item["target"] is None
        else item["target"]["code"]
        for item in plan["items"]
    }


def work_the_queue(driver: Client) -> list[str]:
    """Lái RTG làm hết hàng đợi: lệnh hiện tại của cabin, Bắt đầu rồi Hoàn thành."""
    done = []
    while (card := ok(driver.get(CABIN))["current"]) is not None:
        assert card["kind"] == "DISCHARGE"
        assert card["source"] is None
        for action in ("start", "complete"):
            shown = ok(driver.get(CABIN))["current"]
            assert shown["id"] == card["id"]
            guard = {
                "target_version": shown["target_version"],
                "rtg_id": shown["rtg_id"],
            }
            ok(act(driver, shown["id"], action, guard))
        done.append(card["container"]["number"])
    return done


def assert_in_yard(admin: Client, number: str, slot: str, driver_id: int) -> None:
    """D7 thấy container ở `slot`; claim, sự kiện vị trí và nhật ký khớp."""
    [visit] = ok(admin.get(f"/api/containers/{number}"))["visits"]
    assert visit["stage"] == "IN_YARD"
    assert visit["slot"]["code"] == slot
    claim = SlotClaim.objects.get(container__number=number)
    assert (claim.kind, claim.leaving_order_id) == ("OCCUPIED", None)
    [event] = OperationEvent.objects.filter(container_number=number)
    assert (event.kind, event.cause, event.order_kind) == (
        "PLACE",
        "ORDER",
        "DISCHARGE",
    )
    assert event.actor_id == driver_id


def approved_and_worked(
    admin: Client,
    driver: Client,
    plan: dict[str, Any],
) -> None:
    """Từ kế hoạch chờ duyệt tới lúc cả hai container vào bãi đúng ô đã duyệt."""
    assert plan["status"] == "PENDING_APPROVAL"
    slots = targets(plan)
    assert set(slots) == {A, B}
    assert None not in slots.values()
    assert {claim.kind for claim in SlotClaim.objects.all()} == {"RESERVED"}
    assert ok(driver.get(CABIN))["count"] == 0

    body = ok(approve(admin, VesselPlan.objects.get()))

    assert (body["released_count"], body["kept_count"]) == (2, 0)
    assert body["plan"]["status"] == "APPROVED"
    assert sorted(work_the_queue(driver)) == sorted([A, B])
    driver_id = int(driver.session["_auth_user_id"])
    for number, slot in slots.items():
        assert_in_yard(admin, number, slot, driver_id)
    done = detail(admin, plan["code"])
    assert {item["status"] for item in done["items"]} == {"DONE"}
    assert ok(driver.get(CABIN))["count"] == 0


def test_from_the_file_to_the_yard_with_the_optimizer(admin, driver, dispatcher):
    plan = imported_plan(admin)
    assert (plan["status"], targets(plan)) == ("COMPUTING", {A: None, B: None})
    issued = identity_services.issue_api_key(user_actor(dispatcher), ExtScope.OPTIMIZER)

    outcome = run(
        {"Authorization": f"Bearer {issued.key}"},
        Mode.CORRECT,
        ["VESSEL_BATCH"],
    )
    assert cycle().applied

    plan = detail(admin, plan["code"])
    assert targets(plan) == {
        item["container_number"]: item["slot"] for item in outcome.body["accepted"]
    }
    assert plan["fallback_used"] is False
    approved_and_worked(admin, driver, plan)


def test_from_the_file_to_the_yard_without_the_optimizer(admin, driver):
    """Bộ tối ưu tắt: job hết hạn, `worker-realtime` dùng luật dự phòng."""
    plan = imported_plan(admin)
    overdue(OptimizationJob.objects.get())
    assert cycle().applied

    plan = detail(admin, plan["code"])
    assert plan["fallback_used"] is True
    approved_and_worked(admin, driver, plan)
