import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 3.2 phần D: màn "Đã xử lý" (/da-xu-ly) của GATE, mục ngay sau "Chờ duyệt" ở nav-pill
// máy tính và menu toàn màn điện thoại. Mọi dữ liệu giao dịch là API giả bằng page.route: theo yêu cầu
// người dùng, test không ghi giao dịch vào CSDL dev (chỉ đăng nhập bằng tài khoản e2e). Các dòng API
// của I/O Matrix (người xử lý, ẩn với Khách hàng, `mine`, `-decided_at`, 422) có pytest ở
// mis/gate/tests/test_api.py.
//
// Các test chạy nối tiếp; mỗi vai trò đăng nhập một lần (`sessionOf`). Chữ giao diện đọc từ file dịch.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: {
    screens: LabelMap
    mainNav: string
    fieldMenu: { open: string; title: string; nav: string; withCount: string }
  }
  x1: { forbidden: { heading: string } }
  gateTransactions: {
    kinds: LabelMap
    statuses: LabelMap
    columns: LabelMap
    retry: string
    approval: { listLabel: string; approved: string; detail: LabelMap }
    decided: {
      listLabel: string
      empty: string
      emptyMine: string
      partial: string
      error: string
      filter: { label: string; all: string; mine: string }
      columns: LabelMap
      decidedBy: string
      reason: string
    }
  }
}
const gt = common.gateTransactions
const decidedText = gt.decided
const screens = common.shell.screens

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const PHONE = { width: 390, height: 844 }
const WIDE = { width: 1280, height: 800 }
const DECIDED_URL = /\/da-xu-ly$/
const MINE_URL = /\/da-xu-ly\?loc=cua-toi$/

type RoleKey = 'CUSTOMER' | 'GATE'
const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich' },
  // Đăng nhập ở cỡ máy tính: GATE từ 1024px vào G6 (story 3.5 phần B).
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
}

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

/** Câu lỗi 5xx giả. */
const SERVER_ERROR = { code: 'SERVER_ERROR', message: 'Máy chủ gặp lỗi. Thử lại sau.', fields: {} }

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: WIDE })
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

async function openAs(browser: Browser, role: RoleKey, viewport: { width: number; height: number }) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport, storageState: { cookies: saved, origins: [] } })
  return { context, page: await context.newPage() }
}

// ---------------------------------------------------------------------------------------
// Dữ liệu giả
// ---------------------------------------------------------------------------------------

const ME = { id: 41, label: 'Bùi Minh Hải' }
const OTHER = { id: 42, label: 'Trần Thị Ngọc Trâm' }

function transactionJson(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    code: `GD-${String(id).padStart(6, '0')}`,
    kind: 'EMPTY_DROP',
    status: 'APPROVED',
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
    truck_visit_code: `LX-${String(id + 500).padStart(6, '0')}`,
    reject_reason: null,
    container_condition: { customs_status: 'CLEARED', held: false, held_reasons: [] },
    // 03:15 UTC là 10:15 giờ Việt Nam.
    decided_at: '2026-11-28T03:15:00Z',
    decided_by: ME,
    created_at: '2026-11-28T02:00:00Z',
    ...extra,
  }
}

const APPROVED_MINE = transactionJson(31)
const REJECTED_OTHER = transactionJson(32, {
  status: 'REJECTED',
  code: null,
  truck_visit_code: null,
  kind: 'IMPORT_PICKUP',
  company: { id: 2, name: 'Công ty Cổ phần Logistics và Vận tải Container Đường Bộ Miền Đông Nam Bộ' },
  container_number: 'MSCU1234565',
  container_number_display: 'MSCU 123456 5',
  reject_reason: 'Lệnh giao hàng đã hết hạn',
  decided_at: '2026-11-28T02:40:00Z',
  decided_by: OTHER,
})

const isList = (url: URL) => url.pathname === '/api/gate-transactions'
const isCount = (url: URL) => isList(url) && url.searchParams.get('limit') === '1'
const isDecided = (url: URL) => isList(url) && url.searchParams.get('ordering') === '-decided_at'

/** GET danh sách giả: yêu cầu của màn "Đã xử lý" (`ordering=-decided_at`) nhận `respond(url)`; số
 *  "Chờ duyệt (n)" của menu (limit=1) nhận 0; ghi lại query của mọi yêu cầu "Đã xử lý". */
