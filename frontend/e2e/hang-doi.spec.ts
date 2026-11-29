import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request } from '@playwright/test'

import { containerCheckDigit } from '../src/lib/container-number.ts'

// I/O Matrix story 4.4 phần B: D5 · Hàng đợi (/hang-doi) của Điều độ/Quản trị và Quản lý.
//
// - Hàng đợi của CSDL dev và CI khác nhau, nên cột, lọc, luật cập nhật trực tiếp ("n lệnh mới" khi
//   đang thao tác, nhãn "Mới", câu aria-live), tạm dừng, trống và lỗi kiểm bằng GET
//   /api/work-orders/queue và GET /api/equipment giả (page.route). Vòng poll dùng page.clock để không
//   phải chờ thật.
// - Một test đi tới API thật (chỉ đọc), không giả: bảng khớp danh sách máy chủ trả cho Điều độ.
//
// Các test chạy nối tiếp. Mỗi vai trò đăng nhập một lần (`sessionOf`), các test sau dùng lại phiên.
// Chữ giao diện đọc từ file dịch; nhãn và câu của máy chủ ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  chipFilter: { clear: string }
  freshness: { refresh: string; paused: string; pausedAt: string }
  loadError: { retry: string }
  shell: { mainNav: string; screens: LabelMap }
  x1: { forbidden: { heading: string } }
  queue: {
    error: string
    tableLabel: string
    empty: string
    emptyRtg: string
    emptyNoRtg: string
    total: string
    partial: string
    columns: LabelMap
    noRtg: string
    dash: string
    new: string
    source: LabelMap
    filter: { label: string; all: string; none: string }
    pending: { new: string; update: string }
    announce: { added: string; removed: string; pendingNew: string; pendingUpdate: string }
    pause: string
    resume: string
  }
}
const q = common.queue
const screens = common.shell.screens

type RoleKey = 'DISPATCHER_ADMIN' | 'MANAGER' | 'GATE' | 'CUSTOMER'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bai' },
  // Đăng nhập ở cỡ máy tính: GATE từ 1024px vào G6 (story 3.5 phần B).
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich' },
}

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const QUEUE_PATH = '/api/work-orders/queue'
const EQUIPMENT_PATH = '/api/equipment'

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Dữ liệu giả, cùng dạng WorkOrderQueueOut
// ---------------------------------------------------------------------------------------

type Status = 'PLANNING' | 'PENDING_APPROVAL' | 'RELEASED' | 'IN_PROGRESS' | 'SUSPENDED'
type Source = 'MANUAL' | 'SUGGESTION' | 'FALLBACK'

const STATUS_LABELS: Record<Status, string> = {
  PLANNING: 'Lập kế hoạch',
  PENDING_APPROVAL: 'Chờ duyệt',
  RELEASED: 'Đã phát hành',
  IN_PROGRESS: 'Đang làm',
  SUSPENDED: 'Tạm dừng',
}

interface ItemJson {
  id: number
  code: string
  kind: string
  kind_label: string
  status: Status
  status_label: string
  container: { id: number; number: string; number_display: string }
  source: ReturnType<typeof slot> | null
  target: ReturnType<typeof slot> | null
  rtg_code: string | null
  target_source: Source | null
  priority_reason: string
  issue: string | null
  created_at: string
  version: number
}

