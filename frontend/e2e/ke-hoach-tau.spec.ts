import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request } from '@playwright/test'

// I/O Matrix story 6.2 phần B: D3 · Kế hoạch tàu của Điều độ/Quản trị (danh sách /ke-hoach-tau, chi tiết
// /ke-hoach-tau/<mã KH>) và phần tô ô giữ chỗ ở D2 (`/bai/<mã>?ke-hoach=KH-…`). Mục "Kế hoạch chờ duyệt"
// của D1 nằm ở e2e/tong-quan-bai.spec.ts.
//
// - Mọi API kế hoạch, block và bay đều giả (page.route): kế hoạch thật cần import danh sách dỡ/xếp và job
//   VESSEL_BATCH, số liệu bãi của CSDL dev và CI khác nhau.
// - Quản lý không có mục "Kế hoạch tàu"; mở URL thì thấy X1 và không gọi API kế hoạch. Ở D2 với
//   `?ke-hoach=` (API trả 403) thì không tô, chỉ có một dòng chữ nhỏ.
//
// Chữ giao diện đọc từ file dịch; câu của máy chủ (nhãn trạng thái, loại lệnh, vấn đề) ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { mainNav: string; screens: LabelMap }
  x1: { forbidden: { heading: string } }
  queue: { source: LabelMap }
  yardBlock: { strip: { label: string }; viewTable: string; table: { label: string }; plan: LabelMap }
  vesselPlans: {
    tableLabel: string
    empty: string
    emptyFiltered: string
    showAll: string
    toVesselVisits: string
    partial: string
    showMore: string
    filter: LabelMap
    pause: string
    detail: LabelMap
    summary: LabelMap
    items: { tableLabel: string; empty: string }
  }
}
const vp = common.vesselPlans
const yb = common.yardBlock
const screens = common.shell.screens

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }

type RoleKey = 'DISPATCHER_ADMIN' | 'MANAGER'
const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bai' },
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

async function openAs(browser: Browser, role: RoleKey) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport: DESKTOP, storageState: { cookies: saved, origins: [] } })
  return { context, page: await context.newPage() }
}

// ---------------------------------------------------------------------------------------
// API giả
// ---------------------------------------------------------------------------------------

const LIST_PATH = '/api/vessel-plans'
const PLAN_PATH = /^\/api\/vessel-plans\/[^/]+$/
const BLOCKS_PATH = '/api/yard/blocks/'
const NOT_FOUND = { code: 'NOT_FOUND', message: 'Không tìm thấy.', fields: {} }
const FORBIDDEN = { code: 'FORBIDDEN', message: 'Tài khoản không có quyền làm việc này.', fields: {} }

const STATUS_LABELS: LabelMap = {
  COMPUTING: 'Đang tạo gợi ý',
  PENDING_APPROVAL: 'Chờ duyệt',
  APPROVED: 'Đã duyệt',
  CANCELLED: 'Đã hủy',
}

function rowJson(code: string, status: string, extra: Record<string, unknown> = {}) {
  return {
    code,
    vessel_visit_id: 7,
    visit_code: 'VAM CO / 1903N',
    status,
    status_label: STATUS_LABELS[status],
    order_count: 4,
    discharge_count: 3,
    load_count: 1,
    created_at: '2026-12-05T02:30:00Z',
    ...extra,
  }
}

const ROWS = [
  rowJson('KH-000013', 'COMPUTING', { order_count: 2, discharge_count: 2, load_count: 0 }),
  rowJson('KH-000012', 'PENDING_APPROVAL'),
  rowJson('KH-000011', 'APPROVED', { visit_code: 'MSC ANNA / 245N' }),
]

function slot(code: string) {
  const [block, bay, row, tier] = code.split('-')
  return { block_code: block, bay: Number(bay), row: Number(row), tier: Number(tier), code }
}

