import { randomInt } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page, type Request } from '@playwright/test'

import { containerCheckDigit } from '../src/lib/container-number.ts'
import { selectGateLane } from './gate-lane.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 3.1 phần B: K1 · Giao dịch (/giao-dich) và K2 · Đăng ký giao dịch
// (/giao-dich/dang-ky) của Khách hàng.
//
// - Phần lớn dùng API giả bằng page.route: danh sách giao dịch, danh sách chuyến mở, lần gửi đăng ký.
//   `server_now` của GET /api/meta được thay bằng một mốc cố định (SERVER_NOW), nên "bây giờ" của
//   máy chủ biết trước (khoảng ngày dự kiến, "còn n giờ" của chuyến). Ngưỡng VGM và số ngày tối đa
//   lấy từ meta thật (setting mặc định: 30.480 kg, 30 ngày).
// - Một luồng API thật: `e2e-khach-hang` đăng ký hạ rỗng với số mã chủ `EZG`, sê-ri ngẫu nhiên, đúng
//   chữ số kiểm tra; xong thì K1 có dòng "Chờ duyệt". API không xóa được giao dịch:
//   `scripts/check.sh e2e` chạy `manage.py reset_e2e_gate_transactions` trước và sau Playwright.
//
// Các test chạy nối tiếp; mỗi vai trò đăng nhập một lần (`sessionOf`). Chữ giao diện đọc từ file
// dịch; câu của máy chủ ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  app: { documentTitle: string }
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { mainNav: string; screens: LabelMap }
  x1: { forbidden: { heading: string } }
  containers: { number: LabelMap }
  freshness: { refresh: string }
  truckVisits: { copy: { label: string } }
  gateTransactions: {
    kinds: LabelMap
    statuses: LabelMap
    cargoKinds: LabelMap
    tableLabel: string
    create: string
    empty: string
    partial: string
    error: string
    retry: string
    toast: { created: string }
    form: {
      documentNo: LabelMap
      submit: string
      cancel: string
      blockedFields: string
      blockedVgm: string
      vesselVisitPlaceholder: string
      vesselVisitOption: string
      vesselVisitEmpty: string
      containerNumber: string
      errors: LabelMap
    }
  }
}
const gt = common.gateTransactions
const form = gt.form
const screens = common.shell.screens

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const PHONE = { width: 390, height: 844 }
const LIST_URL = /\/giao-dich$/
const FORM_URL = /\/giao-dich\/dang-ky$/

type RoleKey = 'CUSTOMER' | 'GATE'
const SESSIONS: Record<RoleKey, { username: string; home: string; viewport: { width: number; height: number } }> = {
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich', viewport: DESKTOP },
  // GATE đăng nhập ở điện thoại vào trang chọn làn trước (story 5.1 phần B); sessionOf chọn làn qua API
  // (e2e/gate-lane.ts) nên phiên đã lưu vào thẳng G1.
  GATE: { username: 'e2e-vao-thang', home: '/chon-lan', viewport: PHONE },
}

/** "Bây giờ" của máy chủ trong các test dùng API giả: 10:00 26/11/2026 giờ Việt Nam. */
const SERVER_NOW = Date.parse('2026-11-26T03:00:00.000Z')
const MINUTE = 60_000
const HOUR = 60 * MINUTE

// Câu của máy chủ (mis/common/errors.py, mis/gate/rules/transaction.py).
const TRANSACTION_OPEN = 'Container này đã có giao dịch đang chờ duyệt hoặc đã duyệt.'
const PAST_CUTOFF = 'Chuyến MSC ANNA / 245N đã quá cut-off (09:00 26/11/2026). Chọn chuyến khác.'
const VALIDATION_MESSAGE = 'Dữ liệu chưa hợp lệ. Kiểm lại các ô được đánh dấu.'
const NOT_FOR_KIND = 'Không dùng cho loại giao dịch này.'
const NOT_AUTHENTICATED = { code: 'NOT_AUTHENTICATED', message: 'Bạn chưa đăng nhập.', fields: {} }
/** Câu lỗi 5xx giả (phản hồi do page.route trả). */
const SERVER_ERROR = { code: 'SERVER_ERROR', message: 'Máy chủ gặp lỗi. Thử lại sau.', fields: {} }

/** id ô của form (src/features/gate-transactions/transaction-form-screen.tsx). */
const IDS = {
  container_number: 'gd-so-container',
  cargo_kind: 'gd-loai-hang',
  imdg_class: 'gd-lop-imdg',
  set_temperature_c: 'gd-nhiet-do',
  booking_no: 'gd-booking',
  declaration_no: 'gd-to-khai',
  document_no: 'gd-chung-tu',
  vgm_kg: 'gd-vgm',
  seal_no: 'gd-seal',
  vessel_visit_id: 'gd-chuyen',
  line: 'gd-hang-tau',
  expected_date: 'gd-ngay-du-kien',
} as const
type Field = keyof typeof IDS

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Dữ liệu giả
// ---------------------------------------------------------------------------------------

function iso(time: number): string {
  return new Date(time).toISOString()
}

