"""Khung API ngoài `/api/ext/v1` cho hệ thống của nhóm (AD-15, AD-16; story 7.1).

Gắn vào NinjaAPI ngoài (xem `config/api_ext.py`):
- `auth=ApiKeyAuth(resolver=...)`: xác thực mặc định của API, nhận
  `Authorization: Bearer <key>`. `common` không import `identity`, nên hàm tra key
  (`identity.services.resolve_api_key`) được truyền vào lúc dựng;
- `register_ext_scopes(api)`: decorator mức API (mode "view", chạy trước xác thực) ghi
  phạm vi của operation vào request để `ApiKeyAuth` so với phạm vi của key.

Router ngoài chỉ được tạo bằng `ext_router(scope)`: router mang phạm vi, và mỗi
operation của nó mang khóa `x-mis-key-scope` trong OpenAPI (test CI duyệt khóa này).

Thứ tự từ chối của một request:
1. thiếu header Bearer, key sai định dạng, không có hoặc đã thu hồi: 401
   `NOT_AUTHENTICATED`;
2. phạm vi của key khác phạm vi của operation: 403 `PERMISSION_DENIED`;
3. vượt giới hạn tần suất của key (`MIS_EXT_RATE_LIMITS`): 429 `RATE_LIMITED` kèm
   `retry_after_s` và header `Retry-After`;
4. qua cả ba: `request.auth` là `ResolvedApiKey`.
Operation không có phạm vi thì không bao giờ qua bước 2 (lúc dựng API nó đã là lỗi cấu
hình), nên xác thực mặc định từ chối mọi request không thuộc một `ext_router`.
"""

from __future__ import annotations

import inspect
import math
import time
from dataclasses import dataclass
from functools import wraps
from typing import TYPE_CHECKING
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from ninja import Router
from ninja.constants import NOT_SET
from ninja.errors import ConfigError
from ninja.security import HttpBearer

from mis.common.auth import operation_of
from mis.common.errors import DomainError
from mis.common.errors import ErrorCode
from mis.common.scopes import EXT_SCOPES
from mis.common.scopes import ExtScope

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.http import HttpRequest
    from ninja import NinjaAPI
    from ninja.operation import Operation

__all__ = [
    "EXT_SCOPES",
    "ApiKeyAuth",
    "ExtRouter",
    "ExtScope",
    "ResolvedApiKey",
    "ext_router",
    "ping_payload",
    "register_ext_scopes",
]

def ping_payload(request: HttpRequest) -> dict[str, Any]:
    """Body của mọi endpoint kiểm kết nối `/ping` (ExtPingOut): phạm vi, prefix của key
    vừa dùng, giờ máy chủ. Một chỗ cho cả ba phạm vi để chúng không lệch nhau."""
    resolved = request.auth  # type: ignore[attr-defined]
    return {
        "scope": resolved.scope,
        "key_prefix": resolved.prefix,
        "server_time": timezone.now(),
    }


# Khóa mở rộng của OpenAPI mang phạm vi của một operation ngoài.
SCOPE_EXTRA_KEY = "x-mis-key-scope"

# Thuộc tính request mang phạm vi của operation; decorator của `register_ext_scopes`
# ghi vào.
EXT_SCOPE_ATTR = "_mis_ext_scope"

# Khóa cache của bộ đếm tần suất: một bộ đếm cho mỗi key, mỗi cửa sổ.
RATE_CACHE_KEY = "mis:ext-rate:{key_id}:{window_index}"


@dataclass(frozen=True, slots=True)
class ResolvedApiKey:
    """Key hợp lệ, chưa thu hồi, của request hiện tại (`request.auth` của API ngoài).

    Không mang chuỗi key hay bản băm.
    """

    id: int
    scope: str
    prefix: str


