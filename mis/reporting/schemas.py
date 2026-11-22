"""Schema vào/ra của API `reporting` (JSON snake_case, enum chữ HOA)."""

from ninja import Schema

from mis.common.roles import Role


class MeOut(Schema):
    username: str
    # Tên người dùng, chưa có tên thì tên đăng nhập.
    display_name: str
    role: Role
    role_label: str
    must_change_password: bool
    # operation_id (sắp xếp) vai trò này được gọi, sinh từ ma trận quyền (AD-18),
    # không gồm API công khai. Frontend ẩn hành động và chặn route chỉ theo danh
    # sách này.
    permissions: list[str]