async function mockDecided(page: Page, respond: (url: URL) => { items: unknown[]; count: number }) {
  const seen: URLSearchParams[] = []
  await page.route(isList, (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const url = new URL(route.request().url())
    if (isCount(url)) return route.fulfill({ json: { items: [], count: 0 } })
    if (isDecided(url)) {
      seen.push(url.searchParams)
      return route.fulfill({ json: respond(url) })
    }
    return route.fulfill({ json: { items: [], count: 0 } })
  })
  return seen
}

/** Máy chủ giả: "Của tôi" chỉ trả dòng do ME xử lý. */
const byFilter = (url: URL) =>
  url.searchParams.get('mine') === 'true'
    ? { items: [APPROVED_MINE], count: 1 }
    : { items: [APPROVED_MINE, REJECTED_OTHER], count: 2 }

// ---------------------------------------------------------------------------------------
// Tiện ích trang
// ---------------------------------------------------------------------------------------

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const decidedTable = (page: Page) => page.getByRole('region', { name: decidedText.listLabel })
const tableRows = (page: Page) => decidedTable(page).locator('tbody tr:not([data-slot=skeleton-row])')
const cards = (page: Page) => page.getByRole('list', { name: decidedText.listLabel }).getByRole('listitem')
const filterGroup = (page: Page) => page.getByRole('group', { name: decidedText.filter.label })
const allButton = (page: Page) => filterGroup(page).getByRole('button', { name: decidedText.filter.all, exact: true })
const mineButton = (page: Page) => filterGroup(page).getByRole('button', { name: decidedText.filter.mine, exact: true })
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

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Máy tính
// ---------------------------------------------------------------------------------------

test('máy tính 1280×800: nav-pill "Đã xử lý" đang chọn sau "Chờ duyệt"; bảng đủ cột, mới xử lý trước như máy chủ trả; mã GD/LX khi duyệt, lý do khi từ chối, người xử lý', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE', WIDE)
  const seen = await mockDecided(page, () => ({ items: [APPROVED_MINE, REJECTED_OTHER], count: 5 }))
  await page.goto('/da-xu-ly')
  await expect(heading(page)).toHaveText(screens['da-xu-ly'])
  // Nav-pill (phiên đang trực làn IN): "Vào cổng" (G2), "Import cờ hải quan" (G6, story 3.5
  // phần B), "Chờ duyệt (n)", "Đã xử lý", "Container" (G5, story 3.4 phần B); mục đang chọn là "Đã xử lý".
  const pills = mainNav(page).getByRole('link')
  await expect(pills).toHaveText([
    screens['vao-cong'],
    screens['import-co-hai-quan'],
    /^Chờ duyệt/,
    screens['da-xu-ly'],
    screens['tra-cuu-container'],
  ])
  await expect(pills.nth(3)).toHaveAttribute('aria-current', 'page')
  for (const index of [0, 1, 2, 4]) await expect(pills.nth(index)).not.toHaveAttribute('aria-current', 'page')
  await expect(menuButton(page)).toHaveCount(0)

  // Yêu cầu đúng: ba trạng thái đã quyết (kể cả đã duyệt mà lượt bị đóng), mới xử lý trước, 200 dòng, không lọc "của tôi".
  await expect.poll(() => seen.length).toBeGreaterThan(0)
  expect(seen[0].getAll('status').sort()).toEqual(['APPROVED', 'CLOSED', 'REJECTED'])
  expect(seen[0].get('limit')).toBe('200')
  expect(seen[0].get('mine')).toBeNull()

  await expect(decidedTable(page).locator('th')).toHaveText([
    decidedText.columns.decidedAt,
    decidedText.columns.result,
    gt.columns.kind,
    gt.columns.container,
    gt.approval.detail.company,
    decidedText.columns.outcome,
    decidedText.columns.decidedBy,
  ])
  await expect(decidedTable(page).locator('th').first()).toHaveAttribute('aria-sort', 'descending')
  await expect(tableRows(page)).toHaveCount(2)

  const approvedRow = tableRows(page).first()
  await expect(approvedRow.locator('td')).toHaveText([
    '10:15 28/11/2026',
    gt.statuses.APPROVED,
    gt.kinds.EMPTY_DROP,
    'TCXU 075954 3',
    'Doanh nghiệp giả lập A',
    /GD-000031\s*LX-000531/,
    ME.label,
  ])
  await expect(approvedRow.locator('[data-slot=chip][data-variant=success]')).toHaveText(gt.statuses.APPROVED)
  await expect(approvedRow.locator('[data-slot=transaction-code]')).toHaveText('GD-000031')
  await expect(approvedRow.locator('[data-slot=truck-visit-code]')).toHaveText('LX-000531')
  await expect(approvedRow.locator('[data-slot=container-number]')).toHaveCSS('font-family', /mono/i)

  const rejectedRow = tableRows(page).nth(1)
  await expect(rejectedRow.locator('[data-slot=chip][data-variant=blocked]')).toHaveText(gt.statuses.REJECTED)
  await expect(rejectedRow.locator('[data-slot=reject-reason]')).toHaveText('Lệnh giao hàng đã hết hạn')
  await expect(rejectedRow.locator('[data-slot=transaction-code]')).toHaveCount(0)
  await expect(rejectedRow.locator('[data-slot=decided-by]')).toHaveText(OTHER.label)

  // "Đang hiện n/m" khi máy chủ còn dòng ngoài giới hạn.
  await expect(page.getByText(fill(decidedText.partial, { shown: 2, count: 5 }), { exact: true })).toBeVisible()
  // Màn chỉ đọc: không có nút duyệt/từ chối, dòng không là link.
  await expect(page.getByRole('main').getByRole('button', { name: gt.approval.detail.approve })).toHaveCount(0)
  await expect(page.getByRole('main').getByRole('button', { name: gt.approval.detail.reject })).toHaveCount(0)
  await expect(decidedTable(page).getByRole('link')).toHaveCount(0)
  expect(await horizontalOverflow(page)).toBe(0)
  await context.close()
})