function slot(code: string) {
  const [block, bay, row, tier] = code.split('-')
  return { code, block_code: block, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

/** Số container hợp lệ (đúng chữ số kiểm tra) từ sê-ri. */
function containerOf(id: number) {
  const prefix = `TCXU${String(75_950 + id).padStart(6, '0')}`
  const number = `${prefix}${containerCheckDigit(prefix)}`
  return { id: 900 + id, number, number_display: `${number.slice(0, 4)} ${number.slice(4, 10)} ${number.slice(10)}` }
}

function item(id: number, extra: Partial<ItemJson> = {}): ItemJson {
  const status = extra.status ?? 'RELEASED'
  return {
    id,
    code: `L-${String(900 + id).padStart(4, '0')}`,
    kind: 'TRANSFER',
    kind_label: 'Dời container',
    status,
    status_label: STATUS_LABELS[status],
    container: containerOf(id),
    source: slot('F5-31-2-1'),
    target: slot('F6-12-3-1'),
    rtg_code: 'RTG-07',
    target_source: 'MANUAL',
    priority_reason: `Tạo lúc 10:${String(id).padStart(2, '0')}`,
    issue: null,
    created_at: '2026-11-29T03:00:00Z',
    version: 1,
    ...extra,
  }
}

/** Ba lệnh mẫu, đúng thứ tự máy chủ: lệnh xếp tàu gần cut-off, lệnh tạm dừng chưa có RTG, lệnh dời. */
function sampleItems(): ItemJson[] {
  return [
    item(31, {
      kind: 'LOAD',
      kind_label: 'Xếp tàu',
      status: 'IN_PROGRESS',
      status_label: STATUS_LABELS.IN_PROGRESS,
      target_source: 'SUGGESTION',
      priority_reason: 'Cut-off còn 4 giờ 20 phút',
    }),
    item(32, {
      status: 'SUSPENDED',
      status_label: STATUS_LABELS.SUSPENDED,
      rtg_code: null,
      target: null,
      target_source: null,
      issue: 'Vi phạm HC-2: ô F6-12-3-1 đang được giữ cho lệnh L-0930.',
    }),
    item(33, { rtg_code: 'RTG-03', target_source: 'FALLBACK', status: 'PLANNING', status_label: STATUS_LABELS.PLANNING }),
  ]
}

const EQUIPMENT = {
  count: 3,
  items: [
    { code: 'RTG-03', type: 'RTG', status: 'ACTIVE', blocks: ['F5'], version: 1 },
    { code: 'QC15', type: 'STS', status: 'ACTIVE', blocks: [], version: 1 },
    { code: 'RTG-07', type: 'RTG', status: 'MAINTENANCE', blocks: ['F6'], version: 1 },
  ],
}

interface QueueJson {
  count: number
  items: ItemJson[]
}

/** Máy chủ giả: danh sách lệnh đổi được giữa các lần poll; `?rtg=` lọc như máy chủ thật. */
interface FakeServer {
  items: ItemJson[]
  /** Tổng số lệnh trả về (mặc định bằng số dòng sau lọc). */
  count?: number
  status?: number
}

async function mockQueue(page: Page, server: FakeServer) {
  await page.route(
    (url) => url.pathname === EQUIPMENT_PATH,
    (route) => route.fulfill({ json: EQUIPMENT }),
  )
  await page.route(
    (url) => url.pathname === QUEUE_PATH,
    (route) => {
      if (server.status && server.status >= 400) {
        return route.fulfill({
          status: server.status,
          json: { code: 'SERVER_ERROR', message: 'Máy chủ gặp lỗi. Thử lại sau.', fields: {} },
        })
      }
      const rtg = new URL(route.request().url()).searchParams.get('rtg')
      const items = server.items.filter((row) =>
        !rtg ? true : rtg === 'none' ? row.rtg_code === null : row.rtg_code === rtg,
      )
      return route.fulfill({ json: { count: server.count ?? items.length, items } })
    },
  )
}

/** Ghi lại mọi request GET /api/work-orders/queue của trang. */
function recordQueueRequests(page: Page): Request[] {
  const requests: Request[] = []
  page.on('request', (request) => {
    if (isQueue(request)) requests.push(request)
  })
  return requests
}

const isQueue = (request: Request) => new URL(request.url()).pathname === QUEUE_PATH
const isPoll = (request: Request) => request.headers()['x-mis-poll'] === '1'

// ---------------------------------------------------------------------------------------
// Tiện ích
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const table = (page: Page) => page.getByRole('region', { name: q.tableLabel })
const rows = (page: Page) => table(page).locator('tbody tr')
const codes = (page: Page) => table(page).locator('[data-slot="order-code"]')
const announcement = (page: Page) => page.locator('[data-slot="queue-announcement"]')
const pendingButton = (page: Page) => page.locator('[data-slot="queue-pending"]')
const pauseButton = (page: Page) => page.getByRole('button', { name: q.pause, exact: true })
const resumeButton = (page: Page) => page.getByRole('button', { name: q.resume, exact: true })
const rtgChip = (page: Page) => page.getByRole('button', { name: q.filter.label, exact: true })

const codesOf = (items: readonly ItemJson[]) => items.map((row) => row.code)

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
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

async function openAs(browser: Browser, role: RoleKey, viewport = DESKTOP) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport, storageState: { cookies: saved, origins: [] } })
  return { context, page: await context.newPage() }
}