interface VisitJson {
  id: number
  vessel_name: string
  voyage_no: string
  line: string
  berth: number
  eta: string
  etb: string
  etd: string
  cutoff: string
  version: number
  /** Số lệnh của chuyến (story 6.1): Khách hàng luôn nhận null. */
  order_count: number | null
}

function visitJson(id: number, vessel: string, voyage: string, cutoffIn: number): VisitJson {
  const cutoff = SERVER_NOW + cutoffIn
  return {
    id,
    vessel_name: vessel,
    voyage_no: voyage,
    line: 'MSC',
    berth: 1,
    eta: iso(cutoff - HOUR),
    etb: iso(cutoff + 2 * HOUR),
    etd: iso(cutoff + 20 * HOUR),
    cutoff: iso(cutoff),
    version: 1,
    order_count: null,
  }
}

const ANNA = visitJson(990201, 'MSC ANNA', '245N', 22 * HOUR + 5 * MINUTE)
const BELLA = visitJson(990202, 'CMA CGM BELLA', '0FL3RS1MA', 3 * HOUR + 30 * MINUTE)
/** Chuyến máy chủ còn trả (đọc trước khi qua cut-off) mà theo giờ máy chủ đã qua cut-off. */
const PAST = visitJson(990203, 'EVER GIVEN', '1102W', -HOUR)

function transactionJson(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    code: null,
    kind: 'EMPTY_DROP',
    status: 'PENDING',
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
    expected_date: '2026-11-27',
    truck_visit_code: null,
    reject_reason: null,
    container_condition: { customs_status: 'CLEARED', held: false, held_reasons: [] },
    decided_at: null,
    decided_by: null,
    created_at: '2026-11-26T02:00:00Z',
    ...extra,
  }
}

function isTransactionsApi(request: Request): boolean {
  return new URL(request.url()).pathname === '/api/gate-transactions'
}

/** Matcher dùng chung của mọi route giả /api/gate-transactions (`page.unroute` so đúng hàm này). */
const TRANSACTIONS_URL = (url: URL) => url.pathname === '/api/gate-transactions'

/** GET /api/gate-transactions giả; lần gửi (POST) đi tiếp tới route khác hoặc máy chủ. */
async function mockList(page: Page, respond: () => unknown) {
  await page.route(TRANSACTIONS_URL, (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    return route.fulfill({ json: respond() })
  })
}

interface Answer {
  status: number
  json: unknown
}

/** POST /api/gate-transactions giả: một câu trả lời cố định, hoặc theo từng lần gửi (đếm từ 0). */
async function mockCreate(page: Page, answer: Answer | ((attempt: number) => Answer)) {
  let attempt = 0
  await page.route(TRANSACTIONS_URL, (route) => {
    if (route.request().method() !== 'POST') return route.fallback()
    const current = typeof answer === 'function' ? answer(attempt) : answer
    attempt += 1
    return route.fulfill(current)
  })
}

/** GET /api/vessel-visits giả (ô chuyến của K2). */
async function mockVisits(page: Page, items: readonly VisitJson[]) {
  await page.route(
    (url) => url.pathname === '/api/vessel-visits',
    (route) => route.fulfill({ json: { items, count: items.length } }),
  )
}

/** GET /api/meta thật (đọc một lần lúc đặt route), chỉ thay `server_now`. */
async function mockServerNow(page: Page, serverNow = SERVER_NOW) {
  const response = await page.request.get('/api/meta')
  expect(response.status(), 'GET /api/meta').toBe(200)
  const json: Record<string, unknown> = { ...((await response.json()) as Record<string, unknown>), server_now: iso(serverNow) }
  expect(json.max_vgm_kg, 'setting MIS_MAX_VGM_KG mặc định').toBe(30_480)
  expect(json.transaction_max_days_ahead, 'setting MIS_TRANSACTION_MAX_DAYS_AHEAD mặc định').toBe(30)
  await page.route('**/api/meta', (route) => route.fulfill({ json }))
}

/** Ghi lại mọi lần gửi đăng ký của trang. */
function watchCreates(page: Page): Request[] {
  const seen: Request[] = []
  page.on('request', (request) => {
    if (isTransactionsApi(request) && request.method() === 'POST') seen.push(request)
  })
  return seen
}

// ---------------------------------------------------------------------------------------
// Tiện ích trang
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function login(page: Page, username: string, password: string, role?: string) {
  await page.goto(loginPath(role))
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(password)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
}

async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: SESSIONS[role].viewport })
  const page = await context.newPage()
  await login(page, SESSIONS[role].username, PASSWORD, role)
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
  // Phiên GATE mang sẵn làn (e2e/gate-lane.ts): mở ở khung hẹp thì không bị chuyển về /chon-lan.
  if (role === 'GATE') await selectGateLane(context)
  const state = (await context.storageState()).cookies
  cookies.set(role, state)
  await context.close()
  return state
}

async function openAs(browser: Browser, role: RoleKey, viewport = SESSIONS[role].viewport) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport, storageState: { cookies: saved, origins: [] } })
  return { context, page: await context.newPage() }
}

