import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page, type Request } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 2.1 phần B: D9 · Cấu hình bãi (/quan-tri/cau-hinh-bai), trang sửa một block
// (/quan-tri/cau-hinh-bai/<mã>), xem trước layout, nhãn S3 của nhật ký block. Repo chưa có unit
// test frontend, nên luật kiểm ở máy khách (rules.ts) được phủ ở đây.
//
// - Nạp, nạp trùng, lỗi tải, sai luật, sửa trùng lúc, chưa có block: API giả bằng page.route
//   (CSDL dev và CI khác nhau: CI là CSDL mới).
// - Sửa và nhật ký: đi tới máy chủ thật trên một block riêng của từng test, đọc bố cục trước
//   khi sửa và trả block về bố cục cũ khi xong (cả khi test fail). Các test trong file chạy nối
//   tiếp; không file e2e nào khác ghi block.
// - beforeAll nạp cấu hình mặc định qua API (200, hoặc 409 khi bãi đã có block) để CI có block.
//
// Mỗi vai trò đăng nhập một lần (beforeAll), các test dùng lại phiên đó. Chữ giao diện đọc từ
// file dịch; câu lỗi do máy chủ soạn (mis/catalog/rules/layout.py, mis/common/errors.py) ghi
// thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  app: { documentTitle: string }
  form: { required: string }
  login: { username: string; password: string; submit: string }
  reasonField: { label: string }
  shell: { mainNav: string; screens: LabelMap; groups: { 'bao-cao': string; 'quan-tri': string } }
  x1: { forbidden: { heading: string }; notFound: { heading: string } }
  errors: { server: string; network: string }
  admin: { subnav: string }
  audit: {
    tableLabel: string
    actions: LabelMap
    objectTypes: LabelMap
    fields: LabelMap
    filters: { group: string; object: string }
  }
  blocks: {
    directions: Record<Direction, string>
    zones: Record<Zone, string>
    tableLabel: string
    columns: LabelMap
    editLabel: string
    loadDefaults: string
    hasBlocks: string
    loadDefaultsFailed: string
    empty: string
    emptyReadOnly: string
    loading: string
    error: string
    retry: string
    toast: { loaded: string; saved: string }
    preview: { heading: string; berth: string; gate: string; sideF: string; sideH: string; zone: string }
    form: {
      heading: string
      code: string
      rows: string
      bays: string
      tiers: string
      tierLimit: string
      direction: string
      specialZone: string
      reeferPlugs: string
      reeferPlugsHint: string
      reeferOnly: string
      submit: string
      cancel: string
      summary: string
      reload: string
      loadError: string
      notFound: string
      backToList: string
      errors: LabelMap
    }
  }
}
const screens = common.shell.screens
const blocks = common.blocks
const form = blocks.form

type RoleKey = 'CUSTOMER' | 'GATE' | 'RTG_OPERATOR' | 'DISPATCHER_ADMIN' | 'MANAGER'
type Direction = 'EXPORT' | 'IMPORT' | 'EMPTY'
type Zone = 'NONE' | 'REEFER' | 'DG'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich' },
  // Đăng nhập ở cỡ máy tính: GATE từ 1024px vào G6 (story 3.5 phần B).
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
  RTG_OPERATOR: { username: 'e2e-rtg', home: '/cabin' },
}
const OTHER_ROLES: readonly RoleKey[] = ['GATE', 'RTG_OPERATOR', 'CUSTOMER']

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const LIST_URL = /\/quan-tri\/cau-hinh-bai$/
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

// Câu của máy chủ.
const HAS_BLOCKS_MESSAGE = 'Bãi đã có block. Sửa từng block thay vì nạp lại.'
const STALE_MESSAGE = 'Dữ liệu vừa được người khác sửa. Tải lại rồi thử lại.'
const VALIDATION_MESSAGE = 'Dữ liệu chưa hợp lệ. Kiểm lại các ô được đánh dấu.'

const F_CODES = Array.from({ length: 12 }, (_, index) => `F${index + 1}`)
const H_CODES = Array.from({ length: 12 }, (_, index) => `H${index + 1}`)
const CODES = [...F_CODES, ...H_CODES]

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Dữ liệu
// ---------------------------------------------------------------------------------------

interface BlockJson {
  code: string
  rows: number
  bays: number
  tiers: number
  tier_limit: number
  direction: Direction
  special_zone: Zone
  reefer_plugs: number
  layout_version: number
  is_code_locked: boolean
}

/** Loại khu mặc định theo bảng của epic 2 (mis/catalog/default_blocks.json). */
function defaultKind(code: string): Pick<BlockJson, 'direction' | 'special_zone' | 'reefer_plugs'> {
  const side = code[0]
  const number = Number(code.slice(1))
  if (number <= 6) return { direction: 'EXPORT', special_zone: 'NONE', reefer_plugs: 0 }
  if (number <= 9) return { direction: 'IMPORT', special_zone: 'NONE', reefer_plugs: 0 }
  if (number === 10) return { direction: side === 'F' ? 'EXPORT' : 'IMPORT', special_zone: 'DG', reefer_plugs: 0 }
  if (side === 'F') return { direction: 'EMPTY', special_zone: 'NONE', reefer_plugs: 0 }
  return { direction: number === 11 ? 'EXPORT' : 'IMPORT', special_zone: 'REEFER', reefer_plugs: 150 }
}

/** 24 block giả 6 row × 75 bay × 4 tier (bố cục trước 19/12/2026, không đọc cấu hình mặc định), cùng dạng BlockOut. */
function defaultBlocks(patch: Partial<Record<string, Partial<BlockJson>>> = {}): BlockJson[] {
  return CODES.map((code) => ({
    code,
    rows: 6,
    bays: 75,
    tiers: 4,
    tier_limit: 4,
    ...defaultKind(code),
    layout_version: 1,
    is_code_locked: false,
    ...patch[code],
  }))
}

function listJson(items: readonly BlockJson[]) {
  return { items, count: items.length }
}

function isListRequest(url: URL): boolean {
  return url.pathname === '/api/blocks'
}

function isBlocksApi(request: Request): boolean {
  return new URL(request.url()).pathname.startsWith('/api/blocks')
}

/** GET /api/blocks giả. */
async function mockList(page: Page, respond: () => Promise<{ status?: number; json: unknown }> | { status?: number; json: unknown }) {
  await page.route(isListRequest, async (route) => {
    if (route.request().method() !== 'GET') return route.continue()
    const answer = await respond()
    return route.fulfill({ status: answer.status ?? 200, json: answer.json })
  })
}