function itemJson(id: number, extra: Record<string, unknown> = {}) {
  return {
    id,
    code: `L-${String(id).padStart(6, '0')}`,
    kind: 'DISCHARGE',
    kind_label: 'Dỡ tàu',
    container: { id: 500 + id, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
    status: 'PENDING_APPROVAL',
    status_label: 'Chờ duyệt',
    target: null,
    target_source: null,
    issue: null,
    ...extra,
  }
}

/** Kế hoạch KH-000012 chờ duyệt: ô đích ở F5 (5 ô, bay 31, 33, 40) và F6 (1 ô); một dòng không còn ô;
 *  một lệnh xếp (không có ô đích). Trên bãi giả (`bayJson`, `blockJson`) chỉ một số ô đích còn đang giữ chỗ
 *  cho đúng lệnh của kế hoạch; các ô còn lại phải không được tô. */
const ITEMS = [
  itemJson(931, { target: slot('F6-2-1-1'), target_source: 'SUGGESTION' }),
  itemJson(932, {
    container: { id: 1432, number: 'MSCU1234565', number_display: 'MSCU 123456 5' },
    target: slot('F5-31-5-4'),
    target_source: 'FALLBACK',
  }),
  itemJson(933, {
    container: { id: 1433, number: 'MAEU1234564', number_display: 'MAEU 123456 4' },
    target: slot('F5-31-6-1'),
    target_source: 'MANUAL',
  }),
  itemJson(934, { target: slot('F5-33-1-4'), target_source: 'FALLBACK' }),
  itemJson(935, { issue: { reason_code: 'NO_FEASIBLE_SLOT', message: 'Không còn ô hợp lệ cho container' } }),
  itemJson(936, { kind: 'LOAD', kind_label: 'Xếp tàu' }),
  itemJson(937, { target: slot('F5-31-3-4'), target_source: 'FALLBACK' }),
  itemJson(938, { target: slot('F5-40-1-1'), target_source: 'SUGGESTION' }),
]

function detailJson(extra: Record<string, unknown> = {}) {
  return {
    ...rowJson('KH-000012', 'PENDING_APPROVAL', { order_count: 8, discharge_count: 7, load_count: 1 }),
    job_deadline: null,
    fallback_used: false,
    summary: { order_count: 8, edited_count: 1, fallback_count: 3, warning_count: 1 },
    items: ITEMS,
    ...extra,
  }
}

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

/** GET /api/vessel-plans/{code} giả; trả danh sách request đã gọi (để kiểm header poll). */
async function mockPlan(page: Page, respond: (code: string) => { status?: number; json: unknown }) {
  const requests: Request[] = []
  await page.route(
    (url) => PLAN_PATH.test(url.pathname),
    (route) => {
      requests.push(route.request())
      const code = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop() ?? '')
      const answer = respond(code)
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  return requests
}

const isPoll = (request: Request) => request.headers()['x-mis-poll'] === '1'

// Bãi giả cho D2 (cùng hình bãi mẫu của e2e/block-bay.spec.ts: 6 row × 75 bay × 4 tier).
const YARD_ROWS = 6
const YARD_BAYS = 75
const TIER_LIMIT = 4

function summaryJson(code: string) {
  return {
    code,
    side: code[0],
    direction: 'EXPORT',
    special_zone: 'NONE',
    rows: YARD_ROWS,
    bays: YARD_BAYS,
    tier_limit: TIER_LIMIT,
    capacity: YARD_ROWS * YARD_BAYS * TIER_LIMIT,
    occupied: 0,
    fill_percent: 0,
  }
}

/** Block trống; F5: bay 31 có 3 ô giữ chỗ, bay 33 có 1 (ô đích của KH-000012), bay 40 có ô đích của kế
 *  hoạch nhưng không còn ô giữ chỗ nào (không tô); F6: bay 2 có 1. */
function blockJson(code: string) {
  const reserved: Record<number, number> = code === 'F5' ? { 31: 3, 33: 1 } : code === 'F6' ? { 2: 1 } : {}
  const bays = Array.from({ length: YARD_BAYS }, (_, index) => ({
    bay: index + 1,
    capacity: YARD_ROWS * TIER_LIMIT,
    occupied: 0,
    reserved: reserved[index + 1] ?? 0,
    fill_percent: 0,
  }))
  return { block: summaryJson(code), bays, generated_at: new Date().toISOString() }
}

function reservedCell(code: string, order: number) {
  return {
    slot: slot(code),
    kind: 'RESERVED',
    container: null,
    holder_order_id: order,
    holder_order_code: `L-${String(order).padStart(6, '0')}`,
    buried: false,
    active_order: null,
    position: null,
  }
}

function occupiedCell(code: string) {
  return {
    slot: slot(code),
    kind: 'OCCUPIED',
    container: {
      id: 1901,
      number: 'TCXU0759543',
      number_display: 'TCXU 075954 3',
      serial: '075954',
      kind: 'GP',
      direction: 'IMPORT',
      customs_status: 'CLEARED',
      load_eligible: false,
      deliver_eligible: true,
      held: false,
      held_reasons: [],
      open_alerts: [],
      imdg_class: null,
      set_temperature_c: null,
      pod: null,
      vessel_visit: null,
      vgm_kg: null,
    },
    holder_order_id: null,
    holder_order_code: null,
    buried: false,
    active_order: null,
    position: { cause: 'ORDER', occurred_at: '2026-12-05T03:00:00Z', suggestion_source: null },
  }
}

/** Mặt cắt bay 31 của F5:
 *  - R5T4 giữ chỗ cho L-000932 (ô đích của kế hoạch): tô;
 *  - R6T1 là ô đích của L-000933 nhưng đã có container: không tô;
 *  - R3T4 là ô đích của L-000937 nhưng đang giữ cho lệnh khác (L-000802): không tô;
 *  - R1T1 giữ chỗ cho lệnh lẻ L-000801 (không phải ô đích): không tô. */
function bayJson(code: string, bay: number) {
  const cells =
    code === 'F5' && bay === 31
      ? [
          reservedCell('F5-31-1-1', 801),
          reservedCell('F5-31-3-4', 802),
          reservedCell('F5-31-5-4', 932),
          occupiedCell('F5-31-6-1'),
        ]
      : []
  return {
    bay,
    block: summaryJson(code),
    cells,
    rows: YARD_ROWS,
    tiers: TIER_LIMIT,
    tier_limit: TIER_LIMIT,
    generated_at: new Date().toISOString(),
  }
}

async function mockYard(page: Page) {
  await page.route(
    (url) => url.pathname.startsWith(BLOCKS_PATH),
    (route) => {
      const [code, , bay] = new URL(route.request().url()).pathname.slice(BLOCKS_PATH.length).split('/')
      return route.fulfill({ json: bay === undefined ? blockJson(code) : bayJson(code, Number(bay)) })
    },
  )
}

// ---------------------------------------------------------------------------------------
// Tiện ích trang
// ---------------------------------------------------------------------------------------

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const listTable = (page: Page) => page.getByRole('region', { name: vp.tableLabel })
const itemsTable = (page: Page) => page.getByRole('region', { name: vp.items.tableLabel })
const itemRow = (page: Page, code: string) => itemsTable(page).locator(`tbody tr[data-order="${code}"]`)
const filterGroup = (page: Page) => page.getByRole('group', { name: vp.filter.label })
const stripList = (page: Page, code = 'F5') => page.getByRole('list', { name: fill(yb.strip.label, { code, bays: YARD_BAYS }) })

// ---------------------------------------------------------------------------------------
// Danh sách
// ---------------------------------------------------------------------------------------

test('Điều độ: mục "Kế hoạch tàu" ngay sau "Tổng quan bãi"; bảng mã, chuyến, trạng thái, số lệnh; lọc "Chờ duyệt" vào URL và gọi status=PENDING_APPROVAL; link mã giữ lọc', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockList(page, (url) => {
    const status = url.searchParams.get('status')
    const items = status ? ROWS.filter((row) => row.status === status) : ROWS
    return { json: { items, count: items.length } }
  })
  await mockPlan(page, () => ({ json: detailJson() }))
  await page.goto('/bai')
  const links = mainNav(page).getByRole('link')
  await expect(links.nth(0)).toHaveText(screens.bai)
  await expect(links.nth(1)).toHaveText(screens['ke-hoach-tau'])
  await expect(links.nth(2)).toHaveText(screens['hang-doi'])
  await links.nth(1).click()

  await expect(page).toHaveURL(/\/ke-hoach-tau$/)
  await expect(heading(page)).toHaveText(screens['ke-hoach-tau'])
  await expect(links.nth(1)).toHaveAttribute('aria-current', 'page')
  await expect(listTable(page).locator('tbody tr')).toHaveCount(3)
  expect(requests[0].searchParams.get('status')).toBeNull()
  expect(requests[0].searchParams.get('limit')).toBe('50')

  const computing = listTable(page).locator('tbody tr').nth(0)
  await expect(computing.locator('[data-slot=plan-code]')).toHaveText('KH-000013')
  await expect(computing.locator('[data-slot=plan-visit]')).toHaveText('VAM CO / 1903N')
  await expect(computing.locator('[data-slot=plan-status] [data-slot=chip]')).toHaveText('Đang tạo gợi ý')
  await expect(computing.locator('[data-slot=plan-status] [data-variant]')).toHaveAttribute('data-variant', 'in-progress')
  await expect(computing.locator('[data-slot=plan-orders]')).toHaveText('2')
  const pending = listTable(page).locator('tbody tr').nth(1)
  await expect(pending.locator('[data-slot=plan-status] [data-variant]')).toHaveAttribute('data-variant', 'pending')
  await expect(pending.locator('[data-slot=plan-kinds]')).toHaveText('3 / 1')
  await expect(page.getByRole('button', { name: vp.pause, exact: true })).toBeVisible()

  await filterGroup(page).getByRole('button', { name: vp.filter['cho-duyet'], exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau\?trang-thai=cho-duyet$/)
  await expect(listTable(page).locator('tbody tr')).toHaveCount(1)
  expect(requests.at(-1)?.searchParams.get('status')).toBe('PENDING_APPROVAL')
  await expect(filterGroup(page).getByRole('button', { name: vp.filter['cho-duyet'], exact: true })).toHaveAttribute('aria-pressed', 'true')

  await listTable(page).getByRole('link', { name: 'KH-000012', exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau\/KH-000012\?trang-thai=cho-duyet$/)
  await expect(heading(page)).toHaveText('KH-000012')
  // Link về danh sách giữ bộ lọc.
  await page.getByRole('main').getByRole('link', { name: screens['ke-hoach-tau'], exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau\?trang-thai=cho-duyet$/)
  await context.close()
})

test('danh sách trống: câu hướng dẫn kèm link tới Tàu/chuyến; giá trị lọc lạ trong URL coi như "Tất cả"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockList(page, () => ({ json: { items: [], count: 0 } }))
  await page.goto('/ke-hoach-tau?trang-thai=PENDING_APPROVAL')
  const empty = page.locator('[data-slot=plans-empty]')
  await expect(empty).toContainText(vp.empty)
  await expect(empty.getByRole('link', { name: vp.toVesselVisits, exact: true })).toHaveAttribute('href', '/quan-tri/tau-chuyen')
  await expect(filterGroup(page).getByRole('button', { name: vp.filter.all, exact: true })).toHaveAttribute('aria-pressed', 'true')
  expect(requests[0].searchParams.get('status')).toBeNull()
  await context.close()
})

test('"Xem thêm": nạp thêm 50 (limit=100) và dòng "Đang hiện n/tổng"; đổi lọc thì về 50; lọc không có kết quả thì câu riêng và "Xem tất cả kế hoạch"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const total = 120
  const requests = await mockList(page, (url) => {
    const status = url.searchParams.get('status')
    if (status === 'CANCELLED') return { json: { items: [], count: 0 } }
    const limit = Number(url.searchParams.get('limit'))
    const count = status ? 60 : total
    const items = Array.from({ length: Math.min(limit, count) }, (_, index) =>
      rowJson(`KH-${String(1000 - index).padStart(6, '0')}`, status ?? 'PENDING_APPROVAL'),
    )
    return { json: { items, count } }
  })
  await page.goto('/ke-hoach-tau')
  await expect(listTable(page).locator('tbody tr')).toHaveCount(50)
  await expect(page.locator('[data-slot=plans-partial]')).toHaveText(fill(vp.partial, { shown: 50, count: 120 }))
  await page.getByRole('button', { name: vp.showMore, exact: true }).click()
  await expect(listTable(page).locator('tbody tr')).toHaveCount(100)
  expect(requests.at(-1)?.searchParams.get('limit')).toBe('100')
  await expect(page.locator('[data-slot=plans-partial]')).toHaveText(fill(vp.partial, { shown: 100, count: 120 }))

  await filterGroup(page).getByRole('button', { name: vp.filter['cho-duyet'], exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau\?trang-thai=cho-duyet$/)
  await expect(listTable(page).locator('tbody tr')).toHaveCount(50)
  expect(requests.at(-1)?.searchParams.get('limit')).toBe('50')
  expect(requests.at(-1)?.searchParams.get('status')).toBe('PENDING_APPROVAL')

  await filterGroup(page).getByRole('button', { name: vp.filter['da-huy'], exact: true }).click()
  const empty = page.locator('[data-slot=plans-empty]')
  await expect(empty).toContainText(vp.emptyFiltered)
  await empty.getByRole('button', { name: vp.showAll, exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau$/)
  await expect(listTable(page).locator('tbody tr')).toHaveCount(50)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Chi tiết
// ---------------------------------------------------------------------------------------

test('kế hoạch COMPUTING: chip "Đang tạo gợi ý vị trí…" kèm "Tối đa 120 giây"; màn tự cập nhật (poll có x-mis-poll) và khi sang Chờ duyệt thì bảng có ô đích', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let status: 'COMPUTING' | 'PENDING_APPROVAL' = 'COMPUTING'
  const requests = await mockPlan(page, () =>
    status === 'COMPUTING'
      ? {
          json: detailJson({
            status: 'COMPUTING',
            status_label: STATUS_LABELS.COMPUTING,
            // Hạn job còn ở tương lai: dòng "Tối đa 120 giây".
            job_deadline: '2099-01-01T00:00:00Z',
            summary: { order_count: 8, edited_count: 0, fallback_count: 0, warning_count: 0 },
            items: ITEMS.map((item) => ({ ...item, status: 'PLANNING', status_label: 'Đang lập', target: null, target_source: null, issue: null })),
          }),
        }
      : { json: detailJson() },
  )
  await page.goto('/ke-hoach-tau/KH-000012')
  const computing = page.locator('[data-slot=plan-computing]')
  await expect(computing).toContainText(vp.detail.computing)
  await expect(computing).toContainText(vp.detail.computingLimit)
  await expect(computing.locator('[data-variant]').first()).toHaveAttribute('data-variant', 'in-progress')
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-target]')).toHaveText('—')
  // Chưa có ô đích: không có "Xem trên sơ đồ bãi".
  await expect(page.locator('[data-slot=plan-map-link]')).toHaveCount(0)
  expect(isPoll(requests[0])).toBe(false)

  status = 'PENDING_APPROVAL'
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-target]')).toHaveText('F5-31-5-4', { timeout: 10_000 })
  await expect(computing).toHaveCount(0)
  await expect(page.locator('[data-slot=plan-status]')).toHaveText(STATUS_LABELS.PENDING_APPROVAL)
  expect(requests.slice(1).some(isPoll)).toBe(true)
  await context.close()
})

test('kế hoạch COMPUTING đã quá hạn job: dòng "Tối đa 120 giây" đổi thành "Đã quá 120 giây…"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockPlan(page, () => ({
    json: detailJson({ status: 'COMPUTING', status_label: STATUS_LABELS.COMPUTING, job_deadline: '2020-01-01T00:00:00Z' }),
  }))
  await page.goto('/ke-hoach-tau/KH-000012')
  await expect(page.locator('[data-slot=plan-computing-limit]')).toHaveText(vp.detail.computingOverdue)
  await context.close()
})

