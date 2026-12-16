import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { fillReason, reasonChoice, reasonText } from './reason.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 5.10 phần B: D6 · Lượt xe của Điều độ/Quản trị và Quản lý (danh sách /luot-xe-cong,
// chi tiết /luot-xe-cong/<mã LX>), "Xem lượt xe" ở thẻ làn của cột "Cần xử lý" (D1).
//
// - Mọi API của D6 và ảnh đều giả (page.route): mở chi tiết thật sẽ ghi nhật ký "xem đầy đủ" và tải ảnh
//   thật cũng ghi nhật ký, nên file này không gọi tới máy chủ cho các API đó.
// - Quản lý: máy chủ trả biển số đã che; màn hiện đúng bản che kèm chú thích, không có nút ảnh, không
//   gọi API ảnh, trong DOM không có biển số đầy đủ (UX-DR39).
// - "Đóng lượt xe" (retro Epic 5 A5): nút theo quyền và trạng thái, lý do bắt buộc, 422, 409, gửi lại.
// - Vai trò khác (GATE, Khách hàng) mở D6 thì thấy X1, không gọi API lượt xe.
//
// Chữ giao diện đọc từ file dịch; câu của máy chủ ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { mainNav: string; screens: LabelMap }
  x1: { forbidden: { heading: string } }
  loadError: { retry: string }
  errors: { network: string }
  reasonField: { label: string; missing: string }
  gateIn: { attemptKinds: LabelMap }
  gatePhotos: { alt: string }
  gateOut: { dwell: LabelMap }
  yardOverview: { attention: { heading: string; viewVisit: string; openContainer: string } }
  truckVisitMonitor: {
    tableLabel: string
    error: string
    empty: string
    emptyFiltered: string
    showAll: string
    partial: string
    showMore: string
    pause: string
    resume: string
    waiting: string
    filter: LabelMap
    statuses: LabelMap
    detail: LabelMap
    close: LabelMap
    photos: { listLabel: string; view: string; hide: string; loadError: string; sources: LabelMap }
    attempts: { heading: string; tableLabel: string; empty: string; statuses: LabelMap }
  }
}
const tvm = common.truckVisitMonitor
const screens = common.shell.screens

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }

type RoleKey = 'DISPATCHER_ADMIN' | 'MANAGER' | 'GATE' | 'CUSTOMER'
const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich' },
  // Đăng nhập ở cỡ máy tính: GATE từ 1024px vào G6 (story 3.5 phần B).
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
}

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await page.goto(loginPath(role))
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(SESSIONS[role].username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
  if (role === 'GATE') await selectGateLane(context)
  const state = (await context.storageState()).cookies
  cookies.set(role, state)
  await context.close()
  return state
}

async function openAs(browser: Browser, role: RoleKey) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport: DESKTOP, storageState: { cookies: saved, origins: [] } })
  return { context, page: await context.newPage() }
}

// ---------------------------------------------------------------------------------------
// API giả
// ---------------------------------------------------------------------------------------

const GATED_IN_AT = '2026-12-05T02:38:00Z' // 09:38 05/12 giờ Việt Nam
const GATED_OUT_AT = '2026-12-05T03:52:00Z' // 10:52 05/12 giờ Việt Nam
/** Giờ máy chủ giả 10:52 (vài giây sau phút tròn): xe vào 09:38 đang trong cảng "1 giờ 14 phút". */
const SERVER_NOW = '2026-12-05T03:52:01Z'
const FULL_PLATE = '51C-123.45'
const MASKED_PLATE = '51C-***.45'

const LANE_IN = { code: 'IN-3', label: 'Làn IN 3' }
const LANE_OUT = { code: 'OUT-1', label: 'Làn OUT 1' }

function itemJson(code: string, extra: Record<string, unknown> = {}) {
  return {
    code,
    status: 'APPROVED',
    kind: 'EMPTY_DROP',
    container_number: 'TCXU0759543',
    container_number_display: 'TCXU 075954 3',
    company_name: 'Doanh nghiệp giả lập',
    lane_in: null,
    lane_out: null,
    gated_in_at: null,
    gated_out_at: null,
    waiting: false,
    ...extra,
  }
}

/** Ba dòng của I/O Matrix "DA mở danh sách", mới nhất trước; dòng giữa đang chờ ở làn. */
const ITEMS = [
  itemJson('LX-000459', { container_number: 'MSCU1234565', container_number_display: 'MSCU 123456 5' }),
  itemJson('LX-000458', {
    status: 'GATED_IN',
    kind: 'IMPORT_PICKUP',
    container_number: 'MAEU1234564',
    container_number_display: 'MAEU 123456 4',
    lane_in: LANE_IN,
    gated_in_at: GATED_IN_AT,
    waiting: true,
  }),
  itemJson('LX-000457', {
    status: 'GATED_OUT',
    lane_in: LANE_IN,
    lane_out: LANE_OUT,
    gated_in_at: GATED_IN_AT,
    gated_out_at: GATED_OUT_AT,
  }),
]

