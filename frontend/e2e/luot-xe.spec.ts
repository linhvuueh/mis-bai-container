import { randomInt, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page } from '@playwright/test'

import { containerCheckDigit } from '../src/lib/container-number.ts'
import { selectGateLane } from './gate-lane.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 3.3: K3 · Lượt xe của Khách hàng (danh sách /luot-xe, một lượt /luot-xe/<mã LX>),
// mã lượt kèm "Sao chép mã lượt" trên K1 và K3, "Đăng ký lại" mở K2 điền sẵn. Story 5.8 phần C: trạng
// thái gate (đã gate-in kèm block–bay, đã gate-out kèm thời gian trong cảng, bị giữ khi xe chờ ở cổng),
// dòng giờ vào/ra cổng của trang một lượt (API giả).
//
// - Luồng API thật: `e2e-khach-hang` đăng ký hạ rỗng qua API (mã chủ `EZG`, sê-ri ngẫu nhiên, đúng chữ
//   số kiểm tra); `e2e-vao-thang` (GATE) duyệt hoặc từ chối qua API. `e2e-khach-hang` dùng chung với
//   giao-dich.spec.ts và cho-duyet.spec.ts (chạy song song), nên dòng được tìm theo số container.
//   `scripts/check.sh e2e` dọn giao dịch e2e trước và sau Playwright (reset_e2e_gate_transactions).
// - Trạng thái từng dòng, trống, bố cục điện thoại, sao chép không có Clipboard API dùng API giả
//   (page.route).
//
// Chữ giao diện đọc từ file dịch; câu của máy chủ ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { mainNav: string; screens: LabelMap }
  x1: { forbidden: { heading: string } }
  freshness: { stale: string }
  gateTransactions: {
    kinds: LabelMap
    statuses: LabelMap
    tableLabel: string
    retry: string
    form: { documentNo: LabelMap; line: string; expectedDate: string }
  }
  truckVisits: {
    tableLabel: string
    listLabel: string
    empty: string
    emptyAction: string
    error: string
    partial: string
    held: string
    approvedNote: string
    rejectReason: string
    reregister: string
    columns: LabelMap
    copy: { label: string; copied: string; failed: string }
    detail: LabelMap
    gate: LabelMap
  }
  gateOut: { dwell: LabelMap; result: { dwell: string } }
}
const gt = common.gateTransactions
const tv = common.truckVisits
const screens = common.shell.screens

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const PHONE = { width: 390, height: 844 }
const NARROW = { width: 320, height: 640 }
const HOUR = 3_600_000
const DRAFT_KEY = 'mis-nhap:e2e-khach-hang:/giao-dich/dang-ky'

type RoleKey = 'CUSTOMER' | 'GATE'
const SESSIONS: Record<RoleKey, { username: string; home: string; viewport: { width: number; height: number } }> = {
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich', viewport: DESKTOP },
  // GATE đăng nhập ở điện thoại vào trang chọn làn trước (story 5.1 phần B); sessionOf chọn làn qua API
  // (e2e/gate-lane.ts) nên phiên đã lưu vào thẳng G1.
  GATE: { username: 'e2e-vao-thang', home: '/chon-lan', viewport: PHONE },
}

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Phiên, API thật
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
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
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
  // Phiên GATE mang sẵn làn (e2e/gate-lane.ts): mở ở khung hẹp thì không bị chuyển về /chon-lan.
  if (role === 'GATE') await selectGateLane(context)
  const state = (await context.storageState()).cookies
  cookies.set(role, state)
  await context.close()
  return state
}

async function openAs(
  browser: Browser,
  role: RoleKey,
  options: { viewport?: { width: number; height: number }; permissions?: string[] } = {},
) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({
    viewport: options.viewport ?? SESSIONS[role].viewport,
    permissions: options.permissions,
    storageState: { cookies: saved, origins: [] },
  })
  return { context, page: await context.newPage() }
}

async function csrfHeaders(context: BrowserContext): Promise<Record<string, string>> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  return { 'X-CSRFToken': token!, 'Idempotency-Key': randomUUID() }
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

interface TransactionJson {
  id: number
  status: string
  truck_visit_code: string | null
  container_number: string
  container_number_display: string
  document_no: string | null
  line: string | null
}

/** Khách hàng e2e đăng ký một giao dịch hạ rỗng thật qua API (context của Khách hàng). */
async function createTransaction(context: BrowserContext): Promise<TransactionJson> {
  const number = randomEzgNumber()
  const response = await context.request.post('/api/gate-transactions', {
    headers: await csrfHeaders(context),
    data: {
      kind: 'EMPTY_DROP',
      container_number: number,
      cargo_kind: 'GP',
      document_no: `LTR-${number.slice(4, 10)}`,
      line: 'MSC',
      expected_date: vietnamToday(),
    },
  })
  expect(response.status(), `POST /api/gate-transactions ${await response.text()}`).toBe(200)
  return (await response.json()) as TransactionJson
}

