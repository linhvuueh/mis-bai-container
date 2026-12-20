import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page, type Request } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { loginPath } from './login-path.ts'
import { fillReason } from './reason.ts'

// I/O Matrix story 2.7 phần B: D1 · Tổng quan bãi (/bai) và khung trang block (/bai/<mã>); story 4.7
// phần C: cột "Cần xử lý" (GET /api/work-orders/attention giả, cuối file); story 5.5 phần B: hai nhóm
// "Ở làn cổng" và "Cảnh báo mở" của cột (GET /api/attention/lane-and-alerts giả, cuối file); story 6.2
// phần B: nhóm "Kế hoạch chờ duyệt" (`plan_items` của cùng API giả, cuối file); story 6.6 phần C: nhóm
// "Kế hoạch thay thế không có kết quả" (`replacement_items`) và dòng "Thay thế KH-…" của thẻ kế hoạch chờ
// duyệt (cuối file).
// Repo chưa có unit test frontend, nên luật bậc màu, tên đọc, lọc trong URL và vòng poll
// (src/lib/polled-query.ts) được phủ ở đây.
//
// - Số liệu bãi của CSDL dev và CI khác nhau, nên các trạng thái của D1 kiểm bằng
//   GET /api/yard/overview giả (page.route) với số liệu cố định. Poll lỗi kéo dài và tab ẩn dùng
//   page.clock để không phải chờ thật.
// - Một test đi tới API thật, không giả: 24 block và tên đọc khớp số liệu máy chủ trả.
// - Cột "Cần xử lý" mặc định nhận danh sách rỗng giả (`openAs`, cả lệnh lẫn mục ở làn/cảnh báo mở), để
//   số nút, link và dòng độ mới của các test cũ không phụ thuộc dữ liệu đang có trong CSDL; test của cột
//   tự giả danh sách riêng. Cột có dòng độ mới và nút "Làm mới" riêng, nên các test của tổng quan đọc
//   chúng trong vùng sơ đồ (`mapSection`).
//
// Các test trong file chạy nối tiếp. Mỗi vai trò đăng nhập một lần, ở test đầu tiên cần tới vai
// trò đó (`sessionOf`), các test sau dùng lại phiên. Chữ giao diện đọc từ file dịch.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  chipFilter: { clear: string }
  freshness: { updated: string; refresh: string; stale: string }
  shell: { mainNav: string; screens: LabelMap; groups: { 'bao-cao': string; 'quan-tri': string }; theme: { light: string; dark: string } }
  x1: { forbidden: { heading: string }; notFound: { heading: string } }
  blocks: { zones: LabelMap }
  yardOverview: {
    map: { heading: string; label: string; sideF: string; sideH: string; gate: string; cfs: string; berth: string }
    zones: string
    matchingTotal: string
    block: {
      name: string
      withZone: string
      withMatching: string
      matching: string
      maxBay: string
      maxBayNone: string
      slots: string
      missing: string
    }
    directionsLower: LabelMap
    legend: { label: string; range: string; dimmed: string }
    viewTable: string
    viewMap: string
    table: { label: string; columns: LabelMap }
    filters: {
      group: string
      vessel: string
      pod: string
      kind: string
      clearAll: string
      noKinds: string
      optionsError: string
    }
    kinds: LabelMap
    error: string
    retry: string
    empty: string
    toBlocks: string
    attention: {
      heading: string
      empty: string
      error: string
      listLabel: string
      kinds: LabelMap
      new: string
      noRtg: string
      cascade: string
      actions: LabelMap
      pending: { new: string; update: string }
      announce: LabelMap
      pause: string
      resume: string
      laneGroup: string
      alertGroup: string
      openContainer: string
      viewVisit: string
      dismiss: string
      dismissing: string
      dismissRetry: string
      laneError: string
      planGroup: string
      viewPlan: string
      planSupersedes: string
      replacementGroup: string
      replacementKept: string
      replacementViewOld: string
    }
  }
  vesselPlans: { replacement: { failures: LabelMap } }
  gateIn: { attemptKinds: LabelMap }
  containerFacts: { alert: { open: string; submit: string; done: string } }
  loadError: { retry: string }
  yardBlock: { heading: string; breadcrumb: { label: string; yard: string }; summary: { label: string } }
}
const yo = common.yardOverview
const yb = common.yardBlock

type RoleKey = 'CUSTOMER' | 'GATE' | 'DISPATCHER_ADMIN' | 'MANAGER'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich' },
  // Đăng nhập ở cỡ máy tính: GATE từ 1024px vào G6 (story 3.5 phần B).
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
}

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const OVERVIEW_PATH = '/api/yard/overview'
const ATTENTION_PATH = '/api/work-orders/attention'
const LANE_ALERT_PATH = '/api/attention/lane-and-alerts'

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Dữ liệu giả, cùng dạng YardOverviewOut
// ---------------------------------------------------------------------------------------

type Direction = 'EXPORT' | 'IMPORT' | 'EMPTY'
type SpecialZone = 'NONE' | 'REEFER' | 'DG'

interface BlockJson {
  code: string
  side: 'F' | 'H'
  direction: Direction
  special_zone: SpecialZone
  capacity: number
  occupied: number
  fill_percent: number
  max_bay: number | null
  max_bay_occupied: number
  max_bay_percent: number
  matching: number | null
}

/** Cấu hình mặc định của bãi `[GIẢ ĐỊNH, sửa được ở D9]` (epic 2). */
function defaultLayout(code: string): { direction: Direction; special_zone: SpecialZone } {
  const side = code[0]
  const number = Number(code.slice(1))
  if (number <= 6) return { direction: 'EXPORT', special_zone: 'NONE' }
  if (number <= 9) return { direction: 'IMPORT', special_zone: 'NONE' }
  if (side === 'F') return number === 10 ? { direction: 'EXPORT', special_zone: 'DG' } : { direction: 'EMPTY', special_zone: 'NONE' }
  if (number === 10) return { direction: 'IMPORT', special_zone: 'DG' }
  return { direction: number === 11 ? 'EXPORT' : 'IMPORT', special_zone: 'REEFER' }
}

const CODES = ['F', 'H'].flatMap((side) => Array.from({ length: 12 }, (_, index) => `${side}${index + 1}`))

/** Làm tròn xuống 1 chữ số thập phân như máy chủ. */
function floorPercent(occupied: number, capacity: number): number {
  return Math.floor((occupied * 1000) / capacity) / 10
}

function blockJson(code: string, occupied = 0, extra: Partial<BlockJson> = {}): BlockJson {
  const capacity = 1800
  const maxBayOccupied = Math.min(24, occupied)
  return {
    code,
    side: code[0] as 'F' | 'H',
    ...defaultLayout(code),
    capacity,
    occupied,
    fill_percent: floorPercent(occupied, capacity),
    max_bay: occupied > 0 ? 31 : null,
    max_bay_occupied: maxBayOccupied,
    max_bay_percent: floorPercent(maxBayOccupied, 24),
    matching: null,
    ...extra,
  }
}

/** Bãi mẫu: F5 có 252/1.800 (14%), H11 (Reefer) có 90; còn lại trống. */
function sampleBlocks(overrides: Record<string, Partial<BlockJson> & { occupied?: number }> = {}): BlockJson[] {
  const base: Record<string, number> = { F5: 252, H11: 90 }
  return CODES.map((code) => {
    const { occupied, ...extra } = overrides[code] ?? {}
    return blockJson(code, occupied ?? base[code] ?? 0, extra)
  })
}

function zone(blocks: readonly BlockJson[], side: 'F' | 'H') {
  const own = blocks.filter((block) => block.side === side)
  const capacity = own.reduce((sum, block) => sum + block.capacity, 0)
  const occupied = own.reduce((sum, block) => sum + block.occupied, 0)
  return { capacity, occupied, fill_percent: capacity ? floorPercent(occupied, capacity) : 0 }
}

function overviewJson(blocks: readonly BlockJson[], filters: { kinds?: string[]; optionKinds?: string[] } = {}) {
  return {
    blocks,
    zones: { F: zone(blocks, 'F'), H: zone(blocks, 'H') },
    filters: { vessel_visit_ids: [], pods: [], kinds: filters.kinds ?? [] },
    options: {
      vessel_visits: [{ id: 7, label: 'MIS ANNA / 245N' }],
      pods: ['SGSIN', 'HKHKG'],
      kinds: filters.optionKinds ?? ['GP', 'RF', 'DG'],
    },
    generated_at: new Date().toISOString(),
  }
}

type Answer = { status?: number; json?: unknown; abort?: boolean }

/** GET /api/yard/overview giả: `respond` nhận URL (để đọc bộ lọc) và request. */
async function mockOverview(page: Page, respond: (url: URL, request: Request) => Answer | Promise<Answer>) {
  await page.route(
    (url) => url.pathname === OVERVIEW_PATH,
    async (route) => {
      const answer = await respond(new URL(route.request().url()), route.request())
      if (answer.abort) return route.abort()
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
}

/** GET /api/work-orders/attention giả (cột "Cần xử lý"). Route đăng ký sau thắng route trước, nên test
 *  của cột ghi đè danh sách rỗng mặc định của `openAs`. */
async function mockAttention(page: Page, respond: (request: Request) => Answer | Promise<Answer>) {
  await page.route(
    (url) => url.pathname === ATTENTION_PATH,
    async (route) => {
      const answer = await respond(route.request())
      if (answer.abort) return route.abort()
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
}

const EMPTY_ATTENTION = { count: 0, items: [] }

/** GET /api/attention/lane-and-alerts giả (hai nhóm "Ở làn cổng", "Cảnh báo mở"). Route đăng ký sau
 *  thắng route trước, như `mockAttention`. */
async function mockLaneAlerts(page: Page, respond: (request: Request) => Answer | Promise<Answer>) {
  await page.route(
    (url) => url.pathname === LANE_ALERT_PATH,
    async (route) => {
      const answer = await respond(route.request())
      if (answer.abort) return route.abort()
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
}

const EMPTY_LANE_ALERTS = { lane_items: [], alert_items: [], plan_items: [], replacement_items: [] }

/** Ghi lại mọi request GET /api/yard/overview của trang. */
function recordOverviewRequests(page: Page): Request[] {
  const requests: Request[] = []
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === OVERVIEW_PATH) requests.push(request)
  })
  return requests
}

const isPoll = (request: Request) => request.headers()['x-mis-poll'] === '1'

/** GET /api/yard/blocks/{code} giả cho trang block (D2, story 2.8; e2e/block-bay.spec.ts kiểm
 *  sâu): tóm tắt lấy từ block của tổng quan, dải 75 bay trống; mã trong `missing` thì 404. */
async function mockBlock(page: Page, blocks: readonly BlockJson[], missing: readonly string[] = []) {
  await page.route(
    (url) => url.pathname.startsWith('/api/yard/blocks/'),
    async (route) => {
      const code = new URL(route.request().url()).pathname.split('/')[4]
      const block = blocks.find((item) => item.code === code)
      if (!block || missing.includes(code)) {
        return route.fulfill({ status: 404, json: { code: 'NOT_FOUND', message: 'Không tìm thấy.', fields: {} } })
      }
      const bays = Array.from({ length: 75 }, (_, index) => ({ bay: index + 1, capacity: 24, occupied: 0, reserved: 0, fill_percent: 0 }))
      return route.fulfill({
        json: {
          block: { ...block, rows: 6, bays: 75, tier_limit: 4 },
          bays,
          generated_at: new Date().toISOString(),
        },
      })
    },
  )
}

// ---------------------------------------------------------------------------------------
// Tiện ích
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&')
}

const integer = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 0 })
const decimal = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 1 })
const percent = (value: number) => `${decimal.format(value)}%`