/** Mở K2 với meta giờ cố định và hai chuyến mở giả. */
async function openForm(browser: Browser, viewport = DESKTOP) {
  const opened = await openAs(browser, 'CUSTOMER', viewport)
  await mockServerNow(opened.page)
  await mockVisits(opened.page, [BELLA, ANNA])
  await opened.page.goto('/giao-dich/dang-ky')
  await expect(heading(opened.page)).toHaveText(screens['dang-ky-giao-dich'])
  return opened
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const table = (page: Page) => page.getByRole('region', { name: gt.tableLabel })
const bodyRows = (page: Page) => table(page).locator('tbody tr')
const cell = (row: Locator, index: number) => row.locator('td').nth(index)
const control = (page: Page, field: Field) => page.locator(`#${IDS[field]}`)
const fieldError = (page: Page, field: Field) => page.locator(`#${IDS[field]}-loi`)
const containerStatus = (page: Page) => page.locator(`#${IDS.container_number}-kiem-tra`)
const radio = (page: Page, name: string) => page.getByRole('radio', { name, exact: true })
const submit = (page: Page) => page.getByRole('button', { name: form.submit, exact: true })
const createLink = (page: Page) => page.getByRole('link', { name: gt.create, exact: true })
const toast = (page: Page, text: string) => page.locator('[data-slot=toast]').filter({ hasText: text })
const alertBlock = (page: Page) => page.locator('#gd-loi-chung')

/** Điền hạ hàng xuất hợp lệ (trừ các ô truyền vào `except`). */
async function fillExportDrop(page: Page, except: readonly Field[] = []) {
  const values: Partial<Record<Field, string>> = {
    container_number: 'TCXU 075954 3',
    booking_no: 'BKG2611-0457',
    declaration_no: '30612345678',
    vgm_kg: '24600',
    seal_no: 'VN88412',
    expected_date: '2026-11-26',
  }
  await radio(page, gt.cargoKinds.GP).check()
  for (const [field, value] of Object.entries(values) as [Field, string][]) {
    if (except.includes(field)) continue
    await control(page, field).fill(value)
  }
  if (!except.includes('vessel_visit_id')) await control(page, 'vessel_visit_id').selectOption(String(ANNA.id))
}

/** Không có lần gửi nào, kể cả sau một lúc (lần gửi, nếu có, đã kịp đi). */
async function expectNoCreate(page: Page, creates: readonly Request[]) {
  await page.waitForTimeout(1_000)
  expect(creates).toHaveLength(0)
}

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

/** Ngày hôm nay theo giờ Việt Nam (máy chủ cùng máy với Playwright). */
function vietnamToday(): string {
  return new Date(Date.now() + 7 * HOUR).toISOString().slice(0, 10)
}

/** Số container hợp lệ mã chủ EZG, sê-ri ngẫu nhiên (lệnh dọn e2e xóa theo doanh nghiệp e2e). */
function randomEzgNumber(): string {
  const prefix = `EZGU${String(randomInt(0, 1_000_000)).padStart(6, '0')}`
  return `${prefix}${containerCheckDigit(prefix)}`
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// K1
// ---------------------------------------------------------------------------------------

test('K1 trống lần đầu: câu trống kèm nút "Đăng ký giao dịch" mở K2; mục "Giao dịch" vẫn đang chọn ở K2', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  await mockServerNow(page)
  await mockVisits(page, [])
  await mockList(page, () => ({ items: [], count: 0 }))
  await page.goto('/giao-dich')

  await expect(heading(page)).toHaveText(screens['giao-dich'])
  await expect(heading(page)).toBeFocused()
  await expect(page).toHaveTitle(fill(common.app.documentTitle, { page: screens['giao-dich'] }))
  await expect(page.getByText(gt.empty, { exact: true })).toBeVisible()
  await expect(table(page)).toHaveCount(0)
  // Chỉ một nút đăng ký (trong khối trống).
  await expect(createLink(page)).toHaveCount(1)
  const navItem = mainNav(page).getByRole('link', { name: screens['giao-dich'], exact: true })
  await expect(navItem).toHaveAttribute('aria-current', 'page')
  // "Giao dịch · Lượt xe" (K3, story 3.3).
  await expect(mainNav(page).getByRole('link')).toHaveText([screens['giao-dich'], screens['luot-xe']])

  await createLink(page).click()
  await expect(page).toHaveURL(FORM_URL)
  await expect(heading(page)).toHaveText(screens['dang-ky-giao-dich'])
  await expect(heading(page)).toBeFocused()
  await expect(page).toHaveTitle(fill(common.app.documentTitle, { page: screens['dang-ky-giao-dich'] }))
  await expect(navItem).toHaveAttribute('aria-current', 'page')
  await context.close()
})

test('K1: bảng loại, container, chuyến, ngày, trạng thái, mã lượt; GATE duyệt thì ≤ 5 giây dòng thành "Đã duyệt" kèm mã lượt', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  await mockServerNow(page)
  let approved = false
  const exportRow = transactionJson(2, {
    kind: 'EXPORT_DROP',
    container_number: 'MSCU1234565',
    container_number_display: 'MSCU 123456 5',
    vessel_visit: { id: ANNA.id, label: 'MSC ANNA / 245N' },
    status: 'REJECTED',
    reject_reason: 'Booking không khớp chuyến.',
  })
  await mockList(page, () => ({
    items: [
      transactionJson(3, approved ? { status: 'APPROVED', truck_visit_code: 'LX-000123' } : {}),
      exportRow,
    ],
    count: 2,
  }))
  await page.goto('/giao-dich')

  await expect(bodyRows(page)).toHaveCount(2)
  await expect(table(page).locator('thead th')).toHaveText(['Loại', 'Container', 'Chuyến', 'Ngày dự kiến', 'Trạng thái', 'Mã lượt'])
  const first = bodyRows(page).first()
  await expect(cell(first, 0)).toHaveText(gt.kinds.EMPTY_DROP)
  // Tách nhóm bằng khoảng cách CSS: chữ thấy được (và bản sao chép) là chuỗi liền.
  await expect(cell(first, 1).locator('[aria-hidden=true]').first()).toHaveText('TCXU0759543')
  await expect(cell(first, 2)).toHaveText('—')
  await expect(cell(first, 3)).toHaveText('27/11/2026')
  await expect(cell(first, 4).locator('[data-slot=chip][data-variant=pending]')).toHaveText(gt.statuses.PENDING)
  await expect(cell(first, 5)).toHaveText('—')
  const second = bodyRows(page).nth(1)
  await expect(cell(second, 0)).toHaveText(gt.kinds.EXPORT_DROP)
  await expect(cell(second, 2)).toHaveText('MSC ANNA / 245N')
  await expect(cell(second, 4).locator('[data-slot=chip][data-variant=blocked]')).toHaveText(gt.statuses.REJECTED)
  await expect(page.getByRole('button', { name: common.freshness.refresh, exact: true })).toBeVisible()
  // Có giao dịch: nút đăng ký ở đầu màn.
  await expect(createLink(page)).toBeVisible()

  approved = true
  await expect(cell(first, 4).locator('[data-slot=chip][data-variant=success]')).toHaveText(gt.statuses.APPROVED, {
    timeout: 5_000,
  })
  // Mã lượt cỡ mono-key kèm "Sao chép mã lượt" (story 3.3; sao chép thật ở e2e/luot-xe.spec.ts).
  await expect(cell(first, 5).locator('[data-slot=truck-visit-code]')).toHaveText('LX-000123')
  await expect(cell(first, 5).locator('[data-slot=truck-visit-code]')).toHaveCSS('font-size', '28px')
  await expect(cell(first, 5).getByRole('button', { name: common.truckVisits.copy.label, exact: true })).toBeVisible()
  await expect(cell(second, 5)).toHaveText('—')
  await context.close()
})