test('kế hoạch dùng dự phòng: banner info đúng câu, thanh tóm tắt, chip nguồn, dòng NO_FEASIBLE_SLOT, "Xem trên sơ đồ bãi" mở block nhiều ô đích nhất', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockPlan(page, () => ({ json: detailJson({ fallback_used: true }) }))
  await page.goto('/ke-hoach-tau/KH-000012')

  await expect(heading(page)).toHaveText('KH-000012')
  await expect(page.locator('[data-slot=plan-visit]')).toContainText('VAM CO / 1903N')
  const banner = page.locator('[data-slot=plan-fallback]')
  await expect(banner).toHaveAttribute('data-variant', 'info')
  await expect(banner).toHaveText('Bộ tối ưu không trả kết quả trong 120 giây. Kế hoạch dùng luật dự phòng.')

  const summary = page.getByRole('region', { name: vp.summary.label })
  await expect(summary.locator('[data-slot=summary-orders] dd')).toHaveText('8')
  await expect(summary.locator('[data-slot=summary-edited] dd')).toHaveText('1')
  await expect(summary.locator('[data-slot=summary-fallback] dd')).toHaveText('3')
  await expect(summary.locator('[data-slot=summary-warnings] dd')).toHaveText('1')
  await expect(summary.locator('dt')).toHaveText([vp.summary.orders, vp.summary.edited, vp.summary.fallback, vp.summary.warnings])

  // Thứ tự máy chủ trả.
  await expect(itemsTable(page).locator('tbody tr [data-slot=item-code]')).toHaveText(ITEMS.map((item) => item.code))
  await expect(itemRow(page, 'L-000931').locator('[data-slot=item-source]')).toHaveText(common.queue.source.SUGGESTION)
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-source]')).toHaveText(common.queue.source.FALLBACK)
  await expect(itemRow(page, 'L-000933').locator('[data-slot=item-source]')).toHaveText(common.queue.source.MANUAL)
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-container]')).toHaveText('MSCU 123456 5')
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-target]')).toHaveText('F5-31-5-4')
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-status]')).toHaveText('Chờ duyệt')

  const noSlot = itemRow(page, 'L-000935')
  await expect(noSlot.locator('[data-slot=item-target]')).toHaveText('—')
  await expect(noSlot.locator('[data-slot=item-source]')).toHaveCount(0)
  await expect(noSlot.locator('[data-slot=item-issue]')).toHaveText('Không còn ô hợp lệ cho container')
  await expect(noSlot.locator('[data-slot=item-issue]')).toHaveAttribute('data-reason', 'NO_FEASIBLE_SLOT')
  await expect(itemRow(page, 'L-000936')).toContainText('Xếp tàu')

  // Không có nút sửa, tính lại, hủy, duyệt (story 6.3/6.4).
  await expect(page.getByRole('main').getByRole('button', { name: /Duyệt|Hủy|Tính lại|Sửa/ })).toHaveCount(0)

  // F5 có 5 ô đích, F6 có 1.
  await expect(page.getByRole('link', { name: vp.detail.viewOnMap, exact: true })).toHaveAttribute('href', '/bai/F5?ke-hoach=KH-000012')
  await context.close()
})

