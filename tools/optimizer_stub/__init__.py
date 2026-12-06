"""Bộ tối ưu giả trong repo (story 7.3 phần C): chỉ gọi API ngoài `/api/ext/v1`.

Chạy: `python -m tools.optimizer_stub` (từ `/app`), xem README.md cùng thư mục. Chỉ dùng
thư viện chuẩn; không import `mis`, `config` hay Django (AD-16).
"""

from tools.optimizer_stub.stub import HttpTransport
from tools.optimizer_stub.stub import Mode
from tools.optimizer_stub.stub import Outcome
from tools.optimizer_stub.stub import Stub
from tools.optimizer_stub.stub import StubError
from tools.optimizer_stub.stub import Transport
from tools.optimizer_stub.stub import TransportError
from tools.optimizer_stub.stub import choose_moves
from tools.optimizer_stub.stub import choose_placements
from tools.optimizer_stub.stub import violate_moves
from tools.optimizer_stub.stub import violate_placements

__all__ = [
    "HttpTransport",
    "Mode",
    "Outcome",
    "Stub",
    "StubError",
    "Transport",
    "TransportError",
    "choose_moves",
    "choose_placements",
    "violate_moves",
    "violate_placements",
]