// ---------------------------------------------------------------------------------------
// K2: trường theo loại, kiểm ở máy khách
// ---------------------------------------------------------------------------------------

test('K1: tổng lớn hơn số dòng thì "Đang hiện n/tổng giao dịch"; lần tải đầu lỗi thì câu lỗi kèm "Thử lại"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  await mockServerNow(page)
  await mockList(page, () => ({
    items: [transactionJson(5), transactionJson(4, { container_number: 'MSCU1234565', container_number_display: 'MSCU 123456 5' })],
    count: 250,
  }))
  await page.goto('/giao-dich')
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(page.getByText(fill(gt.partial, { shown: 2, count: 250 }), { exact: true })).toBeVisible()
  await context.close()

  const failing = await openAs(browser, 'CUSTOMER')
  await mockServerNow(failing.page)
  let broken = true
  await failing.page.route(TRANSACTIONS_URL, (route) =>
    broken
      ? route.fulfill({ status: 500, json: SERVER_ERROR })
      : route.fulfill({ json: { items: [transactionJson(5)], count: 1 } }),
  )
  await failing.page.goto('/giao-dich')
  const alert = failing.page.getByRole('alert').filter({ hasText: gt.error })
  await expect(alert).toContainText(SERVER_ERROR.message)
  // Chưa biết danh sách: không có nút đăng ký ở đầu màn.
  await expect(createLink(failing.page)).toHaveCount(0)
  broken = false
  await alert.getByRole('button', { name: gt.retry, exact: true }).click()
  await expect(bodyRows(failing.page)).toHaveCount(1)
  await expect(alert).toHaveCount(0)
  await failing.context.close()
})

