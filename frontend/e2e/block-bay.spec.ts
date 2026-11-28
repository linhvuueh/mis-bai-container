import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page, type Request } from '@playwright/test'

// I/O Matrix story 2.8 phần B: D2 · Block → bay → mặt cắt (/bai/<mã>, /bai/<mã>/<bay>) và panel ô.
// Repo chưa có unit test frontend, nên hàm thuần của src/features/yard-block (tên đọc bay và ô,
// dựng lưới, chốt container lơ lửng/trùng ô) được phủ ở đây.
//
// - Số liệu bãi của CSDL dev và CI khác nhau, nên các trạng thái kiểm bằng
//   GET /api/yard/blocks/{code} và GET /api/yard/blocks/{code}/bays/{bay} giả (page.route) với dữ
//   liệu cố định, hình dạng như bãi mẫu (block 6 row × 75 bay × 4 tier, số container đúng chữ số
//   kiểm tra, mã chủ sở hữu giả lập).
// - Một test đi tới API thật, không giả: dải bay và mặt cắt của bay có container e2e cố định
//   (`manage.py seed_e2e_containers`) khớp số liệu máy chủ trả, kể cả ô có container.
//
// Các test trong file chạy nối tiếp. Mỗi vai trò đăng nhập một lần (`sessionOf`). Chữ giao diện
// đọc từ file dịch.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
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
    alertKinds: LabelMap
  }
}
const yb = common.yardBlock

type RoleKey = 'GATE' | 'DISPATCHER_ADMIN' | 'MANAGER'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bai' },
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
  position: { cause: string; occurred_at: string; suggestion_source: string | null } | null
}

const SEEDED_AT = '2026-11-25T03:15:00Z'

function occupied(row: number, tier: number, box: ContainerJson, bay = 31, block = 'F5'): CellJson {
  return {
    slot: { block_code: block, bay, row, tier, code: `${block}-${bay}-${row}-${tier}` },
    kind: 'OCCUPIED',
    container: box,
    holder_order_id: null,
    position: { cause: 'SEED', occurred_at: SEEDED_AT, suggestion_source: null },
  }
}

function reserved(row: number, tier: number, order: number, bay = 31, block = 'F5'): CellJson {
  return {
    slot: { block_code: block, bay, row, tier, code: `${block}-${bay}-${row}-${tier}` },
    kind: 'RESERVED',
    container: null,
    holder_order_id: order,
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
  await expect(details.getByRole('button')).toHaveCount(0)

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

test('ô trống và ô giữ chỗ: panel "Ô trống" / "Ô giữ chỗ cho lệnh #7"; ô giữ chỗ gạch chéo, viền đứt; `?o` sai dạng hay ngoài lưới bị bỏ qua', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page, (code, bay) => (bay === undefined ? { json: blockJson(code) } : { json: bayJson(sampleCells({ empty: ['4-4'] })) }))
  await page.goto('/bai/F5/31?o=4-4')

  await expect(cell(page, 4, 4)).toHaveText('Trống')
  await expect(cell(page, 4, 4)).toHaveAccessibleName('F5-31-4-4, Trống, đang chọn')
  await expect(panel(page).locator('[data-slot="panel-state"]')).toHaveText(yb.panel.empty)

  await cell(page, 6, 4).click()
  await expect(panel(page).locator('[data-slot="panel-state"]')).toHaveText(fill(yb.panel.reserved, { id: 7 }))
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
    { ...reserved(2, 2, 0), holder_order_id: null },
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
  await expect(details.locator('[data-slot="panel-state"]')).toHaveText(fill(yb.panel.reserved, { id: 9 }))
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

test('quyền: GATE mở /bai/F5/31 và /bai/F5 thì X1 "không có quyền", không gọi API; Quản lý xem được, không có nút ghi', async ({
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

test('API thật (không giả): block của container e2e có đủ bay, tên đọc khớp GET /api/yard/blocks/{code}; mặt cắt bay đó khớp GET …/bays/{bay} và có container e2e ở đúng ô', async ({
  browser,
}) => {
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
              ? `${cellCode}, Giữ chỗ`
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
})