/** GATE e2e duyệt (`reason` null) hoặc từ chối giao dịch qua API thật. */
async function decide(browser: Browser, id: number, reason: string | null): Promise<TransactionJson> {
  const { context } = await openAs(browser, 'GATE')
  const path = reason === null ? 'approve' : 'reject'
  const response = await context.request.post(`/api/gate-transactions/${id}/${path}`, {
    headers: await csrfHeaders(context),
    data: reason === null ? undefined : { reason },
  })
  expect(response.status(), `POST ${path} ${await response.text()}`).toBe(200)
  const decided = (await response.json()) as TransactionJson
  await context.close()
  return decided
}

// ---------------------------------------------------------------------------------------
// Dữ liệu giả
// ---------------------------------------------------------------------------------------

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
    // Chưa có lượt xe (chờ duyệt, từ chối, hay mock cũ của story 3.3).
    visit: null,
    ...extra,
  }
}

/** Mã `HoldCode` thật (mis/containers/rules/eligibility.py). Hai cảnh báo mở cùng mã OPEN_ALERT (mỗi
 *  loại Alert một lý do): danh sách lý do không được trùng khóa. */
const HELD = {
  customs_status: 'NOT_CLEARED',
  held: true,
  held_reasons: [
    { code: 'NOT_CLEARED', message: 'Chưa đủ điều kiện qua khu vực giám sát (cờ hải quan "Chưa đủ").' },
    { code: 'OPEN_ALERT', message: 'Container còn cảnh báo mở: Lệch VGM.' },
    { code: 'OPEN_ALERT', message: 'Container còn cảnh báo mở: Hỏng hóc.' },
  ],
}

/** Năm dòng đủ trạng thái của I/O Matrix "K3 trạng thái", mới nhất trước. */
const ROWS = [
  transactionJson(990401, { container_number: 'MSCU1234565', container_number_display: 'MSCU 123456 5' }),
  transactionJson(990402, {
    status: 'APPROVED',
    code: 'GD-000457',
    truck_visit_code: 'LX-000457',
    container_number: 'TGHU1234560',
    container_number_display: 'TGHU 123456 0',
  }),
  transactionJson(990403, {
    kind: 'EXPORT_DROP',
    status: 'REJECTED',
    reject_reason: 'Booking không khớp chuyến',
    vessel_visit: { id: 7, label: 'CMA CGM BELLA / 0FL3RS1MA' },
    container_number: 'CSQU3054383',
    container_number_display: 'CSQU 305438 3',
    // Hạ hàng: không hiện "Bị giữ" dù máy chủ báo.
    container_condition: HELD,
  }),
  transactionJson(990404, {
    kind: 'IMPORT_PICKUP',
    status: 'APPROVED',
    code: 'GD-000458',
    truck_visit_code: 'LX-000458',
    container_number: 'MAEU1234564',
    container_number_display: 'MAEU 123456 4',
    document_no: 'DO-0458',
    container_condition: HELD,
  }),
  transactionJson(990405, {
    kind: 'EMPTY_PICKUP',
    container_number: 'OOLU1234568',
    container_number_display: 'OOLU 123456 8',
    document_no: 'LTR-0459',
    container_condition: { customs_status: 'NOT_CLEARED', held: true, held_reasons: [HELD.held_reasons[0]] },
  }),
]

const LIST_URL = (url: URL) => url.pathname === '/api/gate-transactions'

/** Thân `TruckVisitOut` giả. */
function visitJson(code: string, transaction: unknown, extra: Record<string, unknown> = {}) {
  return {
    code,
    status: 'APPROVED',
    created_at: '2026-11-26T03:00:00Z',
    gated_in_at: null,
    gated_out_at: null,
    lane_in: null,
    lane_out: null,
    slot: null,
    transaction,
    ...extra,
  }
}

// Giờ gate giả ở một ngày đã qua (26/11/2026), nên chip luôn kèm ngày: "Đã gate-in · 09:38 26/11".
const GATED_IN_AT = '2026-11-26T02:38:00Z' // 09:38 26/11 giờ Việt Nam
const GATED_OUT_AT = '2026-11-26T03:52:00Z' // 10:52 26/11 giờ Việt Nam

/** Bốn dòng trạng thái gate (story 5.8 phần C), mới nhất trước. */
const GATE_ROWS = [
  // Hạ hàng đã gate-in, ô đích F5-31.
  transactionJson(990501, {
    kind: 'EXPORT_DROP',
    status: 'APPROVED',
    code: 'GD-000501',
    truck_visit_code: 'LX-000501',
    vessel_visit: { id: 7, label: 'CMA CGM BELLA / 0FL3RS1MA' },
    container_number: 'TGHU5010010',
    container_number_display: 'TGHU 501001 0',
    visit: { status: 'GATED_IN', gated_in_at: GATED_IN_AT, gated_out_at: null, slot: { block_code: 'F5', bay: 31 } },
  }),
  // Lấy hàng nhập đã gate-in, container đã nhấc lên xe (slot null).
  transactionJson(990502, {
    kind: 'IMPORT_PICKUP',
    status: 'APPROVED',
    code: 'GD-000502',
    truck_visit_code: 'LX-000502',
    container_number: 'MAEU5020020',
    container_number_display: 'MAEU 502002 0',
    document_no: 'DO-0502',
    visit: { status: 'GATED_IN', gated_in_at: GATED_IN_AT, gated_out_at: null, slot: null },
  }),
  // Lấy hàng nhập đã ra cổng: máy chủ vẫn báo bị giữ nhưng container đã rời cảng, không hiện "Bị giữ".
  transactionJson(990503, {
    kind: 'IMPORT_PICKUP',
    status: 'APPROVED',
    code: 'GD-000503',
    truck_visit_code: 'LX-000503',
    container_number: 'MSCU5030030',
    container_number_display: 'MSCU 503003 0',
    document_no: 'DO-0503',
    container_condition: HELD,
    visit: { status: 'GATED_OUT', gated_in_at: GATED_IN_AT, gated_out_at: GATED_OUT_AT, slot: null },
  }),
  // Lấy rỗng đã gate-in, container còn ở ô C2-7 nhưng bị giữ: xe chờ ở cổng.
  transactionJson(990504, {
    kind: 'EMPTY_PICKUP',
    status: 'APPROVED',
    code: 'GD-000504',
    truck_visit_code: 'LX-000504',
    container_number: 'OOLU5040040',
    container_number_display: 'OOLU 504004 0',
    document_no: 'LTR-0504',
    container_condition: HELD,
    visit: { status: 'GATED_IN', gated_in_at: GATED_IN_AT, gated_out_at: null, slot: { block_code: 'C2', bay: 7 } },
  }),
]