/** Dừng đồng hồ của trang (đã `page.clock.install()`, bảng đã có dữ liệu) rồi bấm "Làm mới" và chờ
 *  phản hồi: từ đây giờ chỉ trôi bằng `runFor`, lần poll kế tiếp chạy trong 3 giây (như
 *  e2e/tong-quan-bai.spec.ts). Con trỏ rời khỏi bảng sau khi bấm. */
async function pauseAfterRefresh(page: Page) {
  const now = await page.evaluate<number>('Date.now()')
  await page.clock.pauseAt(new Date(now + 1000))
  const refreshed = page.waitForResponse((response) => isQueue(response.request()) && !isPoll(response.request()))
  await page.getByRole('button', { name: common.freshness.refresh, exact: true }).click()
  await refreshed
  await page.mouse.move(0, 0)
  await page.evaluate('0')
}

/** Chạy đồng hồ tới khi lần poll kế tiếp xong. */
async function nextPoll(page: Page) {
  const polled = page.waitForResponse((response) => isQueue(response.request()) && isPoll(response.request()))
  await page.clock.runFor(3_001)
  await polled
  await page.evaluate('0')
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Cột và thứ tự
// ---------------------------------------------------------------------------------------

test('mở màn: 3 lệnh đúng thứ tự máy chủ, đủ 8 cột; "Chưa có RTG", "—", chip trạng thái, chip nguồn, dòng sự cố', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordQueueRequests(page)
  await mockQueue(page, { items: sampleItems() })
  await page.goto('/hang-doi')
  await expect(heading(page)).toHaveText(screens['hang-doi'])
  await expect(page).toHaveTitle(new RegExp(`^${screens['hang-doi']}`))
  // Mục "Hàng đợi" ngay sau "Tổng quan bãi", đang chọn.
  const navLinks = mainNav(page).getByRole('link')
  await expect(navLinks.nth(1)).toHaveText(screens['hang-doi'])
  await expect(navLinks.nth(1)).toHaveAttribute('aria-current', 'page')

  await expect(codes(page)).toHaveText(codesOf(sampleItems()))
  expect(new URL(requests[0].url()).searchParams.get('limit')).toBe('200')
  expect(new URL(requests[0].url()).searchParams.has('rtg')).toBe(false)
  expect(isPoll(requests[0])).toBe(false)
  await expect(table(page).locator('thead th')).toHaveText([
    q.columns.code,
    q.columns.kind,
    q.columns.container,
    q.columns.route,
    q.columns.rtg,
    q.columns.status,
    q.columns.source,
    q.columns.reason,
  ])

  const [load, suspended, planning] = [rows(page).nth(0), rows(page).nth(1), rows(page).nth(2)]
  const first = sampleItems()[0]
  await expect(load.locator('td')).toHaveText([
    first.code,
    'Xếp tàu',
    first.container.number_display,
    'F5-31-2-1 → F6-12-3-1',
    'RTG-07',
    STATUS_LABELS.IN_PROGRESS,
    q.source.SUGGESTION,
    'Cut-off còn 4 giờ 20 phút',
  ])
  await expect(load.locator('[data-slot="chip"]').first()).toHaveAttribute('data-variant', 'in-progress')

  // Chưa có RTG, chưa có ô đích: "Chưa có RTG", "F5-31-2-1 → —", nguồn "—", dòng sự cố màu cảnh báo.
  await expect(suspended.locator('td').nth(4)).toHaveText(q.noRtg)
  await expect(suspended.locator('[data-slot="order-route"]')).toHaveText(`F5-31-2-1 → ${q.dash}`)
  await expect(suspended.locator('td').nth(6)).toHaveText(q.dash)
  await expect(suspended.locator('[data-slot="chip"][data-variant="paused"]')).toHaveText(STATUS_LABELS.SUSPENDED)
  await expect(suspended.locator('[data-slot="order-issue"]')).toHaveText(
    'Vi phạm HC-2: ô F6-12-3-1 đang được giữ cho lệnh L-0930.',
  )
  await expect(load.locator('[data-slot="order-issue"]')).toHaveCount(0)

  // Lập kế hoạch: chip pending (viền đứt); nguồn Dự phòng.
  await expect(planning.locator('[data-slot="chip"][data-variant="pending"]')).toHaveText(STATUS_LABELS.PLANNING)
  await expect(planning.locator('td').nth(6)).toHaveText(q.source.FALLBACK)
  await expect(rows(page).nth(0).locator('td').nth(0)).not.toContainText(q.new)

  // Tổng số; lần tải đầu không đọc câu nào, không có dòng "Mới".
  await expect(page.locator('[data-slot="queue-count"]')).toHaveText(fill(q.total, { count: 3 }))
  await expect(announcement(page)).toHaveText('')
  await expect(table(page).locator('tr[data-new]')).toHaveCount(0)
  await context.close()
})

