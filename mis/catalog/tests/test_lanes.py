"""Làn cổng (story 5.1 phần A): luật mã và tên hiển thị, đọc theo mã, danh sách, tạo
làn còn thiếu (`ensure_standard_lanes`, lệnh `seed_lanes`), phần `DEMO_LANES` của
`seed_demo`."""

from __future__ import annotations

import threading
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils.module_loading import import_string

from mis.audit.models import AuditEntry
from mis.catalog import seed
from mis.catalog import services
from mis.catalog.models import Lane
from mis.catalog.rules import lane as rules
from mis.catalog.rules.lane import LaneDirection
from mis.common.actors import SYSTEM
from mis.gate.seed import DEMO_GATE
from mis.identity import services as identity_services
from mis.identity.tests.test_accounts import run_together
from mis.operations.seed import DEMO_YARD

DEMO_PASSWORD = "Demo-mat-khau-test-1"  # noqa: S105
ALL_CODES = ["IN-1", "IN-2", "IN-3", "IN-4", "OUT-1", "OUT-2", "OUT-3", "OUT-4"]


def make_lanes(*codes: str) -> None:
    """Làn ghi thẳng bằng ORM (không nhật ký)."""
    for code in codes:
        Lane.objects.create(code=code, direction=code.split("-")[0])


def lane_audits() -> list[tuple[str, str, str, dict]]:
    return [
        (entry.actor_kind, entry.object_type, entry.object_code, entry.after)
        for entry in AuditEntry.objects.filter(action="LANE_CREATE").order_by("pk")
    ]


def run_seed_lanes() -> str:
    out = StringIO()
    call_command("seed_lanes", stdout=out)
    return out.getvalue()


# ---------------------------------------------------------------------------
# Luật (Python thuần).
# ---------------------------------------------------------------------------


def test_standard_lanes_are_four_in_then_four_out():
    assert list(rules.LANE_CODES) == ALL_CODES
    assert [spec.direction for spec in rules.STANDARD_LANES] == [
        *[LaneDirection.IN] * 4,
        *[LaneDirection.OUT] * 4,
    ]


@pytest.mark.parametrize(
    ("code", "label"),
    [("IN-3", "Làn IN 3"), ("OUT-1", "Làn OUT 1"), ("IN-12", "Làn IN 12")],
)
def test_label_is_computed_from_the_code(code, label):
    assert rules.lane_label(code) == label


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [(" in-3 ", "IN-3"), ("Out-2", "OUT-2"), ("", ""), ("ın-3", "ın-3")],  # noqa: RUF001
)
def test_clean_code_strips_and_upper_cases_ascii_only(raw, cleaned):
    assert rules.clean_code(raw) == cleaned


@pytest.mark.parametrize(
    ("code", "valid"),
    [
        ("IN-1", True),
        ("OUT-4", True),
        ("IN-10", True),
        ("IN-0", False),
        ("IN-01", False),
        ("in-1", False),
        ("IN1", False),
        ("UP-1", False),
        ("IN-1\n", False),
        ("", False),
    ],
)
def test_is_code(code, valid):
    assert rules.is_code(code) is valid


def test_list_order_puts_in_before_out_then_by_number():
    codes = ["OUT-2", "IN-10", "OUT-1", "IN-2"]

    assert sorted(codes, key=rules.list_order) == ["IN-2", "IN-10", "OUT-1", "OUT-2"]


def test_check_choice():
    assert rules.check_choice("", exists=False) == [rules.REQUIRED]
    assert rules.check_choice("IN-9", exists=False) == [
        "Không có làn IN-9. Chọn một làn trong danh sách.",
    ]
    assert rules.check_choice("IN-3", exists=True) == []