test('K2 đổi loại thì đổi trường: booking ẩn ở "Lấy hàng nhập" và không gửi, quay lại vẫn còn giá trị', async ({
  browser,
}) => {
  const { context, page } = await openForm(browser)
  await expect(radio(page, gt.kinds.EXPORT_DROP)).toBeChecked()
  for (const field of ['booking_no', 'declaration_no', 'vgm_kg', 'seal_no', 'vessel_visit_id'] as const) {
    await expect(control(page, field)).toBeVisible()
  }
  await expect(control(page, 'document_no')).toHaveCount(0)
  await control(page, 'container_number').fill('TCXU 075954 3')
  await control(page, 'booking_no').fill('BKG2611-0457')

  await radio(page, gt.kinds.IMPORT_PICKUP).check()
  await expect(control(page, 'booking_no')).toHaveCount(0)
  await expect(control(page, 'cargo_kind')).toHaveCount(0)
  await expect(page.getByLabel(`${form.documentNo.IMPORT_PICKUP} ${common.form.required}`, { exact: true })).toBeVisible()
  await expect(control(page, 'container_number')).toHaveValue('TCXU 075954 3')

  // Hạ rỗng: loại hàng chỉ GP, RF; có hãng tàu (không bắt buộc).
  await radio(page, gt.kinds.EMPTY_DROP).check()
  await expect(control(page, 'cargo_kind').getByRole('radio')).toHaveCount(2)
  await expect(control(page, 'line')).toBeVisible()
  await expect(page.getByLabel(`${form.documentNo.EMPTY_DROP} ${common.form.required}`, { exact: true })).toBeVisible()

  await radio(page, gt.kinds.EXPORT_DROP).check()
  await expect(control(page, 'booking_no')).toHaveValue('BKG2611-0457')

  // DG thêm lớp IMDG, RF thêm nhiệt độ.
  await radio(page, gt.cargoKinds.DG).check()
  await expect(control(page, 'imdg_class')).toBeVisible()
  await expect(control(page, 'set_temperature_c')).toHaveCount(0)
  await radio(page, gt.cargoKinds.RF).check()
  await expect(control(page, 'imdg_class')).toHaveCount(0)
  await expect(control(page, 'set_temperature_c')).toBeVisible()
  await context.close()
})

