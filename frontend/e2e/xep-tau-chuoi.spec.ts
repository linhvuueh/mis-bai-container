import { randomInt, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type APIResponse, type Browser, type BrowserContext, type Page } from '@playwright/test'

import { currentShift } from '../src/features/cabin/shift-label.ts'
import { containerCheckDigit } from '../src/lib/container-number.ts'
import { selectGateLane } from './gate-lane.ts'
import { ACQUIRE_TIMEOUT_MS, acquireLock, E2E_CONTAINERS_LOCK, RTG_SHIFT_LOCK } from './locks.ts'
import { loginPath } from './login-path.ts'

// LƯU Ý: spec này CHƯA CHẠY lần nào (story 6.5 phần B viết, không chạy e2e trên CSDL dev). Cần chạy trong
// CI (`scripts/check.sh e2e`, có bước dọn dữ liệu e2e trước và sau Playwright) và sửa theo kết quả lần
// chạy đầu.
//
// Story 6.5 phần B: chuỗi xếp tàu đầu-cuối trên máy chủ và worker thật (Epic 6, "Test Playwright cả chuỗi
// trong CI"), một test, có ghi CSDL. Chuỗi đi đường chính của story: danh sách xếp có trước khi container
// tới, lệnh xếp "Bị giữ" rồi tự phát hành khi hết vướng.
//
//  1. Điều độ tạo chuyến `E2E …` còn 5 giờ tới cut-off; import danh sách xếp ở D8 (một dòng: container
//     chưa tới cảng), rồi duyệt kế hoạch ở D3: không lệnh nào phát hành nhưng kế hoạch sang "Đã duyệt",
//     dòng xếp "Bị giữ" kèm "Container chưa vào bãi." (D3 và khối "Lệnh xếp tàu" của D7).
//  2. `e2e-khach-hang` đăng ký hạ hàng xuất vào chuyến đó; `e2e-vao-thang` (GATE, làn IN-1) duyệt, tải một
//     ảnh, xác nhận gate-in; MIS gợi ý ô (job GATE_ORDER của `worker-realtime`), lệnh YARD_IN có RTG; e2e-rtg
//     (gán vào RTG đó cho ca hiện tại) hạ bãi ở R1. Lệnh xếp gắn vào ô nguồn, D3 đổi lý do: "Bị giữ" kèm
//     "Chưa đủ điều kiện qua khu vực giám sát.".
//  3. GATE đặt cờ hải quan "Đủ": lệnh xếp tự phát hành (D3: "Đã phát hành", có RTG, hết chip vấn đề).
//  4. e2e-rtg xếp lên tàu ở R1: thẻ "Xếp tàu · L-…", từ ô trong bãi tới "Làn xe · STS", chip cut-off cảnh báo
//     (còn ≤ 6 giờ); "Bắt đầu" → "Hoàn thành".
//
// Kết thúc ở D7: lượt "Đã rời cảng", rời qua tàu, dòng thời gian có "Vào bãi tại …" rồi "Rời bãi lên tàu";
// nhật ký (GET /api/audit-entries, màn `/nhat-ky`) có đủ các mốc, đúng đối tượng.
//
// Màn đăng ký giao dịch (K1/K2), duyệt (G1), gate-in (G2) và G5 có spec riêng (giao-dich.spec.ts,
// cho-duyet.spec.ts, vao-cong.spec.ts, tra-cuu-container.spec.ts); chuỗi này gọi các bước đó qua API. D8,
// D3, R1, D7 và nhật ký đi qua màn.
//
// Khóa (e2e/locks.ts, đúng thứ tự): phân công ca của e2e-rtg (`RTG_SHIFT_LOCK`) suốt test; container e2e
// (`E2E_CONTAINERS_LOCK`) từ trước gate-in tới khi xếp xong, để các spec API thật khác (cabin.spec.ts,
// block-bay.spec.ts, container.spec.ts) không thêm lệnh cho cùng RTG trong lúc đó. RTG nhận lệnh không có,
// còn lệnh khác, hay đã có người khác được gán ca này: ở máy local test bỏ qua kèm lý do; trong CI
// (`process.env.CI`) test fail, để CI không xanh mà chưa chạy hết chuỗi.
//
// Dọn dữ liệu: container mã chủ `EZY` (sê-ri 990 000–999 999, tách dải của import.spec.ts). Lệnh dọn của
// `scripts/check.sh e2e` (trước và sau Playwright, cả khi test fail) gỡ hết dấu vết còn sửa được:
// `reset_e2e_work_orders` hủy và xóa lệnh của container `EZYU…`, `reset_e2e_gate_transactions` xóa giao
// dịch, lượt xe, ảnh của doanh nghiệp e2e, `reset_e2e_containers` nhấc lượt `EZYU…` còn `IN_YARD` khỏi
// bãi (kể cả khi test dừng sau lúc hạ bãi), `reset_e2e_vessel_visits` xóa kế hoạch, lượt `EXPECTED` và
// chuyến `E2E …`. Phần không xóa được (như mọi spec e2e ghi dữ liệu): nhật ký kiểm toán, OperationEvent và
// lượt `DEPARTED` của container (đã gỡ chuyến). Phân công ca được dọn trong `finally`.
//
// Chữ giao diện đọc từ file dịch; câu và nhãn của máy chủ ghi thẳng ở đây.

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  audit: { tableLabel: string; actions: LabelMap }
  imports: { kind: string; file: string; submit: string; totals: string; commit: string; committed: string }
  queue: { loadTarget: string }
  vesselPlans: {
    items: { tableLabel: string }
    actions: { approve: LabelMap }
  }
  containers: {
    stages: LabelMap
    exitVia: LabelMap
    detail: { held: string; timeline: LabelMap }
  }
  cabin: {
    action: { start: string; complete: string }
    announce: { started: string; done: string }
  }
}
const cab = common.cabin

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const PHONE = { width: 390, height: 844 }
const MINUTE = 60_000
const HOUR = 60 * MINUTE
/** Thay đổi hiện trên màn trong ≤ 5 giây (NFR-03; poll 3 giây). */
const FRESH = { timeout: 5_000 }
/** worker-realtime áp dụng job GATE_ORDER (MIP hay dự phòng) và worker-tasks kiểm/ghi một lần import. */
const WORKER_TIMEOUT = 45_000
const RTG_USER = 'e2e-rtg'
const GATE_USER = 'e2e-vao-thang'
/** Câu lý do giữ của máy chủ (mis/operations/rules/vessel_plan.py, mis/containers/rules/eligibility.py). */
const NOT_IN_YARD = 'Container chưa vào bãi.'
const NOT_CLEARED = 'Chưa đủ điều kiện qua khu vực giám sát.'
/** Tiêu đề cột của mẫu danh sách dỡ/xếp (cùng mẫu container, mis/containers/imports.py). */
const LIST_HEADER = [
  'Số container',
  'Hướng hàng',
  'Loại hàng',
  'Lớp IMDG',
  'VGM (kg)',
  'Nhiệt độ cài đặt (°C)',
  'Số seal',
  'Tên tàu',
  'Số chuyến',
  'Cảng đích (POD)',
  'Hãng tàu',
]
const VOYAGE = '651N'
const LINE = 'MSC'
const VGM_KG = 24600
/** Ảnh PNG 1×1 hợp lệ (máy chủ nhận JPEG, PNG, WEBP). */
const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
)

