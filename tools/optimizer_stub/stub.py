"""Bộ tối ưu giả (story 7.3 phần C): nhận job và nộp kết quả chỉ qua `/api/ext/v1`.

Chỉ dùng thư viện chuẩn, không import `mis`, `config` hay Django (AD-16): mọi trao đổi
với MIS đi qua giao thức job của hợp đồng EXT/V1 mục 3:

- `POST /optimizer/jobs/claim` (body `{types?}`): 200 kèm `job_code`, `kind`,
  `deadline_at`, `claim_token`, `snapshot`, `request`; 204 khi không có job.
- `POST /optimizer/jobs/{job_code}/result` (body `{claim_token, placements | moves}`).
- `POST /optimizer/jobs/{job_code}/fail` (body `{claim_token, reason}`).

Thành phần:
- `Transport`: một hàm `post(path, body) -> (status, json | None)`. `HttpTransport`
  gọi HTTP thật bằng `urllib` (Bearer key, timeout; 429 thì chờ đúng `retry_after_s` rồi
  gọi lại; lỗi mạng thì ném `TransportError`). Test thay bằng transport chạy trên Django
  test client, nên chạy được stub thật trên API thật mà không cần mạng.
- `Stub.run_once()`: nhận một job, tính câu trả lời theo `Mode`, nộp `result` hay
  `fail`, trả `Outcome`. `Stub.run_forever()`: vòng lặp, lỗi mạng thì log rồi thử lại
  vòng sau.
- Thuật toán chọn ô (`choose_placements`, `choose_moves`) tham lam, chỉ đọc `snapshot`:
  thử block theo thứ tự của snapshot, mỗi chồng (bay, row) đặt ở tier thấp nhất còn
  trống ngay trên container đang có, tôn trọng số tier tối đa, khu (hướng hàng), reefer
  và số ổ cắm, DG và khu DG (kèm DG khác lớp sát mặt), ô đã có container hay đang giữ
  chỗ. Ô đã chọn cho container trước được tính cộng dồn. Đơn giản có chủ ý: chất lượng
  tối ưu là việc của bộ tối ưu thật.

Giới hạn đã biết: stub không thấy ô đích của lệnh được phục vụ (nội bộ của MIS, chưa có
claim), nên chuỗi đảo chuyển có thể bị loại `MOVE_INTO_SERVED_TARGET` khi ô đó nằm cùng
block với container cần lấy; MIS khi đó dựng chuỗi dự phòng. VGM (HC-8) không xét: stub
không biết mức tối đa của MIS.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING
from typing import Any
from typing import Protocol

if TYPE_CHECKING:
    from collections.abc import Callable
    from collections.abc import Collection
    from collections.abc import Iterator
    from collections.abc import Mapping
    from collections.abc import Sequence

logger = logging.getLogger("optimizer_stub")

CLAIM_PATH = "/optimizer/jobs/claim"
RESULT_PATH = "/optimizer/jobs/{job_code}/result"
FAIL_PATH = "/optimizer/jobs/{job_code}/fail"

KIND_SINGLE = "SINGLE"
KIND_VESSEL_BATCH = "VESSEL_BATCH"
KIND_RESHUFFLE = "RESHUFFLE"
KINDS = (KIND_SINGLE, KIND_VESSEL_BATCH, KIND_RESHUFFLE)

FAIL_REASON = "Bộ tối ưu giả: chế độ báo lỗi."
NO_CHAIN_REASON = "Bộ tối ưu giả: không tìm được chuỗi đảo chuyển hợp lệ."

HTTP_OK = 200
HTTP_NO_CONTENT = 204
HTTP_CONFLICT = 409
HTTP_TOO_MANY_REQUESTS = 429
DEFAULT_RETRY_AFTER_S = 1.0
# Nộp muộn: chờ tới quá hạn thêm chừng này giây.
LATE_MARGIN_S = 1.0

OCCUPIED = "OCCUPIED"
RESERVED = "RESERVED"
ZONE_REEFER = "REEFER"
ZONE_DG = "DG"
CATEGORY_DG = "DG"


class Mode(StrEnum):
    """Chế độ trả lời của bộ tối ưu giả."""

    CORRECT = "correct"
    """Trả ô hợp lệ (hay chuỗi đảo chuyển hợp lệ)."""
    VIOLATE = "violate"
    """Như `correct`, nhưng đề xuất đầu tiên vi phạm: vào ô đang có container (HC-1);
    với RESHUFFLE thì bước 1 đặt lơ lửng (HC-2)."""
    LATE = "late"
    """Như `correct`, nhưng chờ quá hạn job rồi mới nộp (MIS trả 409 JOB_EXPIRED)."""
    FAIL = "fail"
    """Báo không giải được (`fail`)."""


class TransportError(Exception):
    """Không gọi được MIS (lỗi mạng, timeout): vòng lặp log rồi thử lại vòng sau."""


class StubError(Exception):
    """MIS trả lời ngoài giao thức (vd. claim không phải 200/204)."""


class Transport(Protocol):
    """Gửi một POST JSON tới `/api/ext/v1` + `path`; trả (HTTP status, JSON hay None
    khi không có body)."""

    def post(
        self,
        path: str,
        body: Mapping[str, Any],
    ) -> tuple[int, dict[str, Any] | None]: ...


def _json_or_none(raw: bytes) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _retry_after(payload: Mapping[str, Any] | None, header: str | None) -> float:
    """Số giây phải chờ của 429: `retry_after_s` trong body, rồi header `Retry-After`,
    không có thì 1 giây."""
    for value in ((payload or {}).get("retry_after_s"), header):
        try:
            seconds = float(value)  # type: ignore[arg-type]
        except TypeError, ValueError:
            continue
        if seconds >= 0:
            return seconds
    return DEFAULT_RETRY_AFTER_S


class HttpTransport:
    """Transport HTTP thật bằng `urllib`: base URL (vd. `http://django:8000/api/ext/v1`),
    header `Authorization: Bearer <key>`, timeout. 429 thì chờ đúng `retry_after_s` rồi
    gọi lại; lỗi mạng hay timeout thì ném `TransportError`. `opener`/`sleep` thay được
    để test."""

    def __init__(
        self,
        base_url: str,
        key: str,
        *,
        timeout_s: float = 10.0,
        opener: Callable[..., Any] = urllib.request.urlopen,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._key = key
        self._timeout_s = timeout_s
        self._opener = opener
        self._sleep = sleep

    def post(
        self,
        path: str,
        body: Mapping[str, Any],
    ) -> tuple[int, dict[str, Any] | None]:
        data = json.dumps(body).encode()
        while True:
            request = urllib.request.Request(  # noqa: S310 (URL do người chạy cấu hình)
                f"{self.base_url}{path}",
                data=data,
                method="POST",
                headers={
                    "Authorization": f"Bearer {self._key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
            header: str | None = None
            try:
                with self._opener(request, timeout=self._timeout_s) as response:
                    status = response.status
                    raw = response.read()
            except urllib.error.HTTPError as error:
                status = error.code
                raw = error.read()
                header = error.headers.get("Retry-After") if error.headers else None
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                msg = f"Không gọi được {self.base_url}{path}: {error}"
                raise TransportError(msg) from error
            payload = _json_or_none(raw)
            if status != HTTP_TOO_MANY_REQUESTS:
                return status, payload
            wait = _retry_after(payload, header)
            logger.warning("MIS trả 429, chờ %.1f giây rồi gọi lại %s.", wait, path)
            self._sleep(wait)


# ---------------------------------------------------------------------------
# Thuật toán chọn ô (chỉ đọc snapshot).
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Cell:
    """Một ô: block, bay, row, tier."""

    block: str
    bay: int
    row: int
    tier: int

    @property
    def code(self) -> str:
        return f"{self.block}-{self.bay}-{self.row}-{self.tier}"

    @property
    def stack(self) -> tuple[str, int, int]:
        return (self.block, self.bay, self.row)


@dataclass(slots=True)
class _Occupant:
    kind: str
    number: str
    leaving: bool = False


def _is_dg(facts: Mapping[str, Any]) -> bool:
    return facts.get("category") == CATEGORY_DG


def _imdg_differs(first: object, second: object) -> bool:
    """Khác lớp IMDG; lớp chưa rõ (None) xem như khác mọi lớp (như HC-7 của MIS)."""
    return first is None or second is None or first != second


@dataclass(slots=True)
class YardView:
    """Bãi theo snapshot của job, cộng dồn các ô stub đã chọn."""

    blocks: dict[str, dict[str, Any]]
    facts: dict[str, dict[str, Any]]
    cells: dict[Cell, _Occupant] = field(default_factory=dict)
    heights: dict[tuple[str, int, int], int] = field(default_factory=dict)

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, Any]) -> YardView:
        view = cls(
            blocks={block["code"]: block for block in snapshot.get("blocks", [])},
            facts={
                entry["container_number"]: entry
                for entry in snapshot.get("containers", [])
            },
        )
        for claim in snapshot.get("claims", []):
            slot = claim["slot"]
            view.put(
                Cell(slot["block_code"], slot["bay"], slot["row"], slot["tier"]),
                claim["container_number"],
                claim["kind"],
                leaving=bool(claim.get("leaving")),
            )
        return view

    def put(
        self,
        cell: Cell,
        number: str,
        kind: str,
        *,
        leaving: bool = False,
    ) -> None:
        self.cells[cell] = _Occupant(kind=kind, number=number, leaving=leaving)
        self.heights[cell.stack] = max(self.heights.get(cell.stack, 0), cell.tier)

    def remove(self, cell: Cell) -> None:
        del self.cells[cell]
        tier = self.heights.get(cell.stack, 0)
        while tier > 0 and Cell(*cell.stack, tier) not in self.cells:
            tier -= 1
        self.heights[cell.stack] = tier

    def find(self, number: str) -> Cell | None:
        """Ô `OCCUPIED` của container `number`."""
        for cell, occupant in self.cells.items():
            if occupant.number == number and occupant.kind == OCCUPIED:
                return cell
        return None

    def fits_zone(self, block: Mapping[str, Any], facts: Mapping[str, Any]) -> bool:
        """Khu hợp: hướng hàng (HC-4), cần ổ cắm thì khu REEFER (HC-5), DG thì khu DG
        (HC-6)."""
        if block.get("zone") != facts.get("direction"):
            return False
        if facts.get("reefer") and block.get("special_zone") != ZONE_REEFER:
            return False
        return not (_is_dg(facts) and block.get("special_zone") != ZONE_DG)

    def has_plug(self, block: Mapping[str, Any], number: str) -> bool:
        """Block còn ổ cắm cho container `number` (HC-5): đếm container cần ổ trong
        block, mỗi container một lần."""
        code = block["code"]
        needing = {
            occupant.number
            for cell, occupant in self.cells.items()
            if cell.block == code and self.facts.get(occupant.number, {}).get("reefer")
        }
        needing.add(number)
        return len(needing) <= int(block.get("reefer_plugs") or 0)

    def dg_conflict(self, cell: Cell, facts: Mapping[str, Any]) -> bool:
        """Container DG sát mặt với container DG khác lớp (HC-7)."""
        if not _is_dg(facts):
            return False
        number = facts["container_number"]
        for bay, row, tier in (
            (cell.bay, cell.row, cell.tier - 1),
            (cell.bay, cell.row, cell.tier + 1),
            (cell.bay, cell.row - 1, cell.tier),
            (cell.bay, cell.row + 1, cell.tier),
            (cell.bay - 1, cell.row, cell.tier),
            (cell.bay + 1, cell.row, cell.tier),
        ):
            occupant = self.cells.get(Cell(cell.block, bay, row, tier))
            if occupant is None or occupant.number == number:
                continue
            other = self.facts.get(occupant.number, {})
            if _is_dg(other) and _imdg_differs(
                facts.get("imdg_class"),
                other.get("imdg_class"),
            ):
                return True
        return False

    def stacks(self, block: Mapping[str, Any]) -> Iterator[tuple[str, int, int]]:
        for bay in range(1, int(block["bays"]) + 1):
            for row in range(1, int(block["rows"]) + 1):
                yield (block["code"], bay, row)

    def next_cell(
        self,
        stack: tuple[str, int, int],
        facts: Mapping[str, Any],
        *,
        occupied: bool,
    ) -> Cell | None:
        """Tier thấp nhất còn trống của chồng, ngay trên container đang có; None khi
        chồng đầy (giới hạn tier), container dưới đang rời đi, hoặc (`occupied`: dời
        container thật) ô dưới chỉ là giữ chỗ (không đỡ container thật, HC-2)."""
        block = self.blocks[stack[0]]
        top = self.heights.get(stack, 0)
        tier = top + 1
        if tier > min(int(block["tier_limit"]), int(block["tiers"])):
            return None
        if top:
            below = self.cells.get(Cell(*stack, top))
            if below is None or below.leaving:
                return None
            if occupied and below.kind != OCCUPIED:
                return None
        cell = Cell(*stack, tier)
        if self.dg_conflict(cell, facts):
            return None
        return cell

    def first_free(
        self,
        facts: Mapping[str, Any],
        *,
        occupied: bool,
        skip_stacks: Collection[tuple[str, int, int]] = (),
    ) -> Cell | None:
        """Ô hợp lệ đầu tiên cho container: block theo thứ tự snapshot, rồi bay, row."""
        for block in self.blocks.values():
            if not self.fits_zone(block, facts):
                continue
            if facts.get("reefer") and not self.has_plug(
                block,
                facts["container_number"],
            ):
                continue
            for stack in self.stacks(block):
                if stack in skip_stacks:
                    continue
                cell = self.next_cell(stack, facts, occupied=occupied)
                if cell is not None:
                    return cell
        return None

    def empty_stack(
        self,
        skip_stacks: Collection[tuple[str, int, int]] = (),
    ) -> tuple[str, int, int] | None:
        for block in self.blocks.values():
            for stack in self.stacks(block):
                if stack not in skip_stacks and not self.heights.get(stack):
                    return stack
        return None


def _place_facts(
    view: YardView,
    entry: Mapping[str, Any],
) -> dict[str, Any]:
    """Thuộc tính của container cần xếp (thêm vào `facts` để luật cộng dồn đọc được)."""
    facts = {**view.facts.get(entry["container_number"], {}), **entry}
    view.facts[entry["container_number"]] = facts
    return facts


def choose_placements(
    snapshot: Mapping[str, Any],
    request: Mapping[str, Any],
) -> list[dict[str, str]]:
    """Ô cho từng container của `request.place` (job SINGLE/VESSEL_BATCH), theo thứ tự,
    cộng dồn. Container không tìm được ô thì bỏ khỏi kết quả (MIS dùng dự phòng)."""
    view = YardView.from_snapshot(snapshot)
    placements: list[dict[str, str]] = []
    for entry in request.get("place", []):
        facts = _place_facts(view, entry)
        cell = view.first_free(facts, occupied=False)
        if cell is None:
            continue
        view.put(cell, facts["container_number"], RESERVED)
        placements.append(
            {"container_number": facts["container_number"], "slot": cell.code},
        )
    return placements


def _retrieve_stack(
    view: YardView,
    request: Mapping[str, Any],
) -> tuple[str, int, int] | None:
    retrieve = request.get("retrieve") or {}
    number = retrieve.get("container_number")
    cell = None if number is None else view.find(number)
    return None if cell is None else cell.stack


def choose_moves(
    snapshot: Mapping[str, Any],
    request: Mapping[str, Any],
) -> list[dict[str, Any]] | None:
    """Chuỗi đảo chuyển (job RESHUFFLE): dời các container của `request.place` (đã xếp
    từ trên xuống) sang chồng khác trong các block của snapshot, không đặt vào chồng của
    `request.retrieve`. `from_slot` là vị trí hiện tại (sau các bước trước), `seq` từ 1.
    None khi không dời được đủ mọi container (MIS cần đủ cả chuỗi)."""
    view = YardView.from_snapshot(snapshot)
    retrieve_stack = _retrieve_stack(view, request)
    skip = () if retrieve_stack is None else (retrieve_stack,)
    moves: list[dict[str, Any]] = []
    for seq, entry in enumerate(request.get("place", []), start=1):
        facts = _place_facts(view, entry)
        number = facts["container_number"]
        source = view.find(number)
        if source is None:
            return None
        view.remove(source)
        target = view.first_free(facts, occupied=True, skip_stacks=skip)
        if target is None:
            return None
        view.put(target, number, OCCUPIED)
        moves.append(
            {
                "seq": seq,
                "container_number": number,
                "from_slot": source.code,
                "to_slot": target.code,
            },
        )
    return moves


def violate_placements(
    snapshot: Mapping[str, Any],
    request: Mapping[str, Any],
) -> list[dict[str, str]]:
    """Như `choose_placements`, nhưng container đầu tiên được đề xuất vào một ô đang có
    container trong `claims` (HC-1); snapshot không có claim nào thì vào tier 2 của một
    chồng trống (lơ lửng, HC-2). Các container sau chọn ô như `correct` trên bãi không
    có container đầu (đề xuất của nó bị loại nên MIS không cộng ô đó)."""
    place = request.get("place", [])
    if not place:
        return []
    first = place[0]["container_number"]
    rest = choose_placements(snapshot, {**request, "place": place[1:]})
    claims = list(snapshot.get("claims", []))
    claims.sort(key=lambda claim: claim["kind"] != OCCUPIED)
    if claims:
        slot = claims[0]["slot"]["code"]
    else:
        stack = YardView.from_snapshot(snapshot).empty_stack()
        if stack is None:
            logger.warning(
                "Chế độ violate không dựng được đề xuất vi phạm (không có claim, không "
                "có chồng trống): nộp như correct.",
            )
            return rest
        slot = Cell(*stack, 2).code
    return [{"container_number": first, "slot": slot}, *rest]


def violate_moves(
    snapshot: Mapping[str, Any],
    request: Mapping[str, Any],
) -> list[dict[str, Any]] | None:
    """Như `choose_moves`, nhưng bước 1 đặt vào tier 2 của một chồng trống (lơ lửng,
    HC-2)."""
    moves = choose_moves(snapshot, request)
    if not moves:
        return moves
    view = YardView.from_snapshot(snapshot)
    used = {Cell(*_cell_parts(move["to_slot"])).stack for move in moves}
    retrieve_stack = _retrieve_stack(view, request)
    if retrieve_stack is not None:
        used.add(retrieve_stack)
    stack = view.empty_stack(used)
    if stack is None:
        logger.warning(
            "Chế độ violate không dựng được bước lơ lửng (không có chồng trống): nộp "
            "chuỗi như correct.",
        )
        return moves
    return [{**moves[0], "to_slot": Cell(*stack, 2).code}, *moves[1:]]


def _cell_parts(code: str) -> tuple[str, int, int, int]:
    block, bay, row, tier = code.rsplit("-", 3)
    return block, int(bay), int(row), int(tier)


# ---------------------------------------------------------------------------
# Vòng nhận job.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Outcome:
    """Kết quả xử lý một job: mã, loại, chế độ, HTTP status và body của lần nộp."""

    job_code: str
    kind: str
    mode: Mode
    status: int
    body: dict[str, Any] | None


def _deadline_ts(value: str) -> float:
    return datetime.fromisoformat(value).timestamp()


def _summary(outcome: Outcome) -> str:
    body = outcome.body or {}
    if outcome.status == HTTP_OK and "accepted" in body:
        return (
            f"{body.get('status')}, nhận {len(body.get('accepted', []))}, "
            f"loại {len(body.get('rejected', []))}"
        )
    if outcome.status == HTTP_OK:
        return str(body.get("status"))
    return str(body.get("code") or body)


class Stub:
    """Bộ tối ưu giả: `Stub(transport, mode, kinds=None)`.

    `kinds`: loại job nhận (None: mọi loại). `sleep`, `clock` thay được để test chế độ
    `late` không phải ngủ thật."""

    def __init__(
        self,
        transport: Transport,
        mode: Mode | str = Mode.CORRECT,
        kinds: Sequence[str] | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.transport = transport
        self.mode = Mode(mode)
        self.kinds = list(kinds) if kinds else None
        self._sleep = sleep
        self._clock = clock

    def run_once(self) -> Outcome | None:
        """Nhận một job, tính câu trả lời theo chế độ, nộp `result` hay `fail`. None
        khi không có job (204). Lỗi mạng: `TransportError`; MIS trả claim ngoài giao
        thức: `StubError`."""
        status, claimed = self.transport.post(
            CLAIM_PATH,
            {"types": self.kinds} if self.kinds else {},
        )
        if status == HTTP_NO_CONTENT:
            return None
        if status != HTTP_OK or claimed is None:
            msg = f"Claim trả HTTP {status}: {claimed}"
            raise StubError(msg)
        code = claimed["job_code"]
        kind = claimed["kind"]
        token = claimed["claim_token"]
        if self.mode is Mode.FAIL:
            status, body = self._fail(code, token, FAIL_REASON)
        else:
            answer = self.answer(kind, claimed["snapshot"], claimed["request"])
            if answer is None:
                status, body = self._fail(code, token, NO_CHAIN_REASON)
            else:
                if self.mode is Mode.LATE:
                    wait = (
                        _deadline_ts(claimed["deadline_at"])
                        + LATE_MARGIN_S
                        - self._clock()
                    )
                    if wait > 0:
                        self._sleep(wait)
                status, body = self.transport.post(
                    RESULT_PATH.format(job_code=code),
                    {"claim_token": token, **answer},
                )
        outcome = Outcome(
            job_code=code,
            kind=kind,
            mode=self.mode,
            status=status,
            body=body,
        )
        expected = status == HTTP_OK or (
            status == HTTP_CONFLICT and (body or {}).get("code") == "JOB_EXPIRED"
        )
        logger.log(
            logging.INFO if expected else logging.WARNING,
            "Job %s (%s), chế độ %s: HTTP %s, %s",
            code,
            kind,
            self.mode.value,
            status,
            _summary(outcome),
        )
        return outcome

    def answer(
        self,
        kind: str,
        snapshot: Mapping[str, Any],
        request: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        """Body kết quả (không gồm `claim_token`) theo loại job và chế độ; None khi
        không dựng được chuỗi đảo chuyển."""
        violate = self.mode is Mode.VIOLATE
        if kind == KIND_RESHUFFLE:
            moves = (violate_moves if violate else choose_moves)(snapshot, request)
            return None if not moves else {"moves": moves}
        placements = (violate_placements if violate else choose_placements)(
            snapshot,
            request,
        )
        return {"placements": placements}

    def _fail(
        self,
        code: str,
        token: str,
        reason: str,
    ) -> tuple[int, dict[str, Any] | None]:
        return self.transport.post(
            FAIL_PATH.format(job_code=code),
            {"claim_token": token, "reason": reason},
        )

    def run_forever(
        self,
        interval_s: float = 0.5,
        *,
        max_rounds: int | None = None,
    ) -> None:
        """Gọi `run_once` liên tục; không có job, lỗi mạng, lỗi giao thức hay lỗi bất
        ngờ (vd. body claim sai dạng) thì log rồi ngủ `interval_s` giây. `max_rounds`
        chỉ để test."""
        rounds = 0
        while max_rounds is None or rounds < max_rounds:
            rounds += 1
            try:
                outcome = self.run_once()
            except TransportError as error:
                logger.warning("%s; thử lại sau %.1f giây.", error, interval_s)
                outcome = None
            except StubError as error:
                logger.error("%s; thử lại sau %.1f giây.", error, interval_s)  # noqa: TRY400
                outcome = None
            except Exception:
                # Vòng chạy nền không được chết vì một job lỗi (body sai dạng, đọc dở).
                logger.exception(
                    "Lỗi khi xử lý job; thử lại sau %.1f giây.",
                    interval_s,
                )
                outcome = None
            if outcome is None:
                self._sleep(interval_s)