function deferred() {
  let resolve: () => void = () => {}
  const promise = new Promise<void>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

function idempotencyKeyOf(request: Request): string {
  return request.headers()['idempotency-key'] ?? ''
}

/** Số nguyên theo vi-VN như giao diện (1.800). */
function formatInteger(value: number): string {
  return new Intl.NumberFormat('vi-VN').format(value)
}

const NOT_AUTHENTICATED = { code: 'NOT_AUTHENTICATED', message: 'Bạn chưa đăng nhập.', fields: {} }

/** Sau khi `armed()` đúng, GET /api/me (route guard) trả 401 như phiên đã mất; `gate` giữ phản
 *  hồi lại để màn cũ còn hiện trong lúc kiểm. */
async function mockSessionGone(page: Page, armed: () => boolean, gate?: Promise<void>) {
  await page.route('**/api/me', async (route) => {
    if (!armed()) return route.continue()
    if (gate) await gate
    return route.fulfill({ status: 401, json: NOT_AUTHENTICATED })
  })
}

// ---------------------------------------------------------------------------------------
// API thật (đọc, sửa, nạp) với phiên và token CSRF của context
// ---------------------------------------------------------------------------------------

async function csrfHeaders(context: BrowserContext): Promise<Record<string, string>> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  return { 'X-CSRFToken': token! }
}

async function readBlock(context: BrowserContext, code: string): Promise<BlockJson> {
  const response = await context.request.get('/api/blocks')
  expect(response.status(), 'GET /api/blocks').toBe(200)
  const block = ((await response.json()) as { items: BlockJson[] }).items.find((item) => item.code === code)
  expect(block, `block ${code} (beforeAll chưa nạp được cấu hình mặc định?)`).toBeDefined()
  return block!
}

/** Trả block về bố cục `original` (gửi kèm version hiện tại). */
async function restoreBlock(context: BrowserContext, original: BlockJson) {
  const current = await readBlock(context, original.code)
  const response = await context.request.patch(`/api/blocks/${original.code}`, {
    headers: await csrfHeaders(context),
    data: {
      layout_version: current.layout_version,
      rows: original.rows,
      bays: original.bays,
      tiers: original.tiers,
      tier_limit: original.tier_limit,
      direction: original.direction,
      special_zone: original.special_zone,
      reefer_plugs: original.reefer_plugs,
    },
  })
  expect(response.status(), `trả block ${original.code} về bố cục cũ: ${await response.text()}`).toBe(200)
}

// ---------------------------------------------------------------------------------------
// Tiện ích trang
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function openAs(browser: Browser, role: RoleKey, viewport = DESKTOP) {
  const saved = cookies.get(role)
  expect(saved, `chưa có phiên của ${role}`).toBeDefined()
  const context = await browser.newContext({ viewport, storageState: { cookies: saved!, origins: [] } })
  return { context, page: await context.newPage() }
}

async function login(page: Page, username: string, password: string, role?: string) {
  await page.goto(loginPath(role))
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(password)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const adminNavLink = (page: Page) => mainNav(page).getByRole('link', { name: common.shell.groups['quan-tri'], exact: true })
const subnav = (page: Page) => page.getByRole('navigation', { name: common.admin.subnav })
const table = (page: Page) => page.getByRole('region', { name: blocks.tableLabel })
const bodyRows = (page: Page) => table(page).locator('tbody tr')
const rowOf = (page: Page, code: string) =>
  bodyRows(page).filter({ has: page.locator('td:first-child', { hasText: new RegExp(`^${code}$`) }) })
const editLink = (page: Page, code: string) =>
  page.getByRole('link', { name: fill(blocks.editLabel, { code }), exact: true })
const anyEditLink = (page: Page) => page.getByRole('link', { name: new RegExp(`^${fill(blocks.editLabel, { code: '' })}`) })
const loadButton = (page: Page) => page.getByRole('button', { name: blocks.loadDefaults, exact: true })
/** Ô bắt buộc theo nhãn ("Số row (bắt buộc)"). */
const input = (page: Page, label: string) => page.getByLabel(`${label} ${common.form.required}`, { exact: true })
const submit = (page: Page) => page.getByRole('button', { name: form.submit, exact: true })
const toast = (page: Page, text: string) => page.locator('[data-slot=toast]').filter({ hasText: text })
const preview = (page: Page) => page.locator('[data-slot=yard-preview]')
const previewCell = (page: Page, code: string) => preview(page).locator(`[data-block="${code}"]`)
const summary = (page: Page) => page.getByRole('alert')
const auditRows = (page: Page) => page.getByRole('region', { name: common.audit.tableLabel }).locator('tbody tr')

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

/** Bảng rộng hơn khung của vùng bảng bao nhiêu px (> 0: bảng bị cắt hoặc vùng đang cuộn ngang). */
async function tableOverflow(page: Page): Promise<number> {
  return page.evaluate<number>(
    "(() => { const r = document.querySelector('[data-slot=data-table]'); const t = r.querySelector('table'); return Math.max(t.offsetWidth, t.scrollWidth) - r.clientWidth })()",
  )
}

async function box(locator: Locator) {
  const rect = await locator.boundingBox()
  expect(rect, 'phần tử chưa hiện').not.toBeNull()
  return rect!
}

test.beforeAll(async ({ browser }) => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
  for (const role of Object.keys(SESSIONS) as RoleKey[]) {
    const context = await browser.newContext({ viewport: DESKTOP })
    const page = await context.newPage()
    await login(page, SESSIONS[role].username, PASSWORD, role)
    await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
    // Phiên GATE mang sẵn làn (e2e/gate-lane.ts): mở ở khung hẹp thì không bị chuyển về /chon-lan.
    if (role === 'GATE') await selectGateLane(context)
    cookies.set(role, (await context.storageState()).cookies)
    await context.close()
  }

  // CI chạy trên CSDL mới, chưa có block: nạp cấu hình mặc định qua API. Bãi đã có block (CSDL
  // dev) thì máy chủ trả 409, cũng được.
  const { context } = await openAs(browser, 'DISPATCHER_ADMIN')
  const response = await context.request.post('/api/blocks/load-defaults', {
    headers: { ...(await csrfHeaders(context)), 'Idempotency-Key': randomUUID() },
  })
  expect([200, 409], `nạp cấu hình mặc định: ${await response.text()}`).toContain(response.status())
  await context.close()
})

// ---------------------------------------------------------------------------------------
// I/O Matrix
// ---------------------------------------------------------------------------------------

