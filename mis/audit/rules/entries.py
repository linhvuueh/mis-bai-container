"""Luật của một bản ghi nhật ký kiểm toán (AD-10, FR-24, NFR-09, NFR-17).

Sổ chỉ ghi thêm, không sửa hay xóa được, nên dữ liệu cấm lọt vào là kẹt vĩnh viễn.
`check_entry` liệt kê mọi chỗ sai; `audit.services.record()` từ chối ghi (lỗi lập
trình, không phải lỗi người dùng) khi danh sách không rỗng. Mọi chỗ sai đều bị bắt ở
đây, trước INSERT, để lỗi luôn là ValueError chứ không phải lỗi CSDL lúc ghi.

Khóa cấm: mật khẩu, bí mật và dữ liệu cá nhân. `before`/`after` chỉ ghi trạng thái,
cờ, mã và id; tên người, email, số điện thoại, biển số, tên tài xế... không bao giờ vào
sổ. Tên khóa được chuẩn hóa (camelCase -> snake_case, chữ thường) rồi so theo ba cách:
có chứa một mảnh cấm (`password`, `token`, `secret`), kết thúc bằng một đuôi cấm
(`_name`, `_email`, `_phone`, `_plate`), hoặc trùng một khóa cấm. `ALLOWED_KEYS` là
ngoại lệ tường minh (vd. cờ `must_change_password`).

Tên đăng nhập (`username`) là định danh, không bị cấm: nó được ghi ở `actor_label` và
ở `object_code` của tài khoản. Module sau không dùng biển số hay tên tài xế làm
`object_code`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from mis.common.actors import ActorKind

# Cột "Ai" của tác nhân SYSTEM (lệnh quản trị, khởi động, worker).
SYSTEM_LABEL = "Hệ thống"

# Độ dài tối đa của các cột chữ của AuditEntry (test so với model).
ACTION_MAX_LENGTH = 64
OBJECT_TYPE_MAX_LENGTH = 64
OBJECT_CODE_MAX_LENGTH = 150
ACTOR_LABEL_MAX_LENGTH = 150
REASON_MAX_LENGTH = 500

# ENTITY_VERB chữ HOA: ít nhất hai phần nối bằng "_" (USER_CREATE,
# USER_INITIAL_PASSWORD_SET, WORK_ORDER_APPROVE).
ACTION_PATTERN = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")

# Khóa (đã chuẩn hóa) chứa một trong các mảnh này là khóa cấm.
FORBIDDEN_FRAGMENTS = ("password", "token", "secret")
# Khóa (đã chuẩn hóa) kết thúc bằng một trong các đuôi này là khóa cấm.
FORBIDDEN_SUFFIXES = ("_name", "_email", "_phone", "_plate")
# Khóa (đã chuẩn hóa) trùng một trong các tên này là khóa cấm.
FORBIDDEN_KEYS = frozenset(
    {
        # Khóa API.
        "api_key",
        "raw_key",
        # Thông tin người dùng.
        "name",
        "email",
        "phone",
        "phone_number",
        "mobile",
        "address",
        "id_number",
        "citizen_id",
        "cccd",
        "cmnd",
        "ho_ten",
        "so_dien_thoai",
        # Xe và tài xế (NFR-17). `plate_no`, `driver`: tên trường biển số và tài xế
        # của lượt xe (story 5.10 phần A).
        "plate",
        "plate_no",
        "plate_number",
        "driver",
        "bien_so",
        "driver_id_number",
        # Ảnh.
        "photo",
        "photo_url",
        "image",
    },
)
# Ngoại lệ tường minh: khóa trông giống khóa cấm nhưng không chứa bí mật hay dữ liệu
# cá nhân.
# - `must_change_password`: cờ, không phải mật khẩu.
# - `vessel_name`: tên tàu (story 2.3), là định danh của chuyến cùng số chuyến, không
#   phải tên người.
ALLOWED_KEYS = frozenset({"must_change_password", "vessel_name"})

_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SEPARATORS = re.compile(r"[\s\-]+")


def normalize_key(key: str) -> str:
    """`driverName`, `Driver-Name`, `driver name` -> `driver_name`."""
    return _SEPARATORS.sub("_", _CAMEL_BOUNDARY.sub("_", key)).lower()


def is_forbidden_key(key: str) -> bool:
    normalized = normalize_key(key)
    if normalized in ALLOWED_KEYS:
        return False
    return (
        normalized in FORBIDDEN_KEYS
        or any(fragment in normalized for fragment in FORBIDDEN_FRAGMENTS)
        or normalized.endswith(FORBIDDEN_SUFFIXES)
    )


def actor_label(kind: ActorKind, label: str | None) -> str | None:
    """Giá trị cột "Ai": SYSTEM là "Hệ thống"; tác nhân khác là `label` (tên đăng nhập
    hoặc tên khóa API lúc ghi). None khi tác nhân USER/API_KEY thiếu `label`."""
    if kind is ActorKind.SYSTEM:
        return SYSTEM_LABEL
    if label is None or not label.strip():
        return None
    return label


def forbidden_paths(value: Any, path: str) -> list[str]:
    """Đường dẫn (vd. `after.driver.name`) của mọi khóa cấm trong một giá trị JSON."""
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if isinstance(key, str) and is_forbidden_key(key):
                found.append(child_path)
            found.extend(forbidden_paths(child, child_path))
    elif isinstance(value, list | tuple):
        for index, child in enumerate(value):
            found.extend(forbidden_paths(child, f"{path}[{index}]"))
    return found


def _too_long(name: str, value: str, max_length: int) -> str | None:
    if len(value) <= max_length:
        return None
    return f"{name} dài {len(value)} ký tự, tối đa {max_length}."


def _actor_problems(
    actor_kind: ActorKind,
    actor_id: int | None,
    label: str | None,
) -> list[str]:
    problems: list[str] = []
    resolved = actor_label(actor_kind, label)
    if resolved is None:
        problems.append(
            f"Tác nhân {actor_kind} thiếu label (tên đăng nhập lúc ghi); lớp api dựng "
            "tác nhân bằng mis.common.actors.user_actor(request.user).",
        )
    elif problem := _too_long("label của tác nhân", resolved, ACTOR_LABEL_MAX_LENGTH):
        problems.append(problem)
    if actor_kind is ActorKind.SYSTEM and actor_id is not None:
        problems.append("Tác nhân SYSTEM không có id.")
    if actor_kind is not ActorKind.SYSTEM and actor_id is None:
        problems.append(f"Tác nhân {actor_kind} phải có id.")
    return problems


def _json_problems(name: str, value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, Mapping):
        return [f"{name} phải là dict JSON hoặc None."]
    problems: list[str] = []
    paths = forbidden_paths(value, name)
    if paths:
        problems.append(
            "Không ghi mật khẩu hay dữ liệu cá nhân vào nhật ký (AD-10): "
            + ", ".join(paths),
        )
    try:
        json.dumps(value)
    except (TypeError, ValueError) as error:
        problems.append(f"{name} có giá trị JSON không mã hóa được: {error}.")
    return problems


def check_entry(  # noqa: PLR0913 (đủ các phần của một bản ghi, gọi bằng tên)
    *,
    actor_kind: ActorKind,
    actor_id: int | None,
    label: str | None,
    action: str,
    object_type: str,
    object_code: str,
    before: object,
    after: object,
    reason: str,
) -> list[str]:
    """Mọi chỗ sai của một bản ghi sắp ghi; danh sách rỗng là ghi được."""
    problems = _actor_problems(actor_kind, actor_id, label)
    if not ACTION_PATTERN.fullmatch(action):
        problems.append(f"action '{action}' phải có dạng ENTITY_VERB chữ HOA.")
    if not object_type.strip():
        problems.append("object_type không được rỗng.")
    for name, value, max_length in (
        ("action", action, ACTION_MAX_LENGTH),
        ("object_type", object_type, OBJECT_TYPE_MAX_LENGTH),
        ("object_code", object_code, OBJECT_CODE_MAX_LENGTH),
    ):
        if problem := _too_long(name, value, max_length):
            problems.append(problem)
    problems.extend(_json_problems("before", before))
    problems.extend(_json_problems("after", after))
    if problem := _too_long("reason", reason, REASON_MAX_LENGTH):
        problems.append(problem)
    return problems
