"""Lớp api của `audit`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM. Nhật ký chỉ ghi
thêm: không có endpoint sửa hay xóa (NFR-09).
"""

from ninja import Query
from ninja import Router

from mis.audit import services
from mis.audit.schemas import AuditEntryPageOut
from mis.audit.schemas import AuditEntryQuery

router = Router(tags=["audit"])


@router.get(
    "/audit-entries",
    response=AuditEntryPageOut,
    operation_id="list_audit_entries",
)
def list_audit_entries(request, query: Query[AuditEntryQuery]):
    """Nhật ký kiểm toán, mới nhất trước, phân trang keyset theo (thời điểm, id)."""
    filters = services.EntryFilters(
        actor_kind=query.actor_kind,
        actor_id=query.actor_id,
        object_type=query.object_type,
        object_id=query.object_id,
        from_=query.from_,
        to=query.to,
    )
    return services.list_entries(filters, cursor=query.cursor, limit=query.limit)
