"""Lớp api của `identity`: router Ninja, mỗi endpoint gọi một hàm service (AD-2).

Không chứa luật nghiệp vụ, không mở transaction, không truy vấn ORM.
"""

from http import HTTPStatus

from django.contrib.auth import update_session_auth_hash
from ninja import Router
from ninja import Status

from mis.common.actors import Actor
from mis.common.actors import ActorKind
from mis.identity import services
from mis.identity.schemas import InitialPasswordIn  # noqa: TC001 (Ninja đọc lúc chạy)

router = Router(tags=["password"])


@router.post(
    "/password/initial",
    response={HTTPStatus.NO_CONTENT: None},
    operation_id="set_initial_password",
)
def set_initial_password(request, payload: InitialPasswordIn):
    """Đặt mật khẩu mới ở lần đăng nhập đầu (chỉ khi tài khoản còn cờ phải đổi).

    Lưu xong thì cờ tắt; phiên này vẫn dùng được, các phiên khác của tài khoản bị hủy.
    """
    user = services.set_initial_password(
        Actor(kind=ActorKind.USER, id=request.user.pk),
        new_password=payload.new_password,
        new_password_confirm=payload.new_password_confirm,
    )
    # Hash phiên đổi theo mật khẩu: ghi hash mới vào phiên này để không bị đăng xuất.
    update_session_auth_hash(request, user)
    return Status(HTTPStatus.NO_CONTENT, None)
