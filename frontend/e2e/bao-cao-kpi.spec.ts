import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page } from '@playwright/test'

// I/O Matrix story 8.3 phần A: S2 · Báo cáo KPI (/bao-cao/kpi). Số liệu của CSDL dev và CI khác nhau, nên
// GET /api/reports/kpi và GET /api/reports/events là API giả (page.route) với số liệu cố định; mỗi lần gọi
// được ghi lại để kiểm query gửi lên. "KPI khớp S1", 422 theo trường, quyền 403/401 kiểm ở backend
// (mis/reporting/tests/test_report_api.py).
//
// - Đổi lọc ghi vào URL (và gửi đúng query), mở lại URL thì giữ lọc.
// - "Định nghĩa" mở popover; "Xem dạng bảng" của biểu đồ breakdown.
// - "Trang sau" của nhật ký đẩy cursor vào URL, "Về trang đầu" bỏ cursor.
// - Ba trạng thái màn: đang tải (skeleton), lỗi kèm "Thử lại", không có dữ liệu.
// - Chip "Có dữ liệu giả lập".
// - Subnav S1 ↔ S2.
// - Quản lý không có nút thao tác nghiệp vụ.
//
// Các test trong file chạy nối tiếp; Quản lý đăng nhập một lần rồi dùng lại phiên.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { screens: LabelMap }
  chipFilter: { clear: string }
  x1: { forbidden: { heading: string } }
  loadError: { retry: string }
  kpiReport: {
    subnav: string
    error: string
    empty: string
    simulated: string
    filters: {
      period: string
      zone: string
      vessel: string
      from: string
      to: string
      block: string
      presets: LabelMap
      clear: string
      addBlock: string
    }
    kpis: { definition: string; viewTable: string; viewChart: string; ignored: string; noData: string }
    events: { heading: string; nextPage: string; firstPage: string; reversed: string }
  }
}
const kr = common.kpiReport

const MANAGER = 'e2e-quan-ly'
const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const KPI_PATH = '/api/reports/kpi'
const EVENTS_PATH = '/api/reports/events'

let saved: Awaited<ReturnType<BrowserContext['storageState']>>['cookies'] | undefined

// ---------------------------------------------------------------------------------------
// Dữ liệu giả, cùng dạng KpiReportOut và ReportEventPageOut
// ---------------------------------------------------------------------------------------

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

function kpis(empty = false) {
  const reshuffle = kpi('RESHUFFLE_RATE', 'Tỷ lệ đảo chuyển', empty ? null : 22.2, '%', 9)
  reshuffle.breakdown = [
    { dimension: 'ZONE', key: 'F', label: 'Khu F', value: 25, numerator: 1, denominator: 4 },
    { dimension: 'ZONE', key: 'H', label: 'Khu H', value: 20, numerator: 1, denominator: 5 },
  ]
  const turnaround = kpi('TRUCK_TURNAROUND', 'Thời gian xe trong cảng', empty ? null : 38.5, 'phút')
  turnaround.extra = { p95: empty ? null : 52.5 }
  turnaround.ignored_filters = ['block_codes', 'zone']
  const fill = kpi('YARD_FILL', 'Lấp đầy và tồn bãi', empty ? null : 1.1, '%', empty ? 0 : 3600)
  fill.breakdown = empty
    ? []
    : [
        { dimension: 'ZONE', key: 'F', label: 'Khu F', value: 1.1, numerator: 20, denominator: 1800 },
        { dimension: 'BLOCK', key: 'F5', label: 'F5', value: 1.1, numerator: 20, denominator: 1800 },
      ]
  return [
    reshuffle,
    turnaround,
    kpi('RTG_PRODUCTIVITY', 'Năng suất RTG', empty ? null : 1.8, 'lệnh/giờ'),
    fill,
    kpi('DWELL_TIME', 'Dwell time', null, 'giờ'),
    kpi('ORDERS_BY_STATUS', 'Số lệnh theo trạng thái', empty ? null : 0, 'lệnh', 0),
  ]
}