test('mở D9: "Cấu hình bãi" là mục subnav thứ hai (sau "Tàu/chuyến", trước "Thiết bị", "Tài khoản"), bảng đủ cột 24 block, nút nạp aria-disabled kèm lý do', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto('/bai')
  await expect(adminNavLink(page)).toBeVisible()
  // "Quản trị" mở mục đầu (D4 · Tàu/chuyến, story 2.3); "Cấu hình bãi" là mục thứ hai.
  await adminNavLink(page).click()
  await expect(page).toHaveURL(/\/quan-tri\/tau-chuyen$/)
  const listRequest = page.waitForRequest((request) => isListRequest(new URL(request.url())))
  await subnav(page).getByRole('link', { name: screens['cau-hinh-bai'], exact: true }).click()
  await listRequest

  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(screens['cau-hinh-bai'])
  await expect(heading(page)).toBeFocused()
  await expect(page).toHaveTitle(fill(common.app.documentTitle, { page: screens['cau-hinh-bai'] }))
  await expect(adminNavLink(page)).toHaveAttribute('aria-current', 'page')
  const subnavItems = subnav(page).getByRole('link')
  await expect(subnavItems).toHaveText([
    screens['tau-chuyen'],
    screens.import,
    screens['cau-hinh-bai'],
    screens['thiet-bi'],
    screens['tai-khoan'],
    screens['api-key'],
  ])
  await expect(subnavItems.nth(2)).toHaveAttribute('aria-current', 'page')
  for (const index of [0, 1, 3, 4, 5]) {
    await expect(subnavItems.nth(index)).not.toHaveAttribute('aria-current', 'page')
  }

  // Bảng thật: đủ cột theo thứ tự, 24 block theo vị trí; hướng hàng, khu đặc biệt là nhãn
  // tiếng Việt (không hiện mã enum).
  await expect(table(page).getByRole('columnheader')).toHaveText(Object.values(blocks.columns))
  await expect(bodyRows(page)).toHaveCount(24)
  await expect(bodyRows(page).locator('td:first-child')).toHaveText(CODES)
  for (const code of ['EXPORT', 'IMPORT', 'EMPTY', 'NONE', 'REEFER']) {
    await expect(table(page).getByRole('cell', { name: code, exact: true })).toHaveCount(0)
  }
  await expect(editLink(page, 'F1')).toBeVisible()
  await expect(editLink(page, 'H12')).toHaveAttribute('href', '/quan-tri/cau-hinh-bai/H12')
  await expect(preview(page)).toBeVisible()

  // Bãi đã có block: nút nạp aria-disabled kèm dòng lý do; bấm không gửi gì.
  const posted: string[] = []
  page.on('request', (request) => {
    if (request.method() === 'POST' && isBlocksApi(request)) posted.push(request.url())
  })
  await expect(loadButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(loadButton(page)).toHaveAccessibleDescription(blocks.hasBlocks)
  await loadButton(page).click({ force: true })
  await expect(page).toHaveURL(LIST_URL)
  expect(posted).toEqual([])
  await context.close()
})

test('xem trước layout: "Cầu tàu" trên, "Cổng" dưới; F1 trên cùng cột trái, H12 dưới cùng cột phải; ô ghi hướng hàng và khu bằng chữ, không tô màu theo khu', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockList(page, () => ({ json: listJson(defaultBlocks()) }))
  await page.goto('/quan-tri/cau-hinh-bai')
  await expect(page.getByRole('heading', { level: 2, name: blocks.preview.heading })).toBeVisible()

  const left = preview(page).getByRole('list', { name: blocks.preview.sideF, exact: true })
  const right = preview(page).getByRole('list', { name: blocks.preview.sideH, exact: true })
  await expect(left.locator('[data-block]')).toHaveCount(12)
  await expect(right.locator('[data-block]')).toHaveCount(12)
  // Thứ tự đọc: từ cầu tàu xuống cổng.
  for (const [list, codes] of [
    [left, F_CODES],
    [right, H_CODES],
  ] as const) {
    for (const [index, code] of codes.entries()) {
      await expect(list.getByRole('listitem').nth(index)).toHaveAttribute('data-block', code)
    }
  }

  // Vị trí trên màn: cầu tàu ở trên mọi ô, cổng ở dưới mọi ô; F bên trái H; trong mỗi cột số
  // tăng dần từ trên xuống (F1/H1 sát cầu tàu).
  const berth = await box(preview(page).getByText(blocks.preview.berth, { exact: true }))
  const gate = await box(preview(page).getByText(blocks.preview.gate, { exact: true }))
  for (const codes of [F_CODES, H_CODES]) {
    let previous = berth.y + berth.height
    for (const code of codes) {
      const cell = await box(previewCell(page, code))
      expect(cell.y, `${code} nằm dưới ô trước nó`).toBeGreaterThanOrEqual(previous)
      previous = cell.y + cell.height
    }
    expect(gate.y, `cổng nằm dưới ${codes.at(-1)}`).toBeGreaterThanOrEqual(previous)
  }
  // F bên trái H; ô cùng số của hai cột thẳng hàng, cao bằng nhau (kể cả ô có khu đặc biệt).
  for (const [index, fCode] of F_CODES.entries()) {
    const f = await box(previewCell(page, fCode))
    const h = await box(previewCell(page, H_CODES[index]))
    expect(f.x + f.width, `${fCode} bên trái ${H_CODES[index]}`).toBeLessThanOrEqual(h.x)
    expect(Math.abs(f.y - h.y), `${fCode} thẳng hàng ${H_CODES[index]}`).toBeLessThan(2)
    expect(Math.abs(f.height - h.height), `${fCode} cao bằng ${H_CODES[index]}`).toBeLessThan(2)
  }

  // Chữ trong ô: mã, hướng hàng, khu đặc biệt (chỉ khi có khu).
  const zone = (value: Zone) => fill(blocks.preview.zone, { zone: blocks.zones[value] })
  await expect(previewCell(page, 'H11')).toContainText('H11')
  await expect(previewCell(page, 'H11')).toContainText(blocks.directions.EXPORT)
  await expect(previewCell(page, 'H11')).toContainText(zone('REEFER'))
  await expect(previewCell(page, 'H12')).toContainText(blocks.directions.IMPORT)
  await expect(previewCell(page, 'H12')).toContainText(zone('REEFER'))
  await expect(previewCell(page, 'F10')).toContainText(blocks.directions.EXPORT)
  await expect(previewCell(page, 'F10')).toContainText(zone('DG'))
  await expect(previewCell(page, 'H10')).toContainText(zone('DG'))
  await expect(previewCell(page, 'F11')).toContainText(blocks.directions.EMPTY)
  await expect(previewCell(page, 'F1')).toContainText(blocks.directions.EXPORT)
  await expect(previewCell(page, 'F1')).not.toContainText(blocks.zones.NONE)
  await expect(previewCell(page, 'F7')).toContainText(blocks.directions.IMPORT)

  // Không tô màu theo loại khu: mọi ô cùng nền, cùng viền với ô khu thường F1. Biểu thức dạng
  // chuỗi: tsconfig.node của e2e không có kiểu DOM.
  const styleOfF1 = (property: string) =>
    page.evaluate<string>(
      `getComputedStyle(document.querySelector('[data-slot=yard-preview] [data-block="F1"]')).${property}`,
    )
  const background = await styleOfF1('backgroundColor')
  const border = await styleOfF1('borderTopColor')
  for (const code of ['F10', 'H10', 'H11', 'H12', 'F11', 'H7']) {
    await expect(previewCell(page, code), code).toHaveCSS('background-color', background)
    await expect(previewCell(page, code), code).toHaveCSS('border-top-color', border)
  }
  await context.close()
})

