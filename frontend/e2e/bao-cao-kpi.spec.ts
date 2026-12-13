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
// - Quản lý không có nút thao tác nghiệp vụ ngoài "Xuất Excel"/"Xuất PDF".
// - Xuất (story 8.3 phần B, API xuất cũng giả): bấm "Xuất Excel" thì nút hiện "Đang xuất…" rồi tự tải file;
//   lỗi kèm "Thử lại"; khoảng không có dữ liệu thì chỉ có câu báo. File thật (4 sheet, PDF có font) kiểm ở
//   backend (mis/reporting/tests/test_export.py).
// - Xuất CSV cho AI (story 8.5 phần B, API giả): Điều độ/Quản trị thấy nút thứ ba, bấm thì gửi bộ lọc tới
//   POST /api/reports/ai-exports (không có `format`), rồi tự tải file .csv; Quản lý không thấy nút. CSV
//   khớp JSON của API ngoài kiểm ở backend (mis/reporting/tests/test_ai_export.py).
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
    export: {
      button: string
      formats: LabelMap
      running: string
      doneTruncatedAi: string
      notices: LabelMap
    }
  }
}
const kr = common.kpiReport

const MANAGER = 'e2e-quan-ly'
const DISPATCHER = 'e2e-dieu-do'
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

async function login(page: Page, username = MANAGER) {
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  // Quản lý vào thẳng S1; Điều độ/Quản trị vào D1 (sơ đồ bãi).
  await expect(page).toHaveURL(username === MANAGER ? /\/bao-cao$/ : /\/bai$/)
}

async function openAsManager(browser: Browser) {
  expect(saved, 'chưa có phiên Quản lý (test đăng nhập đầu tiên fail?)').toBeDefined()
  const context = await browser.newContext({ viewport: DESKTOP, storageState: { cookies: saved!, origins: [] } })
  return { context, page: await context.newPage() }
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const kpiBlock = (page: Page, code: string) => page.locator(`[data-kpi="${code}"]`)
const lastCall = (server: Server, path: string) => [...server.calls].reverse().find((url) => url.pathname === path)
const exportButton = (page: Page, format: 'XLSX' | 'PDF' | 'AI_CSV') =>
  page.getByRole('button', { name: kr.export.button.replace('{{format}}', kr.export.formats[format]), exact: true })
const exportArea = (page: Page) => page.locator('[data-slot="report-export"]')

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

  // "30 ngày" không trùng khoảng với mốc nào khác ("7 ngày" trùng "Tuần này" vào Chủ nhật).
  await page.getByLabel(kr.filters.period, { exact: true }).selectOption('last30')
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
  await expect(page.getByLabel(kr.filters.period, { exact: true })).toHaveValue('last30')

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

test('Quản lý thấy "Xuất Excel", "Xuất PDF"; ngoài ra chỉ lọc, định nghĩa, xem dạng bảng, trang', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockReports(page)
  await page.goto('/bao-cao/kpi')
  await expect(page.locator('[data-kpi]')).toHaveCount(6)

  const main = page.getByRole('main')
  // 6 "Định nghĩa", 2 "Xem dạng bảng" (hai KPI có breakdown), chip "Thêm block", "Trang sau", 2 nút xuất.
  await expect(main.getByRole('button')).toHaveCount(6 + 2 + 1 + 1 + 2)
  await expect(exportButton(page, 'XLSX')).toBeVisible()
  await expect(exportButton(page, 'PDF')).toBeVisible()
  // "Xuất CSV cho AI" chỉ dành cho Điều độ/Quản trị (story 8.5 phần B).
  await expect(exportButton(page, 'AI_CSV')).toHaveCount(0)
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
    // Chờ màn đọc lại theo block vừa chọn (URL đổi trước khi màn vẽ lại) rồi mới chọn tiếp: lần chọn sau
    // tính từ lọc đang có.
    await expect.poll(() => lastCall(server, KPI_PATH)?.searchParams.getAll('block_codes')).toContain(code)
  }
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
  // Chờ màn đọc lại theo ngày đầu mới (URL đổi trước khi màn vẽ lại) rồi mới đổi ngày cuối: lần đổi sau
  // tính từ khoảng đang có.
  await expect.poll(() => lastCall(server, KPI_PATH)?.searchParams.get('start')).toBe('2026-12-01T00:00:00+07:00')
  await page.getByLabel(kr.filters.to, { exact: true }).fill('2026-12-03')
  await expect(page).toHaveURL(/tu=2026-12-01&den=2026-12-03/)
  await expect.poll(() => lastCall(server, KPI_PATH)?.searchParams.get('start')).toBe('2026-12-01T00:00:00+07:00')
  await expect.poll(() => lastCall(server, KPI_PATH)?.searchParams.get('end')).toBe('2026-12-04T00:00:00+07:00')
  await expect(page.getByLabel(kr.filters.period, { exact: true })).toHaveValue('custom')
  await context.close()
})