/** Tên đọc của block theo file dịch (rules.ts `blockLabel`). */
function blockName(block: BlockJson): string {
  let label = fill(yo.block.name, {
    code: block.code,
    percent: percent(block.fill_percent),
    occupied: integer.format(block.occupied),
    capacity: integer.format(block.capacity),
    direction: yo.directionsLower[block.direction],
  })
  if (block.special_zone !== 'NONE') label = fill(yo.block.withZone, { label, zone: common.blocks.zones[block.special_zone] })
  if (block.matching !== null) label = fill(yo.block.withMatching, { label, count: integer.format(block.matching) })
  return label
}

async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await login(page, SESSIONS[role].username, role)
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
  // Phiên GATE mang sẵn làn (e2e/gate-lane.ts): mở ở khung hẹp thì không bị chuyển về /chon-lan.
  if (role === 'GATE') await selectGateLane(context)
  const state = (await context.storageState()).cookies
  cookies.set(role, state)
  await context.close()
  return state
}

async function openAs(browser: Browser, role: RoleKey, viewport = DESKTOP) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport, storageState: { cookies: saved, origins: [] } })
  const page = await context.newPage()
  await mockAttention(page, () => ({ json: EMPTY_ATTENTION }))
  await mockLaneAlerts(page, () => ({ json: EMPTY_LANE_ALERTS }))
  return { context, page }
}

async function login(page: Page, username: string, role?: string) {
  await page.goto(loginPath(role))
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
}

async function csrfHeaders(context: BrowserContext): Promise<Record<string, string>> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  return { 'X-CSRFToken': token! }
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const heatmap = (page: Page) => page.getByRole('region', { name: yo.map.label })
/** Vùng sơ đồ (heatmap, lọc, dòng khu, dòng độ mới của tổng quan), không gồm cột "Cần xử lý". */
const mapSection = (page: Page) => page.getByRole('region', { name: yo.map.heading, exact: true })
const attentionPanel = (page: Page) => page.getByRole('region', { name: yo.attention.heading, exact: true })
/** Nút block theo mã (tên đọc bắt đầu bằng "Block F5,"). */
const blockButton = (page: Page, code: string) =>
  page.getByRole('button', { name: new RegExp(`^Block ${code},`) })
const filterGroup = (page: Page) => page.getByRole('group', { name: yo.filters.group })
const staleChip = (page: Page) => page.getByText(common.freshness.stale, { exact: true })

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

async function box(locator: Locator) {
  const result = await locator.boundingBox()
  expect(result, 'phần tử phải hiện trên màn').not.toBeNull()
  return result!
}

/** `document.visibilityState` điều khiển được bằng `window.__misHidden` (tab ẩn/hiện giả). */
const VISIBILITY_SCRIPT = `
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get() { return window.__misHidden ? 'hidden' : 'visible' },
  })
`

async function setHidden(page: Page, hidden: boolean) {
  await page.evaluate(`window.__misHidden = ${hidden}; document.dispatchEvent(new Event('visibilitychange'))`)
}

const isOverview = (request: Request) => new URL(request.url()).pathname === OVERVIEW_PATH

/** Dừng đồng hồ của trang (đã `page.clock.install()`, D1 đã có dữ liệu) rồi bấm "Làm mới" và chờ
 *  phản hồi: từ đây lần cập nhật thành công gần nhất ở đúng mốc dừng, và giờ chỉ trôi bằng
 *  `runFor`. Lúc đồng hồ dừng, request xong ở cùng mốc giờ, nên vòng poll đi đúng nhịp 3 giây. */
async function pauseAfterRefresh(page: Page) {
  const now = await page.evaluate<number>('Date.now()')
  await page.clock.pauseAt(new Date(now + 1000))
  const refreshed = page.waitForResponse((response) => isOverview(response.request()) && !isPoll(response.request()))
  await mapSection(page).getByRole('button', { name: common.freshness.refresh, exact: true }).click()
  await refreshed
  await page.evaluate('0')
}

/** Chờ trang nhận xong một request tổng quan thất bại (bị hủy) rồi chạy hết việc đang chờ. */
async function overviewFailed(page: Page, failed: Promise<unknown>) {
  await failed
  await page.evaluate('0')
}

/** Tương phản WCAG giữa màu chữ của phần tử và nền gần nhất không trong suốt (như
 *  e2e/khoa-tai-khoan.spec.ts). */
async function contrastOf(page: Page, selector: string, index = 0): Promise<number> {
  return page.evaluate<number>(`(() => {
    const parse = (value) => {
      const parts = value.match(/[\\d.]+/g).map(Number)
      return { r: parts[0], g: parts[1], b: parts[2], a: parts.length > 3 ? parts[3] : 1 }
    }
    const element = document.querySelectorAll(${JSON.stringify(selector)})[${index}]
    let background = { r: 255, g: 255, b: 255, a: 1 }
    for (let node = element; node; node = node.parentElement) {
      const color = parse(getComputedStyle(node).backgroundColor)
      if (color.a > 0) { background = color; break }
    }
    const luminance = ({ r, g, b }) => {
      const channel = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4) }
      return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
    }
    const [light, dark] = [luminance(parse(getComputedStyle(element).color)), luminance(background)].sort((a, b) => b - a)
    return (light + 0.05) / (dark + 0.05)
  })()`)
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// I/O Matrix
// ---------------------------------------------------------------------------------------

test('Điều độ/Quản trị đăng nhập vào /bai: 24 nút block đúng vị trí layout, chú giải 6 bậc, dòng khu F/H, cột "Cần xử lý" 360px', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const blocks = sampleBlocks()
  await mockOverview(page, () => ({ json: overviewJson(blocks) }))
  await page.goto('/bai')
  await expect(heading(page)).toHaveText(common.shell.screens.bai)

  // 24 nút: cột F bên trái, cột H bên phải, F1/H1 trên cùng (sát cầu tàu), số tăng dần xuống.
  await expect(heatmap(page).getByRole('button')).toHaveCount(24)
  const fList = page.getByRole('list', { name: yo.map.sideF })
  const hList = page.getByRole('list', { name: yo.map.sideH })
  await expect(fList.getByRole('button')).toHaveCount(12)
  await expect(hList.getByRole('button')).toHaveCount(12)
  for (const side of ['F', 'H']) {
    const list = side === 'F' ? fList : hList
    for (let index = 0; index < 12; index += 1) {
      await expect(list.getByRole('button').nth(index)).toHaveAttribute('data-block', `${side}${index + 1}`)
    }
  }
  const f1 = await box(blockButton(page, 'F1'))
  const f12 = await box(blockButton(page, 'F12'))
  const h1 = await box(blockButton(page, 'H1'))
  expect(h1.x).toBeGreaterThan(f1.x + f1.width)
  expect(Math.abs(h1.y - f1.y)).toBeLessThan(2)
  expect(f12.y).toBeGreaterThan(f1.y)
  // Cầu tàu ở trên: bến 1 (QC15–QC17) trên khu F, bến 2 (QC18–QC21) trên khu H; cổng ở dưới.
  const berth1 = await box(heatmap(page).getByText(fill(yo.map.berth, { berth: 1 }), { exact: true }))
  const berth2 = await box(heatmap(page).getByText(fill(yo.map.berth, { berth: 2 }), { exact: true }))
  expect(berth1.y + berth1.height).toBeLessThan(f1.y)
  expect(berth2.x).toBeGreaterThan(f1.x + f1.width)
  for (const crane of ['QC15', 'QC16', 'QC17', 'QC18', 'QC19', 'QC20', 'QC21']) {
    await expect(heatmap(page).getByText(crane, { exact: true })).toBeVisible()
  }
  const gate = await box(heatmap(page).getByText(yo.map.gate, { exact: true }))
  expect(gate.y).toBeGreaterThan(f12.y + f12.height)
  await expect(heatmap(page).getByText(yo.map.cfs, { exact: true })).toBeVisible()

  // Ô cao 30px; chip loại khu: H11 Reefer, F10 DG, F11 Rỗng.
  await expect(blockButton(page, 'F5').locator('[data-slot="heatmap-cell"]')).toHaveCSS('height', '30px')
  await expect(blockButton(page, 'H11').getByText(common.blocks.zones.REEFER, { exact: true })).toBeVisible()
  await expect(blockButton(page, 'F10').getByText(common.blocks.zones.DG, { exact: true })).toBeVisible()
  await expect(blockButton(page, 'F11').locator('[data-slot="chip"]')).toHaveText('Rỗng')
  await expect(blockButton(page, 'F5').locator('[data-slot="chip"]')).toHaveCount(0)
  // % căn phải, dòng "Bay cao nhất n%".
  await expect(blockButton(page, 'F5').locator('[data-slot="heatmap-value"]')).toHaveText('14%')
  await expect(blockButton(page, 'F5').locator('[data-slot="heatmap-max-bay"]')).toHaveText(fill(yo.block.maxBay, { percent: '100%' }))

  // Chú giải 6 bậc luôn hiện.
  const legend = page.getByRole('list', { name: yo.legend.label })
  await expect(legend.getByRole('listitem')).toHaveText(['0–20%', '20–40%', '40–60%', '60–80%', '80–95%', '95–100%'])

  // Dòng khu F/H trên heatmap: F 252/21.600 = 1,1%; H 90/21.600 = 0,4%.
  await expect(page.locator('[data-slot="zone-summary"]')).toHaveText(fill(yo.zones, { f: '1,1%', h: '0,4%' }))
  const summary = await box(page.locator('[data-slot="zone-summary"]'))
  expect(summary.y).toBeLessThan(berth1.y)

  // Dòng độ mới và nút làm mới; không có chấm "live".
  const updated = new RegExp(`^${escapeRegExp(common.freshness.updated).replace(escapeRegExp('{{seconds}}'), '\\d+')}$`)
  await expect(mapSection(page).locator('[data-slot="freshness-age"]')).toHaveText(updated)
  await expect(mapSection(page).getByRole('button', { name: common.freshness.refresh, exact: true })).toBeVisible()

  // Cột "Cần xử lý" 360px bên phải heatmap; danh sách rỗng (giả) thì câu trống.
  const attention = page.getByRole('region', { name: yo.attention.heading })
  await expect(attention.getByText(yo.attention.empty, { exact: true })).toBeVisible()
  const attentionBox = await box(attention)
  expect(attentionBox.width).toBe(360)
  expect(attentionBox.x).toBeGreaterThan(h1.x + h1.width)
  await context.close()
})