/** GET /api/truck-visits/<mã> giả. */
async function mockVisit(page: Page, code: string, respond: () => { status?: number; json: unknown }) {
  await page.route(
    (url) => url.pathname === `/api/truck-visits/${code}`,
    (route) => route.fulfill(respond()),
  )
}

/** Câu lỗi 5xx giả. */
const SERVER_ERROR = { code: 'SERVER_ERROR', message: 'Máy chủ gặp lỗi. Thử lại sau.', fields: {} }

async function mockList(page: Page, respond: () => { items: unknown[]; count: number }) {
  await page.route(LIST_URL, (route) =>
    route.request().method() === 'GET' ? route.fulfill({ json: respond() }) : route.fallback(),
  )
}

// ---------------------------------------------------------------------------------------
// Tiện ích trang
// ---------------------------------------------------------------------------------------

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const table = (page: Page) => page.getByRole('region', { name: tv.tableLabel })
// Chỉ thẻ (li con trực tiếp), không tính li lý do bị giữ trong thẻ.
const cards = (page: Page) => page.getByRole('list', { name: tv.listLabel }).locator(':scope > li')
/** Dòng (bảng) hoặc thẻ (điện thoại) có số container dạng hiển thị. */
const rowOf = (scope: Page, display: string) =>
  scope.locator('tbody tr, [data-slot=truck-visit-card]').filter({ has: scope.getByText(display, { exact: true }) })
const copyButton = (scope: Page | Locator) => scope.getByRole('button', { name: tv.copy.label, exact: true })
const copiedButton = (scope: Page | Locator) => scope.getByRole('button', { name: tv.copy.copied, exact: true })

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