test('kế hoạch đã hủy: không poll, không có "Xem trên sơ đồ bãi" dù dòng còn ô đích', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockPlan(page, () => ({
    json: detailJson({ status: 'CANCELLED', status_label: STATUS_LABELS.CANCELLED }),
  }))
  await page.goto('/ke-hoach-tau/KH-000012')
  await expect(page.locator('[data-slot=plan-status]')).toHaveText(STATUS_LABELS.CANCELLED)
  await expect(page.locator('[data-slot=plan-map-link]')).toHaveCount(0)
  await page.waitForTimeout(4_000)
  expect(requests.length).toBeGreaterThanOrEqual(1)
  expect(requests.filter(isPoll)).toEqual([])
  await context.close()
})

test('mã viết thường trong URL được chuẩn hóa: h1 và API dùng KH-…', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockPlan(page, () => ({ json: detailJson() }))
  await page.goto('/ke-hoach-tau/kh-000012')
  await expect(heading(page)).toHaveText('KH-000012')
  expect(new URL(requests[0].url()).pathname).toBe('/api/vessel-plans/KH-000012')
  await context.close()
})

test('mã không có: "Không tìm thấy kế hoạch này." kèm link về danh sách', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockPlan(page, () => ({ status: 404, json: NOT_FOUND }))
  await mockList(page, () => ({ json: { items: ROWS, count: ROWS.length } }))
  await page.goto('/ke-hoach-tau/KH-999999')
  await expect(page.getByText(vp.detail.notFound, { exact: true })).toBeVisible()
  await page.getByRole('link', { name: vp.detail.backToList, exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau$/)
  await expect(heading(page)).toHaveText(screens['ke-hoach-tau'])
  await context.close()
})