test('trạng thái tải: skeleton khi tải lần đầu; lỗi tải "Không tải được cấu hình bãi." kèm "Thử lại"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = { mode: 'slow' as 'slow' | 'error' | 'ok' }
  const gate = deferred()
  await mockList(page, async () => {
    if (server.mode === 'slow') await gate.promise
    if (server.mode === 'error') return { status: 500, json: { detail: 'Internal Server Error' } }
    return { json: listJson(defaultBlocks()) }
  })
  await page.goto('/quan-tri/cau-hinh-bai')

  // Lần tải đầu: skeleton đúng hình bảng, chữ trạng thái; chưa biết bãi có block chưa nên nút
  // nạp chưa bấm được.
  await expect(table(page)).toHaveAttribute('aria-busy', 'true')
  await expect(table(page).locator('[data-slot=skeleton-row]')).toHaveCount(8)
  await expect(page.getByRole('status').filter({ hasText: blocks.loading })).toBeVisible()
  await expect(loadButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(loadButton(page)).toHaveAccessibleDescription(blocks.loading)
  gate.resolve()
  await expect(bodyRows(page)).toHaveCount(24)
  await expect(table(page)).not.toHaveAttribute('aria-busy', 'true')

  // Lỗi tải: thông điệp thay bảng, kèm "Thử lại"; thử lại được thì focus về vùng bảng.
  server.mode = 'error'
  await page.reload()
  const alert = page.getByRole('alert').filter({ hasText: blocks.error })
  await expect(alert).toBeVisible()
  await expect(alert).toContainText(common.errors.server)
  await expect(table(page)).toHaveCount(0)
  await expect(preview(page)).toHaveCount(0)
  // Nút nạp chờ danh sách: lý do là thông báo lỗi tải (không gồm nút "Thử lại").
  await expect(loadButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(loadButton(page)).toHaveAccessibleDescription(`${blocks.error} ${common.errors.server}`)
  server.mode = 'ok'
  await alert.getByRole('button', { name: blocks.retry, exact: true }).click()
  await expect(bodyRows(page)).toHaveCount(24)
  await expect(alert).toHaveCount(0)
  await expect(table(page)).toBeFocused()
  await context.close()
})

test('nạp: chưa có block thì "Bãi chưa có block nào." và nút chính; mỗi lần bấm một key; lỗi mạng, 5xx: "Thử lại" gửi lại cùng key; nạp xong có bảng, xem trước, toast', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let loaded = false
  await mockList(page, () => ({ json: listJson(loaded ? defaultBlocks() : []) }))
  const keys: string[] = []
  const replies: ('error' | 'network' | 'ok')[] = ['error', 'network', 'ok']
  await page.route('**/api/blocks/load-defaults', async (route) => {
    keys.push(idempotencyKeyOf(route.request()))
    const reply = replies.shift()
    if (reply === 'error') return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
    if (reply === 'network') return route.abort('connectionreset')
    loaded = true
    return route.fulfill({ json: listJson(defaultBlocks()) })
  })
  await page.goto('/quan-tri/cau-hinh-bai')

  await expect(page.getByText(blocks.empty, { exact: true })).toBeVisible()
  await expect(table(page)).toHaveCount(0)
  await expect(preview(page)).toHaveCount(0)
  const button = loadButton(page)
  await expect(button).not.toHaveAttribute('aria-disabled', 'true')
  await expect(page.getByText(blocks.hasBlocks)).toHaveCount(0)

  // Lần bấm thứ nhất: máy chủ lỗi 500.
  await button.click()
  const alert = page.getByRole('alert').filter({ hasText: blocks.loadDefaultsFailed })
  await expect(alert).toContainText(common.errors.server)
  const retry = alert.getByRole('button', { name: blocks.retry, exact: true })
  await expect(retry).toBeVisible()

  // Bấm lại nút chính là một lần bấm mới: key mới. Lần này mất mạng.
  await button.click()
  await expect(alert).toContainText(common.errors.network)
  expect(keys).toHaveLength(2)
  expect(keys[1]).not.toBe(keys[0])

  // "Thử lại": gửi lại đúng key của lần vừa lỗi; lần này máy chủ nạp xong.
  await retry.click()
  await expect(toast(page, 'Đã nạp 24 block mặc định.')).toBeVisible()
  expect(keys).toHaveLength(3)
  expect(keys[2]).toBe(keys[1])
  for (const key of keys) expect(key).toMatch(UUID)
  await expect(bodyRows(page)).toHaveCount(24)
  await expect(preview(page)).toBeVisible()
  await expect(page.getByText(blocks.empty, { exact: true })).toHaveCount(0)
  await expect(alert).toHaveCount(0)
  await expect(button).toHaveAttribute('aria-disabled', 'true')
  await expect(button).toHaveAccessibleDescription(blocks.hasBlocks)
  await expect(button).toBeFocused()

  // Lỗi mạng hay 5xx mà máy chủ thật ra đã nạp xong (mất phản hồi): danh sách tự nạp lại ra 24
  // block, người dùng không phải bấm gì; không còn dòng lỗi, không có "Thử lại".
  for (const failure of ['error', 'network'] as const) {
    const other = await context.newPage()
    let done = false
    let reads = 0
    await mockList(other, () => {
      reads += 1
      return { json: listJson(done ? defaultBlocks() : []) }
    })
    await other.route('**/api/blocks/load-defaults', (route) => {
      done = true
      return failure === 'error'
        ? route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
        : route.abort('connectionreset')
    })
    await other.goto('/quan-tri/cau-hinh-bai')
    await expect(other.getByText(blocks.empty, { exact: true })).toBeVisible()
    await loadButton(other).click()
    await expect(bodyRows(other), failure).toHaveCount(24)
    expect(reads, failure).toBeGreaterThanOrEqual(2)
    await expect(other.getByRole('alert'), failure).toHaveCount(0)
    await expect(other.getByRole('button', { name: blocks.retry, exact: true }), failure).toHaveCount(0)
    await expect(loadButton(other)).toHaveAccessibleDescription(blocks.hasBlocks)
    await other.close()
  }
  await context.close()
})

