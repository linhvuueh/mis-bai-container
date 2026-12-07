import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request } from '@playwright/test'

// I/O Matrix story 8.2: S1 · Dashboard vận hành (/bao-cao). Số liệu KPI của CSDL dev và CI khác nhau, nên
// mọi trạng thái kiểm bằng GET /api/reports/dashboard giả (page.route) với số liệu cố định; poll lỗi kéo
// dài dùng page.clock. Số liệu khớp S2 và quyền 403/401 kiểm ở backend
// (mis/reporting/tests/test_dashboard_api.py).
//
// - Quản lý đăng nhập vào S1 (màn đầu); thẻ KPI có giá trị, số mẫu, hôm qua kèm chênh lệch (điểm % và
//   theo đơn vị), p95 của thời gian xe trong cảng; KPI chưa có mẫu hiện "Chưa có dữ liệu". "Số lệnh theo
//   trạng thái" là khối riêng, không phải thẻ.
// - Điều độ/Admin mở S1 từ mục "Báo cáo" của menu.
// - Lần tải đầu lỗi: thông báo lỗi và nút "Thử lại".
// - "Định nghĩa" mở bằng bàn phím (Enter), Esc đóng và trả focus về nút.
// - "Xem dạng bảng" của biểu đồ "Nâng hạ theo giờ".
// - Chip "Có dữ liệu giả lập" theo cờ `simulated`.
// - Poll 3 giây (số mới hiện ra) và chip "Dữ liệu có thể đã cũ" khi poll lỗi quá 15 giây.
// - "Mở block" sang D2; "Mở báo cáo" sang S2, subnav "Báo cáo" đổi mục đang chọn; Quản lý không có nút
//   thao tác nghiệp vụ (chỉ link và "Làm mới").
//
// Các test trong file chạy nối tiếp; Quản lý đăng nhập một lần rồi dùng lại phiên.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  freshness: { updated: string; refresh: string; stale: string }
  shell: { mainNav: string; screens: LabelMap; groups: LabelMap }
  kpiReport: { subnav: string }
  loadError: { retry: string }
  yardOverview: { map: { label: string } }
  yardBlock: { heading: string }
  dashboard: {
    error: string
    simulated: string
    openReport: string
    kpis: {
      heading: string
      definition: string
      noData: string
      deltaPoints: string
      deltaUnit: string
      yesterday: string
      p95: string
    }
    fill: { open: string; openLabel: string; blocks: string }
    chart: { heading: string; viewTable: string; viewChart: string; columns: LabelMap }
    orders: { heading: string; status: LabelMap }
  }
}
const db = common.dashboard

const MANAGER = 'e2e-quan-ly'
const DISPATCHER = 'e2e-dieu-do'
const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const DASHBOARD_PATH = '/api/reports/dashboard'

let saved: Awaited<ReturnType<BrowserContext['storageState']>>['cookies'] | undefined

// ---------------------------------------------------------------------------------------
// Dữ liệu giả, cùng dạng DashboardOut
// ---------------------------------------------------------------------------------------

/** Đầu khung giờ `hour` giờ Việt Nam ngày 07/12/2026 (hôm nay) hay 06/12 (hôm qua), kèm độ lệch +07:00
 *  như máy chủ trả (`hour` 24 là 00:00 hôm sau). */
function hourStart(day: 6 | 7, hour: number): string {
  const [d, h] = hour === 24 ? [day + 1, 0] : [day, hour]
  return `2026-12-${String(d).padStart(2, '0')}T${String(h).padStart(2, '0')}:00:00+07:00`
}

function kpi(code: string, title: string, value: number | null, unit: string, sample = 4) {
  return {
    code,
    title,
    definition: `Định nghĩa của ${title}.`,
    value,
    unit,
    sample_size: value === null ? 0 : sample,
    breakdown: [] as unknown[],
    ignored_filters: [] as string[],
    extra: {} as Record<string, number | null>,
  }
}