type RoleKey = 'DISPATCHER_ADMIN' | 'CUSTOMER' | 'GATE' | 'RTG_OPERATOR'
const SESSIONS: Record<RoleKey, { username: string; home: RegExp; viewport: typeof DESKTOP }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: /\/bai$/, viewport: DESKTOP },
  CUSTOMER: { username: 'e2e-khach-hang', home: /\/giao-dich$/, viewport: DESKTOP },
  // GATE đăng nhập ở điện thoại vào trang chọn làn; `sessionOf` chọn làn IN-1 qua API (e2e/gate-lane.ts).
  GATE: { username: GATE_USER, home: /\/chon-lan$/, viewport: PHONE },
  RTG_OPERATOR: { username: RTG_USER, home: /\/cabin$/, viewport: PHONE },
}
const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Tiện ích
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

/** Nhãn hành động như màn nhật ký hiện (`labelOf` của src/features/audit/format-change.ts): có nhãn tiếng
 *  Việt thì nhãn, chưa có thì mã. */
function actionLabel(code: string): string {
  return Object.hasOwn(common.audit.actions, code) ? common.audit.actions[code] : code
}

/** Điều kiện môi trường làm chuỗi không chạy được: local thì bỏ qua test kèm lý do, CI thì fail. */
function skipOrFail(condition: boolean, reason: string) {
  if (process.env.CI) expect(condition, reason).toBe(false)
  else test.skip(condition, reason)
}