test('nạp trùng: người khác vừa nạp (409) thì hiện câu của máy chủ và nạp lại danh sách', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let loaded = false
  let listReads = 0
  await mockList(page, () => {
    listReads += 1
    return { json: listJson(loaded ? defaultBlocks() : []) }
  })
  await page.route('**/api/blocks/load-defaults', (route) => {
    loaded = true
    return route.fulfill({ status: 409, json: { code: 'INVALID_TRANSITION', message: HAS_BLOCKS_MESSAGE, fields: {} } })
  })
  await page.goto('/quan-tri/cau-hinh-bai')
  await expect(page.getByText(blocks.empty, { exact: true })).toBeVisible()
  const readsBefore = listReads

  await loadButton(page).click()
  const alert = page.getByRole('alert').filter({ hasText: HAS_BLOCKS_MESSAGE })
  await expect(alert).toBeVisible()
  await expect(alert.getByRole('button')).toHaveCount(0)
  // Danh sách nạp lại: bảng và xem trước của bãi người khác vừa nạp.
  await expect(bodyRows(page)).toHaveCount(24)
  expect(listReads).toBeGreaterThan(readsBefore)
  await expect(preview(page)).toBeVisible()
  await expect(loadButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(loadButton(page)).toHaveAccessibleDescription(blocks.hasBlocks)
  await expect(page.locator('[data-slot=toast]')).toHaveCount(0)
  await context.close()
})

test('sửa: đổi giới hạn tier rồi lưu thì về D9, toast, dòng hiện giá trị mới; PATCH gửi layout_version và chỉ trường đã đổi', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const original = await readBlock(context, 'F3')
  const newLimit = original.tier_limit === original.tiers ? original.tiers - 1 : original.tiers
  try {
    await page.goto('/quan-tri/cau-hinh-bai')
    await editLink(page, 'F3').click()
    await expect(page).toHaveURL(/\/quan-tri\/cau-hinh-bai\/F3$/)
    const editHeading = fill(form.heading, { code: 'F3' })
    await expect(heading(page)).toHaveText(editHeading)
    await expect(heading(page)).toBeFocused()
    // Trang con: mục menu "Quản trị" và mục subnav "Cấu hình bãi" vẫn đang chọn.
    await expect(adminNavLink(page)).toHaveAttribute('aria-current', 'page')
    await expect(subnav(page).getByRole('link', { name: screens['cau-hinh-bai'] })).toHaveAttribute('aria-current', 'page')

    // Form một cột: mã chỉ đọc đứng đầu, rồi bảy ô theo thứ tự; không có ô lý do.
    const formRegion = page.getByRole('form', { name: editHeading })
    const fields = formRegion.locator('input, select')
    const ids = ['block-ma', 'block-so-row', 'block-so-bay', 'block-so-tier', 'block-gioi-han-tier', 'block-huong-hang', 'block-khu-dac-biet', 'block-so-o-reefer']
    await expect(fields).toHaveCount(ids.length)
    for (const [index, id] of ids.entries()) await expect(fields.nth(index)).toHaveAttribute('id', id)
    const code = formRegion.getByLabel(form.code, { exact: true })
    await expect(code).toHaveValue('F3')
    await expect(code).toHaveAttribute('readonly', '')
    await expect(input(page, form.rows)).toHaveValue(String(original.rows))
    await expect(input(page, form.rows)).toHaveAttribute('inputmode', 'numeric')
    await expect(input(page, form.bays)).toHaveValue(String(original.bays))
    await expect(input(page, form.tiers)).toHaveValue(String(original.tiers))
    await expect(input(page, form.tierLimit)).toHaveValue(String(original.tier_limit))
    await expect(input(page, form.direction)).toHaveValue(original.direction)
    await expect(input(page, form.specialZone)).toHaveValue(original.special_zone)
    await expect(input(page, form.reeferPlugs)).toHaveValue(String(original.reefer_plugs))
    // Lựa chọn hiện nhãn tiếng Việt.
    await expect(input(page, form.direction).locator('option')).toHaveText(Object.values(blocks.directions))
    await expect(input(page, form.specialZone).locator('option')).toHaveText(Object.values(blocks.zones))
    await expect(formRegion.getByLabel(common.reasonField.label)).toHaveCount(0)

    await input(page, form.tierLimit).fill(String(newLimit))
    const patch = page.waitForRequest((request) => request.method() === 'PATCH' && request.url().endsWith('/api/blocks/F3'))
    await submit(page).click()
    expect((await patch).postDataJSON()).toEqual({ layout_version: original.layout_version, tier_limit: newLimit })

    await expect(page).toHaveURL(LIST_URL)
    await expect(heading(page)).toHaveText(screens['cau-hinh-bai'])
    await expect(toast(page, fill(blocks.toast.saved, { code: 'F3' }))).toBeVisible()
    await expect(rowOf(page, 'F3').locator('td').nth(4)).toHaveText(String(newLimit))
  } finally {
    await restoreBlock(context, original)
    await context.close()
  }
})

