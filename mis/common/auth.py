"""Xác thực mặc định của NinjaAPI nội bộ: phiên Django + ma trận quyền (AD-18).

Gắn hai thứ vào cùng một NinjaAPI (xem `config/api.py`):
- `auth=PermissionAuth()`: xác thực mặc định của API;
- `register_permission_matrix(api)`: decorator mức API (mode "view", chạy trước
  xác thực) ghi `operation_id` của operation vào request để `PermissionAuth` tra
  ma trận.

Ninja chỉ đưa `request` cho callback xác thực, không cho biết operation nào đang
chạy, nên cần decorator mức API. Ninja áp decorator cho từng operation khi dựng
router lần đầu (lúc sinh URL, hoặc sớm hơn nếu có lời gọi `get_openapi_schema()`),
kể cả operation thêm sau này, nên endpoint không phải gắn gì thêm. Sau lần dựng đó
router bị đóng băng: gọi `register_permission_matrix` muộn hơn thì Ninja báo
`ConfigError`.

Thứ tự từ chối:
1. dòng công khai (chỉ GET/HEAD/OPTIONS) thì qua luôn, không nạp phiên;
2. chưa đăng nhập thì 401 `NOT_AUTHENTICATED`, kể cả lệnh ghi thiếu CSRF;
3. đã đăng nhập mà CSRF sai thì 403 `CSRF_FAILED`;
4. vai trò không có trong dòng, hoặc operation không có dòng nào, thì 403
   `PERMISSION_DENIED`.
Ma trận được kiểm trước khi Ninja đọc body, nên vai trò không có quyền không nhận
được lỗi 422 của schema.
"""

from __future__ import annotations

import inspect
from functools import wraps
from typing import TYPE_CHECKING
from typing import Any

from ninja.errors import ConfigError
from ninja.operation import Operation
from ninja.security import SessionAuth

from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.permissions import allowed
from mis.common.permissions import is_public

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpRequest
    from ninja import NinjaAPI

# Thuộc tính request mang operation_id; decorator của `register_permission_matrix`
# ghi vào.
OPERATION_ID_ATTR = "_mis_operation_id"

# Dòng công khai không kiểm CSRF, nên chỉ cho phương thức chỉ đọc.
PUBLIC_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class PermissionAuth(SessionAuth):
    """Phiên Django (kèm kiểm CSRF của SessionAuth) rồi tra ma trận theo `operation_id`.

    Không import `identity`: vai trò đọc bằng `getattr(user, "role", None)`.
    """

    def __call__(self, request: HttpRequest) -> Any:
        operation_id: str | None = getattr(request, OPERATION_ID_ATTR, None)
        if operation_id is not None and is_public(operation_id):
            # Không gọi SessionAuth: không nạp phiên (không thêm `Vary: Cookie`) và
            # không kiểm CSRF; dòng công khai chỉ nhận GET/HEAD/OPTIONS.
            return True
        if not request.user.is_authenticated:
            # Trước CSRF: chưa đăng nhập luôn là 401 NOT_AUTHENTICATED (Ninja chuyển
            # None thành AuthenticationError), không phải 403 CSRF.
            return None
        user = super().__call__(request)
        if user is None:
            return None
        if operation_id is None or not allowed(
            operation_id,
            getattr(user, "role", None),
        ):
            # Ninja chuyển lỗi trong callback xác thực qua handler chung: 403.
            raise DomainError(ErrorCode.PERMISSION_DENIED)
        return user


def register_permission_matrix(api: NinjaAPI) -> None:
    """Áp ma trận quyền cho mọi operation của `api` (dùng cùng `auth=PermissionAuth()`).

    Gọi ngay sau khi tạo NinjaAPI, trước khi router được dựng. Khi dựng, các trường
    hợp sau là lỗi cấu hình (`ConfigError`), vì như vậy là lách ma trận:
    - operation không khai `operation_id` (id mặc định của Ninja đổi khi dời hàm);
    - operation không dùng đúng instance `PermissionAuth` mặc định của API (endpoint
      tự đặt `auth=`, kể cả `auth=None` hay `PermissionAuth(csrf=False)`, hoặc API
      quên `auth=PermissionAuth()`);
    - dòng công khai nhận phương thức ghi.
    Vì vậy OpenAPI ghi `PermissionAuth` cho mọi operation, kể cả dòng công khai;
    công khai hay không chỉ đọc ở ma trận.
    """
    api.add_decorator(_tag_operation_id, mode="view")


def operation_of(
    run: Callable[..., Any],
    owner: str = "register_permission_matrix",
) -> Operation:
    """Operation sở hữu `run` (decorator mode "view" nhận `operation.run`). `owner` là
    tên hàm đăng ký decorator, để nêu trong lỗi cấu hình (API ngoài dùng chung hàm này,
    `mis/common/ext.py`)."""
    operation = getattr(inspect.unwrap(run), "__self__", None)
    if not isinstance(operation, Operation):
        msg = (
            f"{owner}: không tìm thấy Operation của Ninja sau các decorator; decorator "
            "mode 'view' khác cần dùng functools.wraps."
        )
        raise ConfigError(msg)
    return operation


def _check_operation(operation: Operation) -> str:
    """operation_id của operation; lỗi cấu hình nếu operation lách được ma trận."""
    operation_id = operation.operation_id
    if not operation_id:
        name = f"{operation.view_func.__module__}.{operation.view_func.__name__}"
        msg = (
            f"Endpoint {name} chưa khai operation_id. Khai operation_id rõ ràng: nó là "
            "khóa của ma trận quyền và của `permissions` trong /api/me."
        )
        raise ConfigError(msg)
    api_auth = operation.api.auth
    callbacks = operation.auth_callbacks
    if not (
        isinstance(api_auth, list)
        and len(api_auth) == 1
        and isinstance(api_auth[0], PermissionAuth)
        and len(callbacks) == 1
        and callbacks[0] is api_auth[0]
    ):
        msg = (
            f"Operation '{operation_id}' không dùng PermissionAuth mặc định của API. "
            "Bỏ `auth=` ở endpoint: quyền (kể cả công khai) khai trong "
            "mis/common/permissions.py."
        )
        raise ConfigError(msg)
    if is_public(operation_id) and set(operation.methods) - PUBLIC_METHODS:
        msg = (
            f"Operation '{operation_id}' có dòng công khai nhưng nhận "
            f"{sorted(operation.methods)}. Dòng công khai không kiểm CSRF nên chỉ cho "
            "GET/HEAD/OPTIONS."
        )
        raise ConfigError(msg)
    return operation_id


def _tag_operation_id(run: Callable[..., Any]) -> Callable[..., Any]:
    operation_id = _check_operation(operation_of(run))

    if inspect.iscoroutinefunction(run):

        @wraps(run)
        async def tag_async(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
            setattr(request, OPERATION_ID_ATTR, operation_id)
            return await run(request, *args, **kwargs)

        return tag_async

    @wraps(run)
    def tag(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
        setattr(request, OPERATION_ID_ATTR, operation_id)
        return run(request, *args, **kwargs)

    return tag
