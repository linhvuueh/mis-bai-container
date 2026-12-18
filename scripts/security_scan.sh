#!/usr/bin/env bash
# Quét bảo mật cục bộ và kiểm lại cơ chế bảo vệ trên stack production (story 10.3; NFR-15).
# Xem docs/security/10-3-quet-bao-mat.md (kết quả và quyết định từng phát hiện).
#
#   bash scripts/security_scan.sh            quét cả ba công cụ, quét bí mật trong mã nguồn,
#                                            kiểm lại production
#   bash scripts/security_scan.sh scan       chỉ ba công cụ + quét bí mật
#   bash scripts/security_scan.sh secrets    chỉ quét bí mật trong mã nguồn
#   bash scripts/security_scan.sh prod       chỉ kiểm lại production (qua cửa local)
#
# Mọi công cụ chạy trong container (image ghim phiên bản), không cài gì lên máy:
# - pip-audit: thư viện Python production (`uv export --no-dev --frozen` từ uv.lock, rồi
#   `pip-audit -r … --no-deps --disable-pip`), image uv của Dockerfile django.
# - npm audit: thư viện frontend production (`--package-lock-only --omit=dev`), image node
#   của dịch vụ frontend dev. Không cài node_modules.
# - trivy: 5 image của stack mis_prod (HIGH, CRITICAL, bỏ lỗi chưa có bản vá), đọc image qua
#   Docker socket, cơ sở dữ liệu lỗ hổng cache trong volume mis_security_trivy_cache.
# - trivy fs --scanners secret: bí mật (khóa, mật khẩu, token) trong cây mã nguồn, bỏ qua
#   .envs/ (env thật, gitignored), .prod-backups/, .prod-status/, node_modules, .venv, .git,
#   frontend/dist, docs/security/raw. Báo cáo chỉ ghi luật, file, dòng (không in bí mật).
# Báo cáo thô (JSON) ghi vào docs/security/raw/ (gitignored); tóm tắt số phát hiện in ra.
#
# Kiểm lại trên production qua http://127.0.0.1:${MIS_PROD_LOCAL_PORT:-8090} (cùng Traefik
# với cửa tunnel): header bảo mật mỗi header một lần, /admin/ và đường admin thật không tới
# django, khóa tạm sau 5 lần đăng nhập sai (tên đăng nhập ngẫu nhiên không tồn tại, không
# khóa ai thật; chỉ ghi bộ đếm lần sai vào bảng cache của CSDL production, hết sau 5 phút),
# API ngoài với key sai trả 401 không kèm dữ liệu.
#
# Chạy lại trong vòng 1 phút có thể chạm giới hạn 10 lần sai/phút theo IP của allauth (cửa
# local là 127.0.0.1): lần sai đầu đã bị khóa, kiểm khóa tạm báo không đạt giả. Đợi 1 phút.
#
# Mã thoát: 0 khi mọi công cụ chạy xong và mọi kiểm lại đạt (có phát hiện vẫn là 0: xem tóm
# tắt); khác 0 khi công cụ lỗi (mạng…) hoặc một kiểm lại không đạt.

set -euo pipefail

export MSYS_NO_PATHCONV=1
if ! command -v docker >/dev/null 2>&1; then
  export PATH="/c/Program Files/Docker/Docker/resources/bin:$PATH"
fi

cd "$(dirname "$0")/.."

PIP_AUDIT_VERSION=2.10.1
UV_IMAGE=ghcr.io/astral-sh/uv:python3.14-bookworm-slim
NODE_IMAGE=node:26-bookworm-slim
TRIVY_IMAGE=docker.io/aquasec/trivy:0.77.0
TRIVY_CACHE_VOLUME=mis_security_trivy_cache
PYTHON_IMAGE=python:3.14-slim-bookworm
CLOUDFLARED_IMAGE=docker.io/cloudflare/cloudflared:2026.12.2
PROD_IMAGES=(mis_prod_django mis_prod_postgres mis_prod_spa mis_prod_traefik "$CLOUDFLARED_IMAGE")

RAW_DIR=docs/security/raw
LOCAL_PORT="${MIS_PROD_LOCAL_PORT:-8090}"
BASE_URL="http://127.0.0.1:${LOCAL_PORT}"
LOGIN_PATH=/api/_allauth/browser/v1/auth/login
LOGIN_LIMIT=5