test('sai luật: ô trống, ngoài 1–99, giới hạn tier lớn hơn tier: lỗi dưới đúng ô, không gửi; khu khác Reefer thì số ổ về 0 và aria-disabled; 422 fields của máy chủ hiện đúng ô; "Hủy" về D9', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const serverTierLimit = 'Giới hạn tier phải từ 1 đến số tier (2).'
  await mockList(page, () => ({ json: listJson(defaultBlocks({ H11: { layout_version: 5 } })) }))
  const patches: unknown[] = []
  await page.route('**/api/blocks/H11', async (route) => {
    if (route.request().method() !== 'PATCH') return route.continue()
    patches.push(route.request().postDataJSON())
    return route.fulfill({
      status: 422,
      json: { code: 'VALIDATION_ERROR', message: VALIDATION_MESSAGE, fields: { tier_limit: [serverTierLimit] } },
    })
  })
  await page.goto('/quan-tri/cau-hinh-bai/H11')
  const rows = input(page, form.rows)
  const bays = input(page, form.bays)
  const tierLimit = input(page, form.tierLimit)
  const zone = input(page, form.specialZone)
  const plugs = input(page, form.reeferPlugs)
  await expect(plugs).toHaveValue('150')
  await expect(plugs).toHaveAccessibleDescription(fill(form.reeferPlugsHint, { max: '1.800' }))

  // Kiểm khi rời ô: lỗi ngay dưới đúng ô.
  await rows.fill('')
  await rows.blur()
  await expect(rows).toHaveAttribute('aria-invalid', 'true')
  await expect(rows).toHaveAccessibleDescription(form.errors.rowsRequired)
  await bays.fill('100')
  await bays.blur()
  await expect(bays).toHaveAccessibleDescription(form.errors.dimensionRange)
  // Giới hạn tier không phải số nguyên (số tier vẫn hợp lệ): "Nhập số nguyên.".
  for (const value of ['abc', '1,5']) {
    await tierLimit.fill(value)
    await tierLimit.blur()
    await expect(tierLimit, value).toHaveAccessibleDescription(form.errors.notInteger)
  }
  await tierLimit.fill('5')
  await tierLimit.blur()
  await expect(tierLimit).toHaveAccessibleDescription(fill(form.errors.tierLimitRange, { tiers: 4 }))

  // Gửi: dòng tổng ở đầu form nhận focus, có link tới từng ô lỗi; không gửi gì.
  await submit(page).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toContainText(form.summary)
  await expect(summary(page).getByRole('link')).toHaveText([form.rows, form.bays, form.tierLimit])
  await summary(page).getByRole('link', { name: form.bays, exact: true }).click()
  await expect(bays).toBeFocused()
  expect(patches).toEqual([])

  // Số ổ cắm reefer: không âm, là số nguyên, không quá row × bay × giới hạn tier.
  await rows.fill('6')
  await rows.blur()
  await bays.fill('75')
  await bays.blur()
  await tierLimit.fill('4')
  await tierLimit.blur()
  for (const [value, message] of [
    ['2000', fill(form.errors.reeferPlugsRange, { max: '1.800' })],
    ['-1', form.errors.reeferPlugsNegative],
    ['1,5', form.errors.notInteger],
    ['', form.errors.reeferPlugsRequired],
  ] as const) {
    await plugs.fill(value)
    await plugs.blur()
    await expect(plugs, value).toHaveAccessibleDescription(message)
  }
  await plugs.fill('120')
  await plugs.blur()
  await expect(plugs).not.toHaveAttribute('aria-invalid', 'true')

  // Khu đặc biệt khác Reefer: số ổ tự về 0, aria-disabled kèm lý do, không gõ được; đổi lại
  // Reefer thì trả số đang có trước đó.
  await zone.selectOption('DG')
  await expect(plugs).toHaveValue('0')
  await expect(plugs).toHaveAttribute('aria-disabled', 'true')
  await expect(plugs).toHaveAccessibleDescription(form.reeferOnly)
  await plugs.focus()
  await page.keyboard.type('5')
  await expect(plugs).toHaveValue('0')
  await zone.selectOption('REEFER')
  await expect(plugs).toHaveValue('120')
  await expect(plugs).not.toHaveAttribute('aria-disabled', 'true')
  await zone.selectOption('NONE')
  await expect(plugs).toHaveValue('0')

  // Gửi hợp lệ; máy chủ trả 422 theo trường: lỗi dưới đúng ô, dữ liệu giữ nguyên.
  await tierLimit.fill('3')
  await submit(page).click()
  await expect(tierLimit).toHaveAccessibleDescription(serverTierLimit)
  await expect(summary(page)).toBeFocused()
  await expect(summary(page).getByRole('link')).toHaveText([form.tierLimit])
  expect(patches).toEqual([{ layout_version: 5, tier_limit: 3, special_zone: 'NONE', reefer_plugs: 0 }])
  await expect(zone).toHaveValue('NONE')

  // "Hủy" về D9, không gửi thêm.
  await page.getByRole('button', { name: form.cancel, exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
  expect(patches).toHaveLength(1)
  await context.close()
})

test('sửa trùng lúc: layout_version cũ thì câu của máy chủ ở đầu form kèm "Tải lại"; tải lại thì form theo bản mới, lưu gửi version mới', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = { version: 7, tierLimit: 4 }
  const current = () => defaultBlocks({ H3: { layout_version: server.version, tier_limit: server.tierLimit } })
  await mockList(page, () => ({ json: listJson(current()) }))
  const patches: { layout_version: number }[] = []
  await page.route('**/api/blocks/H3', async (route) => {
    if (route.request().method() !== 'PATCH') return route.continue()
    const body = route.request().postDataJSON() as { layout_version: number; rows?: number }
    patches.push(body)
    if (body.layout_version !== server.version) {
      return route.fulfill({ status: 409, json: { code: 'STALE_VERSION', message: STALE_MESSAGE, fields: {} } })
    }
    server.version += 1
    const block = current().find((item) => item.code === 'H3')!
    return route.fulfill({ json: { ...block, rows: body.rows ?? block.rows } })
  })
  await page.goto('/quan-tri/cau-hinh-bai/H3')
  await expect(input(page, form.tierLimit)).toHaveValue('4')

  // Người khác vừa sửa block: máy chủ đã sang version 8, giới hạn tier 3.
  server.version = 8
  server.tierLimit = 3
  await input(page, form.rows).fill('5')
  await submit(page).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toContainText(STALE_MESSAGE)
  await expect(input(page, form.rows)).toHaveValue('5')
  expect(patches).toEqual([{ layout_version: 7, rows: 5 }])

  // "Tải lại": form dựng lại theo bản mới (bỏ thay đổi đang nhập), focus vào ô đầu.
  await summary(page).getByRole('button', { name: form.reload, exact: true }).click()
  await expect(input(page, form.tierLimit)).toHaveValue('3')
  await expect(input(page, form.rows)).toHaveValue('6')
  await expect(input(page, form.rows)).toBeFocused()
  await expect(summary(page)).toHaveCount(0)
  // "Tải lại" chỉ đọc lại, không gửi form.
  expect(patches).toHaveLength(1)

  await input(page, form.rows).fill('5')
  await submit(page).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(toast(page, fill(blocks.toast.saved, { code: 'H3' }))).toBeVisible()
  expect(patches[1]).toEqual({ layout_version: 8, rows: 5 })
  await context.close()
})

test('mã sai: /quan-tri/cau-hinh-bai/X9 (và f1, F0, F13, H01) thấy X1 "không tìm thấy", không gọi API block', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const seen: string[] = []
  page.on('request', (request) => {
    if (isBlocksApi(request)) seen.push(request.url())
  })
  for (const code of ['X9', 'f1', 'F0', 'F13', 'H01']) {
    await page.goto(`/quan-tri/cau-hinh-bai/${code}`)
    await expect(heading(page), code).toHaveText(common.x1.notFound.heading)
    await expect(page).toHaveURL(new RegExp(`/quan-tri/cau-hinh-bai/${code}$`))
    await expect(page.getByRole('form')).toHaveCount(0)
  }
  await page.waitForLoadState('networkidle')
  expect(seen).toEqual([])
  await context.close()
})

