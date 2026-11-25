// Kiểm thử tải tra cứu container (NFR-01, FR-18; story 2.9): 10 người dùng đồng thời gọi
// trộn danh sách có lọc (GET /api/containers) và chi tiết theo số (GET
// /api/containers/{number}); đạt khi p95 của thời gian phản hồi dưới 2 giây và dưới 1%
// request lỗi.
//
// Chạy bằng `bash scripts/loadtest.sh` (image grafana/k6 có phiên bản cụ thể, cùng mạng
// compose, trên CSDL `seed_demo` quy mô 1.0); không chạy trong `check.sh all` hay CI.
//
// Biến môi trường:
//   BASE_URL           gốc của máy chủ, vd. http://mis-loadtest-django:8000 (bắt buộc)
//   HOST_HEADER        header Host gửi kèm (ALLOWED_HOSTS của settings local), vd.
//                      localhost; để trống thì theo BASE_URL
//   MIS_DEMO_PASSWORD  mật khẩu chung của các tài khoản demo (bắt buộc)
//   VUS, DURATION      số người dùng ảo (mặc định 10) và thời gian đo (mặc định 60s)
//
// Mỗi người dùng ảo đăng nhập đúng một lần qua allauth headless (cookie phiên + CSRF)
// bằng một tài khoản demo có quyền tra cứu (misu Điều độ/Quản trị, mina Quản lý, miko
// Cổng), giữ cookie qua mọi vòng lặp (`noCookiesReset`), rồi lặp: một lần gọi danh sách
// với bộ lọc chọn ngẫu nhiên, một lần gọi chi tiết theo một số lấy từ danh sách, nghỉ
// 0,5-1,5 giây.

import { check, sleep } from 'k6'
import http from 'k6/http'
import exec from 'k6/execution'

const BASE_URL = (__ENV.BASE_URL || '').replace(/\/$/, '')
const HOST_HEADER = __ENV.HOST_HEADER || ''
const PASSWORD = __ENV.MIS_DEMO_PASSWORD || ''
const VUS = Number(__ENV.VUS || 10)
const DURATION = __ENV.DURATION || '60s'
const ACCOUNTS = ['misu', 'mina', 'miko']
const AUTH = '/api/_allauth/browser/v1/auth'
const OWNERS = ['TCX', 'MIN', 'VNL']
const STAGES_OPEN = ['IN_YARD', 'EXPECTED']
const ORDERINGS = ['-created_at', 'created_at', 'number', '-number']

export const options = {
  scenarios: {
    tra_cuu: { executor: 'constant-vus', vus: VUS, duration: DURATION },
  },
  // Giữ cookie phiên và csrftoken qua các vòng lặp: mỗi người dùng chỉ đăng nhập một lần.
  noCookiesReset: true,
  thresholds: {
    http_req_duration: ['p(95)<2000'],
    http_req_failed: ['rate<0.01'],
    // Theo từng loại lời gọi, để thấy p95 riêng trong tóm tắt (cùng ngưỡng).
    'http_req_duration{endpoint:list}': ['p(95)<2000'],
    'http_req_duration{endpoint:detail}': ['p(95)<2000'],
  },
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(90)', 'p(95)', 'p(99)', 'count'],
}

// Lỗi cấu hình hay đăng nhập dừng hẳn cả lượt đo (`exec.test.abort`), không để từng VU
// thử lại liên tục (dồn đăng nhập sai, chạm khóa tạm).
export function setup() {
  if (!BASE_URL || !PASSWORD) exec.test.abort('Thiếu BASE_URL hoặc MIS_DEMO_PASSWORD.')
}

// Trạng thái riêng của từng người dùng ảo (mỗi VU có bản module riêng).
let loggedIn = false
let vesselVisitIds = []
let knownNumbers = []

function headers(extra) {
  const result = { Accept: 'application/json', ...(extra || {}) }
  if (HOST_HEADER) result.Host = HOST_HEADER
  return result
}

function csrfToken() {
  const jar = http.cookieJar()
  const cookies = jar.cookiesForURL(BASE_URL)
  return (cookies.csrftoken || [])[0] || ''
}

function pick(values) {
  return values[Math.floor(Math.random() * values.length)]
}

function login() {
  const username = ACCOUNTS[(exec.vu.idInTest - 1) % ACCOUNTS.length]
  // Chưa đăng nhập: 401 là đúng, và lời gọi này đặt cookie csrftoken.
  http.get(`${BASE_URL}${AUTH}/session`, {
    headers: headers(),
    tags: { endpoint: 'auth' },
    responseCallback: http.expectedStatuses(401),
  })
  const response = http.post(
    `${BASE_URL}${AUTH}/login`,
    JSON.stringify({ username, password: PASSWORD }),
    {
      headers: headers({ 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() }),
      tags: { endpoint: 'auth' },
    },
  )
  if (!check(response, { 'đăng nhập 200': (r) => r.status === 200 })) {
    exec.test.abort(`Không đăng nhập được ${username}: ${response.status} ${response.body}`)
  }
  // Id chuyến cho bộ lọc (API chuyến của 2.3A).
  const visits = http.get(`${BASE_URL}/api/vessel-visits?limit=200`, {
    headers: headers(),
    tags: { endpoint: 'setup' },
  })
  if (visits.status === 200) {
    vesselVisitIds = visits.json('items').map((item) => item.id)
  }
  loggedIn = true
}