async function clipboardText(page: Page): Promise<string> {
  return page.evaluate<string>('navigator.clipboard.readText()')
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// API thật
// ---------------------------------------------------------------------------------------

test('API thật: GATE duyệt khi K3 đang mở thì ≤ 5 giây dòng thành "Đã duyệt" kèm mã LX; sao chép ở K3, K1 và trang một lượt; mã chữ thường trên URL vẫn mở được', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER', { permissions: ['clipboard-read', 'clipboard-write'] })
  const created = await createTransaction(context)
  await page.goto('/luot-xe')

  await expect(heading(page)).toHaveText(screens['luot-xe'])
  // "Giao dịch · Lượt xe", mục đang chọn là "Lượt xe".
  await expect(mainNav(page).getByRole('link')).toHaveText([screens['giao-dich'], screens['luot-xe']])
  await expect(mainNav(page).getByRole('link', { name: screens['luot-xe'], exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  )
  const row = rowOf(page, created.container_number_display)
  await expect(row.locator('[data-slot=chip][data-variant=pending]')).toHaveText(gt.statuses.PENDING)
  await expect(row.locator('[data-slot=truck-visit-code]')).toHaveText('—')
  await expect(copyButton(row)).toHaveCount(0)

  const approved = await decide(browser, created.id, null)
  const code = approved.truck_visit_code!
  expect(code).toMatch(/^LX-\d{6,}$/)
  await expect(row.locator('[data-slot=chip][data-variant=success]')).toHaveText(gt.statuses.APPROVED, { timeout: 5_000 })
  await expect(row).toContainText(tv.approvedNote)
  const codeLink = row.getByRole('link', { name: code, exact: true })
  await expect(codeLink).toBeVisible()

  // Sao chép ở K3: chuỗi liền, nút "Đã sao chép" rồi trở lại.
  await copyButton(row).click()
  await expect(copiedButton(row)).toBeVisible()
  expect(await clipboardText(page)).toBe(code)
  await expect(copyButton(row)).toBeVisible({ timeout: 4_000 })

  // Một lượt: mã cỡ mono-key là giá trị to nhất, kèm nút sao chép, trạng thái và các dòng.
  await codeLink.click()
  await expect(page).toHaveURL(new RegExp(`/luot-xe/${code}$`))
  await expect(heading(page)).toHaveText(screens['luot-xe-chi-tiet'])
  // Trang con (`nested`): mục "Lượt xe" vẫn đang chọn.
  await expect(mainNav(page).getByRole('link', { name: screens['luot-xe'], exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  )
  const key = page.locator('#k3-ma-luot')
  await expect(key).toHaveText(code)
  await expect(key).toHaveCSS('font-size', '28px')
  await expect(page.locator('[data-slot=visit-status] [data-slot=chip][data-variant=success]')).toHaveText(gt.statuses.APPROVED)
  await expect(page.getByText(tv.approvedNote, { exact: true })).toBeVisible()
  const rows = page.locator('[data-slot=visit-rows]')
  await expect(rows).toContainText(gt.kinds.EMPTY_DROP)
  await expect(rows).toContainText(created.container_number_display)
  await expect(rows).toContainText(vietnamToday().split('-').reverse().join('/'))
  await expect(rows).toContainText(tv.detail.company)
  await page.evaluate("navigator.clipboard.writeText('')")
  await copyButton(page).click()
  await expect(copiedButton(page)).toBeVisible()
  expect(await clipboardText(page)).toBe(code)

  // Mã chữ thường: máy chủ chuẩn hóa, vẫn là lượt đó.
  await page.goto(`/luot-xe/${code.toLowerCase()}`)
  await expect(page.locator('#k3-ma-luot')).toHaveText(code)

  // K1: mã LX cỡ mono-key kèm "Sao chép mã lượt".
  await page.goto('/giao-dich')
  const k1Row = page
    .getByRole('region', { name: gt.tableLabel })
    .locator('tbody tr')
    .filter({ hasText: created.container_number })
  const k1Code = k1Row.locator('[data-slot=truck-visit-code]')
  await expect(k1Code).toHaveText(code)
  await expect(k1Code).toHaveCSS('font-size', '28px')
  await page.evaluate("navigator.clipboard.writeText('')")
  await copyButton(k1Row).click()
  await expect(copiedButton(k1Row)).toBeVisible()
  expect(await clipboardText(page)).toBe(code)
  await context.close()
})

test('API thật: dòng từ chối kèm lý do; "Đăng ký lại" ghi đè nháp cũ, mở K2 với dữ liệu cũ, ngày dự kiến trống', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  const created = await createTransaction(context)
  await decide(browser, created.id, 'Chứng từ không khớp container')
  await page.goto('/luot-xe')

  const row = rowOf(page, created.container_number_display)
  await expect(row.locator('[data-slot=chip][data-variant=blocked]')).toHaveText(gt.statuses.REJECTED)
  await expect(row.locator('[data-slot=reject-reason]')).toHaveText(
    fill(tv.rejectReason, { reason: 'Chứng từ không khớp container.' }),
  )
  await expect(copyButton(row)).toHaveCount(0)

  // Nháp K2 đang có (của lần nhập dở khác) bị ghi đè.
  await page.evaluate(
    ([key]) =>
      sessionStorage.setItem(key, JSON.stringify({ kind: 'IMPORT_PICKUP', container_number: 'TCXU0759543', document_no: 'DO-CU' })),
    [DRAFT_KEY],
  )
  await row.getByRole('button', { name: tv.reregister, exact: true }).click()
  await expect(page).toHaveURL(/\/giao-dich\/dang-ky$/)
  await expect(heading(page)).toHaveText(screens['dang-ky-giao-dich'])
  await expect(page.getByRole('radio', { name: gt.kinds.EMPTY_DROP, exact: true })).toBeChecked()
  await expect(page.locator('#gd-so-container')).toHaveValue(created.container_number_display)
  await expect(page.locator('#gd-chung-tu')).toHaveValue(created.document_no!)
  await expect(page.locator('#gd-hang-tau')).toHaveValue('MSC')
  await expect(page.locator('#gd-ngay-du-kien')).toHaveValue('')
  await context.close()
})

test('sửa mã trên URL: mã không có (như mã của doanh nghiệp khác, cùng 404) thì "Không tìm thấy lượt xe này." kèm link về danh sách', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  await page.goto('/luot-xe/LX-999999')

  await expect(page.getByText(tv.detail.notFound, { exact: true })).toBeVisible()
  await expect(page.locator('#k3-ma-luot')).toHaveCount(0)
  await expect(page.locator('[data-slot=visit-rows]')).toHaveCount(0)
  await page.getByRole('link', { name: tv.detail.backToList, exact: true }).click()
  await expect(page).toHaveURL(/\/luot-xe$/)
  await expect(heading(page)).toHaveText(screens['luot-xe'])
  await context.close()
})

test('sai vai trò: GATE mở /luot-xe và /luot-xe/<mã> thì thấy X1 "không có quyền", không gọi API lượt xe hay giao dịch', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE', { viewport: DESKTOP })
  const calls: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    // Số "Chờ duyệt (n)" ở nav-pill của GATE (`limit=1`) không phải lời gọi của K3.
    const pendingCount = url.pathname === '/api/gate-transactions' && url.searchParams.get('limit') === '1'
    const k3Api = url.pathname.startsWith('/api/truck-visits') || url.pathname.startsWith('/api/gate-transactions')
    if (k3Api && !pendingCount) calls.push(`${url.pathname}${url.search}`)
  })
  for (const path of ['/luot-xe', '/luot-xe/LX-000001']) {
    await page.goto(path)
    await expect(heading(page), path).toHaveText(common.x1.forbidden.heading)
  }
  expect(calls).toEqual([])
  await context.close()
})