test('lọc "Của tôi": URL ?loc=cua-toi, gửi mine=true, chỉ dòng của mình; "Tất cả" bỏ lọc; mở thẳng ?loc=cua-toi thì đã chọn "Của tôi"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE', WIDE)
  const seen = await mockDecided(page, byFilter)
  await page.goto('/da-xu-ly')
  await expect(tableRows(page)).toHaveCount(2)
  await expect(allButton(page)).toHaveAttribute('aria-pressed', 'true')
  await expect(mineButton(page)).toHaveAttribute('aria-pressed', 'false')

  await mineButton(page).click()
  await expect(page).toHaveURL(MINE_URL)
  await expect(mineButton(page)).toHaveAttribute('aria-pressed', 'true')
  await expect(allButton(page)).toHaveAttribute('aria-pressed', 'false')
  await expect(tableRows(page)).toHaveCount(1)
  await expect(tableRows(page).first().locator('[data-slot=decided-by]')).toHaveText(ME.label)
  expect(seen.some((params) => params.get('mine') === 'true')).toBe(true)

  await allButton(page).click()
  await expect(page).toHaveURL(DECIDED_URL)
  await expect(tableRows(page)).toHaveCount(2)

  // Mở thẳng URL có bộ lọc; giá trị lạ coi như "Tất cả".
  await page.goto('/da-xu-ly?loc=cua-toi')
  await expect(mineButton(page)).toHaveAttribute('aria-pressed', 'true')
  await expect(tableRows(page)).toHaveCount(1)
  await page.goto('/da-xu-ly?loc=abc')
  await expect(allButton(page)).toHaveAttribute('aria-pressed', 'true')
  await expect(tableRows(page)).toHaveCount(2)
  await context.close()
})

test('trống: "Chưa có giao dịch nào đã xử lý."; lọc "Của tôi" mà trống: "Bạn chưa xử lý giao dịch nào."', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE', WIDE)
  const seen = await mockDecided(page, () => ({ items: [], count: 0 }))
  await page.goto('/da-xu-ly')
  await expect(page.getByText(decidedText.empty, { exact: true })).toBeVisible()
  await expect(decidedTable(page)).toHaveCount(0)

  await mineButton(page).click()
  await expect(page).toHaveURL(MINE_URL)
  await expect(page.getByText(decidedText.emptyMine, { exact: true })).toBeVisible()
  await expect(page.getByText(decidedText.empty, { exact: true })).toHaveCount(0)
  expect(seen.some((params) => params.get('mine') === 'true')).toBe(true)
  await context.close()
})

