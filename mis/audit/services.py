"""Lớp services của `audit` (AD-2, AD-10, AD-28).

- `record()`: cách duy nhất ghi nhật ký kiểm toán, gọi từ hàm lõi của service khác
  trong transaction của `@entrypoint`.
- `list_entries()`: đọc nhật ký, phân trang keyset, cho `GET /api/audit-entries`.

`audit` chỉ import `common` (AD-4).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from typing import Any

from mis.audit.models import AuditEntry
from mis.audit.rules import entries
from mis.audit.rules import filters as filters_rules
from mis.common.correlation import current_correlation_id
from mis.common.entrypoint import require_transaction
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.pagination import DEFAULT_LIMIT
from mis.common.pagination import keyset_page

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from mis.common.actors import Actor
    from mis.common.actors import ActorKind
    from mis.common.pagination import Page


def record(  # noqa: PLR0913 (đủ các phần của một bản ghi AD-10, gọi bằng tên)
    actor: Actor,
    *,
    action: str,
    object_type: str,
    object_id: int,
    object_code: str,
    before: Mapping[str, Any] | None = None,
    after: Mapping[str, Any] | None = None,
    reason: str = "",
) -> None:
    """Ghi một bản ghi nhật ký kiểm toán cho một thực thể bị đổi.

    Phải chạy trong transaction của một lời gọi `@entrypoint` (assert), để thay đổi
    và nhật ký cùng commit hoặc cùng rollback; `correlation_id` lấy từ lời gọi đó.
    `before`/`after` chỉ chứa trạng thái, cờ, mã, id. Mọi chỗ sai (khóa cấm như mật
    khẩu hay dữ liệu cá nhân, giá trị JSON không mã hóa được, `action` sai dạng
    ENTITY_VERB, chuỗi dài quá cột, tác nhân thiếu `label` hoặc id không khớp loại;
    xem `audit/rules/entries.py`) đều ném ValueError (lỗi lập trình) trước INSERT và
    không ghi gì.

    `object_code` là mã lúc ghi. Tên đăng nhập được dùng làm `object_code` của tài
    khoản (định danh, không phải dữ liệu cá nhân); module sau không dùng biển số hay
    tên tài xế làm `object_code`.
    """
    require_transaction()
    correlation_id = current_correlation_id()
    if correlation_id is None:
        msg = (
            "audit.services.record() phải chạy trong một lời gọi @entrypoint (để có "
            "correlation_id), không trong transaction.atomic tự mở."
        )
        raise AssertionError(msg)
    problems = entries.check_entry(
        actor_kind=actor.kind,
        actor_id=actor.id,
        label=actor.label,
        action=action,
        object_type=object_type,
        object_code=object_code,
        before=before,
        after=after,
        reason=reason,
    )
    label = entries.actor_label(actor.kind, actor.label)
    # Thiếu label thì `problems` đã có câu báo lỗi.
    if problems or label is None:
        raise ValueError(" ".join(problems))
    AuditEntry.objects.create(
        actor_kind=actor.kind,
        actor_id=actor.id,
        actor_label=label,
        on_behalf_of=actor.on_behalf_of,
        action=action,
        object_type=object_type,
        object_id=object_id,
        object_code=object_code,
        before=before,
        after=after,
        reason=reason,
        correlation_id=correlation_id,
    )


@dataclass(frozen=True, slots=True)
class EntryFilters:
    """Bộ lọc của danh sách nhật ký; trường None là không lọc theo trường đó."""

    actor_kind: ActorKind | None = None
    actor_id: int | None = None
    object_type: str | None = None
    object_id: int | None = None
    # Từ thời điểm này (gồm cả nó) đến trước `to` (không gồm `to`).
    from_: datetime | None = None
    to: datetime | None = None


def list_entries(
    filters: EntryFilters,
    *,
    cursor: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> Page[AuditEntry]:
    """Nhật ký mới nhất trước, keyset theo (occurred_at, id). Chỉ đọc, không cần
    transaction.

    DomainError 422 `VALIDATION_ERROR` khi cursor sai hoặc bộ lọc mơ hồ (`actor_id`
    thiếu `actor_kind`, `object_id` thiếu `object_type`, `from` không trước `to`;
    xem `audit/rules/filters.py`).

    `occurred_at` là lúc transaction ghi bắt đầu, không phải lúc commit: một bản ghi
    commit muộn có thể xếp dưới các dòng đã đọc. Vì vậy `from` hay cursor không dùng
    được làm mốc để chỉ tải phần mới (làm mới tăng dần); muốn làm mới thì đọc lại từ
    trang đầu.
    """
    problems = filters_rules.check_filters(
        actor_kind=filters.actor_kind,
        actor_id=filters.actor_id,
        object_type=filters.object_type,
        object_id=filters.object_id,
        from_=filters.from_,
        to=filters.to,
    )
    if problems:
        raise DomainError(ErrorCode.VALIDATION_ERROR, fields=problems)
    queryset = AuditEntry.objects.all()
    if filters.actor_kind is not None:
        queryset = queryset.filter(actor_kind=filters.actor_kind)
    if filters.actor_id is not None:
        queryset = queryset.filter(actor_id=filters.actor_id)
    if filters.object_type is not None:
        queryset = queryset.filter(object_type=filters.object_type)
    if filters.object_id is not None:
        queryset = queryset.filter(object_id=filters.object_id)
    if filters.from_ is not None:
        queryset = queryset.filter(occurred_at__gte=filters.from_)
    if filters.to is not None:
        queryset = queryset.filter(occurred_at__lt=filters.to)
    return keyset_page(queryset, cursor=cursor, limit=limit)