test('hơn 200 lệnh: "Đang hiện 3/250 lệnh"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockQueue(page, { items: sampleItems(), count: 250 })
  await page.goto('/hang-doi')
  await expect(page.locator('[data-slot="queue-count"]')).toHaveText(fill(q.partial, { shown: 3, count: 250 }))
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Lọc RTG trong URL
// ---------------------------------------------------------------------------------------

test('lọc: chọn RTG-07 thì URL ?rtg=RTG-07, chỉ lệnh RTG-07; không có "Mới", không đọc câu nào', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordQueueRequests(page)
  await mockQueue(page, { items: sampleItems() })
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)

  await rtgChip(page).click()
  // Lựa chọn: "Tất cả", RTG theo thứ tự máy chủ (không có STS), "Chưa có RTG".
  const options = page.getByRole('dialog', { name: q.filter.label }).getByRole('button')
  await expect(options).toHaveText([q.filter.all, 'RTG-03', 'RTG-07', q.filter.none])
  await options.filter({ hasText: 'RTG-07' }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('rtg')).toBe('RTG-07')
  await expect(codes(page)).toHaveText([sampleItems()[0].code])
  expect(requests.some((request) => new URL(request.url()).searchParams.get('rtg') === 'RTG-07')).toBe(true)
  await expect(page.getByRole('button', { name: fill(common.chipFilter.clear, { label: q.filter.label, value: 'RTG-07' }) })).toBeFocused()
  await expect(table(page).locator('tr[data-new]')).toHaveCount(0)
  await expect(table(page).locator('[data-slot="new-chip"]')).toHaveCount(0)
  await expect(announcement(page)).toHaveText('')

  // Bỏ lọc: về "Tất cả", cũng không tính là lệnh mới.
  await page.getByRole('button', { name: fill(common.chipFilter.clear, { label: q.filter.label, value: 'RTG-07' }) }).click()
  await expect.poll(() => new URL(page.url()).searchParams.has('rtg')).toBe(false)
  await expect(codes(page)).toHaveCount(3)
  await expect(table(page).locator('tr[data-new]')).toHaveCount(0)
  await expect(announcement(page)).toHaveText('')

  // ?rtg=none: chỉ lệnh chưa có RTG; chip ghi "Chưa có RTG".
  await page.goto('/hang-doi?rtg=none')
  await expect(codes(page)).toHaveText([sampleItems()[1].code])
  await expect(page.getByRole('button', { name: fill(common.chipFilter.clear, { label: q.filter.label, value: q.filter.none }) })).toBeVisible()

  // Giá trị lạ thì bỏ: gọi API không kèm `rtg`.
  const before = requests.length
  await page.goto('/hang-doi?rtg=RTG%2007!')
  await expect(codes(page)).toHaveCount(3)
  expect(requests.length).toBeGreaterThan(before)
  expect(requests.slice(before).every((request) => !new URL(request.url()).searchParams.has('rtg'))).toBe(true)
  await expect(rtgChip(page)).toBeVisible()
  await context.close()
})

