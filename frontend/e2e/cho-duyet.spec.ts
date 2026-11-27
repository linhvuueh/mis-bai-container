import { randomInt, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request, type Route } from '@playwright/test'

import { containerCheckDigit } from '../src/lib/container-number.ts'

// I/O Matrix story 3.2 phần B: G1 · Chờ duyệt (/cho-duyet) và hồ sơ (/cho-duyet/<id>) của GATE trên
// điện thoại (390×844), mục "Chờ duyệt (n)" của menu toàn màn, component hiện trường dùng chung.
//
// - Luồng API thật: `e2e-khach-hang` đăng ký hạ rỗng qua API (số mã chủ `EZG`, sê-ri ngẫu nhiên, đúng
//   chữ số kiểm tra); `e2e-vao-thang` (GATE) duyệt, từ chối, và hai trang của GATE cùng mở một hồ sơ
//   (409). API không xóa được giao dịch: `scripts/check.sh e2e` chạy `manage.py
//   reset_e2e_gate_transactions` trước và sau Playwright (dọn cả giao dịch do GATE e2e quyết).
// - Danh sách nhiều doanh nghiệp, trống, số của menu, lỗi 422/mạng và bố cục dùng API giả bằng
//   page.route: danh sách chờ duyệt thật của CSDL dev có thể có giao dịch seed hoặc của test khác.
//
// Các test chạy nối tiếp; mỗi vai trò đăng nhập một lần (`sessionOf`). Chữ giao diện đọc từ file
// dịch; câu của máy chủ ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  reasonField: { label: string; missing: string }
  shell: {
    screens: LabelMap
    fieldMenu: { open: string; title: string; nav: string; withCount: string }
  }
  x1: { forbidden: { heading: string }; notFound: { heading: string } }
  gateTransactions: {
    kinds: LabelMap
    cargoKinds: LabelMap
    retry: string
    form: { documentNo: LabelMap; expectedDate: string }
    approval: {
      listLabel: string
      empty: string
      held: string
      approved: string
      rejected: string
      expectedDate: string
      detail: LabelMap
    }
  }
}
const gt = common.gateTransactions
const approval = gt.approval
const detailText = approval.detail
const screens = common.shell.screens

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const PHONE = { width: 390, height: 844 }
const DESKTOP = { width: 1440, height: 900 }
const LIST_URL = /\/cho-duyet$/
const HOUR = 3_600_000

type RoleKey = 'CUSTOMER' | 'GATE' | 'RTG_OPERATOR'
const SESSIONS: Record<RoleKey, { username: string; home: string; viewport: { width: number; height: number } }> = {
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich', viewport: DESKTOP },
  GATE: { username: 'e2e-vao-thang', home: '/cho-duyet', viewport: PHONE },
  RTG_OPERATOR: { username: 'e2e-rtg', home: '/cabin', viewport: PHONE },
}

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