# ---------------------------------------------------------------------------
# Đọc.
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_find_lane_by_exact_code():
    make_lanes("IN-3", "OUT-2")

    assert services.find_lane("IN-3") == services.LaneView(
        code="IN-3",
        direction=LaneDirection.IN,
        label="Làn IN 3",
    )
    assert services.find_lane("OUT-2").direction is LaneDirection.OUT
    assert services.find_lane("IN-4") is None
    # Đọc theo mã đã chuẩn hóa: chuẩn hóa là việc của nơi gọi.
    assert services.find_lane("in-3") is None


@pytest.mark.django_db
def test_find_lane_with_a_malformed_code_does_not_query(django_assert_num_queries):
    with django_assert_num_queries(0):
        assert services.find_lane("IN-\x003") is None
        assert services.find_lane("") is None


@pytest.mark.django_db
def test_list_lanes_by_direction_then_number():
    make_lanes("OUT-2", "IN-4", "OUT-1", "IN-1")

    lanes = services.list_lanes()

    assert [lane.code for lane in lanes] == ["IN-1", "IN-4", "OUT-1", "OUT-2"]
    assert [lane.label for lane in lanes] == [
        "Làn IN 1",
        "Làn IN 4",
        "Làn OUT 1",
        "Làn OUT 2",
    ]
    assert Lane.objects.count() == len(lanes)


# ---------------------------------------------------------------------------
# Tạo làn còn thiếu (`seed_lanes`).
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_seed_lanes_creates_eight_lanes_with_system_audit():
    output = run_seed_lanes()

    assert [lane.code for lane in services.list_lanes()] == ALL_CODES
    assert output.strip() == f"Đã tạo 8 làn cổng mới: {', '.join(ALL_CODES)}."
    assert lane_audits() == [
        (
            "SYSTEM",
            "Lane",
            code,
            {"code": code, "direction": code.split("-")[0]},
        )
        for code in ALL_CODES
    ]


@pytest.mark.django_db
def test_seed_lanes_twice_creates_nothing_the_second_time():
    run_seed_lanes()
    rows = list(Lane.objects.order_by("pk").values())

    output = run_seed_lanes()

    assert output.strip() == "Đã có đủ làn cổng, đã tạo 0 làn mới."
    assert list(Lane.objects.order_by("pk").values()) == rows
    assert len(lane_audits()) == len(ALL_CODES)


@pytest.mark.django_db
def test_seed_lanes_creates_only_the_missing_lanes():
    make_lanes("IN-1", "IN-2")

    output = run_seed_lanes()

    missing = ALL_CODES[2:]
    assert output.strip() == f"Đã tạo 6 làn cổng mới: {', '.join(missing)}."
    assert [lane.code for lane in services.list_lanes()] == ALL_CODES
    assert [code for _, _, code, _ in lane_audits()] == missing


@pytest.mark.django_db
def test_ensure_standard_lanes_returns_the_created_codes():
    make_lanes("OUT-4")

    assert services.ensure_standard_lanes(SYSTEM) == ALL_CODES[:-1]
    assert services.ensure_standard_lanes(SYSTEM) == []


# ---------------------------------------------------------------------------
# Phần `DEMO_LANES` của `seed_demo` (chạy cả lệnh: identity/tests, gate/tests).
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_demo_lanes_never_reports_existing_data():
    """Làn là dữ liệu nền: làn đã có không chặn `seed_demo`."""
    assert seed.existing_lane_data() == []

    make_lanes("IN-1", "OUT-1")

    assert seed.existing_lane_data() == []


def test_demo_lanes_runs_after_the_yard_and_before_the_gate_part(settings):
    parts = [import_string(path) for path in settings.MIS_SEED_PARTS]

    assert parts.index(DEMO_YARD) < parts.index(seed.DEMO_LANES)
    assert parts.index(seed.DEMO_LANES) < parts.index(DEMO_GATE)


@pytest.fixture
def demo_ready(settings, monkeypatch) -> None:
    """CSDL đủ điều kiện chạy `seed_demo`: DEBUG, mật khẩu demo, tài khoản gốc."""
    settings.DEBUG = True
    settings.MIS_SEED_YARD_SCALE = 0.05
    monkeypatch.setenv("MIS_DEMO_PASSWORD", DEMO_PASSWORD)
    identity_services.ensure_root_admin(
        SYSTEM,
        username="quantri",
        password="Mat-khau-goc-1",  # noqa: S106
    )