// ---------------------------------------------------------------------------------------
// D2 · tô ô giữ chỗ của kế hoạch
// ---------------------------------------------------------------------------------------

test('D2 với ?ke-hoach=: chỉ tô bay có ô đích còn giữ chỗ (dải và bảng), chú thích kèm link block khác; mặt cắt chỉ tô ô đích đang giữ cho lệnh của kế hoạch; đọc kế hoạch đúng một lần', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page)
  const planRequests = await mockPlan(page, () => ({ json: detailJson() }))

  await page.goto('/bai/F5?ke-hoach=kh-000012')
  const note = page.locator('[data-slot=plan-map-note]')
  await expect(note).toContainText(fill(yb.plan.legend, { code: 'KH-000012' }))
  // Bay 31 và 33 có ô đích còn giữ chỗ; bay 40 có ô đích nhưng không còn ô giữ chỗ nào.
  await expect(stripList(page).locator('[data-plan="true"]')).toHaveCount(2)
  await expect(stripList(page).locator('[data-bay="31"]')).toHaveAttribute('data-plan', 'true')
  await expect(stripList(page).locator('[data-bay="33"]')).toHaveAttribute('data-plan', 'true')
  await expect(stripList(page).locator('[data-bay="40"]')).not.toHaveAttribute('data-plan', 'true')
  await expect(stripList(page).locator('[data-bay="32"]')).not.toHaveAttribute('data-plan', 'true')
  await expect(stripList(page).locator('[data-bay="31"]')).toHaveAccessibleName(/kế hoạch KH-000012$/)
  // Kế hoạch còn ô ở F6: link giữ `ke-hoach`.
  await expect(note.locator('[data-slot=plan-other-block]')).toHaveCount(1)
  await expect(note.locator('[data-slot=plan-other-block]')).toHaveAttribute('href', /^\/bai\/F6\?.*ke-hoach=KH-000012/)

  // Dạng bảng: hàng của bay 31 và 33 được tô, bay 40 thì không.
  await page.getByRole('button', { name: yb.viewTable, exact: true }).click()
  const bayTable = page.getByRole('region', { name: fill(yb.table.label, { code: 'F5', bays: YARD_BAYS }) })
  await expect(bayTable.locator('tbody tr[data-plan="true"]')).toHaveCount(2)
  await expect(bayTable.locator('tbody tr[data-bay="31"]')).toHaveAttribute('data-plan', 'true')
  await expect(bayTable.locator('tbody tr[data-bay="40"]')).not.toHaveAttribute('data-plan', 'true')
  await expect(bayTable.locator('tbody tr[data-bay="31"] [data-slot=bay-plan-mark]')).toHaveText(
    fill(yb.plan.tableMark, { code: 'KH-000012' }),
  )

  // Sang mặt cắt bay 31: URL giữ `ke-hoach`. Chỉ R5T4 (giữ cho L-000932) được tô; R6T1 (ô đích đã có
  // container), R3T4 (ô đích đang giữ cho lệnh khác), R1T1 (ô giữ chỗ của lệnh lẻ) thì không.
  await bayTable.getByRole('link', { name: 'Bay 31', exact: true }).click()
  await expect(page).toHaveURL(/\/bai\/F5\/31\?.*ke-hoach=KH-000012/)
  const grid = page.getByRole('grid')
  await expect(grid.locator('[data-cell="5-4"]')).toHaveAttribute('data-plan', 'true')
  await expect(grid.locator('[data-plan="true"]')).toHaveCount(1)
  await expect(grid.locator('[data-cell="6-1"]')).toHaveAttribute('data-state', 'occupied')
  await expect(grid.locator('[data-cell="3-4"]')).toHaveAttribute('data-state', 'reserved')
  await expect(grid.locator('[data-cell="5-4"]')).toHaveAccessibleName(/kế hoạch KH-000012$/)
  await expect(page.locator('[data-slot=plan-map-note]')).toContainText(fill(yb.plan.legend, { code: 'KH-000012' }))

  // Không poll kế hoạch; block → bay dùng lại bản đã đọc: đúng một request cho lần mở trang này.
  await page.waitForTimeout(3_500)
  expect(planRequests).toHaveLength(1)
  expect(isPoll(planRequests[0])).toBe(false)
  await context.close()
})

