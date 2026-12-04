"""Phần giao dịch cổng mẫu của lệnh `manage.py seed_demo` (story 3.2 phần A).

Quyết định 26/11/2026: có seed demo để GATE có hàng chờ duyệt (G1) ngay sau khi dựng
CSDL. Phần này chạy sau tài khoản demo và bãi mẫu (`MIS_SEED_PARTS`), rồi đăng ký thay
Khách hàng `milu` tối đa 4 giao dịch `PENDING` qua hàm lõi
`services.create_transaction_core` (cùng luật, cùng nhật ký như Khách hàng tự đăng ký):
1. lấy hàng nhập một container đang `IN_YARD` và đang "Bị giữ" (vd. chưa thông quan);
2. lấy hàng nhập một container `IN_YARD` đủ điều kiện;
3. hạ hàng xuất (container mới, lượt EXPECTED) trên chuyến còn trước cut-off xa nhất;
4. hạ rỗng (container mới, lượt EXPECTED).
Bãi mẫu không có container phù hợp (vd. quy mô rất nhỏ) hay không còn chuyến nào trước
cut-off thì bỏ qua giao dịch đó, không báo lỗi. Ngày dự kiến tính theo ngày chạy lệnh
(giờ Việt Nam). Số container mới mang chủ sở hữu `MLU` (giả lập), lấy số đầu tiên chưa
có lượt mở.

`existing_data()` báo CSDL đã có giao dịch cổng: có thì lệnh không ghi gì.

`MIS_SEED_PARTS` trong `config/settings/base.py` trỏ tới `DEMO_GATE` (sau tài khoản và
bãi mẫu). Phần làn cổng `catalog.seed.DEMO_LANES` chạy ngay trước phần này, để lượt xe
mẫu (story 5.4, 5.8) có làn.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from django.conf import settings
from django.utils import timezone

from mis.catalog import services as catalog_services
from mis.catalog.rules.layout import BlockDirection
from mis.common.pagination import MAX_LIMIT
from mis.common.services import SeedError
from mis.common.services import SeedPart
from mis.containers import services as containers_services
from mis.containers.rules.iso6346 import check_digit
from mis.containers.rules.iso6346 import format_number_display
from mis.containers.rules.visit import Stage
from mis.gate import services
from mis.gate.rules import transaction as rules
from mis.gate.rules.transaction import NewTransaction
from mis.gate.rules.transaction import TransactionKind
from mis.identity import services as identity_services

if TYPE_CHECKING:
    from datetime import date
    from datetime import datetime

    from mis.common.actors import Actor
    from mis.common.services import SeedOptions

LABEL = "Giao dịch cổng mẫu"
# Khách hàng demo đăng ký các giao dịch (`identity.seed.ACCOUNTS`).
CUSTOMER_USERNAME = "milu"
# Chủ sở hữu của số container mới (hạ hàng): giả lập, không trùng bãi mẫu (TCX, MIN,
# VNL).
NEW_NUMBER_OWNER = "MLU"
NEW_NUMBER_CATEGORY = "U"
NO_CUSTOMER = (
    "Không có tài khoản Khách hàng demo '{username}' để đăng ký giao dịch cổng mẫu."
)


def existing_gate_data() -> list[str]:
    """Giao dịch cổng đã có, mỗi mục một câu; rỗng là chưa có. Chỉ đọc."""
    if count := services.count_transactions():
        return [f"{count} giao dịch cổng"]
    return []


def _new_numbers(count: int) -> list[str]:
    """`count` số container hợp lệ (ISO 6346) của chủ sở hữu giả lập, chưa có lượt
    mở, theo số sê-ri tăng từ 1."""
    numbers: list[str] = []
    serial = 0
    while len(numbers) < count:
        candidates = []
        for _ in range(count):
            serial += 1
            prefix = f"{NEW_NUMBER_OWNER}{NEW_NUMBER_CATEGORY}{serial:06d}"
            candidates.append(f"{prefix}{check_digit(prefix)}")
        taken = containers_services.open_visits(candidates)
        numbers.extend(number for number in candidates if number not in taken)
    return numbers[:count]


def _import_in_yard(*, held: bool) -> str | None:
    """Số của một container hàng nhập đang IN_YARD, bị giữ hay đủ điều kiện, hoặc None
    nếu bãi không có. Đọc qua `containers.services.list_visits` (điều kiện tính ở
    `containers`, không ở gate)."""
    offset = 0
    while True:
        page = containers_services.list_visits(
            stages=[Stage.IN_YARD],
            held=held,
            limit=MAX_LIMIT,
            offset=offset,
            max_vgm_kg=settings.MIS_MAX_VGM_KG,
        )
        for row in page.items:
            if row.direction == BlockDirection.IMPORT:
                return row.number
        offset += MAX_LIMIT
        if offset >= page.count:
            return None


def _latest_open_voyage(now: datetime) -> int | None:
    """Id chuyến còn trước cut-off có cut-off xa nhất (đơn giao dịch mẫu còn hiệu lực
    lâu nhất), hoặc None. Danh sách sắp theo cut-off tăng: đọc dòng cuối theo `count`
    (không chỉ trang đầu)."""
    count = catalog_services.list_vessel_visits(limit=1, cutoff_after=now).count
    if count == 0:
        return None
    last = catalog_services.list_vessel_visits(
        limit=1,
        offset=count - 1,
        cutoff_after=now,
    )
    return last.items[0].id


def _plans(now: datetime, today: date) -> list[tuple[str, NewTransaction]]:
    """(câu tóm tắt, giao dịch) của các giao dịch mẫu ghi được trên bãi hiện tại."""
    pickup_day = today + timedelta(days=min(1, settings.MIS_TRANSACTION_MAX_DAYS_AHEAD))
    plans: list[tuple[str, NewTransaction]] = []
    for held, label in ((True, "bị giữ"), (False, "đủ điều kiện")):
        number = _import_in_yard(held=held)
        if number is None:
            continue
        plans.append(
            (
                f"lấy hàng nhập {format_number_display(number)} ({label})",
                NewTransaction(
                    kind=TransactionKind.IMPORT_PICKUP,
                    container_number=number,
                    document_no=f"DO-DEMO-{len(plans) + 1:03d}",
                    expected_date=pickup_day,
                ),
            ),
        )
    export_number, empty_number = _new_numbers(2)
    voyage_id = _latest_open_voyage(now)
    if voyage_id is not None:
        plans.append(
            (
                f"hạ hàng xuất {format_number_display(export_number)}",
                NewTransaction(
                    kind=TransactionKind.EXPORT_DROP,
                    container_number=export_number,
                    cargo_kind="GP",
                    vessel_visit_id=voyage_id,
                    booking_no="BK-DEMO-001",
                    declaration_no="TK-DEMO-001",
                    vgm_kg=24_000,
                    seal_no="SL-DEMO-01",
                    expected_date=today,
                ),
            ),
        )
    plans.append(
        (
            f"hạ rỗng {format_number_display(empty_number)}",
            NewTransaction(
                kind=TransactionKind.EMPTY_DROP,
                container_number=empty_number,
                cargo_kind="GP",
                document_no="LTR-DEMO-001",
                expected_date=today,
            ),
        ),
    )
    return plans


def _write_gate(actor: Actor, options: SeedOptions) -> list[str]:
    """Đăng ký thay `milu` các giao dịch mẫu PENDING; trả mỗi giao dịch một câu."""
    del actor, options  # Ghi bằng tác nhân của `milu`; không cần mật khẩu demo.
    customer = identity_services.actor_of_username(CUSTOMER_USERNAME)
    if customer is None:
        raise SeedError(NO_CUSTOMER.format(username=CUSTOMER_USERNAME))
    now = timezone.now()
    today = rules.vietnam_date(now)
    created = []
    for summary, new in _plans(now, today):
        services.create_transaction_core(customer, new)
        created.append(summary)
    return [f"{len(created)} giao dịch chờ duyệt của {CUSTOMER_USERNAME}", *created]


DEMO_GATE = SeedPart(
    label=LABEL,
    existing_data=existing_gate_data,
    write=_write_gate,
)