async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: SESSIONS[role].viewport })
  const page = await context.newPage()
  await page.goto(loginPath(role))
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(SESSIONS[role].username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page, role).toHaveURL(SESSIONS[role].home)
  if (role === 'GATE') await selectGateLane(context)
  const state = (await context.storageState()).cookies
  cookies.set(role, state)
  await context.close()
  return state
}

async function openAs(browser: Browser, role: RoleKey) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport: SESSIONS[role].viewport, storageState: { cookies: saved, origins: [] } })
  return { context, page: await context.newPage() }
}

/** CSRF và Idempotency-Key mới cho một lần ghi. */
async function writeHeaders(context: BrowserContext): Promise<Record<string, string>> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  return { 'X-CSRFToken': token!, 'Idempotency-Key': randomUUID() }
}

async function okJson<T>(response: APIResponse, label: string): Promise<T> {
  expect(response.ok(), `${label}: ${response.status()} ${await response.text()}`).toBe(true)
  return (await response.json()) as T
}

/** Ngày hôm nay theo lịch Việt Nam: máy chủ kiểm `expected_date` của giao dịch theo ngày giờ Việt Nam, còn
 *  trình duyệt e2e chạy múi UTC. */
function vietnamToday(): string {
  return new Date(Date.now() + 7 * HOUR).toISOString().slice(0, 10)
}

/** Số container hợp lệ mã chủ EZY, sê-ri ngẫu nhiên 990 000–999 999 (`reset_e2e_containers` nhấc lượt
 *  "EZYU…" còn trong bãi, `reset_e2e_work_orders` dọn lệnh của chúng). */
function randomEzyNumber(): string {
  const prefix = `EZYU${String(990_000 + randomInt(0, 10_000))}`
  return `${prefix}${containerCheckDigit(prefix)}`
}

/** Tên tàu riêng của test: `E2E <5 ký tự>` (lệnh dọn xóa theo tiền tố "E2E "). */
function uniqueVessel(): string {
  return `E2E ${randomUUID().slice(0, 5).toUpperCase()}`
}

function csv(rows: readonly (readonly string[])[]): Buffer {
  return Buffer.from(rows.map((row) => row.join(',')).join('\r\n') + '\r\n', 'utf8')
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const card = (page: Page) => page.locator('[data-slot=order-card]')
const primary = (page: Page) => page.locator('[data-slot=cabin-primary]')
const liveRegion = (page: Page) => page.locator('[data-slot=cabin-announcement]')

interface SlotJson {
  code: string
  block_code: string
  bay: number
  row: number
  tier: number
}

interface GateInStatusJson {
  stage: string
  order_code: string | null
  rtg_code: string | null
  slot: SlotJson | null
}

interface AuditEntryJson {
  action: string
  actor_kind: string
  object_type: string
  object_id: number
  object_code: string
  occurred_at: string
}

/** Bỏ mọi phân công còn bỏ được của e2e-rtg. */
async function clearAssignments(context: BrowserContext, userId: number) {
  const list = await okJson<{ items: { id: number; removable: boolean }[] }>(
    await context.request.get(`/api/shift-assignments?user_id=${userId}`),
    'GET /api/shift-assignments',
  )
  for (const item of list.items) {
    if (!item.removable) continue
    const response = await context.request.post(`/api/shift-assignments/${item.id}/remove`, {
      headers: await writeHeaders(context),
      data: { reason: 'Dọn dữ liệu e2e' },
    })
    expect([204, 404], `bỏ gán ${item.id}: ${await response.text()}`).toContain(response.status())
  }
}

/** Gán e2e-rtg vào `rtgCode` cho ca hiện tại (bỏ phân công cũ trước). RTG đã có người khác: `skipOrFail`. */
async function assignRtg(admin: BrowserContext, userId: number, rtgCode: string) {
  await clearAssignments(admin, userId)
  const now = currentShift(Date.now())
  const assign = await admin.request.post('/api/shift-assignments', {
    headers: await writeHeaders(admin),
    data: { user_id: userId, rtg_code: rtgCode, date: now.date, shift: now.shift },
  })
  skipOrFail(assign.status() === 409, `${rtgCode} đã có người được gán ca này: ${await assign.text()}`)
  expect(assign.status(), `gán ${rtgCode}: ${await assign.text()}`).toBe(201)
}

/** Lệnh `code` phải là lệnh duy nhất của `rtgCode` (lệnh hiện tại ở cabin); không thì `skipOrFail`. */
async function expectOnlyOrder(admin: BrowserContext, rtgCode: string, code: string) {
  const queue = await okJson<{ items: { code: string }[] }>(
    await admin.request.get(`/api/work-orders/queue?rtg=${encodeURIComponent(rtgCode)}&limit=200`),
    'GET hàng đợi',
  )
  const others = queue.items.map((item) => item.code).filter((item) => item !== code)
  skipOrFail(others.length > 0, `${rtgCode} còn lệnh ${others.join(', ')}: lệnh ${code} không chắc là lệnh hiện tại ở cabin.`)
  expect(queue.items.map((item) => item.code)).toEqual([code])
}

/** R1: lệnh `code` là thẻ hiện tại; "Bắt đầu" → "Đang làm" → (hết 1 giây khóa) "Hoàn thành". */
async function runAtCabin(page: Page, code: string) {
  await primary(page).click()
  await expect(card(page).locator('[data-slot=order-status]')).toHaveText('Đang làm')
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.started, { code }))
  await expect(primary(page)).toHaveText(cab.action.complete)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled', { timeout: 3_000 })
  await primary(page).click()
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.done, { code }))
}