test('D2 với ?ke-hoach=: kế hoạch đang tạo gợi ý, đã hủy, đã được thay thế không tô gì, chỉ một câu theo trạng thái; chờ duyệt mà chưa có ô đích thì "chưa có ô giữ chỗ"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page)
  const cases = [
    { code: 'KH-000021', status: 'COMPUTING', key: 'computing' },
    { code: 'KH-000022', status: 'CANCELLED', key: 'cancelled' },
    { code: 'KH-000023', status: 'SUPERSEDED', key: 'superseded' },
  ] as const
  await mockPlan(page, (code) => {
    const entry = cases.find((item) => item.code === code)
    if (entry) return { json: detailJson({ code, status: entry.status, status_label: entry.status }) }
    // KH-000024: chờ duyệt, mọi dòng chưa có ô đích.
    return { json: detailJson({ code, items: ITEMS.map((item) => ({ ...item, target: null, target_source: null })) }) }
  })
  for (const entry of cases) {
    await page.goto(`/bai/F5?ke-hoach=${entry.code}`)
    const line = page.locator('[data-slot=plan-map-status]')
    await expect(line, entry.status).toHaveText(fill(yb.plan[entry.key], { code: entry.code }))
    await expect(line).toHaveAttribute('data-status', entry.status)
    await expect(stripList(page).locator('[data-bay]')).toHaveCount(YARD_BAYS)
    await expect(page.locator('[data-plan="true"]'), entry.status).toHaveCount(0)
    await expect(page.locator('[data-slot=plan-map-note]')).toHaveCount(0)
  }
  // Mặt cắt cũng không tô ô của kế hoạch đã hủy, dù ô đích còn trong dữ liệu.
  await page.goto('/bai/F5/31?ke-hoach=KH-000022')
  await expect(page.locator('[data-slot=plan-map-status]')).toHaveText(fill(yb.plan.cancelled, { code: 'KH-000022' }))
  await expect(page.getByRole('grid').locator('[data-cell="5-4"]')).toHaveAttribute('data-state', 'reserved')
  await expect(page.locator('[data-plan="true"]')).toHaveCount(0)

  await page.goto('/bai/F5?ke-hoach=KH-000024')
  await expect(page.locator('[data-slot=plan-map-status]')).toHaveText(fill(yb.plan.noTargets, { code: 'KH-000024' }))
  await expect(page.locator('[data-plan="true"]')).toHaveCount(0)
  await context.close()
})