@pytest.mark.django_db
@pytest.mark.usefixtures("demo_ready")
def test_seed_demo_on_an_empty_database_creates_the_eight_lanes():
    out = StringIO()

    call_command("seed_demo", stdout=out)

    assert [lane.code for lane in services.list_lanes()] == ALL_CODES
    assert f"Đã tạo Làn cổng: 8 làn ({', '.join(ALL_CODES)})." in out.getvalue()
    assert [code for _, _, code, _ in lane_audits()] == ALL_CODES
    # Chạy lại: CSDL đã có dữ liệu mẫu (tài khoản, bãi…) nên không ghi gì; câu từ chối
    # không nhắc làn.
    with pytest.raises(CommandError) as refused:
        call_command("seed_demo", stdout=StringIO())
    assert seed.LABEL not in str(refused.value)
    assert "làn" not in str(refused.value).lower()
    assert Lane.objects.count() == len(ALL_CODES)


@pytest.mark.django_db
@pytest.mark.usefixtures("demo_ready")
def test_seed_demo_on_a_database_with_only_the_lanes_runs_without_duplicates():
    run_seed_lanes()
    rows = list(Lane.objects.order_by("pk").values())
    out = StringIO()

    call_command("seed_demo", stdout=out)

    assert "Đã tạo Làn cổng: 0 làn (đã có đủ 8 làn)." in out.getvalue()
    assert "Đã tạo Tài khoản demo:" in out.getvalue()
    assert list(Lane.objects.order_by("pk").values()) == rows
    assert len(lane_audits()) == len(ALL_CODES)


@pytest.mark.django_db
@pytest.mark.usefixtures("demo_ready")
def test_seed_demo_with_some_lanes_creates_only_the_missing_ones():
    make_lanes("IN-1", "IN-2")
    out = StringIO()

    call_command("seed_demo", stdout=out)

    missing = ALL_CODES[2:]
    assert f"Đã tạo Làn cổng: 6 làn ({', '.join(missing)})." in out.getvalue()
    assert [lane.code for lane in services.list_lanes()] == ALL_CODES
    assert [code for _, _, code, _ in lane_audits()] == missing


# ---------------------------------------------------------------------------
# Đồng thời: chạy thật trên PostgreSQL, hai luồng, mỗi luồng một kết nối.
# ---------------------------------------------------------------------------


@pytest.fixture
def meet_after_reading_existing(monkeypatch):
    """Hai lần tạo cùng đọc "chưa có làn nào" rồi mới ghi: lần ghi sau gặp ràng buộc
    duy nhất của CSDL thay vì bỏ qua theo danh sách đã đọc. Chỉ chờ ở lần đọc đầu của
    mỗi luồng (nếu `@entrypoint` chạy lại, lần đọc sau không chờ)."""
    barrier = threading.Barrier(2)
    original = services._existing_lane_codes  # noqa: SLF001
    waited: set[int] = set()

    def existing() -> set[str]:
        codes = original()
        if threading.get_ident() not in waited:
            waited.add(threading.get_ident())
            barrier.wait(timeout=10)
        return codes

    monkeypatch.setattr(services, "_existing_lane_codes", existing)


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("meet_after_reading_existing")
def test_concurrent_creations_one_creates_the_other_skips_without_error():
    results = run_together(
        lambda: services.ensure_standard_lanes(SYSTEM),
        lambda: services.ensure_standard_lanes(SYSTEM),
    )

    assert not [result for result in results if isinstance(result, Exception)]
    assert sorted(results, key=len) == [[], ALL_CODES]
    assert [lane.code for lane in services.list_lanes()] == ALL_CODES
    assert sorted(code for _, _, code, _ in lane_audits()) == sorted(ALL_CODES)