/** Nhật ký của một loại đối tượng (và một id nếu có) ghi từ `since` trở đi: đọc lần lượt các trang (mới
 *  nhất trước, 100 dòng mỗi trang) tới khi gặp dòng cũ hơn `since` hay hết trang. API không trả id của lượt
 *  xe và kế hoạch, nên hai loại đó lọc theo loại đối tượng rồi so mã (`object_code`) ở bên gọi. */
async function auditSince(admin: BrowserContext, since: number, objectType: string, objectId?: number) {
  const found: AuditEntryJson[] = []
  let cursor: string | null = null
  for (let page = 0; page < 50; page += 1) {
    const query = new URLSearchParams({ object_type: objectType, limit: '100' })
    if (objectId !== undefined) query.set('object_id', String(objectId))
    if (cursor) query.set('cursor', cursor)
    const body = await okJson<{ items: AuditEntryJson[]; next_cursor: string | null }>(
      await admin.request.get(`/api/audit-entries?${query}`),
      `GET /api/audit-entries ${query}`,
    )
    const recent = body.items.filter((entry) => Date.parse(entry.occurred_at) >= since)
    found.push(...recent)
    if (recent.length < body.items.length || !body.next_cursor) break
    cursor = body.next_cursor
  }
  return found
}

/** Dòng xếp của container trên D3 (đọc lại trang để có dữ liệu mới nhất). */
async function reloadPlanRow(page: Page, planCode: string, display: string) {
  await page.goto(`/ke-hoach-tau/${planCode}`)
  await expect(heading(page)).toHaveText(planCode)
  const row = page
    .getByRole('region', { name: common.vesselPlans.items.tableLabel })
    .locator('tbody tr')
    .filter({ hasText: display })
  await expect(row).toHaveCount(1)
  return row
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Chuỗi
// ---------------------------------------------------------------------------------------

test('chuỗi xếp tàu: import danh sách xếp, duyệt ở D3 ("Bị giữ": chưa vào bãi) → đăng ký hạ hàng xuất, GATE duyệt, gate-in, RTG hạ bãi ("Bị giữ": hải quan) → cờ hải quan, lệnh xếp tự phát hành → RTG xếp lên tàu; D7 "Đã rời cảng" qua tàu, nhật ký đủ mốc', async ({
  browser,
}) => {
  // Gồm thời gian chờ hai khóa, mỗi khóa tối đa ACQUIRE_TIMEOUT_MS (e2e/phan-cong-ca.spec.ts giữ phân công
  // của e2e-rtg suốt file).
  test.setTimeout(2 * ACQUIRE_TIMEOUT_MS + 8 * MINUTE)
  // Mốc lọc nhật ký của lần chạy này (máy chủ cùng máy; trừ một phút cho lệch giờ).
  const since = Date.now() - MINUTE
  const releaseShift = await acquireLock(RTG_SHIFT_LOCK)
  let releaseContainers: (() => void) | undefined
  const contexts: BrowserContext[] = []
  let admin: BrowserContext | undefined
  let rtgUserId = 0
  try {
    const opened = await openAs(browser, 'DISPATCHER_ADMIN')
    admin = opened.context
    contexts.push(admin)
    const adminPage = opened.page
    // Mở một trang trước: có cookie csrftoken để gọi API ghi.
    await adminPage.goto('/quan-tri/tau-chuyen')

    const accounts = await okJson<{ items: { id: number; username: string }[] }>(
      await admin.request.get('/api/accounts?limit=200'),
      'GET /api/accounts',
    )
    rtgUserId = accounts.items.find((item) => item.username === RTG_USER)?.id ?? 0
    expect(rtgUserId, `tài khoản ${RTG_USER}`).toBeGreaterThan(0)

    // Chuyến riêng của test, còn 5 giờ tới cut-off (≤ 6 giờ: lệnh xếp đứng đầu hàng đợi, chip cut-off
    // cảnh báo ở cabin).
    const vessel = uniqueVessel()
    const now = Date.now()
    const at = (hours: number) => new Date(now + hours * HOUR).toISOString()
    const voyage = await okJson<{ id: number }>(
      await admin.request.post('/api/vessel-visits', {
        headers: await writeHeaders(admin),
        data: { vessel_name: vessel, voyage_no: VOYAGE, line: LINE, berth: 1, eta: at(6), etb: at(7), etd: at(20), cutoff: at(5) },
      }),
      'tạo chuyến e2e',
    )
    const number = randomEzyNumber()
    const display = `${number.slice(0, 4)} ${number.slice(4, 10)} ${number.slice(10)}`
    const seal = `VN${String(randomInt(10_000, 100_000))}`

    // ---- 1. Import danh sách xếp ở D8 (container chưa tới cảng), duyệt ở D3.
    await adminPage.goto('/quan-tri/import?loai=LOAD_LIST')
    await expect(adminPage.getByLabel(common.imports.kind, { exact: true })).toHaveValue('LOAD_LIST')
    await adminPage.getByLabel(common.imports.file, { exact: true }).setInputFiles({
      name: 'danh-sach-xep-e2e.csv',
      mimeType: 'text/csv',
      // Cùng VGM và seal với lần đăng ký hạ hàng bên dưới: lượt `EXPECTED` này được dùng lại ở cổng.
      buffer: csv([LIST_HEADER, [number, 'Xuất', 'GP', '', String(VGM_KG), '', seal, vessel, VOYAGE, 'SGSIN', LINE]]),
    })
    await adminPage.getByRole('button', { name: common.imports.submit, exact: true }).click()
    await expect(adminPage.locator('[data-slot=totals]')).toHaveText(fill(common.imports.totals, { valid: 1, errors: 0 }), {
      timeout: WORKER_TIMEOUT,
    })
    await adminPage.getByRole('button', { name: fill(common.imports.commit, { n: 1 }), exact: true }).click()
    await expect(adminPage.locator('[data-slot=banner][data-variant=success]')).toHaveText(
      fill(common.imports.committed, { n: 1, create: 1, update: 0, unchanged: 0 }),
      { timeout: WORKER_TIMEOUT },
    )

    // Kế hoạch chỉ có lệnh xếp: vào thẳng "Chờ duyệt".
    const plans = await okJson<{ items: { code: string; vessel_visit_id: number; load_count: number }[] }>(
      await admin.request.get('/api/vessel-plans?status=PENDING_APPROVAL&limit=200'),
      'GET /api/vessel-plans',
    )
    const plan = plans.items.find((item) => item.vessel_visit_id === voyage.id)
    expect(plan, `kế hoạch chờ duyệt của chuyến ${vessel} / ${VOYAGE}`).toBeDefined()
    expect(plan!.load_count).toBe(1)
    const planCode = plan!.code

    let loadRow = await reloadPlanRow(adminPage, planCode, display)
    await expect(loadRow).toContainText('Xếp tàu')
    const loadCode = (await loadRow.getAttribute('data-order'))!
    expect(loadCode).toMatch(/^L-\d+$/)
    const approve = adminPage.locator('[data-slot=plan-approve] [data-slot=button]')
    await expect(approve).toHaveText(fill(common.vesselPlans.actions.approve.submit, { count: 1 }))
    await approve.click()
    // Không lệnh nào phát hành (container chưa vào bãi), nhưng kế hoạch đã duyệt.
    await expect(
      adminPage.locator('[data-slot=toast]').filter({ hasText: common.vesselPlans.actions.approve.none }),
    ).toBeVisible()
    const approvedPlan = await okJson<{ status: string }>(await admin.request.get(`/api/vessel-plans/${planCode}`), 'GET kế hoạch')
    expect(approvedPlan.status).toBe('APPROVED')
    loadRow = await reloadPlanRow(adminPage, planCode, display)
    const issue = loadRow.locator('[data-slot=item-issue]')
    await expect(issue).toHaveText(common.containers.detail.held)
    await expect(issue).toHaveAttribute('data-reason', 'HELD')
    await expect(loadRow.locator('[data-slot=item-issue-detail]')).toHaveText(NOT_IN_YARD)

    // D7: khối "Lệnh xếp tàu" bị giữ, cùng lý do.
    await adminPage.goto(`/container/${number}`)
    await expect(heading(adminPage)).toHaveText(display)
    const loadBlock = adminPage.locator('[data-slot="visit"]').first().locator('[data-slot="visit-load-order"]')
    await expect(loadBlock.locator('[data-slot="load-order-code"]')).toHaveText(loadCode)
    await expect(loadBlock.locator('[data-slot="load-order-held"]')).toHaveText(common.containers.detail.held)
    await expect(loadBlock.locator('[data-slot="load-order-reasons"] li')).toHaveText([NOT_IN_YARD])

    // ---- 2. Đăng ký hạ hàng xuất, GATE duyệt, gate-in, RTG hạ bãi. Giữ khóa container e2e tới khi xếp
    // xong (e2e/locks.ts: sau khóa phân công ca).
    releaseContainers = await acquireLock(E2E_CONTAINERS_LOCK)
    const customer = await openAs(browser, 'CUSTOMER')
    contexts.push(customer.context)
    const transaction = await okJson<{ id: number }>(
      await customer.context.request.post('/api/gate-transactions', {
        headers: await writeHeaders(customer.context),
        data: {
          kind: 'EXPORT_DROP',
          container_number: number,
          cargo_kind: 'GP',
          booking_no: `BKG-${number.slice(4, 10)}`,
          declaration_no: `30${String(randomInt(0, 1_000_000_000)).padStart(9, '0')}`,
          vgm_kg: VGM_KG,
          seal_no: seal,
          vessel_visit_id: voyage.id,
          expected_date: vietnamToday(),
        },
      }),
      'đăng ký hạ hàng xuất',
    )

    const gate = await openAs(browser, 'GATE')
    contexts.push(gate.context)
    const approved = await okJson<{ truck_visit_code: string | null }>(
      await gate.context.request.post(`/api/gate-transactions/${transaction.id}/approve`, {
        headers: await writeHeaders(gate.context),
      }),
      'GATE duyệt',
    )
    const truckVisit = approved.truck_visit_code
    expect(truckVisit, 'mã lượt sau khi duyệt').toMatch(/^LX-\d+$/)

    const photo = await okJson<{ id: number }>(
      await gate.context.request.post(`/api/gate/truck-visits/${truckVisit}/photos`, {
        headers: await writeHeaders(gate.context),
        multipart: { source: 'CAMERA', file: { name: 'anh.png', mimeType: 'image/png', buffer: PNG } },
      }),
      'tải ảnh gate',
    )
    await okJson(
      await gate.context.request.post(`/api/gate/truck-visits/${truckVisit}/gate-in`, {
        headers: await writeHeaders(gate.context),
        data: {
          container_number: number,
          seal_no: seal,
          plate_no: '51C-123.45',
          driver_name: 'Lê Tấn Dũng',
          photo_ids: [photo.id],
        },
      }),
      'xác nhận gate-in',
    )
    // MIS gợi ý ô: chờ tới khi lượt đã có ô, lệnh hạ bãi và RTG (hay đã PLACED mà block không có RTG).
    let placed: GateInStatusJson | undefined
    await expect
      .poll(
        async () => {
          placed = await okJson<GateInStatusJson>(
            await gate.context.request.get(`/api/gate/truck-visits/${truckVisit}/gate-in`),
            'trạng thái gate-in',
          )
          return placed.stage === 'PLACED' || (placed.slot !== null && placed.rtg_code !== null)
        },
        { timeout: WORKER_TIMEOUT, message: 'MIS gợi ý ô và giao RTG cho lượt vừa gate-in' },
      )
      .toBe(true)
    const yardInCode = placed!.order_code
    const target = placed!.slot
    expect(yardInCode, 'lệnh hạ bãi').toMatch(/^L-\d+$/)
    expect(target, 'ô gợi ý').not.toBeNull()
    skipOrFail(!placed!.rtg_code, `Block ${target!.block_code} không có RTG hoạt động phụ trách: lệnh không tới cabin nào.`)
    const rtgCode = placed!.rtg_code!

    await expectOnlyOrder(admin, rtgCode, yardInCode!)
    await assignRtg(admin, rtgUserId, rtgCode)
    const cabin = await openAs(browser, 'RTG_OPERATOR')
    contexts.push(cabin.context)
    const cabinPage = cabin.page
    await cabinPage.goto('/cabin')
    await expect(card(cabinPage).getByRole('heading', { level: 2 })).toContainText(yardInCode!, FRESH)
    await expect(card(cabinPage).locator('[data-slot=order-container]')).toHaveText(display)
    await expect(card(cabinPage).locator('[data-slot=order-target]')).toHaveText(target!.code)
    const yardInId = Number(await card(cabinPage).getAttribute('data-order-id'))
    await runAtCabin(cabinPage, yardInCode!)

    const inYard = await okJson<{ visits: { id: number; stage: string; slot: SlotJson | null }[] }>(
      await admin.request.get(`/api/containers/${number}`),
      'tra container',
    )
    const containerVisit = inYard.visits[0]
    expect(containerVisit.stage).toBe('IN_YARD')
    expect(containerVisit.slot?.code).toBe(target!.code)

    // Vừa vào bãi: lệnh xếp gắn vào ô nguồn, vẫn bị giữ nhưng vì hải quan.
    loadRow = await reloadPlanRow(adminPage, planCode, display)
    await expect(loadRow.locator('[data-slot=item-issue]')).toHaveText(common.containers.detail.held)
    await expect(loadRow.locator('[data-slot=item-issue-detail]')).toHaveText(NOT_CLEARED)
    await expect(loadRow.locator('[data-slot=item-status]')).not.toHaveAttribute('data-status', 'RELEASED')

    // ---- 3. GATE đặt cờ hải quan "Đủ": lệnh xếp tự phát hành, cùng transaction.
    await okJson(
      await gate.context.request.post(`/api/containers/${containerVisit.id}/customs-status`, {
        headers: await writeHeaders(gate.context),
        data: { status: 'CLEARED', reason: 'Đã có tờ khai thông quan (e2e)' },
      }),
      'đổi cờ hải quan',
    )
    loadRow = await reloadPlanRow(adminPage, planCode, display)
    await expect(loadRow.locator('[data-slot=item-status]')).toHaveAttribute('data-status', 'RELEASED')
    await expect(loadRow.locator('[data-slot=item-status]')).toHaveText('Đã phát hành')
    await expect(loadRow.locator('[data-slot=item-issue]')).toHaveCount(0)
    const loadRtg = (await loadRow.locator('[data-slot=item-rtg]').textContent())?.trim() ?? ''
    // RTG của block nguồn: RTG seed hay RTG e2e do test thiết bị chạy song song gán vào block.
    expect(loadRtg, 'RTG nhận lệnh xếp').toMatch(/^(E2E-)?RTG-/)

    // ---- 4. RTG xếp lên tàu ở R1 (RTG của block nguồn; khác RTG đã gán thì gán lại).
    await expectOnlyOrder(admin, loadRtg, loadCode)
    if (loadRtg !== rtgCode) await assignRtg(admin, rtgUserId, loadRtg)
    await cabinPage.goto('/cabin')
    await expect(card(cabinPage).getByRole('heading', { level: 2 })).toHaveText(`Xếp tàu · ${loadCode}`, FRESH)
    await expect(card(cabinPage).locator('[data-slot=order-container]')).toHaveText(display)
    await expect(card(cabinPage).locator('[data-slot=order-source]')).toHaveText(target!.code)
    await expect(card(cabinPage).locator('[data-slot=order-target]')).toHaveText(common.queue.loadTarget)
    const cutoff = card(cabinPage).locator('[data-slot=order-cutoff]')
    await expect(cutoff).toHaveAttribute('data-variant', 'warning')
    await expect(cutoff).toContainText(/^Cut-off còn [45] giờ/)
    const loadId = Number(await card(cabinPage).getAttribute('data-order-id'))
    await runAtCabin(cabinPage, loadCode)
    releaseContainers()

    // D7: lượt đã rời cảng qua tàu, hết khối "Lệnh xếp tàu"; dòng thời gian vào bãi rồi lên tàu.
    await adminPage.goto(`/container/${number}`)
    await expect(heading(adminPage)).toHaveText(display)
    const latest = adminPage.locator('[data-slot="visit"]').first()
    await expect(latest.locator('[data-field="stage"]')).toHaveText(common.containers.stages.DEPARTED, FRESH)
    await expect(latest.locator('[data-field="exitVia"]')).toHaveText(common.containers.exitVia.VESSEL)
    await expect(latest.locator('[data-slot="visit-load-order"]')).toHaveCount(0)
    const timeline = await latest.locator('[data-slot="milestone-label"]').allTextContents()
    const placedAt = timeline.indexOf(fill(common.containers.detail.timeline.place, { slot: target!.code }))
    const loadedAt = timeline.indexOf(common.containers.detail.timeline.removeVESSEL)
    expect(placedAt, `mốc vào bãi trong ${timeline.join(' | ')}`).toBeGreaterThan(0)
    expect(loadedAt, 'mốc lên tàu sau mốc vào bãi').toBeGreaterThan(placedAt)
    expect(loadedAt, 'mốc lên tàu là mốc cuối').toBe(timeline.length - 1)

    // Nhật ký: mỗi mốc của chuỗi đúng một lần, đúng đối tượng.
    const milestones: { type: string; id?: number; code?: string; action: string; actorKind?: string }[] = [
      { type: 'VesselPlan', code: planCode, action: 'VESSEL_PLAN_CREATE' },
      { type: 'VesselPlan', code: planCode, action: 'VESSEL_PLAN_APPROVE' },
      { type: 'GateTransaction', id: transaction.id, action: 'GATE_TRANSACTION_CREATE' },
      { type: 'GateTransaction', id: transaction.id, action: 'GATE_TRANSACTION_APPROVE' },
      { type: 'TruckVisit', code: truckVisit!, action: 'GATE_IN_CONFIRM' },
      { type: 'WorkOrder', id: yardInId, action: 'WORK_ORDER_START' },
      { type: 'WorkOrder', id: yardInId, action: 'WORK_ORDER_COMPLETE' },
      { type: 'Container', id: containerVisit.id, action: 'CONTAINER_CUSTOMS_UPDATE' },
      // Phát hành tự động (phản ứng của lần đổi cờ): tác nhân SYSTEM.
      { type: 'WorkOrder', id: loadId, action: 'WORK_ORDER_RELEASE', actorKind: 'SYSTEM' },
      { type: 'WorkOrder', id: loadId, action: 'WORK_ORDER_START' },
      { type: 'WorkOrder', id: loadId, action: 'WORK_ORDER_COMPLETE' },
    ]
    for (const milestone of milestones) {
      const entries = await auditSince(admin, since, milestone.type, milestone.id)
      const matches = entries.filter(
        (entry) =>
          entry.action === milestone.action &&
          (milestone.id === undefined || entry.object_id === milestone.id) &&
          (milestone.code === undefined || entry.object_code === milestone.code),
      )
      const label = `${milestone.action} của ${milestone.type} ${milestone.id ?? milestone.code}`
      expect(matches, label).toHaveLength(1)
      if (milestone.actorKind) expect(matches[0].actor_kind, label).toBe(milestone.actorKind)
    }

    // Màn nhật ký lọc theo lệnh xếp: phát hành, bắt đầu, hoàn thành.
    await adminPage.goto(`/nhat-ky?loai-doi-tuong=WorkOrder&doi-tuong=${loadId}`)
    const auditTable = adminPage.getByRole('region', { name: common.audit.tableLabel })
    for (const action of ['WORK_ORDER_RELEASE', 'WORK_ORDER_START', 'WORK_ORDER_COMPLETE']) {
      await expect(auditTable.locator('tbody tr').filter({ hasText: actionLabel(action) })).toHaveCount(1)
    }
  } finally {
    // Dọn lỗi (bỏ gán, đóng context) vẫn nhả cả hai khóa (gọi nhả nhiều lần không sao).
    try {
      if (admin && rtgUserId > 0) await clearAssignments(admin, rtgUserId)
    } finally {
      try {
        for (const context of contexts) await context.close()
      } finally {
        releaseContainers?.()
        releaseShift()
      }
    }
  }
})