step() {
  printf '\n==> %s\n' "$1"
}

# Đường dẫn Windows (C:/…) cho `docker run -v` khi chạy trong Git Bash; Linux thì giữ nguyên.
host_path() {
  (cd "$1" && (pwd -W 2>/dev/null || pwd))
}

FAILURES=()
failed() {
  FAILURES+=("$1")
  printf 'KHÔNG ĐẠT: %s\n' "$1"
}
passed() {
  printf 'ĐẠT: %s\n' "$1"
}

# valid_json <file> <khóa bắt buộc>: file là JSON có khóa đó ở gốc (công cụ chạy xong, không
# phải thông báo lỗi).
valid_json() {
  docker run --rm -i "$PYTHON_IMAGE" python -c '
import json, sys
try:
    data = json.load(sys.stdin)
except ValueError:
    sys.exit(1)
sys.exit(0 if isinstance(data, dict) and sys.argv[1] in data else 1)
' "$2" <"$1"
}

scan_pip_audit() {
  step "pip-audit ${PIP_AUDIT_VERSION}: thư viện Python production (uv.lock)"
  local src out status=0
  src="$(host_path .)"
  out="$(host_path "$RAW_DIR")"
  docker run --rm -v "${src}:/src:ro" -v "${out}:/out" -w /src "$UV_IMAGE" sh -c "
    set -e
    uv export --frozen --no-dev --no-emit-project --format requirements-txt \
      --output-file /tmp/requirements.txt --quiet
    uvx --quiet --from 'pip-audit==${PIP_AUDIT_VERSION}' pip-audit \
      -r /tmp/requirements.txt --no-deps --disable-pip --progress-spinner off \
      --format json --output /out/pip-audit.json
  " || status=$?
  # pip-audit thoát 1 khi có phát hiện; báo cáo JSON đủ thì vẫn là chạy xong.
  if [[ -f "$RAW_DIR/pip-audit.json" ]] && valid_json "$RAW_DIR/pip-audit.json" dependencies; then
    echo "Báo cáo: $RAW_DIR/pip-audit.json (mã thoát ${status})"
  else
    failed "pip-audit không chạy xong (mã ${status}; mạng?)"
  fi
}

scan_npm_audit() {
  step "npm audit: thư viện frontend production (frontend/package-lock.json)"
  local src status=0
  src="$(host_path frontend)"
  docker run --rm -v "${src}:/src:ro" -w /src "$NODE_IMAGE" \
    npm audit --package-lock-only --omit=dev --json >"$RAW_DIR/npm-audit.json" || status=$?
  # npm audit thoát 1 khi có phát hiện; lỗi mạng thì JSON chỉ có khóa "error".
  if valid_json "$RAW_DIR/npm-audit.json" auditReportVersion; then
    echo "Báo cáo: $RAW_DIR/npm-audit.json (mã thoát ${status})"
  else
    failed "npm audit không chạy xong (mã ${status}; mạng? xem $RAW_DIR/npm-audit.json)"
  fi
}

scan_trivy() {
  local out image name status
  out="$(host_path "$RAW_DIR")"
  step "trivy: ${#PROD_IMAGES[@]} image của stack mis_prod (HIGH, CRITICAL, có bản vá)"
  if ! docker run --rm "$TRIVY_IMAGE" --version | head -n 1; then
    failed "trivy: không chạy được image ${TRIVY_IMAGE} (mạng?)"
  fi
  for image in "${PROD_IMAGES[@]}"; do
    if ! docker image inspect "$image" >/dev/null 2>&1; then
      failed "trivy: chưa có image ${image} (bật stack trước: bash scripts/prod_tunnel.sh up)"
      continue
    fi
    name="$(basename "${image%%:*}")"
    status=0
    docker run --rm \
      -v /var/run/docker.sock:/var/run/docker.sock \
      -v "${TRIVY_CACHE_VOLUME}:/root/.cache/" \
      -v "${out}:/out" \
      "$TRIVY_IMAGE" image --quiet --image-src docker --scanners vuln \
      --severity HIGH,CRITICAL --ignore-unfixed \
      --format json --output "/out/trivy-${name}.json" "$image" || status=$?
    if ((status == 0)) && valid_json "$RAW_DIR/trivy-${name}.json" ArtifactName; then
      echo "Báo cáo: $RAW_DIR/trivy-${name}.json"
    else
      failed "trivy ${image} không chạy xong (mã ${status}; mạng?)"
    fi
  done
}