function reportJson({ simulated = false, empty = false } = {}) {
  return {
    period: { start: '2026-12-07T00:00:00+07:00', end: '2026-12-08T00:00:00+07:00' },
    kpis: kpis(empty),
    simulated,
    generated_at: '2026-12-07T10:00:00+07:00',
  }
}

function event(id: number, reversed = false) {
  return {
    id,
    occurred_at: `2026-12-07T09:${String(id % 60).padStart(2, '0')}:00+07:00`,
    kind: 'PLACE',
    cause: 'ORDER',
    order_code: `L-${100 + id}`,
    order_kind: 'YARD_IN',
    container_number: 'TCXU0759543',
    src: null,
    dst: 'F5-1-1-1',
    rtg_code: 'RTG01',
    suggestion_source: 'SUGGESTION',
    reversed,
    simulated: false,
  }
}

type Answer = { json?: unknown; abort?: boolean; delay?: Promise<void> }

interface Server {
  report: () => Answer
  events: (url: URL) => Answer
  calls: URL[]
}

async function mockReports(page: Page, server: Partial<Server> = {}): Promise<Server> {
  const state: Server = {
    report: server.report ?? (() => ({ json: reportJson() })),
    events:
      server.events ??
      ((url) =>
        url.searchParams.get('cursor') === 'trang-2'
          ? { json: { items: [event(1)], next_cursor: null } }
          : { json: { items: [event(3, true), event(2)], next_cursor: 'trang-2' } }),
    calls: [],
  }
  for (const [path, respond] of [
    [KPI_PATH, () => state.report()],
    [EVENTS_PATH, (url: URL) => state.events(url)],
  ] as const) {
    await page.route(
      (url) => url.pathname === path,
      async (route) => {
        const url = new URL(route.request().url())
        state.calls.push(url)
        const answer = respond(url)
        if (answer.delay) await answer.delay
        if (answer.abort) return route.abort()
        return route.fulfill({ json: answer.json })
      },
    )
  }
  return state
}

// ---------------------------------------------------------------------------------------
// Tiện ích
// ---------------------------------------------------------------------------------------

async function login(page: Page) {
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(MANAGER)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page).toHaveURL(/\/bao-cao$/)
}