// Một đoạn số container như người dùng gõ dở: mã chủ sở hữu, hoặc 3-6 ký tự liền của
// một số đã thấy.
function fragment() {
  if (knownNumbers.length === 0 || Math.random() < 0.3) return pick(OWNERS)
  const number = pick(knownNumbers)
  const length = 3 + Math.floor(Math.random() * 4)
  const start = Math.floor(Math.random() * (number.length - length + 1))
  return number.slice(start, start + length)
}

function listQuery() {
  const params = []
  const add = (key, value) => params.push(`${key}=${encodeURIComponent(value)}`)
  switch (Math.floor(Math.random() * 6)) {
    case 0:
      // Mặc định: lượt chưa đóng, mới nhất trước.
      break
    case 1:
      add('stage', 'IN_YARD')
      if (vesselVisitIds.length > 0) add('vessel_visit_id', pick(vesselVisitIds))
      break
    case 2:
      add('held', 'true')
      break
    case 3:
      add('q', fragment())
      break
    case 4:
      add('stage', 'DEPARTED')
      add('q', fragment())
      break
    default:
      for (const stage of STAGES_OPEN) add('stage', stage)
      add('held', 'false')
      add('ordering', pick(ORDERINGS))
      add('offset', Math.floor(Math.random() * 5) * 50)
  }
  return params.length > 0 ? `?${params.join('&')}` : ''
}

export default function () {
  if (!loggedIn) login()

  const list = http.get(`${BASE_URL}/api/containers${listQuery()}`, {
    headers: headers(),
    tags: { endpoint: 'list', name: 'GET /api/containers' },
  })
  check(list, {
    'danh sách 200': (r) => r.status === 200,
    'danh sách có items và count': (r) =>
      r.status === 200 && Array.isArray(r.json('items')) && typeof r.json('count') === 'number',
  })
  if (list.status === 200) {
    const numbers = list.json('items').map((item) => item.number)
    if (numbers.length > 0) knownNumbers = numbers.slice(0, 50)
  }

  if (knownNumbers.length > 0) {
    const number = pick(knownNumbers)
    // Một nửa số lần gõ dạng hiển thị có khoảng trắng, chữ thường (máy chủ chuẩn hóa).
    const raw =
      Math.random() < 0.5
        ? `${number.slice(0, 4)} ${number.slice(4, 10)} ${number.slice(10)}`.toLowerCase()
        : number
    const detail = http.get(`${BASE_URL}/api/containers/${encodeURIComponent(raw)}`, {
      headers: headers(),
      tags: { endpoint: 'detail', name: 'GET /api/containers/{number}' },
    })
    check(detail, {
      'chi tiết 200': (r) => r.status === 200,
      'chi tiết có lượt': (r) => r.status === 200 && r.json('visits').length > 0,
    })
  }

  sleep(0.5 + Math.random())
}

function ms(value) {
  return value === undefined ? '-' : `${value.toFixed(1)} ms`
}

function trendLine(label, metric) {
  if (!metric) return `${label}: không có dữ liệu`
  const v = metric.values
  return (
    `${label}: p95 ${ms(v['p(95)'])}, p99 ${ms(v['p(99)'])}, trung vị ${ms(v.med)}, ` +
    `lớn nhất ${ms(v.max)}, ${v.count} request`
  )
}

function thresholdsOk(metrics) {
  const lines = []
  let ok = true
  for (const [name, metric] of Object.entries(metrics)) {
    for (const [rule, result] of Object.entries(metric.thresholds || {})) {
      ok = ok && result.ok
      lines.push(`  ${result.ok ? 'ĐẠT ' : 'TRƯỢT'} ${name} ${rule}`)
    }
  }
  return { ok, lines }
}

// Tóm tắt ngắn bằng tiếng Việt (không cần thư viện tải từ mạng); mã thoát vẫn do k6 đặt
// theo threshold (99 khi trượt).
export function handleSummary(data) {
  const m = data.metrics
  const thresholds = thresholdsOk(m)
  const failedRate = m.http_req_failed ? m.http_req_failed.values.rate : 0
  const checks = m.checks ? m.checks.values : { passes: 0, fails: 0 }
  // Dừng trước request đầu tiên (vd. thiếu biến môi trường) thì chưa có http_reqs.
  const reqs = m.http_reqs ? m.http_reqs.values : { count: 0, rate: 0 }
  const text = [
    '',
    '==== Tóm tắt k6: tra cứu container ====',
    `Ngày (UTC): ${new Date().toISOString()}`,
    `Cấu hình: ${VUS} VU, ${DURATION}, đăng nhập một lần mỗi VU, nghỉ 0,5-1,5 giây mỗi vòng`,
    `Thời gian chạy: ${(data.state.testRunDurationMs / 1000).toFixed(1)} giây`,
    `Tổng request: ${reqs.count} (${reqs.rate.toFixed(1)}/giây)`,
    trendLine('Mọi request', m.http_req_duration),
    trendLine('Danh sách', m['http_req_duration{endpoint:list}']),
    trendLine('Chi tiết', m['http_req_duration{endpoint:detail}']),
    `Tỉ lệ request lỗi: ${(failedRate * 100).toFixed(2)}%`,
    `Check: ${checks.passes} đạt, ${checks.fails} trượt`,
    'Threshold:',
    ...thresholds.lines,
    // Không có request nào (dừng sớm) thì không tính là đạt.
    `KẾT QUẢ: ${thresholds.ok && reqs.count > 0 ? 'ĐẠT' : 'KHÔNG ĐẠT'}`,
    '',
  ].join('\n')
  return { stdout: text }
}
