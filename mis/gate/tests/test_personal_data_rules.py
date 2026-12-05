"""Luật dữ liệu cá nhân của lượt xe (`gate/rules/personal_data.py`, story 5.10 phần A):
che biển số, vai trò được xem đầy đủ, `after` của nhật ký "xem đầy đủ"."""

from __future__ import annotations

import pytest

from mis.audit.rules.entries import forbidden_paths
from mis.common.roles import Role
from mis.gate.rules.personal_data import PLATE_MASK
from mis.gate.rules.personal_data import mask_plate
from mis.gate.rules.personal_data import shows_personal_data
from mis.gate.rules.personal_data import view_full_audit


def alnum_key(text: str) -> str:
    """Chỉ ký tự chữ/số, viết hoa (như `_plate_key` của gate-out, bỏ mọi phân cách)."""
    return "".join(char for char in text if char.isalnum()).upper()


@pytest.mark.parametrize(
    ("plate", "masked"),
    [
        # Ví dụ của spec.
        ("51C-123.45", "51C-***.45"),
        ("51C-12345", "51C-***45"),
        # Không có dấu `-`: 3 ký tự đầu, 2 ký tự chữ/số cuối.
        ("51C12345", "51C***45"),
        ("51C123.45", "51C***.45"),
        ("AB-1234", "AB-***34"),
        # Phần đầu tối đa 4 ký tự.
        ("ABCDEFGHIJ-123", "ABCD***23"),
        ("51LD-123.45ABCD", "51LD***CD"),
        # Dấu `-` ở đầu, nhiều dấu `-`, dấu phân cách giữa hai ký tự cuối.
        ("-12345", "-***45"),
        ("51C-123-45", "51C-***-45"),
        ("51C-1234.5", "51C-***4.5"),
        # Che được ít hơn 2 ký tự chữ/số: che hết.
        ("", PLATE_MASK),
        ("5", PLATE_MASK),
        ("51C", PLATE_MASK),
        ("51C-1", PLATE_MASK),
        ("51C12", PLATE_MASK),
        ("51C-12", PLATE_MASK),
        ("AB-123", PLATE_MASK),
        ("ABCDE-1", PLATE_MASK),
        ("ABCD-12", PLATE_MASK),
        ("51C-.45", PLATE_MASK),
        ("--.--", PLATE_MASK),
    ],
)
def test_mask_plate(plate: str, masked: str):
    assert mask_plate(plate) == masked


@pytest.mark.parametrize(
    "plate",
    [
        "51C-123.45",
        "51C-12345",
        "51C12345",
        "51C-12",
        "AB-123",
        "AB-1234",
        "ABCDE-1",
        "ABCDEF",
        "ABCDEFGHIJ-123",
        "51LD-123.45ABCD",
        "51C-1234.5",
    ],
)
def test_mask_hides_at_least_two_letters_or_digits(plate: str):
    masked = mask_plate(plate)
    full, visible = alnum_key(plate), alnum_key(masked)

    assert PLATE_MASK in masked
    assert visible != full
    assert full not in visible
    assert len(full) - len(visible) >= 2  # noqa: PLR2004


@pytest.mark.parametrize(
    ("role", "full"),
    [
        (Role.DISPATCHER_ADMIN, True),
        ("DISPATCHER_ADMIN", True),
        (Role.GATE, True),
        ("GATE", True),
        (Role.MANAGER, False),
        (Role.CUSTOMER, False),
        (Role.RTG_OPERATOR, False),
        (None, False),
        ("la", False),
    ],
)
def test_gate_and_dispatcher_admin_see_personal_data(role: object, *, full: bool):
    assert shows_personal_data(role) is full


def test_view_full_audit_names_only_returned_fields_without_values():
    after = view_full_audit(["photos", "plate_no", "driver_name"])

    assert after == {"fields": ["plate_no", "driver_name", "photos"]}
    assert view_full_audit(["photos"]) == {"fields": ["photos"]}
    assert forbidden_paths(after, "after") == []


def test_view_full_audit_refuses_unknown_fields():
    with pytest.raises(ValueError, match="seal_observed"):
        view_full_audit(["plate_no", "seal_observed"])