test('422 `cursor` của nhật ký: thông báo và "Về trang đầu" bỏ `trang`', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  // Route đăng ký sau được hỏi trước: đặt 422 sau mockReports.
  await mockReports(page)
  await page.route(
    (url) => url.pathname === EVENTS_PATH && url.searchParams.get('cursor') === 'hong',
    (route) =>
      route.fulfill({
        status: 422,
        json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { cursor: ['Con trỏ trang không hợp lệ.'] } },
      }),
  )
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
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill('e2e-vao-thang')
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page).not.toHaveURL(/dang-nhap/)

  await page.goto('/bao-cao/kpi')
  await expect(heading(page)).toHaveText(common.x1.forbidden.heading)
  expect(calls).toEqual([])
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Xuất Excel/PDF (story 8.3 phần B): API xuất giả
// ---------------------------------------------------------------------------------------

const EXPORTS_PATH = '/api/reports/exports'
const AI_EXPORTS_PATH = '/api/reports/ai-exports'
const XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

/** Ngày (YYYY-MM-DD) theo giờ Việt Nam, cách hôm nay `offset` ngày: mặc định của S2 là hôm nay. */
function vietnamDay(offset: number): string {
  return new Date(Date.now() + 7 * 3_600_000 + offset * 86_400_000).toISOString().slice(0, 10)
}

type ExportTask = Record<string, unknown>

function exportTask(id: number, extra: ExportTask = {}): ExportTask {
  return {
    id,
    format: 'XLSX',
    status: 'RUNNING',
    progress_done: 1,
    progress_total: null,
    error: null,
    file_name: null,
    rows: null,
    truncated: false,
    simulated: false,
    ready: false,
    expired: false,
    ...extra,
  }
}

interface ExportServer {
  /** Trả lời POST: `abort` là lỗi mạng. */
  start: () => { taskId: number } | { abort: true }
  /** Trạng thái việc mỗi lần GET; null là lỗi máy chủ (500). */
  status: (taskId: number) => ExportTask | null
  /** HTTP status của GET .../file: 200 trả file, 404 là file đã bị dọn. */
  file: () => 200 | 404
  statusReads: number
  posts: { body: Record<string, unknown>; key: string | null }[]
  downloads: number
}

async function mockExports(page: Page, server: Partial<ExportServer> = {}): Promise<ExportServer> {
  const state: ExportServer = {
    start: server.start ?? (() => ({ taskId: 77 })),
    status: server.status ?? ((taskId) => exportTask(taskId)),
    file: server.file ?? (() => 200),
    statusReads: 0,
    posts: [],
    downloads: 0,
  }
  await page.route(
    (url) => url.pathname === EXPORTS_PATH || url.pathname.startsWith(`${EXPORTS_PATH}/`),
    async (route) => {
      const request = route.request()
      const url = new URL(request.url())
      if (request.method() === 'POST' && url.pathname === EXPORTS_PATH) {
        state.posts.push({ body: request.postDataJSON() as Record<string, unknown>, key: request.headers()['idempotency-key'] ?? null })
        const answer = state.start()
        if ('abort' in answer) return route.abort()
        return route.fulfill({ status: 202, json: { task_id: answer.taskId } })
      }
      const match = /^\/api\/reports\/exports\/(\d+)(\/file)?$/.exec(url.pathname)
      if (!match) return route.fulfill({ status: 404, json: { code: 'NOT_FOUND', message: 'Không tìm thấy.' } })
      const taskId = Number(match[1])
      if (match[2]) {
        state.downloads += 1
        if (state.file() === 404) {
          return route.fulfill({ status: 404, json: { code: 'NOT_FOUND', message: 'Không tìm thấy.' } })
        }
        return route.fulfill({
          status: 200,
          body: Buffer.from('PK\u0003\u0004 xlsx giả'),
          headers: {
            'Content-Type': XLSX_TYPE,
            'Content-Disposition': 'attachment; filename="bao-cao-kpi_2026-12-07_2026-12-07.xlsx"',
            'Cache-Control': 'private, no-store',
          },
        })
      }
      state.statusReads += 1
      const task = state.status(taskId)
      if (task === null) return route.fulfill({ status: 500, json: { code: 'INTERNAL_ERROR', message: 'Lỗi máy chủ.' } })
      return route.fulfill({ json: task })
    },
  )
  return state
}

