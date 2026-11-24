"""Dữ liệu test của `containers`."""

from __future__ import annotations

from typing import Any

from mis.containers.models import Alert
from mis.containers.models import Container
from mis.containers.rules.iso6346 import check_digit


def container_number(serial: int, owner: str = "TCX", category: str = "U") -> str:
    """Số container hợp lệ (đúng chữ số kiểm tra ISO 6346) từ số sê-ri 6 chữ số."""
    prefix = f"{owner}{category}{serial:06d}"
    return f"{prefix}{check_digit(prefix)}"


def create_container(number: str | None = None, **values: Any) -> Container:
    """Một lượt ghi thẳng bằng ORM (không qua `ensure_visit`), mặc định hàng xuất GP
    EXPECTED. Chuỗi trống là không có giá trị. Test luật tạo lượt gọi service thật."""
    fields: dict[str, Any] = {
        "number": number or container_number(75954),
        "stage": "EXPECTED",
        "direction": "EXPORT",
        "kind": "GP",
        **values,
    }
    return Container.objects.create(**fields)


def create_alert(
    container: Container,
    kind: str = "SEAL_MISMATCH",
    **values: Any,
) -> Alert:
    """Một Alert OPEN ghi thẳng bằng ORM."""
    fields: dict[str, Any] = {"detail": "Cảnh báo mẫu.", "data": {}, **values}
    return Alert.objects.create(container=container, kind=kind, **fields)