test('K2 sai chữ số kiểm tra (TCXU 075954 8): lỗi khi rời ô, dữ liệu khác giữ nguyên; nút gửi aria-disabled "Còn 1 ô lỗi: Số container."', async ({
  browser,
}) => {
  const { context, page } = await openForm(browser)
  const creates = watchCreates(page)
  await control(page, 'container_number').fill('TCXU 075954 8')
  // Rời ô số container sang ô booking (bấm chuột, không đi qua nhóm loại hàng).
  await control(page, 'booking_no').click()
  await control(page, 'booking_no').fill('BKG2611-0457')

  await expect(containerStatus(page)).toHaveText(common.containers.number.checkDigit)
  await expect(control(page, 'container_number')).toHaveAttribute('aria-invalid', 'true')
  await expect(control(page, 'booking_no')).toHaveValue('BKG2611-0457')
  const reason = fill(form.blockedFields, { count: 1, fields: form.containerNumber })
  expect(reason).toBe('Còn 1 ô lỗi: Số container.')
  await expect(submit(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(submit(page)).toHaveAccessibleDescription(reason)
  // aria-disabled: Playwright coi là vô hiệu, nên bấm ép để kiểm nút thật sự không gửi.
  await submit(page).click({ force: true })
  await expectNoCreate(page, creates)

  // Sửa thì hết lỗi, nút mở lại.
  await control(page, 'container_number').fill('TCXU 075954 3')
  await expect(submit(page)).not.toHaveAttribute('aria-disabled', 'true')
  await context.close()
})

test('K2 số container trống: rời ô thì câu bắt buộc ở dòng kết quả của ô, aria-invalid; 422 `fields.container_number` cũng hiện ở đó', async ({
  browser,
}) => {
  const { context, page } = await openForm(browser)
  await control(page, 'container_number').click()
  await control(page, 'booking_no').click()
  await expect(containerStatus(page)).toHaveText(common.containers.number.required)
  await expect(control(page, 'container_number')).toHaveAttribute('aria-invalid', 'true')
  await expect(submit(page)).toHaveAccessibleDescription(fill(form.blockedFields, { count: 1, fields: form.containerNumber }))

  // Câu theo ô của máy chủ (giả) cho một số đúng chữ số kiểm tra: hiện ở cùng dòng kết quả.
  const serverMessage = 'Số container này đang có lượt chưa xong ở cảng.'
  await mockCreate(page, {
    status: 422,
    json: { code: 'VALIDATION_ERROR', message: VALIDATION_MESSAGE, fields: { container_number: [serverMessage] } },
  })
  await fillExportDrop(page)
  await submit(page).click()
  await expect(containerStatus(page)).toHaveText(serverMessage)
  await expect(control(page, 'container_number')).toHaveAttribute('aria-invalid', 'true')
  await expect(control(page, 'container_number')).toBeFocused()
  await context.close()
})

test('K2 DG thiếu lớp IMDG: gửi thì lỗi dưới ô lớp IMDG, không gọi API', async ({ browser }) => {
  const { context, page } = await openForm(browser)
  const creates = watchCreates(page)
  await fillExportDrop(page)
  await radio(page, gt.cargoKinds.DG).check()
  await submit(page).click()

  await expect(fieldError(page, 'imdg_class')).toHaveText(form.errors.imdgRequired)
  await expect(control(page, 'imdg_class')).toBeFocused()
  await expectNoCreate(page, creates)
  await context.close()
})

test('K2 VGM vượt: chip-warning "VGM vượt 1.240 kg (khai 31.720 kg, giới hạn 30.480 kg)" dưới ô, nút gửi khóa kèm lý do, không gọi API', async ({
  browser,
}) => {
  const { context, page } = await openForm(browser)
  const creates = watchCreates(page)
  await fillExportDrop(page, ['vgm_kg'])
  await control(page, 'vgm_kg').fill('31720')
  await control(page, 'vgm_kg').press('Tab')

  const warning = page.locator('[data-slot=chip][data-variant=warning]')
  await expect(warning).toHaveText('VGM vượt 1.240 kg (khai 31.720 kg, giới hạn 30.480 kg)')
  await expect(page.locator('[data-slot=chip][data-variant=blocked]')).toHaveCount(0)
  await expect(fieldError(page, 'vgm_kg')).toHaveCount(0)
  await expect(submit(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(submit(page)).toHaveAccessibleDescription(form.blockedVgm)
  await submit(page).click({ force: true })
  // Enter trong một ô cũng không gửi (gửi ngầm của form bấm vào nút đang aria-disabled).
  await control(page, 'seal_no').press('Enter')
  await expectNoCreate(page, creates)
  await context.close()
})

test('K2 ô chuyến: chỉ chuyến mở (GET open=true), mỗi chuyến kèm "còn n giờ m phút" theo giờ máy chủ; không có chuyến thì gợi ý', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  await mockServerNow(page)
  const queries: string[] = []
  await page.route(
    (url) => url.pathname === '/api/vessel-visits',
    (route) => {
      queries.push(new URL(route.request().url()).search)
      return route.fulfill({ json: { items: [BELLA, ANNA], count: 2 } })
    },
  )
  await page.goto('/giao-dich/dang-ky')

  const options = control(page, 'vessel_visit_id').locator('option')
  await expect(options).toHaveText([
    form.vesselVisitPlaceholder,
    fill(form.vesselVisitOption, { code: 'CMA CGM BELLA / 0FL3RS1MA', remaining: 'còn 3 giờ 30 phút' }),
    fill(form.vesselVisitOption, { code: 'MSC ANNA / 245N', remaining: 'còn 22 giờ 5 phút' }),
  ])
  expect(queries.length).toBeGreaterThan(0)
  for (const search of queries) expect(new URLSearchParams(search).get('open')).toBe('true')
  await context.close()

  const empty = await openAs(browser, 'CUSTOMER')
  await mockServerNow(empty.page)
  await mockVisits(empty.page, [])
  await empty.page.goto('/giao-dich/dang-ky')
  await expect(empty.page.locator(`#${IDS.vessel_visit_id}-goi-y`)).toHaveText(form.vesselVisitEmpty)
  await empty.context.close()
})

// ---------------------------------------------------------------------------------------
// K2: kết quả của máy chủ
// ---------------------------------------------------------------------------------------

test('K2 ô chuyến: chuyến đã qua cut-off theo giờ máy chủ không có trong danh sách; nháp trỏ tới chuyến đó thì ô hiện "Chọn chuyến", gửi báo thiếu chuyến', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  const draft = JSON.stringify({ kind: 'EXPORT_DROP', vessel_visit_id: String(PAST.id) })
  await page.addInitScript(
    `sessionStorage.setItem(${JSON.stringify('mis-nhap:e2e-khach-hang:/giao-dich/dang-ky')}, ${JSON.stringify(draft)})`,
  )
  await mockServerNow(page)
  await mockVisits(page, [PAST, ANNA])
  const creates = watchCreates(page)
  await page.goto('/giao-dich/dang-ky')

  await expect(control(page, 'vessel_visit_id').locator('option')).toHaveText([
    form.vesselVisitPlaceholder,
    fill(form.vesselVisitOption, { code: 'MSC ANNA / 245N', remaining: 'còn 22 giờ 5 phút' }),
  ])
  await expect(control(page, 'vessel_visit_id')).toHaveValue('')
  await submit(page).click()
  await expect(fieldError(page, 'vessel_visit_id')).toHaveText(form.errors.vesselVisitRequired)
  await expectNoCreate(page, creates)
  await context.close()
})

test('K2 422 có fields: lỗi dưới ô tờ khai, form giữ dữ liệu', async ({ browser }) => {
  const { context, page } = await openForm(browser)
  await mockCreate(page, {
    status: 422,
    json: { code: 'VALIDATION_ERROR', message: VALIDATION_MESSAGE, fields: { declaration_no: ['Tối đa 35 ký tự.'] } },
  })
  const creates = watchCreates(page)
  await fillExportDrop(page)
  await submit(page).click()

  await expect(fieldError(page, 'declaration_no')).toHaveText('Tối đa 35 ký tự.')
  await expect(control(page, 'declaration_no')).toBeFocused()
  await expect(alertBlock(page)).toHaveCount(0)
  await expect(control(page, 'booking_no')).toHaveValue('BKG2611-0457')
  expect(creates).toHaveLength(1)
  // Chỉ gửi trường của hạ hàng xuất, có Idempotency-Key.
  const body = creates[0].postDataJSON() as Record<string, unknown>
  expect(Object.keys(body).sort()).toEqual(
    [
      'kind',
      'container_number',
      'cargo_kind',
      'booking_no',
      'declaration_no',
      'vgm_kg',
      'seal_no',
      'vessel_visit_id',
      'expected_date',
    ].sort(),
  )
  expect(body).toMatchObject({ kind: 'EXPORT_DROP', container_number: 'TCXU0759543', vgm_kg: 24600, vessel_visit_id: ANNA.id })
  expect(creates[0].headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/)
  await context.close()
})

test('K2 kiểm tự động không đạt (409 TRANSACTION_OPEN, 422 chỉ message): câu ở khối alert đầu form, nhận focus; form giữ dữ liệu', async ({
  browser,
}) => {
  const { context, page } = await openForm(browser)
  await mockCreate(page, { status: 409, json: { code: 'TRANSACTION_OPEN', message: TRANSACTION_OPEN, fields: {} } })
  await fillExportDrop(page)
  await submit(page).click()

  await expect(alertBlock(page)).toHaveText(TRANSACTION_OPEN)
  await expect(alertBlock(page)).toHaveAttribute('role', 'alert')
  await expect(alertBlock(page)).toBeFocused()
  await expect(control(page, 'booking_no')).toHaveValue('BKG2611-0457')
  await expect(page).toHaveURL(FORM_URL)

  await page.unroute(TRANSACTIONS_URL)
  await mockCreate(page, { status: 422, json: { code: 'VALIDATION_ERROR', message: PAST_CUTOFF, fields: {} } })
  await submit(page).click()
  await expect(alertBlock(page)).toHaveText(PAST_CUTOFF)
  await expect(alertBlock(page)).toBeFocused()
  await expect(control(page, 'container_number')).toHaveValue('TCXU 075954 3')
  await context.close()
})

test('K2 lỗi máy chủ (5xx): khối lỗi kèm "Thử lại" gửi lại cùng key, cùng thân; sửa dữ liệu rồi gửi thì key mới, thân mới', async ({
  browser,
}) => {
  const { context, page } = await openForm(browser)
  await mockCreate(page, { status: 500, json: SERVER_ERROR })
  const creates = watchCreates(page)
  await fillExportDrop(page)
  await submit(page).click()

  await expect(alertBlock(page)).toContainText(SERVER_ERROR.message)
  await expect(alertBlock(page)).toBeFocused()
  const retry = alertBlock(page).getByRole('button', { name: gt.retry, exact: true })
  await retry.click()
  await expect.poll(() => creates.length).toBe(2)
  const firstKey = creates[0].headers()['idempotency-key']
  expect(creates[1].headers()['idempotency-key']).toBe(firstKey)
  expect(creates[1].postDataJSON()).toEqual(creates[0].postDataJSON())
  await expect(retry).toBeVisible()

  // Sửa dữ liệu: khối "Thử lại" ẩn, lần gửi sau là yêu cầu mới.
  await control(page, 'booking_no').fill('BKG2611-0458')
  await expect(alertBlock(page)).toHaveCount(0)
  await submit(page).click()
  await expect.poll(() => creates.length).toBe(3)
  expect(creates[2].headers()['idempotency-key']).not.toBe(firstKey)
  expect(creates[2].postDataJSON()).toMatchObject({ booking_no: 'BKG2611-0458' })
  await context.close()
})

test('K2 401 khi gửi: về trang đăng nhập', async ({ browser }) => {
  const { context, page } = await openForm(browser)
  let gone = false
  // Phiên mất thật: route guard của C2 cũng nhận 401 (không chuyển về màn đầu).
  await page.route('**/api/me', (route) => (gone ? route.fulfill({ status: 401, json: NOT_AUTHENTICATED }) : route.continue()))
  await mockCreate(page, { status: 401, json: NOT_AUTHENTICATED })
  await fillExportDrop(page)
  gone = true
  await submit(page).click()
  await expect(page).toHaveURL(/\/dang-nhap/)
  await context.close()
})

test('K2 422 với trường không có ô trên form: câu lên khối alert đầu form', async ({ browser }) => {
  const { context, page } = await openForm(browser)
  await mockCreate(page, {
    status: 422,
    json: { code: 'VALIDATION_ERROR', message: VALIDATION_MESSAGE, fields: { line: [NOT_FOR_KIND] } },
  })
  await fillExportDrop(page)
  await submit(page).click()
  await expect(alertBlock(page)).toHaveText(NOT_FOR_KIND)
  await expect(alertBlock(page)).toBeFocused()
  await context.close()
})

test('K2 nháp: nhập dở rồi tải lại trang thì các ô được điền lại; "Hủy" xóa nháp và về K1', async ({ browser }) => {
  const { context, page } = await openForm(browser)
  await mockList(page, () => ({ items: [], count: 0 }))
  await radio(page, gt.kinds.EMPTY_DROP).check()
  await control(page, 'container_number').fill('TCXU 075954 3')
  await radio(page, gt.cargoKinds.RF).check()
  await control(page, 'document_no').fill('LTR-0457')

  await page.reload()
  await expect(heading(page)).toHaveText(screens['dang-ky-giao-dich'])
  await expect(radio(page, gt.kinds.EMPTY_DROP)).toBeChecked()
  await expect(control(page, 'container_number')).toHaveValue('TCXU 075954 3')
  await expect(radio(page, gt.cargoKinds.RF)).toBeChecked()
  await expect(control(page, 'document_no')).toHaveValue('LTR-0457')

  await page.getByRole('button', { name: form.cancel, exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
  await page.goto('/giao-dich/dang-ky')
  await expect(radio(page, gt.kinds.EXPORT_DROP)).toBeChecked()
  await expect(control(page, 'container_number')).toHaveValue('')
  await context.close()
})

test('K2 sessionStorage bị chặn: form trống, trang không vỡ', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  await page.addInitScript(
    "Object.defineProperty(window, 'sessionStorage', { get() { throw new DOMException('Bị chặn', 'SecurityError') } })",
  )
  await mockServerNow(page)
  await mockVisits(page, [ANNA])
  await page.goto('/giao-dich/dang-ky')
  await expect(heading(page)).toHaveText(screens['dang-ky-giao-dich'])
  await control(page, 'booking_no').fill('BKG2611-0457')
  await expect(control(page, 'booking_no')).toHaveValue('BKG2611-0457')
  await context.close()
})

test('K2 ở 1366px và 1024px: một cột, không cuộn ngang, vùng chạm ≥ 44px, focus nhìn thấy', async ({ browser }) => {
  for (const width of [1366, 1024]) {
    const { context, page } = await openForm(browser, { width, height: 900 })
    await expect(control(page, 'booking_no')).toBeVisible()
    expect(await horizontalOverflow(page), `cuộn ngang ở ${width}px`).toBe(0)
    // Một cột: các ô cùng mép trái, xếp từ trên xuống.
    const boxes = await Promise.all(
      (['container_number', 'booking_no', 'declaration_no', 'vgm_kg', 'seal_no'] as const).map((field) =>
        control(page, field).boundingBox(),
      ),
    )
    for (let index = 1; index < boxes.length; index += 1) {
      expect(boxes[index]!.x, `${width}px ô ${index}`).toBe(boxes[0]!.x)
      expect(boxes[index]!.y).toBeGreaterThan(boxes[index - 1]!.y)
    }
    const option = page.locator('label').filter({ has: radio(page, gt.kinds.EXPORT_DROP) })
    expect((await option.boundingBox())!.height).toBeGreaterThanOrEqual(44)
    // Focus bằng phím vào nhóm radio: vòng focus vẽ quanh ô lựa chọn.
    await radio(page, gt.kinds.EXPORT_DROP).focus()
    await page.keyboard.press('ArrowRight')
    await expect(radio(page, gt.kinds.IMPORT_PICKUP)).toBeFocused()
    await expect(radio(page, gt.kinds.IMPORT_PICKUP)).toBeChecked()
    await expect(page.locator('label').filter({ has: radio(page, gt.kinds.IMPORT_PICKUP) })).toHaveCSS('outline-style', 'solid')
    await context.close()
  }
})

test('K2 sai vai trò: GATE mở /giao-dich/dang-ky thì thấy X1 "không có quyền"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'GATE')
  await page.goto('/giao-dich/dang-ky')
  await expect(heading(page)).toHaveText(common.x1.forbidden.heading)
  await expect(page.locator('#gd-so-container')).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Luồng API thật
// ---------------------------------------------------------------------------------------

test('API thật: e2e-khach-hang đăng ký hạ rỗng (EZG, sê-ri ngẫu nhiên), về K1 kèm toast, dòng mới "Chờ duyệt"; nháp bị xóa', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  const number = randomEzgNumber()
  await page.goto('/giao-dich/dang-ky')
  await expect(heading(page)).toHaveText(screens['dang-ky-giao-dich'])

  await radio(page, gt.kinds.EMPTY_DROP).check()
  await control(page, 'container_number').fill(number)
  await radio(page, gt.cargoKinds.GP).check()
  await control(page, 'document_no').fill(`LTR-${number.slice(4, 10)}`)
  await control(page, 'line').fill('MSC')
  await control(page, 'expected_date').fill(vietnamToday())
  await submit(page).click()

  await expect(page).toHaveURL(LIST_URL)
  await expect(toast(page, gt.toast.created)).toBeVisible()
  const row = bodyRows(page).filter({ has: page.locator('[data-slot=container-number] [aria-hidden=true]', { hasText: number }) })
  await expect(row).toHaveCount(1)
  await expect(cell(row, 0)).toHaveText(gt.kinds.EMPTY_DROP)
  await expect(cell(row, 4).locator('[data-slot=chip][data-variant=pending]')).toHaveText(gt.statuses.PENDING)

  // Nháp đã xóa: mở lại K2 thì form trống.
  await page.goto('/giao-dich/dang-ky')
  await expect(radio(page, gt.kinds.EXPORT_DROP)).toBeChecked()
  await expect(control(page, 'container_number')).toHaveValue('')
  await context.close()
})