test('"Xuất Excel": nút hiện "Đang xuất…", gửi bộ lọc lúc bấm, xong thì tự tải file', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockReports(page)
  let done = false
  const server = await mockExports(page, {
    status: (taskId) =>
      done
        ? exportTask(taskId, {
            status: 'DONE',
            progress_done: 4,
            progress_total: 4,
            file_name: 'bao-cao-kpi_2026-12-07_2026-12-07.xlsx',
            rows: 2,
            ready: true,
          })
        : exportTask(taskId),
  })
  await page.goto('/bao-cao/kpi?khu=F')
  await expect(page.locator('[data-kpi]')).toHaveCount(6)

  await exportButton(page, 'XLSX').click()
  const running = exportArea(page).getByRole('button', { name: kr.export.running, exact: true })
  await expect(running).toBeVisible()
  await expect(running).toHaveAttribute('aria-busy', 'true')
  // Nút còn lại chờ: không xếp việc thứ hai.
  await expect(exportButton(page, 'PDF')).toHaveAttribute('aria-disabled', 'true')
  await expect.poll(() => server.posts.length).toBe(1)
  expect(server.posts[0].body).toMatchObject({
    format: 'XLSX',
    zone: 'F',
    start: `${vietnamDay(0)}T00:00:00+07:00`,
    end: `${vietnamDay(1)}T00:00:00+07:00`,
  })
  expect(server.posts[0].key).not.toBeNull()

  const download = page.waitForEvent('download')
  done = true
  expect((await download).suggestedFilename()).toBe('bao-cao-kpi_2026-12-07_2026-12-07.xlsx')
  await expect(exportButton(page, 'XLSX')).toBeVisible()
  expect(server.downloads).toBe(1)
  await context.close()
})

test('xuất lỗi: câu báo cạnh nút kèm "Thử lại"; thử lại thì xếp việc lại', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockReports(page)
  const mode = { start: 'down' as 'down' | 'up' }
  const server = await mockExports(page, {
    start: () => (mode.start === 'down' ? { abort: true } : { taskId: 78 }),
    status: (taskId) =>
      exportTask(taskId, { status: 'FAILED', error: { code: 'INTERNAL_ERROR', message: 'Lỗi máy chủ.' } }),
  })
  await page.goto('/bao-cao/kpi')
  await expect(page.locator('[data-kpi]')).toHaveCount(6)

  await exportButton(page, 'PDF').click()
  const area = exportArea(page)
  await expect(area.getByText(kr.export.notices.startFailed, { exact: true })).toBeVisible()
  mode.start = 'up'
  await area.getByRole('button', { name: common.loadError.retry, exact: true }).click()
  await expect(area.getByText(kr.export.notices.failed, { exact: true })).toBeVisible()
  await expect(area.getByText('Lỗi máy chủ.', { exact: true })).toBeVisible()
  await expect(area.getByRole('button', { name: common.loadError.retry, exact: true })).toBeVisible()
  // Lỗi mạng gửi lại cùng Idempotency-Key.
  expect(server.posts.map((post) => post.body.format)).toEqual(['PDF', 'PDF'])
  expect(server.posts[1].key).toBe(server.posts[0].key)
  await context.close()
})