test('Quản lý mở /bai (màn đầu là S1, story 8.2), xem được, không có nút ghi; nhóm "Báo cáo" của menu mở S1', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await page.goto('/bai')
  await expect(heading(page)).toHaveText(common.shell.screens.bai)
  await expect(heatmap(page).getByRole('button')).toHaveCount(24)
  await expect(mainNav(page).getByRole('link')).toHaveText([
    common.shell.groups['bao-cao'],
    common.shell.screens.bai,
    common.shell.screens['hang-doi'],
    common.shell.screens['luot-xe-cong'],
    common.shell.screens.container,
    common.shell.screens['nhat-ky'],
    common.shell.groups['quan-tri'],
  ])
  // Nút trong vùng sơ đồ: 24 block, "Xem dạng bảng", "Làm mới", 3 chip lọc. Cột "Cần xử lý" (trống):
  // "Làm mới", "Tạm dừng cập nhật". Không nút ghi, không link.
  const main = page.getByRole('main')
  await expect(mapSection(page).getByRole('button')).toHaveCount(24 + 1 + 1 + 3)
  await expect(attentionPanel(page).getByRole('button')).toHaveText([common.freshness.refresh, yo.attention.pause])
  await expect(main.getByRole('button')).toHaveCount(24 + 1 + 1 + 3 + 2)
  await expect(main.getByRole('link')).toHaveCount(0)

  await mainNav(page).getByRole('link', { name: common.shell.groups['bao-cao'], exact: true }).click()
  await expect(page).toHaveURL(/\/bao-cao$/)
  await expect(heading(page)).toHaveText(common.shell.screens['bao-cao'])
  await context.close()
})

test('GATE và Khách hàng mở /bai hay /bai/F5 thì X1 "không có quyền", không gọi API tổng quan', async ({ browser }) => {
  for (const role of ['GATE', 'CUSTOMER'] as const) {
    const { context, page } = await openAs(browser, role)
    const requests = recordOverviewRequests(page)
    for (const path of ['/bai', '/bai/F5', '/bai?loai-hang=RF']) {
      await page.goto(path)
      await expect(heading(page), `${role} mở ${path}`).toHaveText(common.x1.forbidden.heading)
    }
    expect(requests, role).toHaveLength(0)
    // API cũng chặn Khách hàng (GATE đọc được API sơ đồ bãi cho màn của họ ở epic sau).
    if (role === 'CUSTOMER') expect((await page.request.get(OVERVIEW_PATH)).status()).toBe(403)
    await context.close()
  }
})

test('tên đọc: "Block F5, lấp đầy 14%, 252/1.800 ô, khu xuất", khu đặc biệt nối sau; số ô hiện khi focus', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await page.goto('/bai')

  const f5 = blockButton(page, 'F5')
  await expect(f5).toHaveAccessibleName('Block F5, lấp đầy 14%, 252/1.800 ô, khu xuất')
  await expect(blockButton(page, 'H11')).toHaveAccessibleName('Block H11, lấp đầy 5%, 90/1.800 ô, khu xuất, Reefer')
  await expect(blockButton(page, 'F10')).toHaveAccessibleName('Block F10, lấp đầy 0%, 0/1.800 ô, khu xuất, DG')
  await expect(blockButton(page, 'F11')).toHaveAccessibleName('Block F11, lấp đầy 0%, 0/1.800 ô, khu rỗng')

  // Số ô đã dùng/tổng: ẩn khi chưa hover/focus, hiện khi focus bằng bàn phím (không chỉ hover).
  const slots = f5.locator('[data-slot="heatmap-slots"]')
  await expect(slots).toHaveText('252/1.800 ô')
  await expect(slots).toBeHidden()
  await f5.focus()
  await expect(slots).toBeVisible()
  await context.close()
})

test('bậc màu: 0%, 19,9%, 80%, 95% là bậc 0, 0, 4, 5; bậc 5 gạch chéo; bậc 0–2 viền muted', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  // 359/1.800 = 19,94% → 19,9% (máy chủ làm tròn xuống); 80% = 1.440/1.800; 95% = 1.710/1.800.
  const blocks = sampleBlocks({ F1: { occupied: 0 }, F2: { occupied: 359 }, F3: { occupied: 1440 }, F4: { occupied: 1710 } })
  expect(blocks.slice(0, 4).map((block) => block.fill_percent)).toEqual([0, 19.9, 80, 95])
  await mockOverview(page, () => ({ json: overviewJson(blocks) }))
  await page.goto('/bai')

  const expected: [string, string][] = [
    ['F1', '0'],
    ['F2', '0'],
    ['F3', '4'],
    ['F4', '5'],
  ]
  for (const [code, step] of expected) {
    await expect(blockButton(page, code), code).toHaveAttribute('data-step', step)
  }
  const cell = (code: string) => blockButton(page, code).locator('[data-slot="heatmap-cell"]')
  // Màu theo token DESIGN.md (theme sáng): heatmap-0 #e6edf2, heatmap-4 #3b5d79, heatmap-5 #1c3348.
  await expect(cell('F1')).toHaveCSS('background-color', 'rgb(230, 237, 242)')
  await expect(cell('F1')).toHaveCSS('border-top-color', 'rgb(92, 92, 87)')
  await expect(cell('F1')).toHaveCSS('color', 'rgb(0, 0, 0)')
  await expect(cell('F3')).toHaveCSS('background-color', 'rgb(59, 93, 121)')
  await expect(cell('F3')).toHaveCSS('color', 'rgb(255, 255, 255)')
  await expect(cell('F3')).toHaveCSS('background-image', 'none')
  await expect(cell('F4')).toHaveCSS('background-color', 'rgb(28, 51, 72)')
  await expect(cell('F4')).toHaveCSS('background-image', /repeating-linear-gradient/)
  await expect(cell('F2').locator('[data-slot="heatmap-value"]')).toHaveText('19,9%')
  // Mẫu bậc 5 của chú giải cũng gạch chéo.
  await expect(
    page.getByRole('list', { name: yo.legend.label }).locator('[data-step="5"] span').first(),
  ).toHaveCSS('background-image', /repeating-linear-gradient/)

  // Theme tối: chữ trên ô đạt ≥ 4,5:1 ở bậc thấp (F1, bậc 0) và bậc cao (F3, bậc 4).
  await page.getByRole('button', { name: common.shell.theme.dark, exact: true }).click()
  await expect(cell('F1')).toHaveCSS('background-color', 'rgb(26, 38, 49)')
  for (const code of ['F1', 'F3']) {
    const selector = `[data-block="${code}"] [data-slot="heatmap-value"]`
    expect(await contrastOf(page, selector), `${code}, theme tối`).toBeGreaterThanOrEqual(4.5)
    expect(await contrastOf(page, `[data-block="${code}"] [data-slot="heatmap-cell"] .mono-id`), `${code} mã`).toBeGreaterThanOrEqual(4.5)
  }
  await page.getByRole('button', { name: common.shell.theme.light, exact: true }).click()
  await context.close()
})

test('block máy chủ không trả (F3): giữ chỗ bằng ô mờ "Chưa có" (không phải nút), F4 vẫn thẳng hàng H4; block trống ghi "Bay cao nhất —"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks().filter((block) => block.code !== 'F3')) }))
  await page.goto('/bai')
  await expect(heatmap(page).getByRole('button')).toHaveCount(23)
  const missing = page.locator('[data-block-missing="F3"]')
  await expect(missing).toContainText('F3')
  await expect(missing).toContainText(yo.block.missing)
  await expect(missing.getByRole('button')).toHaveCount(0)
  const f2 = await box(blockButton(page, 'F2'))
  const f3 = await box(missing)
  const f4 = await box(blockButton(page, 'F4'))
  const h3 = await box(blockButton(page, 'H3'))
  const h4 = await box(blockButton(page, 'H4'))
  expect(Math.abs(f3.y - h3.y)).toBeLessThan(2)
  expect(Math.abs(f3.height - h3.height)).toBeLessThan(2)
  expect(Math.abs(f4.y - h4.y)).toBeLessThan(2)
  expect(f4.y).toBeGreaterThan(f2.y + f2.height)
  // F4 trống (max_bay null): "Bay cao nhất —" như bảng ghi "—".
  await expect(blockButton(page, 'F4').locator('[data-slot="heatmap-max-bay"]')).toHaveText(yo.block.maxBayNone)
  await context.close()
})

test('URL sai: loại hàng lạ, id chuyến sai, POD rỗng/quá dài bị bỏ; POD viết hoa, trùng giữ một; heatmap vẫn hiện', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordOverviewRequests(page)
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await page.goto(`/bai?loai-hang=XX&chuyen=0&chuyen=abc&pod=&pod=${'A'.repeat(21)}&pod=sgsin&pod=SGSIN`)
  await expect(heatmap(page).getByRole('button')).toHaveCount(24)
  expect(requests.length).toBeGreaterThanOrEqual(1)
  for (const request of requests) {
    const params = new URL(request.url()).searchParams
    expect(params.getAll('kind')).toEqual([])
    expect(params.getAll('vessel_visit_id')).toEqual([])
    expect(params.getAll('pod')).toEqual(['SGSIN'])
  }
  await expect(
    filterGroup(page).getByRole('button', { name: fill(common.chipFilter.clear, { label: yo.filters.pod, value: 'SGSIN' }) }),
  ).toBeVisible()
  await context.close()
})

test('lọc theo chuyến: chọn "MIS ANNA / 245N" thì URL có `chuyen`, API nhận vessel_visit_id=7, chip ghi nhãn chuyến; không có loại hàng nào thì popover báo', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordOverviewRequests(page)
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks(), { optionKinds: [] }) }))
  await page.goto('/bai')
  await expect(blockButton(page, 'F5')).toBeVisible()

  await filterGroup(page).getByRole('button', { name: yo.filters.vessel, exact: true }).click()
  await page.getByRole('button', { name: 'MIS ANNA / 245N', exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('chuyen')).toContain('7')
  await expect
    .poll(() => requests.some((request) => new URL(request.url()).searchParams.getAll('vessel_visit_id').includes('7')))
    .toBe(true)
  await expect(
    filterGroup(page).getByRole('button', {
      name: fill(common.chipFilter.clear, { label: yo.filters.vessel, value: 'MIS ANNA / 245N' }),
    }),
  ).toBeVisible()

  // Máy chủ không trả loại hàng nào: popover có câu báo, không trống.
  await filterGroup(page).getByRole('button', { name: yo.filters.kind, exact: true }).click()
  await expect(page.getByText(yo.filters.noKinds, { exact: true })).toBeVisible()
  await page.keyboard.press('Escape')
  await context.close()
})

test('bàn phím: chọn giá trị cuối của một loại lọc thì focus sang nút xóa chip vừa thêm; xóa chip thì về chip thêm; xóa tất cả thì về chip thêm đầu tiên', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, (url) => ({ json: overviewJson(sampleBlocks(), { kinds: url.searchParams.getAll('kind') }) }))
  await page.goto('/bai?loai-hang=RF&loai-hang=DG')
  await expect(blockButton(page, 'F5')).toBeVisible()
  const addKind = filterGroup(page).getByRole('button', { name: yo.filters.kind, exact: true })
  const clearOf = (value: string) =>
    filterGroup(page).getByRole('button', { name: fill(common.chipFilter.clear, { label: yo.filters.kind, value }), exact: true })

  // Còn một lựa chọn (GP): chọn bằng Enter, chip thêm biến mất, focus sang nút xóa của chip GP.
  await addKind.focus()
  await page.keyboard.press('Enter')
  const gp = page.getByRole('button', { name: yo.kinds.GP, exact: true })
  await expect(gp).toBeVisible()
  await gp.focus()
  await page.keyboard.press('Enter')
  await expect(addKind).toHaveCount(0)
  await expect(clearOf(yo.kinds.GP)).toBeFocused()

  // Xóa chip DG bằng Enter: chip thêm của "Loại hàng" hiện lại và nhận focus.
  await clearOf(yo.kinds.DG).focus()
  await page.keyboard.press('Enter')
  await expect.poll(() => new URL(page.url()).searchParams.get('loai-hang') ?? '').not.toContain('DG')
  await expect(addKind).toBeFocused()

  // Xóa tất cả: focus về chip thêm đầu tiên ("Tàu/chuyến").
  await filterGroup(page).getByRole('button', { name: yo.filters.clearAll, exact: true }).focus()
  await page.keyboard.press('Enter')
  await expect.poll(() => new URL(page.url()).search).toBe('')
  await expect(filterGroup(page).getByRole('button', { name: yo.filters.vessel, exact: true })).toBeFocused()
  await context.close()
})