async function openAsManager(browser: Browser) {
  expect(saved, 'chưa có phiên Quản lý (test đăng nhập đầu tiên fail?)').toBeDefined()
  const context = await browser.newContext({ viewport: DESKTOP, storageState: { cookies: saved!, origins: [] } })
  return { context, page: await context.newPage() }
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const kpiBlock = (page: Page, code: string) => page.locator(`[data-kpi="${code}"]`)
const lastCall = (server: Server, path: string) => [...server.calls].reverse().find((url) => url.pathname === path)

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Test
// ---------------------------------------------------------------------------------------

test('subnav S1 ↔ S2: từ S1 sang S2 và quay lại; KPI có giá trị, p95, bộ lọc không áp dụng', async ({ browser }) => {
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await mockReports(page)
  await login(page)
  saved = (await context.storageState()).cookies

  const subnav = page.getByRole('navigation', { name: kr.subnav, exact: true })
  await subnav.getByRole('link', { name: common.shell.screens['bao-cao-kpi'], exact: true }).click()
  await expect(page).toHaveURL(/\/bao-cao\/kpi$/)
  await expect(heading(page)).toHaveText(common.shell.screens['bao-cao-kpi'])
  await expect(page.locator('[data-kpi]')).toHaveCount(6)
  await expect(kpiBlock(page, 'RESHUFFLE_RATE').locator('[data-slot="kpi-value"]')).toHaveText('22,2%')
  await expect(kpiBlock(page, 'TRUCK_TURNAROUND').locator('[data-slot="kpi-p95"]')).toContainText('52,5')
  await expect(kpiBlock(page, 'TRUCK_TURNAROUND').locator('[data-slot="kpi-ignored"]')).toHaveText(
    kr.kpis.ignored.replace('{{filters}}', 'block, khu'),
  )
  await expect(kpiBlock(page, 'DWELL_TIME').locator('[data-slot="kpi-value"]')).toHaveText(kr.kpis.noData)
  // Tồn bãi: link "Mở block" sang D2.
  await expect(page.locator('[data-slot="yard-stock"]').getByRole('link')).toHaveCount(1)
  // Không giả lập: không có chip.
  await expect(page.getByText(kr.simulated, { exact: true })).toHaveCount(0)

  await subnav.getByRole('link', { name: common.shell.screens['bao-cao'], exact: true }).click()
  await expect(page).toHaveURL(/\/bao-cao$/)
  await context.close()
})

test('đổi lọc ghi vào URL và gửi đúng query; mở lại URL thì giữ lọc; "Xóa lọc" về mặc định', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  const server = await mockReports(page)
  await page.goto('/bao-cao/kpi')
  await expect(page.locator('[data-kpi]')).toHaveCount(6)

  await page.getByLabel(kr.filters.period, { exact: true }).selectOption('last7')
  await expect(page).toHaveURL(/tu=/)
  await page.getByLabel(kr.filters.zone, { exact: true }).selectOption('H')
  await expect(page).toHaveURL(/khu=H/)
  await expect.poll(() => lastCall(server, KPI_PATH)?.searchParams.get('zone')).toBe('H')
  const sent = lastCall(server, KPI_PATH)!
  expect(sent.searchParams.get('start')).toMatch(/T00:00:00\+07:00$/)
  expect(sent.searchParams.get('end')).toMatch(/T00:00:00\+07:00$/)
  await expect.poll(() => lastCall(server, EVENTS_PATH)?.searchParams.get('zone')).toBe('H')

  // Mở lại đúng URL: lọc vẫn còn.
  const url = page.url()
  await page.goto('about:blank')
  await page.goto(url)
  await expect(page.getByLabel(kr.filters.zone, { exact: true })).toHaveValue('H')
  await expect(page.getByLabel(kr.filters.period, { exact: true })).toHaveValue('last7')

  await page.getByRole('button', { name: kr.filters.clear, exact: true }).click()
  await expect(page).toHaveURL(/\/bao-cao\/kpi$/)
  await context.close()
})

test('"Định nghĩa" mở popover; "Xem dạng bảng" đổi biểu đồ sang bảng', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockReports(page)
  await page.goto('/bao-cao/kpi')

  const block = kpiBlock(page, 'RESHUFFLE_RATE')
  const trigger = block.getByRole('button', { name: `${kr.kpis.definition}: Tỷ lệ đảo chuyển`, exact: true })
  await trigger.focus()
  await page.keyboard.press('Enter')
  const popover = page.locator('[data-slot="definition-popover"]')
  await expect(popover).toContainText('Định nghĩa của Tỷ lệ đảo chuyển.')
  await page.keyboard.press('Escape')
  await expect(trigger).toBeFocused()

  await expect(block.locator('[data-slot="chart"]')).toBeVisible()
  await block.getByRole('button', { name: `${kr.kpis.viewTable}: Tỷ lệ đảo chuyển`, exact: true }).click()
  const table = block.getByRole('region', { name: 'Tỷ lệ đảo chuyển' })
  await expect(table.locator('tbody tr')).toHaveCount(2)
  await expect(table.locator('tbody tr').first()).toContainText('Khu F')
  await block.getByRole('button', { name: `${kr.kpis.viewChart}: Tỷ lệ đảo chuyển`, exact: true }).click()
  await expect(block.locator('[data-slot="chart"]')).toBeVisible()
  await context.close()
})

test('nhật ký: chip "Đã hoàn tác", "Trang sau" đẩy cursor vào URL, "Về trang đầu" bỏ cursor', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  const server = await mockReports(page)
  await page.goto('/bao-cao/kpi')

  const log = page.locator('[data-slot="event-log"]')
  await expect(log.locator('tbody tr')).toHaveCount(2)
  await expect(log.getByText(kr.events.reversed, { exact: true })).toHaveCount(1)
  await log.getByRole('button', { name: kr.events.nextPage }).click()
  await expect(page).toHaveURL(/trang=trang-2/)
  await expect(log.locator('tbody tr')).toHaveCount(1)
  await expect.poll(() => lastCall(server, EVENTS_PATH)?.searchParams.get('cursor')).toBe('trang-2')
  await log.getByRole('button', { name: kr.events.firstPage, exact: true }).click()
  await expect(page).not.toHaveURL(/trang=/)
  await expect(log.locator('tbody tr')).toHaveCount(2)
  await context.close()
})