/** Hôm nay: thời gian xe trong cảng 38,5 phút (p95 52,5), dwell time chưa có mẫu. Hôm qua: 41 phút
 *  (p95 60), dwell time 14 giờ. */
function kpis(reshuffle: number | null, orders: number, day: 'today' | 'yesterday' = 'today') {
  const turnaround = kpi('TRUCK_TURNAROUND', 'Thời gian xe trong cảng', day === 'today' ? 38.5 : 41, 'phút')
  turnaround.extra = { p95: day === 'today' ? 52.5 : 60 }
  const ordersKpi = kpi('ORDERS_BY_STATUS', 'Số lệnh theo trạng thái', orders, 'lệnh', orders)
  ordersKpi.breakdown = [
    { dimension: 'STATUS', key: 'IN_PROGRESS', label: 'Đang làm', value: 2, numerator: 2, denominator: orders },
    { dimension: 'STATUS', key: 'DONE', label: 'Hoàn thành', value: orders - 2, numerator: orders - 2, denominator: orders },
  ]
  return [
    kpi('RESHUFFLE_RATE', 'Tỷ lệ đảo chuyển', reshuffle, '%'),
    turnaround,
    kpi('RTG_PRODUCTIVITY', 'Năng suất RTG', 1.8, 'lệnh/giờ'),
    kpi('YARD_FILL', 'Lấp đầy và tồn bãi', 14.2, '%', 252),
    kpi('DWELL_TIME', 'Dwell time', day === 'today' ? null : 14, 'giờ'),
    ordersKpi,
  ]
}

function block(code: string, occupied: number) {
  const capacity = 1800
  return {
    code,
    side: code[0],
    direction: 'EXPORT',
    special_zone: 'NONE',
    capacity,
    occupied,
    fill_percent: Math.floor((occupied * 1000) / capacity) / 10,
    max_bay: occupied ? 1 : null,
    max_bay_occupied: Math.min(occupied, 24),
    max_bay_percent: 0,
    matching: null,
  }
}

const CODES = [...Array.from({ length: 12 }, (_, i) => `F${i + 1}`), ...Array.from({ length: 12 }, (_, i) => `H${i + 1}`)]

function dashboardJson({ reshuffle = 22.2 as number | null, orders = 5, simulated = false } = {}) {
  return {
    today: { start: hourStart(7, 0), end: hourStart(7, 10) },
    yesterday: { start: hourStart(6, 0), end: hourStart(6, 24) },
    kpis_today: kpis(reshuffle, orders),
    kpis_yesterday: kpis(21, 4, 'yesterday'),
    hourly_today: Array.from({ length: 10 }, (_, hour) => ({ start: hourStart(7, hour), count: hour === 8 ? 3 : 0 })),
    hourly_yesterday: Array.from({ length: 24 }, (_, hour) => ({ start: hourStart(6, hour), count: hour === 23 ? 1 : 0 })),
    blocks: CODES.map((code) => block(code, code === 'F5' ? 252 : 0)),
    zones: {
      F: { capacity: 21600, occupied: 252, fill_percent: 1.1 },
      H: { capacity: 21600, occupied: 0, fill_percent: 0 },
    },
    simulated,
    generated_at: hourStart(7, 10),
  }
}

type Answer = { json?: unknown; abort?: boolean }

async function mockDashboard(page: Page, respond: () => Answer) {
  await page.route(
    (url) => url.pathname === DASHBOARD_PATH,
    async (route) => {
      const answer = respond()
      if (answer.abort) return route.abort()
      return route.fulfill({ json: answer.json })
    },
  )
}

// ---------------------------------------------------------------------------------------
// Tiện ích
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function login(page: Page, username = MANAGER) {
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
}