test('trống: "Chưa có lệnh nào trong hàng đợi."; có lọc: "Không có lệnh cho RTG-03."', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server: FakeServer = { items: [] }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(page.getByRole('status').filter({ hasText: q.empty })).toBeVisible()
  await expect(table(page)).toHaveCount(0)

  // Có lệnh, nhưng không lệnh nào khớp lọc.
  server.items = sampleItems().filter((row) => row.rtg_code === 'RTG-07')
  await page.goto('/hang-doi?rtg=RTG-03')
  await expect(page.getByRole('status').filter({ hasText: fill(q.emptyRtg, { rtg: 'RTG-03' }) })).toBeVisible()
  await page.goto('/hang-doi?rtg=none')
  await expect(page.getByRole('status').filter({ hasText: q.emptyNoRtg })).toBeVisible()
  await context.close()
})

test('lỗi tải: 500 thì LoadError kèm "Thử lại"; thử lại được thì hiện bảng', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server: FakeServer = { items: sampleItems(), status: 500 }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  const alert = page.getByRole('alert').filter({ hasText: q.error })
  await expect(alert).toBeVisible()
  await expect(alert).toContainText('Máy chủ gặp lỗi. Thử lại sau.')
  await expect(table(page)).toHaveCount(0)

  server.status = undefined
  await alert.getByRole('button', { name: common.loadError.retry, exact: true }).click()
  await expect(codes(page)).toHaveText(codesOf(sampleItems()))
  await expect(page.getByRole('alert').filter({ hasText: q.error })).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Cập nhật trực tiếp
// ---------------------------------------------------------------------------------------

test('không thao tác: lần poll có thêm 2 lệnh thì bảng cập nhật, 2 dòng "Mới" nổi nền, đọc "2 lệnh mới."', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)

  const added = [item(40), item(41)]
  server.items = [added[0], ...sampleItems(), added[1]]
  await nextPoll(page)
  await expect(codes(page)).toHaveText(codesOf(server.items))
  await expect(table(page).locator('tr[data-new]')).toHaveCount(2)
  await expect(rows(page).nth(0).locator('[data-slot="new-chip"]')).toHaveText(q.new)
  await expect(rows(page).nth(4).locator('[data-slot="new-chip"]')).toHaveText(q.new)
  await expect(rows(page).nth(1).locator('[data-slot="new-chip"]')).toHaveCount(0)
  // Nền nổi: ô của dòng mới chạy hoạt ảnh row-arrive 2 giây.
  await expect(rows(page).nth(0).locator('td').first()).toHaveCSS('animation-name', 'row-arrive')
  await expect(rows(page).nth(0).locator('td').first()).toHaveCSS('animation-duration', '2s')
  await expect(announcement(page)).toHaveText(fill(q.announce.added, { count: 2 }) + '.')
  await expect(pendingButton(page)).toHaveCount(0)

  // Lần áp kế tiếp có thay đổi: một lệnh rời hàng đợi; nhãn "Mới" của lần trước mất.
  server.items = server.items.filter((row) => row.id !== 33)
  await nextPoll(page)
  await expect(codes(page)).toHaveCount(4)
  await expect(table(page).locator('[data-slot="new-chip"]')).toHaveCount(0)
  await expect(announcement(page)).toHaveText(fill(q.announce.removed, { count: 1 }) + '.')

  // Lần về giống hệt: im lặng, giữ nguyên câu cũ (không đọc lại).
  await nextPoll(page)
  await expect(announcement(page)).toHaveText(fill(q.announce.removed, { count: 1 }) + '.')
  await context.close()
})

