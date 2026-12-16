import { randomInt, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request, type Route } from '@playwright/test'

import { containerCheckDigit } from '../src/lib/container-number.ts'
import { selectGateLane } from './gate-lane.ts'
import { fillReason, reasonChoice, reasonText } from './reason.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 3.2 phần B: G1 · Chờ duyệt (/cho-duyet) và hồ sơ (/cho-duyet/<id>) của GATE trên
// điện thoại (390×844), mục "Chờ duyệt (n)" của menu toàn màn, component hiện trường dùng chung. Story
// 3.2 phần C (cuối file): GATE trên máy tính (1280×800) dùng top bar có nav-pill, G1 là bảng, hồ sơ có
// hàng nút trong trang; đổi cỡ cửa sổ giữ lý do đang gõ; Lái RTG ở 1280px cũng dùng top bar (R1 máy tính).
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
    mainNav: string
    fieldMenu: { open: string; title: string; nav: string; withCount: string }
  }
  x1: { forbidden: { heading: string }; notFound: { heading: string } }
  gateTransactions: {
    kinds: LabelMap
    cargoKinds: LabelMap
    retry: string
    form: { documentNo: LabelMap; expectedDate: string }
    columns: LabelMap
    approval: {
      listLabel: string
      error: string
      empty: string
      held: string
      approved: string
      rejected: string
      expectedDate: string
      partial: string
      columns: LabelMap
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
  // GATE đăng nhập ở điện thoại vào trang chọn làn trước (story 5.1 phần B); sessionOf chọn làn qua API
  // (e2e/gate-lane.ts) nên phiên đã lưu vào thẳng G1.
  GATE: { username: 'e2e-vao-thang', home: '/chon-lan', viewport: PHONE },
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
  await page.goto(loginPath(role))
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(SESSIONS[role].username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
  // Phiên GATE mang sẵn làn (e2e/gate-lane.ts): mở ở khung hẹp thì không bị chuyển về /chon-lan.
  // Chờ trang /chon-lan tải xong rồi đóng trước khi chọn làn: mỗi request thường lưu lại cả phiên (mốc
  // hoạt động, SessionActivityMiddleware), request của trang còn dở mà lưu sau POST thì mất làn vừa chọn.
  if (role === 'GATE') {
    await page.waitForLoadState('networkidle')
    await page.close()
    await selectGateLane(context)
  }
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
  container_condition: { customs_status: string; held: boolean; held_reasons: { code: string; message: string }[] }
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
    container_condition: { customs_status: 'CLEARED', held: false, held_reasons: [] },
    decided_at: null,
    decided_by: null,
    created_at: '2026-11-26T02:00:00Z',
    ...extra,
  }
}

const HELD = {
  customs_status: 'NOT_CLEARED',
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
const reasonSelect = (page: Page) => reasonChoice(page)
const reasonInput = (page: Page) => reasonText(page)
const bar = (page: Page) => page.locator('[data-slot=field-action-bar]')
const decisionBanner = (page: Page) => page.locator('[data-slot=banner][data-decision]')
const processedBanner = (page: Page) => page.locator('[data-slot=banner][data-processed]')
const backToList = (page: Page) => page.getByRole('link', { name: detailText.backToList, exact: true })
const menuButton = (page: Page) => page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })
// Mục điều hướng của GATE trên điện thoại nằm trên header, cạnh tên vai trò (không trong menu).
const menuNav = (page: Page) =>
  page.getByRole('banner').getByRole('navigation', { name: common.shell.fieldMenu.nav })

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