async function openAsManager(browser: Browser) {
  expect(saved, 'chưa có phiên Quản lý (test đăng nhập đầu tiên fail?)').toBeDefined()
  const context = await browser.newContext({ viewport: DESKTOP, storageState: { cookies: saved!, origins: [] } })
  return { context, page: await context.newPage() }
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const kpiCard = (page: Page, code: string) => page.locator(`[data-kpi="${code}"]`)
const staleChip = (page: Page) => page.getByText(common.freshness.stale, { exact: true })
const isDashboard = (request: Request) => new URL(request.url()).pathname === DASHBOARD_PATH

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Test
// ---------------------------------------------------------------------------------------

test('Quản lý đăng nhập vào S1: thẻ KPI có giá trị, số mẫu, p95, hôm qua kèm chênh lệch; chưa có mẫu thì "Chưa có dữ liệu"', async ({
  browser,
}) => {
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await mockDashboard(page, () => ({ json: dashboardJson() }))
  await login(page)

  await expect(page).toHaveURL(/\/bao-cao$/)
  await expect(heading(page)).toHaveText(common.shell.screens['bao-cao'])
  await expect(page.getByRole('heading', { name: db.kpis.heading, exact: true })).toBeVisible()
  // 5 thẻ: "Số lệnh theo trạng thái" là khối riêng, không phải thẻ.
  await expect(page.locator('[data-kpi]')).toHaveCount(5)
  await expect(kpiCard(page, 'ORDERS_BY_STATUS')).toHaveCount(0)

  const reshuffle = kpiCard(page, 'RESHUFFLE_RATE')
  await expect(reshuffle.locator('[data-slot="kpi-value"]')).toHaveText('22,2%')
  await expect(reshuffle.locator('[data-slot="kpi-delta"]')).toHaveText(
    fill(db.kpis.deltaPoints, { arrow: '▲', sign: '+', amount: '1,2' }),
  )
  await expect(reshuffle.locator('[data-slot="kpi-yesterday"]')).toContainText(fill(db.kpis.yesterday, { value: '21%' }))
  // Thời gian xe trong cảng: p95 và chênh lệch theo đơn vị (giảm 2,5 phút, dấu trừ U+2212).
  const turnaround = kpiCard(page, 'TRUCK_TURNAROUND')
  await expect(turnaround.locator('[data-slot="kpi-value"]')).toHaveText('38,5 phút')
  await expect(turnaround.locator('[data-slot="kpi-p95"]')).toHaveText(fill(db.kpis.p95, { value: '52,5', unit: 'phút' }))
  await expect(turnaround.locator('[data-slot="kpi-delta"]')).toHaveText(
    fill(db.kpis.deltaUnit, { arrow: '▼', sign: '−', amount: '2,5', unit: 'phút' }),
  )
  // Chưa có mẫu: không hiện 0, không có chênh lệch.
  const dwell = kpiCard(page, 'DWELL_TIME')
  await expect(dwell.locator('[data-slot="kpi-value"]')).toHaveText(db.kpis.noData)
  await expect(dwell.locator('[data-slot="kpi-delta"]')).toHaveCount(0)
  // Lệnh theo trạng thái, nhãn tiếng Việt.
  const orders = page.locator('[data-slot="orders-by-status"]')
  await expect(orders.locator('[data-status="IN_PROGRESS"]')).toContainText(db.orders.status.IN_PROGRESS)
  // Heatmap thu nhỏ của D1: 24 nút block, không dải bến/cổng.
  const map = page.getByRole('region', { name: common.yardOverview.map.label })
  await expect(map.getByRole('button')).toHaveCount(24)
  await expect(map.locator('[data-slot="yard-heatmap-gate"]')).toHaveCount(0)
  // Không giả lập: không có chip.
  await expect(page.getByText(db.simulated, { exact: true })).toHaveCount(0)

  saved = (await context.storageState()).cookies
  await context.close()
})

test('"Định nghĩa" mở bằng bàn phím, Esc đóng và trả focus về nút', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockDashboard(page, () => ({ json: dashboardJson() }))
  await page.goto('/bao-cao')

  const trigger = kpiCard(page, 'RESHUFFLE_RATE').getByRole('button', {
    name: `${db.kpis.definition}: Tỷ lệ đảo chuyển`,
    exact: true,
  })
  await trigger.focus()
  await page.keyboard.press('Enter')
  const popover = page.locator('[data-slot="definition-popover"]')
  await expect(popover).toBeVisible()
  await expect(popover).toContainText('Định nghĩa của Tỷ lệ đảo chuyển.')
  await expect(trigger).toHaveAttribute('aria-expanded', 'true')
  await page.keyboard.press('Escape')
  await expect(popover).toHaveCount(0)
  await expect(trigger).toBeFocused()
  // Space cũng mở.
  await page.keyboard.press('Space')
  await expect(popover).toBeVisible()
  await page.keyboard.press('Escape')
  await context.close()
})