test('chưa có block: mở trang sửa của F1 thì báo không tìm thấy, link về D9', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockList(page, () => ({ json: listJson([]) }))
  await page.goto('/quan-tri/cau-hinh-bai/F1')
  await expect(heading(page)).toHaveText(fill(form.heading, { code: 'F1' }))
  await expect(page.getByText(fill(form.notFound, { code: 'F1' }), { exact: true })).toBeVisible()
  await expect(page.getByRole('form')).toHaveCount(0)
  await page.getByRole('link', { name: form.backToList, exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(page.getByText(blocks.empty, { exact: true })).toBeVisible()
  await context.close()
})

test('Quản lý: có mục "Quản trị", D9 chỉ xem (không nút nạp, không "Sửa"); trang sửa thấy X1, không gọi API; API sửa 403', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await page.goto(SESSIONS.MANAGER.home)
  await expect(mainNav(page).getByRole('link')).toHaveText([
    screens.bai,
    screens['hang-doi'],
    screens['luot-xe-cong'],
    screens.container,
    common.shell.groups['bao-cao'],
    screens['nhat-ky'],
    common.shell.groups['quan-tri'],
  ])
  // "Quản trị" (và /quan-tri) mở mục đầu D4 · Tàu/chuyến (story 2.3); "Cấu hình bãi" là mục thứ hai.
  await adminNavLink(page).click()
  await expect(page).toHaveURL(/\/quan-tri\/tau-chuyen$/)
  await expect(subnav(page).getByRole('link')).toHaveText([
    screens['tau-chuyen'],
    screens['cau-hinh-bai'],
    screens['thiet-bi'],
  ])
  await subnav(page).getByRole('link', { name: screens['cau-hinh-bai'], exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(screens['cau-hinh-bai'])

  // Chỉ xem: bảng (không có cột thao tác) và xem trước; không nút nạp, không link "Sửa".
  await expect(bodyRows(page)).toHaveCount(24)
  const { actions, ...readColumns } = blocks.columns
  expect(actions).toBeTruthy()
  await expect(table(page).getByRole('columnheader')).toHaveText(Object.values(readColumns))
  await expect(preview(page)).toBeVisible()
  await expect(anyEditLink(page)).toHaveCount(0)
  await expect(page.getByRole('button', { name: blocks.loadDefaults })).toHaveCount(0)
  await expect(page.getByText(blocks.hasBlocks)).toHaveCount(0)

  // Mở thẳng trang sửa: X1 "không có quyền", không gọi API block.
  const seen: string[] = []
  const onRequest = (request: Request) => {
    if (isBlocksApi(request)) seen.push(request.url())
  }
  page.on('request', onRequest)
  for (const code of ['F1', 'X9']) {
    await page.goto(`/quan-tri/cau-hinh-bai/${code}`)
    await expect(heading(page), code).toHaveText(common.x1.forbidden.heading)
  }
  await page.waitForLoadState('networkidle')
  page.off('request', onRequest)
  expect(seen).toEqual([])
  const patch = await page.request.patch('/api/blocks/F1', { headers: await csrfHeaders(context), data: { layout_version: 1 } })
  expect(patch.status()).toBe(403)

  // Chưa có block: câu riêng cho người chỉ xem, không có nút.
  await mockList(page, () => ({ json: listJson([]) }))
  await page.goto('/quan-tri/cau-hinh-bai')
  await expect(page.getByText(blocks.emptyReadOnly, { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: blocks.loadDefaults })).toHaveCount(0)
  await context.close()
})

test('vai trò khác (Cổng, Lái RTG, Khách hàng): D9 và trang sửa thấy X1, không có mục "Quản trị", không gọi API block; API thật 403', async ({
  browser,
}) => {
  for (const role of OTHER_ROLES) {
    const { context, page } = await openAs(browser, role)
    const seen: string[] = []
    page.on('request', (request) => {
      if (isBlocksApi(request)) seen.push(request.url())
    })
    for (const path of ['/quan-tri', '/quan-tri/cau-hinh-bai', '/quan-tri/cau-hinh-bai/F1']) {
      await page.goto(path)
      await expect(heading(page), `${role} ${path}`).toHaveText(common.x1.forbidden.heading)
      await expect(page).toHaveURL(new RegExp(`${path}$`))
      await expect(page.getByRole('link', { name: common.shell.groups['quan-tri'], exact: true })).toHaveCount(0)
    }
    await page.waitForLoadState('networkidle')
    expect(seen, role).toEqual([])
    expect((await page.request.get('/api/blocks')).status(), role).toBe(403)
    await context.close()
  }
})

test('S3: lưu một block thì nhật ký có "Sửa bố cục block", đối tượng "Block", nhãn trường và giá trị tiếng Việt', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const original = await readBlock(context, 'H5')
  const direction: Direction = original.direction === 'EMPTY' ? 'IMPORT' : 'EMPTY'
  const zone: Zone = original.special_zone === 'DG' ? 'NONE' : 'DG'
  try {
    await page.goto('/quan-tri/cau-hinh-bai/H5')
    await input(page, form.direction).selectOption(direction)
    await input(page, form.specialZone).selectOption(zone)
    await submit(page).click()
    await expect(toast(page, fill(blocks.toast.saved, { code: 'H5' }))).toBeVisible()

    // Lọc qua chip "Đối tượng": có lựa chọn "Block", gửi object_type=Block.
    await page.goto('/nhat-ky')
    const filters = page.getByRole('group', { name: common.audit.filters.group })
    await filters.getByRole('button', { name: common.audit.filters.object, exact: true }).click()
    const filtered = page.waitForRequest((request) => {
      const url = new URL(request.url())
      return url.pathname === '/api/audit-entries' && url.searchParams.get('object_type') === 'Block'
    })
    await page
      .getByRole('dialog', { name: common.audit.filters.object })
      .getByRole('button', { name: common.audit.objectTypes.Block, exact: true })
      .click()
    await filtered
    await expect(page).toHaveURL(/loai-doi-tuong=Block/)

    // Mới nhất trước: dòng đầu của Block H5 là lần lưu vừa rồi.
    const row = auditRows(page).filter({ hasText: 'Block H5' }).first()
    await expect(row.locator('td').nth(2)).toHaveText(common.audit.actions.BLOCK_UPDATE)
    await expect(row.locator('td').nth(3)).toContainText('Block H5')
    const fields = common.audit.fields
    const lines = row.locator('td').nth(4).getByRole('listitem')
    const expected = [
      `${fields.direction}: ${blocks.directions[original.direction]} → ${blocks.directions[direction]}`,
      `${fields.special_zone}: ${blocks.zones[original.special_zone]} → ${blocks.zones[zone]}`,
    ]
    if (original.reefer_plugs !== 0) expected.push(`${fields.reefer_plugs}: ${formatInteger(original.reefer_plugs)} → 0`)
    // Thứ tự khóa do CSDL (jsonb) quyết định: chỉ kiểm đủ dòng.
    await expect(lines).toHaveCount(expected.length)
    for (const line of expected) await expect(lines.filter({ hasText: line })).toHaveCount(1)
  } finally {
    await restoreBlock(context, original)
    await context.close()
  }
})

test('không cuộn ngang ở 390, 1024, 1280, 1440 px: D9 (bảng, xem trước) và trang sửa; từ 1024 px bảng không bị cắt', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { width: 390, height: 844 })
  await mockList(page, () => ({ json: listJson(defaultBlocks()) }))
  for (const width of [390, 1024, 1280, 1440]) {
    await page.setViewportSize({ width, height: 844 })
    await page.goto('/quan-tri/cau-hinh-bai')
    await expect(bodyRows(page)).toHaveCount(24)
    await expect(preview(page)).toBeVisible()
    expect(await horizontalOverflow(page), `D9 cuộn ngang ở ${width}px`).toBe(0)
    if (width >= 1024) {
      // Từ 1024 px vùng bảng chỉ cắt (không cuộn): bảng phải vừa khung, link "Sửa" nằm trọn
      // trong vùng bảng (hẹp nhất ở 1280 px, khi xem trước nằm cạnh bảng).
      expect(await tableOverflow(page), `bảng bị cắt ở ${width}px`).toBeLessThanOrEqual(0)
      const region = await box(table(page))
      const link = await box(editLink(page, 'H12'))
      expect(link.x + link.width, `link "Sửa" bị cắt ở ${width}px`).toBeLessThanOrEqual(region.x + region.width)
    }
    // Ô xem trước không bị cắt: cả hai cột nằm trong khung.
    const panel = await box(preview(page))
    const h1 = await box(previewCell(page, 'H1'))
    expect(h1.x + h1.width, `xem trước tràn ở ${width}px`).toBeLessThanOrEqual(panel.x + panel.width)

    await page.goto('/quan-tri/cau-hinh-bai/H11')
    await expect(input(page, form.reeferPlugs)).toHaveValue('150')
    await input(page, form.rows).fill('')
    await submit(page).click()
    await expect(summary(page)).toBeVisible()
    expect(await horizontalOverflow(page), `trang sửa cuộn ngang ở ${width}px`).toBe(0)
  }
  await context.close()
})