test('D2 với ?ke-hoach=: kế hoạch không có (404) và lỗi máy chủ (500) có câu riêng, không tô, sơ đồ vẫn hiện', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page)
  await mockPlan(page, (code) =>
    code === 'KH-999999'
      ? { status: 404, json: NOT_FOUND }
      : { status: 500, json: { code: 'SERVER_ERROR', message: 'Máy chủ gặp lỗi. Thử lại sau.', fields: {} } },
  )
  await page.goto('/bai/F5?ke-hoach=KH-999999')
  await expect(page.locator('[data-slot=plan-map-error]')).toHaveText(fill(yb.plan.notFound, { code: 'KH-999999' }))
  await expect(stripList(page).locator('[data-bay]')).toHaveCount(YARD_BAYS)
  await expect(page.locator('[data-plan="true"]')).toHaveCount(0)

  await page.goto('/bai/F5?ke-hoach=KH-000012')
  await expect(page.locator('[data-slot=plan-map-error]')).toHaveText(fill(yb.plan.error, { code: 'KH-000012' }))
  await expect(page.locator('[data-plan="true"]')).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Quản lý
// ---------------------------------------------------------------------------------------

test('Quản lý: không có mục "Kế hoạch tàu"; /ke-hoach-tau và chi tiết là X1, không gọi API kế hoạch; D2 ?ke-hoach= (403) không tô, có câu "không có quyền"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  const calls: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.pathname === LIST_PATH || PLAN_PATH.test(url.pathname)) calls.push(url.pathname)
  })
  await page.goto('/bai')
  await expect(heading(page)).toHaveText(screens.bai)
  await expect(mainNav(page).locator('a[href^="/ke-hoach-tau"]')).toHaveCount(0)
  for (const path of ['/ke-hoach-tau', '/ke-hoach-tau/KH-000012']) {
    await page.goto(path)
    await expect(heading(page), path).toHaveText(common.x1.forbidden.heading)
  }
  expect(calls).toEqual([])

  await mockYard(page)
  const planRequests = await mockPlan(page, () => ({ status: 403, json: FORBIDDEN }))
  await page.goto('/bai/F5?ke-hoach=KH-000012')
  await expect(stripList(page).locator('[data-bay]')).toHaveCount(YARD_BAYS)
  await expect(page.locator('[data-slot=plan-map-error]')).toHaveText(fill(yb.plan.forbidden, { code: 'KH-000012' }))
  await expect(page.locator('[data-plan="true"]')).toHaveCount(0)
  await expect(page.locator('[data-slot=plan-map-note]')).toHaveCount(0)
  expect(planRequests).toHaveLength(1)
  await context.close()
})