function transactionJson() {
  return {
    id: 990601,
    code: 'GD-000457',
    kind: 'EMPTY_DROP',
    status: 'APPROVED',
    company: { id: 1, name: 'Doanh nghiệp giả lập' },
    container_number: 'TCXU0759543',
    container_number_display: 'TCXU 075954 3',
    cargo_kind: 'GP',
    vessel_visit: null,
    booking_no: null,
    declaration_no: null,
    document_no: 'LTR-0457',
    vgm_kg: null,
    imdg_class: null,
    set_temperature_c: null,
    seal_no: null,
    line: null,
    expected_date: '2026-12-05',
    truck_visit_code: 'LX-000457',
    reject_reason: null,
    container_condition: { customs_status: 'CLEARED', held: false, held_reasons: [] },
    decided_at: '2026-12-05T02:00:00Z',
    decided_by: null,
    created_at: '2026-12-05T01:50:00Z',
    visit: { status: 'GATED_IN', gated_in_at: GATED_IN_AT, gated_out_at: null, slot: { block_code: 'F5', bay: 31 } },
  }
}

/** Thân `TruckVisitMonitorOut` giả của Điều độ/Quản trị: đủ biển số, tài xế, hai ảnh, hai lần thử. */
function detailJson(extra: Record<string, unknown> = {}) {
  return {
    code: 'LX-000457',
    status: 'GATED_IN',
    created_at: '2026-12-05T02:00:00Z',
    gated_in_at: GATED_IN_AT,
    gated_out_at: null,
    lane_in: LANE_IN,
    lane_out: null,
    slot: { block_code: 'F5', bay: 31 },
    transaction: transactionJson(),
    plate_no: FULL_PLATE,
    plate_masked: false,
    driver_name: 'Nguyễn Thanh Trúc',
    personal_data_hidden: false,
    photos: [
      { id: 11, source: 'CAMERA', captured_at: '2026-12-05T03:37:00Z' },
      { id: 12, source: 'LIBRARY', captured_at: '2026-12-05T03:40:00Z' },
    ],
    lane_attempts: [
      {
        id: 702,
        kind: 'NO_FEASIBLE_SLOT',
        status: 'RESOLVED',
        lane: 'IN-3',
        lane_label: 'Làn IN 3',
        lane_direction: 'IN',
        created_at: '2026-12-05T02:30:00Z',
        closed_at: GATED_IN_AT,
      },
      {
        id: 701,
        kind: 'SEAL_MISMATCH',
        status: 'DISMISSED',
        lane: 'IN-3',
        lane_label: 'Làn IN 3',
        lane_direction: 'IN',
        created_at: '2026-12-05T02:20:00Z',
        closed_at: '2026-12-05T02:25:00Z',
      },
    ],
    ...extra,
  }
}

/** Bản Quản lý: máy chủ che biển số, ẩn tài xế và ảnh. */
const MANAGER_DETAIL = detailJson({
  plate_no: MASKED_PLATE,
  plate_masked: true,
  driver_name: null,
  photos: null,
  personal_data_hidden: true,
})

const LIST_PATH = '/api/truck-visits/monitor'
const PHOTO_PATH = /^\/api\/gate\/photos\/\d+\/file$/
/** PNG 1×1 trong suốt. */
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64')