test('next= tới trang một lượt: /luot-xe/<mã> thuộc màn /luot-xe (`nested`), nên Khách hàng về đúng trang đó', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  await mockVisit(page, 'LX-000457', () => ({ json: visitJson('LX-000457', ROWS[1]) }))
  await page.goto(`/dang-nhap?next=${encodeURIComponent('/luot-xe/LX-000457')}`)

  await expect(page).toHaveURL(/\/luot-xe\/LX-000457$/)
  await expect(page.locator('#k3-ma-luot')).toHaveText('LX-000457')
  await expect(mainNav(page).getByRole('link', { name: screens['luot-xe'], exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await context.close()
})

// ---------------------------------------------------------------------------------------
// API giả
// ---------------------------------------------------------------------------------------

test('K3 trạng thái: chờ duyệt, đã duyệt kèm câu block–bay, từ chối kèm lý do, lấy hàng bị giữ kèm từng lý do; hạ hàng không hiện "Bị giữ"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  await mockList(page, () => ({ items: ROWS, count: ROWS.length }))
  await page.goto('/luot-xe')

  await expect(table(page).locator('tbody tr')).toHaveCount(ROWS.length)
  await expect(table(page).locator('thead th')).toHaveText([
    tv.columns.code,
    'Loại',
    'Container',
    'Chuyến',
    'Ngày dự kiến',
    'Trạng thái',
    tv.columns.actions,
  ])

  const pending = rowOf(page, 'MSCU 123456 5')
  await expect(pending.locator('[data-slot=chip]')).toHaveText([gt.statuses.PENDING])
  await expect(pending.locator('[data-slot=truck-visit-code]')).toHaveText('—')
  await expect(pending.getByRole('button')).toHaveCount(0)

  const approved = rowOf(page, 'TGHU 123456 0')
  await expect(approved.locator('[data-slot=chip]')).toHaveText([gt.statuses.APPROVED])
  await expect(approved).toContainText(tv.approvedNote)
  await expect(approved.getByRole('link', { name: 'LX-000457', exact: true })).toHaveAttribute('href', '/luot-xe/LX-000457')
  await expect(approved.getByRole('button')).toHaveText([tv.copy.label])

  const rejected = rowOf(page, 'CSQU 305438 3')
  await expect(rejected.locator('[data-slot=chip]')).toHaveText([gt.statuses.REJECTED])
  await expect(rejected.locator('[data-slot=reject-reason]')).toHaveText(
    fill(tv.rejectReason, { reason: 'Booking không khớp chuyến.' }),
  )
  await expect(rejected).toContainText('CMA CGM BELLA / 0FL3RS1MA')
  await expect(rejected.getByRole('button')).toHaveText([tv.reregister])

  const heldApproved = rowOf(page, 'MAEU 123456 4')
  await expect(heldApproved.locator('[data-slot=chip]')).toHaveText([gt.statuses.APPROVED, tv.held])
  await expect(heldApproved.locator('[data-slot=chip][data-variant=blocked]')).toHaveText(tv.held)
  await expect(heldApproved.locator('[data-slot=held-reasons] li')).toHaveText(HELD.held_reasons.map((reason) => reason.message))

  const heldPending = rowOf(page, 'OOLU 123456 8')
  await expect(heldPending.locator('[data-slot=chip]')).toHaveText([gt.statuses.PENDING, tv.held])
  await expect(heldPending.locator('[data-slot=held-reasons] li')).toHaveText([HELD.held_reasons[0].message])
  await context.close()
})

for (const viewport of [PHONE, NARROW]) {
  test(`K3 điện thoại ${viewport.width}px: danh sách thẻ cùng nội dung, không cuộn ngang, nút chạm được`, async ({
    browser,
  }) => {
    const { context, page } = await openAs(browser, 'CUSTOMER', { viewport })
    await mockList(page, () => ({ items: ROWS, count: ROWS.length }))
    await page.goto('/luot-xe')

    await expect(cards(page)).toHaveCount(ROWS.length)
    await expect(table(page)).toHaveCount(0)
    const approved = rowOf(page, 'TGHU 123456 0')
    await expect(approved.getByRole('link', { name: 'LX-000457', exact: true })).toBeVisible()
    await expect(approved).toContainText(tv.approvedNote)
    await expect(copyButton(approved)).toBeVisible()
    const rejected = rowOf(page, 'CSQU 305438 3')
    await expect(rejected.getByRole('button', { name: tv.reregister, exact: true })).toBeVisible()
    await expect(rowOf(page, 'MAEU 123456 4').locator('[data-slot=held-reasons] li')).toHaveCount(HELD.held_reasons.length)
    expect(await horizontalOverflow(page)).toBe(0)
    for (const button of await page.getByRole('main').getByRole('button').all()) {
      const box = await button.boundingBox()
      expect(box?.height ?? 0).toBeGreaterThanOrEqual(44)
    }

    // Trang một lượt ở cùng độ rộng.
    await mockVisit(page, 'LX-000458', () => ({ json: visitJson('LX-000458', ROWS[3]) }))
    await page.goto('/luot-xe/LX-000458')
    await expect(page.locator('#k3-ma-luot')).toHaveText('LX-000458')
    await expect(page.locator('[data-slot=held-reasons] li')).toHaveText(HELD.held_reasons.map((reason) => reason.message))
    expect(await horizontalOverflow(page)).toBe(0)
    await context.close()
  })
}

test('sao chép không có Clipboard API (trang HTTP qua LAN): mã được bôi chọn sẵn kèm câu báo', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  await page.addInitScript(() => {
    Object.defineProperty(Navigator.prototype, 'clipboard', { configurable: true, get: () => undefined })
  })
  await mockList(page, () => ({ items: ROWS, count: ROWS.length }))
  await page.goto('/luot-xe')

  const approved = rowOf(page, 'TGHU 123456 0')
  await copyButton(approved).click()
  await expect(approved.getByRole('status').filter({ hasText: tv.copy.failed })).toBeVisible()
  expect(await page.evaluate<string>('String(window.getSelection())')).toBe('LX-000457')
  // Nút không đổi sang "Đã sao chép".
  await expect(copiedButton(approved)).toHaveCount(0)
  await context.close()
})

