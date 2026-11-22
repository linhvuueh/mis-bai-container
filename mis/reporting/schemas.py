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