test('"Xem dạng bảng" của biểu đồ: 24 giờ, hôm nay dừng ở giờ hiện tại; bấm lại về biểu đồ', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockDashboard(page, () => ({ json: dashboardJson() }))
  await page.goto('/bao-cao')

  const chart = page.locator('[data-slot="hourly-chart"]')
  await expect(chart.locator('[data-slot="chart"]')).toBeVisible()
  await chart.getByRole('button', { name: db.chart.viewTable, exact: true }).click()
  const table = chart.getByRole('region', { name: db.chart.heading })
  await expect(table.locator('tbody tr')).toHaveCount(24)
  await expect(table.locator('tbody tr').nth(8)).toContainText('08:00')
  await expect(table.locator('tbody tr').nth(8)).toContainText('3')
  // Giờ chưa tới của hôm nay: "–".
  await expect(table.locator('tbody tr').nth(23)).toContainText('–')
  await chart.getByRole('button', { name: db.chart.viewChart, exact: true }).click()
  await expect(chart.locator('[data-slot="chart"]')).toBeVisible()
  await context.close()
})

test('cờ `simulated` thì chip "Có dữ liệu giả lập" cạnh tiêu đề', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockDashboard(page, () => ({ json: dashboardJson({ simulated: true }) }))
  await page.goto('/bao-cao')

  const chip = page.locator('[data-slot="chip"][data-variant="warning"]').filter({ hasText: db.simulated })
  await expect(chip).toBeVisible()
  const headingBox = await heading(page).boundingBox()
  const chipBox = await chip.boundingBox()
  expect(chipBox!.x).toBeGreaterThan(headingBox!.x + headingBox!.width - 1)
  await context.close()
})

test('poll 3 giây hiện số mới; poll lỗi quá 15 giây thì chip "Dữ liệu có thể đã cũ", số cũ vẫn hiện', async ({
  browser,
}) => {
  const { context, page } = await openAsManager(browser)
  await page.clock.install()
  const server = { reshuffle: 22.2 as number | null, down: false }
  await mockDashboard(page, () =>
    server.down ? { abort: true } : { json: dashboardJson({ reshuffle: server.reshuffle }) },
  )
  await page.goto('/bao-cao')
  const value = kpiCard(page, 'RESHUFFLE_RATE').locator('[data-slot="kpi-value"]')
  await expect(value).toHaveText('22,2%')

  // Dữ liệu đổi: lần poll kế (3 giây) mang số mới, có header poll.
  server.reshuffle = 30
  const polled = page.waitForRequest(isDashboard)
  await page.clock.runFor(3_100)
  expect((await polled).headers()['x-mis-poll']).toBe('1')
  await expect(value).toHaveText('30%')

  // Mất kết nối: quá 15 giây kể từ lần lỗi đầu thì chip cũ; số cũ vẫn hiện.
  server.down = true
  await page.clock.runFor(3_100)
  await expect(staleChip(page)).toHaveCount(0)
  await page.clock.runFor(16_000)
  await expect(staleChip(page)).toBeVisible()
  await expect(value).toHaveText('30%')
  await context.close()
})