test('K3 trống: "Chưa có lượt xe nào." kèm link tới K2', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  await mockList(page, () => ({ items: [], count: 0 }))
  await page.goto('/luot-xe')

  await expect(page.getByText(tv.empty, { exact: true })).toBeVisible()
  await expect(table(page)).toHaveCount(0)
  await page.getByRole('link', { name: tv.emptyAction, exact: true }).click()
  await expect(page).toHaveURL(/\/giao-dich\/dang-ky$/)
  await context.close()
})

test('trang một lượt: GET lỗi 5xx thì khối lỗi kèm "Thử lại" (không phải "không tìm thấy"); thử lại được thì hiện lượt', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  let broken = true
  await mockVisit(page, 'LX-000457', () =>
    broken ? { status: 500, json: SERVER_ERROR } : { json: visitJson('LX-000457', ROWS[1]) },
  )
  await page.goto('/luot-xe/LX-000457')

  const alert = page.getByRole('alert').filter({ hasText: tv.detail.loadError })
  await expect(alert).toContainText(SERVER_ERROR.message)
  await expect(page.getByText(tv.detail.notFound, { exact: true })).toHaveCount(0)
  await expect(page.locator('#k3-ma-luot')).toHaveCount(0)
  broken = false
  await alert.getByRole('button', { name: gt.retry, exact: true }).click()
  await expect(page.locator('#k3-ma-luot')).toHaveText('LX-000457')
  await expect(alert).toHaveCount(0)
  await context.close()
})

test('danh sách: GET lỗi 5xx thì câu lỗi kèm "Thử lại"; tổng lớn hơn số dòng thì "Đang hiện n/tổng giao dịch"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  let broken = true
  await page.route(LIST_URL, (route) =>
    broken ? route.fulfill({ status: 500, json: SERVER_ERROR }) : route.fulfill({ json: { items: ROWS, count: 250 } }),
  )
  await page.goto('/luot-xe')

  const alert = page.getByRole('alert').filter({ hasText: tv.error })
  await expect(alert).toContainText(SERVER_ERROR.message)
  await expect(table(page)).toHaveCount(0)
  broken = false
  await alert.getByRole('button', { name: gt.retry, exact: true }).click()
  await expect(table(page).locator('tbody tr')).toHaveCount(ROWS.length)
  await expect(alert).toHaveCount(0)
  await expect(page.getByText(fill(tv.partial, { shown: ROWS.length, count: 250 }), { exact: true })).toBeVisible()
  await context.close()
})