async function mockList(page: Page, respond: (url: URL) => { status?: number; json: unknown }) {
  const requests: URL[] = []
  await page.route(
    (url) => url.pathname === LIST_PATH,
    (route) => {
      const url = new URL(route.request().url())
      requests.push(url)
      const answer = respond(url)
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  return requests
}

async function mockDetail(page: Page, code: string, respond: () => { status?: number; json: unknown }) {
  const requests: Request[] = []
  await page.route(
    (url) => url.pathname === `/api/truck-visits/${code}/monitor`,
    (route) => {
      requests.push(route.request())
      const answer = respond()
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  return requests
}

/** Ảnh giả (`answer.status` 404: ảnh đã dọn); trả danh sách đường dẫn đã gọi. */
async function mockPhotos(page: Page, answer: { status: number } = { status: 200 }) {
  const calls: string[] = []
  await page.route(
    (url) => PHOTO_PATH.test(url.pathname),
    (route) => {
      calls.push(new URL(route.request().url()).pathname)
      if (answer.status !== 200) return route.fulfill({ status: answer.status, json: NOT_FOUND })
      return route.fulfill({ status: 200, contentType: 'image/png', body: PNG })
    },
  )
  return calls
}

/** GET /api/meta thật (đọc một lần lúc đặt route), chỉ thay `server_now` (cách của luot-xe.spec.ts). */
async function mockServerNow(page: Page, serverNow: string) {
  const response = await page.request.get('/api/meta')
  expect(response.status(), 'GET /api/meta').toBe(200)
  const json: Record<string, unknown> = { ...((await response.json()) as Record<string, unknown>), server_now: serverNow }
  await page.route('**/api/meta', (route) => route.fulfill({ json }))
}

const NOT_FOUND = { code: 'NOT_FOUND', message: 'Không tìm thấy.', fields: {} }
const SERVER_ERROR = { code: 'SERVER_ERROR', message: 'Máy chủ gặp lỗi. Thử lại sau.', fields: {} }

// ---------------------------------------------------------------------------------------
// Tiện ích trang
// ---------------------------------------------------------------------------------------

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const table = (page: Page) => page.getByRole('region', { name: tvm.tableLabel })
const rowOf = (page: Page, code: string) => table(page).locator('tbody tr').filter({ has: page.getByRole('link', { name: code, exact: true }) })
const filterGroup = (page: Page) => page.getByRole('group', { name: tvm.filter.label })

// ---------------------------------------------------------------------------------------
// Danh sách
// ---------------------------------------------------------------------------------------

test('Điều độ: mục "Lượt xe" sau "Hàng đợi"; bảng 3 dòng, chip "Đang chờ ở làn" ở dòng đang chờ, thời gian trong cảng theo giờ máy chủ; lọc "Đã ra cổng" vào URL và gọi status=GATED_OUT', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockServerNow(page, SERVER_NOW)
  const requests = await mockList(page, (url) => {
    const status = url.searchParams.get('status')
    const items = status ? ITEMS.filter((item) => item.status === status) : ITEMS
    return { json: { items, count: items.length } }
  })
  await page.goto('/bai')
  const links = mainNav(page).getByRole('link')
  // "Kế hoạch tàu" (D3, story 6.2 phần B) ngay sau "Tổng quan bãi", rồi "Hàng đợi", "Lượt xe".
  await expect(links.nth(1)).toHaveText(screens['ke-hoach-tau'])
  await expect(links.nth(2)).toHaveText(screens['hang-doi'])
  await expect(links.nth(3)).toHaveText(screens['luot-xe-cong'])
  await links.nth(3).click()

  await expect(page).toHaveURL(/\/luot-xe-cong$/)
  await expect(heading(page)).toHaveText(screens['luot-xe-cong'])
  await expect(table(page).locator('tbody tr')).toHaveCount(3)
  expect(requests[0].searchParams.get('status')).toBeNull()
  expect(requests[0].searchParams.get('limit')).toBe('50')

  const waiting = rowOf(page, 'LX-000458')
  await expect(waiting.locator('[data-slot=monitor-waiting]')).toHaveText(tvm.waiting)
  await expect(waiting.locator('[data-slot=monitor-status]')).toContainText(tvm.statuses.GATED_IN)
  await expect(waiting.locator('[data-slot=monitor-dwell]')).toHaveText(fill(common.gateOut.dwell.hours, { h: 1, m: 14 }))
  await expect(waiting.locator('[data-slot=monitor-lanes]')).toHaveText('Làn IN 3 / —')
  await expect(table(page).locator('[data-slot=monitor-waiting]')).toHaveCount(1)

  const out = rowOf(page, 'LX-000457')
  await expect(out.locator('[data-slot=monitor-dwell]')).toHaveText(fill(common.gateOut.dwell.hours, { h: 1, m: 14 }))
  await expect(out.locator('[data-slot=monitor-lanes]')).toHaveText('Làn IN 3 / Làn OUT 1')
  await expect(out.locator('[data-slot=monitor-status]')).toContainText(tvm.statuses.GATED_OUT)

  const approved = rowOf(page, 'LX-000459')
  await expect(approved.locator('[data-slot=monitor-dwell]')).toHaveText('—')
  await expect(approved.locator('[data-slot=monitor-lanes]')).toHaveText('— / —')

  // Lọc "Đã ra cổng": URL `?trang-thai=da-ra-cong`, gọi `status=GATED_OUT`.
  await filterGroup(page).getByRole('button', { name: tvm.filter['da-ra-cong'], exact: true }).click()
  await expect(page).toHaveURL(/\/luot-xe-cong\?trang-thai=da-ra-cong$/)
  await expect(filterGroup(page).getByRole('button', { name: tvm.filter['da-ra-cong'], exact: true })).toHaveAttribute('aria-pressed', 'true')
  await expect(table(page).locator('tbody tr')).toHaveCount(1)
  expect(requests.some((url) => url.searchParams.get('status') === 'GATED_OUT')).toBe(true)

  // Mã lượt mở chi tiết.
  await mockDetail(page, 'LX-000457', () => ({ json: detailJson() }))
  await mockPhotos(page)
  await rowOf(page, 'LX-000457').getByRole('link', { name: 'LX-000457', exact: true }).click()
  await expect(page).toHaveURL(/\/luot-xe-cong\/LX-000457\?trang-thai=da-ra-cong$/)
  await expect(heading(page)).toHaveText('LX-000457')
  // Link về danh sách giữ bộ lọc.
  await page.getByRole('main').getByRole('link', { name: screens['luot-xe-cong'], exact: true }).click()
  await expect(page).toHaveURL(/\/luot-xe-cong\?trang-thai=da-ra-cong$/)
  await expect(filterGroup(page).getByRole('button', { name: tvm.filter['da-ra-cong'], exact: true })).toHaveAttribute('aria-pressed', 'true')
  await context.close()
})

test('lọc trong URL: giá trị lạ coi như "Tất cả" (không gửi status); "Tạm dừng cập nhật" thì không poll qua một nhịp, "Tiếp tục" tải lại ngay', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const requests = await mockList(page, () => ({ json: { items: ITEMS, count: ITEMS.length } }))
  await page.goto('/luot-xe-cong?trang-thai=GATED_OUT')
  await expect(table(page).locator('tbody tr')).toHaveCount(3)
  expect(requests[0].searchParams.get('status')).toBeNull()
  await expect(filterGroup(page).getByRole('button', { name: tvm.filter.all, exact: true })).toHaveAttribute('aria-pressed', 'true')

  await page.getByRole('button', { name: tvm.pause, exact: true }).click()
  await expect(page.getByRole('button', { name: tvm.resume, exact: true })).toHaveAttribute('aria-pressed', 'true')
  // Chờ việc đang dở xong rồi mới đếm: qua 30 giây (mười nhịp poll) không có request nào.
  await page.evaluate('0')
  await page.waitForTimeout(500)
  const before = requests.length
  await page.clock.runFor(30_000)
  await page.evaluate('0')
  await page.waitForTimeout(500)
  expect(requests.length).toBe(before)

  await page.getByRole('button', { name: tvm.resume, exact: true }).click()
  await expect(page.getByRole('button', { name: tvm.pause, exact: true })).toHaveAttribute('aria-pressed', 'false')
  await expect.poll(() => requests.length).toBeGreaterThan(before)
  await context.close()
})

test('danh sách trống: "Chưa có lượt xe nào."', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockList(page, () => ({ json: { items: [], count: 0 } }))
  await page.goto('/luot-xe-cong')
  await expect(page.getByText(tvm.empty, { exact: true })).toBeVisible()
  await expect(table(page)).toHaveCount(0)
  await expect(page.getByRole('button', { name: tvm.showAll, exact: true })).toHaveCount(0)

  // Lọc mà không có dòng nào: câu riêng kèm nút về "Tất cả".
  await filterGroup(page).getByRole('button', { name: tvm.filter['cho-xe'], exact: true }).click()
  await expect(page.getByText(tvm.emptyFiltered, { exact: true })).toBeVisible()
  await expect(page.getByText(tvm.empty, { exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: tvm.showAll, exact: true }).click()
  await expect(page).toHaveURL(/\/luot-xe-cong$/)
  await expect(page.getByText(tvm.empty, { exact: true })).toBeVisible()
  await context.close()
})

test('danh sách: lỗi tải thì câu lỗi kèm "Thử lại"; tổng lớn hơn số dòng thì "Đang hiện n/tổng", "Xem thêm" nạp thêm 50', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = { failing: true }
  const requests = await mockList(page, (url) => {
    if (server.failing) return { status: 500, json: SERVER_ERROR }
    const limit = Number(url.searchParams.get('limit'))
    const shown = limit === 50 ? 3 : 4
    return { json: { items: Array.from({ length: shown }, (_, index) => itemJson(`LX-00200${index}`)), count: 120 } }
  })
  await page.goto('/luot-xe-cong')
  const alert = page.getByRole('alert').filter({ hasText: tvm.error })
  await expect(alert).toBeVisible()

  server.failing = false
  await alert.getByRole('button', { name: common.loadError.retry, exact: true }).click()
  await expect(table(page).locator('tbody tr')).toHaveCount(3)
  await expect(page.locator('[data-slot=monitor-partial]')).toHaveText(fill(tvm.partial, { shown: 3, count: 120 }))
  await page.getByRole('button', { name: tvm.showMore, exact: true }).click()
  await expect(table(page).locator('tbody tr')).toHaveCount(4)
  expect(requests.some((url) => url.searchParams.get('limit') === '100')).toBe(true)

  // Đổi lọc sau "Xem thêm": về một trang 50 dòng của trạng thái mới.
  await filterGroup(page).getByRole('button', { name: tvm.filter['da-ra-cong'], exact: true }).click()
  await expect.poll(() => requests.at(-1)?.searchParams.get('status')).toBe('GATED_OUT')
  expect(requests.at(-1)?.searchParams.get('limit')).toBe('50')
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Chi tiết
// ---------------------------------------------------------------------------------------

test('Điều độ mở chi tiết: biển số, tài xế, 2 ảnh có "Xem ảnh", chưa gọi API ảnh; bấm "Xem ảnh" mới tải đúng ảnh; lần mở đầu không mang X-MIS-Poll', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockServerNow(page, SERVER_NOW)
  const detail = await mockDetail(page, 'LX-000457', () => ({ json: detailJson() }))
  const photos = await mockPhotos(page)
  await page.goto('/luot-xe-cong/LX-000457')

  await expect(page.locator('[data-slot=monitor-code]')).toHaveText('LX-000457')
  await expect(heading(page)).toHaveText('LX-000457')
  await expect(page.locator('[data-slot=monitor-status]')).toContainText(tvm.statuses.GATED_IN)
  // Không có lần thử nào đang mở: không có chip "Đang chờ ở làn".
  await expect(page.locator('[data-slot=monitor-waiting]')).toHaveCount(0)
  await expect(page.locator('[data-slot=transaction-code]')).toHaveText('GD-000457')
  await expect(page.getByRole('link', { name: 'TCXU 075954 3', exact: true })).toHaveAttribute('href', '/container/TCXU0759543')
  await expect(page.locator('[data-slot=plate]')).toHaveText(FULL_PLATE)
  await expect(page.locator('[data-slot=plate-masked]')).toHaveCount(0)
  await expect(page.locator('[data-slot=driver]')).toHaveText('Nguyễn Thanh Trúc')
  await expect(page.locator('[data-slot=lane-in]')).toHaveText('Làn IN 3')
  await expect(page.locator('[data-slot=lane-out]')).toHaveText('—')
  await expect(page.locator('[data-slot=dwell]')).toHaveText(fill(common.gateOut.dwell.hours, { h: 1, m: 14 }))
  await expect(page.locator('[data-slot=block-bay]')).toHaveText('F5 – bay 31')

  const list = page.getByRole('list', { name: tvm.photos.listLabel })
  await expect(list.locator('[data-slot=photo]')).toHaveCount(2)
  const first = fill(common.gatePhotos.alt, { n: 1, code: 'LX-000457', time: '10:37' })
  await expect(list.locator('[data-slot=photo]').first()).toContainText(first)
  await expect(list.locator('[data-slot=photo]').first()).toContainText(tvm.photos.sources.CAMERA)
  await expect(list.getByRole('button', { name: tvm.photos.view, exact: true })).toHaveCount(2)
  await expect(page.locator('img[src^="/api/gate/photos/"]')).toHaveCount(0)
  expect(photos).toEqual([])

  // Lần thử ở làn, mới nhất trước.
  const attempts = page.locator('[data-slot=attempt]')
  await expect(attempts).toHaveCount(2)
  await expect(attempts.first()).toContainText(common.gateIn.attemptKinds.NO_FEASIBLE_SLOT)
  await expect(attempts.first()).toContainText(tvm.attempts.statuses.RESOLVED_IN)
  await expect(attempts.nth(1)).toContainText(tvm.attempts.statuses.DISMISSED)

  await list.getByRole('button', { name: tvm.photos.view, exact: true }).first().click()
  await expect(page.getByRole('img', { name: first, exact: true })).toBeVisible()
  expect(photos).toEqual(['/api/gate/photos/11/file'])

  // "Ẩn ảnh" rồi mở lại: ảnh đã tải chỉ bị ẩn, không tải lại (mỗi lần tải là một nhật ký).
  await list.getByRole('button', { name: tvm.photos.hide, exact: true }).click()
  await expect(page.getByRole('img', { name: first, exact: true })).toBeHidden()
  await list.getByRole('button', { name: tvm.photos.view, exact: true }).first().click()
  await expect(page.getByRole('img', { name: first, exact: true })).toBeVisible()
  await page.waitForTimeout(300)
  expect(photos).toEqual(['/api/gate/photos/11/file'])

  // Lần mở đầu là request thường (máy chủ ghi nhật ký một lần); lần poll sau mang X-MIS-Poll: 1.
  expect(await detail[0].headerValue('x-mis-poll')).toBeNull()
  await expect.poll(() => detail.length, { timeout: 8_000 }).toBeGreaterThan(1)
  expect(await detail[1].headerValue('x-mis-poll')).toBe('1')
  await context.close()
})

test('Quản lý mở chi tiết: biển số che kèm "Đã che theo quyền của bạn"; tài xế và ảnh "Ẩn với vai trò của bạn"; không nút ảnh, không gọi API ảnh, DOM không có biển số đầy đủ', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await mockDetail(page, 'LX-000457', () => ({ json: MANAGER_DETAIL }))
  const photos = await mockPhotos(page)
  await page.goto('/luot-xe-cong/LX-000457')

  await expect(page.locator('[data-slot=plate]')).toHaveText(MASKED_PLATE)
  await expect(page.locator('[data-slot=plate-masked]')).toHaveText(tvm.detail.plateMasked)
  await expect(page.locator('[data-slot=driver]')).toHaveText(tvm.detail.hidden)
  await expect(page.locator('[data-slot=photos]')).toHaveText(tvm.detail.hidden)
  await expect(page.getByRole('button', { name: tvm.photos.view, exact: true })).toHaveCount(0)
  expect(photos).toEqual([])
  expect(await page.content()).not.toContain(FULL_PLATE)
  expect(await page.content()).not.toContain('123.45')
  await context.close()
})

test('chi tiết 404: "Không tìm thấy lượt xe này." kèm link về danh sách', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockDetail(page, 'LX-999999', () => ({ status: 404, json: NOT_FOUND }))
  await mockList(page, () => ({ json: { items: [], count: 0 } }))
  await page.goto('/luot-xe-cong/LX-999999')
  await expect(page.getByText(tvm.detail.notFound, { exact: true })).toBeVisible()
  await expect(page.locator('[data-slot=plate]')).toHaveCount(0)
  await page.getByRole('link', { name: tvm.detail.backToList, exact: true }).click()
  await expect(page).toHaveURL(/\/luot-xe-cong$/)
  await expect(heading(page)).toHaveText(screens['luot-xe-cong'])
  await context.close()
})