test('header GATE điện thoại: "Chờ duyệt (n)" cạnh tên vai trò, mang aria-current, n tự giảm trong ≤ 5 giây; chưa có số thì chỉ "Chờ duyệt"; nút "Cài đặt" bánh răng mở menu; Lái RTG không có mục', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  let count = 3
  await mockList(page, () => ({ items: [], count: 0 }), () => count)
  await page.goto('/cho-duyet')
  await expect(heading(page)).toHaveText(screens['cho-duyet'])

  // Bốn mục trên header: "Vào cổng" (G2 của làn IN, story 5.4 phần B), "Chờ duyệt (n)", "Đã xử lý" (story
  // 3.2 phần D, e2e/da-xu-ly.spec.ts) và "Container" (G5, story 3.4 phần B, e2e/tra-cuu-container.spec.ts).
  await expect(menuNav(page).getByRole('link')).toHaveText([screens['vao-cong'], /^Chờ duyệt/, screens['da-xu-ly'], screens['tra-cuu-container']])
  const item = menuNav(page).getByRole('link').nth(1)
  await expect(item).toHaveText(fill(common.shell.fieldMenu.withCount, { label: screens['cho-duyet'], count: 3 }))
  await expect(item).toHaveAttribute('aria-current', 'page')
  expect((await item.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(48)

  // GATE khác duyệt một giao dịch: số trên header giảm trong ≤ 5 giây (poll 3 giây).
  count = 2
  await expect(item).toHaveText(fill(common.shell.fieldMenu.withCount, { label: screens['cho-duyet'], count: 2 }), {
    timeout: 5_000,
  })

  // Nút "Cài đặt" (biểu tượng, tên đọc "Cài đặt", 48px) mở menu toàn màn không có mục điều hướng.
  const settings = menuButton(page)
  const box = await settings.boundingBox()
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(48)
  expect(box?.width ?? 0).toBeGreaterThanOrEqual(48)
  await settings.click()
  const dialog = page.getByRole('dialog', { name: common.shell.fieldMenu.title })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('navigation')).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(settings).toBeFocused()

  // Ở hồ sơ (trang con) mục vẫn đang chọn; bấm mục thì về danh sách.
  await mockDetail(page, 77, () => transactionJson(77))
  await page.goto('/cho-duyet/77')
  await expect(heading(page)).toHaveText(screens['ho-so-giao-dich'])
  await expect(item).toHaveAttribute('aria-current', 'page')
  await item.click()
  await expect(page).toHaveURL(LIST_URL)
  await context.close()

  // Chưa có số (yêu cầu đếm chưa trả lời): chỉ "Chờ duyệt".
  const slow = await openAs(browser, 'GATE')
  await slow.page.route(
    (url) => isCount(url),
    () => new Promise<void>(() => {}),
  )
  await slow.page.goto('/cho-duyet')
  // Làn IN: "Vào cổng" đứng trước (story 5.8 phần B); mục chờ duyệt chỉ có chữ, chưa có số.
  const pendingItem = menuNav(slow.page).getByRole('link', { name: new RegExp(`^${screens['cho-duyet']}`) })
  await expect(pendingItem).toHaveText(screens['cho-duyet'])
  await slow.context.close()

  // Lái RTG: header không có mục điều hướng; menu vẫn mở được.
  const rtg = await openAs(browser, 'RTG_OPERATOR')
  await rtg.page.goto('/cabin')
  await expect(menuNav(rtg.page)).toHaveCount(0)
  await menuButton(rtg.page).click()
  await expect(rtg.page.getByRole('dialog', { name: common.shell.fieldMenu.title })).toBeVisible()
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
  await expect(reasonSelect(page)).toBeFocused()
  await expect(page.getByLabel(`${common.reasonField.label} ${common.form.required}`, { exact: true })).toBeVisible()
  await expect(approveButton(page)).toHaveCount(0)
  await expect(submitReject(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(page.getByText(common.reasonField.missing, { exact: true })).toBeVisible()
  await expect(submitReject(page)).toHaveAccessibleDescription(common.reasonField.missing)
  await submitReject(page).click({ force: true })
  await fillReason(page, '   ')
  await reasonInput(page).press('Enter')
  await page.waitForTimeout(1_000)
  expect(decisions).toHaveLength(0)

  // "Hủy": về "Duyệt" / "Từ chối", focus về "Từ chối".
  await cancelButton(page).click()
  await expect(reasonSelect(page)).toHaveCount(0)
  await expect(rejectButton(page)).toBeFocused()
  await expect(approveButton(page)).toBeVisible()

  const reason = 'Lệnh trả rỗng không khớp hãng tàu'
  await rejectButton(page).click()
  await fillReason(page, reason)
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
  await fillReason(page, 'Sai số chứng từ')
  await submitReject(page).click()
  await expect(page.locator('#g1-ly-do-khac-loi')).toHaveText(REASON_REQUIRED.fields.reason[0])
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
  await fillReason(page, 'Sai số lệnh')
  await submitReject(page).click()
  const alert = page.locator('#g1-loi')
  await expect(alert.getByRole('button', { name: gt.retry, exact: true })).toBeVisible()

  // Sửa lý do: bỏ "Thử lại" (lý do cũ), lần gửi sau mang key mới và lý do mới.
  await fillReason(page, 'Sai số lệnh trả rỗng')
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

test('lỗi tải lần đầu: câu lỗi của G1 kèm câu của máy chủ và "Thử lại"; thử lại thành công thì hiện thẻ', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  let fail = true
  await page.route(isList, (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const url = new URL(route.request().url())
    if (isCount(url)) return route.fulfill({ json: { items: [], count: 1 } })
    if (fail) return route.fulfill({ status: 500, json: SERVER_ERROR })
    return route.fulfill({ json: { items: [transactionJson(31)], count: 1 } })
  })
  await page.goto('/cho-duyet')
  const alert = page.getByRole('alert').filter({ hasText: approval.error })
  await expect(alert).toBeVisible()
  await expect(alert).toContainText(SERVER_ERROR.message)

  fail = false
  await alert.getByRole('button', { name: gt.retry, exact: true }).click()
  await expect(cards(page)).toHaveCount(1)
  await expect(alert).toHaveCount(0)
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
    // Đo sau khi font web đã nạp: mỗi lần goto là nạp lại trang, máy bận thì Inter về muộn; lúc đổi từ
    // font dự phòng, một dòng chứng từ ở 360px xuống hai dòng (+24px) sau khi ô lý do đã được cuộn lên
    // trên thanh đáy, đẩy ô xuống dưới thanh.
    await page.evaluate('document.fonts.ready.then(() => true)')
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
    await expect(reasonSelect(page)).toBeFocused()
    expect(await horizontalOverflow(page), `cuộn ngang khi mở ô lý do, ${label}`).toBe(0)
    expect((await submitReject(page).boundingBox())!.height).toBeGreaterThanOrEqual(56)
    expect((await cancelButton(page).boundingBox())!.height).toBeGreaterThanOrEqual(48)
    // "Khác": ô chữ hiện thêm dưới danh sách, khối cao nhất.
    await fillReason(page, 'Seal không khớp hồ sơ')
    const smallest = await smallestText(page)
    expect(smallest.size, `chữ nhỏ nhất khi mở ô lý do, ${label}: "${smallest.text}"`).toBeGreaterThanOrEqual(15)
    if (!landscape) {
      // Thanh đáy cao lên khi mở ô lý do rồi trang mới cuộn lại theo (scroll-padding-bottom): chờ ổn định.
      // Sai số dưới 1px do làm tròn vị trí (chữ 15px, line-height lẻ).
      await expect
        .poll(async () => {
          const inputBox = (await reasonInput(page).boundingBox())!
          const barBox = (await bar(page).boundingBox())!
          return inputBox.y + inputBox.height - barBox.y
        }, { message: `ô lý do nằm dưới thanh đáy, ${label}` })
        .toBeLessThanOrEqual(1)
    }
  }
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Máy tính (story 3.2 phần C): GATE từ 1024px dùng top bar có nav-pill, G1 là bảng, hồ sơ có hàng
// nút cỡ app trong trang (không thanh đáy cố định). Lái RTG từ 1024px cũng dùng top bar (R1 máy tính,
// e2e/cabin.spec.ts).
// ---------------------------------------------------------------------------------------

const WIDE = { width: 1280, height: 800 }
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const pendingTable = (page: Page) => page.getByRole('region', { name: approval.listLabel })
const tableRows = (page: Page) => pendingTable(page).locator('tbody tr:not([data-slot=skeleton-row])')
const rowOf = (page: Page, display: string) =>
  tableRows(page).filter({ has: page.locator('[data-slot=container-number]', { hasText: display }) })
const dossierActions = (page: Page) => page.locator('[data-slot=field-action-row]')

/** Khung máy tính: không có nút "Menu" và thanh đáy hiện trường; mọi nút đang hiện trong <main> cao
 *  tối đa cỡ app (44px), không có nút hiện trường 48–56px. */
async function expectDesktopFrame(page: Page, label: string) {
  await expect(menuButton(page), label).toHaveCount(0)
  await expect(bar(page), label).toHaveCount(0)
  const heights = await page.evaluate<number[]>(`[...document.querySelectorAll('main button')]
    .map((button) => button.getBoundingClientRect())
    .filter((box) => box.width > 0 && box.height > 0)
    .map((box) => box.height)`)
  for (const height of heights) expect(height, `nút trong <main>, ${label}`).toBeLessThanOrEqual(44)
}

test('máy tính 1280×800: top bar có nav-pill "Chờ duyệt (n)", không có "Menu"; G1 là bảng loại, container (link), doanh nghiệp, ngày, điều kiện, đăng ký lúc; n tự giảm', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE', WIDE)
  let count = 3
  const items = [
    transactionJson(21, { created_at: '2026-11-26T01:00:00Z', container_condition: HELD, kind: 'IMPORT_PICKUP' }),
    transactionJson(22, {
      created_at: '2026-11-26T02:30:00Z',
      company: { id: 2, name: 'Doanh nghiệp giả lập B' },
      container_number: 'MSCU1234565',
      container_number_display: 'MSCU 123456 5',
    }),
  ]
  await mockList(page, () => ({ items, count: 5 }), () => count)
  // Giữ yêu cầu đếm lại (route đăng ký sau được xét trước): chưa có số thì nav-pill chỉ "Chờ duyệt".
  let releaseCount = () => {}
  const countHeld = new Promise<void>((resolve) => {
    releaseCount = resolve
  })
  await page.route(isCount, async (route) => {
    await countHeld
    return route.fallback()
  })
  await page.goto('/cho-duyet')
  await expect(heading(page)).toHaveText(screens['cho-duyet'])
  await expect(heading(page)).toHaveCSS('font-size', '28px')

  // Top bar: nav-pill "Chờ duyệt (n)" đang chọn; không có ô tìm container, không có "Menu".
  // Năm nav-pill (phiên đang trực làn IN): "Vào cổng" (G2), "Import cờ hải quan" (G6), "Chờ duyệt
  // (n)", "Đã xử lý" (story 3.2 phần D), "Container" (G5, story 3.4 phần B). Số gắn với mục "Chờ duyệt", không theo vị trí.
  const pills = mainNav(page).getByRole('link')
  await expect(pills).toHaveText([
    screens['vao-cong'],
    screens['import-co-hai-quan'],
    /^Chờ duyệt/,
    screens['da-xu-ly'],
    screens['tra-cuu-container'],
  ])
  const pill = pills.nth(2)
  await expect(pills.first()).not.toHaveAttribute('aria-current', 'page')
  await expect(tableRows(page)).toHaveCount(2)
  await expect(pill).toHaveText(screens['cho-duyet'])
  releaseCount()
  await expect(pill).toHaveText(fill(common.shell.fieldMenu.withCount, { label: screens['cho-duyet'], count: 3 }))
  await expect(pill).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('banner').getByRole('searchbox')).toHaveCount(0)
  await expect(page.getByRole('list', { name: approval.listLabel })).toHaveCount(0)

  // Bảng: thứ tự máy chủ trả (cũ trước), cột "Đăng ký lúc" mang aria-sort.
  await expect(pendingTable(page).locator('th')).toHaveText([
    gt.columns.kind,
    gt.columns.container,
    detailText.company,
    gt.columns.expectedDate,
    approval.columns.condition,
    approval.columns.createdAt,
  ])
  await expect(pendingTable(page).locator('th').last()).toHaveAttribute('aria-sort', 'ascending')
  await expect(tableRows(page)).toHaveCount(2)
  const first = tableRows(page).first().locator('td')
  await expect(first).toHaveText([
    gt.kinds.IMPORT_PICKUP,
    'TCXU 075954 3',
    'Doanh nghiệp giả lập A',
    '27/11/2026',
    approval.held,
    // 01:00 UTC là 08:00 giờ Việt Nam.
    '08:00 26/11',
  ])
  await expect(first.nth(4).locator('[data-slot=chip][data-variant=blocked]')).toHaveCount(1)
  await expect(tableRows(page).nth(1).locator('[data-slot=chip][data-variant=success]')).toHaveText(detailText.eligible)
  // "Đang hiện n/m" khi máy chủ còn giao dịch ngoài giới hạn.
  await expect(page.getByText(fill(approval.partial, { shown: 2, count: 5 }), { exact: true })).toBeVisible()
  await expectDesktopFrame(page, 'danh sách')
  const link = rowOf(page, 'TCXU 075954 3').getByRole('link')
  await expect(link).toHaveAttribute('href', '/cho-duyet/21')
  expect(await horizontalOverflow(page)).toBe(0)
  // Khung `page` ở 1440px: <main> rộng đúng 1240px nội dung cộng lề 24px hai bên.
  await page.setViewportSize({ width: 1440, height: 800 })
  await expect.poll(async () => (await page.getByRole('main').boundingBox())?.width).toBe(1240 + 2 * 24)
  await page.setViewportSize(WIDE)

  // GATE khác duyệt: số của nav-pill giảm trong ≤ 5 giây.
  count = 2
  await expect(pill).toHaveText(fill(common.shell.fieldMenu.withCount, { label: screens['cho-duyet'], count: 2 }), {
    timeout: 5_000,
  })

  // Hồ sơ: mục vẫn đang chọn.
  await mockDetail(page, 21, () => transactionJson(21, { container_condition: HELD }))
  await link.click()
  await expect(page).toHaveURL(/\/cho-duyet\/21$/)
  await expect(heading(page)).toHaveText(screens['ho-so-giao-dich'])
  await expect(pill).toHaveAttribute('aria-current', 'page')
  await context.close()

  // Trống: câu trống, không có bảng.
  const empty = await openAs(browser, 'GATE', WIDE)
  await mockList(empty.page, () => ({ items: [], count: 0 }))
  await empty.page.goto('/cho-duyet')
  await expect(empty.page.getByText(approval.empty, { exact: true })).toBeVisible()
  await expect(pendingTable(empty.page)).toHaveCount(0)
  await empty.context.close()
})

test('máy tính, API thật: bấm số container mở hồ sơ, "Duyệt" ở hàng nút trong trang (44px, không thanh đáy) thì về bảng với dải "Đã duyệt GD-… Mã lượt LX-…", dòng biến mất', async ({
  browser,
}) => {
  const created = await createTransaction(browser)
  const { context, page } = await openAs(browser, 'GATE', WIDE)
  await page.goto('/cho-duyet')
  const row = rowOf(page, created.container_number_display)
  await expect(row).toHaveCount(1)
  await row.getByRole('link').click()
  await expect(page).toHaveURL(new RegExp(`/cho-duyet/${created.id}$`))
  await expect(page.locator('#g1-container')).toHaveText(created.container_number_display)
  const line = page.locator('[data-slot=documents] [data-field=line] dd')
  await expect(line).toHaveText('MSC')
  await expect(line).toHaveCSS('font-size', '14px')

  // Hàng nút trong luồng trang: "Duyệt" (chính) rồi "Từ chối" (phụ), cao 44px, ngay dưới nội dung.
  await expect(dossierActions(page).getByRole('button')).toHaveText([detailText.approve, detailText.reject])
  await expectDesktopFrame(page, 'hồ sơ')
  expect((await approveButton(page).boundingBox())!.height).toBe(44)
  const lastRow = (await page.locator('[data-slot=documents] > div').last().boundingBox())!
  const actionsBox = (await dossierActions(page).boundingBox())!
  expect(actionsBox.y).toBeGreaterThanOrEqual(lastRow.y + lastRow.height)

  await approveButton(page).click()
  await expect(page).toHaveURL(LIST_URL)
  const approved = await readTransaction(context, created.id)
  expect(approved.status).toBe('APPROVED')
  await expect(decisionBanner(page)).toHaveText(
    fill(approval.approved, { code: approved.code!, truckVisit: approved.truck_visit_code! }),
  )
  await expect(rowOf(page, created.container_number_display)).toHaveCount(0)

  // Mở lại hồ sơ đã duyệt: dải "đã được xử lý", không có hàng nút, có link về danh sách.
  await page.goto(`/cho-duyet/${created.id}`)
  await expect(processedBanner(page)).toHaveText(fill(detailText.processedApproved, { code: approved.code! }))
  await expect(dossierActions(page)).toHaveCount(0)
  await expect(approveButton(page)).toHaveCount(0)
  await expect(backToList(page)).toBeVisible()
  await context.close()
})

test('máy tính: "Từ chối" mở ô lý do trong trang (focus), "Gửi từ chối" aria-disabled kèm "Cần lý do để lưu"; 422 dưới ô; "Hủy" trả focus; lỗi mạng khi duyệt thì khối lỗi + "Thử lại" cùng key', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE', WIDE)
  await mockDetail(page, 990320, () => transactionJson(990320))
  await mockList(page, () => ({ items: [], count: 0 }))
  const decisions = watchDecisions(page)
  const keys: string[] = []
  await page.route(
    (url) => url.pathname === '/api/gate-transactions/990320/reject',
    (route) => route.fulfill({ status: 422, json: REASON_REQUIRED }),
  )
  await page.route(
    (url) => url.pathname === '/api/gate-transactions/990320/approve',
    (route: Route) => {
      keys.push(route.request().headers()['idempotency-key'] ?? '')
      if (keys.length === 1) return route.abort()
      return route.fulfill({
        json: transactionJson(990320, { status: 'APPROVED', code: 'GD-000321', truck_visit_code: 'LX-000654' }),
      })
    },
  )
  await page.goto('/cho-duyet/990320')

  await rejectButton(page).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(reasonSelect(page)).toBeFocused()
  // Ô lý do cỡ mặc định (44px); hàng nút đổi sang "Gửi từ chối" (chính) và "Hủy" (phụ).
  expect((await reasonSelect(page).boundingBox())!.height).toBe(44)
  await expect(dossierActions(page).getByRole('button')).toHaveText([detailText.submitReject, detailText.cancel])
  await expect(submitReject(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(submitReject(page)).toHaveAccessibleDescription(common.reasonField.missing)
  await expect(dossierActions(page).getByText(common.reasonField.missing, { exact: true })).toBeVisible()
  await expectDesktopFrame(page, 'ô lý do')
  await submitReject(page).click({ force: true })
  // Chọn "Khác" mà chưa gõ gì: Enter trong ô chữ cũng không gửi.
  await fillReason(page, '')
  await reasonInput(page).press('Enter')
  await page.waitForTimeout(500)
  expect(decisions).toHaveLength(0)

  await fillReason(page, 'Sai số chứng từ')
  await expect(submitReject(page)).not.toHaveAttribute('aria-disabled', 'true')
  await submitReject(page).click()
  await expect(page.locator('#g1-ly-do-khac-loi')).toHaveText(REASON_REQUIRED.fields.reason[0])
  await expect(reasonInput(page)).toHaveAttribute('aria-invalid', 'true')

  await cancelButton(page).click()
  await expect(reasonSelect(page)).toHaveCount(0)
  await expect(rejectButton(page)).toBeFocused()

  await approveButton(page).click()
  const alert = page.locator('#g1-loi')
  await expect(alert).toBeFocused()
  await alert.getByRole('button', { name: gt.retry, exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(decisionBanner(page)).toHaveText(fill(approval.approved, { code: 'GD-000321', truckVisit: 'LX-000654' }))
  expect(keys).toHaveLength(2)
  expect(new Set(keys).size).toBe(1)
  await context.close()
})

test('máy tính: 409 khi duyệt thì hồ sơ đọc lại, hiện "đã được xử lý", ẩn hàng nút, focus link về danh sách', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE', WIDE)
  let decided = false
  await mockDetail(page, 990321, () =>
    decided
      ? transactionJson(990321, { status: 'APPROVED', code: 'GD-000777', truck_visit_code: 'LX-000778' })
      : transactionJson(990321),
  )
  await mockList(page, () => ({ items: [], count: 0 }))
  await page.route(
    (url) => url.pathname === '/api/gate-transactions/990321/approve',
    (route) => {
      decided = true
      return route.fulfill({
        status: 409,
        json: { code: 'INVALID_TRANSITION', message: 'Trạng thái hiện tại không cho phép thao tác này.', fields: {} },
      })
    },
  )
  await page.goto('/cho-duyet/990321')
  await approveButton(page).click()
  await expect(processedBanner(page)).toHaveText(fill(detailText.processedApproved, { code: 'GD-000777' }))
  await expect(dossierActions(page)).toHaveCount(0)
  await expect(backToList(page)).toBeFocused()
  await expect(page.locator('#g1-loi')).toHaveCount(0)
  await context.close()
})

test('đổi cỡ: đang gõ lý do ở hồ sơ 1280px, thu cửa sổ xuống 800px thì sang khung hiện trường, lý do còn nguyên; mở lại 1280px vẫn còn', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE', WIDE)
  await mockDetail(page, 990322, () => transactionJson(990322))
  await mockList(page, () => ({ items: [], count: 0 }))
  await page.goto('/cho-duyet/990322')
  await rejectButton(page).click()
  const reason = 'Lệnh trả rỗng không khớp hãng tàu'
  await fillReason(page, reason)
  await expect(mainNav(page)).toBeVisible()

  await expect(reasonInput(page)).toBeFocused()

  await page.setViewportSize({ width: 800, height: 800 })
  await expect(menuButton(page)).toBeVisible()
  await expect(mainNav(page)).toHaveCount(0)
  await expect(bar(page)).toHaveCSS('position', 'fixed')
  await expect(reasonInput(page)).toHaveValue(reason)
  // Nội dung hồ sơ không bị gỡ: ô lý do vẫn giữ focus.
  await expect(reasonInput(page)).toBeFocused()
  await expect(submitReject(page)).not.toHaveAttribute('aria-disabled', 'true')
  expect((await submitReject(page).boundingBox())!.height).toBeGreaterThanOrEqual(56)

  await page.setViewportSize(WIDE)
  await expect(menuButton(page)).toHaveCount(0)
  await expect(mainNav(page)).toBeVisible()
  await expect(reasonInput(page)).toHaveValue(reason)
  await expect(reasonInput(page)).toBeFocused()
  await expect(dossierActions(page).getByRole('button')).toHaveText([detailText.submitReject, detailText.cancel])
  await context.close()
})

test('Lái RTG ở 1280px dùng top bar (R1 máy tính): nav-pill một mục "Cabin RTG", không có nút "Cài đặt"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'RTG_OPERATOR', WIDE)
  await page.goto('/cabin')
  await expect(heading(page)).toHaveText(screens.cabin)
  await expect(mainNav(page).getByRole('link')).toHaveText([screens.cabin])
  await expect(menuButton(page)).toHaveCount(0)
  await context.close()
})
