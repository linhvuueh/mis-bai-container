import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page, type Request } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { fillReason, reasonText } from './reason.ts'
import { ACQUIRE_TIMEOUT_MS, acquireLock, E2E_CONTAINERS_LOCK } from './locks.ts'

// I/O Matrix story 2.8 phần B: D2 · Block → bay → mặt cắt (/bai/<mã>, /bai/<mã>/<bay>) và panel ô.
// Repo chưa có unit test frontend, nên hàm thuần của src/features/yard-block (tên đọc bay và ô,
// dựng lưới, chốt container lơ lửng/trùng ô) được phủ ở đây.
//
// - Số liệu bãi của CSDL dev và CI khác nhau, nên các trạng thái kiểm bằng
//   GET /api/yard/blocks/{code} và GET /api/yard/blocks/{code}/bays/{bay} giả (page.route) với dữ
//   liệu cố định, bãi giả 6 row × 75 bay × 4 tier (bố cục trước 19/12/2026, không đọc cấu hình
//   mặc định; số container đúng chữ số kiểm tra, mã chủ sở hữu giả lập).
// - Một test đi tới API thật, không giả: dải bay và mặt cắt của bay có container e2e cố định
//   (`manage.py seed_e2e_containers`) khớp số liệu máy chủ trả, kể cả ô có container.
//
// Story 4.3 phần B thêm nút "Dời container" ở panel ô và bộ chọn ô (transfer-picker.tsx): các trạng
// thái kiểm bằng GET /api/blocks, GET /api/work-orders/transfer-slots(/check) và POST
// /api/work-orders/transfers giả. Hai test cuối file đi tới API thật và có ghi: tạo lệnh dời cho hai
// container e2e cố định. Lệnh dọn `reset_e2e_work_orders` chỉ chạy ở đầu `scripts/check.sh e2e`
// (bước E2E 1/3), không chạy giữa các test hay giữa hai lần chạy Playwright tay: chạy lại file này
// mà không qua check.sh thì hai container đã có lệnh từ lần trước, và hai test đó tự bỏ qua (`test.skip`
// kèm lý do).
//
// Story 5.6 phần B gỡ khóa "bị đè" của "Dời container": container bị đè mở được bộ chọn; tạo lệnh trả 201 với
// lệnh Đang lập (`PLANNING`, giả) thì toast `createdBuried` ("… MIS đang tạo lệnh đảo cho container phía trên.").
//
// Story 4.9 phần B thêm nút "Sửa tồn bãi" và khối sửa (correction-panel.tsx): chỉ kiểm bằng POST
// /api/inventory-corrections giả, không có test API thật (sửa tồn bãi thật làm đổi vị trí container e2e mà
// các test khác dựa vào).
//
// Các test trong file chạy nối tiếp. Mỗi vai trò đăng nhập một lần (`sessionOf`). Chữ giao diện
// đọc từ file dịch.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  errors: { network: string }
  form: { required: string }
  reasonField: { label: string; missing: string }
  login: { username: string; password: string; submit: string }
  freshness: { refresh: string }
  shell: { mainNav: string; screens: LabelMap }
  x1: { forbidden: { heading: string }; notFound: { heading: string } }
  yardOverview: { retry: string; viewTable: string; table: { label: string } }
  yardBlock: {
    breadcrumb: { label: string; yard: string; bay: string }
    heading: string
    headingBay: string
    summary: { label: string }
    viewTable: string
    viewStrip: string
    strip: { label: string }
    table: { label: string; columns: LabelMap }
    error: string
    section: { label: string; view: string; viewNote: string; mismatch: string; error: string; tierAxis: string }
    panel: {
      heading: string
      none: string
      empty: string
      reserved: string
      reservedNoOrder: string
      occupiedUnknown: string
      viewContainer: string
      condition: { load: { ok: string; no: string }; deliver: { ok: string; no: string } }
      causes: LabelMap
    }
    transfer: {
      open: string
      hasOrder: string
      heading: string
      typed: string
      check: string
      target: string
      noTarget: string
      needTarget: string
      submit: string
      cancel: string
      retry: string
      created: string
      createdBuried: string
      reasonHeading: string
      noReason: string
    }
    correction: {
      open: string
      heading: string
      legend: string
      kinds: { MOVE: string; REMOVE: string; PLACE: string }
      hasOrder: string
      slot: string
      number: string
      holder: string
      removeEffect: string
      needSlot: string
      submit: { MOVE: string; PLACE: string; REMOVE: string }
      submitting: string
      cancel: string
      retry: string
      done: { MOVE: string; PLACE: string; REMOVE: string }
      cancelled: string
      suspended: string
      resumed: string
    }
    alertKinds: LabelMap
  }
}
const yb = common.yardBlock

type RoleKey = 'GATE' | 'DISPATCHER_ADMIN' | 'MANAGER'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
  // Đăng nhập ở cỡ máy tính: GATE từ 1024px vào G6 (story 3.5 phần B).
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
}

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const BLOCKS_PATH = '/api/yard/blocks/'
/** Container e2e cố định đang ở bãi (mis/operations/management/commands/seed_e2e_containers.py). */
const E2E_NUMBER = 'EZEU0000016'
const OVERVIEW_PATH = '/api/yard/overview'

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Dữ liệu giả, cùng dạng YardBlockOut, YardBayOut, YardOverviewOut
// ---------------------------------------------------------------------------------------

const ROWS = 6
const TIER_LIMIT = 4
const BAYS = 75
const BAY_CAPACITY = ROWS * TIER_LIMIT

/** Làm tròn xuống 1 chữ số thập phân như máy chủ. */
function floorPercent(occupied: number, capacity: number): number {
  return Math.floor((occupied * 1000) / capacity) / 10
}

/** Dải bay mẫu của F5: bay 31 có 22/24 container và 2 ô giữ chỗ (91,6%), vài bay quanh đó đầy
 *  dần, còn lại trống. */
const SAMPLE_BAYS: Record<number, { occupied: number; reserved?: number }> = {
  28: { occupied: 6 },
  29: { occupied: 12 },
  30: { occupied: 20 },
  31: { occupied: 22, reserved: 2 },
  32: { occupied: 24 },
  33: { occupied: 15, reserved: 1 },
}

function summaryJson(code: string, occupied: number) {
  const capacity = ROWS * BAYS * TIER_LIMIT
  return {
    code,
    side: code[0],
    direction: 'EXPORT',
    special_zone: 'NONE',
    rows: ROWS,
    bays: BAYS,
    tier_limit: TIER_LIMIT,
    capacity,
    occupied,
    fill_percent: floorPercent(occupied, capacity),
  }
}

function blockJson(code = 'F5', sample = SAMPLE_BAYS) {
  const bays = Array.from({ length: BAYS }, (_, index) => {
    const bay = index + 1
    const { occupied = 0, reserved = 0 } = sample[bay] ?? {}
    return { bay, capacity: BAY_CAPACITY, occupied, reserved, fill_percent: floorPercent(occupied, BAY_CAPACITY) }
  })
  const occupied = bays.reduce((sum, bay) => sum + bay.occupied, 0)
  return { block: summaryJson(code, occupied), bays, generated_at: new Date().toISOString() }
}

interface ContainerJson {
  id: number
  number: string
  number_display: string
  serial: string
  kind: 'GP' | 'RF' | 'DG'
  direction: 'EXPORT' | 'IMPORT' | 'EMPTY'
  customs_status: 'CLEARED' | 'NOT_CLEARED'
  load_eligible: boolean
  deliver_eligible: boolean
  held: boolean
  held_reasons: { code: string; message: string }[]
  open_alerts: { id: number; kind: string; detail: string }[]
  imdg_class: string | null
  set_temperature_c: number | null
  pod: string | null
  vessel_visit: { id: number; label: string } | null
  vgm_kg: number | null
}

let containerId = 100

function container(number: string, extra: Partial<ContainerJson> = {}): ContainerJson {
  containerId += 1
  return {
    id: containerId,
    number,
    number_display: `${number.slice(0, 4)} ${number.slice(4, 10)} ${number.slice(10)}`,
    serial: number.slice(4, 10),
    kind: 'GP',
    direction: 'EXPORT',
    customs_status: 'CLEARED',
    load_eligible: true,
    deliver_eligible: false,
    held: false,
    held_reasons: [],
    open_alerts: [],
    imdg_class: null,
    set_temperature_c: null,
    pod: 'SGSIN',
    vessel_visit: { id: 7, label: 'MIS ANNA / 245N' },
    vgm_kg: 21800,
    ...extra,
  }
}

interface CellJson {
  slot: { block_code: string; bay: number; row: number; tier: number; code: string }
  kind: 'OCCUPIED' | 'RESERVED'
  container: ContainerJson | null
  holder_order_id: number | null
  /** Mã lệnh giữ ô; chỉ có ở RESERVED (story 4.3 phần A). */
  holder_order_code: string | null
  /** Có container ở tier cao hơn cùng row; chỉ OCCUPIED. */
  buried: boolean
  /** Lệnh đang hoạt động của lượt ở ô. */
  active_order: { id: number; code: string } | null
  position: { cause: string; occurred_at: string; suggestion_source: string | null } | null
}

const SEEDED_AT = '2026-11-25T03:15:00Z'

function occupied(row: number, tier: number, box: ContainerJson, bay = 31, block = 'F5'): CellJson {
  return {
    slot: { block_code: block, bay, row, tier, code: `${block}-${bay}-${row}-${tier}` },
    kind: 'OCCUPIED',
    container: box,
    holder_order_id: null,
    holder_order_code: null,
    buried: false,
    active_order: null,
    position: { cause: 'SEED', occurred_at: SEEDED_AT, suggestion_source: null },
  }
}

/** Mã lệnh như máy chủ (`common.codes`): L- và 6 chữ số. */
function orderCode(order: number): string {
  return `L-${String(order).padStart(6, '0')}`
}

function reserved(row: number, tier: number, order: number, bay = 31, block = 'F5'): CellJson {
  return {
    slot: { block_code: block, bay, row, tier, code: `${block}-${bay}-${row}-${tier}` },
    kind: 'RESERVED',
    container: null,
    holder_order_id: order,
    holder_order_code: orderCode(order),
    buried: false,
    active_order: null,
    position: null,
  }
}

/** Số container hợp lệ (iso6346.py --generate 24 --seed 31), mã chủ sở hữu giả lập. */
const NUMBERS = [
  'TCXU4923887', 'MINU8010875', 'HPXU1476979', 'TCXU1454277', 'MINU5612101', 'BRVU7460728',
  'VNLU1545610', 'TCXU6943326', 'TCXU1432128', 'BRVU5616827', 'DNGU5516230', 'HPXU2148830',
  'MINU1238879', 'TCXU8076630', 'HPXU3581232', 'BRVU2159305', 'SGPU4109787', 'SGPU6258497',
  'BRVU2205490', 'BRVU4365619', 'TCXU0540684', 'VNLU3727737',
]

/** Container của ô R2T1: TCXU 075954 3, chưa thông quan nên bị giữ (không có cảnh báo). */
const HELD = () =>
  container('TCXU0759543', {
    customs_status: 'NOT_CLEARED',
    load_eligible: false,
    held: true,
    held_reasons: [{ code: 'NOT_CLEARED', message: 'Container chưa thông quan.' }],
    vgm_kg: 24600,
  })

/** Container của ô R3T1: cảnh báo mở "Sai seal" nên bị giữ. */
const ALERTED = () =>
  container('VNLU2137607', {
    load_eligible: false,
    held: true,
    held_reasons: [{ code: 'OPEN_ALERT', message: 'Container còn cảnh báo mở: Sai seal.' }],
    open_alerts: [{ id: 501, kind: 'SEAL_MISMATCH', detail: 'Seal thực tế VN 88413 khác seal khai báo VN 88412.' }],
  })

/** Mặt cắt bay 31 mẫu: 22 container (R2T1 bị giữ, R3T1 có cảnh báo), R5T4 và R6T4 giữ chỗ cho
 *  lệnh #7. `empty` bỏ thêm vài ô (ô trên cùng của một row, để không có container lơ lửng). */
function sampleCells({ empty = [] as string[] } = {}): CellJson[] {
  const cells: CellJson[] = []
  let next = 0
  for (let row = 1; row <= ROWS; row += 1) {
    for (let tier = 1; tier <= TIER_LIMIT; tier += 1) {
      const key = `${row}-${tier}`
      if (empty.includes(key)) continue
      if ((row === 5 || row === 6) && tier === 4) {
        cells.push(reserved(row, tier, 7))
        continue
      }
      const box = key === '2-1' ? HELD() : key === '3-1' ? ALERTED() : container(NUMBERS[next++])
      cells.push(occupied(row, tier, box))
    }
  }
  return cells
}

function bayJson(cells: CellJson[], bay = 31, code = 'F5') {
  const occupiedCount = cells.filter((cell) => cell.kind === 'OCCUPIED').length
  return {
    bay,
    block: summaryJson(code, occupiedCount),
    cells,
    rows: ROWS,
    tiers: TIER_LIMIT,
    tier_limit: TIER_LIMIT,
    generated_at: new Date().toISOString(),
  }
}

const NOT_FOUND = { status: 404, json: { code: 'NOT_FOUND', message: 'Không tìm thấy.', fields: {} } }

type Answer = { status?: number; json?: unknown }