test('ba trạng thái: skeleton khi đang tải, lỗi kèm "Thử lại", không có dữ liệu', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  let release: () => void = () => {}
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  const server = { mode: 'slow' as 'slow' | 'down' | 'empty' }
  await mockReports(page, {
    report: () =>
      server.mode === 'slow'
        ? { json: reportJson(), delay: held }
        : server.mode === 'down'
          ? { abort: true }
          : { json: reportJson({ empty: true }) },
    // Đang tải: nhật ký có một dòng; lỗi và rỗng: nhật ký rỗng (thử lại thành công thì cả màn rỗng).
    events: () => (server.mode === 'slow' ? { json: { items: [event(1)], next_cursor: null } } : { json: { items: [], next_cursor: null } }),
  })
  await page.goto('/bao-cao/kpi')
  await expect(page.locator('[data-slot="report-skeleton"]')).toBeVisible()
  release()
  await expect(page.locator('[data-kpi]')).toHaveCount(6)

  server.mode = 'down'
  await page.goto('/bao-cao/kpi?khu=F')
  await expect(page.getByText(kr.error, { exact: true })).toBeVisible()
  server.mode = 'empty'
  await page.getByRole('button', { name: common.loadError.retry, exact: true }).click()
  await expect(page.locator('[data-slot="report-empty"]')).toHaveText(kr.empty)
  await context.close()
})

test('cờ `simulated` thì chip "Có dữ liệu giả lập" cạnh tiêu đề', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockReports(page, { report: () => ({ json: reportJson({ simulated: true }) }) })
  await page.goto('/bao-cao/kpi')

  await expect(page.locator('[data-slot="chip"][data-variant="warning"]').filter({ hasText: kr.simulated })).toBeVisible()
  await context.close()
})

test('Quản lý không có nút thao tác nghiệp vụ: chỉ lọc, định nghĩa, xem dạng bảng, trang', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockReports(page)
  await page.goto('/bao-cao/kpi')
  await expect(page.locator('[data-kpi]')).toHaveCount(6)

  const main = page.getByRole('main')
  // 6 "Định nghĩa", 2 "Xem dạng bảng" (hai KPI có breakdown), chip "Thêm block", "Trang sau".
  await expect(main.getByRole('button')).toHaveCount(6 + 2 + 1 + 1)
  await expect(main.getByRole('button', { name: kr.filters.addBlock, exact: true })).toBeVisible()
  await context.close()
})