test('chi tiết lỗi 5xx: câu "Không tải được lượt xe." kèm "Thử lại" (không phải câu không tìm thấy); thử lại được thì hiện lượt', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = { failing: true }
  await mockDetail(page, 'LX-000457', () => (server.failing ? { status: 500, json: SERVER_ERROR } : { json: detailJson() }))
  await mockPhotos(page)
  await page.goto('/luot-xe-cong/LX-000457')
  const alert = page.getByRole('alert').filter({ hasText: tvm.detail.loadError })
  await expect(alert).toBeVisible()
  await expect(page.getByText(tvm.detail.notFound, { exact: true })).toHaveCount(0)

  server.failing = false
  await alert.getByRole('button', { name: common.loadError.retry, exact: true }).click()
  await expect(page.locator('[data-slot=monitor-code]')).toHaveText('LX-000457')
  await expect(alert).toHaveCount(0)
  await context.close()
})

test('chi tiết: lượt chưa có lần thử ở làn thì "Chưa có lần thử nào."; ảnh đã dọn (404) thì câu lỗi ảnh kèm "Thử lại"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockDetail(page, 'LX-000457', () => ({ json: detailJson({ lane_attempts: [] }) }))
  const photos = await mockPhotos(page, { status: 404 })
  await page.goto('/luot-xe-cong/LX-000457')

  await expect(page.locator('[data-slot=attempts-empty]')).toHaveText(tvm.attempts.empty)
  await expect(page.locator('[data-slot=attempt]')).toHaveCount(0)

  const list = page.getByRole('list', { name: tvm.photos.listLabel })
  await list.getByRole('button', { name: tvm.photos.view, exact: true }).first().click()
  const error = list.locator('[data-slot=photo-error]')
  await expect(error).toContainText(tvm.photos.loadError)
  await expect(error.getByRole('button', { name: common.loadError.retry, exact: true })).toBeVisible()
  await expect(list.getByRole('img')).toHaveCount(0)
  expect(photos).toEqual(['/api/gate/photos/11/file'])
  await context.close()
})