/** API D2 giả: `respond` nhận mã block và bay (undefined với GET block). */
async function mockYard(
  page: Page,
  respond: (code: string, bay: number | undefined, request: Request) => Answer | Promise<Answer>,
) {
  await page.route(
    (url) => url.pathname.startsWith(BLOCKS_PATH),
    async (route) => {
      const [code, , bay] = new URL(route.request().url()).pathname.slice(BLOCKS_PATH.length).split('/')
      const answer = await respond(code, bay === undefined ? undefined : Number(bay), route.request())
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
}

/** Dữ liệu mẫu cố định cho mọi block và bay: bay 31 là mặt cắt mẫu, bay khác trống. */
async function mockSample(page: Page) {
  await mockYard(page, (code, bay) => {
    if (bay === undefined) return { json: blockJson(code) }
    if (bay < 1 || bay > BAYS) return NOT_FOUND
    return { json: bayJson(bay === 31 ? sampleCells() : [], bay, code) }
  })
}

function recordYardRequests(page: Page): Request[] {
  const requests: Request[] = []
  page.on('request', (request) => {
    if (new URL(request.url()).pathname.startsWith(BLOCKS_PATH)) requests.push(request)
  })
  return requests
}

const isPoll = (request: Request) => request.headers()['x-mis-poll'] === '1'

/** GET /api/yard/overview giả (D1 cho test breadcrumb/Back): 24 block trống, F5 có 99. */
async function mockOverview(page: Page) {
  await page.route(
    (url) => url.pathname === OVERVIEW_PATH,
    async (route) => {
      const kinds = new URL(route.request().url()).searchParams.getAll('kind')
      const blocks = ['F', 'H'].flatMap((side) =>
        Array.from({ length: 12 }, (_, index) => {
          const code = `${side}${index + 1}`
          const used = code === 'F5' ? 99 : 0
          return {
            code,
            side,
            direction: 'EXPORT',
            special_zone: 'NONE',
            capacity: 1800,
            occupied: used,
            fill_percent: floorPercent(used, 1800),
            max_bay: used ? 32 : null,
            max_bay_occupied: used ? 24 : 0,
            max_bay_percent: used ? 100 : 0,
            matching: kinds.length ? 0 : null,
          }
        }),
      )
      const zone = { capacity: 21600, occupied: 99, fill_percent: 0.4 }
      return route.fulfill({
        json: {
          blocks,
          zones: { F: zone, H: { capacity: 21600, occupied: 0, fill_percent: 0 } },
          filters: { vessel_visit_ids: [], pods: [], kinds },
          options: { vessel_visits: [], pods: [], kinds: ['GP', 'RF', 'DG'] },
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

const decimal = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 1 })
const percent = (value: number) => `${decimal.format(value)}%`

async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await login(page, SESSIONS[role].username)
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
  return { context, page: await context.newPage() }
}

async function login(page: Page, username: string) {
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const breadcrumb = (page: Page) => page.getByRole('navigation', { name: yb.breadcrumb.label })
const stripList = (page: Page, code = 'F5', bays = BAYS) => page.getByRole('list', { name: fill(yb.strip.label, { code, bays }) })
/** Link bay theo số (tên đọc bắt đầu bằng "Bay 31,"). */
const bayLink = (page: Page, bay: number) => stripList(page).getByRole('link', { name: new RegExp(`^Bay ${bay},`) })
const grid = (page: Page) => page.getByRole('grid')
/** Ô của mặt cắt theo vị trí (row-tier). */
const cell = (page: Page, row: number, tier: number) => grid(page).locator(`[data-cell="${row}-${tier}"]`)
const panel = (page: Page) => page.getByRole('region', { name: yb.panel.heading })

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

async function box(locator: Locator) {
  const result = await locator.boundingBox()
  expect(result, 'phần tử phải hiện trên màn').not.toBeNull()
  return result!
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// I/O Matrix: cấp 2
// ---------------------------------------------------------------------------------------

test('mở cấp 2 /bai/F5: breadcrumb "Bãi › F5", 75 bay theo thứ tự, bay 31 đọc "Bay 31, lấp đầy 91,6%, 2 ô giữ chỗ", tóm tắt block, một điểm dừng Tab', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockSample(page)
  await page.goto('/bai/F5')

  await expect(heading(page)).toHaveText(fill(yb.heading, { code: 'F5' }))
  const crumbs = breadcrumb(page)
  await expect(crumbs.getByRole('link')).toHaveText([yb.breadcrumb.yard])
  await expect(crumbs.locator('[aria-current="page"]')).toHaveText('F5')
  // Trang con của D1: mục menu "Tổng quan bãi" vẫn đang chọn.
  await expect(
    page.getByRole('navigation', { name: common.shell.mainNav }).getByRole('link', { name: common.shell.screens.bai }),
  ).toHaveAttribute('aria-current', 'page')

  const links = stripList(page).getByRole('link')
  await expect(links).toHaveCount(BAYS)
  expect(await links.evaluateAll((items) => items.map((item) => Number(item.getAttribute('data-bay'))))).toEqual(
    Array.from({ length: BAYS }, (_, index) => index + 1),
  )
  await expect(bayLink(page, 31)).toHaveAccessibleName('Bay 31, lấp đầy 91,6%, 2 ô giữ chỗ')
  await expect(bayLink(page, 32)).toHaveAccessibleName('Bay 32, lấp đầy 100%')
  await expect(bayLink(page, 1)).toHaveAccessibleName('Bay 1, lấp đầy 0%')
  // Cùng thang 6 bậc với D1: 91,6% là bậc 4, 100% bậc 5 (gạch chéo), 0% bậc 0.
  await expect(bayLink(page, 31)).toHaveAttribute('data-step', '4')
  await expect(bayLink(page, 32)).toHaveAttribute('data-step', '5')
  await expect(bayLink(page, 1)).toHaveAttribute('data-step', '0')
  await expect(bayLink(page, 31)).toHaveCSS('background-color', 'rgb(59, 93, 121)')
  // Ô giữ chỗ: chấm nhỏ, nền không đổi theo nó.
  await expect(bayLink(page, 31).locator('[data-slot="bay-reserved-mark"]')).toHaveCount(1)
  await expect(bayLink(page, 30).locator('[data-slot="bay-reserved-mark"]')).toHaveCount(0)

  // Tóm tắt block: ô đã dùng/tổng, %, khu (99 container trên 1.800 ô).
  const summary = page.getByRole('region', { name: yb.summary.label })
  await expect(summary).toContainText('99/1.800 ô')
  await expect(summary).toContainText('5,5%')
  await expect(summary).toContainText('Xuất')

  // Một điểm dừng Tab: chỉ bay 1 có tabindex 0.
  expect(await links.evaluateAll((items) => items.filter((item) => item.tabIndex === 0).length)).toBe(1)
  await expect(bayLink(page, 1)).toHaveAttribute('tabindex', '0')
  await context.close()
})

test('bàn phím dải bay: Tab vào dải, → ×2 thì focus bay 3, Enter mở /bai/F5/3; Home/End về đầu/cuối, Space cũng mở', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockSample(page)
  await page.goto('/bai/F5?loai-hang=RF')
  await expect(bayLink(page, 1)).toBeVisible()

  // Phần tử ngay trước dải theo thứ tự Tab là nút "Xem dạng bảng".
  await page.getByRole('button', { name: yb.viewTable, exact: true }).focus()
  await page.keyboard.press('Tab')
  await expect(bayLink(page, 1)).toBeFocused()
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('ArrowRight')
  await expect(bayLink(page, 3)).toBeFocused()
  await expect(bayLink(page, 3)).toHaveAttribute('tabindex', '0')
  await expect(bayLink(page, 1)).toHaveAttribute('tabindex', '-1')
  await page.keyboard.press('End')
  await expect(bayLink(page, BAYS)).toBeFocused()
  await page.keyboard.press('ArrowRight')
  await expect(bayLink(page, BAYS)).toBeFocused()
  await page.keyboard.press('Home')
  await expect(bayLink(page, 1)).toBeFocused()
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press('Enter')

  await expect(page).toHaveURL(/\/bai\/F5\/3\?/)
  expect(new URL(page.url()).searchParams.get('loai-hang')).toContain('RF')
  await expect(heading(page)).toHaveText(fill(yb.headingBay, { code: 'F5', bay: 3 }))
  await expect(heading(page)).toBeFocused()

  // Back về cấp 2: điểm dừng Tab vẫn ở bay vừa rời (bay 3), không về bay 1; Space mở bay kế.
  await page.goBack()
  await expect(bayLink(page, 3)).toHaveAttribute('tabindex', '0')
  await page.getByRole('button', { name: yb.viewTable, exact: true }).focus()
  await page.keyboard.press('Tab')
  await expect(bayLink(page, 3)).toBeFocused()
  await page.keyboard.press('ArrowRight')
  await page.keyboard.press(' ')
  await expect(page).toHaveURL(/\/bai\/F5\/4\?/)
  // Mục lịch sử mới của trang block (breadcrumb) bắt đầu lại ở bay 1.
  await breadcrumb(page).getByRole('link', { name: 'F5', exact: true }).click()
  await expect(bayLink(page, 1)).toHaveAttribute('tabindex', '0')
  await context.close()
})

test('Xem dạng bảng: 75 dòng cùng số liệu (bay, đã dùng/sức chứa, %, giữ chỗ), URL ghi `xem-bay=bang`, tải lại giữ, D1 giữ cách xem riêng', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockSample(page)
  await page.goto('/bai/F5?xem=bang')
  await page.getByRole('button', { name: yb.viewTable, exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('xem-bay')).toBe('bang')
  // Cách xem của D1 (`xem`) vẫn còn.
  expect(new URL(page.url()).searchParams.get('xem')).toBe('bang')

  const table = page.getByRole('region', { name: fill(yb.table.label, { code: 'F5', bays: BAYS }) })
  await expect(table.getByRole('row')).toHaveCount(BAYS + 1)
  await expect(table.getByRole('columnheader')).toHaveText([
    yb.table.columns.bay,
    yb.table.columns.slots,
    yb.table.columns.percent,
    yb.table.columns.reserved,
  ])
  const row31 = table.getByRole('row').filter({ has: page.getByRole('link', { name: 'Bay 31', exact: true }) })
  await expect(row31.getByRole('cell')).toHaveText(['Bay 31', '22/24 ô', '91,6%', '2'])
  await expect(stripList(page)).toHaveCount(0)

  await page.reload()
  await expect(table.getByRole('row')).toHaveCount(BAYS + 1)
  // Link bay mở mặt cắt; breadcrumb F5 về lại dạng bảng.
  await table.getByRole('link', { name: 'Bay 31', exact: true }).click()
  await expect(heading(page)).toHaveText(fill(yb.headingBay, { code: 'F5', bay: 31 }))
  await breadcrumb(page).getByRole('link', { name: 'F5', exact: true }).click()
  await expect(table).toBeVisible()

  await page.getByRole('button', { name: yb.viewStrip, exact: true }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('xem-bay')).toBeNull()
  await expect(stripList(page).getByRole('link')).toHaveCount(BAYS)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// I/O Matrix: cấp 3
// ---------------------------------------------------------------------------------------

test('mở cấp 3 /bai/F5/31: lưới 6 × 4, tier 1 dưới, row 1 trái; R1–R6 là columnheader đứng trước các ô; dòng hướng nhìn; breadcrumb "Bãi › F5 › Bay 31"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockSample(page)
  await page.goto('/bai/F5/31')

  await expect(heading(page)).toHaveText(fill(yb.headingBay, { code: 'F5', bay: 31 }))
  await expect(breadcrumb(page).getByRole('link')).toHaveText([yb.breadcrumb.yard, 'F5'])
  await expect(breadcrumb(page).locator('[aria-current="page"]')).toHaveText(fill(yb.breadcrumb.bay, { bay: 31 }))

  await expect(grid(page)).toHaveAccessibleName(fill(yb.section.label, { bay: 31, code: 'F5', view: yb.section.view }))
  await expect(page.getByText(yb.section.viewNote, { exact: true })).toBeVisible()
  await expect(grid(page).getByRole('gridcell')).toHaveCount(ROWS * TIER_LIMIT)
  const headers = grid(page).getByRole('columnheader')
  await expect(headers).toHaveText([yb.section.tierAxis, 'R1', 'R2', 'R3', 'R4', 'R5', 'R6'])
  await expect(grid(page).getByRole('rowheader')).toHaveText(['T4', 'T3', 'T2', 'T1'])
  // Hàng nhãn R1–R6 đứng trước mọi ô trong DOM.
  const headersFirst = await grid(page).evaluate((element) => {
    const last = [...element.querySelectorAll('[role="columnheader"]')].at(-1)!
    const first = element.querySelector('[role="gridcell"]')!
    // 4: Node.DOCUMENT_POSITION_FOLLOWING (ô đứng sau nhãn cuối).
    return Boolean(last.compareDocumentPosition(first) & 4)
  })
  expect(headersFirst).toBe(true)

  // Tier 1 ở dưới, row 1 bên trái; ô cao 58px.
  const r1t1 = await box(cell(page, 1, 1))
  const r1t4 = await box(cell(page, 1, 4))
  const r6t1 = await box(cell(page, 6, 1))
  expect(r1t1.y).toBeGreaterThan(r1t4.y)
  expect(r6t1.x).toBeGreaterThan(r1t1.x)
  await expect(cell(page, 1, 1)).toHaveCSS('height', '58px')

  // Chưa chọn ô: panel chỉ đường.
  await expect(panel(page)).toContainText(yb.panel.none)
  await context.close()
})

test('ô container R2T1 (TCXU0759543, chưa thông quan): ô hiện "075954", tên đọc "F5-31-2-1, TCXU 075954 3, Bị giữ", huy hiệu bị giữ; ô cảnh báo thêm "Cảnh báo: Sai seal"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockSample(page)
  await page.goto('/bai/F5/31')

  const held = cell(page, 2, 1)
  await expect(held).toHaveText('075954')
  await expect(held).toHaveAccessibleName('F5-31-2-1, TCXU 075954 3, Bị giữ')
  await expect(held.locator('[data-slot="cell-badge-blocked"]')).toHaveCount(1)
  await expect(held.locator('[data-slot="cell-badge-warning"]')).toHaveCount(0)
  // Nền ô có container: slot-occupied #2f2f2f, chữ trắng.
  await expect(held).toHaveCSS('background-color', 'rgb(47, 47, 47)')

  const alerted = cell(page, 3, 1)
  await expect(alerted).toHaveAccessibleName('F5-31-3-1, VNLU 213760 7, Bị giữ, Cảnh báo: Sai seal')
  await expect(alerted.locator('[data-slot="cell-badge-warning"]')).toHaveCount(1)
  await expect(alerted.locator('[data-slot="cell-badge-blocked"]')).toHaveCount(1)

  // Ô không bị giữ: không huy hiệu.
  await expect(cell(page, 1, 1).locator('svg')).toHaveCount(0)
  await expect(cell(page, 5, 4)).toHaveAccessibleName('F5-31-5-4, Giữ chỗ')
  await context.close()
})

test('bàn phím lưới: Tab vào lưới (R1T1), ↑, Enter chọn ô tier 2 cùng row; URL `?o=1-2`; panel mở; ô đọc "đang chọn"; mũi tên không ra ngoài lưới', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockSample(page)
  await page.goto('/bai/F5?chuyen=7')
  await bayLink(page, 31).click()
  await expect(cell(page, 1, 1)).toBeVisible()

  // Phần tử ngay trước lưới theo thứ tự Tab là nút "Làm mới" của dòng độ mới.
  await page.getByRole('button', { name: common.freshness.refresh, exact: true }).focus()
  await page.keyboard.press('Tab')
  await expect(cell(page, 1, 1)).toBeFocused()
  await page.keyboard.press('ArrowUp')
  await expect(cell(page, 1, 2)).toBeFocused()
  await page.keyboard.press('Enter')

  await expect.poll(() => new URL(page.url()).searchParams.get('o')).toBe('1-2')
  expect(new URL(page.url()).searchParams.get('chuyen')).toContain('7')
  await expect(cell(page, 1, 2)).toHaveAttribute('aria-selected', 'true')
  await expect(cell(page, 1, 2)).toHaveAccessibleName(/^F5-31-1-2, .+, đang chọn$/)
  await expect(cell(page, 1, 2).locator('[data-slot="cell-selected"]')).toHaveCount(1)
  await expect(cell(page, 1, 2)).toBeFocused()
  await expect(panel(page).locator('[data-slot="panel-slot"]')).toHaveText('F5-31-1-2')
  // Một điểm dừng Tab trong lưới.
  expect(await grid(page).getByRole('gridcell').evaluateAll((items) => items.filter((item) => item.tabIndex === 0).length)).toBe(1)

  // Biên lưới: ← ở row 1 và ↓ ở tier 1 đứng yên; End về row cuối, Ctrl+Home về R1T4.
  await page.keyboard.press('ArrowLeft')
  await expect(cell(page, 1, 2)).toBeFocused()
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowDown')
  await expect(cell(page, 1, 1)).toBeFocused()
  await page.keyboard.press('End')
  await expect(cell(page, 6, 1)).toBeFocused()
  await page.keyboard.press('Control+Home')
  await expect(cell(page, 1, 4)).toBeFocused()
  // Space cũng chọn; chọn ô không thêm mục lịch sử (Back về cấp trước, không về ô trước).
  await page.keyboard.press(' ')
  await expect.poll(() => new URL(page.url()).searchParams.get('o')).toBe('1-4')
  await page.goBack()
  await expect(heading(page)).toHaveText(fill(yb.heading, { code: 'F5' }))
  await context.close()
})

test('panel ô container: số, loại, chuyến, POD, VGM, hải quan, điều kiện kèm lý do, cảnh báo mở, nguồn "Dữ liệu mẫu", link "Xem container"; không có nút ghi', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockSample(page)
  await page.goto('/bai/F5/31?o=2-1')

  const details = panel(page)
  await expect(details.locator('[data-slot="panel-slot"]')).toHaveText('F5-31-2-1')
  const number = details.locator('[data-slot="panel-number"]')
  await expect(number).toContainText('TCXU 075954 3')
  // Phần nhìn thấy tách nhóm bằng khoảng cách CSS, chữ liền.
  await expect(number.locator('[aria-hidden="true"]')).toHaveText('TCXU0759543')
  const field = (key: string) => details.locator(`[data-field="${key}"]`)
  await expect(field('kind')).toHaveText('GP (hàng khô)')
  await expect(field('direction')).toHaveText('Xuất')
  await expect(field('vessel')).toHaveText('MIS ANNA / 245N')
  await expect(field('pod')).toHaveText('SGSIN')
  await expect(field('vgm')).toHaveText('24.600 kg')
  await expect(field('customs')).toHaveText('Chưa thông quan')
  // Giờ theo giờ Việt Nam (03:15 UTC = 10:15).
  await expect(field('source')).toHaveText(`${yb.panel.causes.SEED} · 10:15:00 25/11/2026`)
  await expect(field('imdg')).toHaveCount(0)
  await expect(field('temperature')).toHaveCount(0)
  const condition = details.locator('[data-slot="panel-condition"]')
  await expect(condition.locator('[data-slot="chip"]')).toHaveText(yb.panel.condition.load.no)
  await expect(condition.locator('[data-slot="chip"]')).toHaveAttribute('data-variant', 'blocked')
  await expect(details.locator('[data-slot="panel-held-reasons"] li')).toHaveText(['Container chưa thông quan.'])
  await expect(details.getByRole('link', { name: yb.panel.viewContainer })).toHaveAttribute('href', '/container/TCXU0759543')
  // Điều độ/Quản trị có nút "Dời container" (story 4.3 phần B): container không bị đè, chưa có lệnh; cạnh đó
  // là "Sửa tồn bãi" (story 4.9 phần B).
  await expect(details.getByRole('button')).toHaveText([yb.transfer.open, yb.correction.open])
  await expect(details.getByRole('button', { name: yb.transfer.open })).not.toHaveAttribute('aria-disabled')

  // Ô có cảnh báo: chip-warning kèm detail.
  await cell(page, 3, 1).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('o')).toBe('3-1')
  const alerts = details.locator('[data-slot="panel-alerts"]')
  await expect(alerts.locator('[data-slot="chip"]')).toHaveText(yb.alertKinds.SEAL_MISMATCH)
  await expect(alerts.locator('[data-slot="chip"]')).toHaveAttribute('data-variant', 'warning')
  await expect(alerts).toContainText('Seal thực tế VN 88413 khác seal khai báo VN 88412.')

  // Ô không bị giữ: chip-success.
  await cell(page, 1, 1).click()
  await expect(condition.locator('[data-slot="chip"]')).toHaveText(yb.panel.condition.load.ok)
  await expect(condition.locator('[data-slot="chip"]')).toHaveAttribute('data-variant', 'success')

  await context.close()
})

test('ô trống và ô giữ chỗ: panel "Ô trống" / "Ô giữ chỗ cho lệnh L-000007"; ô giữ chỗ gạch chéo, viền đứt; `?o` sai dạng hay ngoài lưới bị bỏ qua', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page, (code, bay) => (bay === undefined ? { json: blockJson(code) } : { json: bayJson(sampleCells({ empty: ['4-4'] })) }))
  await page.goto('/bai/F5/31?o=4-4')

  await expect(cell(page, 4, 4)).toHaveText('Trống')
  await expect(cell(page, 4, 4)).toHaveAccessibleName('F5-31-4-4, Trống, đang chọn')
  await expect(panel(page).locator('[data-slot="panel-state"]')).toHaveText(yb.panel.empty)

  await cell(page, 6, 4).click()
  await expect(panel(page).locator('[data-slot="panel-state"]')).toHaveText(fill(yb.panel.reserved, { code: 'L-000007' }))
  const reservedCell = cell(page, 6, 4)
  await expect(reservedCell).toHaveText('Giữ chỗ')
  await expect(reservedCell).toHaveCSS('border-top-style', 'dashed')
  await expect(reservedCell).toHaveCSS('background-image', /repeating-linear-gradient/)

  for (const value of ['abc', '7-1', '1-5', '0-1', '2']) {
    await page.goto(`/bai/F5/31?o=${value}`)
    await expect(cell(page, 1, 1), `o=${value}`).toBeVisible()
    await expect(panel(page), `o=${value}`).toContainText(yb.panel.none)
    await expect(grid(page).locator('[aria-selected="true"]'), `o=${value}`).toHaveCount(0)
  }
  await context.close()
})