test('danh sách: poll lỗi sau lần tải đầu thì dòng cũ vẫn hiện; quá 15 giây thì dòng độ mới báo dữ liệu có thể đã cũ', async ({
  browser,
}) => {
  // Chờ thật qua ngưỡng "cũ" (STALE_AFTER_MS = 15 giây, src/lib/polled-query.ts).
  test.setTimeout(60_000)
  const { context, page } = await openAs(browser, 'CUSTOMER')
  let broken = false
  await page.route(LIST_URL, (route) =>
    broken
      ? route.fulfill({ status: 500, json: SERVER_ERROR })
      : route.fulfill({ json: { items: ROWS, count: ROWS.length } }),
  )
  await page.goto('/luot-xe')
  await expect(table(page).locator('tbody tr')).toHaveCount(ROWS.length)

  broken = true
  const stale = page.locator('[data-slot=chip][data-variant=warning]').filter({ hasText: common.freshness.stale })
  await expect(stale).toBeVisible({ timeout: 25_000 })
  await expect(table(page).locator('tbody tr')).toHaveCount(ROWS.length)
  await expect(rowOf(page, 'TGHU 123456 0').getByRole('link', { name: 'LX-000457', exact: true })).toBeVisible()
  await expect(page.getByRole('alert').filter({ hasText: tv.error })).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Trạng thái gate (story 5.8 phần C), API giả
// ---------------------------------------------------------------------------------------

const gateChip = (scope: Locator) => scope.locator('[data-slot=chip][data-gate-chip]')
const blockBay = (scope: Page | Locator) => scope.locator('[data-slot=block-bay]')
const GATED_IN_CHIP = fill(tv.gate.gatedInAt, { time: '09:38 26/11' })
const GATED_OUT_CHIP = fill(tv.gate.gatedOutAt, { time: '10:52 26/11' })
const DWELL = fill(common.gateOut.result.dwell, { duration: fill(common.gateOut.dwell.hours, { h: 1, m: 14 }) })

/** GET /api/meta thật (đọc một lần lúc đặt route), chỉ thay `server_now` (cách của giao-dich.spec.ts). */
async function mockServerNow(page: Page, serverNow: string) {
  const response = await page.request.get('/api/meta')
  expect(response.status(), 'GET /api/meta').toBe(200)
  const json: Record<string, unknown> = { ...((await response.json()) as Record<string, unknown>), server_now: serverNow }
  await page.route('**/api/meta', (route) => route.fulfill({ json }))
}

test('K3 trạng thái gate: đã gate-in kèm block–bay hoặc câu đã lên xe; đã gate-out kèm thời gian trong cảng, không "Bị giữ"; lấy hàng bị giữ khi xe đã vào cổng vẫn hiện "Bị giữ" kèm lý do', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  await mockList(page, () => ({ items: GATE_ROWS, count: GATE_ROWS.length }))
  await page.goto('/luot-xe')
  await expect(table(page).locator('tbody tr')).toHaveCount(GATE_ROWS.length)

  // Hạ hàng đã gate-in: chip in-progress thay chip "Đã duyệt", block–bay cỡ field-key, không câu "Chưa có block–bay".
  const drop = rowOf(page, 'TGHU 501001 0')
  await expect(drop.locator('[data-slot=chip]')).toHaveText([GATED_IN_CHIP])
  await expect(gateChip(drop)).toHaveAttribute('data-variant', 'in-progress')
  await expect(blockBay(drop)).toContainText(tv.gate.blockBayLabel)
  await expect(blockBay(drop).locator('.field-key')).toHaveText(fill(tv.gate.blockBay, { block: 'F5', bay: 31 }))
  await expect(drop).not.toContainText(tv.approvedNote)
  await expect(drop).not.toContainText(gt.statuses.APPROVED)

  // Lấy hàng đã gate-in, container đã lên xe: câu chờ ra cổng, không block–bay.
  const onTruck = rowOf(page, 'MAEU 502002 0')
  await expect(onTruck.locator('[data-slot=chip]')).toHaveText([GATED_IN_CHIP])
  await expect(onTruck.locator('[data-slot=on-truck]')).toHaveText(tv.gate.onTruck)
  await expect(blockBay(onTruck)).toHaveCount(0)

  // Đã gate-out: chip success, thời gian trong cảng, không "Bị giữ" dù máy chủ báo.
  const out = rowOf(page, 'MSCU 503003 0')
  await expect(out.locator('[data-slot=chip]')).toHaveText([GATED_OUT_CHIP])
  await expect(gateChip(out)).toHaveAttribute('data-variant', 'success')
  await expect(out.locator('[data-slot=dwell]')).toHaveText(DWELL)
  await expect(out.locator('[data-slot=held-reasons]')).toHaveCount(0)
  await expect(blockBay(out)).toHaveCount(0)

  // Lấy rỗng đã gate-in mà container bị giữ: chip gate và "Bị giữ" kèm từng lý do.
  const held = rowOf(page, 'OOLU 504004 0')
  await expect(held.locator('[data-slot=chip]')).toHaveText([GATED_IN_CHIP, tv.held])
  await expect(held.locator('[data-slot=chip][data-variant=blocked]')).toHaveText(tv.held)
  await expect(held.locator('[data-slot=held-reasons] li')).toHaveText(HELD.held_reasons.map((reason) => reason.message))
  await expect(blockBay(held).locator('.field-key')).toHaveText(fill(tv.gate.blockBay, { block: 'C2', bay: 7 }))
  await context.close()
})

test('trang một lượt: trạng thái gate đọc từ chính lượt xe; dòng "Vào cổng"/"Ra cổng" đủ ngày hoặc "—"; không hiện làn', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  const gateRow = (label: string) => page.locator('[data-slot=visit-rows] > div').filter({ hasText: label })

  // Lượt đã gate-in: `transaction.visit` lồng bên trong để null, màn vẫn hiện block–bay từ `TruckVisitOut`.
  await mockVisit(page, 'LX-000501', () => ({
    json: visitJson(
      'LX-000501',
      { ...GATE_ROWS[0], visit: null },
      {
        status: 'GATED_IN',
        gated_in_at: GATED_IN_AT,
        lane_in: { code: 'IN-3', label: 'Làn vào 3' },
        slot: { block_code: 'F5', bay: 31 },
        // Trường lạ máy chủ không gửi cho Khách hàng: dù có cũng không được hiện.
        plate_no_in: '51C-123.45',
      },
    ),
  }))
  await page.goto('/luot-xe/LX-000501')
  await expect(page.locator('#k3-ma-luot')).toHaveText('LX-000501')
  await expect(page.locator('[data-slot=visit-status] [data-slot=chip]')).toHaveText([GATED_IN_CHIP])
  await expect(blockBay(page).locator('.field-key')).toHaveText(fill(tv.gate.blockBay, { block: 'F5', bay: 31 }))
  await expect(page.getByText(tv.approvedNote, { exact: true })).toHaveCount(0)
  await expect(gateRow(tv.gate.gatedInRow).locator('[data-slot=gated-in-at]')).toHaveText('09:38 26/11/2026')
  await expect(gateRow(tv.gate.gatedOutRow).locator('[data-slot=gated-out-at]')).toHaveText('—')
  await expect(page.getByRole('main')).not.toContainText('IN-3')
  await expect(page.getByRole('main')).not.toContainText('Làn vào 3')
  await expect(page.getByRole('main')).not.toContainText('51C-123.45')

  // Lượt đã gate-out: hai dòng giờ đủ ngày, thời gian trong cảng.
  await mockVisit(page, 'LX-000503', () => ({
    json: visitJson('LX-000503', GATE_ROWS[2], {
      status: 'GATED_OUT',
      gated_in_at: GATED_IN_AT,
      gated_out_at: GATED_OUT_AT,
      lane_in: { code: 'IN-3', label: 'Làn vào 3' },
      lane_out: { code: 'OUT-2', label: 'Làn ra 2' },
    }),
  }))
  await page.goto('/luot-xe/LX-000503')
  await expect(page.locator('#k3-ma-luot')).toHaveText('LX-000503')
  await expect(page.locator('[data-slot=visit-status] [data-slot=chip]')).toHaveText([GATED_OUT_CHIP])
  await expect(page.locator('[data-slot=dwell]')).toHaveText(DWELL)
  await expect(page.locator('[data-slot=held-reasons]')).toHaveCount(0)
  await expect(gateRow(tv.gate.gatedInRow).locator('[data-slot=gated-in-at]')).toHaveText('09:38 26/11/2026')
  await expect(gateRow(tv.gate.gatedOutRow).locator('[data-slot=gated-out-at]')).toHaveText('10:52 26/11/2026')
  await expect(page.getByRole('main')).not.toContainText('OUT-2')
  await expect(page.getByRole('main')).not.toContainText('Làn ra 2')
  await expect(page.getByRole('main')).not.toContainText('Làn vào 3')

  // Lượt chưa tới cổng: chip "Đã duyệt", câu block–bay như cũ, hai dòng giờ là "—".
  await mockVisit(page, 'LX-000457', () => ({ json: visitJson('LX-000457', ROWS[1]) }))
  await page.goto('/luot-xe/LX-000457')
  await expect(page.locator('#k3-ma-luot')).toHaveText('LX-000457')
  await expect(page.locator('[data-slot=visit-status] [data-slot=chip]')).toHaveText([gt.statuses.APPROVED])
  await expect(page.getByText(tv.approvedNote, { exact: true })).toBeVisible()
  await expect(gateRow(tv.gate.gatedInRow).locator('[data-slot=gated-in-at]')).toHaveText('—')
  await expect(gateRow(tv.gate.gatedOutRow).locator('[data-slot=gated-out-at]')).toHaveText('—')
  await context.close()
})