test('khoảng không có dữ liệu: chỉ hiện câu báo, không có "Thử lại"', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockReports(page)
  await mockExports(page, {
    status: (taskId) =>
      exportTask(taskId, {
        status: 'FAILED',
        error: { code: 'REPORT_NO_DATA', message: 'Không có dữ liệu trong khoảng đã chọn để xuất.' },
      }),
  })
  await page.goto('/bao-cao/kpi')
  await expect(page.locator('[data-kpi]')).toHaveCount(6)

  await exportButton(page, 'XLSX').click()
  const area = exportArea(page)
  await expect(area.getByText(kr.export.notices.noData, { exact: true })).toBeVisible()
  await expect(area.getByRole('button', { name: common.loadError.retry, exact: true })).toHaveCount(0)
  await expect(exportButton(page, 'XLSX')).toBeVisible()
  await context.close()
})

test('file bị dọn sau lần đọc DONE (404): "Thử lại" đọc lại trạng thái, báo hết hạn, rồi xuất lại', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockReports(page)
  const ids = [80, 81]
  const server = await mockExports(page, {
    start: () => ({ taskId: ids.shift() ?? 99 }),
    file: () => 404,
    // Việc 80: hai lần đọc đầu (lần đầu, lần đọc lại tự động sau 404) còn báo có file; sau đó đã bị dọn.
    // Việc xuất lại (81) đang chạy.
    status: (taskId) => {
      if (taskId !== 80) return exportTask(taskId)
      const done = { status: 'DONE', file_name: 'bao-cao-kpi.xlsx', rows: 2 }
      return server.statusReads <= 2
        ? exportTask(taskId, { ...done, ready: true })
        : exportTask(taskId, { ...done, ready: false, expired: true })
    },
  })
  await page.goto('/bao-cao/kpi?khu=H')
  await expect(page.locator('[data-kpi]')).toHaveCount(6)

  await exportButton(page, 'XLSX').click()
  const area = exportArea(page)
  const retry = area.getByRole('button', { name: common.loadError.retry, exact: true })
  await expect(area.getByText(kr.export.notices.downloadFailed, { exact: true })).toBeVisible()
  const reads = server.statusReads
  await retry.click()
  await expect(area.getByText(kr.export.notices.expired, { exact: true })).toBeVisible()
  // Đọc lại trạng thái, không tải lại file không còn.
  expect(server.statusReads).toBeGreaterThan(reads)
  expect(server.downloads).toBe(1)

  await retry.click()
  await expect.poll(() => server.posts.length).toBe(2)
  const [first, again] = server.posts
  expect(again.body).toEqual(first.body)
  expect(again.body).toMatchObject({ format: 'XLSX', zone: 'H' })
  expect(again.key).not.toBe(first.key)
  await context.close()
})

test('không đọc được trạng thái việc xuất: câu báo kèm "Thử lại"; đọc lại được thì tải file', async ({ browser }) => {
  const { context, page } = await openAsManager(browser)
  await mockReports(page)
  const mode = { status: 'down' as 'down' | 'up' }
  const server = await mockExports(page, {
    status: (taskId) =>
      mode.status === 'down'
        ? null
        : exportTask(taskId, {
            status: 'DONE',
            file_name: 'bao-cao-kpi_2026-12-07_2026-12-07.xlsx',
            rows: 2,
            ready: true,
          }),
  })
  await page.goto('/bao-cao/kpi')
  await expect(page.locator('[data-kpi]')).toHaveCount(6)

  await exportButton(page, 'XLSX').click()
  const area = exportArea(page)
  await expect(area.getByText(kr.export.notices.statusFailed, { exact: true })).toBeVisible()
  // Nút thôi "Đang xuất…": bấm lại được.
  await expect(exportButton(page, 'XLSX')).toBeVisible()
  await expect(exportButton(page, 'PDF')).not.toHaveAttribute('aria-disabled', 'true')

  mode.status = 'up'
  const reads = server.statusReads
  const download = page.waitForEvent('download')
  await area.getByRole('button', { name: common.loadError.retry, exact: true }).click()
  expect((await download).suggestedFilename()).toBe('bao-cao-kpi_2026-12-07_2026-12-07.xlsx')
  expect(server.statusReads).toBeGreaterThan(reads)
  expect(server.posts).toHaveLength(1)
  await context.close()
})