test('giảm chuyển động: dòng mới giữ nền mist 2 giây rồi tắt, không nhạt dần', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.clock.install()
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)
  server.items = [...sampleItems(), item(40)]
  await nextPoll(page)
  await expect(rows(page).nth(3).locator('td').first()).toHaveCSS('animation-name', 'row-arrive-static')
  await expect(rows(page).nth(3).locator('[data-slot="new-chip"]')).toHaveText(q.new)
  await context.close()
})

test('đang focus trong bảng: thứ tự giữ nguyên, nút "2 lệnh mới"; bấm thì áp; rời bảng thì áp', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)

  // Focus vào vùng bảng (bàn phím), có thêm 2 lệnh: bảng giữ 3 dòng cũ, nút chờ trên bảng.
  await table(page).focus()
  server.items = [item(40), ...sampleItems(), item(41)]
  await nextPoll(page)
  await expect(codes(page)).toHaveText(codesOf(sampleItems()))
  await expect(pendingButton(page)).toHaveText(fill(q.pending.new, { count: 2 }))
  // Lần đầu có thay đổi chờ: đọc một câu.
  await expect(announcement(page)).toHaveText(fill(q.announce.pendingNew, { count: 2 }) + '.')
  await expect(table(page)).toBeFocused()

  // Bấm nút: áp, 2 dòng "Mới", focus về bảng (nút biến mất), đọc "2 lệnh mới.".
  await pendingButton(page).click()
  await expect(codes(page)).toHaveText(codesOf(server.items))
  await expect(table(page).locator('[data-slot="new-chip"]')).toHaveCount(2)
  await expect(pendingButton(page)).toHaveCount(0)
  await expect(table(page)).toBeFocused()
  await expect(announcement(page)).toHaveText(fill(q.announce.added, { count: 2 }) + '.')

  // Con trỏ và focus vẫn trong vùng (vừa bấm nút). Chỉ đổi nội dung dòng (trạng thái): áp ngay tại chỗ,
  // không có nút chờ, nhãn "Mới" giữ nguyên.
  server.items = server.items.map((row) =>
    row.id === 33 ? { ...row, status: 'IN_PROGRESS' as const, status_label: STATUS_LABELS.IN_PROGRESS } : row,
  )
  await nextPoll(page)
  await expect(rows(page).nth(3).locator('[data-slot="chip"]').first()).toHaveAttribute('data-variant', 'in-progress')
  await expect(pendingButton(page)).toHaveCount(0)
  await expect(table(page).locator('[data-slot="new-chip"]')).toHaveCount(2)

  // Một lệnh rời hàng đợi: chờ ở nút "Cập nhật bảng", đọc "Có thay đổi đang chờ.".
  const remaining = server.items.filter((row) => row.id !== 31)
  server.items = remaining
  await nextPoll(page)
  await expect(pendingButton(page)).toHaveText(q.pending.update)
  await expect(codes(page)).toHaveCount(5)
  await expect(announcement(page)).toHaveText(q.announce.pendingUpdate + '.')

  // Con trỏ rời vùng nhưng focus còn trong bảng: vẫn chờ. Focus rời bảng: áp; nhãn "Mới" của lần trước
  // mất (có lệnh rời hàng đợi), đọc "1 lệnh rời hàng đợi.".
  await page.mouse.move(0, 0)
  await expect(pendingButton(page)).toHaveText(q.pending.update)
  await pauseButton(page).focus()
  await expect(pendingButton(page)).toHaveCount(0)
  await expect(codes(page)).toHaveText(codesOf(remaining))
  await expect(table(page).locator('[data-slot="new-chip"]')).toHaveCount(0)
  await expect(announcement(page)).toHaveText(fill(q.announce.removed, { count: 1 }) + '.')
  await context.close()
})