for (const viewport of [PHONE, NARROW]) {
  test(`K3 thẻ ${viewport.width}px: block–bay cỡ lớn trong thẻ, không cuộn ngang`, async ({ browser }) => {
    const { context, page } = await openAs(browser, 'CUSTOMER', { viewport })
    await mockList(page, () => ({ items: GATE_ROWS, count: GATE_ROWS.length }))
    await page.goto('/luot-xe')

    await expect(cards(page)).toHaveCount(GATE_ROWS.length)
    const drop = rowOf(page, 'TGHU 501001 0')
    const value = blockBay(drop).locator('.field-key')
    await expect(value).toHaveText(fill(tv.gate.blockBay, { block: 'F5', bay: 31 }))
    await expect(value).toBeVisible()
    await expect(value).toHaveCSS('font-size', '40px')
    // Giá trị nằm gọn trong thẻ.
    const card = await drop.boundingBox()
    const box = await value.boundingBox()
    expect(box && card && box.x + box.width <= card.x + card.width).toBe(true)
    await expect(rowOf(page, 'MSCU 503003 0').locator('[data-slot=dwell]')).toHaveText(DWELL)
    expect(await horizontalOverflow(page)).toBe(0)
    await context.close()
  })
}

test('K3 cùng ngày: giờ máy chủ cùng ngày với giờ vào cổng thì chip chỉ có giờ ("Đã gate-in · 09:38")', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'CUSTOMER')
  // 11:00 26/11/2026 giờ Việt Nam, cùng ngày với GATED_IN_AT (09:38 26/11).
  await mockServerNow(page, '2026-11-26T04:00:00Z')
  await mockList(page, () => ({ items: GATE_ROWS, count: GATE_ROWS.length }))
  await page.goto('/luot-xe')

  const drop = rowOf(page, 'TGHU 501001 0')
  await expect(gateChip(drop)).toHaveText(fill(tv.gate.gatedInAt, { time: '09:38' }))
  await expect(gateChip(rowOf(page, 'MSCU 503003 0'))).toHaveText(fill(tv.gate.gatedOutAt, { time: '10:52' }))
  await context.close()
})