class ExtRouter(Router):
    """Router của API ngoài: mọi operation thuộc phạm vi `scope`. Chỉ tạo bằng
    `ext_router(scope)`."""

    def __init__(self, scope: str, *, tags: list[str] | None = None) -> None:
        if scope not in EXT_SCOPES:
            msg = (
                f"ext_router: phạm vi '{scope}' không có trong {list(EXT_SCOPES)} "
                "(mis/common/scopes.py)."
            )
            raise ConfigError(msg)
        super().__init__(tags=tags if tags is not None else [scope])
        self.scope = scope

    def add_api_operation(
        self,
        path: str,
        methods: list[str],
        view_func: Callable[..., Any],
        *,
        openapi_extra: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        extra = dict(openapi_extra or {})
        declared = extra.get(SCOPE_EXTRA_KEY, self.scope)
        if declared != self.scope:
            msg = (
                f"Operation {path} khai {SCOPE_EXTRA_KEY}='{declared}' trong router "
                f"phạm vi '{self.scope}'. Phạm vi lấy từ ext_router, không khai tay."
            )
            raise ConfigError(msg)
        extra[SCOPE_EXTRA_KEY] = self.scope
        super().add_api_operation(
            path,
            methods,
            view_func,
            openapi_extra=extra,
            **kwargs,
        )

    def add_router(self, *args: Any, **kwargs: Any) -> None:
        msg = (
            "Router của API ngoài không lồng router khác: mỗi operation thuộc đúng một "
            "ext_router, gắn thẳng vào NinjaAPI ngoài."
        )
        raise ConfigError(msg)


def ext_router(scope: str, *, tags: list[str] | None = None) -> ExtRouter:
    """Router cho API ngoài, mọi operation thuộc phạm vi `scope` (`optimizer`, `ai`,
    `unity`). Phạm vi lạ thì `ConfigError`. Tag mặc định là tên phạm vi."""
    return ExtRouter(scope, tags=tags)


class ApiKeyAuth(HttpBearer):
    """`Authorization: Bearer <key>` rồi so phạm vi và đếm tần suất (thứ tự ở đầu
    module). `resolver` nhận chuỗi key, trả `ResolvedApiKey` hoặc None (sai, không có,
    đã thu hồi); nó được gọi ở mọi request, không cache, nên thu hồi có hiệu lực ngay ở
    request kế tiếp."""

    def __init__(self, resolver: Callable[[str], ResolvedApiKey | None]) -> None:
        super().__init__()
        self.resolver = resolver

    def authenticate(self, request: HttpRequest, token: str) -> ResolvedApiKey | None:
        resolved = self.resolver(token)
        if resolved is None:
            # Ninja chuyển None thành AuthenticationError: 401 NOT_AUTHENTICATED.
            return None
        operation_scope: str | None = getattr(request, EXT_SCOPE_ATTR, None)
        if operation_scope is None:
            # Không đi qua register_ext_scopes: không bao giờ cho qua.
            raise DomainError(ErrorCode.PERMISSION_DENIED)
        if resolved.scope != operation_scope:
            raise DomainError(
                ErrorCode.PERMISSION_DENIED,
                message=f"Key {resolved.scope} không được gọi API {operation_scope}.",
            )
        check_rate_limit(resolved)
        return resolved


def rate_window(now: float, window_s: int) -> tuple[int, int]:
    """(số thứ tự cửa sổ cố định chứa `now`, số giây nguyên còn lại tới hết cửa sổ,
    tối thiểu 1)."""
    index = int(now // window_s)
    remaining = math.ceil((index + 1) * window_s - now)
    return index, max(1, remaining)


def check_rate_limit(resolved: ResolvedApiKey, now: float | None = None) -> None:
    """Đếm request của key trong cửa sổ cố định hiện tại; vượt giới hạn của phạm vi
    (`MIS_EXT_RATE_LIMITS`: số request, cửa sổ giây) thì 429 `RATE_LIMITED`.

    Tính theo key, không theo IP. Bộ đếm nằm trên `django.core.cache` (DatabaseCache,
    AD-1 cấm cache server). Đếm bằng đọc rồi ghi (`get` + `set`), không nguyên tử, nên
    vài request gửi đồng thời có thể cùng đọc một giá trị và lọt quá giới hạn một chút;
    chấp nhận được với giới hạn mềm này.
    """
    limit, window_s = settings.MIS_EXT_RATE_LIMITS[resolved.scope]
    current = time.time() if now is None else now
    index, retry_after_s = rate_window(current, window_s)
    key = RATE_CACHE_KEY.format(key_id=resolved.id, window_index=index)
    # Giữ bộ đếm thêm một cửa sổ cho lệch giờ nhỏ; mỗi lần ghi đều đặt lại timeout này
    # (không dùng `cache.incr`: với DatabaseCache nó ghi lại bằng TIMEOUT mặc định 300
    # giây, làm bảng cache phình và bị cull, mất cả bộ đếm đăng nhập sai của allauth).
    count = cache.get(key, 0) + 1
    cache.set(key, count, timeout=window_s * 2)
    if count > limit:
        raise DomainError(ErrorCode.RATE_LIMITED, retry_after_s=retry_after_s)


def register_ext_scopes(api: NinjaAPI) -> None:
    """Áp phạm vi key cho mọi operation của API ngoài `api` (dùng cùng
    `auth=ApiKeyAuth(...)`).

    Gọi ngay sau khi tạo NinjaAPI, trước khi router được dựng. Khi dựng, các trường hợp
    sau là lỗi cấu hình (`ConfigError`):
    - operation không khai `operation_id`;
    - operation không thuộc đúng một `ext_router` (khai thẳng trên NinjaAPI, hoặc trong
      router thường gắn vào API);
    - operation, router hay lần gắn router đặt `auth=` riêng, hoặc API quên
      `auth=ApiKeyAuth(...)`.
    """
    api.add_decorator(_tag_scope, mode="view")


def _check_routers(api: NinjaAPI) -> None:
    """Mọi router gắn vào API ngoài là `ext_router` gắn không kèm `auth=`; NinjaAPI
    không có operation khai thẳng."""
    # Ninja 1.8.0 (ghim cứng, AD-1): `_router_registrations` giữ (prefix, router, auth,
    # throttle, tags, url_name_prefix) của mỗi lần `add_router`.
    for _prefix, router, auth, *_rest in api._router_registrations:  # noqa: SLF001
        if router is api.default_router:
            if router.path_operations:
                paths = ", ".join(sorted(router.path_operations))
                msg = (
                    f"API ngoài có operation khai thẳng trên NinjaAPI ({paths}). Khai "
                    "trong một ext_router(scope) để operation có phạm vi key."
                )
                raise ConfigError(msg)
            continue
        if not isinstance(router, ExtRouter):
            msg = (
                "API ngoài chỉ nhận router tạo bằng mis.common.ext.ext_router(scope); "
                f"gặp router thường với {sorted(router.path_operations)}."
            )
            raise ConfigError(msg)
        if auth is not NOT_SET:
            msg = (
                f"Router phạm vi '{router.scope}' được gắn kèm auth=. Bỏ auth=: API "
                "ngoài chỉ xác thực bằng ApiKeyAuth mặc định."
            )
            raise ConfigError(msg)


def _check_operation(operation: Operation) -> str:
    """Phạm vi của operation; lỗi cấu hình nếu operation lách được xác thực bằng key."""
    operation_id = operation.operation_id
    if not operation_id:
        name = f"{operation.view_func.__module__}.{operation.view_func.__name__}"
        msg = (
            f"Endpoint {name} của API ngoài chưa khai operation_id. Khai rõ: nó là tên "
            "hàm của client các nhóm sinh từ OpenAPI, đổi là phá vỡ hợp đồng."
        )
        raise ConfigError(msg)
    _check_routers(operation.api)
    scope = (operation.openapi_extra or {}).get(SCOPE_EXTRA_KEY)
    if scope not in EXT_SCOPES:
        msg = (
            f"Operation '{operation_id}' không thuộc ext_router nào. Khai trong router "
            "tạo bằng mis.common.ext.ext_router(scope)."
        )
        raise ConfigError(msg)
    api_auth = operation.api.auth
    callbacks = operation.auth_callbacks
    if not (
        operation.auth_param is NOT_SET
        and isinstance(api_auth, list)
        and len(api_auth) == 1
        and isinstance(api_auth[0], ApiKeyAuth)
        and len(callbacks) == 1
        and callbacks[0] is api_auth[0]
    ):
        msg = (
            f"Operation '{operation_id}' không dùng ApiKeyAuth mặc định của API ngoài. "
            "Bỏ auth= ở endpoint và router: phạm vi lấy từ ext_router."
        )
        raise ConfigError(msg)
    return scope


def _tag_scope(run: Callable[..., Any]) -> Callable[..., Any]:
    scope = _check_operation(operation_of(run, "register_ext_scopes"))

    if inspect.iscoroutinefunction(run):

        @wraps(run)
        async def tag_async(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
            setattr(request, EXT_SCOPE_ATTR, scope)
            return await run(request, *args, **kwargs)

        return tag_async

    @wraps(run)
    def tag(request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
        setattr(request, EXT_SCOPE_ATTR, scope)
        return run(request, *args, **kwargs)

    return tag