test('bàn phím: Enter trên nút "n lệnh mới" thì áp, focus về bảng; bảng thành trống thì focus về câu trống, không kẹt', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)

  await table(page).focus()
  server.items = [...sampleItems(), item(40)]
  await nextPoll(page)
  await pendingButton(page).focus()
  await page.keyboard.press('Enter')
  await expect(codes(page)).toHaveText(codesOf(server.items))
  await expect(table(page)).toBeFocused()

  // Hàng đợi hết lệnh khi focus đang ở bảng: chờ ở nút; áp thì bảng thành câu trống, focus sang câu đó.
  server.items = []
  await nextPoll(page)
  await pendingButton(page).focus()
  await page.keyboard.press('Enter')
  const empty = page.getByRole('status').filter({ hasText: q.empty })
  await expect(empty).toBeVisible()
  await expect(empty).toBeFocused()

  // Focus rời vùng: bảng không còn bị giữ, lần poll sau áp ngay.
  await pauseButton(page).focus()
  server.items = [item(41)]
  await nextPoll(page)
  await expect(codes(page)).toHaveText([item(41).code])
  await expect(pendingButton(page)).toHaveCount(0)
  await context.close()
})

test('con trỏ trong bảng: giữ thứ tự, rời bảng thì áp', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)

  await rows(page).nth(1).hover()
  server.items = [item(40), ...sampleItems()]
  await nextPoll(page)
  await expect(codes(page)).toHaveText(codesOf(sampleItems()))
  await expect(pendingButton(page)).toHaveText(fill(q.pending.new, { count: 1 }))
  await expect(announcement(page)).toHaveText(fill(q.announce.pendingNew, { count: 1 }) + '.')

  await page.mouse.move(0, 0)
  await expect(codes(page)).toHaveText(codesOf(server.items))
  await expect(announcement(page)).toHaveText(fill(q.announce.added, { count: 1 }) + '.')
  await context.close()
})

test('tạm dừng: không còn request poll, "Đã tạm dừng cập nhật lúc HH:MM", không có "Làm mới"; "Tiếp tục" tải ngay', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const requests = recordQueueRequests(page)
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)

  await expect(pauseButton(page)).toHaveAttribute('aria-pressed', 'false')
  await pauseButton(page).click()
  await page.mouse.move(0, 0)
  await expect(resumeButton(page)).toHaveAttribute('aria-pressed', 'true')
  // Giờ (giờ cảng) của dữ liệu đang hiện.
  await expect(page.locator('[data-slot="freshness-paused"]')).toHaveText(
    new RegExp(`^${fill(common.freshness.pausedAt, { time: '\\d{2}:\\d{2}' })}$`),
  )
  await expect(page.getByRole('button', { name: common.freshness.refresh, exact: true })).toHaveCount(0)

  const before = requests.length
  server.items = [item(40), ...sampleItems()]
  await page.clock.runFor(30_000)
  // Chờ việc đang dở (request, render) xong hẳn rồi mới kiểm: không request nào, bảng y nguyên.
  await page.evaluate('0')
  await page.waitForTimeout(500)
  expect(requests.length).toBe(before)
  await expect(codes(page)).toHaveText(codesOf(sampleItems()))

  // Tiếp tục: tải ngay (thao tác người dùng, không gắn header poll), bảng cập nhật.
  const resumed = page.waitForRequest((request) => isQueue(request) && !isPoll(request))
  await resumeButton(page).click()
  await resumed
  await page.mouse.move(0, 0)
  await expect(pauseButton(page)).toHaveAttribute('aria-pressed', 'false')
  await expect(codes(page)).toHaveText(codesOf(server.items))
  await expect(page.locator('[data-slot="freshness-paused"]')).toHaveCount(0)
  await expect(page.getByRole('button', { name: common.freshness.refresh, exact: true })).toBeVisible()
  // Poll chạy lại theo nhịp.
  await nextPoll(page)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Bố cục
// ---------------------------------------------------------------------------------------