test('lỗi tải: câu lỗi kèm câu của máy chủ và "Thử lại"; thử lại thành công thì hiện bảng', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'GATE', WIDE)
  let fail = true
  await page.route(isList, (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const url = new URL(route.request().url())
    if (isCount(url)) return route.fulfill({ json: { items: [], count: 0 } })
    if (fail) return route.fulfill({ status: 500, json: SERVER_ERROR })
    return route.fulfill({ json: { items: [APPROVED_MINE], count: 1 } })
  })
  await page.goto('/da-xu-ly')
  const alert = page.getByRole('alert').filter({ hasText: decidedText.error })
  await expect(alert).toBeVisible()
  await expect(alert).toContainText(SERVER_ERROR.message)

  fail = false
  await alert.getByRole('button', { name: gt.retry, exact: true }).click()
  await expect(tableRows(page)).toHaveCount(1)
  await expect(alert).toHaveCount(0)
  await context.close()
})

test('tự cập nhật: GATE khác vừa duyệt thì dòng mới hiện trong ≤ 5 giây mà không cần tải lại trang; có dòng độ mới', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE', WIDE)
  let items: unknown[] = [REJECTED_OTHER]
  await mockDecided(page, () => ({ items, count: items.length }))
  await page.goto('/da-xu-ly')
  await expect(tableRows(page)).toHaveCount(1)
  await expect(page.getByRole('main').locator('[data-slot=freshness]')).toBeVisible()

  // Máy chủ có thêm một giao dịch vừa duyệt; màn không điều hướng, chỉ poll (3 giây).
  items = [APPROVED_MINE, REJECTED_OTHER]
  await expect(tableRows(page)).toHaveCount(2, { timeout: 5_000 })
  await expect(tableRows(page).first().locator('[data-slot=transaction-code]')).toHaveText('GD-000031')
  await expect(page.getByRole('main').locator('[data-slot=freshness]')).toBeVisible()
  await context.close()
})