test('panel theo loại hàng và dữ liệu thiếu: nhập bị giữ, rỗng đủ điều kiện giao, RF có nhiệt độ, DG có/không lớp IMDG, giữ chỗ không lệnh và có container, ô có container mà thiếu thông tin, số không đủ 11 ký tự, mã lạ', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const imported = container('MINU8010875', {
    direction: 'IMPORT',
    deliver_eligible: false,
    held: true,
    // Hai lý do cùng mã (mỗi cảnh báo mở một lý do): đều hiện.
    held_reasons: [
      { code: 'OPEN_ALERT', message: 'Container còn cảnh báo mở: Sai seal.' },
      { code: 'OPEN_ALERT', message: 'Container còn cảnh báo mở: VGM vượt mức.' },
    ],
    open_alerts: [{ id: 502, kind: 'NEW_KIND', detail: 'Cảnh báo loại mới.' }],
  })
  const cells: CellJson[] = [
    { ...occupied(1, 1, imported), position: { cause: 'FUTURE_CAUSE', occurred_at: SEEDED_AT, suggestion_source: null } },
    occupied(2, 1, container('HPXU1476979', { direction: 'EMPTY', deliver_eligible: true })),
    occupied(3, 1, container('TCXU1454277', { kind: 'RF', set_temperature_c: -18.5 })),
    occupied(4, 1, container('MINU5612101', { kind: 'DG', imdg_class: '3' })),
    occupied(5, 1, container('BRVU7460728', { kind: 'DG', imdg_class: null })),
    { ...occupied(6, 1, container('VNLU1545610')), container: null },
    // Số không đủ 11 ký tự: hiện nguyên dạng máy chủ trả.
    occupied(1, 2, { ...container('TCXU6943326'), number: 'TCXU12345', number_display: 'TCXU 12345', serial: '12345' }),
    { ...reserved(2, 2, 0), holder_order_id: null, holder_order_code: null },
    { ...reserved(3, 2, 9), container: container('TCXU0540684') },
  ]
  await mockYard(page, (code, bay) => (bay === undefined ? { json: blockJson(code) } : { json: bayJson(cells) }))
  await page.goto('/bai/F5/31?o=1-1')

  const details = panel(page)
  const field = (key: string) => details.locator(`[data-field="${key}"]`)
  const chip = details.locator('[data-slot="panel-condition"] [data-slot="chip"]')
  const select = async (row: number, tier: number) => {
    await cell(page, row, tier).click()
    await expect.poll(() => new URL(page.url()).searchParams.get('o')).toBe(`${row}-${tier}`)
  }

  // Hàng nhập bị giữ: xét "giao".
  await expect(chip).toHaveText(yb.panel.condition.deliver.no)
  await expect(chip).toHaveAttribute('data-variant', 'blocked')
  await expect(details.locator('[data-slot="panel-held-reasons"] li')).toHaveCount(2)
  // Mã lạ từ máy chủ hiện nguyên mã, không hiện khóa dịch.
  await expect(field('source')).toHaveText('FUTURE_CAUSE · 10:15:00 25/11/2026')
  await expect(details.locator('[data-slot="panel-alerts"] [data-slot="chip"]')).toHaveText('NEW_KIND')
  await expect(cell(page, 1, 1)).toHaveAccessibleName(/Cảnh báo: NEW_KIND/)

  await select(2, 1)
  await expect(chip).toHaveText(yb.panel.condition.deliver.ok)
  await expect(chip).toHaveAttribute('data-variant', 'success')

  await select(3, 1)
  await expect(field('temperature')).toHaveText('-18,5 °C')

  await select(4, 1)
  await expect(field('imdg')).toHaveText('3')
  await select(5, 1)
  await expect(field('imdg')).toHaveText('—')

  await select(6, 1)
  await expect(cell(page, 6, 1)).toHaveAccessibleName('F5-31-6-1, Có container, đang chọn')
  await expect(details.locator('[data-slot="panel-state"]')).toHaveText(yb.panel.occupiedUnknown)

  await select(1, 2)
  await expect(details.locator('[data-slot="panel-number"]')).toHaveText('TCXU 12345')

  await select(2, 2)
  await expect(details.locator('[data-slot="panel-state"]')).toHaveText(yb.panel.reservedNoOrder)
  await expect(details.locator('[data-slot="panel-number"]')).toHaveCount(0)

  await select(3, 2)
  await expect(details.locator('[data-slot="panel-state"]')).toHaveText(fill(yb.panel.reserved, { code: 'L-000009' }))
  await expect(details.locator('[data-slot="panel-number"]')).toContainText('TCXU 054068 4')
  await expect(cell(page, 3, 2)).toHaveAccessibleName('F5-31-3-2, Giữ chỗ, TCXU 054068 4, đang chọn')
  await context.close()
})

test('panel khi mặt cắt đang tải mà URL có ô: skeleton, không hiện câu chỉ đường', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let release: () => void = () => {}
  const gate = new Promise<void>((resolve) => {
    release = resolve
  })
  await mockYard(page, async (code, bay) => {
    if (bay === undefined) return { json: blockJson(code) }
    await gate
    return { json: bayJson(sampleCells()) }
  })
  await page.goto('/bai/F5/31?o=2-1')
  await expect(panel(page).locator('[data-slot="panel-skeleton"]')).toBeVisible()
  await expect(panel(page)).not.toContainText(yb.panel.none)
  release()
  await expect(panel(page).locator('[data-slot="panel-number"]')).toContainText('TCXU 075954 3')
  await context.close()
})

test('dữ liệu lỗi: OCCUPIED ở T3 mà T2 trống, hai claim cùng ô, claim ngoài lưới thì không vẽ, ghi lỗi console và hiện banner-warning', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const errors: string[] = []
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  const first = container('TCXU4923887')
  const cells = [
    occupied(1, 1, container('MINU8010875')),
    // R1T2 trống, R1T3 và R1T4 lơ lửng.
    occupied(1, 3, container('HPXU1476979')),
    occupied(1, 4, container('TCXU1454277')),
    // Hai claim cùng ô R2T1: giữ claim đầu.
    occupied(2, 1, first),
    occupied(2, 1, container('MINU5612101')),
    // Ngoài lưới: row 7.
    occupied(7, 1, container('BRVU7460728')),
  ]
  await mockYard(page, (code, bay) => (bay === undefined ? { json: blockJson(code) } : { json: bayJson(cells) }))
  await page.goto('/bai/F5/31')

  const banner = page.locator('[data-slot="banner"][data-variant="warning"]')
  await expect(banner).toHaveText(yb.section.mismatch)
  await expect(grid(page).getByRole('gridcell')).toHaveCount(ROWS * TIER_LIMIT)
  await expect(cell(page, 1, 1)).toHaveText('801087')
  await expect(cell(page, 1, 3)).toHaveAccessibleName('F5-31-1-3, Trống')
  await expect(cell(page, 1, 4)).toHaveAccessibleName('F5-31-1-4, Trống')
  await expect(cell(page, 2, 1)).toHaveAccessibleName('F5-31-2-1, TCXU 492388 7')
  expect(await grid(page).locator('[data-state="occupied"]').count()).toBe(2)
  await expect.poll(() => errors.filter((text) => text.includes('F5-31')).length).toBeGreaterThanOrEqual(4)
  await context.close()
})

test('poll: bay đổi giữa hai lần poll thì lưới cập nhật trong ≤ 5 giây; ô đang chọn giữ nguyên, vừa trống thì panel ghi "Ô trống"; request poll có X-MIS-Poll', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordYardRequests(page)
  let calls = 0
  await mockYard(page, (code, bay) => {
    if (bay === undefined) return { json: blockJson(code) }
    calls += 1
    return { json: bayJson(sampleCells({ empty: calls === 1 ? [] : ['1-4'] })) }
  })
  await page.goto('/bai/F5/31?o=1-4')
  await expect(panel(page).locator('[data-slot="panel-number"]')).toBeVisible()
  expect(isPoll(requests[0])).toBe(false)

  await expect(cell(page, 1, 4)).toHaveAccessibleName('F5-31-1-4, Trống, đang chọn', { timeout: 5000 })
  await expect(panel(page).locator('[data-slot="panel-state"]')).toHaveText(yb.panel.empty)
  expect(new URL(page.url()).searchParams.get('o')).toBe('1-4')
  expect(requests.some(isPoll)).toBe(true)
  await context.close()
})

test('breadcrumb và Back: D1 (lọc RF, đã cuộn) → F5 → bay 31; bấm "F5" về cấp 2, Back về cấp 3, Back về cấp 2; "Bãi" về D1 giữ lọc; Back về D1 giữ vị trí cuộn', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { width: 1440, height: 560 })
  await mockOverview(page)
  await mockSample(page)
  await page.goto('/bai?loai-hang=RF')

  // Cuộn D1 (focus F12 cuộn tới nó), rồi mở block bằng Enter.
  const f12 = page.getByRole('button', { name: /^Block F12,/ })
  await f12.focus()
  const scrolled = await page.evaluate<number>('scrollY')
  expect(scrolled).toBeGreaterThan(0)
  await page.getByRole('button', { name: /^Block F5,/ }).focus()
  // Cuộn tới một vị trí cố định (F5 vẫn giữ focus), chờ sự kiện scroll tới router rồi mới mở.
  await page.evaluate('window.scrollTo(0, 120)')
  await page.evaluate('new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
  const d1Scroll = await page.evaluate<number>('scrollY')
  expect(d1Scroll).toBeGreaterThan(0)
  await page.keyboard.press('Enter')
  await expect(heading(page)).toHaveText(fill(yb.heading, { code: 'F5' }))
  await expect.poll(() => page.evaluate<number>('scrollY')).toBe(0)

  await bayLink(page, 31).click()
  await expect(heading(page)).toHaveText(fill(yb.headingBay, { code: 'F5', bay: 31 }))
  await cell(page, 2, 1).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('o')).toBe('2-1')

  await breadcrumb(page).getByRole('link', { name: 'F5', exact: true }).click()
  await expect(heading(page)).toHaveText(fill(yb.heading, { code: 'F5' }))
  expect(new URL(page.url()).searchParams.get('o')).toBeNull()
  expect(new URL(page.url()).searchParams.get('loai-hang')).toContain('RF')

  await page.goBack()
  await expect(heading(page)).toHaveText(fill(yb.headingBay, { code: 'F5', bay: 31 }))
  expect(new URL(page.url()).searchParams.get('o')).toBe('2-1')
  await expect(cell(page, 2, 1)).toHaveAttribute('aria-selected', 'true')
  await page.goBack()
  await expect(heading(page)).toHaveText(fill(yb.heading, { code: 'F5' }))
  await page.goForward()
  await expect(heading(page)).toHaveText(fill(yb.headingBay, { code: 'F5', bay: 31 }))

  await breadcrumb(page).getByRole('link', { name: yb.breadcrumb.yard, exact: true }).click()
  await expect(heading(page)).toHaveText(common.shell.screens.bai)
  const url = new URL(page.url())
  expect(url.pathname).toBe('/bai')
  expect(url.searchParams.get('loai-hang')).toContain('RF')
  expect(url.searchParams.get('o')).toBeNull()

  // Back nhiều bước về đúng mục D1 ban đầu: vị trí cuộn được khôi phục.
  await page.goBack() // cấp 3
  await page.goBack() // cấp 2
  await page.goBack() // D1
  await expect(page).toHaveURL(/\/bai\?/)
  await expect(page.getByRole('button', { name: /^Block F5,/ })).toBeVisible()
  await expect.poll(() => page.evaluate<number>('scrollY')).toBe(d1Scroll)
  await context.close()
})

test('bay lạ: /bai/F5/0, /bai/F5/abc là X1 "không tìm thấy" không gọi API; /bai/F5/99 (API 404) và block không có (404) cũng X1; lần đầu lỗi 5xx thì "Thử lại"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordYardRequests(page)
  let failures = 1
  await mockYard(page, (code, bay) => {
    if (code === 'H12') return NOT_FOUND
    if (bay === 99) return NOT_FOUND
    if (bay === 30 && failures > 0) {
      failures -= 1
      return { status: 500, json: { code: 'INTERNAL_ERROR', message: 'Lỗi máy chủ.', fields: {} } }
    }
    return bay === undefined ? { json: blockJson(code) } : { json: bayJson([], bay, code) }
  })

  for (const path of ['/bai/F5/0', '/bai/F5/abc', '/bai/F5/031', '/bai/X99/31']) {
    await page.goto(path)
    await expect(heading(page), path).toHaveText(common.x1.notFound.heading)
  }
  expect(requests).toHaveLength(0)

  for (const path of ['/bai/F5/99', '/bai/H12', '/bai/H12/3']) {
    await page.goto(path)
    await expect(heading(page), path).toHaveText(common.x1.notFound.heading)
  }

  await page.goto('/bai/F5/30')
  await expect(page.getByRole('alert')).toContainText(yb.section.error)
  await page.getByRole('button', { name: common.yardOverview.retry, exact: true }).click()
  await expect(grid(page).getByRole('gridcell')).toHaveCount(ROWS * TIER_LIMIT)
  await context.close()
})

test('quyền: GATE mở /bai/F5/31 và /bai/F5 thì X1 "không có quyền", không gọi API; Quản lý xem được, không có nút ghi (kể cả "Dời container", "Sửa tồn bãi")', async ({
  browser,
}) => {
  const gate = await openAs(browser, 'GATE')
  const requests = recordYardRequests(gate.page)
  for (const path of ['/bai/F5/31', '/bai/F5/31?o=2-1', '/bai/F5']) {
    await gate.page.goto(path)
    await expect(heading(gate.page), path).toHaveText(common.x1.forbidden.heading)
  }
  expect(requests).toHaveLength(0)
  await gate.context.close()

  const manager = await openAs(browser, 'MANAGER')
  await mockSample(manager.page)
  await manager.page.goto('/bai/F5/31?o=2-1')
  await expect(panel(manager.page).locator('[data-slot="panel-number"]')).toBeVisible()
  await expect(panel(manager.page).getByRole('button')).toHaveCount(0)
  await manager.context.close()
})

