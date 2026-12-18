# ruff: noqa: INP001, T201, S310
"""Ghi nhận thời gian sống của stack production trên laptop (story 10.3).

Dịch vụ `uptime` của docker-compose.production.yml chạy file này bằng image
mis_prod_django (chỉ dùng thư viện chuẩn):

    python uptime.py             mỗi MIS_UPTIME_INTERVAL_SECONDS (60) giây kiểm
                                 /api/health nội bộ (http://traefik:80, Host: localhost)
                                 và qua URL công khai của quick tunnel (đọc từ
                                 http://cloudflared:2000/quicktunnel), ghi một dòng JSON
                                 vào MIS_UPTIME_FILE (/status/uptime.jsonl) và ra stdout
    python uptime.py report [N]  tỷ lệ % lần kiểm trả 200 trong N giờ gần nhất
                                 (mặc định 24)

Chỉ ghi nhận và in, không gửi cảnh báo đi đâu (không có kênh). Laptop tắt thì không có
dòng nào: tỷ lệ là "trong lúc máy bật", không phải theo tháng.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path

INTERNAL_URL = os.environ.get("MIS_UPTIME_INTERNAL_URL", "http://traefik:80/api/health")
QUICKTUNNEL_URL = os.environ.get(
    "MIS_UPTIME_QUICKTUNNEL_URL",
    "http://cloudflared:2000/quicktunnel",
)
STATUS_FILE = Path(os.environ.get("MIS_UPTIME_FILE", "/status/uptime.jsonl"))
INTERVAL_SECONDS = int(os.environ.get("MIS_UPTIME_INTERVAL_SECONDS", "60"))
TIMEOUT_SECONDS = 10
HTTP_OK = 200


def http_status(url: str, headers: dict[str, str] | None = None) -> int | None:
    """Mã HTTP của GET `url`; None khi không kết nối được (DNS, từ chối, quá giờ)."""
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except urllib.error.URLError, OSError, TimeoutError:
        return None


def public_url() -> str | None:
    """URL https://….trycloudflare.com hiện tại, từ trang metrics của cloudflared."""
    try:
        with urllib.request.urlopen(QUICKTUNNEL_URL, timeout=TIMEOUT_SECONDS) as resp:
            hostname = json.load(resp).get("hostname") or ""
    except urllib.error.URLError, OSError, TimeoutError, ValueError, AttributeError:
        return None
    return f"https://{hostname}" if hostname else None


def check() -> dict:
    url = public_url()
    return {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        # ALLOWED_HOSTS của production có localhost; cửa `web` của Traefik đặt
        # X-Forwarded-Proto: https nên django không chuyển hướng.
        "internal_status": http_status(INTERNAL_URL, {"Host": "localhost"}),
        "public_url": url,
        "public_status": http_status(f"{url}/api/health") if url else None,
    }


def loop() -> int:
    # PID 1 của container: thoát ngay khi `docker stop`.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    while True:
        started = time.monotonic()
        line = json.dumps(check(), ensure_ascii=False)
        with STATUS_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        print(line, flush=True)
        time.sleep(max(1.0, INTERVAL_SECONDS - (time.monotonic() - started)))


def summarize(lines: list[str], hours: float, now: datetime) -> dict:
    """Số lần kiểm và tỷ lệ % trả 200 (nội bộ, công khai) trong `hours` giờ trước `now`.
    Dòng hỏng (ghi dở khi container dừng) bị bỏ qua."""
    since = now - timedelta(hours=hours)
    total = internal_ok = public_ok = 0
    first = last = None
    for raw in lines:
        try:
            entry = json.loads(raw)
            at = datetime.fromisoformat(entry["time"])
        except ValueError, KeyError, TypeError:
            continue
        if at < since or at > now:
            continue
        total += 1
        internal_ok += entry.get("internal_status") == HTTP_OK
        public_ok += entry.get("public_status") == HTTP_OK
        first = at if first is None or at < first else first
        last = at if last is None or at > last else last
    return {
        "hours": hours,
        "checks": total,
        "internal_ok": internal_ok,
        "public_ok": public_ok,
        "internal_pct": round(100 * internal_ok / total, 2) if total else None,
        "public_pct": round(100 * public_ok / total, 2) if total else None,
        "first": first.isoformat() if first else None,
        "last": last.isoformat() if last else None,
    }


def report(hours: float) -> int:
    lines = (
        STATUS_FILE.read_text(encoding="utf-8").splitlines()
        if STATUS_FILE.exists()
        else []
    )
    result = summarize(lines, hours, datetime.now(UTC))
    if not result["checks"]:
        print(f"Chưa có lần kiểm nào trong {hours:g} giờ gần nhất ({STATUS_FILE}).")
        return 1
    expected = int(hours * 3600 // INTERVAL_SECONDS)
    print(
        f"{hours:g} giờ gần nhất: {result['checks']} lần kiểm "
        f"(nếu máy bật suốt thì khoảng {expected}), "
        f"từ {result['first']} tới {result['last']}.",
    )
    print(
        f"  /api/health nội bộ trả 200: {result['internal_ok']}/{result['checks']} "
        f"= {result['internal_pct']}%",
    )
    print(
        "  /api/health qua URL công khai trả 200: "
        f"{result['public_ok']}/{result['checks']} "
        f"= {result['public_pct']}%",
    )
    print(
        "  (chỉ tính lúc laptop và stack bật; không phải uptime theo tháng của NFR-14)",
    )
    return 0


def main(argv: list[str]) -> int:
    if not argv:
        return loop()
    if argv[0] == "report" and len(argv) <= 2:  # noqa: PLR2004
        try:
            hours = float(argv[1]) if len(argv) == 2 else 24.0  # noqa: PLR2004
        except ValueError:
            hours = -1
        if hours <= 0:
            print("Số giờ phải là số dương.", file=sys.stderr)
            return 2
        return report(hours)
    print("Dùng: python uptime.py [report [giờ]]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