test('Enter trên block F5 mở /bai/F5: h1 "Block F5", tóm tắt block; breadcrumb "Bãi" quay về giữ lọc; mã lạ thì X1 "không tìm thấy"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, (url) => {
    const kinds = url.searchParams.getAll('kind')
    const blocks = sampleBlocks(kinds.length ? { F5: { matching: 12 } } : {})
    return { json: overviewJson(kinds.length ? blocks.map((block) => ({ ...block, matching: block.matching ?? 0 })) : blocks, { kinds }) }
  })
  await mockBlock(page, sampleBlocks())
  await page.goto('/bai?loai-hang=RF')
  await expect(blockButton(page, 'F5')).toBeVisible()
  await blockButton(page, 'F5').focus()
  await page.keyboard.press('Enter')

  await expect(page).toHaveURL(/\/bai\/F5\?/)
  await expect(heading(page)).toHaveText(fill(yb.heading, { code: 'F5' }))
  await expect(heading(page)).toBeFocused()
  // Mục menu "Tổng quan bãi" vẫn là mục đang chọn (trang con của D1).
  await expect(mainNav(page).getByRole('link', { name: common.shell.screens.bai })).toHaveAttribute('aria-current', 'page')
  const card = page.getByRole('region', { name: yb.summary.label })
  await expect(card).toContainText('14%')
  await expect(card).toContainText('252/1.800 ô')
  await expect(card).toContainText('Xuất')

  await page.getByRole('navigation', { name: yb.breadcrumb.label }).getByRole('link', { name: yb.breadcrumb.yard, exact: true }).click()
  await expect(page).toHaveURL(/\/bai\?/)
  expect(new URL(page.url()).searchParams.get('loai-hang')).toContain('RF')
  await expect(filterGroup(page).getByText(yo.kinds.RF, { exact: true })).toBeVisible()

  // Bấm chuột cũng mở trang block.
  await blockButton(page, 'H11').click()
  await expect(heading(page)).toHaveText(fill(yb.heading, { code: 'H11' }))

  // Mã không phải một trong 24 block: X1 không tìm thấy, không gọi API.
  await page.goto('/bai/X99')
  await expect(heading(page)).toHaveText(common.x1.notFound.heading)
  await context.close()

  // Mã hợp lệ mà bãi không có block đó (GET /api/yard/blocks/H12 trả 404): X1 sau khi tải.
  const second = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(second.page, () => ({ json: overviewJson(sampleBlocks().filter((block) => block.code !== 'H12')) }))
  await mockBlock(second.page, sampleBlocks(), ['H12'])
  await second.page.goto('/bai/H12')
  await expect(heading(second.page)).toHaveText(common.x1.notFound.heading)
  await second.context.close()
})

test('lọc RF: URL có lọc và gửi sang API; block matching = 0 mờ; ô hiện "n khớp"; tên đọc nêu số khớp; tải lại giữ lọc; xóa chip, xóa tất cả', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordOverviewRequests(page)
  await mockOverview(page, (url) => {
    const kinds = url.searchParams.getAll('kind')
    const pods = url.searchParams.getAll('pod')
    if (kinds.length === 0 && pods.length === 0) return { json: overviewJson(sampleBlocks()) }
    // Có lọc: chỉ H11 (Reefer) có container khớp.
    const blocks = sampleBlocks().map((block) => ({ ...block, matching: block.code === 'H11' ? 12 : 0 }))
    return { json: overviewJson(blocks, { kinds }) }
  })
  await page.goto('/bai')
  await expect(blockButton(page, 'F5')).toBeVisible()

  await filterGroup(page).getByRole('button', { name: yo.filters.kind, exact: true }).click()
  await page.getByRole('button', { name: yo.kinds.RF, exact: true }).click()

  await expect.poll(() => new URL(page.url()).searchParams.get('loai-hang')).toContain('RF')
  await expect.poll(() => requests.some((request) => new URL(request.url()).searchParams.getAll('kind').includes('RF'))).toBe(true)
  await expect(blockButton(page, 'H11').locator('[data-slot="heatmap-value"]')).toHaveText(fill(yo.block.matching, { count: 12 }))
  await expect(blockButton(page, 'H11')).toHaveAccessibleName(
    'Block H11, lấp đầy 5%, 90/1.800 ô, khu xuất, Reefer, 12 container khớp lọc',
  )
  await expect(blockButton(page, 'H11')).not.toHaveAttribute('data-dimmed')
  await expect(blockButton(page, 'F5')).toHaveAttribute('data-dimmed', 'true')
  await expect(blockButton(page, 'F5')).toHaveCSS('opacity', '0.4')
  await expect(blockButton(page, 'F5').locator('[data-slot="heatmap-value"]')).toHaveText(fill(yo.block.matching, { count: 0 }))
  await expect(page.getByText(yo.legend.dimmed, { exact: true })).toBeVisible()
  await expect(page.locator('[data-slot="zone-summary"]')).toContainText(fill(yo.matchingTotal, { count: 12 }).trim())

  // Tải lại vẫn giữ lọc.
  await page.reload()
  await expect(blockButton(page, 'F5')).toHaveAttribute('data-dimmed', 'true')
  const rfChip = fill(common.chipFilter.clear, { label: yo.filters.kind, value: yo.kinds.RF })
  await expect(filterGroup(page).getByRole('button', { name: rfChip })).toBeVisible()

  // Chọn nhiều giá trị: thêm POD; mỗi giá trị một chip có nút xóa riêng.
  await filterGroup(page).getByRole('button', { name: yo.filters.pod, exact: true }).click()
  await page.getByRole('button', { name: 'SGSIN', exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('pod')).toContain('SGSIN')
  await filterGroup(page).getByRole('button', { name: yo.filters.kind, exact: true }).click()
  await page.getByRole('button', { name: yo.kinds.DG, exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('loai-hang')).toContain('DG')
  await expect.poll(() => new URL(page.url()).searchParams.get('loai-hang')).toContain('RF')

  // Xóa một chip: chỉ bỏ giá trị đó, focus về chip thêm của loại lọc đó.
  await filterGroup(page).getByRole('button', { name: rfChip }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('loai-hang') ?? '').not.toContain('RF')
  await expect(filterGroup(page).getByRole('button', { name: yo.filters.kind, exact: true })).toBeFocused()

  // Xóa tất cả: URL hết lọc, block không còn mờ, cột số về %.
  await filterGroup(page).getByRole('button', { name: yo.filters.clearAll, exact: true }).click()
  await expect.poll(() => new URL(page.url()).search).toBe('')
  await expect(blockButton(page, 'F5')).not.toHaveAttribute('data-dimmed')
  await expect(blockButton(page, 'F5').locator('[data-slot="heatmap-value"]')).toHaveText('14%')
  await context.close()
})

test('Xem dạng bảng: bảng 24 dòng cùng số liệu, URL ghi trạng thái; có lọc thì thêm cột "Khớp lọc"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, (url) => {
    const kinds = url.searchParams.getAll('kind')
    const blocks = sampleBlocks()
    return {
      json: overviewJson(kinds.length ? blocks.map((block) => ({ ...block, matching: block.code === 'H11' ? 12 : 0 })) : blocks, { kinds }),
    }
  })
  await mockBlock(page, sampleBlocks())
  await page.goto('/bai')
  await page.getByRole('button', { name: yo.viewTable, exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('xem')).toBe('bang')

  const table = page.getByRole('region', { name: yo.table.label })
  await expect(table.getByRole('row')).toHaveCount(25)
  await expect(table.getByRole('columnheader')).toHaveText([
    yo.table.columns.block,
    yo.table.columns.zone,
    yo.table.columns.slots,
    yo.table.columns.percent,
    yo.table.columns.maxBay,
  ])
  const f5Row = table.getByRole('row').filter({ has: page.getByRole('link', { name: 'F5', exact: true }) })
  await expect(f5Row.getByRole('cell')).toHaveText(['F5', 'Xuất', '252/1.800 ô', '14%', 'Bay 31 · 100% (24 container)'])
  const h11Row = table.getByRole('row').filter({ has: page.getByRole('link', { name: 'H11', exact: true }) })
  await expect(h11Row.getByRole('cell').nth(1)).toHaveText('Xuất · Reefer')
  await expect(heatmap(page)).toHaveCount(0)

  // Tải lại vẫn ở dạng bảng; có lọc thì thêm cột "Khớp lọc".
  await page.goto('/bai?xem=bang&loai-hang=RF')
  await expect(table.getByRole('columnheader').last()).toHaveText(yo.table.columns.matching)
  await expect(h11Row.getByRole('cell').last()).toHaveText('12')

  // Link mã block mở trang block, giữ cách xem và lọc.
  await table.getByRole('link', { name: 'H11', exact: true }).click()
  await expect(heading(page)).toHaveText(fill(yb.heading, { code: 'H11' }))
  await page.getByRole('navigation', { name: yb.breadcrumb.label }).getByRole('link', { name: yb.breadcrumb.yard, exact: true }).click()
  await expect(table).toBeVisible()

  await page.getByRole('button', { name: yo.viewMap, exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('xem')).toBeNull()
  await expect(heatmap(page)).toBeVisible()
  await context.close()
})

test('poll: F5 252 rồi 253, màn đổi trong ≤ 5 giây; request poll có X-MIS-Poll: 1, lần tải đầu và "Làm mới" thì không', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordOverviewRequests(page)
  let calls = 0
  await mockOverview(page, () => {
    calls += 1
    return { json: overviewJson(sampleBlocks({ F5: { occupied: calls === 1 ? 252 : 253 } })) }
  })
  await page.goto('/bai')
  await expect(blockButton(page, 'F5')).toHaveAccessibleName(/252\/1\.800 ô/)
  expect(isPoll(requests[0])).toBe(false)

  await expect(blockButton(page, 'F5')).toHaveAccessibleName(/253\/1\.800 ô/, { timeout: 5000 })
  expect(requests.length).toBeGreaterThanOrEqual(2)
  expect(isPoll(requests[1])).toBe(true)

  // "Làm mới" là thao tác của người dùng: không gắn header poll.
  const manual = page.waitForRequest((request) => new URL(request.url()).pathname === OVERVIEW_PATH && !isPoll(request))
  await mapSection(page).getByRole('button', { name: common.freshness.refresh, exact: true }).click()
  await manual
  await context.close()
})