test('màn hẹp: dải bay và lưới cuộn trong khung riêng ở 390px; trang không cuộn ngang ở 390, 1024, 1280, 1440px; panel bên phải từ 1280px, dưới lưới khi hẹp hơn', async ({
  browser,
}) => {
  // 4 độ rộng × 3 trang, mỗi lượt một lần tải trang đầy đủ của Vite dev.
  test.setTimeout(90_000)
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockSample(page)
  for (const width of [390, 1024, 1280, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    for (const path of ['/bai/F5', '/bai/F5?xem-bay=bang', '/bai/F5/31?o=2-1']) {
      await page.goto(path)
      await expect(heading(page)).toBeVisible()
      await expect(page.locator('[data-slot="freshness"]')).toBeVisible()
      expect(await horizontalOverflow(page), `cuộn ngang ở ${path}, ${width}px`).toBe(0)
    }
    const section = await box(grid(page))
    const details = await box(panel(page))
    if (width >= 1280) {
      expect(details.x, `panel bên phải ở ${width}px`).toBeGreaterThan(section.x + section.width - 1)
      expect(details.width).toBeCloseTo(380, 0)
    } else {
      expect(details.y, `panel dưới lưới ở ${width}px`).toBeGreaterThan(section.y + section.height - 1)
    }
  }

  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/bai/F5')
  await expect(bayLink(page, 1)).toBeVisible()
  const strip = page.locator('[data-slot="bay-strip"]')
  expect(await strip.evaluate((element) => element.scrollWidth > element.clientWidth), 'dải bay cuộn ngang ở 390px').toBe(true)
  // Focus bay cuối cuộn khung tới nó; trang vẫn không cuộn ngang.
  await bayLink(page, 1).focus()
  await page.keyboard.press('End')
  await expect(bayLink(page, BAYS)).toBeInViewport()
  expect(await horizontalOverflow(page)).toBe(0)
  // Mở bay cuối rồi Back: router khôi phục vị trí cuộn của khung dải bay, điểm dừng vẫn ở bay cuối.
  const stripScroll = await strip.evaluate((element) => element.scrollLeft)
  expect(stripScroll).toBeGreaterThan(0)
  await page.keyboard.press('Enter')
  await expect(heading(page)).toHaveText(fill(yb.headingBay, { code: 'F5', bay: BAYS }))
  await page.goBack()
  await expect(bayLink(page, BAYS)).toHaveAttribute('tabindex', '0')
  await expect.poll(() => strip.evaluate((element) => element.scrollLeft)).toBe(stripScroll)

  await page.goto('/bai/F5/31')
  const frame = page.locator('[data-slot="bay-section-frame"]')
  expect(await frame.evaluate((element) => element.scrollWidth > element.clientWidth), 'mặt cắt cuộn ngang ở 390px').toBe(true)
  // Giữ tỷ lệ: ô vẫn cao 58px, cột tối thiểu 64px.
  await expect(cell(page, 1, 1)).toHaveCSS('height', '58px')
  expect((await box(cell(page, 1, 1))).width).toBeGreaterThanOrEqual(63.5)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// I/O Matrix story 4.3 phần B: nút "Dời container" và bộ chọn ô (API giả)
// ---------------------------------------------------------------------------------------

const TRANSFER_BAY = 40
/** Số tier của bố cục giả trong bộ chọn: lớn hơn giới hạn tier (4), nên lưới cao 5 tầng, tầng trên
 *  cùng không đạt HC-3. */
const TRANSFER_TIERS = 5
const BLOCK_LIST_PATH = '/api/blocks'
const SLOTS_PATH = '/api/work-orders/transfer-slots'
const CHECK_PATH = '/api/work-orders/transfer-slots/check'
const TRANSFERS_PATH = '/api/work-orders/transfers'
const SLOT_FORMAT = 'Mã ô phải có dạng block-bay-row-tier, ví dụ F5-31-2-3.'
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

/** Bay 40 của F5: container được dời ở R1T1; R2T1 bị R2T2 đè; R3T1 đã có lệnh L-000012; R5T1 giữ chỗ
 *  cho lệnh L-000007. Tạo một lần để id ổn định qua các lần poll. */
const MOVER = container('TCXU4923887')
const BURIED_BOX = container('MINU8010875')
const ON_TOP = container('HPXU1476979')
const ORDERED = container('TCXU1454277')
const ABOVE_MOVER = container('MINU5612101')
const transferCode = (row: number, tier: number, block = 'F5', bay = TRANSFER_BAY) => `${block}-${bay}-${row}-${tier}`
const SOURCE_SLOT = transferCode(1, 1)

/** Mặt cắt D2 của bay 40. `reservedAt`: ô đích vừa được giữ chỗ cho lệnh L-000015 (container ở R1T1 có
 *  lệnh đó); `moverBuried`: vừa có container đặt lên container ở R1T1; `moverOrdered`: container ở R1T1 có
 *  lệnh L-000015 Đang lập, chưa giữ ô đích (story 5.6 phần B: lệnh dời container bị đè chờ chuỗi đảo);
 *  `moverGone`: container ở R1T1 vừa rời ô (sửa tồn bãi, story 4.9 phần B), R1T1 trống. */
function transferBay({
  reservedAt = null,
  moverBuried = false,
  moverOrdered = false,
  moverGone = false,
}: { reservedAt?: string | null; moverBuried?: boolean; moverOrdered?: boolean; moverGone?: boolean } = {}) {
  const cells: CellJson[] = [
    ...(moverGone
      ? []
      : [
          {
            ...occupied(1, 1, MOVER, TRANSFER_BAY),
            buried: moverBuried,
            active_order: reservedAt || moverOrdered ? { id: 15, code: orderCode(15) } : null,
          },
        ]),
    { ...occupied(2, 1, BURIED_BOX, TRANSFER_BAY), buried: true },
    occupied(2, 2, ON_TOP, TRANSFER_BAY),
    { ...occupied(3, 1, ORDERED, TRANSFER_BAY), active_order: { id: 12, code: orderCode(12) } },
    reserved(5, 1, 7, TRANSFER_BAY),
  ]
  if (moverBuried) cells.push(occupied(1, 2, ABOVE_MOVER, TRANSFER_BAY))
  if (reservedAt) {
    const [row, tier] = reservedAt.split('-').map(Number)
    cells.push(reserved(row, tier, 15, TRANSFER_BAY))
  }
  return bayJson(cells, TRANSFER_BAY)
}

/** D2 giả cho các test bộ chọn: bay 40 theo `state()`, bay khác trống. */
function transferYard(state: () => Parameters<typeof transferBay>[0] = () => ({})) {
  return (code: string, bay: number | undefined): Answer => {
    if (bay === undefined) return { json: blockJson(code) }
    return { json: code === 'F5' && bay === TRANSFER_BAY ? transferBay(state()) : bayJson([], bay, code) }
  }
}

function blockOut(code: string, direction = 'EXPORT', bays = BAYS) {
  return {
    code,
    direction,
    special_zone: 'NONE',
    rows: ROWS,
    bays,
    tiers: TRANSFER_TIERS,
    tier_limit: TIER_LIMIT,
    reefer_plugs: 0,
    layout_version: 1,
    is_code_locked: true,
  }
}

const BLOCK_LIST = { count: 3, items: [blockOut('F5'), blockOut('F6'), blockOut('H2', 'IMPORT', 20)] }

interface SlotIssueJson {
  code: string
  message: string
}

interface TransferSlotJson {
  slot: CellJson['slot']
  state: 'EMPTY' | 'OCCUPIED' | 'RESERVED' | 'SOURCE'
  eligible: boolean
  violations: SlotIssueJson[]
  rests_on: number | null
}

type SlotOverride = Pick<TransferSlotJson, 'state' | 'violations'>

/** Câu của nhân HC: "Vi phạm HC-2: …". */
function hc(code: string, text: string): SlotIssueJson {
  return { code, message: `Vi phạm ${code}: ${text}` }
}

/** Đánh giá một bay (cùng dạng TransferSlotsOut), sắp theo row rồi tier như máy chủ: tier 1 trống
 *  đạt; tier trên không có container đỡ thì HC-2; vượt giới hạn tier thì thêm HC-3. */
function transferSlotsJson(block: string, bay: number, overrides: Record<string, SlotOverride> = {}) {
  const slots: TransferSlotJson[] = []
  for (let row = 1; row <= ROWS; row += 1) {
    for (let tier = 1; tier <= TRANSFER_TIERS; tier += 1) {
      const code = transferCode(row, tier, block, bay)
      const violations: SlotIssueJson[] = []
      if (tier > 1) violations.push(hc('HC-2', `ô dưới ${transferCode(row, tier - 1, block, bay)} đang trống, ô ${code} sẽ lơ lửng.`))
      if (tier > TIER_LIMIT) violations.push(hc('HC-3', `tier ${tier} vượt giới hạn tier ${TIER_LIMIT} của block ${block}.`))
      const item: SlotOverride = overrides[`${row}-${tier}`] ?? { state: 'EMPTY', violations }
      slots.push({
        slot: { block_code: block, bay, row, tier, code },
        state: item.state,
        eligible: item.violations.length === 0,
        violations: item.violations,
        rests_on: null,
      })
    }
  }
  return {
    container: { id: MOVER.id, number: MOVER.number, number_display: MOVER.number_display, slot: { block_code: 'F5', bay: TRANSFER_BAY, row: 1, tier: 1, code: SOURCE_SLOT } },
    block_code: block,
    bay,
    rows: ROWS,
    tiers: TRANSFER_TIERS,
    tier_limit: TIER_LIMIT,
    slots,
  }
}

const taken = (code: string): SlotOverride => ({ state: 'RESERVED', violations: [hc('HC-1', `ô ${code} đang giữ chỗ cho lệnh khác.`)] })
const filled = (code: string): SlotOverride => ({ state: 'OCCUPIED', violations: [hc('HC-1', `ô ${code} đã có container.`)] })
const PAUSED_BELOW = 'Ô phía dưới đang giữ chỗ cho lệnh L-000007 đang tạm dừng.'

/** Bay 40 nhìn từ container ở R1T1: ô nguồn, ô trên ô nguồn (HC-2, container sắp rời), ô có container
 *  (HC-1), ô giữ chỗ (HC-1), ô trên ô giữ chỗ của lệnh đang tạm dừng (ORDER_BLOCKED). Ô đạt: R2T3, R3T2,
 *  R4T1, R6T1. `held`: các ô vừa bị lệnh khác giữ. */
function homeSlots(held: string[] = []) {
  const overrides: Record<string, SlotOverride> = {
    '1-1': { state: 'SOURCE', violations: [{ code: 'SOURCE', message: 'Container đang ở ô này.' }] },
    '1-2': { state: 'EMPTY', violations: [hc('HC-2', `container ở ô dưới ${SOURCE_SLOT} sắp rời đi, không đỡ được ô ${transferCode(1, 2)}.`)] },
    '2-1': filled(transferCode(2, 1)),
    '2-2': filled(transferCode(2, 2)),
    '2-3': { state: 'EMPTY', violations: [] },
    '3-1': filled(transferCode(3, 1)),
    '3-2': { state: 'EMPTY', violations: [] },
    '5-1': taken(transferCode(5, 1)),
    '5-2': { state: 'EMPTY', violations: [{ code: 'ORDER_BLOCKED', message: PAUSED_BELOW }] },
  }
  for (const key of held) {
    const [row, tier] = key.split('-').map(Number)
    overrides[key] = taken(transferCode(row, tier))
  }
  return transferSlotsJson('F5', TRANSFER_BAY, overrides)
}

function slotsFor(block: string, bay: number) {
  return block === 'F5' && bay === TRANSFER_BAY ? homeSlots() : transferSlotsJson(block, bay)
}

/** Lệnh vừa tạo (cùng dạng WorkOrderOut). `status` PLANNING: container bị đè, lệnh chờ chuỗi đảo (story
 *  5.6 phần B). */
function workOrderJson(target: string, id = 15, status: 'RELEASED' | 'PLANNING' = 'RELEASED') {
  const [block_code, bay, row, tier] = target.split('-')
  return {
    id,
    code: orderCode(id),
    kind: 'TRANSFER',
    status,
    container: { id: MOVER.id, number: MOVER.number, number_display: MOVER.number_display },
    target: { block_code, bay: Number(bay), row: Number(row), tier: Number(tier), code: target },
    target_source: 'MANUAL',
    rtg_code: 'RTG-07',
    version: 1,
  }
}

function conflict(code: string, message: string, extra: Record<string, unknown> = {}): Answer {
  return { status: 409, json: { code, message, fields: {}, ...extra } }
}

interface TransferMock {
  slots?: (block: string, bay: number) => Answer | Promise<Answer>
  create?: (request: Request, attempt: number) => Answer | 'abort'
}

/** GET /api/blocks, GET …/transfer-slots(/check), POST …/transfers giả. Mặc định: bay 40 theo
 *  `homeSlots`, bay khác trống; "Kiểm" trả ô của các bay đó (mã sai dạng: 422 ở `slot`); tạo lệnh trả
 *  201. Trả danh sách request để kiểm query, header, body. */
async function mockTransfer(page: Page, { slots, create }: TransferMock = {}) {
  const requests = { slots: [] as URL[], checks: [] as URL[], creates: [] as Request[] }
  await page.route(
    (url) => url.pathname === BLOCK_LIST_PATH,
    (route) => route.fulfill({ json: BLOCK_LIST }),
  )
  await page.route(
    (url) => url.pathname === SLOTS_PATH,
    async (route) => {
      const url = new URL(route.request().url())
      requests.slots.push(url)
      const block = url.searchParams.get('block') ?? ''
      const bay = Number(url.searchParams.get('bay'))
      const answer = slots ? await slots(block, bay) : { json: slotsFor(block, bay) }
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  await page.route(
    (url) => url.pathname === CHECK_PATH,
    (route) => {
      const url = new URL(route.request().url())
      requests.checks.push(url)
      const slot = (url.searchParams.get('slot') ?? '').trim().toUpperCase()
      const match = /^([A-Z]\d{1,2})-(\d+)-(\d+)-(\d+)$/.exec(slot)
      const item = match ? slotsFor(match[1], Number(match[2])).slots.find((entry) => entry.slot.code === slot) : undefined
      if (!item) return route.fulfill({ status: 422, json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { slot: [SLOT_FORMAT] } } })
      return route.fulfill({ json: item })
    },
  )
  await page.route(
    (url) => url.pathname === TRANSFERS_PATH,
    (route) => {
      requests.creates.push(route.request())
      const body = route.request().postDataJSON() as { target: string }
      const answer = create ? create(route.request(), requests.creates.length) : { status: 201, json: workOrderJson(body.target) }
      if (answer === 'abort') return route.abort('failed')
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  return requests
}

const sectionGrid = (page: Page) => page.locator('[data-slot="bay-section-frame"]').getByRole('grid')
const sectionCell = (page: Page, row: number, tier: number) => sectionGrid(page).locator(`[data-cell="${row}-${tier}"]`)
const transferButton = (page: Page) => panel(page).getByRole('button', { name: yb.transfer.open, exact: true })
const picker = (page: Page) => page.locator('[data-slot="transfer-picker"]')
const pickerGrid = (page: Page) => picker(page).getByRole('grid')
const pickCell = (page: Page, row: number, tier: number) => pickerGrid(page).locator(`[data-cell="${row}-${tier}"]`)
const pickerSelect = (page: Page, index: 0 | 1) => picker(page).getByRole('combobox').nth(index)
const typedInput = (page: Page) => picker(page).getByRole('textbox', { name: yb.transfer.typed })
const submitButton = (page: Page) => picker(page).getByRole('button', { name: yb.transfer.submit, exact: true })
const targetLine = (page: Page) => picker(page).locator('[data-slot="transfer-target"]')
const slotReason = (page: Page) => picker(page).locator('[data-slot="slot-reason"]')
const pickerError = (page: Page) => picker(page).locator('[data-slot="transfer-error"]')
const toasts = (page: Page) => page.locator('[data-slot="toast"]')

/** Mở D2 ở ô R1T1 của bay 40 và mở bộ chọn ô (lưới đã tải). */
async function openPicker(page: Page) {
  await page.goto(`/bai/F5/${TRANSFER_BAY}?o=1-1`)
  await transferButton(page).click()
  await expect(pickCell(page, 1, 1)).toBeVisible()
}

test('nút "Dời container": Điều độ thấy ở ô có container; bị đè vẫn bấm được và mở bộ chọn (story 5.6 phần B); đã có lệnh thì aria-disabled kèm câu (aria-describedby) và bấm không mở bộ chọn; ô trống, ô giữ chỗ (ghi mã lệnh) không có "Dời container", chỉ có "Sửa tồn bãi"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page, transferYard())
  await mockTransfer(page)
  await page.goto(`/bai/F5/${TRANSFER_BAY}?o=1-1`)

  await expect(transferButton(page)).toBeVisible()
  await expect(transferButton(page)).not.toHaveAttribute('aria-disabled')

  // Container bị đè (R2T1, dưới R2T2): nút bật, không có câu lý do, bấm mở bộ chọn.
  await sectionCell(page, 2, 1).click()
  await expect(panel(page).locator('[data-slot="panel-slot"]')).toHaveText(transferCode(2, 1))
  await expect(transferButton(page)).not.toHaveAttribute('aria-disabled')
  await expect(transferButton(page)).toHaveAccessibleDescription('')
  await expect(panel(page).locator('[data-slot="transfer-blocked"]')).toHaveCount(0)
  await transferButton(page).click()
  await expect(picker(page)).toBeVisible()
  await expect(pickCell(page, 1, 1)).toBeVisible()
  await picker(page).getByRole('button', { name: yb.transfer.cancel, exact: true }).click()
  await expect(picker(page)).toHaveCount(0)
  await expect(transferButton(page)).toBeFocused()

  await sectionCell(page, 3, 1).click()
  await expect(transferButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(transferButton(page)).toHaveAccessibleDescription(fill(yb.transfer.hasOrder, { code: 'L-000012' }))
  await transferButton(page).click({ force: true })
  await expect(picker(page)).toHaveCount(0)

  await sectionCell(page, 4, 1).click()
  await expect(panel(page).locator('[data-slot="panel-state"]')).toHaveText(yb.panel.empty)
  await expect(panel(page).getByRole('button')).toHaveText([yb.correction.open])
  await sectionCell(page, 5, 1).click()
  await expect(panel(page).locator('[data-slot="panel-state"]')).toHaveText(fill(yb.panel.reserved, { code: 'L-000007' }))
  await expect(panel(page).getByRole('button')).toHaveText([yb.correction.open])
  await context.close()
})

test('bộ chọn ô: mở ở block/bay đang xem (focus vào block), thay chi tiết container; lưới cao 5 tầng (tiers, không phải tier_limit); ô đạt "Trống" viền slate, ô không đạt aria-disabled có icon và mã ngắn; bàn phím một điểm dừng Tab, focus ô không đạt hiện lý do và Enter không chọn, Enter/Space ở ô đạt chọn; Esc đóng, focus về nút', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page, transferYard())
  const requests = await mockTransfer(page)
  await openPicker(page)

  await expect(picker(page).getByRole('heading', { name: yb.transfer.heading })).toBeVisible()
  await expect(pickerSelect(page, 0)).toBeFocused()
  await expect(pickerSelect(page, 0)).toHaveValue('F5')
  await expect(pickerSelect(page, 1)).toHaveValue(String(TRANSFER_BAY))
  expect(requests.slots[0].searchParams.get('container_id')).toBe(String(MOVER.id))
  // Số container vẫn hiện; chi tiết container và nút mở được thay bằng bộ chọn.
  await expect(panel(page).locator('[data-slot="panel-number"]')).toContainText(MOVER.number_display)
  await expect(panel(page).locator('[data-slot="panel-facts"]')).toHaveCount(0)
  await expect(transferButton(page)).toHaveCount(0)

  // Lưới: hàng nhãn + 5 tier, 6 row; tier 5 ở trên cùng.
  await expect(pickerGrid(page).getByRole('row')).toHaveCount(TRANSFER_TIERS + 1)
  await expect(pickerGrid(page).getByRole('gridcell')).toHaveCount(ROWS * TRANSFER_TIERS)
  await expect(pickerGrid(page).getByRole('rowheader').first()).toHaveText('T5')
  await expect(pickCell(page, 1, 5)).toHaveAccessibleName(`${transferCode(1, 5)}, không đạt HC-2`)

  // Ô đạt và ô không đạt.
  await expect(pickCell(page, 2, 3)).toHaveText('Trống')
  await expect(pickCell(page, 2, 3)).not.toHaveAttribute('aria-disabled')
  // Viền 1.5px: Chromium làm tròn độ dày viền theo điểm ảnh thiết bị (1px ở tỉ lệ 1).
  await expect(pickCell(page, 2, 3)).toHaveCSS('border-top-width', /^1(\.5)?px$/)
  await expect(pickCell(page, 2, 3)).toHaveAccessibleName(`${transferCode(2, 3)}, Trống`)
  for (const [row, tier, short] of [
    [1, 1, 'Nguồn'],
    [1, 2, 'HC-2'],
    [2, 1, 'HC-1'],
    [5, 1, 'HC-1'],
    [5, 2, 'Chặn'],
  ] as const) {
    await expect(pickCell(page, row, tier), `${row}-${tier}`).toHaveAttribute('aria-disabled', 'true')
    await expect(pickCell(page, row, tier), `${row}-${tier}`).toHaveText(short)
    await expect(pickCell(page, row, tier).locator('svg'), `${row}-${tier}`).toHaveCount(1)
  }
  // Tên đọc ngắn; lý do đầy đủ chỉ ở dòng lý do của panel (aria-describedby), không đọc hai lần.
  await expect(pickCell(page, 1, 2)).toHaveAccessibleName(`${transferCode(1, 2)}, không đạt HC-2`)
  await expect(pickCell(page, 1, 1)).toHaveAccessibleName(`${SOURCE_SLOT}, không đạt Nguồn`)
  await expect(pickCell(page, 5, 2)).toHaveAccessibleName(`${transferCode(5, 2)}, không đạt Chặn`)
  // Ô có container, ô giữ chỗ giữ dáng của mặt cắt.
  await expect(pickCell(page, 2, 1)).toHaveAttribute('data-state', 'OCCUPIED')
  await expect(pickCell(page, 2, 1)).toHaveAccessibleName(`${transferCode(2, 1)}, Có container, không đạt HC-1`)
  await expect(pickCell(page, 5, 1)).toHaveCSS('border-top-style', 'dashed')
  await expect(submitButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(submitButton(page)).toHaveAccessibleDescription(yb.transfer.needTarget)
  await expect(targetLine(page)).toHaveText(yb.transfer.noTarget)

  // Bàn phím: Tab từ select bay vào lưới (một điểm dừng, ô R1T1 là ô nguồn).
  await pickerSelect(page, 1).focus()
  await page.keyboard.press('Tab')
  await expect(pickCell(page, 1, 1)).toBeFocused()
  expect(await pickerGrid(page).getByRole('gridcell').evaluateAll((items) => items.filter((item) => item.tabIndex === 0).length)).toBe(1)
  await expect(slotReason(page)).toContainText('Container đang ở ô này.')
  await expect(pickCell(page, 1, 1)).toHaveAccessibleDescription(/Container đang ở ô này\./)
  await page.keyboard.press('Enter')
  await expect(pickCell(page, 1, 1)).toHaveAttribute('aria-selected', 'false')
  await expect(targetLine(page)).toHaveText(yb.transfer.noTarget)

  await page.keyboard.press('ArrowRight')
  await expect(pickCell(page, 2, 1)).toBeFocused()
  await expect(slotReason(page)).toContainText(`Vi phạm HC-1: ô ${transferCode(2, 1)} đã có container.`)
  await page.keyboard.press(' ')
  await expect(pickCell(page, 2, 1)).toHaveAttribute('aria-selected', 'false')
  await page.keyboard.press('ArrowUp')
  await page.keyboard.press('ArrowUp')
  await expect(pickCell(page, 2, 3)).toBeFocused()
  await expect(slotReason(page)).toHaveCount(0)
  await page.keyboard.press('Enter')
  await expect(pickCell(page, 2, 3)).toHaveAttribute('aria-selected', 'true')
  await expect(pickCell(page, 2, 3)).toHaveAccessibleName(`${transferCode(2, 3)}, Trống, đang chọn`)
  await expect(targetLine(page)).toHaveText(fill(yb.transfer.target, { slot: transferCode(2, 3) }))
  await expect(submitButton(page)).not.toHaveAttribute('aria-disabled')

  // Home/End về row đầu/cuối của tier; Ctrl+Home về R1T5, Ctrl+End về R6T1; không ra ngoài lưới.
  await page.keyboard.press('Home')
  await expect(pickCell(page, 1, 3)).toBeFocused()
  await page.keyboard.press('End')
  await expect(pickCell(page, 6, 3)).toBeFocused()
  await page.keyboard.press('Control+Home')
  await expect(pickCell(page, 1, 5)).toBeFocused()
  await expect(slotReason(page)).toContainText('Vi phạm HC-3: tier 5 vượt giới hạn tier 4 của block F5.')
  await page.keyboard.press('ArrowUp')
  await expect(pickCell(page, 1, 5)).toBeFocused()
  await page.keyboard.press('Control+End')
  await expect(pickCell(page, 6, 1)).toBeFocused()

  // Bấm ô không đạt: hiện lý do, ô đang chọn giữ nguyên.
  await pickCell(page, 5, 2).click({ force: true })
  await expect(slotReason(page)).toContainText(PAUSED_BELOW)
  await expect(pickCell(page, 2, 3)).toHaveAttribute('aria-selected', 'true')

  // Esc đóng bộ chọn, focus về nút, chi tiết container hiện lại; không gửi lệnh nào.
  await page.keyboard.press('Escape')
  await expect(picker(page)).toHaveCount(0)
  await expect(transferButton(page)).toBeFocused()
  await expect(panel(page).locator('[data-slot="panel-facts"]')).toBeVisible()
  expect(requests.creates).toHaveLength(0)
  await context.close()
})

test('bộ chọn ô: đổi bay, đổi block thì lưới chỉ vẽ dữ liệu của bay đang chọn (dữ liệu bay cũ không hiện trong lúc tải); ô đích đã chọn giữ qua lần đổi; "Hủy" đóng, focus về nút', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page, transferYard())
  let release: () => void = () => {}
  const gate = new Promise<void>((resolve) => {
    release = resolve
  })
  const requests = await mockTransfer(page, {
    slots: async (block, bay) => {
      if (bay === 41) await gate
      return { json: slotsFor(block, bay) }
    },
  })
  await openPicker(page)
  await pickCell(page, 2, 3).click()
  await expect(targetLine(page)).toHaveText(fill(yb.transfer.target, { slot: transferCode(2, 3) }))

  await pickerSelect(page, 1).selectOption('41')
  await expect(picker(page).locator('[data-slot="transfer-grid-skeleton"]')).toBeVisible()
  await expect(pickerGrid(page)).toHaveCount(0)
  release()
  await expect(pickerGrid(page)).toHaveAccessibleName(/bay 41 của block F5/)
  await expect(pickCell(page, 2, 1)).toHaveText('Trống')
  await expect(pickCell(page, 2, 1)).toHaveAccessibleName(`${transferCode(2, 1, 'F5', 41)}, Trống`)
  await expect(targetLine(page)).toHaveText(fill(yb.transfer.target, { slot: transferCode(2, 3) }))

  // Block H2 chỉ có 20 bay: bay 41 không có nên về bay 1.
  await pickerSelect(page, 0).selectOption('H2')
  await expect(pickerSelect(page, 1)).toHaveValue('1')
  await expect(pickerGrid(page)).toHaveAccessibleName(/bay 1 của block H2/)
  await pickCell(page, 3, 1).click()
  await expect(targetLine(page)).toHaveText(fill(yb.transfer.target, { slot: 'H2-1-3-1' }))
  expect([...new Set(requests.slots.map((url) => `${url.searchParams.get('block')}-${url.searchParams.get('bay')}`))]).toEqual([
    `F5-${TRANSFER_BAY}`,
    'F5-41',
    'H2-1',
  ])

  await picker(page).getByRole('button', { name: yb.transfer.cancel, exact: true }).click()
  await expect(picker(page)).toHaveCount(0)
  await expect(transferButton(page)).toBeFocused()
  await context.close()
})

test('gõ mã ô: "F6-12" thì câu 422 dưới ô nhập; ô không đạt thì lý do dưới ô nhập; "h2-5-1-1" đạt (Enter) thì lưới chuyển sang H2 bay 5 và ô đó được chọn', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page, transferYard())
  const requests = await mockTransfer(page)
  await openPicker(page)

  await expect(typedInput(page)).toHaveClass(/font-mono/)
  await typedInput(page).fill('F6-12')
  await picker(page).getByRole('button', { name: yb.transfer.check, exact: true }).click()
  await expect(typedInput(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(typedInput(page)).toHaveAccessibleDescription(SLOT_FORMAT)
  expect(requests.checks.at(-1)?.searchParams.get('container_id')).toBe(String(MOVER.id))

  await typedInput(page).fill(transferCode(1, 2))
  await typedInput(page).press('Enter')
  await expect(typedInput(page)).toHaveAccessibleDescription(
    `Vi phạm HC-2: container ở ô dưới ${SOURCE_SLOT} sắp rời đi, không đỡ được ô ${transferCode(1, 2)}.`,
  )
  await expect(targetLine(page)).toHaveText(yb.transfer.noTarget)

  await typedInput(page).fill('h2-5-1-1')
  await typedInput(page).press('Enter')
  await expect(pickerSelect(page, 0)).toHaveValue('H2')
  await expect(pickerSelect(page, 1)).toHaveValue('5')
  await expect(pickerGrid(page)).toHaveAccessibleName(/bay 5 của block H2/)
  await expect(pickCell(page, 1, 1)).toHaveAttribute('aria-selected', 'true')
  await expect(targetLine(page)).toHaveText(fill(yb.transfer.target, { slot: 'H2-5-1-1' }))
  await expect(typedInput(page)).not.toHaveAttribute('aria-invalid')
  await context.close()
})

test('tạo lệnh: toast role=status có mã lệnh, bộ chọn đóng, focus về nút "Dời container" (aria-disabled kèm mã lệnh), ô đích hiện "Giữ chỗ"; request có Idempotency-Key và body {container_id, target}', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let created = false
  await mockYard(page, transferYard(() => ({ reservedAt: created ? '4-1' : null })))
  const requests = await mockTransfer(page, {
    create: (request) => {
      created = true
      return { status: 201, json: workOrderJson((request.postDataJSON() as { target: string }).target) }
    },
  })
  await openPicker(page)
  await expect(sectionCell(page, 4, 1)).toHaveAccessibleName(`${transferCode(4, 1)}, Trống`)
  await pickCell(page, 4, 1).click()
  await submitButton(page).click()

  await expect(toasts(page)).toHaveText(fill(yb.transfer.created, { code: 'L-000015', number: MOVER.number_display, slot: transferCode(4, 1) }))
  await expect(page.locator('[data-slot="toast-region"]')).toHaveAttribute('role', 'status')
  await expect(picker(page)).toHaveCount(0)
  await expect(transferButton(page)).toBeFocused()
  await expect(transferButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(transferButton(page)).toHaveAccessibleDescription(fill(yb.transfer.hasOrder, { code: 'L-000015' }))
  await expect(sectionCell(page, 4, 1)).toHaveAccessibleName(`${transferCode(4, 1)}, Giữ chỗ`)

  expect(requests.creates).toHaveLength(1)
  expect(requests.creates[0].headers()['idempotency-key']).toMatch(UUID)
  expect(requests.creates[0].postDataJSON()).toEqual({ container_id: MOVER.id, target: transferCode(4, 1) })
  await context.close()
})

test('409 khi tạo lệnh: SLOT_TAKEN thì câu chuẩn, bỏ ô đang chọn, lưới tải lại; HC_VIOLATION thì mỗi vi phạm một dòng', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let held: string[] = []
  await mockYard(page, transferYard())
  const hcLines = [
    hc('HC-4', 'block F5 là khu hàng nhập, không nhận hàng xuất.'),
    hc('HC-8', 'VGM 34.000 kg vượt mức tối đa 32.000 kg.'),
  ]
  const requests = await mockTransfer(page, {
    slots: () => ({ json: homeSlots(held) }),
    create: (_, attempt) => {
      if (attempt === 1) {
        held = ['4-1']
        return conflict('SLOT_TAKEN', `Ô ${transferCode(4, 1)} vừa được gán cho lệnh khác. Chọn ô khác.`)
      }
      return conflict('HC_VIOLATION', 'Vi phạm ràng buộc cứng.', { hc_violations: hcLines })
    },
  })
  await openPicker(page)

  await pickCell(page, 4, 1).click()
  await submitButton(page).click()
  await expect(pickerError(page)).toHaveText(`Ô ${transferCode(4, 1)} vừa được gán cho lệnh khác. Chọn ô khác.`)
  await expect(pickerError(page)).toHaveAttribute('role', 'alert')
  await expect(targetLine(page)).toHaveText(yb.transfer.noTarget)
  await expect(submitButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(pickCell(page, 4, 1)).toHaveAttribute('data-state', 'RESERVED')
  await expect(pickCell(page, 4, 1)).toHaveAttribute('aria-disabled', 'true')
  expect(requests.slots).toHaveLength(2)

  await pickCell(page, 6, 1).click()
  await expect(pickerError(page)).toHaveCount(0)
  await submitButton(page).click()
  await expect(pickerError(page).locator('p')).toHaveText(hcLines.map((line) => line.message))
  await expect(targetLine(page)).toHaveText(yb.transfer.noTarget)
  expect(requests.creates).toHaveLength(2)
  await context.close()
})

test('container bị đè (story 5.6 phần B): tạo lệnh trả 201 với lệnh PLANNING thì toast "… MIS đang tạo lệnh đảo cho container phía trên.", bộ chọn đóng, focus về nút (aria-disabled kèm mã lệnh), D2 tải lại và ô đích chưa thành "Giữ chỗ"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let created = false
  await mockYard(page, transferYard(() => ({ moverBuried: true, moverOrdered: created })))
  const yardRequests = recordYardRequests(page)
  const requests = await mockTransfer(page, {
    create: () => {
      // Máy chủ vẫn tạo lệnh, ở trạng thái Đang lập chờ chuỗi đảo; ô đích chưa được giữ.
      created = true
      return { status: 201, json: workOrderJson(transferCode(3, 2), 15, 'PLANNING') }
    },
  })
  await openPicker(page)
  await expect(sectionCell(page, 3, 2)).toHaveAccessibleName(`${transferCode(3, 2)}, Trống`)

  await pickCell(page, 3, 2).click()
  const before = yardRequests.filter((request) => !isPoll(request) && request.url().endsWith(`/${TRANSFER_BAY}`)).length
  await submitButton(page).click()
  await expect(toasts(page)).toHaveText(
    fill(yb.transfer.createdBuried, { code: 'L-000015', number: MOVER.number_display, slot: transferCode(3, 2) }),
  )
  await expect(toasts(page)).toContainText('MIS đang tạo lệnh đảo cho container phía trên.')
  await expect(picker(page)).toHaveCount(0)
  await expect(panel(page).locator('[data-slot="transfer-notice"]')).toHaveCount(0)
  await expect(transferButton(page)).toBeFocused()
  await expect(transferButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(transferButton(page)).toHaveAccessibleDescription(fill(yb.transfer.hasOrder, { code: 'L-000015' }))
  // D2 tải lại ngay (không chờ vòng poll): request không mang X-MIS-Poll.
  await expect
    .poll(() => yardRequests.filter((request) => !isPoll(request) && request.url().endsWith(`/${TRANSFER_BAY}`)).length)
    .toBeGreaterThan(before)
  // Lệnh PLANNING không giữ ô đích: sau lần đọc lại, R3T2 vẫn trống, không "Giữ chỗ".
  await expect(sectionCell(page, 3, 2)).toHaveAccessibleName(`${transferCode(3, 2)}, Trống`)
  await expect(sectionCell(page, 3, 2)).not.toHaveAccessibleName(/Giữ chỗ/)
  expect(requests.creates).toHaveLength(1)
  await context.close()
})

test('mở bộ chọn mà máy chủ trả 409 CONTAINER_HAS_ORDER: câu đó trong bộ chọn, không vẽ lưới; "Hủy" đóng, câu hiện dưới nút và D2 tải lại; lỗi mạng khi tạo lệnh: "Thử lại" và bấm lại "Tạo lệnh dời" gửi cùng Idempotency-Key, cùng body; chọn ô khác thì key mới, ô đích mới', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let created = false
  let opened = 0
  await mockYard(page, transferYard(() => ({ reservedAt: created ? '6-1' : null })))
  const yardRequests = recordYardRequests(page)
  const hasOrder = `Container ${MOVER.number_display} đã có lệnh L-000013 đang hoạt động.`
  const requests = await mockTransfer(page, {
    slots: (block, bay) => {
      opened += 1
      return opened === 1 ? conflict('CONTAINER_HAS_ORDER', hasOrder) : { json: slotsFor(block, bay) }
    },
    create: (request, attempt) => {
      if (attempt <= 3) return 'abort'
      created = true
      return { status: 201, json: workOrderJson((request.postDataJSON() as { target: string }).target) }
    },
  })
  const freshBayLoads = () =>
    yardRequests.filter((request) => !isPoll(request) && request.url().endsWith(`/${TRANSFER_BAY}`)).length

  // Lần mở đầu: container vừa có lệnh ở nơi khác.
  await page.goto(`/bai/F5/${TRANSFER_BAY}?o=1-1`)
  await transferButton(page).click()
  await expect(picker(page).locator('[data-slot="transfer-gone"]')).toHaveText(hasOrder)
  await expect(picker(page).locator('[data-slot="transfer-gone"]')).toHaveAttribute('role', 'alert')
  await expect(pickerGrid(page)).toHaveCount(0)
  await expect(submitButton(page)).toHaveCount(0)
  const before = freshBayLoads()
  await picker(page).getByRole('button', { name: yb.transfer.cancel, exact: true }).click()
  await expect(picker(page)).toHaveCount(0)
  await expect(transferButton(page)).toBeFocused()
  await expect(panel(page).locator('[data-slot="transfer-notice"]')).toHaveText(hasOrder)
  // D2 tải lại ngay (không chờ vòng poll): request không mang X-MIS-Poll.
  await expect.poll(freshBayLoads).toBeGreaterThan(before)

  // Lần mở sau: lỗi mạng, "Thử lại" (lỗi mạng lần nữa), bấm lại "Tạo lệnh dời" (lỗi mạng lần nữa).
  await transferButton(page).click()
  await expect(panel(page).locator('[data-slot="transfer-notice"]')).toHaveCount(0)
  await expect(pickCell(page, 4, 1)).toBeVisible()
  await pickCell(page, 4, 1).click()
  await submitButton(page).click()
  await expect(pickerError(page)).toContainText(common.errors.network)
  await pickerError(page).getByRole('button', { name: yb.transfer.retry, exact: true }).click()
  await expect.poll(() => requests.creates.length).toBe(2)
  await expect(pickerError(page)).toContainText(common.errors.network)
  await submitButton(page).click()
  await expect.poll(() => requests.creates.length).toBe(3)
  await expect(pickerError(page)).toContainText(common.errors.network)
  const firstKey = requests.creates[0].headers()['idempotency-key']
  expect(firstKey).toMatch(UUID)
  for (const attempt of requests.creates.slice(1)) {
    expect(attempt.headers()['idempotency-key']).toBe(firstKey)
    expect(attempt.postDataJSON()).toEqual({ container_id: MOVER.id, target: transferCode(4, 1) })
  }

  // Chọn ô khác: lỗi cũ bỏ đi, lần gửi sau là yêu cầu mới (key mới, ô đích mới).
  await pickCell(page, 6, 1).click()
  await expect(pickerError(page)).toHaveCount(0)
  await submitButton(page).click()
  await expect(toasts(page)).toHaveText(fill(yb.transfer.created, { code: 'L-000015', number: MOVER.number_display, slot: transferCode(6, 1) }))
  expect(requests.creates).toHaveLength(4)
  expect(requests.creates[3].headers()['idempotency-key']).toMatch(UUID)
  expect(requests.creates[3].headers()['idempotency-key']).not.toBe(firstKey)
  expect(requests.creates[3].postDataJSON()).toEqual({ container_id: MOVER.id, target: transferCode(6, 1) })
  await context.close()
})

test('bộ chọn ô ở 1024px và 1440px: trang không cuộn ngang, lưới đủ 5 tầng nằm gọn trong panel (không cuộn trong khung)', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page, transferYard())
  await mockTransfer(page)
  for (const width of [1024, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    await openPicker(page)
    await expect(pickerGrid(page).getByRole('row')).toHaveCount(TRANSFER_TIERS + 1)
    expect(await horizontalOverflow(page), `cuộn ngang ở ${width}px`).toBe(0)
    const details = await box(panel(page))
    const cells = await box(pickerGrid(page))
    expect(cells.x, `lưới trong panel ở ${width}px`).toBeGreaterThanOrEqual(details.x)
    expect(cells.x + cells.width, `lưới trong panel ở ${width}px`).toBeLessThanOrEqual(details.x + details.width + 0.5)
    const frame = picker(page).locator('[data-slot="transfer-grid-frame"]')
    expect(await frame.evaluate((element) => element.scrollWidth <= element.clientWidth), `khung lưới không cuộn ở ${width}px`).toBe(true)
    await expect(pickCell(page, 1, 1)).toHaveCSS('height', '58px')
  }
  await context.close()
})

// ---------------------------------------------------------------------------------------
// I/O Matrix story 4.9 phần B: nút "Sửa tồn bãi" và khối sửa trong panel ô (API giả)
// ---------------------------------------------------------------------------------------
//
// Chỉ giả lập POST /api/inventory-corrections: sửa tồn bãi thật làm đổi vị trí container e2e mà các test khác
// (và các file e2e khác) dựa vào, nên không có test nào gọi API thật. Bay 40 của transferBay: R1T1 container
// không có lệnh, R3T1 container còn lệnh L-000012, R4T1 trống, R5T1 giữ chỗ cho lệnh L-000007.

const CORRECTIONS_PATH = '/api/inventory-corrections'
const yc = yb.correction
const NEW_SLOT = 'F6-12-3-1'
const REASON = `Kiểm bãi thấy container nằm ở ${NEW_SLOT}`

interface CorrectionBody {
  kind: 'MOVE' | 'PLACE' | 'REMOVE'
  container_number: string
  slot: string | null
  expected_slot: string | null
  reason: string
}

function slotJson(code: string): CellJson['slot'] {
  const [block_code, bay, row, tier] = code.split('-')
  return { block_code, bay: Number(bay), row: Number(row), tier: Number(tier), code }
}

/** Kết quả sửa (cùng dạng InventoryCorrectionOut) cho body đã gửi. */
function correctionOut(body: CorrectionBody, extra: { suspended?: string[]; resumed?: string[] } = {}) {
  return {
    kind: body.kind,
    container_number: body.container_number,
    from: body.expected_slot ? slotJson(body.expected_slot) : null,
    to: body.kind === 'REMOVE' || body.slot === null ? null : slotJson(body.slot),
    suspended: extra.suspended ?? [],
    resumed: extra.resumed ?? [],
    cancelled: [],
  }
}

/** POST /api/inventory-corrections giả: mặc định 200 theo body. Trả danh sách request (header, body). */
async function mockCorrection(page: Page, respond?: (body: CorrectionBody, attempt: number) => Answer | 'abort') {
  const requests: Request[] = []
  await page.route(
    (url) => url.pathname === CORRECTIONS_PATH,
    (route) => {
      requests.push(route.request())
      const body = route.request().postDataJSON() as CorrectionBody
      const answer = respond ? respond(body, requests.length) : { json: correctionOut(body) }
      if (answer === 'abort') return route.abort('failed')
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  return requests
}

const correctionButton = (page: Page) => panel(page).getByRole('button', { name: yc.open, exact: true })
const correctionPanel = (page: Page) => page.locator('[data-slot="correction-panel"]')
const kindRadio = (page: Page, kind: keyof typeof yc.kinds) =>
  correctionPanel(page).getByRole('radio', { name: yc.kinds[kind], exact: true })
const newSlotInput = (page: Page) => correctionPanel(page).getByRole('textbox', { name: `${yc.slot} ${common.form.required}`, exact: true })
const numberInput = (page: Page) => correctionPanel(page).getByRole('textbox', { name: `${yc.number} ${common.form.required}`, exact: true })
const reasonInput = (page: Page) => reasonText(correctionPanel(page))
const correctionSubmit = (page: Page, kind: keyof typeof yc.submit) =>
  correctionPanel(page).getByRole('button', { name: yc.submit[kind], exact: true })
const correctionError = (page: Page) => correctionPanel(page).locator('[data-slot="correction-error"]')

/** Mở D2 ở ô `row-tier` của bay 40 và mở khối "Sửa tồn bãi". */
async function openCorrection(page: Page, row: number, tier: number) {
  await page.goto(`/bai/F5/${TRANSFER_BAY}?o=${row}-${tier}`)
  await expect(panel(page).locator('[data-slot="panel-slot"]')).toHaveText(transferCode(row, tier))
  await correctionButton(page).click()
  await expect(correctionPanel(page)).toBeVisible()
}

test('nút "Sửa tồn bãi": Điều độ thấy ở ô có container (cạnh "Dời container", nút phụ), ô trống, ô giữ chỗ; Quản lý không thấy; khối thay chi tiết, focus radio đang chọn; "Gỡ khỏi bãi" aria-disabled kèm mã lệnh khi container còn lệnh, bấm không chọn; Esc đóng, focus về nút', async ({
  browser,
}) => {
  const manager = await openAs(browser, 'MANAGER')
  await mockYard(manager.page, transferYard())
  for (const at of ['1-1', '4-1', '5-1']) {
    await manager.page.goto(`/bai/F5/${TRANSFER_BAY}?o=${at}`)
    await expect(panel(manager.page).locator('[data-slot="panel-slot"]'), at).toHaveText(transferCode(Number(at[0]), 1))
    await expect(panel(manager.page).getByRole('button'), at).toHaveCount(0)
  }
  await manager.context.close()

  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page, transferYard())
  const requests = await mockCorrection(page)
  await page.goto(`/bai/F5/${TRANSFER_BAY}?o=1-1`)
  await expect(panel(page).locator('[data-slot="cell-actions"]').getByRole('button')).toHaveText([yb.transfer.open, yc.open])
  await expect(correctionButton(page)).toHaveAttribute('data-variant', 'secondary')
  const transferBox = await box(transferButton(page))
  const correctionBox = await box(correctionButton(page))
  expect(Math.abs(correctionBox.y - transferBox.y), 'hai nút cùng hàng').toBeLessThan(1)

  await correctionButton(page).click()
  await expect(correctionPanel(page).getByRole('heading', { name: yc.heading })).toBeVisible()
  await expect(correctionPanel(page)).toHaveAttribute('role', 'group')
  await expect(panel(page).locator('[data-slot="panel-facts"]')).toHaveCount(0)
  await expect(correctionButton(page)).toHaveCount(0)
  // Nút gửi của "Dời sang ô khác" cũng tên "Dời container": kiểm vùng nút của ô, không kiểm theo tên.
  await expect(panel(page).locator('[data-slot="cell-actions"]')).toHaveCount(0)
  await expect(correctionPanel(page).getByRole('group', { name: yc.legend })).toBeVisible()
  await expect(kindRadio(page, 'MOVE')).toBeChecked()
  await expect(kindRadio(page, 'MOVE')).toBeFocused()
  await expect(kindRadio(page, 'REMOVE')).not.toHaveAttribute('aria-disabled')
  await expect(newSlotInput(page)).toHaveClass(/font-mono/)
  await kindRadio(page, 'REMOVE').check()
  await expect(newSlotInput(page)).toHaveCount(0)
  await expect(correctionPanel(page).locator('[data-slot="correction-effect"]')).toHaveText(
    fill(yc.removeEffect, { number: MOVER.number_display }),
  )
  await page.keyboard.press('Escape')
  await expect(correctionPanel(page)).toHaveCount(0)
  await expect(correctionButton(page)).toBeFocused()
  await expect(panel(page).locator('[data-slot="panel-facts"]')).toBeVisible()

  // Container còn lệnh L-000012: "Gỡ khỏi bãi" aria-disabled, vẫn focus được, bấm không chọn.
  await sectionCell(page, 3, 1).click()
  await expect(panel(page).locator('[data-slot="panel-slot"]')).toHaveText(transferCode(3, 1))
  await correctionButton(page).click()
  const locked = fill(yc.hasOrder, { code: 'L-000012' })
  await expect(kindRadio(page, 'REMOVE')).toHaveAttribute('aria-disabled', 'true')
  await expect(kindRadio(page, 'REMOVE')).toHaveAccessibleDescription(locked)
  await expect(correctionPanel(page)).toContainText(locked)
  await kindRadio(page, 'REMOVE').click({ force: true })
  await expect(kindRadio(page, 'MOVE')).toBeChecked()
  await expect(kindRadio(page, 'REMOVE')).not.toBeChecked()
  await expect(newSlotInput(page)).toBeVisible()
  await correctionPanel(page).getByRole('button', { name: yc.cancel, exact: true }).click()
  await expect(correctionButton(page)).toBeFocused()

  // Ô trống: chỉ "Ghi nhận container ở ô này", không có radio; focus vào ô số container.
  await sectionCell(page, 4, 1).click()
  await expect(panel(page).locator('[data-slot="panel-slot"]')).toHaveText(transferCode(4, 1))
  await correctionButton(page).click()
  await expect(correctionPanel(page).getByRole('radio')).toHaveCount(0)
  await expect(correctionPanel(page).locator('[data-slot="correction-kind"]')).toHaveText(yc.kinds.PLACE)
  await expect(numberInput(page)).toBeFocused()
  await expect(correctionPanel(page).locator('[data-slot="correction-holder"]')).toHaveCount(0)

  // Ô giữ chỗ: thêm dòng lệnh giữ ô sẽ tạm dừng.
  await sectionCell(page, 5, 1).click()
  await expect(panel(page).locator('[data-slot="panel-slot"]')).toHaveText(transferCode(5, 1))
  await expect(correctionPanel(page)).toHaveCount(0)
  await correctionButton(page).click()
  await expect(correctionPanel(page).locator('[data-slot="correction-holder"]')).toHaveText(fill(yc.holder, { code: 'L-000007' }))
  expect(requests).toHaveLength(0)
  await context.close()
})

test('sửa tồn bãi, ba kiểu: body đúng và Idempotency-Key dạng UUID; toast role=status đúng câu (kèm lệnh tạm dừng); khối đóng, D2 đọc lại, focus về nút "Sửa tồn bãi" (kể cả khi ô vừa đổi container)', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let moverGone = false
  await mockYard(page, transferYard(() => ({ moverGone })))
  const yardRequests = recordYardRequests(page)
  const requests = await mockCorrection(page, (body, attempt) => {
    if (body.kind !== 'PLACE') moverGone = true
    return { json: correctionOut(body, attempt === 3 ? { suspended: ['L-000007'] } : {}) }
  })
  const freshBayLoads = () => yardRequests.filter((request) => !isPoll(request) && request.url().endsWith(`/${TRANSFER_BAY}`)).length

  // Dời sang ô khác: ô gõ chữ thường, gửi viết hoa.
  await openCorrection(page, 1, 1)
  await newSlotInput(page).fill(NEW_SLOT.toLowerCase())
  await fillReason(correctionPanel(page), REASON)
  const before = freshBayLoads()
  await correctionSubmit(page, 'MOVE').click()
  await expect(toasts(page)).toHaveText(fill(yc.done.MOVE, { number: MOVER.number_display, slot: NEW_SLOT }))
  await expect(page.locator('[data-slot="toast-region"]')).toHaveAttribute('role', 'status')
  await expect(correctionPanel(page)).toHaveCount(0)
  await expect.poll(freshBayLoads).toBeGreaterThan(before)
  // D2 đọc lại: R1T1 trống, phần chi tiết gắn lại; nút "Sửa tồn bãi" của ô trống nhận focus.
  await expect(panel(page).locator('[data-slot="panel-state"]')).toHaveText(yb.panel.empty)
  await expect(correctionButton(page)).toBeFocused()
  expect(requests[0].headers()['idempotency-key']).toMatch(UUID)
  expect(requests[0].postDataJSON()).toEqual({
    kind: 'MOVE',
    container_number: MOVER.number,
    slot: NEW_SLOT,
    expected_slot: SOURCE_SLOT,
    reason: REASON,
  })

  // Ghi nhận ở ô trống: số container chuẩn hóa, ô đang mở là `slot`.
  await openCorrection(page, 4, 1)
  await numberInput(page).fill('tcxu 075954 3')
  await fillReason(correctionPanel(page), REASON)
  await correctionSubmit(page, 'PLACE').click()
  await expect(toasts(page)).toHaveText(fill(yc.done.PLACE, { number: 'TCXU 075954 3', slot: transferCode(4, 1) }))
  await expect(correctionButton(page)).toBeFocused()
  expect(requests[1].headers()['idempotency-key']).toMatch(UUID)
  expect(requests[1].headers()['idempotency-key']).not.toBe(requests[0].headers()['idempotency-key'])
  expect(requests[1].postDataJSON()).toEqual({
    kind: 'PLACE',
    container_number: 'TCXU0759543',
    slot: transferCode(4, 1),
    expected_slot: null,
    reason: REASON,
  })

  // Ghi nhận ở ô giữ chỗ của L-000007: toast nêu lệnh vừa tạm dừng.
  await openCorrection(page, 5, 1)
  await numberInput(page).fill('TCXU0759543')
  await fillReason(correctionPanel(page), REASON)
  await correctionSubmit(page, 'PLACE').click()
  await expect(toasts(page)).toHaveText(
    `${fill(yc.done.PLACE, { number: 'TCXU 075954 3', slot: transferCode(5, 1) })} ${fill(yc.suspended, { codes: 'L-000007' })}`,
  )
  expect(requests[2].postDataJSON()).toEqual({
    kind: 'PLACE',
    container_number: 'TCXU0759543',
    slot: transferCode(5, 1),
    expected_slot: null,
    reason: REASON,
  })

  // Gỡ khỏi bãi (container không có lệnh): `slot` null.
  moverGone = false
  await openCorrection(page, 1, 1)
  await kindRadio(page, 'REMOVE').check()
  await fillReason(correctionPanel(page), 'Container đã rời cảng từ hôm qua')
  await correctionSubmit(page, 'REMOVE').click()
  await expect(toasts(page)).toHaveText(fill(yc.done.REMOVE, { number: MOVER.number_display }))
  await expect(panel(page).locator('[data-slot="panel-state"]')).toHaveText(yb.panel.empty)
  await expect(correctionButton(page)).toBeFocused()
  expect(requests[3].headers()['idempotency-key']).toMatch(UUID)
  expect(requests[3].postDataJSON()).toEqual({
    kind: 'REMOVE',
    container_number: MOVER.number,
    slot: null,
    expected_slot: SOURCE_SLOT,
    reason: 'Container đã rời cảng từ hôm qua',
  })
  expect(requests).toHaveLength(4)
  await context.close()
})

test('sửa tồn bãi, lỗi: thiếu lý do thì nút aria-disabled kèm "Cần lý do để lưu", không gửi; 422 dưới đúng trường (ô mới, lý do, số container; aria-describedby); 409 HC mỗi vi phạm một dòng, khối mở; 409 INVALID_TRANSITION câu máy chủ, khối mở, D2 đọc lại; 409 STALE_VERSION khối đóng, câu dưới nút (bỏ khi đổi ô), D2 đọc lại', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let moverGone = false
  await mockYard(page, transferYard(() => ({ moverGone })))
  const yardRequests = recordYardRequests(page)
  const slotError = `Ô F6-99-1-1 không có trong bãi.`
  const hcLines = [hc('HC-5', 'block F6 không phải khu reefer.'), hc('HC-8', 'VGM 34.000 kg vượt mức tối đa 32.000 kg.')]
  const invalid = `Container ${MOVER.number_display} đang được lệnh L-000020 làm. Báo sự cố hoặc hủy lệnh trước.`
  const stale = `Container ${MOVER.number_display} không còn ở ${SOURCE_SLOT}. Tải lại ô.`
  const numberError = 'Container TCXU 075954 3 chưa có trong hệ thống. Đăng ký qua import trước.'
  const reasonError = 'Lý do cần nêu điều đã thấy ở bãi'
  const requests = await mockCorrection(page, (body, attempt) => {
    if (body.kind === 'PLACE') {
      return { status: 422, json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { container_number: [numberError] } } }
    }
    if (attempt === 1) return { status: 422, json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { slot: [slotError] } } }
    if (attempt === 2) return { status: 422, json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { reason: [reasonError] } } }
    if (attempt === 3) return conflict('HC_VIOLATION', 'Vi phạm ràng buộc cứng.', { hc_violations: hcLines })
    if (attempt === 4) return conflict('INVALID_TRANSITION', invalid)
    moverGone = true
    return conflict('STALE_VERSION', stale)
  })

  await openCorrection(page, 1, 1)
  // Chưa nhập ô mới, rồi chưa có lý do.
  await expect(correctionSubmit(page, 'MOVE')).toHaveAttribute('aria-disabled', 'true')
  await expect(correctionSubmit(page, 'MOVE')).toHaveAccessibleDescription(yc.needSlot)
  await newSlotInput(page).fill('F6-99-1-1')
  await expect(correctionSubmit(page, 'MOVE')).toHaveAttribute('aria-disabled', 'true')
  await expect(correctionSubmit(page, 'MOVE')).toHaveAccessibleDescription(common.reasonField.missing)
  await fillReason(correctionPanel(page), '   ')
  await expect(correctionSubmit(page, 'MOVE')).toHaveAccessibleDescription(common.reasonField.missing)
  await correctionSubmit(page, 'MOVE').click({ force: true })
  expect(requests).toHaveLength(0)

  // 422 tại `slot`: câu dưới ô mới, nối bằng aria-describedby; không có alert.
  await fillReason(correctionPanel(page), REASON)
  await expect(correctionSubmit(page, 'MOVE')).not.toHaveAttribute('aria-disabled')
  await correctionSubmit(page, 'MOVE').click()
  await expect(newSlotInput(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(newSlotInput(page)).toHaveAccessibleDescription(slotError)
  await expect(correctionError(page)).toHaveCount(0)

  // Sửa ô: câu lỗi bỏ đi; 422 tại `reason`: câu dưới ô lý do (đọc kèm trước gợi ý), không có alert.
  await newSlotInput(page).fill(NEW_SLOT)
  await expect(newSlotInput(page)).not.toHaveAttribute('aria-invalid')
  await correctionSubmit(page, 'MOVE').click()
  await expect(reasonInput(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(reasonInput(page)).toHaveAccessibleDescription(new RegExp(`^${reasonError}`))
  await expect(correctionError(page)).toHaveCount(0)

  // Sửa lý do: câu lỗi bỏ đi; 409 HC: mỗi vi phạm một dòng (mã và câu), khối giữ mở và giữ dữ liệu.
  // Gõ lại cùng câu không phát sự kiện đổi: xóa rồi gõ lại (người dùng sửa ô lý do).
  await fillReason(correctionPanel(page), '')
  await fillReason(correctionPanel(page), REASON)
  await expect(reasonInput(page)).not.toHaveAttribute('aria-invalid')
  await correctionSubmit(page, 'MOVE').click()
  await expect(correctionError(page)).toHaveAttribute('role', 'alert')
  await expect(correctionError(page).locator('p')).toHaveText(hcLines.map((line) => line.message))
  await expect(newSlotInput(page)).toHaveValue(NEW_SLOT)
  await expect(reasonInput(page)).toHaveValue(REASON)

  // 409 INVALID_TRANSITION: câu của máy chủ, khối giữ mở; D2 đọc lại ngay (lựa chọn khóa theo máy chủ).
  const freshBayLoads = () => yardRequests.filter((request) => !isPoll(request) && request.url().endsWith(`/${TRANSFER_BAY}`)).length
  const beforeInvalid = freshBayLoads()
  await correctionSubmit(page, 'MOVE').click()
  await expect(correctionError(page).locator('p')).toHaveText([invalid])
  await expect(correctionPanel(page)).toBeVisible()
  await expect.poll(freshBayLoads).toBeGreaterThan(beforeInvalid)

  // 409 STALE_VERSION: khối đóng, câu của máy chủ dưới nút, D2 đọc lại ngay (R1T1 thành trống, phần chi
  // tiết gắn lại mà câu vẫn hiện), focus về nút "Sửa tồn bãi".
  const before = freshBayLoads()
  await correctionSubmit(page, 'MOVE').click()
  await expect(correctionPanel(page)).toHaveCount(0)
  await expect.poll(freshBayLoads).toBeGreaterThan(before)
  await expect(panel(page).locator('[data-slot="panel-state"]')).toHaveText(yb.panel.empty)
  await expect(panel(page).locator('[data-slot="correction-notice"]')).toHaveText(stale)
  await expect(panel(page).locator('[data-slot="correction-notice"]')).toHaveAttribute('role', 'alert')
  await expect(correctionButton(page)).toBeFocused()
  // Chọn ô khác rồi quay lại: câu báo cũ bỏ đi.
  await sectionCell(page, 4, 1).click()
  await expect(panel(page).locator('[data-slot="panel-slot"]')).toHaveText(transferCode(4, 1))
  await sectionCell(page, 1, 1).click()
  await expect(panel(page).locator('[data-slot="panel-slot"]')).toHaveText(SOURCE_SLOT)
  await expect(panel(page).locator('[data-slot="correction-notice"]')).toHaveCount(0)
  // Mở lại khối (ô trống: "Ghi nhận").
  await correctionButton(page).click()
  await expect(panel(page).locator('[data-slot="correction-notice"]')).toHaveCount(0)

  // 422 tại `container_number` khi ghi nhận: câu dưới ô số container.
  await numberInput(page).fill('TCXU0759543')
  await fillReason(correctionPanel(page), REASON)
  await correctionSubmit(page, 'PLACE').click()
  await expect(numberInput(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(numberInput(page)).toHaveAccessibleDescription(numberError)
  await expect(correctionError(page)).toHaveCount(0)
  expect(requests).toHaveLength(6)
  await context.close()
})

test('sửa tồn bãi, lỗi mạng: đổi kiểu sửa sau lỗi thì key mới, body mới; "Thử lại" và bấm lại nút gửi dùng cùng Idempotency-Key, cùng body; sửa lý do thì lần gửi sau là key mới', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page, transferYard())
  const requests = await mockCorrection(page, (body, attempt) => (attempt <= 4 ? 'abort' : { json: correctionOut(body) }))

  // Lỗi mạng khi dời, rồi đổi sang "Gỡ khỏi bãi": alert cũ bỏ đi, lần gửi sau là yêu cầu mới (key mới).
  await openCorrection(page, 1, 1)
  await newSlotInput(page).fill(NEW_SLOT)
  await fillReason(correctionPanel(page), 'Container đã rời cảng')
  await correctionSubmit(page, 'MOVE').click()
  await expect(correctionError(page)).toContainText(common.errors.network)
  expect((requests[0].postDataJSON() as CorrectionBody).kind).toBe('MOVE')
  await kindRadio(page, 'REMOVE').check()
  await expect(correctionError(page)).toHaveCount(0)
  await correctionSubmit(page, 'REMOVE').click()
  await expect.poll(() => requests.length).toBe(2)
  await expect(correctionError(page)).toContainText(common.errors.network)
  const moveKey = requests[0].headers()['idempotency-key']
  const firstKey = requests[1].headers()['idempotency-key']
  expect(moveKey).toMatch(UUID)
  expect(firstKey).toMatch(UUID)
  expect(firstKey).not.toBe(moveKey)
  expect(requests[1].postDataJSON()).toEqual({
    kind: 'REMOVE',
    container_number: MOVER.number,
    slot: null,
    expected_slot: SOURCE_SLOT,
    reason: 'Container đã rời cảng',
  })

  await correctionError(page).getByRole('button', { name: yc.retry, exact: true }).click()
  await expect.poll(() => requests.length).toBe(3)
  await expect(correctionError(page)).toContainText(common.errors.network)
  await correctionSubmit(page, 'REMOVE').click()
  await expect.poll(() => requests.length).toBe(4)
  await expect(correctionError(page)).toContainText(common.errors.network)
  for (const attempt of requests.slice(2)) {
    expect(attempt.headers()['idempotency-key']).toBe(firstKey)
    expect(attempt.postDataJSON()).toEqual(requests[1].postDataJSON())
  }

  // Sửa lý do: alert cũ bỏ đi, lần gửi sau là yêu cầu mới.
  await fillReason(correctionPanel(page), 'Container đã rời cảng qua cổng B')
  await expect(correctionError(page)).toHaveCount(0)
  await correctionSubmit(page, 'REMOVE').click()
  await expect(toasts(page)).toHaveText(fill(yc.done.REMOVE, { number: MOVER.number_display }))
  expect(requests).toHaveLength(5)
  expect(requests[4].headers()['idempotency-key']).toMatch(UUID)
  expect(requests[4].headers()['idempotency-key']).not.toBe(firstKey)
  expect((requests[4].postDataJSON() as CorrectionBody).reason).toBe('Container đã rời cảng qua cổng B')
  await context.close()
})

test('khối "Sửa tồn bãi" ở 1024px và 1440px: trang không cuộn ngang, khối nằm gọn trong panel', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page, transferYard())
  await mockCorrection(page)
  for (const width of [1024, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    for (const [row, tier] of [
      [3, 1],
      [5, 1],
    ] as const) {
      await openCorrection(page, row, tier)
      if (row === 3) await kindRadio(page, 'REMOVE').focus()
      await fillReason(correctionPanel(page), REASON)
      expect(await horizontalOverflow(page), `cuộn ngang ở ${width}px, ô ${row}-${tier}`).toBe(0)
      const details = await box(panel(page))
      const block = await box(correctionPanel(page))
      expect(block.x, `khối trong panel ở ${width}px`).toBeGreaterThanOrEqual(details.x)
      expect(block.x + block.width, `khối trong panel ở ${width}px`).toBeLessThanOrEqual(details.x + details.width + 0.5)
      expect(
        await correctionPanel(page).evaluate((element) => element.scrollWidth <= element.clientWidth),
        `khối không cuộn ngang ở ${width}px`,
      ).toBe(true)
    }
  }
  await context.close()
})

test('API thật (không giả): block của container e2e có đủ bay, tên đọc khớp GET /api/yard/blocks/{code}; mặt cắt bay đó khớp GET …/bays/{bay} và có container e2e ở đúng ô', async ({
  browser,
}) => {
  // Ô của container e2e đọc một lần ở đầu: luồng thật của e2e/cabin.spec.ts không được dời A giữa chừng (e2e/locks.ts).
  test.setTimeout(ACQUIRE_TIMEOUT_MS + 2 * 60_000)
  const releaseContainers = await acquireLock(E2E_CONTAINERS_LOCK)
  try {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    // Dữ liệu e2e cố định (manage.py seed_e2e_containers, chạy trong scripts/check.sh e2e trước
    // Playwright; bãi chưa có block thì lệnh nạp cấu hình mặc định): EZEU 000001 6 và EZEU 000002 1
    // nằm ở tier 1 của cùng một bay. Ô của chúng đọc từ API tra cứu, không giả định block hay bay.
    const lookup = await context.request.get(`/api/containers/${E2E_NUMBER}`)
    expect(lookup.status(), `chạy manage.py seed_e2e_containers trước e2e: ${await lookup.text()}`).toBe(200)
    const slot = ((await lookup.json()) as { visits: { slot: CellJson['slot'] | null }[] }).visits[0].slot
    expect(slot, 'container e2e đang ở bãi').not.toBeNull()
    const { block_code: code, bay } = slot!

    const requests = recordYardRequests(page)
    await page.goto(`/bai/${code}`)
    await expect(async () => {
      const response = await context.request.get(`/api/yard/blocks/${code}`)
      expect(response.status()).toBe(200)
      const block = (await response.json()) as ReturnType<typeof blockJson>
      await expect(stripList(page, code, block.bays.length).getByRole('link')).toHaveCount(block.bays.length, { timeout: 1000 })
      for (const item of block.bays) {
        const name = item.reserved > 0 ? `Bay ${item.bay}, lấp đầy ${percent(item.fill_percent)}, ${item.reserved} ô giữ chỗ` : `Bay ${item.bay}, lấp đầy ${percent(item.fill_percent)}`
        await expect(page.locator(`[data-bay="${item.bay}"]`)).toHaveAccessibleName(name, { timeout: 1000 })
      }
      // Bay của container e2e có container: lấp đầy khác 0.
      expect(block.bays[bay - 1].occupied).toBeGreaterThan(0)
    }).toPass({ timeout: 20_000 })
    expect(isPoll(requests[0])).toBe(false)

    await page.locator(`[data-bay="${bay}"]`).click()
    await expect(heading(page)).toHaveText(fill(yb.headingBay, { code, bay }))
    await expect(async () => {
      const response = await context.request.get(`/api/yard/blocks/${code}/bays/${bay}`)
      expect(response.status()).toBe(200)
      const section = (await response.json()) as ReturnType<typeof bayJson>
      await expect(grid(page).getByRole('columnheader')).toHaveCount(section.rows + 1, { timeout: 1000 })
      await expect(grid(page).getByRole('gridcell')).toHaveCount(section.rows * section.tier_limit, { timeout: 1000 })
      const claims = new Map(section.cells.map((item) => [`${item.slot.row}-${item.slot.tier}`, item]))
      expect(claims.get(`${slot!.row}-${slot!.tier}`)?.container?.number).toBe(E2E_NUMBER)
      for (let row = 1; row <= section.rows; row += 1) {
        for (let tier = 1; tier <= section.tier_limit; tier += 1) {
          const claim = claims.get(`${row}-${tier}`)
          const cellCode = `${code}-${bay}-${row}-${tier}`
          const expected =
            claim === undefined
              ? `${cellCode}, Trống`
              : claim.kind === 'RESERVED'
                ? // Ô giữ chỗ cho một container đọc kèm số container đó.
                  claim.container
                  ? `${cellCode}, Giữ chỗ, ${claim.container.number_display}`
                  : `${cellCode}, Giữ chỗ`
                : new RegExp(`^${cellCode}, ${claim.container!.number_display}`)
          await expect(cell(page, row, tier)).toHaveAccessibleName(expected, { timeout: 1000 })
        }
      }
    }).toPass({ timeout: 20_000 })
    // Ô của container e2e: tên đọc có số, panel hiện số và link sang D7.
    await expect(cell(page, slot!.row, slot!.tier)).toHaveAccessibleName(new RegExp(`^${slot!.code}, EZEU 000001 6`))
    await cell(page, slot!.row, slot!.tier).click()
    await expect(panel(page).locator('[data-slot="panel-number"]')).toContainText('EZEU 000001 6')
    await expect(panel(page).getByRole('link', { name: yb.panel.viewContainer })).toHaveAttribute('href', `/container/${E2E_NUMBER}`)
    await expect(page.locator('[data-slot="banner"][data-variant="warning"]')).toHaveCount(0)
    await context.close()
  } finally {
    releaseContainers()
  }
})

// ---------------------------------------------------------------------------------------
// API thật, có ghi (story 4.3 phần B): tạo lệnh dời cho hai container e2e cố định
// ---------------------------------------------------------------------------------------
//
// EZEU 000001 6 (A) và EZEU 000002 1 (B, bị giữ vì chưa thông quan) nằm ở tier 1 của cùng một bay
// (`manage.py seed_e2e_containers`). Hai test dưới đây ghi lệnh thật vào CSDL và chạy nối tiếp theo thứ
// tự: test đồng thời tạo lệnh cho B (A nhận SLOT_TAKEN, không có lệnh), rồi luồng chính tạo lệnh cho A.
// Mỗi container vì vậy có đúng một lệnh sau hai test (thứ tự ngược lại thì A đã có lệnh, test đồng thời
// không còn hai container trống lệnh để tranh một ô). Lệnh được dọn bởi `reset_e2e_work_orders`, chỉ chạy
// ở đầu `scripts/check.sh e2e`: chạy lại riêng file này thì hai container đã có lệnh của lần trước, và
// test nào gặp container đã có lệnh thì tự bỏ qua kèm lý do. Luồng thật của e2e/cabin.spec.ts (story 4.5
// phần B) cũng tạo lệnh cho A và làm xong lệnh đó (A dời sang ô khác trong cùng bay): mỗi test ở đây giữ khóa
// `E2E_CONTAINERS_LOCK` (e2e/locks.ts) từ lúc kiểm "chưa có lệnh" tới lúc xong.

const NUMBER_A = E2E_NUMBER
const NUMBER_B = 'EZEU0000021'

/** Ô hiện tại của một container e2e (GET /api/containers/{số}). */
async function e2eSlot(context: BrowserContext, number: string): Promise<CellJson['slot']> {
  const lookup = await context.request.get(`/api/containers/${number}`)
  expect(lookup.status(), `chạy manage.py seed_e2e_containers trước e2e: ${await lookup.text()}`).toBe(200)
  const visits = ((await lookup.json()) as { visits: { slot: CellJson['slot'] | null }[] }).visits
  const slot = visits.find((visit) => visit.slot !== null)?.slot ?? null
  expect(slot, `container ${number} đang ở bãi`).not.toBeNull()
  return slot!
}

/** Mã lệnh đang hoạt động của container ở `slot` (GET /api/yard/blocks/{mã}/bays/{bay}, `active_order`);
 *  không có thì null. */
async function activeOrderAt(context: BrowserContext, slot: CellJson['slot']): Promise<string | null> {
  const response = await context.request.get(`/api/yard/blocks/${slot.block_code}/bays/${slot.bay}`)
  expect(response.status(), await response.text()).toBe(200)
  const cells = ((await response.json()) as { cells: CellJson[] }).cells
  return cells.find((item) => item.slot.code === slot.code)?.active_order?.code ?? null
}

/** Lý do bỏ qua test API thật khi container e2e đã có lệnh (lệnh của lần chạy trước chỉ được dọn ở đầu
 *  `scripts/check.sh e2e`); null là chạy được. */
async function busyReason(context: BrowserContext, slots: [string, CellJson['slot']][]): Promise<string | null> {
  for (const [number, slot] of slots) {
    const order = await activeOrderAt(context, slot)
    if (order) {
      return `${number} đã có lệnh ${order} đang hoạt động: lệnh e2e chỉ được dọn ở đầu scripts/check.sh e2e (reset_e2e_work_orders); chạy lại qua check.sh.`
    }
  }
  return null
}

/** Mở D2 ở ô của container và mở bộ chọn ô; nút phải bấm được (container chưa có lệnh). */
async function openRealPicker(page: Page, slot: CellJson['slot']) {
  await page.goto(`/bai/${slot.block_code}/${slot.bay}?o=${slot.row}-${slot.tier}`)
  await expect(panel(page).locator('[data-slot="panel-slot"]')).toHaveText(slot.code)
  await expect(
    transferButton(page),
    'container e2e chưa có lệnh: lệnh của lần chạy trước chỉ được dọn ở đầu scripts/check.sh e2e (reset_e2e_work_orders)',
  ).not.toHaveAttribute('aria-disabled', 'true')
  await transferButton(page).click()
  await expect(pickerGrid(page).getByRole('gridcell').first()).toBeVisible()
}

/** Các ô tier 1 đạt (dạng `row-1`) trong lưới đang mở. */
async function eligibleFloor(page: Page): Promise<string[]> {
  const cells = await pickerGrid(page)
    .locator('[data-slot="slot-picker-cell"][data-eligible="true"]')
    .evaluateAll((items) => items.map((item) => item.getAttribute('data-cell') ?? ''))
  return cells.filter((cell) => cell.endsWith('-1'))
}

test('API thật: hai Điều độ (hai context) cùng mở bộ chọn trên một trạng thái bãi, cho A và cho B, cùng chọn một ô trống; người gửi trước (B) nhận lệnh, người gửi sau (A) nhận SLOT_TAKEN, bỏ ô đang chọn và lưới tải lại (ô thành "Giữ chỗ")', async ({
  browser,
}) => {
  // Gồm thời gian chờ khóa (tối đa ACQUIRE_TIMEOUT_MS): luồng thật của e2e/cabin.spec.ts cũng tạo lệnh
  // cho container e2e (e2e/locks.ts).
  test.setTimeout(ACQUIRE_TIMEOUT_MS + 2 * 60_000)
  const releaseContainers = await acquireLock(E2E_CONTAINERS_LOCK)
  try {
    const first = await openAs(browser, 'DISPATCHER_ADMIN')
    const second = await openAs(browser, 'DISPATCHER_ADMIN')
    const a = await e2eSlot(first.context, NUMBER_A)
    const b = await e2eSlot(first.context, NUMBER_B)
    const skip = await busyReason(first.context, [
      [NUMBER_A, a],
      [NUMBER_B, b],
    ])
    if (skip) {
      await first.context.close()
      await second.context.close()
    }
    test.skip(skip !== null, skip ?? '')
    expect(`${b.block_code}-${b.bay}`, 'A và B cùng một bay').toBe(`${a.block_code}-${a.bay}`)

    // Cả hai bộ chọn cùng mở trên cùng một trạng thái bãi.
    await Promise.all([openRealPicker(first.page, a), openRealPicker(second.page, b)])
    const forB = await eligibleFloor(second.page)
    const shared = (await eligibleFloor(first.page)).filter((cell) => forB.includes(cell))
    expect(shared.length, 'có ô tier 1 trống đạt cho cả A và B').toBeGreaterThan(0)
    const [row, tier] = shared[shared.length - 1].split('-').map(Number)
    const target = `${a.block_code}-${a.bay}-${row}-${tier}`
    for (const { page } of [first, second]) {
      await pickCell(page, row, tier).click()
      await expect(targetLine(page)).toHaveText(fill(yb.transfer.target, { slot: target }))
    }

    await submitButton(second.page).click()
    await expect(toasts(second.page)).toHaveText(new RegExp(`dời EZEU 000002 1 sang ${target}\\.$`))
    // Ô giữ chỗ đọc kèm số container được giữ.
    await expect(sectionCell(second.page, row, tier)).toHaveAccessibleName(`${target}, Giữ chỗ, EZEU 000002 1`)

    await submitButton(first.page).click()
    await expect(pickerError(first.page)).toHaveText(`Ô ${target} vừa được gán cho lệnh khác. Chọn ô khác.`)
    await expect(targetLine(first.page)).toHaveText(yb.transfer.noTarget)
    await expect(pickCell(first.page, row, tier)).toHaveAttribute('data-state', 'RESERVED')
    await expect(pickCell(first.page, row, tier)).toHaveAttribute('aria-disabled', 'true')
    await first.context.close()
    await second.context.close()
  } finally {
    releaseContainers()
  }
})

test('API thật, luồng chính: Điều độ dời A sang một ô trống của bay e2e; toast có mã lệnh, ô đích "Giữ chỗ", nút "Dời container" aria-disabled kèm mã lệnh', async ({
  browser,
}) => {
  // Gồm thời gian chờ khóa (tối đa ACQUIRE_TIMEOUT_MS): luồng thật của e2e/cabin.spec.ts cũng tạo lệnh
  // cho container e2e (e2e/locks.ts).
  test.setTimeout(ACQUIRE_TIMEOUT_MS + 2 * 60_000)
  const releaseContainers = await acquireLock(E2E_CONTAINERS_LOCK)
  try {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const a = await e2eSlot(context, NUMBER_A)
    const skip = await busyReason(context, [[NUMBER_A, a]])
    if (skip) await context.close()
    test.skip(skip !== null, skip ?? '')
    await openRealPicker(page, a)
    const floor = await eligibleFloor(page)
    expect(floor.length, 'có ô tier 1 trống đạt cho A').toBeGreaterThan(0)
    const [row, tier] = floor[0].split('-').map(Number)
    const target = `${a.block_code}-${a.bay}-${row}-${tier}`
    await pickCell(page, row, tier).click()
    await submitButton(page).click()

    await expect(toasts(page)).toHaveCount(1)
    const text = (await toasts(page).textContent()) ?? ''
    const code = /L-\d+/.exec(text)?.[0] ?? ''
    expect(code, `toast có mã lệnh: ${text}`).not.toBe('')
    expect(text).toBe(fill(yb.transfer.created, { code, number: 'EZEU 000001 6', slot: target }))
    await expect(picker(page)).toHaveCount(0)
    await expect(transferButton(page)).toBeFocused()
    await expect(transferButton(page)).toHaveAttribute('aria-disabled', 'true')
    await expect(transferButton(page)).toHaveAccessibleDescription(fill(yb.transfer.hasOrder, { code }))
    await expect(sectionCell(page, row, tier)).toHaveAccessibleName(`${target}, Giữ chỗ, EZEU 000001 6`)
    await sectionCell(page, row, tier).click()
    await expect(panel(page).locator('[data-slot="panel-state"]')).toHaveText(fill(yb.panel.reserved, { code }))
    await context.close()
  } finally {
    releaseContainers()
  }
})