test('8 cột không cuộn ngang ngoài vùng bảng ở 1024px và 1440px (chữ dài)', async ({ browser }) => {
  for (const width of [1024, 1440]) {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { width, height: 800 })
    const long = item(50, {
      kind_label: 'Dời container giữa hai block xa nhau',
      status: 'SUSPENDED',
      status_label: 'Tạm dừng · chờ Điều độ chọn ô mới',
      priority_reason: 'Đảo chuyển cho lệnh L-0931',
      issue: 'Container đang bị đè. Vi phạm HC-5: block F5 không phải khu reefer. Chờ lệnh L-0930.',
    })
    await mockQueue(page, { items: [...sampleItems(), long, ...Array.from({ length: 8 }, (_, index) => item(60 + index))] })
    await page.goto('/hang-doi')
    await expect(codes(page)).toHaveCount(12)
    expect(await horizontalOverflow(page), `${width}px`).toBeLessThanOrEqual(0)
    const region = await table(page).evaluate((element) => element.scrollWidth - element.clientWidth)
    expect(region, `${width}px: vùng bảng không cuộn ngang`).toBeLessThanOrEqual(0)
    await context.close()
  }
})

// ---------------------------------------------------------------------------------------
// Vai trò
// ---------------------------------------------------------------------------------------

test('Quản lý xem được D5 (chỉ đọc), mục "Hàng đợi" ngay sau "Tổng quan bãi"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await mockQueue(page, { items: sampleItems() })
  await page.goto('/bai')
  await mainNav(page).getByRole('link', { name: screens['hang-doi'], exact: true }).click()
  await expect(page).toHaveURL(/\/hang-doi$/)
  await expect(heading(page)).toHaveText(screens['hang-doi'])
  await expect(codes(page)).toHaveText(codesOf(sampleItems()))
  // Nút trong vùng nội dung: chip lọc RTG, "Làm mới", "Tạm dừng cập nhật". Không có nút ghi.
  await expect(page.getByRole('main').getByRole('button')).toHaveText([q.filter.label, common.freshness.refresh, q.pause])
  await context.close()
})

test('GATE và Khách hàng mở /hang-doi thì X1 "không có quyền", không có mục menu, không gọi API hàng đợi', async ({
  browser,
}) => {
  for (const role of ['GATE', 'CUSTOMER'] as const) {
    const { context, page } = await openAs(browser, role)
    const requests = recordQueueRequests(page)
    await page.goto('/hang-doi')
    await expect(heading(page), role).toHaveText(common.x1.forbidden.heading)
    await expect(mainNav(page).getByRole('link', { name: screens['hang-doi'], exact: true }), role).toHaveCount(0)
    expect(requests, role).toHaveLength(0)
    // API chặn Khách hàng (GATE đọc được API hàng đợi, màn của GATE ở epic sau).
    if (role === 'CUSTOMER') expect((await page.request.get(QUEUE_PATH)).status()).toBe(403)
    await context.close()
  }
})

// ---------------------------------------------------------------------------------------
// API thật
// ---------------------------------------------------------------------------------------

test('API thật (chỉ đọc): bảng của Điều độ khớp danh sách máy chủ trả, đúng thứ tự', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  // Danh sách mới nhất trang nhận được (lần tải đầu hay lần poll sau đó).
  const received: QueueJson[] = []
  page.on('response', (response) => {
    if (isQueue(response.request()) && response.status() === 200) {
      void response.json().then((body: QueueJson) => received.push(body))
    }
  })
  await page.goto('/hang-doi')
  await expect.poll(() => received.length).toBeGreaterThan(0)
  const body = received[0]
  expect(body.items.length).toBeLessThanOrEqual(200)
  expect(body.count).toBeGreaterThanOrEqual(body.items.length)
  if (body.count === 0) {
    await expect(page.getByRole('status').filter({ hasText: q.empty })).toBeVisible()
  } else {
    // Không thao tác trong bảng: bảng theo kịp lần đọc mới nhất.
    await page.mouse.move(0, 0)
    await expect(async () => {
      expect(await codes(page).allTextContents()).toEqual(codesOf(received.at(-1)!.items))
    }).toPass({ timeout: 10_000 })
  }
  await context.close()
})