test('Điều độ/Quản trị: "Xuất CSV cho AI" gửi bộ lọc tới endpoint riêng, "Đang xuất…", rồi tự tải file .csv', async ({
  browser,
}) => {
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await login(page, DISPATCHER)
  await mockReports(page)
  let done = false
  const server = await mockExports(page, {
    status: (taskId) =>
      done
        ? exportTask(taskId, {
            format: 'AI_CSV',
            status: 'DONE',
            file_name: 'du-lieu-ai_2026-12-07_2026-12-07.csv',
            rows: 3,
            ready: true,
          })
        : exportTask(taskId, { format: 'AI_CSV' }),
  })
  const aiPosts: { body: Record<string, unknown>; key: string | null }[] = []
  // Đăng ký sau `mockExports` nên được ưu tiên cho hai đường này.
  await page.route(
    (url) => url.pathname === AI_EXPORTS_PATH,
    async (route) => {
      const request = route.request()
      aiPosts.push({ body: request.postDataJSON() as Record<string, unknown>, key: request.headers()['idempotency-key'] ?? null })
      return route.fulfill({ status: 202, json: { task_id: 91 } })
    },
  )
  await page.route(
    (url) => url.pathname === `${EXPORTS_PATH}/91/file`,
    async (route) =>
      route.fulfill({
        status: 200,
        body: Buffer.from('\uFEFFvisit_id,container_number\r\n1,MSCU1234565\r\n'),
        headers: {
          'Content-Type': 'text/csv; charset=utf-8',
          'Content-Disposition': 'attachment; filename="du-lieu-ai_2026-12-07_2026-12-07.csv"',
          'Cache-Control': 'private, no-store',
        },
      }),
  )
  await page.goto('/bao-cao/kpi?khu=H')
  await expect(page.locator('[data-kpi]')).toHaveCount(6)
  await expect(exportButton(page, 'XLSX')).toBeVisible()
  await expect(exportButton(page, 'PDF')).toBeVisible()

  await exportButton(page, 'AI_CSV').click()
  const running = exportArea(page).getByRole('button', { name: kr.export.running, exact: true })
  await expect(running).toBeVisible()
  await expect(exportButton(page, 'XLSX')).toHaveAttribute('aria-disabled', 'true')
  await expect.poll(() => aiPosts.length).toBe(1)
  expect(aiPosts[0].body).toMatchObject({
    zone: 'H',
    start: `${vietnamDay(0)}T00:00:00+07:00`,
    end: `${vietnamDay(1)}T00:00:00+07:00`,
  })
  expect(aiPosts[0].body).not.toHaveProperty('format')
  expect(aiPosts[0].key).not.toBeNull()
  // Không đi qua POST /api/reports/exports.
  expect(server.posts).toHaveLength(0)

  const download = page.waitForEvent('download')
  done = true
  expect((await download).suggestedFilename()).toBe('du-lieu-ai_2026-12-07_2026-12-07.csv')
  await expect(exportButton(page, 'AI_CSV')).toBeVisible()
  await context.close()
})

test('Điều độ/Quản trị: xuất CSV cho AI bị cắt ở trần thì câu báo "đã cắt" kèm số lượt', async ({ browser }) => {
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await login(page, DISPATCHER)
  await mockReports(page)
  const name = 'du-lieu-ai_2026-12-07_2026-12-07.csv'
  await mockExports(page, {
    status: (taskId) =>
      exportTask(taskId, { format: 'AI_CSV', status: 'DONE', file_name: name, rows: 2, truncated: true, ready: true }),
  })
  await page.route(
    (url) => url.pathname === AI_EXPORTS_PATH,
    async (route) => route.fulfill({ status: 202, json: { task_id: 92 } }),
  )
  await page.route(
    (url) => url.pathname === `${EXPORTS_PATH}/92/file`,
    async (route) =>
      route.fulfill({
        status: 200,
        body: Buffer.from('visit_id\r\n1\r\n2\r\n'),
        headers: {
          'Content-Type': 'text/csv; charset=utf-8',
          'Content-Disposition': `attachment; filename="${name}"`,
          'Cache-Control': 'private, no-store',
        },
      }),
  )
  await page.goto('/bao-cao/kpi')
  await expect(page.locator('[data-kpi]')).toHaveCount(6)

  const download = page.waitForEvent('download')
  await exportButton(page, 'AI_CSV').click()
  expect((await download).suggestedFilename()).toBe(name)
  const text = kr.export.doneTruncatedAi.replace('{{name}}', name).replace('{{rows}}', '2')
  await expect(exportArea(page).getByText(text, { exact: true })).toBeVisible()
  await context.close()
})