test('"Mở block" sang D2; "Mở báo cáo" sang S2; subnav "Báo cáo"; Quản lý không có nút thao tác nghiệp vụ', async ({
  browser,
}) => {
  const { context, page } = await openAsManager(browser)
  await mockDashboard(page, () => ({ json: dashboardJson() }))
  await page.goto('/bao-cao')
  await expect(page.locator('[data-kpi]')).toHaveCount(5)

  // Nút trong main: 24 block của heatmap, 5 nút "Định nghĩa", "Xem dạng bảng", "Làm mới". Không nút
  // nào khác (không thao tác nghiệp vụ).
  const main = page.getByRole('main')
  await expect(main.getByRole('button')).toHaveCount(24 + 5 + 1 + 1)
  await expect(main.getByRole('link', { name: db.openReport })).toBeVisible()

  await main.getByRole('link', { name: fill(db.fill.openLabel, { code: 'F5' }), exact: true }).click()
  await expect(page).toHaveURL(/\/bai\/F5$/)

  // S2 (story 8.3 phần A): API báo cáo giả, không phụ thuộc số liệu CSDL.
  await page.route(
    (url) => url.pathname === '/api/reports/kpi',
    (route) =>
      route.fulfill({
        json: { period: { start: hourStart(7, 0), end: hourStart(7, 24) }, kpis: kpis(22.2, 5), simulated: false, generated_at: hourStart(7, 10) },
      }),
  )
  await page.route(
    (url) => url.pathname === '/api/reports/events',
    (route) => route.fulfill({ json: { items: [], next_cursor: null } }),
  )
  await page.goto('/bao-cao')
  // Subnav nhóm "Báo cáo": S1 đang chọn.
  const subnav = page.getByRole('navigation', { name: common.kpiReport.subnav, exact: true })
  await expect(subnav.getByRole('link', { name: common.shell.screens['bao-cao'], exact: true })).toHaveAttribute('aria-current', 'page')
  await page.getByRole('main').getByRole('link', { name: db.openReport }).click()
  await expect(page).toHaveURL(/\/bao-cao\/kpi$/)
  await expect(heading(page)).toHaveText(common.shell.screens['bao-cao-kpi'])
  await expect(subnav.getByRole('link', { name: common.shell.screens['bao-cao-kpi'], exact: true })).toHaveAttribute('aria-current', 'page')
  await expect(subnav.getByRole('link', { name: common.shell.screens['bao-cao'], exact: true })).not.toHaveAttribute('aria-current')
  // Mục "Báo cáo" của menu vẫn đang chọn ở trang con.
  await expect(
    page.getByRole('navigation', { name: common.shell.mainNav }).getByRole('link', { name: common.shell.groups['bao-cao'] }),
  ).toHaveAttribute('aria-current', 'page')
  await context.close()
})

test('lần tải đầu lỗi: thông báo lỗi và "Thử lại"; thử lại thành công thì hiện dashboard', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  const server = { down: true }
  await mockDashboard(page, () => (server.down ? { abort: true } : { json: dashboardJson() }))
  await page.goto('/bao-cao')

  await expect(page.getByText(db.error, { exact: true })).toBeVisible()
  await expect(page.locator('[data-kpi]')).toHaveCount(0)
  server.down = false
  await page.getByRole('button', { name: common.loadError.retry, exact: true }).click()
  await expect(page.locator('[data-kpi]')).toHaveCount(5)
  await context.close()
})

test('Điều độ/Admin mở S1 từ mục "Báo cáo" của menu', async ({ browser }) => {
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await mockDashboard(page, () => ({ json: dashboardJson() }))
  await login(page, DISPATCHER)
  await expect(page).toHaveURL(/\/bai$/)

  const nav = page.getByRole('navigation', { name: common.shell.mainNav })
  await nav.getByRole('link', { name: common.shell.groups['bao-cao'], exact: true }).click()
  await expect(page).toHaveURL(/\/bao-cao$/)
  await expect(heading(page)).toHaveText(common.shell.screens['bao-cao'])
  await expect(page.getByRole('heading', { name: db.kpis.heading, exact: true })).toBeVisible()
  await expect(nav.getByRole('link', { name: common.shell.groups['bao-cao'], exact: true })).toHaveAttribute(
    'aria-current',
    'page',
  )
  await context.close()
})