SECRETS_REPORT=secrets-trivy.json

scan_secrets() {
  step "trivy fs: bí mật trong mã nguồn (không gồm .envs/, bản sao lưu, node_modules…)"
  local src out status=0
  src="$(host_path .)"
  out="$(host_path "$RAW_DIR")"
  docker run --rm \
    -v "${src}:/src:ro" \
    -v "${TRIVY_CACHE_VOLUME}:/root/.cache/" \
    -v "${out}:/out" \
    "$TRIVY_IMAGE" fs --quiet --scanners secret \
    --skip-dirs /src/.envs --skip-dirs /src/.prod-backups --skip-dirs /src/.prod-status \
    --skip-dirs /src/.git --skip-dirs /src/docs/security/raw --skip-dirs /src/frontend/dist \
    --skip-dirs '**/node_modules' --skip-dirs '**/.venv' \
    --format json --output "/out/${SECRETS_REPORT}" /src || status=$?
  if ((status == 0)) && valid_json "$RAW_DIR/${SECRETS_REPORT}" ArtifactName; then
    echo "Báo cáo: $RAW_DIR/${SECRETS_REPORT}"
  else
    failed "trivy fs (bí mật) không chạy xong (mã ${status})"
  fi
}

# Đếm phát hiện theo mức từ các báo cáo JSON vừa ghi, in bảng tóm tắt (cũng ghi
# $RAW_DIR/summary.txt).
summarize() {
  step "Tóm tắt"
  local raw
  raw="$(host_path "$RAW_DIR")"
  if ! docker run --rm -i -v "${raw}:/raw:ro" "$PYTHON_IMAGE" python - <<'PY' | tee "$RAW_DIR/summary.txt"; then
import json
from collections import Counter
from pathlib import Path

raw = Path("/raw")


def load(name):
    path = raw / name
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return None


pip = load("pip-audit.json")
if pip is not None:
    vulns = [
        (dep["name"], dep["version"], v["id"], ",".join(v.get("fix_versions") or []) or "-")
        for dep in pip.get("dependencies", [])
        for v in dep.get("vulns", [])
    ]
    print(f"pip-audit: {len(pip.get('dependencies', []))} gói, {len(vulns)} lỗ hổng")
    for name, version, vid, fix in vulns:
        print(f"  {name} {version}: {vid} (bản vá: {fix})")

npm = load("npm-audit.json")
if npm is not None and "metadata" in npm:
    counts = npm["metadata"].get("vulnerabilities", {})
    print(
        "npm audit (production): "
        + ", ".join(f"{k} {counts.get(k, 0)}" for k in ("critical", "high", "moderate", "low")),
    )
    for name, item in sorted(npm.get("vulnerabilities", {}).items()):
        titles = [v.get("title", "") for v in item.get("via", []) if isinstance(v, dict)]
        print(f"  {name} ({item.get('severity')}): {'; '.join(titles) or 'qua ' + ', '.join(map(str, item.get('via', [])))}")

for path in sorted(raw.glob("trivy-*.json")):
    report = load(path.name) or {}
    found = [
        (v.get("Severity"), v.get("PkgName"), v.get("InstalledVersion"), v.get("FixedVersion"), v.get("VulnerabilityID"), r.get("Target"))
        for r in report.get("Results") or []
        for v in r.get("Vulnerabilities") or []
    ]
    counts = Counter(f[0] for f in found)
    print(
        f"trivy {report.get('ArtifactName', path.stem)}: "
        f"CRITICAL {counts.get('CRITICAL', 0)}, HIGH {counts.get('HIGH', 0)}",
    )
    for sev, pkg, installed, fixed, vid, target in sorted(found):
        print(f"  {sev} {vid} {pkg} {installed} -> {fixed} ({target})")

secrets = load("secrets-trivy.json")
if secrets is not None:
    found = [
        (r.get("Target"), s.get("StartLine"), s.get("RuleID"), s.get("Severity"))
        for r in secrets.get("Results") or []
        for s in r.get("Secrets") or []
    ]
    print(f"trivy fs (bí mật trong mã nguồn): {len(found)} phát hiện")
    for target, line, rule, sev in sorted(found, key=str):
        print(f"  {sev} {rule} {target}:{line}")
PY
    failed "Tóm tắt không chạy được (image ${PYTHON_IMAGE}?)"
  fi
}