test('tab ẩn: không request mới, không tính giờ "cũ"; hiện lại thì poll ngay và đếm lại từ lần lỗi kế tiếp', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await context.addInitScript(VISIBILITY_SCRIPT)
  await page.clock.install()
  const requests = recordOverviewRequests(page)
  let settled = 0
  const countSettled = (request: Request) => {
    if (isOverview(request)) settled += 1
  }
  page.on('requestfinished', countSettled)
  page.on('requestfailed', countSettled)
  const server = { down: false }
  await mockOverview(page, () => (server.down ? { abort: true } : { json: overviewJson(sampleBlocks()) }))
  await page.goto('/bai')
  await expect(blockButton(page, 'F5')).toBeVisible()
  await pauseAfterRefresh(page)

  // Đồng hồ dừng (T): lần poll kế tiếp chạy trong 3 giây và lỗi; giờ "cũ" bắt đầu tính ở T + 3s.
  server.down = true
  const firstFailure = page.waitForEvent('requestfailed', isOverview)
  await page.clock.runFor(3_001)
  await overviewFailed(page, firstFailure)
  await page.clock.runFor(10_000)
  await expect(staleChip(page)).toHaveCount(0)

  // Chờ request đang chạy (lần poll vừa hẹn) xong hẳn rồi mới ẩn tab và đếm.
  await expect.poll(() => settled).toBe(requests.length)
  await page.evaluate('0')
  await setHidden(page, true)
  const before = requests.length
  await page.clock.runFor(30_000)
  expect(requests.length).toBe(before)
  await expect(staleChip(page)).toHaveCount(0)

  // Hiện lại: poll ngay (một request, có header poll); lỗi thì đếm lại 15 giây từ lúc này.
  const resumed = page.waitForEvent('requestfailed', isOverview)
  await setHidden(page, false)
  const request = await resumed
  expect(isPoll(request)).toBe(true)
  expect(requests.length).toBe(before + 1)
  await overviewFailed(page, Promise.resolve())
  await expect(staleChip(page)).toHaveCount(0)
  await page.clock.runFor(14_999)
  await expect(staleChip(page)).toHaveCount(0)
  await page.clock.runFor(2)
  await expect(staleChip(page)).toBeVisible()
  await context.close()
})

test('mất kết nối: poll lỗi liên tục quá 15 giây thì chip-warning "Dữ liệu có thể đã cũ", dữ liệu cũ vẫn hiện', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const server = { down: false }
  await mockOverview(page, () => (server.down ? { abort: true } : { json: overviewJson(sampleBlocks()) }))
  await page.goto('/bai')
  await expect(blockButton(page, 'F5')).toBeVisible()
  await expect(staleChip(page)).toHaveCount(0)
  // Đồng hồ dừng ở T, lần cập nhật thành công gần nhất ở T.
  await pauseAfterRefresh(page)

  // Lần poll đầu lỗi trong 3 giây sau T; giờ "cũ" tính từ lúc nhận lỗi đó (T + 3,001s).
  server.down = true
  const firstFailure = page.waitForEvent('requestfailed', isOverview)
  await page.clock.runFor(3_001)
  await overviewFailed(page, firstFailure)
  // T + 10,001s: "Cập nhật 10 giây trước" (tính từ lần cập nhật thành công), chưa cũ.
  await page.clock.runFor(7_000)
  await expect(mapSection(page).locator('[data-slot="freshness-age"]')).toHaveText(fill(common.freshness.updated, { seconds: 10 }))
  await expect(staleChip(page)).toHaveCount(0)
  // 14 giây sau lần lỗi đầu thì chưa cũ; quá 15 giây thì cũ. Không kiểm sát từng mili giây:
  // mốc lỗi đầu là lúc gửi hay lúc nhận lỗi lệch nhau vài mili giây.
  await page.clock.runFor(7_000)
  await expect(staleChip(page)).toHaveCount(0)
  await page.clock.runFor(1_100)
  await expect(staleChip(page)).toBeVisible()
  // Chip cảnh báo (nhóm Cảnh báo), trong vùng role="status"; dữ liệu cũ vẫn hiện.
  await expect(
    page.locator('[data-slot="chip"][data-variant="warning"]').filter({ hasText: common.freshness.stale }),
  ).toBeVisible()
  await expect(mapSection(page).locator('[data-slot="freshness-age"]')).toHaveCount(0)
  await expect(page.getByRole('status').filter({ hasText: common.freshness.stale })).toHaveCount(1)
  await expect(blockButton(page, 'F5')).toHaveAccessibleName('Block F5, lấp đầy 14%, 252/1.800 ô, khu xuất')

  // Máy chủ trả lời lại: lần poll kế tiếp thành công thì chip mất.
  server.down = false
  await expect(async () => {
    await page.clock.runFor(3_000)
    await expect(staleChip(page)).toHaveCount(0, { timeout: 1000 })
  }).toPass()
  await context.close()
})

test('quay lại /bai hay về bộ lọc cũ (dữ liệu cache đã cũ) thì không báo "cũ" khi chưa có lần poll nào lỗi', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const requests = recordOverviewRequests(page)
  let settled = 0
  const countSettled = (request: Request) => {
    if (isOverview(request)) settled += 1
  }
  page.on('requestfinished', countSettled)
  page.on('requestfailed', countSettled)
  let unfilteredCalls = 0
  await mockOverview(page, async (url) => {
    const kinds = url.searchParams.getAll('kind')
    if (kinds.length > 0) {
      return { json: overviewJson(sampleBlocks().map((block) => ({ ...block, matching: 0 })), { kinds }) }
    }
    unfilteredCalls += 1
    // Từ lần thứ hai, khóa không lọc trả chậm: màn hiện dữ liệu cache (đã cũ) trong lúc chờ.
    if (unfilteredCalls > 1) await new Promise((resolve) => setTimeout(resolve, 3000))
    return { json: overviewJson(sampleBlocks()) }
  })
  // Tuổi của dữ liệu cache: từ 60 giây trở lên.
  const oldAge = new RegExp(
    `^${escapeRegExp(common.freshness.updated).replace(escapeRegExp('{{seconds}}'), '([6-9]\\d|\\d{3,})')}$`,
  )
  await page.goto('/bai')
  await expect(blockButton(page, 'F5')).toBeVisible()

  // Đổi sang bộ lọc khác, để 60 giây trôi, rồi về khóa không lọc (còn trong cache, 60 giây tuổi).
  await filterGroup(page).getByRole('button', { name: yo.filters.kind, exact: true }).click()
  await page.getByRole('button', { name: yo.kinds.RF, exact: true }).click()
  await expect(blockButton(page, 'F5').locator('[data-slot="heatmap-value"]')).toHaveText(
    fill(yo.block.matching, { count: 0 }),
  )
  await expect.poll(() => settled).toBe(requests.length)
  await page.clock.fastForward(60_000)
  await filterGroup(page).getByRole('button', { name: yo.filters.clearAll, exact: true }).click()
  await expect(mapSection(page).locator('[data-slot="freshness-age"]')).toHaveText(oldAge)
  await expect(staleChip(page)).toHaveCount(0)

  // Sang màn khác, 60 giây sau quay lại /bai bằng menu: dữ liệu cache cũ hiện, không báo "cũ".
  await mainNav(page).getByRole('link', { name: common.shell.screens['nhat-ky'], exact: true }).click()
  await expect(heading(page)).toHaveText(common.shell.screens['nhat-ky'])
  // Chờ mọi request tổng quan (kể cả lần poll đang chậm lúc rời D1) xong rồi mới cho giờ trôi: lần
  // poll về sau khi giờ đã trôi sẽ ghi mốc cập nhật mới vào cache.
  await expect.poll(() => settled).toBe(requests.length)
  await page.clock.fastForward(60_000)
  await mainNav(page).getByRole('link', { name: common.shell.screens.bai, exact: true }).click()
  await expect(heading(page)).toHaveText(common.shell.screens.bai)
  await expect(mapSection(page).locator('[data-slot="freshness-age"]')).toHaveText(oldAge)
  await expect(staleChip(page)).toHaveCount(0)
  await context.close()
})

for (const [status, body] of [
  [401, { code: 'NOT_AUTHENTICATED', message: 'Bạn chưa đăng nhập.', fields: {} }],
  [403, { code: 'PERMISSION_DENIED', message: 'Tài khoản này không làm được thao tác này.', fields: {} }],
] as const) {
  test(`poll trả ${status}: dừng poll, không báo "cũ", dữ liệu cũ vẫn hiện`, async ({ browser }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    await page.clock.install()
    const requests = recordOverviewRequests(page)
    const server = { denied: false }
    await mockOverview(page, () => (server.denied ? { status, json: body } : { json: overviewJson(sampleBlocks()) }))
    await page.goto('/bai')
    await expect(blockButton(page, 'F5')).toBeVisible()
    await pauseAfterRefresh(page)

    server.denied = true
    const denied = page.waitForResponse((response) => isOverview(response.request()) && response.status() === status)
    await page.clock.runFor(3_001)
    expect(isPoll((await denied).request())).toBe(true)
    await page.evaluate('0')
    const after = requests.length
    await page.clock.runFor(60_000)
    expect(requests.length, 'không poll tiếp sau 401/403').toBe(after)
    await expect(staleChip(page)).toHaveCount(0)
    await expect(blockButton(page, 'F5')).toBeVisible()
    await context.close()
  })
}

test('lần đầu lỗi: "Không tải được tổng quan bãi." kèm "Thử lại"; chip lọc báo không tải được lựa chọn; thử lại được thì hiện heatmap', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = { failing: true }
  await mockOverview(page, () =>
    server.failing
      ? { status: 500, json: { code: 'INTERNAL_ERROR', message: 'Máy chủ gặp lỗi.', fields: {} } }
      : { json: overviewJson(sampleBlocks()) },
  )
  await page.goto('/bai')
  const alert = page.getByRole('alert').filter({ hasText: yo.error })
  await expect(alert).toBeVisible()
  // Chưa có lựa chọn của máy chủ: popover tàu/chuyến báo không tải được (không "đang tải" mãi).
  await filterGroup(page).getByRole('button', { name: yo.filters.vessel, exact: true }).click()
  await expect(page.getByText(yo.filters.optionsError, { exact: true })).toBeVisible()
  await page.keyboard.press('Escape')

  server.failing = false
  await alert.getByRole('button', { name: yo.retry, exact: true }).click()
  await expect(blockButton(page, 'F5')).toBeVisible()
  await expect(alert).toHaveCount(0)
  await context.close()
})

test('GET /api/meta lỗi mãi: hết skeleton, báo lỗi tải kèm "Thử lại"; meta về lại thì "Thử lại" hiện heatmap', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.route('**/api/meta', (route) =>
    route.fulfill({ status: 503, json: { code: 'INTERNAL_ERROR', message: 'Lỗi', fields: {} } }),
  )
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await page.goto('/bai')
  const alert = page.getByRole('alert').filter({ hasText: yo.error })
  await expect(alert).toBeVisible({ timeout: 15_000 })
  await expect(page.locator('[data-slot="yard-heatmap-skeleton"]')).toHaveCount(0)

  await page.unroute('**/api/meta')
  await alert.getByRole('button', { name: yo.retry, exact: true }).click()
  await expect(blockButton(page, 'F5')).toBeVisible()
  await context.close()
})

test('bãi chưa có block: "Bãi chưa có block nào." (link D9 ngoài vùng status) với Điều độ/Quản trị; Quản lý không có link; không lọc, không đổi cách xem, không dòng khu', async ({
  browser,
}) => {
  for (const role of ['DISPATCHER_ADMIN', 'MANAGER'] as const) {
    const { context, page } = await openAs(browser, role)
    await mockOverview(page, () => ({ json: overviewJson([]) }))
    await page.goto('/bai')
    const message = page.getByRole('status').filter({ hasText: yo.empty })
    await expect(message).toHaveText(yo.empty)
    await expect(heatmap(page)).toHaveCount(0)
    await expect(filterGroup(page)).toHaveCount(0)
    await expect(page.getByRole('button', { name: yo.viewTable, exact: true })).toHaveCount(0)
    await expect(page.locator('[data-slot="zone-summary"]')).toHaveCount(0)
    const link = page.getByRole('link', { name: yo.toBlocks, exact: true })
    if (role === 'DISPATCHER_ADMIN') {
      await expect(message.getByRole('link')).toHaveCount(0)
      await link.click()
      await expect(page).toHaveURL(/\/quan-tri\/cau-hinh-bai$/)
    } else {
      await expect(link).toHaveCount(0)
    }
    await context.close()
  }
})