// ---------------------------------------------------------------------------------------
// "Đóng lượt xe" (retro Epic 5 A5), POST .../close giả: không lượt thật nào bị đóng
// ---------------------------------------------------------------------------------------

const CLOSE_REASON = 'Xe đã rời khỏi cảng từ chiều qua, không quay lại.'
const CLOSED_AT = '2026-12-05T03:52:00Z' // 10:52 05/12 giờ Việt Nam
const closedDetail = () => detailJson({ status: 'CLOSED', closed_at: CLOSED_AT, close_reason: CLOSE_REASON })

const openButton = (page: Page) => page.locator('[data-slot=close-visit-open]')
const closeForm = (page: Page) => page.locator('[data-slot=close-visit-form]')
const reasonSelect = (page: Page) => reasonChoice(closeForm(page))
const reasonInput = (page: Page) => reasonText(closeForm(page))
const submitButton = (page: Page) => closeForm(page).getByRole('button', { name: tvm.close.submit, exact: true })

type CloseAnswer = { status?: number; json: unknown } | 'abort'

/** POST đóng lượt giả; `respond` nhận số thứ tự của lần gửi (từ 1). */
async function mockClose(page: Page, respond: (n: number) => CloseAnswer) {
  const requests: Request[] = []
  await page.route(
    (url) => url.pathname === '/api/truck-visits/LX-000457/close',
    (route) => {
      requests.push(route.request())
      const answer = respond(requests.length)
      if (answer === 'abort') return route.abort('connectionfailed')
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  return requests
}

const keyOf = (request: Request) => request.headerValue('idempotency-key')

/** Mở chi tiết LX-000457 bằng Điều độ rồi mở khối "Đóng lượt xe". */
async function openCloseForm(browser: Browser, detail: () => unknown, respond: (n: number) => CloseAnswer) {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const reads = await mockDetail(page, 'LX-000457', () => ({ json: detail() }))
  const posts = await mockClose(page, respond)
  await page.goto('/luot-xe-cong/LX-000457')
  await openButton(page).click()
  await expect(closeForm(page)).toBeVisible()
  return { context, page, reads, posts }
}

test('"Đóng lượt xe": Điều độ thấy nút khi lượt chưa kết thúc, không thấy khi đã ra cổng hay đã đóng; Quản lý không thấy', async ({
  browser,
}) => {
  for (const [role, status, count] of [
    ['DISPATCHER_ADMIN', 'APPROVED', 1],
    ['DISPATCHER_ADMIN', 'GATE_IN_PENDING', 1],
    ['DISPATCHER_ADMIN', 'GATED_IN', 1],
    ['DISPATCHER_ADMIN', 'GATED_OUT', 0],
    ['DISPATCHER_ADMIN', 'CLOSED', 0],
    ['MANAGER', 'GATED_IN', 0],
  ] as const) {
    const { context, page } = await openAs(browser, role)
    const base = role === 'MANAGER' ? MANAGER_DETAIL : detailJson()
    await mockDetail(page, 'LX-000457', () => ({ json: { ...base, status } }))
    await page.goto('/luot-xe-cong/LX-000457')
    // Chờ chi tiết hiện xong rồi mới đếm nút.
    await expect(page.locator('[data-slot=monitor-status]')).toHaveAttribute('data-status', status)
    await expect(openButton(page), `${role} ${status}`).toHaveCount(count)
    await context.close()
  }
})

test('"Đóng lượt xe": lý do trống hoặc chỉ khoảng trắng thì không gửi; "Giữ lượt" đóng khối, bỏ lý do đã gõ, trả focus về nút mở', async ({
  browser,
}) => {
  const { context, page, posts } = await openCloseForm(browser, () => detailJson(), () => ({ json: closedDetail() }))
  await expect(closeForm(page)).toContainText(fill(tvm.close.question, { code: 'LX-000457' }))
  await expect(reasonSelect(page)).toBeFocused()
  for (const value of ['', '   ']) {
    await fillReason(closeForm(page), value)
    await expect(submitButton(page)).toHaveAttribute('aria-disabled', 'true')
    await expect(submitButton(page)).toHaveAccessibleDescription(common.reasonField.missing)
    await reasonInput(page).press('Enter')
    // `force`: nút `aria-disabled` vẫn nhận bấm của người dùng, Playwright thì chờ nút bật.
    await submitButton(page).click({ force: true })
  }
  await page.waitForTimeout(300)
  expect(posts).toHaveLength(0)
  await expect(closeForm(page)).toBeVisible()

  await fillReason(closeForm(page), CLOSE_REASON)
  await expect(submitButton(page)).not.toHaveAttribute('aria-disabled', 'true')
  await closeForm(page).getByRole('button', { name: tvm.close.keep, exact: true }).click()
  await expect(closeForm(page)).toHaveCount(0)
  await expect(openButton(page)).toBeFocused()
  await openButton(page).click()
  await expect(reasonSelect(page)).toHaveValue('')
  expect(posts).toHaveLength(0)
  await context.close()
})

test('"Đóng lượt xe" thành công: gửi một lần lý do đã bỏ khoảng trắng thừa kèm Idempotency-Key; chip "Đã đóng", khối "Đóng lượt" có giờ và lý do, hết nút', async ({
  browser,
}) => {
  let closed = false
  const { context, page, posts } = await openCloseForm(
    browser,
    () => (closed ? closedDetail() : detailJson()),
    () => {
      closed = true
      return { json: closedDetail() }
    },
  )
  const block = page.getByRole('region', { name: tvm.close.heading, exact: true })
  await expect(block).toHaveCount(0)
  await fillReason(closeForm(page), `  ${CLOSE_REASON} `)
  await submitButton(page).click()

  await expect(page.locator('[data-slot=monitor-status]')).toHaveAttribute('data-status', 'CLOSED')
  await expect(page.locator('[data-slot=monitor-status]')).toContainText(tvm.statuses.CLOSED)
  await expect(block.locator('[data-slot=closed-at]')).toHaveText('10:52 05/12/2026')
  await expect(block.locator('[data-slot=close-reason]')).toHaveText(CLOSE_REASON)
  await expect(closeForm(page)).toHaveCount(0)
  await expect(openButton(page)).toHaveCount(0)

  expect(posts).toHaveLength(1)
  expect(posts[0].method()).toBe('POST')
  expect(posts[0].postDataJSON()).toEqual({ reason: CLOSE_REASON })
  expect(await keyOf(posts[0])).toMatch(/^[0-9a-f-]{36}$/)
  await context.close()
})

test('"Đóng lượt xe" 422: câu lỗi hiện ngay dưới ô lý do, giữ chữ đã gõ; sửa lý do thì hết lỗi', async ({ browser }) => {
  // Không dùng câu "Tối đa 500 ký tự.": gợi ý của ô vốn đã có câu đó.
  const message = 'Có ký tự không hợp lệ.'
  const { context, page, posts } = await openCloseForm(browser, () => detailJson(), () => ({
    status: 422,
    json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { reason: [message] } },
  }))
  await fillReason(closeForm(page), CLOSE_REASON)
  await submitButton(page).click()

  await expect(reasonInput(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(reasonInput(page)).toHaveAccessibleDescription(new RegExp(message))
  await expect(reasonInput(page)).toHaveValue(CLOSE_REASON)
  // Lỗi thuộc ô thì không lặp lại ở khối lỗi chung.
  await expect(page.locator('[data-slot=close-visit-error]')).toHaveCount(0)

  await fillReason(closeForm(page), 'Xe hỏng')
  await expect(reasonInput(page)).not.toHaveAttribute('aria-invalid', 'true')
  await expect(closeForm(page)).not.toContainText(message)
  expect(posts).toHaveLength(1)
  await context.close()
})

test('"Đóng lượt xe" 409: hiện câu của máy chủ, không có "Thử lại", đọc lại chi tiết ngay; lượt vừa ra cổng thì nút biến mất', async ({
  browser,
}) => {
  const working =
    'Lệnh L-000123 của lượt xe LX-000457 đang làm (RTG có thể đang nâng container). Chờ lệnh xong rồi mới đóng lượt.'
  let gatedOut = false
  const { context, page, reads, posts } = await openCloseForm(
    browser,
    () => (gatedOut ? detailJson({ status: 'GATED_OUT', gated_out_at: GATED_OUT_AT, lane_out: LANE_OUT }) : detailJson()),
    (n) => {
      if (n === 2) gatedOut = true
      const message = n === 1 ? working : 'Lượt xe LX-000457 đã ra cổng, không đóng được nữa.'
      return { status: 409, json: { code: 'INVALID_TRANSITION', message, fields: {} } }
    },
  )
  await fillReason(closeForm(page), CLOSE_REASON)
  // Bấm ngay sau một lần poll (nhịp 3 giây): lần đọc tới trong 1,5 giây là do 409, không phải do poll.
  const before = reads.length
  await expect.poll(() => reads.length, { timeout: 8_000, intervals: [50] }).toBeGreaterThan(before)
  const atSubmit = reads.length
  await submitButton(page).click()
  await expect.poll(() => reads.length, { timeout: 1_500, intervals: [50] }).toBeGreaterThan(atSubmit)

  const error = page.locator('[data-slot=close-visit-error]')
  await expect(error).toHaveText(working)
  await expect(error.getByRole('button')).toHaveCount(0)
  await expect(reasonInput(page)).toHaveValue(CLOSE_REASON)

  await submitButton(page).click()
  await expect(page.locator('[data-slot=monitor-status]')).toHaveAttribute('data-status', 'GATED_OUT')
  await expect(closeForm(page)).toHaveCount(0)
  await expect(openButton(page)).toHaveCount(0)
  // Máy chủ đã trả lời thì lần bấm sau là yêu cầu mới: khác key.
  expect(posts).toHaveLength(2)
  expect(await keyOf(posts[1])).not.toBe(await keyOf(posts[0]))
  await context.close()
})

test('"Đóng lượt xe" mất mạng rồi 5xx: "Thử lại" gửi lại đúng lý do và đúng Idempotency-Key, lần ba thành công', async ({ browser }) => {
  let closed = false
  const { context, page, posts } = await openCloseForm(
    browser,
    () => (closed ? closedDetail() : detailJson()),
    (n) => {
      if (n === 1) return 'abort'
      if (n === 2) return { status: 500, json: SERVER_ERROR }
      closed = true
      return { json: closedDetail() }
    },
  )
  await fillReason(closeForm(page), CLOSE_REASON)
  await submitButton(page).click()
  const error = page.locator('[data-slot=close-visit-error]')
  const retry = error.getByRole('button', { name: tvm.close.retry, exact: true })
  await expect(error).toContainText(common.errors.network)
  await retry.click()
  await expect(error).toContainText(SERVER_ERROR.message)
  await retry.click()
  await expect(page.locator('[data-slot=monitor-status]')).toHaveAttribute('data-status', 'CLOSED')

  expect(posts).toHaveLength(3)
  const key = await keyOf(posts[0])
  expect(key).toBeTruthy()
  for (const post of posts) {
    expect(await keyOf(post)).toBe(key)
    expect(post.postDataJSON()).toEqual({ reason: CLOSE_REASON })
  }
  await context.close()
})

// ---------------------------------------------------------------------------------------
// D1 và vai trò khác
// ---------------------------------------------------------------------------------------

test('D1 "Cần xử lý": thẻ làn có "Xem lượt xe" mở đúng chi tiết D6 của lượt', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.route(
    (url) => url.pathname === '/api/attention/lane-and-alerts',
    (route) =>
      route.fulfill({
        json: {
          lane_items: [
            {
              id: 931,
              kind: 'NO_FEASIBLE_SLOT',
              lane: 'IN-3',
              lane_label: 'Làn IN 3',
              created_at: '2026-12-05T03:38:00Z',
              truck_visit_code: 'LX-000457',
              container_number: 'TCXU0759543',
              container_number_display: 'TCXU 075954 3',
            },
          ],
          alert_items: [],
        },
      }),
  )
  // Lượt đang chờ ở làn: lần thử NO_FEASIBLE_SLOT còn mở.
  const waitingDetail = detailJson({
    status: 'APPROVED',
    gated_in_at: null,
    lane_in: null,
    slot: null,
    lane_attempts: [
      {
        id: 931,
        kind: 'NO_FEASIBLE_SLOT',
        status: 'OPEN',
        lane: 'IN-3',
        lane_label: 'Làn IN 3',
        lane_direction: 'IN',
        created_at: '2026-12-05T03:38:00Z',
        closed_at: null,
      },
    ],
  })
  await mockDetail(page, 'LX-000457', () => ({ json: waitingDetail }))
  await mockPhotos(page)
  await page.goto('/bai')
  const panel = page.getByRole('region', { name: common.yardOverview.attention.heading, exact: true })
  const lane = panel.locator('[data-slot="attention-lane-item"]')
  await expect(lane).toHaveCount(1)
  await expect(lane.getByRole('link', { name: common.yardOverview.attention.openContainer })).toHaveCount(0)
  await lane.getByRole('link', { name: common.yardOverview.attention.viewVisit, exact: true }).click()
  await expect(page).toHaveURL(/\/luot-xe-cong\/LX-000457$/)
  await expect(page.locator('[data-slot=monitor-code]')).toHaveText('LX-000457')
  await expect(page.locator('[data-slot=monitor-waiting]')).toHaveText(tvm.waiting)
  await expect(page.locator('[data-slot=attempt]').first()).toContainText(tvm.attempts.statuses.OPEN)
  await context.close()
})

test('sai vai trò: GATE và Khách hàng mở /luot-xe-cong và /luot-xe-cong/<mã> thì thấy X1, không gọi API lượt xe D6', async ({ browser }) => {
  for (const role of ['GATE', 'CUSTOMER'] as const) {
    const { context, page } = await openAs(browser, role)
    const calls: string[] = []
    page.on('request', (request) => {
      const url = new URL(request.url())
      if (url.pathname.startsWith('/api/truck-visits') || PHOTO_PATH.test(url.pathname)) calls.push(url.pathname)
    })
    for (const path of ['/luot-xe-cong', '/luot-xe-cong/LX-000001']) {
      await page.goto(path)
      await expect(heading(page), `${role} ${path}`).toHaveText(common.x1.forbidden.heading)
    }
    // Không có mục D6 (Khách hàng vẫn có mục "Lượt xe" của K3, tới /luot-xe).
    await expect(mainNav(page).locator('a[href^="/luot-xe-cong"]')).toHaveCount(0)
    expect(calls, role).toEqual([])
    await context.close()
  }
})