test('chọn block, xóa chip, chọn chuyến, tự chọn ngày: URL và query gửi lên theo đúng lọc', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  const server = await mockReports(page)
  await page.route(
    (url) => url.pathname === '/api/vessel-visits',
    (route) =>
      route.fulfill({
        json: {
          count: 1,
          items: [
            {
              id: 77,
              vessel_name: 'MIS STAR',
              voyage_no: '026N',
              line: 'MIS',
              berth: 1,
              eta: '2026-12-08T08:00:00Z',
              etb: '2026-12-08T10:00:00Z',
              etd: '2026-12-09T10:00:00Z',
              cutoff: '2026-12-08T02:00:00Z',
              cancelled_at: null,
              version: 1,
            },
          ],
        },
      }),
  )
  await page.goto('/bao-cao/kpi')
  await expect(page.locator('[data-kpi]')).toHaveCount(6)

  // Block: chọn F5 và H2, rồi xóa chip F5; focus không rơi về <body>.
  for (const code of ['F5', 'H2']) {
    await page.getByRole('button', { name: kr.filters.addBlock, exact: true }).click()
    await page.getByRole('button', { name: code, exact: true }).click()
  }
  await expect(page).toHaveURL(/block=/)
  await expect.poll(() => lastCall(server, KPI_PATH)?.searchParams.getAll('block_codes')).toEqual(['F5', 'H2'])
  await page
    .getByRole('button', { name: common.chipFilter.clear.replace('{{label}}', kr.filters.block).replace('{{value}}', 'F5'), exact: true })
    .click()
  await expect.poll(() => lastCall(server, EVENTS_PATH)?.searchParams.getAll('block_codes')).toEqual(['H2'])
  await expect(page.locator('body')).not.toBeFocused()

  // Đổi sang khu F: block H2 của khu kia bị bỏ.
  await page.getByLabel(kr.filters.zone, { exact: true }).selectOption('F')
  await expect.poll(() => lastCall(server, KPI_PATH)?.searchParams.getAll('block_codes')).toEqual([])
  await expect(page).not.toHaveURL(/block=/)

  // Chuyến: chọn theo mã chuyến.
  await page.getByLabel(kr.filters.vessel, { exact: true }).selectOption('77')
  await expect(page).toHaveURL(/chuyen=77/)
  await expect.poll(() => lastCall(server, KPI_PATH)?.searchParams.get('vessel_visit_id')).toBe('77')

  // Tự chọn ngày: 01/12 tới 03/12 (ô ngày không nhận ngày sau hôm nay).
  await expect(page.getByLabel(kr.filters.to, { exact: true })).toHaveAttribute('max', /^\d{4}-\d{2}-\d{2}$/)
  await page.getByLabel(kr.filters.from, { exact: true }).fill('2026-12-01')
  await page.getByLabel(kr.filters.to, { exact: true }).fill('2026-12-03')
  await expect(page).toHaveURL(/tu=.*2026-12-01/)
  await expect.poll(() => lastCall(server, KPI_PATH)?.searchParams.get('start')).toBe('2026-12-01T00:00:00+07:00')
  await expect.poll(() => lastCall(server, KPI_PATH)?.searchParams.get('end')).toBe('2026-12-04T00:00:00+07:00')
  await expect(page.getByLabel(kr.filters.period, { exact: true })).toHaveValue('custom')
  await context.close()
})

test('422 `cursor` của nhật ký: thông báo và "Về trang đầu" bỏ `trang`', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await page.route(
    (url) => url.pathname === EVENTS_PATH && url.searchParams.get('cursor') === 'hong',
    (route) =>
      route.fulfill({
        status: 422,
        json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { cursor: ['Con trỏ trang không hợp lệ.'] } },
      }),
  )
  await mockReports(page)
  await page.goto('/bao-cao/kpi?trang=hong')

  await expect(page.getByRole('alert').filter({ hasText: 'Con trỏ trang không hợp lệ.' })).toBeVisible()
  await page.getByRole('button', { name: kr.events.firstPage, exact: true }).click()
  await expect(page).not.toHaveURL(/trang=/)
  await expect(page.locator('[data-slot="event-log"] tbody tr')).toHaveCount(2)
  await context.close()
})

test('422 `vessel_visit_id`: thông điệp dưới ô chọn chuyến', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  const invalid = {
    status: 422,
    json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { vessel_visit_id: ['Không có chuyến tàu này.'] } },
  }
  for (const path of [KPI_PATH, EVENTS_PATH]) {
    await page.route(
      (url) => url.pathname === path,
      (route) => route.fulfill(invalid),
    )
  }
  await page.goto('/bao-cao/kpi?chuyen=999999')

  const vessel = page.getByLabel(kr.filters.vessel, { exact: true })
  await expect(vessel).toHaveAttribute('aria-invalid', 'true')
  await expect(page.getByText('Không có chuyến tàu này.', { exact: true })).toBeVisible()
  await context.close()
})

test('vai trò không xem được (GATE) mở /bao-cao/kpi thì thấy X1 và không gọi API báo cáo', async ({ browser }) => {
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  const calls: string[] = []
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (path.startsWith('/api/reports/')) calls.push(path)
  })
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill('e2e-gate')
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page).not.toHaveURL(/dang-nhap/)

  await page.goto('/bao-cao/kpi')
  await expect(heading(page)).toHaveText(common.x1.forbidden.heading)
  expect(calls).toEqual([])
  await context.close()
})