test('vừa duyệt ở G1 thì mở "Đã xử lý" thấy giao dịch đó ở dòng đầu với mã GD/LX và tên mình là người xử lý', async ({
  browser,
}) => {
  // Luồng giao diện bằng API giả: thứ tự dòng và tên người xử lý ở đây do mock trả (dòng vừa duyệt
  // đứng đầu, `decided_by` là tên lấy từ /api/me). Thứ tự `-decided_at` và người xử lý thật của máy
  // chủ có pytest ở mis/gate/tests/test_api.py.
  const { context, page } = await openAs(browser, 'GATE', WIDE)
  const me = (await (await context.request.get('/api/me')).json()) as { display_name: string }
  const pending = transactionJson(990401, {
    status: 'PENDING',
    code: null,
    truck_visit_code: null,
    decided_at: null,
    decided_by: null,
  })
  const approved = transactionJson(990401, {
    code: 'GD-000777',
    truck_visit_code: 'LX-000888',
    decided_at: new Date().toISOString(),
    decided_by: { id: 1, label: me.display_name },
  })
  let decided = false
  await page.route(isList, (route) => {
    if (route.request().method() !== 'GET') return route.fallback()
    const url = new URL(route.request().url())
    if (isCount(url)) return route.fulfill({ json: { items: [], count: decided ? 0 : 1 } })
    if (isDecided(url)) {
      return route.fulfill({ json: { items: decided ? [approved, REJECTED_OTHER] : [REJECTED_OTHER], count: decided ? 2 : 1 } })
    }
    return route.fulfill({ json: { items: decided ? [] : [pending], count: decided ? 0 : 1 } })
  })
  await page.route(
    (url) => url.pathname === '/api/gate-transactions/990401',
    (route) => route.fulfill({ json: decided ? approved : pending }),
  )
  await page.route(
    (url) => url.pathname === '/api/gate-transactions/990401/approve',
    (route) => {
      decided = true
      return route.fulfill({ json: approved })
    },
  )

  await page.goto('/cho-duyet/990401')
  await page.getByRole('button', { name: gt.approval.detail.approve, exact: true }).click()
  await expect(page).toHaveURL(/\/cho-duyet$/)

  await mainNav(page).getByRole('link', { name: screens['da-xu-ly'], exact: true }).click()
  await expect(page).toHaveURL(DECIDED_URL)
  const first = tableRows(page).first()
  await expect(first.locator('[data-slot=transaction-code]')).toHaveText('GD-000777')
  await expect(first.locator('[data-slot=truck-visit-code]')).toHaveText('LX-000888')
  await expect(first.locator('[data-slot=decided-by]')).toHaveText(me.display_name)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Điện thoại
// ---------------------------------------------------------------------------------------

test('điện thoại 390×844: mục "Đã xử lý" trên header (đang chọn, ≥ 48px); thẻ đủ thông tin, chữ ≥ 15px, nút lọc ≥ 48px, không cuộn ngang', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE', PHONE)
  await mockDecided(page, byFilter)

  // Từ G1, header có "Vào cổng" (làn IN, story 5.4 phần B), "Chờ duyệt", "Đã xử lý" rồi "Container" cạnh tên vai trò.
  await page.goto('/cho-duyet')
  const links = menuNav(page).getByRole('link')
  await expect(links).toHaveText([screens['vao-cong'], /^Chờ duyệt/, screens['da-xu-ly'], screens['tra-cuu-container']])
  const item = links.nth(2)
  expect((await item.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(48)
  await item.click()
  await expect(page).toHaveURL(DECIDED_URL)
  await expect(heading(page)).toHaveText(screens['da-xu-ly'])
  await expect(menuNav(page).getByRole('link').nth(2)).toHaveAttribute('aria-current', 'page')

  // Thẻ, không có bảng.
  await expect(cards(page)).toHaveCount(2)
  await expect(decidedTable(page)).toHaveCount(0)
  const approvedCard = cards(page).first()
  await expect(approvedCard.locator('[data-slot=chip][data-variant=success]')).toHaveText(gt.statuses.APPROVED)
  await expect(approvedCard).toContainText('10:15 28/11/2026')
  await expect(approvedCard).toContainText(gt.kinds.EMPTY_DROP)
  await expect(approvedCard.locator('[data-slot=container-number]')).toHaveText('TCXU 075954 3')
  await expect(approvedCard).toContainText('Doanh nghiệp giả lập A')
  await expect(approvedCard.locator('[data-slot=transaction-code]')).toHaveText('GD-000031')
  await expect(approvedCard.locator('[data-slot=truck-visit-code]')).toHaveText('LX-000531')
  await expect(approvedCard.locator('[data-slot=decided-by]')).toHaveText(fill(decidedText.decidedBy, { name: ME.label }))
  const rejectedCard = cards(page).nth(1)
  await expect(rejectedCard.locator('[data-slot=chip][data-variant=blocked]')).toHaveText(gt.statuses.REJECTED)
  await expect(rejectedCard.locator('[data-slot=reject-reason]')).toHaveText(
    fill(decidedText.reason, { reason: 'Lệnh giao hàng đã hết hạn' }),
  )

  for (const button of [allButton(page), mineButton(page)]) {
    expect((await button.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(48)
  }
  const text = await smallestText(page)
  expect(text.size, `chữ nhỏ nhất: "${text.text}"`).toBeGreaterThanOrEqual(15)
  expect(await horizontalOverflow(page)).toBe(0)

  // Lọc "Của tôi" trên điện thoại.
  await mineButton(page).click()
  await expect(page).toHaveURL(MINE_URL)
  await expect(cards(page)).toHaveCount(1)
  await context.close()
})

test('vai trò khác: Khách hàng mở /da-xu-ly thì X1 không có quyền và màn không gọi API giao dịch', async ({ browser }) => {
  const customer = await openAs(browser, 'CUSTOMER', WIDE)
  const calls: string[] = []
  customer.page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.pathname.startsWith('/api/gate-transactions')) calls.push(`${url.pathname}${url.search}`)
  })
  await customer.page.goto('/da-xu-ly')
  await expect(heading(customer.page)).toHaveText(common.x1.forbidden.heading)
  await expect(mainNav(customer.page).getByRole('link', { name: screens['da-xu-ly'] })).toHaveCount(0)
  expect(calls).toEqual([])
  await customer.context.close()
})