/** Câu lỗi 5xx giả. */
const SERVER_ERROR = { code: 'SERVER_ERROR', message: 'Máy chủ gặp lỗi. Thử lại sau.', fields: {} }
/** Câu 422 thiếu lý do (mis/common/rules/reason.py). */
const REASON_REQUIRED = {
  code: 'REASON_REQUIRED',
  message: 'Cần nhập lý do.',
  fields: { reason: ['Cần nhập lý do.'] },
}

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
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(SESSIONS[role].username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`))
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

async function csrfHeaders(context: BrowserContext): Promise<Record<string, string>> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  return { 'X-CSRFToken': token! }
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
  code: string | null
  truck_visit_code: string | null
  reject_reason: string | null
  container_number: string
  container_number_display: string
  container_condition: { held: boolean; held_reasons: { code: string; message: string }[] }
}

/** Khách hàng e2e đăng ký một giao dịch hạ rỗng thật qua API. */
async function createTransaction(browser: Browser): Promise<TransactionJson> {
  const { context } = await openAs(browser, 'CUSTOMER')
  const number = randomEzgNumber()
  const response = await context.request.post('/api/gate-transactions', {
    headers: { ...(await csrfHeaders(context)), 'Idempotency-Key': randomUUID() },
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
  const created = (await response.json()) as TransactionJson
  await context.close()
  return created
}

async function readTransaction(context: BrowserContext, id: number): Promise<TransactionJson> {
  const response = await context.request.get(`/api/gate-transactions/${id}`)
  expect(response.status(), `GET /api/gate-transactions/${id}`).toBe(200)
  return (await response.json()) as TransactionJson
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
    company: { id: 1, name: 'Doanh nghiệp giả lập A' },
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
    line: 'MSC',
    expected_date: '2026-11-27',
    truck_visit_code: null,
    reject_reason: null,
    container_condition: { held: false, held_reasons: [] },
    decided_at: null,
    created_at: '2026-11-26T02:00:00Z',
    ...extra,
  }
}

const HELD = {
  held: true,
  held_reasons: [
    { code: 'CUSTOMS_NOT_CLEARED', message: 'Chưa đủ điều kiện qua khu vực giám sát (cờ hải quan "Chưa đủ").' },
    { code: 'ALERT_OPEN', message: 'Có cảnh báo đang mở: VGM khai khác cân thực tế hơn 5%, chờ Điều độ kiểm tra.' },
  ],
}

/** Hồ sơ đủ trường (hạ hàng xuất, reefer, DG) để kiểm bố cục. */
const FULL = transactionJson(990301, {
  kind: 'EXPORT_DROP',
  cargo_kind: 'RF',
  company: { id: 2, name: 'Công ty Cổ phần Logistics và Vận tải Container Đường Bộ Miền Đông Nam Bộ' },
  container_number: 'MSCU1234565',
  container_number_display: 'MSCU 123456 5',
  vessel_visit: { id: 7, label: 'CMA CGM BELLA / 0FL3RS1MA' },
  booking_no: 'BKG2611-0457',
  declaration_no: '30612345678',
  document_no: null,
  vgm_kg: 24600,
  imdg_class: '3',
  set_temperature_c: -18,
  seal_no: 'VN88412',
  container_condition: HELD,
})

const isList = (url: URL) => url.pathname === '/api/gate-transactions'
const isCount = (url: URL) => isList(url) && url.searchParams.get('limit') === '1'

/** GET danh sách giả: `items` cho danh sách G1, `count` cho số của menu (limit=1). */
async function mockList(page: Page, respond: () => { items: unknown[]; count: number }, count?: () => number) {
  await page.route(isList, (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const url = new URL(route.request().url())
    if (isCount(url)) return route.fulfill({ json: { items: [], count: count ? count() : respond().count } })
    return route.fulfill({ json: respond() })
  })
}

/** GET hồ sơ giả. */
async function mockDetail(page: Page, id: number, respond: () => unknown) {
  await page.route(
    (url) => url.pathname === `/api/gate-transactions/${id}`,
    (route) => (route.request().method() === 'GET' ? route.fulfill({ json: respond() }) : route.fallback()),
  )
}

// ---------------------------------------------------------------------------------------
// Tiện ích trang
// ---------------------------------------------------------------------------------------

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const cards = (page: Page) => page.getByRole('list', { name: approval.listLabel }).getByRole('listitem')
const cardOf = (page: Page, display: string) =>
  page.locator('[data-slot=approval-card]').filter({ has: page.locator('[data-slot=container-number]', { hasText: display }) })
const approveButton = (page: Page) => page.getByRole('button', { name: detailText.approve, exact: true })
const rejectButton = (page: Page) => page.getByRole('button', { name: detailText.reject, exact: true })
const submitReject = (page: Page) => page.getByRole('button', { name: detailText.submitReject, exact: true })
const cancelButton = (page: Page) => page.getByRole('button', { name: detailText.cancel, exact: true })
const reasonInput = (page: Page) => page.locator('#g1-ly-do')
const bar = (page: Page) => page.locator('[data-slot=field-action-bar]')
const decisionBanner = (page: Page) => page.locator('[data-slot=banner][data-decision]')
const processedBanner = (page: Page) => page.locator('[data-slot=banner][data-processed]')
const backToList = (page: Page) => page.getByRole('link', { name: detailText.backToList, exact: true })
const menuButton = (page: Page) => page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })
const menuNav = (page: Page) =>
  page.getByRole('dialog', { name: common.shell.fieldMenu.title }).getByRole('navigation', { name: common.shell.fieldMenu.nav })

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

/** Cỡ chữ nhỏ nhất (px) của các phần tử có chữ đang hiện trong <main> (bỏ chữ chỉ cho trình đọc màn
 *  hình). */
async function smallestText(page: Page): Promise<{ size: number; text: string }> {
  return page.evaluate<{ size: number; text: string }>(`(() => {
    let smallest = { size: Infinity, text: '' }
    for (const element of document.querySelectorAll('main *')) {
      if (element.closest('.sr-only')) continue
      const own = [...element.childNodes].filter((node) => node.nodeType === 3 && node.textContent.trim() !== '')
      if (own.length === 0) continue
      const box = element.getBoundingClientRect()
      if (box.width === 0 || box.height === 0) continue
      const size = parseFloat(getComputedStyle(element).fontSize)
      if (size < smallest.size) smallest = { size, text: own.map((node) => node.textContent.trim()).join(' ') }
    }
    return smallest
  })()`)
}

/** Mọi lần gửi duyệt/từ chối của trang. */
function watchDecisions(page: Page): Request[] {
  const seen: Request[] = []
  page.on('request', (request) => {
    if (request.method() === 'POST' && /\/api\/gate-transactions\/\d+\/(approve|reject)$/.test(new URL(request.url()).pathname)) {
      seen.push(request)
    }
  })
  return seen
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Danh sách, menu
// ---------------------------------------------------------------------------------------

test('G1 danh sách: 3 thẻ PENDING của 2 doanh nghiệp, cũ trước như máy chủ trả; thẻ bị giữ có chip "Bị giữ"; trống thì câu trống', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  let items: unknown[] = [
    transactionJson(11, { created_at: '2026-11-26T01:00:00Z', container_condition: HELD, kind: 'IMPORT_PICKUP' }),
    transactionJson(12, {
      created_at: '2026-11-26T02:00:00Z',
      company: { id: 2, name: 'Doanh nghiệp giả lập B' },
      container_number: 'MSCU1234565',
      container_number_display: 'MSCU 123456 5',
    }),
    transactionJson(13, { created_at: '2026-11-26T03:00:00Z', container_number: 'CSQU3054383', container_number_display: 'CSQU 305438 3' }),
  ]
  await mockList(page, () => ({ items, count: items.length }))
  const listRequest = page.waitForRequest((request) => {
    const url = new URL(request.url())
    return isList(url) && !isCount(url)
  })
  await page.goto('/cho-duyet')
  await expect(heading(page)).toHaveText(screens['cho-duyet'])

  // Máy chủ lọc và xếp: frontend hỏi đúng status, thứ tự cũ trước và giới hạn.
  const query = new URL((await listRequest).url()).searchParams
  expect(query.getAll('status')).toEqual(['PENDING'])
  expect(query.get('ordering')).toBe('created_at')
  expect(query.get('limit')).toBe('200')

  await expect(cards(page)).toHaveCount(3)
  await expect(cards(page).locator('[data-slot=container-number]')).toHaveText(['TCXU 075954 3', 'MSCU 123456 5', 'CSQU 305438 3'])
  const first = cards(page).first()
  await expect(first).toContainText(gt.kinds.IMPORT_PICKUP)
  await expect(first).toContainText('Doanh nghiệp giả lập A')
  await expect(first).toContainText(fill(approval.expectedDate, { date: '27/11/2026' }))
  await expect(first.locator('[data-slot=chip][data-variant=blocked]')).toHaveText(approval.held)
  await expect(cards(page).nth(1)).toContainText('Doanh nghiệp giả lập B')
  await expect(cards(page).nth(1).locator('[data-slot=chip]')).toHaveCount(0)
  // Thẻ là link mở hồ sơ, vùng chạm ≥ 48px.
  const link = first.getByRole('link')
  await expect(link).toHaveAttribute('href', '/cho-duyet/11')
  expect((await link.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(48)
  expect(await horizontalOverflow(page)).toBe(0)

  items = []
  await page.reload()
  await expect(page.getByText(approval.empty, { exact: true })).toBeVisible()
  await expect(page.getByRole('list', { name: approval.listLabel })).toHaveCount(0)
  await context.close()
})

test('menu GATE: "Chờ duyệt (n)" mang aria-current, n tự giảm trong ≤ 5 giây; chưa có số thì chỉ "Chờ duyệt"; bấm mục thì menu đóng; Lái RTG không có mục', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  let count = 3
  await mockList(page, () => ({ items: [], count: 0 }), () => count)
  await page.goto('/cho-duyet')
  await expect(heading(page)).toHaveText(screens['cho-duyet'])

  await menuButton(page).click()
  const item = menuNav(page).getByRole('link')
  await expect(item).toHaveCount(1)
  await expect(item).toHaveText(fill(common.shell.fieldMenu.withCount, { label: screens['cho-duyet'], count: 3 }))
  await expect(item).toHaveAttribute('aria-current', 'page')
  expect((await item.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(48)

  // GATE khác duyệt một giao dịch: số trong menu giảm trong ≤ 5 giây (poll 3 giây).
  count = 2
  await expect(item).toHaveText(fill(common.shell.fieldMenu.withCount, { label: screens['cho-duyet'], count: 2 }), {
    timeout: 5_000,
  })

  // Ở hồ sơ (trang con) mục vẫn đang chọn; bấm mục thì menu đóng và về danh sách.
  await page.keyboard.press('Escape')
  await mockDetail(page, 77, () => transactionJson(77))
  await page.goto('/cho-duyet/77')
  await expect(heading(page)).toHaveText(screens['ho-so-giao-dich'])
  await menuButton(page).click()
  await expect(item).toHaveAttribute('aria-current', 'page')
  await item.click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await context.close()

  // Chưa có số (yêu cầu đếm chưa trả lời): chỉ "Chờ duyệt".
  const slow = await openAs(browser, 'GATE')
  await slow.page.route(
    (url) => isCount(url),
    () => new Promise<void>(() => {}),
  )
  await slow.page.goto('/cho-duyet')
  await menuButton(slow.page).click()
  await expect(menuNav(slow.page).getByRole('link')).toHaveText(screens['cho-duyet'])
  await slow.context.close()

  // Lái RTG: menu toàn màn không có mục điều hướng.
  const rtg = await openAs(browser, 'RTG_OPERATOR')
  await rtg.page.goto('/cabin')
  await menuButton(rtg.page).click()
  await expect(rtg.page.getByRole('dialog', { name: common.shell.fieldMenu.title })).toBeVisible()
  await expect(menuNav(rtg.page)).toHaveCount(0)
  await expect(rtg.page.getByRole('dialog').getByRole('link', { name: screens['cho-duyet'] })).toHaveCount(0)
  await rtg.context.close()
})

// ---------------------------------------------------------------------------------------
// Luồng API thật
// ---------------------------------------------------------------------------------------

test('API thật: Khách hàng đăng ký, GATE mở thẻ thấy đủ chứng từ và điều kiện, bấm "Duyệt" thì về danh sách với dải "Đã duyệt GD-… Mã lượt LX-…", thẻ biến mất; mở lại hồ sơ thì "đã được xử lý"', async ({
  browser,
}) => {
  const created = await createTransaction(browser)
  const { context, page } = await openAs(browser, 'GATE')
  await page.goto('/cho-duyet')
  const card = cardOf(page, created.container_number_display)
  await expect(card).toHaveCount(1)
  await expect(card).toContainText(gt.kinds.EMPTY_DROP)

  await card.click()
  await expect(page).toHaveURL(new RegExp(`/cho-duyet/${created.id}$`))
  await expect(heading(page)).toHaveText(screens['ho-so-giao-dich'])
  await expect(page.locator('#g1-container')).toHaveText(created.container_number_display)
  const documents = page.locator('[data-slot=documents]')
  await expect(documents.locator('[data-field=document_no] dt')).toHaveText(gt.form.documentNo.EMPTY_DROP)
  await expect(documents.locator('[data-field=document_no] dd')).toHaveText(`LTR-${created.container_number.slice(4, 10)}`)
  await expect(documents.locator('[data-field=cargo_kind] dd')).toHaveText(gt.cargoKinds.GP)
  await expect(documents.locator('[data-field=line] dd')).toHaveText('MSC')
  await expect(documents.locator('[data-field=company]')).toHaveCount(1)
  // Chỉ trường có giá trị: hạ rỗng không có booking, VGM, seal, chuyến.
  for (const field of ['booking_no', 'vgm_kg', 'seal_no', 'vessel_visit', 'declaration_no']) {
    await expect(documents.locator(`[data-field=${field}]`)).toHaveCount(0)
  }
  // Điều kiện container (nhánh "Bị giữ" / "Đủ điều kiện" kiểm bằng hồ sơ giả ở test riêng).
  await expect(page.locator('[data-slot=condition] [data-slot=chip]')).toHaveCount(1)
  await expect(approveButton(page)).not.toHaveAttribute('aria-disabled', 'true')

  await approveButton(page).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(decisionBanner(page)).toHaveText(/^Đã duyệt GD-\d{6}\. Mã lượt LX-\d{6}\.$/)
  await expect(decisionBanner(page)).toHaveAttribute('role', 'status')
  await expect(cardOf(page, created.container_number_display)).toHaveCount(0)
  const approved = await readTransaction(context, created.id)
  expect(approved.status).toBe('APPROVED')
  await expect(decisionBanner(page)).toHaveText(
    fill(approval.approved, { code: approved.code!, truckVisit: approved.truck_visit_code! }),
  )
  // Dải không tự ẩn.
  await page.waitForTimeout(4_000)
  await expect(decisionBanner(page)).toBeVisible()

  // Mở thẳng hồ sơ không còn PENDING: dải "đã được xử lý", không có nút, có link về danh sách.
  await page.goto(`/cho-duyet/${created.id}`)
  await expect(processedBanner(page)).toHaveText(fill(detailText.processedApproved, { code: approved.code! }))
  await expect(bar(page)).toHaveCount(0)
  await expect(approveButton(page)).toHaveCount(0)
  await expect(rejectButton(page)).toHaveCount(0)
  await backToList(page).click()
  await expect(page).toHaveURL(LIST_URL)
  // Rời danh sách rồi quay lại: dải cũ không hiện lại.
  await expect(decisionBanner(page)).toHaveCount(0)
  await context.close()
})

test('API thật: "Từ chối" mở ô lý do trong trang (focus), chưa có lý do thì "Gửi từ chối" aria-disabled kèm "Cần lý do để lưu", bấm không gửi; "Hủy" đóng; gửi lý do thì về danh sách với dải "Đã từ chối…"', async ({
  browser,
}) => {
  const created = await createTransaction(browser)
  const { context, page } = await openAs(browser, 'GATE')
  const decisions = watchDecisions(page)
  await page.goto(`/cho-duyet/${created.id}`)
  await expect(approveButton(page)).toBeVisible()

  await rejectButton(page).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(reasonInput(page)).toBeFocused()
  await expect(page.getByLabel(`${common.reasonField.label} ${common.form.required}`, { exact: true })).toBeVisible()
  await expect(approveButton(page)).toHaveCount(0)
  await expect(submitReject(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(page.getByText(common.reasonField.missing, { exact: true })).toBeVisible()
  await expect(submitReject(page)).toHaveAccessibleDescription(common.reasonField.missing)
  await submitReject(page).click({ force: true })
  await reasonInput(page).fill('   ')
  await reasonInput(page).press('Enter')
  await page.waitForTimeout(1_000)
  expect(decisions).toHaveLength(0)

  // "Hủy": về "Duyệt" / "Từ chối", focus về "Từ chối".
  await cancelButton(page).click()
  await expect(reasonInput(page)).toHaveCount(0)
  await expect(rejectButton(page)).toBeFocused()
  await expect(approveButton(page)).toBeVisible()

  const reason = 'Lệnh trả rỗng không khớp hãng tàu'
  await rejectButton(page).click()
  await reasonInput(page).fill(reason)
  await expect(submitReject(page)).not.toHaveAttribute('aria-disabled', 'true')
  await expect(page.getByText(common.reasonField.missing, { exact: true })).toHaveCount(0)
  await submitReject(page).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(decisionBanner(page)).toHaveText(fill(approval.rejected, { container: created.container_number_display }))
  await expect(cardOf(page, created.container_number_display)).toHaveCount(0)
  expect(decisions).toHaveLength(1)
  const rejected = await readTransaction(context, created.id)
  expect(rejected.status).toBe('REJECTED')
  expect(rejected.reject_reason).toBe(reason)

  await page.goto(`/cho-duyet/${created.id}`)
  await expect(processedBanner(page)).toHaveText(fill(detailText.processedRejected, { reason: `${reason}.` }))
  await expect(bar(page)).toHaveCount(0)
  await context.close()
})

test('API thật, hai máy GATE: máy A duyệt trước, máy B bấm "Duyệt" nhận 409 thì hồ sơ đọc lại, hiện "đã được xử lý" với mã của máy A, ẩn thanh đáy; không cấp mã lần hai', async ({
  browser,
}) => {
  const created = await createTransaction(browser)
  const first = await openAs(browser, 'GATE')
  const second = await openAs(browser, 'GATE')
  await first.page.goto(`/cho-duyet/${created.id}`)
  await second.page.goto(`/cho-duyet/${created.id}`)
  await expect(approveButton(first.page)).toBeVisible()
  await expect(approveButton(second.page)).toBeVisible()

  await approveButton(first.page).click()
  await expect(first.page).toHaveURL(LIST_URL)
  const approved = await readTransaction(first.context, created.id)
  expect(approved.code).toMatch(/^GD-\d{6}$/)

  const conflict = second.page.waitForResponse((response) => response.url().endsWith(`/${created.id}/approve`))
  await approveButton(second.page).click()
  expect((await conflict).status()).toBe(409)
  await expect(processedBanner(second.page)).toHaveText(fill(detailText.processedApproved, { code: approved.code! }))
  await expect(bar(second.page)).toHaveCount(0)
  // Đọc lại xong: focus tới link về danh sách (không rơi về <body>), không hiện khối lỗi.
  await expect(backToList(second.page)).toBeFocused()
  await expect(second.page.locator('#g1-loi')).toHaveCount(0)
  await expect(second.page).toHaveURL(new RegExp(`/cho-duyet/${created.id}$`))

  const after = await readTransaction(second.context, created.id)
  expect(after.code).toBe(approved.code)
  expect(after.truck_visit_code).toBe(approved.truck_visit_code)
  await first.context.close()
  await second.context.close()
})

// ---------------------------------------------------------------------------------------
// Lỗi
// ---------------------------------------------------------------------------------------

test('từ chối: 422 của máy chủ hiện dưới ô lý do; lỗi mạng khi duyệt thì khối lỗi kèm "Thử lại" gửi lại cùng key', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  await mockDetail(page, 990310, () => transactionJson(990310))
  await mockList(page, () => ({ items: [], count: 0 }))
  const keys: string[] = []
  let attempt = 0
  await page.route(
    (url) => url.pathname === '/api/gate-transactions/990310/reject',
    (route) => route.fulfill({ status: 422, json: REASON_REQUIRED }),
  )
  await page.route(
    (url) => url.pathname === '/api/gate-transactions/990310/approve',
    (route: Route) => {
      keys.push(route.request().headers()['idempotency-key'] ?? '')
      attempt += 1
      if (attempt === 1) return route.abort()
      if (attempt === 2) return route.fulfill({ status: 503, json: SERVER_ERROR })
      return route.fulfill({
        json: transactionJson(990310, { status: 'APPROVED', code: 'GD-000123', truck_visit_code: 'LX-000456' }),
      })
    },
  )
  await page.goto('/cho-duyet/990310')

  await rejectButton(page).click()
  await reasonInput(page).fill('Sai số chứng từ')
  await submitReject(page).click()
  await expect(page.locator('#g1-ly-do-loi')).toHaveText(REASON_REQUIRED.fields.reason[0])
  await expect(reasonInput(page)).toHaveAttribute('aria-invalid', 'true')
  await cancelButton(page).click()

  await approveButton(page).click()
  const alert = page.locator('#g1-loi')
  await expect(alert).toBeVisible()
  await expect(alert).toBeFocused()
  const retry = alert.getByRole('button', { name: gt.retry, exact: true })
  await retry.click()
  await expect(alert).toContainText(SERVER_ERROR.message)
  // Bấm lại "Duyệt" lúc này cũng là thử lại (cùng key).
  await approveButton(page).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(decisionBanner(page)).toHaveText(fill(approval.approved, { code: 'GD-000123', truckVisit: 'LX-000456' }))
  expect(keys).toHaveLength(3)
  expect(new Set(keys).size).toBe(1)
  await context.close()
})

test('từ chối: lỗi mạng rồi sửa lý do thì lần gửi sau là yêu cầu mới (key mới, lý do mới)', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'GATE')
  await mockDetail(page, 990311, () => transactionJson(990311))
  await mockList(page, () => ({ items: [], count: 0 }))
  const sent: { key: string; reason: string }[] = []
  await page.route(
    (url) => url.pathname === '/api/gate-transactions/990311/reject',
    (route: Route) => {
      const request = route.request()
      sent.push({
        key: request.headers()['idempotency-key'] ?? '',
        reason: (request.postDataJSON() as { reason: string }).reason,
      })
      if (sent.length === 1) return route.abort()
      return route.fulfill({
        json: transactionJson(990311, { status: 'REJECTED', reject_reason: 'Sai số lệnh trả rỗng' }),
      })
    },
  )
  await page.goto('/cho-duyet/990311')

  await rejectButton(page).click()
  await reasonInput(page).fill('Sai số lệnh')
  await submitReject(page).click()
  const alert = page.locator('#g1-loi')
  await expect(alert.getByRole('button', { name: gt.retry, exact: true })).toBeVisible()

  // Sửa lý do: bỏ "Thử lại" (lý do cũ), lần gửi sau mang key mới và lý do mới.
  await reasonInput(page).fill('Sai số lệnh trả rỗng')
  await expect(alert).toHaveCount(0)
  await submitReject(page).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(decisionBanner(page)).toHaveText(fill(approval.rejected, { container: 'TCXU 075954 3' }))
  expect(sent).toHaveLength(2)
  expect(sent[0].reason).toBe('Sai số lệnh')
  expect(sent[1].reason).toBe('Sai số lệnh trả rỗng')
  expect(sent[1].key).not.toBe(sent[0].key)
  await context.close()
})

test('điều kiện container theo máy chủ: bị giữ thì chip "Bị giữ" kèm từng lý do và "Duyệt" vẫn bấm được; không bị giữ thì "Đủ điều kiện"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  await mockDetail(page, 990312, () => transactionJson(990312, { container_condition: HELD }))
  await mockDetail(page, 990313, () => transactionJson(990313))

  await page.goto('/cho-duyet/990312')
  const condition = page.locator('[data-slot=condition]')
  await expect(condition.locator('[data-slot=chip][data-variant=blocked]')).toHaveText(approval.held)
  await expect(condition.locator('li')).toHaveText(HELD.held_reasons.map((reason) => reason.message))
  await expect(condition.locator('[data-slot=chip][data-variant=success]')).toHaveCount(0)
  // FR-04: GATE tự đánh giá, container "Bị giữ" vẫn duyệt được.
  await expect(approveButton(page)).toBeVisible()
  await expect(approveButton(page)).not.toHaveAttribute('aria-disabled', 'true')

  await page.goto('/cho-duyet/990313')
  await expect(condition.locator('[data-slot=chip][data-variant=success]')).toHaveText(detailText.eligible)
  await expect(condition.locator('[data-slot=chip][data-variant=blocked]')).toHaveCount(0)
  await expect(condition.locator('li')).toHaveCount(0)
  await context.close()
})

test('hồ sơ không có: /cho-duyet/999999999 thì câu không tìm thấy kèm link về danh sách; id sai dạng thì X1; Khách hàng mở /cho-duyet thì X1 không có quyền', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  await page.goto('/cho-duyet/999999999')
  await expect(page.getByText(detailText.notFound, { exact: true })).toBeVisible()
  await expect(bar(page)).toHaveCount(0)
  await backToList(page).click()
  await expect(page).toHaveURL(LIST_URL)
  await page.goto('/cho-duyet/abc')
  await expect(heading(page)).toHaveText(common.x1.notFound.heading)
  await context.close()

  const customer = await openAs(browser, 'CUSTOMER')
  const calls: string[] = []
  customer.page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.pathname.startsWith('/api/gate-transactions') && !url.search.includes('limit=1')) calls.push(url.pathname)
  })
  for (const path of ['/cho-duyet', '/cho-duyet/1']) {
    await customer.page.goto(path)
    await expect(heading(customer.page), path).toHaveText(common.x1.forbidden.heading)
  }
  expect(calls).toEqual([])
  await customer.context.close()
})

// ---------------------------------------------------------------------------------------
// Bố cục hiện trường
// ---------------------------------------------------------------------------------------

test('bố cục ở 320, 360×800, 390×844 và xoay ngang 844×390: không cuộn ngang, chữ ≥ 15px, nút ≥ 48px, thanh đáy không che nội dung cuối', async ({
  browser,
}) => {
  test.setTimeout(90_000)
  const { context, page } = await openAs(browser, 'GATE')
  await mockDetail(page, FULL.id, () => FULL)
  await mockList(page, () => ({ items: [FULL, transactionJson(11, { container_condition: HELD })], count: 2 }))

  for (const viewport of [
    { width: 320, height: 640 },
    { width: 360, height: 800 },
    { width: 390, height: 844 },
    { width: 844, height: 390 },
  ]) {
    const label = `${viewport.width}×${viewport.height}`
    const landscape = viewport.width > viewport.height
    await page.setViewportSize(viewport)

    await page.goto('/cho-duyet')
    await expect(cards(page)).toHaveCount(2)
    expect(await horizontalOverflow(page), `cuộn ngang ở danh sách, ${label}`).toBe(0)
    const listText = await smallestText(page)
    expect(listText.size, `chữ nhỏ nhất ở danh sách, ${label}: "${listText.text}"`).toBeGreaterThanOrEqual(15)

    await page.goto(`/cho-duyet/${FULL.id}`)
    await expect(approveButton(page)).toBeVisible()
    expect(await horizontalOverflow(page), `cuộn ngang ở hồ sơ, ${label}`).toBe(0)
    const detail = await smallestText(page)
    expect(detail.size, `chữ nhỏ nhất ở hồ sơ, ${label}: "${detail.text}"`).toBeGreaterThanOrEqual(15)

    const approveBox = (await approveButton(page).boundingBox())!
    const rejectBox = (await rejectButton(page).boundingBox())!
    expect(approveBox.height, `"Duyệt" cao, ${label}`).toBeGreaterThanOrEqual(56)
    expect(rejectBox.height, `"Từ chối" cao, ${label}`).toBeGreaterThanOrEqual(48)
    // "Từ chối" ở trên, "Duyệt" ở dưới cùng, cách nhau ≥ 24px.
    expect(approveBox.y - (rejectBox.y + rejectBox.height), `khoảng cách hai nút, ${label}`).toBeGreaterThanOrEqual(24)

    const lastRow = page.locator('[data-slot=documents] > div').last()
    if (landscape) {
      // Xoay ngang: không còn thanh đáy cố định, nút ở cột phải của nội dung.
      await expect(bar(page)).not.toHaveCSS('position', 'fixed')
      const contentBox = (await lastRow.boundingBox())!
      expect(approveBox.x, `nút ở cột phải, ${label}`).toBeGreaterThanOrEqual(contentBox.x + contentBox.width)
    } else {
      await expect(bar(page)).toHaveCSS('position', 'fixed')
      // Cuộn hết trang: dòng chứng từ cuối nằm trên thanh đáy.
      await page.evaluate('window.scrollTo(0, document.documentElement.scrollHeight)')
      const rowBox = (await lastRow.boundingBox())!
      const barBox = (await bar(page).boundingBox())!
      expect(rowBox.y + rowBox.height, `thanh đáy che dòng cuối, ${label}`).toBeLessThanOrEqual(barBox.y)
      expect(barBox.y + barBox.height, `thanh đáy sát đáy màn, ${label}`).toBeCloseTo(viewport.height, 0)
    }

    // Ô lý do: vẫn không cuộn ngang, nút "Gửi từ chối" và "Hủy" chạm được.
    await rejectButton(page).click()
    await expect(reasonInput(page)).toBeFocused()
    expect(await horizontalOverflow(page), `cuộn ngang khi mở ô lý do, ${label}`).toBe(0)
    expect((await submitReject(page).boundingBox())!.height).toBeGreaterThanOrEqual(56)
    expect((await cancelButton(page).boundingBox())!.height).toBeGreaterThanOrEqual(48)
    const reasonText = await smallestText(page)
    expect(reasonText.size, `chữ nhỏ nhất khi mở ô lý do, ${label}: "${reasonText.text}"`).toBeGreaterThanOrEqual(15)
    if (!landscape) {
      const inputBox = (await reasonInput(page).boundingBox())!
      const barBox = (await bar(page).boundingBox())!
      expect(inputBox.y + inputBox.height, `ô lý do nằm dưới thanh đáy, ${label}`).toBeLessThanOrEqual(barBox.y)
    }
  }
  await context.close()
})