test('màn hẹp: heatmap cuộn trong khung riêng ở 390px; trang không cuộn ngang ở 390, 1024, 1280, 1440px', async ({
  browser,
}) => {
  // 4 độ rộng × 3 trang, mỗi lượt một lần tải trang đầy đủ của Vite dev: vượt 30 giây mặc định khi
  // cả bộ e2e chạy song song.
  test.setTimeout(90_000)
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await mockBlock(page, sampleBlocks())
  for (const width of [390, 1024, 1280, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    for (const path of ['/bai', '/bai?xem=bang', '/bai/F5']) {
      await page.goto(path)
      await expect(heading(page)).toBeVisible()
      // /bai/F5 là D2 (không có vùng "Sơ đồ bãi"): chờ dòng độ mới của chính trang.
      const loaded = path.startsWith('/bai/') ? page.locator('[data-slot="freshness"]').first() : mapSection(page).locator('[data-slot="freshness"]')
      await expect(loaded).toBeVisible()
      expect(await horizontalOverflow(page), `cuộn ngang ở ${path}, ${width}px`).toBe(0)
    }
  }
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/bai')
  await expect(blockButton(page, 'F5')).toBeVisible()
  const frame = heatmap(page)
  const scrolls = await frame.evaluate((element) => element.scrollWidth > element.clientWidth)
  expect(scrolls, 'khung heatmap cuộn ngang ở 390px').toBe(true)
  // Giữ tỷ lệ: ô vẫn cao 30px, hai cột vẫn cạnh nhau.
  await expect(blockButton(page, 'F5').locator('[data-slot="heatmap-cell"]')).toHaveCSS('height', '30px')
  const f1 = await box(blockButton(page, 'F1'))
  const h1 = await box(blockButton(page, 'H1'))
  expect(Math.abs(h1.y - f1.y)).toBeLessThan(2)
  // Từ 1280px cột "Cần xử lý" bên phải; hẹp hơn thì nằm dưới heatmap.
  const attention = await box(page.getByRole('region', { name: yo.attention.heading }))
  expect(attention.y).toBeGreaterThan(f1.y)
  await context.close()
})

test('API thật (không giả): 24 nút block, tên đọc khớp số liệu máy chủ trả', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  // CI chạy trên CSDL mới, chưa có block: nạp cấu hình mặc định qua API. Bãi đã có block (CSDL
  // dev) thì máy chủ trả 409, cũng được.
  const load = await context.request.post('/api/blocks/load-defaults', {
    headers: { ...(await csrfHeaders(context)), 'Idempotency-Key': randomUUID() },
  })
  expect([200, 409], `nạp cấu hình mặc định: ${await load.text()}`).toContain(load.status())

  const requests = recordOverviewRequests(page)
  await page.goto('/bai')
  await expect(heatmap(page).getByRole('button')).toHaveCount(24)
  expect(isPoll(requests[0])).toBe(false)
  // Test khác (D9) có thể đang sửa block song song: so lại tới khi màn và API cùng một bản.
  await expect(async () => {
    const response = await context.request.get(OVERVIEW_PATH)
    expect(response.status()).toBe(200)
    const overview = (await response.json()) as { blocks: BlockJson[] }
    expect(overview.blocks.map((block) => block.code)).toEqual(CODES)
    for (const block of overview.blocks) {
      await expect(page.locator(`[data-block="${block.code}"]`)).toHaveAccessibleName(blockName(block), { timeout: 1000 })
    }
  }).toPass({ timeout: 20_000 })
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Cột "Cần xử lý" (story 4.7 phần C): GET /api/work-orders/attention giả
// ---------------------------------------------------------------------------------------

type AttentionKind = 'SUSPENDED' | 'BLOCKED' | 'NO_RTG'
type AttentionAction = 'CHOOSE_SLOT' | 'OPEN_MAP' | 'OPEN_QUEUE'

function slotJson(code: string) {
  const [block_code, bay, row, tier] = code.split('-')
  return { code, block_code, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

/** Một mục (cùng dạng AttentionItemOut). */
function attentionItem(
  id: number,
  kind: AttentionKind,
  action: AttentionAction,
  extra: { reason?: string; cascade?: number; rtg?: string | null; source?: string | null; target?: string | null } = {},
) {
  const source = extra.source === undefined ? 'F5-31-2-1' : extra.source
  const target = extra.target === undefined ? 'F6-12-3-1' : extra.target
  return {
    action,
    kind,
    cascade_count: extra.cascade ?? 0,
    reason: extra.reason ?? 'Ô đích đã có container.',
    order: {
      id,
      code: `L-${String(id).padStart(6, '0')}`,
      kind: 'TRANSFER',
      kind_label: 'Dời container',
      container: { id: 100 + id, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
      rtg_code: extra.rtg === undefined ? 'RTG-07' : extra.rtg,
      source: source ? slotJson(source) : null,
      target: target ? slotJson(target) : null,
      status: kind === 'SUSPENDED' ? 'SUSPENDED' : 'RELEASED',
      status_label: kind === 'SUSPENDED' ? 'Tạm dừng' : 'Đã phát hành',
      version: 3,
      target_version: 1,
    },
  }
}

const attentionList = (items: ReturnType<typeof attentionItem>[]) => ({ count: items.length, items })
const attentionItems = (page: Page) => attentionPanel(page).locator('[data-slot="attention-item"]')
const attentionCard = (page: Page, code: string) => attentionPanel(page).locator(`[data-slot="attention-item"][data-order="${code}"]`)
const isAttention = (request: Request) => new URL(request.url()).pathname === ATTENTION_PATH
const isLaneAlerts = (request: Request) => new URL(request.url()).pathname === LANE_ALERT_PATH

/** Ba mục của I/O Matrix: Tạm dừng (Chọn ô mới, 1 lệnh phụ thuộc), Bị chặn, Chưa có RTG. */
const THREE = [
  attentionItem(931, 'SUSPENDED', 'CHOOSE_SLOT', { cascade: 1 }),
  attentionItem(932, 'BLOCKED', 'OPEN_QUEUE', { reason: 'Ô đích vi phạm HC-5: block F5 không phải khu reefer.' }),
  attentionItem(933, 'NO_RTG', 'OPEN_QUEUE', { reason: 'Lệnh chưa có RTG.', rtg: null }),
]

test('Cần xử lý (Điều độ): 3 thẻ đúng thứ tự máy chủ; chip loại, lý do nguyên văn, "+1 lệnh phụ thuộc"; mỗi thẻ đúng một hành động; "Chọn ô mới" mở trang riêng', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await mockAttention(page, () => ({ json: attentionList(THREE) }))
  await page.goto('/bai')

  await expect(attentionItems(page)).toHaveCount(3)
  expect(await attentionItems(page).evaluateAll((items) => items.map((item) => item.getAttribute('data-order')))).toEqual([
    'L-000931',
    'L-000932',
    'L-000933',
  ])
  await expect(attentionPanel(page).locator('[data-slot="attention-kind"]')).toHaveText([
    yo.attention.kinds.SUSPENDED,
    yo.attention.kinds.BLOCKED,
    yo.attention.kinds.NO_RTG,
  ])
  await expect(attentionPanel(page).locator('[data-slot="attention-title"]')).toHaveText([
    'L-000931 · Dời container',
    'L-000932 · Dời container',
    'L-000933 · Dời container',
  ])
  await expect(attentionPanel(page).locator('[data-slot="attention-reason"]')).toHaveText(THREE.map((item) => item.reason))
  await expect(attentionCard(page, 'L-000931').locator('[data-slot="attention-route"]')).toHaveText('F5-31-2-1 → F6-12-3-1')
  await expect(attentionCard(page, 'L-000933').locator('[data-slot="attention-rtg"]')).toHaveText(yo.attention.noRtg)
  // "+1 lệnh phụ thuộc" chỉ ở mục có lệnh phụ thuộc.
  await expect(attentionPanel(page).locator('[data-slot="attention-cascade"]')).toHaveText([fill(yo.attention.cascade, { count: 1 })])
  await expect(attentionCard(page, 'L-000931').locator('[data-slot="attention-cascade"]')).toBeVisible()

  // Mỗi thẻ đúng một link hành động.
  for (const code of ['L-000931', 'L-000932', 'L-000933']) await expect(attentionCard(page, code).getByRole('link')).toHaveCount(1)
  const choose = attentionCard(page, 'L-000931').getByRole('link', { name: yo.attention.actions.CHOOSE_SLOT })
  await expect(choose).toHaveAttribute('href', '/lenh/L-000931/chon-o')
  await expect(attentionCard(page, 'L-000932').getByRole('link', { name: yo.attention.actions.OPEN_QUEUE })).toHaveAttribute('href', '/hang-doi')
  await expect(attentionCard(page, 'L-000933').getByRole('link', { name: yo.attention.actions.OPEN_QUEUE })).toHaveAttribute(
    'href',
    '/hang-doi?rtg=none',
  )

  await choose.click()
  await expect(page).toHaveURL(/\/lenh\/L-000931\/chon-o$/)
  await expect(heading(page)).toHaveText(common.shell.screens['chon-o'])
  await context.close()
})

test('Cần xử lý: "Mở trên sơ đồ bãi" tới mặt cắt bay của ô nguồn kèm o=; nguồn rỗng thì ô đích; Quản lý thấy cùng danh sách, không có "Chọn ô mới"', async ({
  browser,
}) => {
  const items = [
    attentionItem(941, 'SUSPENDED', 'CHOOSE_SLOT'),
    attentionItem(942, 'SUSPENDED', 'OPEN_MAP', { reason: 'Container không đúng vị trí.' }),
    attentionItem(943, 'SUSPENDED', 'OPEN_MAP', { reason: 'Container đang bị giữ.', source: null }),
    attentionItem(944, 'NO_RTG', 'OPEN_QUEUE', { rtg: null }),
  ]
  for (const role of ['DISPATCHER_ADMIN', 'MANAGER'] as const) {
    const { context, page } = await openAs(browser, role)
    await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
    await mockAttention(page, () => ({ json: attentionList(items) }))
    await page.goto('/bai')
    await expect(attentionItems(page), role).toHaveCount(4)
    await expect(attentionCard(page, 'L-000942').getByRole('link', { name: yo.attention.actions.OPEN_MAP })).toHaveAttribute(
      'href',
      '/bai/F5/31?o=2-1',
    )
    await expect(attentionCard(page, 'L-000943').getByRole('link', { name: yo.attention.actions.OPEN_MAP })).toHaveAttribute(
      'href',
      '/bai/F6/12?o=3-1',
    )
    await expect(attentionCard(page, 'L-000944').getByRole('link')).toHaveText(yo.attention.actions.OPEN_QUEUE)
    const choose = attentionPanel(page).getByRole('link', { name: yo.attention.actions.CHOOSE_SLOT })
    if (role === 'MANAGER') {
      await expect(choose).toHaveCount(0)
      await expect(attentionCard(page, 'L-000941').getByRole('link')).toHaveCount(0)
      // Lý do vẫn hiện: Quản lý thấy cùng danh sách.
      await expect(attentionCard(page, 'L-000941').locator('[data-slot="attention-reason"]')).toHaveText(items[0].reason)
    } else {
      await expect(choose).toHaveCount(1)
    }
    await context.close()
  }
})

test('Cần xử lý: focus trong cột thì danh sách giữ nguyên, nút "1 mục mới"; bấm thì áp, mục mới có chip "Mới", vùng aria-live đọc một câu', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  const server = { items: [THREE[1]] }
  await mockAttention(page, () => ({ json: attentionList(server.items) }))
  await page.goto('/bai')
  await expect(attentionItems(page)).toHaveCount(1)

  // Focus vào link của thẻ đang có, rồi máy chủ có thêm một mục ở đầu.
  await attentionCard(page, 'L-000932').getByRole('link').focus()
  server.items = [THREE[0], THREE[1]]
  await page.waitForResponse((response) => isAttention(response.request()) && isPoll(response.request()))
  const pending = attentionPanel(page).getByRole('button', { name: fill(yo.attention.pending.new, { count: 1 }), exact: true })
  await expect(pending).toBeVisible()
  await expect(attentionItems(page)).toHaveCount(1)
  await expect(attentionCard(page, 'L-000932').getByRole('link')).toBeFocused()
  await expect(page.locator('[data-slot="attention-announcement"]')).toHaveText(`${fill(yo.attention.announce.pendingNew, { count: 1 })}.`)

  await pending.click()
  await expect(attentionItems(page)).toHaveCount(2)
  await expect(attentionCard(page, 'L-000931').locator('[data-slot="new-chip"]')).toHaveText(yo.attention.new)
  await expect(attentionCard(page, 'L-000932').locator('[data-slot="new-chip"]')).toHaveCount(0)
  await expect(page.locator('[data-slot="attention-announcement"]')).toHaveText(`${fill(yo.attention.announce.added, { count: 1 })}.`)
  await context.close()
})

test('Cần xử lý: "Tạm dừng cập nhật" thì không poll, nút thành "Tiếp tục" (aria-pressed); "Tiếp tục" tải lại ngay', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await mockAttention(page, () => ({ json: attentionList(THREE) }))
  const requests: Request[] = []
  const laneRequests: Request[] = []
  page.on('request', (request) => {
    if (isAttention(request)) requests.push(request)
    if (isLaneAlerts(request)) laneRequests.push(request)
  })
  await page.goto('/bai')
  await expect(attentionItems(page)).toHaveCount(3)

  const pause = attentionPanel(page).getByRole('button', { name: yo.attention.pause, exact: true })
  await expect(pause).toHaveAttribute('aria-pressed', 'false')
  await pause.click()
  const resume = attentionPanel(page).getByRole('button', { name: yo.attention.resume, exact: true })
  await expect(resume).toHaveAttribute('aria-pressed', 'true')
  await expect(attentionPanel(page).locator('[data-slot="freshness-paused"]')).toBeVisible()
  const before = requests.length
  const laneBefore = laneRequests.length
  // Hơn một nhịp poll (3 giây): không request nào của cột, kể cả hai nhóm ở làn/cảnh báo.
  await page.waitForTimeout(4000)
  expect(requests.length).toBe(before)
  expect(laneRequests.length).toBe(laneBefore)

  const reloaded = page.waitForRequest(isAttention)
  const laneReloaded = page.waitForRequest(isLaneAlerts)
  await resume.click()
  await reloaded
  await laneReloaded
  expect(laneRequests.length).toBeGreaterThan(laneBefore)
  await expect(attentionPanel(page).getByRole('button', { name: yo.attention.pause, exact: true })).toHaveAttribute('aria-pressed', 'false')
  await context.close()
})

test('Cần xử lý: lần đầu lỗi thì "Không tải được mục cần xử lý." kèm "Thử lại"; thử lại được thì hiện danh sách', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  const server = { failing: true }
  await mockAttention(page, () =>
    server.failing
      ? { status: 500, json: { code: 'INTERNAL_ERROR', message: 'Máy chủ gặp lỗi.', fields: {} } }
      : { json: attentionList(THREE) },
  )
  await page.goto('/bai')
  const alert = attentionPanel(page).getByRole('alert').filter({ hasText: yo.attention.error })
  await expect(alert).toBeVisible()
  // Sơ đồ vẫn hiện: lỗi của cột không chặn tổng quan.
  await expect(blockButton(page, 'F5')).toBeVisible()

  server.failing = false
  await alert.getByRole('button', { name: common.loadError.retry, exact: true }).click()
  await expect(attentionItems(page)).toHaveCount(3)
  await expect(alert).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Story 5.5 phần B: nhóm "Ở làn cổng" và "Cảnh báo mở" (GET /api/attention/lane-and-alerts giả)
// ---------------------------------------------------------------------------------------

function laneAttentionJson(id: number, kind: string) {
  return {
    id,
    kind,
    lane: 'IN-3',
    lane_label: 'Làn IN 3',
    created_at: '2026-12-05T03:38:00Z',
    truck_visit_code: 'LX-000457',
    container_number: 'TCXU0759543',
    container_number_display: 'TCXU 075954 3',
  }
}

function alertAttentionJson(id: number, kind: 'SEAL_MISMATCH' | 'HC_VIOLATION') {
  return {
    id,
    kind,
    kind_label: kind === 'SEAL_MISMATCH' ? 'Sai seal' : 'Vi phạm ràng buộc cứng',
    container_id: 70 + id,
    container_number: kind === 'SEAL_MISMATCH' ? 'TCXU0759543' : 'MSCU1234566',
    container_number_display: kind === 'SEAL_MISMATCH' ? 'TCXU 075954 3' : 'MSCU 123456 6',
    detail: kind === 'SEAL_MISMATCH' ? 'Sai seal ở làn IN 3 (LX-000457)' : 'Ô vi phạm HC-5.',
    opened_at: '2026-12-05T03:40:00Z',
    resolvable: kind !== 'HC_VIOLATION',
  }
}

const laneCards = (page: Page) => attentionPanel(page).locator('[data-slot="attention-lane-item"]')
const alertCards = (page: Page) => attentionPanel(page).locator('[data-slot="attention-alert-item"]')

test('Cần xử lý (Điều độ): nhóm "Ở làn cổng" (NO_FEASIBLE_SLOT, "Xem lượt xe") và "Cảnh báo mở" (SEAL_MISMATCH gỡ được, HC_VIOLATION "Mở container"); gỡ xong thì nhóm tải lại', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  const server = {
    lane_items: [laneAttentionJson(931, 'NO_FEASIBLE_SLOT')],
    alert_items: [alertAttentionJson(931, 'SEAL_MISMATCH'), alertAttentionJson(932, 'HC_VIOLATION')],
  }
  await mockLaneAlerts(page, () => ({ json: server }))
  const resolves: Request[] = []
  await page.route(
    (url) => /^\/api\/containers\/\d+\/alerts\/\d+\/resolve$/.test(url.pathname),
    (route) => {
      resolves.push(route.request())
      server.alert_items = server.alert_items.filter((alert) => alert.id !== 931)
      return route.fulfill({ json: {} })
    },
  )
  await page.goto('/bai')

  // Cột không còn "trống" khi chỉ có hai nhóm mới.
  await expect(attentionPanel(page).getByText(yo.attention.empty, { exact: true })).toHaveCount(0)
  await expect(attentionPanel(page).getByRole('heading', { name: yo.attention.laneGroup, exact: true })).toBeVisible()
  await expect(laneCards(page)).toHaveCount(1)
  const lane = laneCards(page).first()
  await expect(lane).toHaveAttribute('data-key', 'lane-931')
  await expect(lane.locator('[data-slot="attention-lane-kind"]')).toHaveText(common.gateIn.attemptKinds.NO_FEASIBLE_SLOT)
  await expect(lane.locator('[data-slot="attention-lane-title"]')).toHaveText('LX-000457 · Làn IN 3')
  await expect(lane.locator('[data-slot="attention-lane-container"]')).toHaveText('TCXU 075954 3')
  await expect(lane.getByRole('link')).toHaveCount(1)
  // Story 5.10 phần B: thẻ làn mở chi tiết D6 của lượt, không còn "Mở container".
  await expect(lane.getByRole('link', { name: yo.attention.viewVisit })).toHaveAttribute('href', '/luot-xe-cong/LX-000457')
  await expect(lane.getByRole('link', { name: yo.attention.openContainer })).toHaveCount(0)

  await expect(attentionPanel(page).getByRole('heading', { name: yo.attention.alertGroup, exact: true })).toBeVisible()
  await expect(alertCards(page)).toHaveCount(2)
  const seal = attentionPanel(page).locator('[data-key="alert-931"]')
  const hc = attentionPanel(page).locator('[data-key="alert-932"]')
  await expect(seal.locator('[data-slot="attention-alert-kind"]')).toHaveText('Sai seal')
  await expect(seal.locator('[data-slot="attention-alert-detail"]')).toHaveText('Sai seal ở làn IN 3 (LX-000457)')
  await expect(seal.getByRole('link')).toHaveCount(0)
  await expect(hc.getByRole('button')).toHaveCount(0)
  await expect(hc.getByRole('link', { name: yo.attention.openContainer })).toHaveAttribute('href', '/container/MSCU1234566')

  await seal.getByRole('button', { name: common.containerFacts.alert.open, exact: true }).click()
  await fillReason(seal, 'Đã kiểm lại seal tại cổng, khớp biên bản.')
  await seal.getByRole('button', { name: common.containerFacts.alert.submit, exact: true }).click()
  await expect(page.locator('[data-slot="facts-notice"]')).toHaveText(fill(common.containerFacts.alert.done, { kind: 'Sai seal' }))
  await expect(alertCards(page)).toHaveCount(1, { timeout: 1_000 })
  expect(resolves).toHaveLength(1)
  expect(new URL(resolves[0].url()).pathname).toBe('/api/containers/1001/alerts/931/resolve')
  await context.close()
})

test('Cần xử lý (Điều độ, retro Epic 5 A1): thẻ "Ở làn cổng" có "Bỏ khỏi danh sách", bấm thì POST dismiss và nhóm tải lại; lỗi 5xx hiện câu máy chủ kèm "Thử lại"', async ({
  browser,
}) => {
  const FAILED = { code: 'INTERNAL_ERROR', message: 'Máy chủ đang bận, thử lại sau.', fields: {} }
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  const server = {
    lane_items: [laneAttentionJson(931, 'HELD'), { ...laneAttentionJson(932, 'SEAL_MISMATCH'), truck_visit_code: 'LX-000458' }],
    alert_items: [],
  }
  let laneFetches = 0
  await mockLaneAlerts(page, () => {
    laneFetches += 1
    return { json: server }
  })
  const dismisses: number[] = []
  let failNext = false
  await page.route(
    (url) => /^\/api\/gate\/lane-attempts\/\d+\/dismiss$/.test(url.pathname),
    (route) => {
      const id = Number(new URL(route.request().url()).pathname.split('/')[4])
      dismisses.push(id)
      if (failNext) {
        failNext = false
        return route.fulfill({ status: 503, json: FAILED })
      }
      server.lane_items = server.lane_items.filter((item) => item.id !== id)
      return route.fulfill({ json: { ...laneAttentionJson(id, 'HELD'), status: 'DISMISSED', closed_at: new Date().toISOString() } })
    },
  )
  await page.goto('/bai')

  await expect(laneCards(page)).toHaveCount(2)
  const held = attentionPanel(page).locator('[data-key="lane-931"]')
  const seal = attentionPanel(page).locator('[data-key="lane-932"]')
  await expect(held.locator('[data-slot="attention-lane-dismiss"]')).toHaveText(yo.attention.dismiss)

  // Bỏ dòng 931: POST đúng id, nhóm tải lại, thẻ biến mất.
  const before = laneFetches
  await held.getByRole('button', { name: yo.attention.dismiss, exact: true }).click()
  await expect(held).toHaveCount(0, { timeout: 1_000 })
  expect(laneFetches).toBeGreaterThan(before)
  expect(dismisses).toEqual([931])

  // Bỏ dòng 932 lỗi 5xx: câu của máy chủ ở thẻ, nút thành "Thử lại"; thử lại được thì thẻ biến mất.
  failNext = true
  await seal.getByRole('button', { name: yo.attention.dismiss, exact: true }).click()
  await expect(seal.locator('[data-slot="attention-lane-error"]')).toHaveText(FAILED.message)
  await expect(seal.locator('[data-slot="attention-lane-dismiss"]')).toHaveText(yo.attention.dismissRetry)
  await seal.getByRole('button', { name: yo.attention.dismissRetry, exact: true }).click()
  await expect(seal).toHaveCount(0, { timeout: 1_000 })
  expect(dismisses).toEqual([931, 932, 932])
  await context.close()
})

test('Cần xử lý (Quản lý): hai nhóm hiện như Điều độ, nhưng mọi mục cảnh báo chỉ có "Mở container", thẻ "Ở làn cổng" không có "Bỏ khỏi danh sách"; nhóm trống thì ẩn', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await mockLaneAlerts(page, () => ({
    json: {
      lane_items: [laneAttentionJson(931, 'HELD')],
      alert_items: [alertAttentionJson(931, 'SEAL_MISMATCH'), alertAttentionJson(932, 'HC_VIOLATION')],
    },
  }))
  await page.goto('/bai')
  await expect(alertCards(page)).toHaveCount(2)
  await expect(laneCards(page)).toHaveCount(1)
  await expect(laneCards(page).first().getByRole('button')).toHaveCount(0)
  await expect(laneCards(page).first().locator('[data-slot="attention-lane-dismiss"]')).toHaveCount(0)
  await expect(attentionPanel(page).getByRole('heading', { name: yo.attention.planGroup, exact: true })).toHaveCount(0)
  for (const key of ['alert-931', 'alert-932']) {
    const card = attentionPanel(page).locator(`[data-key="${key}"]`)
    await expect(card.getByRole('button')).toHaveCount(0)
    await expect(card.getByRole('link', { name: yo.attention.openContainer })).toHaveCount(1)
  }
  await context.close()
})

test('Cần xử lý: hai nhóm ở làn/cảnh báo lần đầu lỗi thì "Không tải được mục ở làn cổng…" kèm "Thử lại", không hiện câu trống; thử lại được thì hiện nhóm', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  const server = { failing: true }
  await mockLaneAlerts(page, () =>
    server.failing
      ? { status: 500, json: { code: 'INTERNAL_ERROR', message: 'Máy chủ gặp lỗi.', fields: {} } }
      : { json: { lane_items: [laneAttentionJson(931, 'NO_FEASIBLE_SLOT')], alert_items: [] } },
  )
  await page.goto('/bai')
  const alert = attentionPanel(page).getByRole('alert').filter({ hasText: yo.attention.laneError })
  await expect(alert).toBeVisible()
  await expect(alert.getByRole('button', { name: common.loadError.retry, exact: true })).toBeVisible()
  await expect(attentionPanel(page).getByText(yo.attention.empty, { exact: true })).toHaveCount(0)

  server.failing = false
  await alert.getByRole('button', { name: common.loadError.retry, exact: true }).click()
  await expect(laneCards(page)).toHaveCount(1)
  await expect(attentionPanel(page).getByRole('heading', { name: yo.attention.laneGroup, exact: true })).toBeVisible()
  await expect(alert).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Kế hoạch chờ duyệt (story 6.2 phần B)
// ---------------------------------------------------------------------------------------

test('Cần xử lý (Điều độ): nhóm "Kế hoạch chờ duyệt" với mã · chuyến, số lệnh và đúng một hành động "Xem kế hoạch" tới D3', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await mockAttention(page, () => ({ json: EMPTY_ATTENTION }))
  await mockLaneAlerts(page, () => ({
    json: {
      ...EMPTY_LANE_ALERTS,
      plan_items: [
        { code: 'KH-000012', visit_code: 'VAM CO / 1903N', order_count: 36, updated_at: '2026-12-05T03:40:00Z', supersedes_code: null },
      ],
    },
  }))
  await page.goto('/bai')

  // Cột không còn "trống" khi chỉ có nhóm kế hoạch.
  await expect(attentionPanel(page).getByText(yo.attention.empty, { exact: true })).toHaveCount(0)
  const group = attentionPanel(page).locator('[data-slot="attention-plan-group"]')
  await expect(group.getByRole('heading', { name: yo.attention.planGroup, exact: true })).toBeVisible()
  const card = group.locator('[data-slot="attention-plan-item"]')
  await expect(card).toHaveCount(1)
  await expect(card).toHaveAttribute('data-key', 'plan-KH-000012')
  await expect(card.locator('[data-slot="attention-plan-title"]')).toHaveText('KH-000012 · VAM CO / 1903N')
  await expect(card.locator('[data-slot="attention-plan-orders"]')).toHaveText('36')
  // 03:40 UTC là 10:40 05/12 giờ Việt Nam (giờ kèm ngày: kế hoạch có thể chờ từ hôm trước).
  await expect(card.locator('[data-slot="attention-plan-time"]')).toHaveText('10:40 05/12')
  // Kế hoạch thường: không có dòng "Thay thế …".
  await expect(card.locator('[data-slot="attention-plan-supersedes"]')).toHaveCount(0)
  await expect(card.getByRole('link')).toHaveCount(1)
  await expect(card.locator('[data-slot="attention-action"]')).toHaveText(yo.attention.viewPlan)
  await expect(card.getByRole('link', { name: yo.attention.viewPlan })).toHaveAttribute('href', '/ke-hoach-tau/KH-000012')
  await context.close()
})

test('Cần xử lý (Quản lý): máy chủ trả plan_items rỗng, không có nhóm "Kế hoạch chờ duyệt"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await mockAttention(page, () => ({ json: EMPTY_ATTENTION }))
  await mockLaneAlerts(page, () => ({ json: EMPTY_LANE_ALERTS }))
  await page.goto('/bai')
  await expect(attentionPanel(page).getByText(yo.attention.empty, { exact: true })).toBeVisible()
  await expect(attentionPanel(page).locator('[data-slot="attention-plan-group"]')).toHaveCount(0)
  await expect(attentionPanel(page).locator('[data-slot="attention-replacement-group"]')).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Kế hoạch thay thế (story 6.6 phần C)
// ---------------------------------------------------------------------------------------

const REPLACEMENT_ITEM = {
  code: 'KH-000014',
  supersedes_code: 'KH-000012',
  vessel_visit_id: 7,
  visit_code: 'VAM CO / 1903N',
  failure_code: 'EXPIRED',
  message: 'Bộ tối ưu không trả kết quả; kế hoạch cũ giữ nguyên.',
  updated_at: '2026-12-05T03:40:00Z',
}

test('Cần xử lý (Điều độ): nhóm "Kế hoạch thay thế không có kết quả": mã · chuyến, nhãn quá hạn, "KH-… giữ nguyên", đúng một hành động "Xem kế hoạch cũ" tới kế hoạch cũ', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await mockAttention(page, () => ({ json: EMPTY_ATTENTION }))
  await mockLaneAlerts(page, () => ({ json: { ...EMPTY_LANE_ALERTS, replacement_items: [REPLACEMENT_ITEM] } }))
  await page.goto('/bai')

  // Cột không còn "trống" khi chỉ có nhóm kế hoạch thay thế.
  await expect(attentionPanel(page).getByText(yo.attention.empty, { exact: true })).toHaveCount(0)
  const group = attentionPanel(page).locator('[data-slot="attention-replacement-group"]')
  await expect(group.getByRole('heading', { name: yo.attention.replacementGroup, exact: true })).toBeVisible()
  const card = group.locator('[data-slot="attention-replacement-item"]')
  await expect(card).toHaveCount(1)
  await expect(card).toHaveAttribute('data-key', 'replacement-KH-000014')
  await expect(card).toHaveAttribute('data-plan', 'KH-000014')
  await expect(card.locator('[data-slot="attention-replacement-title"]')).toHaveText('KH-000014 · VAM CO / 1903N')
  await expect(card.locator('[data-slot="attention-replacement-failure"]')).toHaveText(common.vesselPlans.replacement.failures.EXPIRED)
  await expect(card.locator('[data-slot="attention-replacement-message"]')).toHaveText(REPLACEMENT_ITEM.message)
  await expect(card.locator('[data-slot="attention-replacement-kept"]')).toHaveText(fill(yo.attention.replacementKept, { code: 'KH-000012' }))
  await expect(card.locator('[data-slot="attention-replacement-time"]')).toHaveText('10:40 05/12')
  await expect(card.getByRole('link')).toHaveCount(1)
  await expect(card.locator('[data-slot="attention-action"]')).toHaveText(yo.attention.replacementViewOld)
  await expect(card.getByRole('link', { name: yo.attention.replacementViewOld })).toHaveAttribute('href', '/ke-hoach-tau/KH-000012')
  // Không có nhóm "Kế hoạch chờ duyệt" khi máy chủ không trả mục nào.
  await expect(attentionPanel(page).locator('[data-slot="attention-plan-group"]')).toHaveCount(0)
  await context.close()
})

test('Cần xử lý (Điều độ): thẻ "Kế hoạch chờ duyệt" của kế hoạch thay thế có dòng "Thay thế KH-…"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await mockAttention(page, () => ({ json: EMPTY_ATTENTION }))
  await mockLaneAlerts(page, () => ({
    json: {
      ...EMPTY_LANE_ALERTS,
      plan_items: [
        { code: 'KH-000014', visit_code: 'VAM CO / 1903N', order_count: 3, updated_at: '2026-12-05T03:40:00Z', supersedes_code: 'KH-000012' },
      ],
    },
  }))
  await page.goto('/bai')

  const card = attentionPanel(page).locator('[data-slot="attention-plan-item"]')
  await expect(card).toHaveCount(1)
  await expect(card.locator('[data-slot="attention-plan-supersedes"]')).toHaveText(fill(yo.attention.planSupersedes, { code: 'KH-000012' }))
  await expect(card.getByRole('link', { name: yo.attention.viewPlan })).toHaveAttribute('href', '/ke-hoach-tau/KH-000014')
  await context.close()
})

test('Cần xử lý (Quản lý): replacement_items rỗng, không có nhóm "Kế hoạch thay thế không có kết quả"; mock cũ thiếu trường cũng coi như rỗng', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await mockOverview(page, () => ({ json: overviewJson(sampleBlocks()) }))
  await mockAttention(page, () => ({ json: EMPTY_ATTENTION }))
  // Bản cũ của API (chưa có `replacement_items`).
  await mockLaneAlerts(page, () => ({ json: { lane_items: [], alert_items: [], plan_items: [] } }))
  await page.goto('/bai')
  await expect(attentionPanel(page).getByText(yo.attention.empty, { exact: true })).toBeVisible()
  await expect(attentionPanel(page).locator('[data-slot="attention-replacement-group"]')).toHaveCount(0)
  await context.close()
})
