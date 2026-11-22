"""Schema vào/ra của API `identity` (JSON snake_case, enum chữ HOA)."""

from ninja import Schema


class InitialPasswordIn(Schema):
    """Bước "Đặt mật khẩu mới" ở lần đăng nhập đầu: hai ô, không hỏi mật khẩu tạm."""

    new_password: str
    new_password_confirm: str