test('S3 (nhật ký giả): "Tạo block" hiện đủ bảy trường bố cục với nhãn tiếng Việt; hướng hàng, khu đặc biệt bằng tiếng Việt; số có dấu chấm ngăn nghìn', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const created = {
    id: 9001,
    occurred_at: '2026-11-23T03:00:00Z',
    actor_kind: 'USER',
    actor_id: 7,
    actor_label: SESSIONS.DISPATCHER_ADMIN.username,
    on_behalf_of: null,
    action: 'BLOCK_CREATE',
    object_type: 'Block',
    object_id: 23,
    object_code: 'H11',
    before: null,
    after: { rows: 6, bays: 75, tiers: 4, tier_limit: 4, direction: 'EXPORT', special_zone: 'REEFER', reefer_plugs: 1800 },
    reason: '',
    correlation_id: '3f1d2c4b-5a6e-4f70-8b91-a2b3c4d5e6f7',
  }
  await page.route('**/api/audit-entries*', (route) => route.fulfill({ json: { items: [created], next_cursor: null } }))
  await page.goto('/nhat-ky?loai-doi-tuong=Block')

  const cells = auditRows(page).first().locator('td')
  await expect(cells.nth(2)).toHaveText(common.audit.actions.BLOCK_CREATE)
  await expect(cells.nth(3)).toContainText(`${common.audit.objectTypes.Block} H11`)
  const fields = common.audit.fields
  await expect(cells.nth(4).getByRole('listitem')).toHaveText([
    `${fields.rows}: — → 6`,
    `${fields.bays}: — → 75`,
    `${fields.tiers}: — → 4`,
    `${fields.tier_limit}: — → 4`,
    `${fields.direction}: — → ${blocks.directions.EXPORT}`,
    `${fields.special_zone}: — → ${blocks.zones.REEFER}`,
    `${fields.reefer_plugs}: — → 1.800`,
  ])
  await context.close()
})

test('trang sửa lỗi tải: danh sách trả 500 thì "Không tải được block." kèm "Thử lại"; thử lại được thì form hiện ra', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let reads = 0
  await mockList(page, () => {
    reads += 1
    return reads === 1
      ? { status: 500, json: { detail: 'Internal Server Error' } }
      : { json: listJson(defaultBlocks()) }
  })
  await page.goto('/quan-tri/cau-hinh-bai/F2')
  const alert = page.getByRole('alert').filter({ hasText: form.loadError })
  await expect(alert).toContainText(common.errors.server)
  await expect(page.getByRole('form')).toHaveCount(0)
  await alert.getByRole('button', { name: blocks.retry, exact: true }).click()
  await expect(input(page, form.rows)).toHaveValue('6')
  await expect(page.getByRole('form', { name: fill(form.heading, { code: 'F2' }) })).toBeVisible()
  await expect(alert).toHaveCount(0)
  expect(reads).toBe(2)
  await context.close()
})

test('401: lưu block hay nạp mặc định nhận 401 NOT_AUTHENTICATED thì về trang đăng nhập, màn không hiện role=alert', async ({
  browser,
}) => {
  // Lưu: PATCH trả 401. Giữ trang đăng nhập chờ một lúc để kiểm form trong lúc chuyển trang.
  {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    await mockList(page, () => ({ json: listJson(defaultBlocks()) }))
    let rejected = false
    await page.route('**/api/blocks/F4', (route) => {
      if (route.request().method() !== 'PATCH') return route.continue()
      rejected = true
      return route.fulfill({ status: 401, json: NOT_AUTHENTICATED })
    })
    const gate = deferred()
    await mockSessionGone(page, () => rejected, gate.promise)
    await page.goto('/quan-tri/cau-hinh-bai/F4')
    await input(page, form.tierLimit).fill('3')
    await submit(page).click()
    await expect.poll(() => rejected).toBe(true)
    // Form còn hiện (đang chờ chuyển trang) nhưng không có dòng tổng lỗi.
    await expect(page.getByRole('form')).toBeVisible()
    await expect(page.getByRole('alert')).toHaveCount(0)
    gate.resolve()
    await expect(page).toHaveURL(/\/dang-nhap$/)
    await expect(page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true })).toBeVisible()
    await expect(page.getByRole('alert')).toHaveCount(0)
    await context.close()
  }

  // Nạp mặc định: POST trả 401.
  {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    await mockList(page, () => ({ json: listJson([]) }))
    let rejected = false
    await page.route('**/api/blocks/load-defaults', (route) => {
      rejected = true
      return route.fulfill({ status: 401, json: NOT_AUTHENTICATED })
    })
    const gate = deferred()
    await mockSessionGone(page, () => rejected, gate.promise)
    await page.goto('/quan-tri/cau-hinh-bai')
    await loadButton(page).click()
    await expect.poll(() => rejected).toBe(true)
    await expect(loadButton(page)).not.toHaveAttribute('aria-busy', 'true')
    await expect(page.getByRole('alert')).toHaveCount(0)
    gate.resolve()
    await expect(page).toHaveURL(/\/dang-nhap$/)
    await expect(page.getByRole('alert')).toHaveCount(0)
    await context.close()
  }
})