# --- Kiểm lại trên production ------------------------------------------------------

# Ghi chú: curl của Git Bash là chương trình Windows, không ghi được đường dẫn kiểu /tmp
# khi MSYS_NO_PATHCONV=1; mọi output của curl đi qua stdout.

# header_count <các dòng header> <tên>: số dòng header đó (không phân biệt hoa thường).
header_count() {
  printf '%s\n' "$1" | tr -d '\r' | grep -ci "^$2:" || true
}

check_headers() {
  local path headers header count all_ok
  for path in / /bai /api/health; do
    headers="$(curl -s -o /dev/null -D - --max-time 10 "${BASE_URL}${path}" || true)"
    all_ok=1
    for header in Strict-Transport-Security X-Content-Type-Options X-Frame-Options \
      Referrer-Policy Permissions-Policy Cross-Origin-Opener-Policy Content-Security-Policy; do
      count="$(header_count "$headers" "$header")"
      if [[ "$count" != 1 ]]; then
        all_ok=""
        failed "GET ${path}: header ${header} xuất hiện ${count} lần (cần đúng 1)"
      fi
    done
    [[ -z "$all_ok" ]] || passed "GET ${path}: đủ 7 header bảo mật, mỗi header một lần"
  done
}

check_admin() {
  local spa admin_path path body code paths=(/admin/)
  spa="$(curl -s --max-time 10 "${BASE_URL}/" || true)"
  # Bỏ CR, dấu nháy và "/" đầu (env có thể ghi "admin/" hay '/admin/').
  admin_path="$(sed -n 's/^DJANGO_ADMIN_URL=//p' .envs/.production/.django 2>/dev/null |
    tail -n 1 | tr -d '\r"'"'"'' || true)"
  admin_path="${admin_path#"${admin_path%%[!/]*}"}"
  if [[ -z "$admin_path" ]]; then
    failed "Không đọc được DJANGO_ADMIN_URL trong .envs/.production/.django: đường admin thật chưa được kiểm"
  else
    paths+=("/${admin_path}")
  fi
  for path in "${paths[@]}"; do
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "${BASE_URL}${path}" || true)"
    body="$(curl -s --max-time 10 "${BASE_URL}${path}" || true)"
    # Không in đường admin thật (bí mật của env production).
    local label="$path"
    [[ "$path" == /admin/ ]] || label="/<DJANGO_ADMIN_URL>"
    if [[ "$code" == 200 && "$body" == "$spa" ]]; then
      passed "GET ${label}: trang SPA (200, cùng nội dung với /), không tới django"
    else
      failed "GET ${label}: HTTP ${code}, nội dung khác trang SPA (có thể đã tới django)"
    fi
  done
}

check_login_lockout() {
  local username token i code body
  username="scan-$(LC_ALL=C tr -dc 'a-z0-9' </dev/urandom | head -c 12)" || true
  # Lấy cookie csrftoken (cookie Secure: tự gửi lại bằng header, cửa local là http).
  token="$(curl -s -o /dev/null -c - --max-time 10 \
    "${BASE_URL}/api/_allauth/browser/v1/auth/session" | tr -d '\r' |
    awk '$6 == "csrftoken" { print $7 }' | tail -n 1 || true)"
  if [[ -z "$token" ]]; then
    failed "Không lấy được cookie csrftoken từ ${BASE_URL}/api/_allauth/browser/v1/auth/session"
    return
  fi
  local codes=()
  for i in $(seq 1 $((LOGIN_LIMIT + 1))); do
    body="$(curl -s --max-time 10 -w '\n%{http_code}' -X POST "${BASE_URL}${LOGIN_PATH}" \
      -H 'Content-Type: application/json' -H "X-CSRFToken: ${token}" \
      -H "Cookie: csrftoken=${token}" -H "Origin: ${BASE_URL}" \
      --data "{\"username\": \"${username}\", \"password\": \"sai-mat-khau-${i}\"}" || true)"
    code="${body##*$'\n'}"
    if [[ "$body" == *too_many_login_attempts* ]]; then
      codes+=("${code}:khóa")
    else
      codes+=("${code}")
    fi
  done
  echo "Đăng nhập sai liên tiếp $((LOGIN_LIMIT + 1)) lần (tên ngẫu nhiên không tồn tại): ${codes[*]}"
  local expected_ok=1
  for i in $(seq 0 $((LOGIN_LIMIT - 1))); do
    [[ "${codes[$i]}" == 400 ]] || expected_ok=""
  done
  if [[ -n "$expected_ok" && "${codes[$LOGIN_LIMIT]}" == "400:khóa" ]]; then
    passed "Lần sai thứ ${LOGIN_LIMIT} còn được thử, lần thứ $((LOGIN_LIMIT + 1)) bị khóa tạm (too_many_login_attempts)"
  else
    failed "Khóa tạm sau ${LOGIN_LIMIT} lần sai không đúng như mong đợi: ${codes[*]}"
  fi
}

check_ext_api_key() {
  local path body code
  for path in /api/ext/v1/ai/ping /api/ext/v1/ai/container-visits /api/ext/v1/unity/ping; do
    body="$(curl -s --max-time 10 -w '\n%{http_code}' \
      -H 'Authorization: Bearer mis-scan-khoa-sai-0000000000' "${BASE_URL}${path}" || true)"
    code="${body##*$'\n'}"
    body="${body%$'\n'*}"
    if [[ "$code" == 401 && ${#body} -lt 300 && "$body" != *container_code* ]]; then
      passed "GET ${path} với API key sai: 401, không kèm dữ liệu (${#body} byte)"
    else
      failed "GET ${path} với API key sai: HTTP ${code}, ${#body} byte"
    fi
  done
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "${BASE_URL}/api/ext/v1/ai/ping" || true)"
  if [[ "$code" == 401 ]]; then
    passed "GET /api/ext/v1/ai/ping không có key: 401"
  else
    failed "GET /api/ext/v1/ai/ping không có key: HTTP ${code}"
  fi
}

prod_checks() {
  step "Kiểm lại trên production qua ${BASE_URL}"
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "${BASE_URL}/api/health" || true)"
  if [[ "$code" != 200 ]]; then
    failed "${BASE_URL}/api/health trả ${code:-không kết nối được}: bật stack trước (bash scripts/prod_tunnel.sh up)"
    return
  fi
  check_headers
  check_admin
  check_login_lockout
  check_ext_api_key
}

mode="${1:-all}"
case "$mode" in
  all | scan | secrets | prod) ;;
  *)
    echo "Dùng: bash scripts/security_scan.sh [all|scan|secrets|prod]" >&2
    exit 2
    ;;
esac

mkdir -p "$RAW_DIR"
printf 'Quét lúc %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')"
if [[ "$mode" == secrets ]]; then
  rm -f "$RAW_DIR/${SECRETS_REPORT}"
  scan_secrets
  summarize
elif [[ "$mode" != prod ]]; then
  rm -f "$RAW_DIR"/pip-audit.json "$RAW_DIR"/npm-audit.json "$RAW_DIR"/trivy-*.json \
    "$RAW_DIR/${SECRETS_REPORT}"
  scan_pip_audit
  scan_npm_audit
  scan_trivy
  scan_secrets
  summarize
fi
if [[ "$mode" == all || "$mode" == prod ]]; then
  prod_checks 2>&1 | tee "$RAW_DIR/prod-checks.txt"
  # FAILURES của subshell tee không về đây: đọc lại từ file.
  while IFS= read -r line; do
    FAILURES+=("${line#KHÔNG ĐẠT: }")
  done < <(grep '^KHÔNG ĐẠT: ' "$RAW_DIR/prod-checks.txt" || true)
fi

if ((${#FAILURES[@]} > 0)); then
  printf '\n%d mục không đạt hoặc không chạy xong:\n' "${#FAILURES[@]}" >&2
  printf '  - %s\n' "${FAILURES[@]}" >&2
  exit 1
fi
printf '\nXong. Báo cáo thô trong %s/; ghi quyết định vào docs/security/10-3-quet-bao-mat.md.\n' "$RAW_DIR"
