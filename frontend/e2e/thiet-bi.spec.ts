import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page, type Request } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 2.2 phần B: D10 · Thiết bị (/quan-tri/thiet-bi), trang thêm
// (/quan-tri/thiet-bi/them), trang sửa (/quan-tri/thiet-bi/<mã>), trang gán block
// (/quan-tri/thiet-bi/<mã>/gan-block), khối đổi trạng thái dưới dòng, nhãn S3 của nhật ký thiết
// bị. Repo chưa có unit test frontend, nên luật mã ở máy khách (rules.ts) được phủ ở đây.
//
// - Luồng thật (thêm, mã trùng, sửa mã, chuyển bảo trì, gán block, nhật ký) đi tới máy chủ thật
//   với thiết bị mã `E2E-…` riêng của từng test, và chỉ gán block đang chưa có RTG phụ trách.
//   API không xóa được thiết bị: `scripts/check.sh e2e` chạy `manage.py reset_e2e_equipment`
//   trước và sau Playwright để CSDL dev không giữ thiết bị rác.
// - Luồng lỗi, sửa trùng lúc, block của RTG khác, chưa có block, các trạng thái hiển thị: API giả
//   bằng page.route (CSDL dev và CI khác nhau: CI là CSDL mới).
// - beforeAll nạp cấu hình bãi mặc định qua API (200, hoặc 409 khi bãi đã có block) để CI có block.
//
// Các test trong file chạy nối tiếp; file e2e khác chỉ ghi thiết bị của riêng nó (phan-cong-ca.spec.ts
// thêm hai RTG `E2E-RTG-…` không phụ trách block và đổi trạng thái của chúng). Mỗi vai trò đăng nhập
// một lần (beforeAll), các test dùng lại phiên đó. Chữ giao diện đọc từ file dịch; câu lỗi do máy
// chủ soạn (mis/catalog/rules/equipment.py, mis/common/errors.py) ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>
type EquipmentType = 'STS' | 'RTG'
type EquipmentStatus = 'ACTIVE' | 'MAINTENANCE'

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  app: { documentTitle: string }
  form: { required: string }
  login: { username: string; password: string; submit: string }
  reasonField: { label: string }
  shell: { mainNav: string; screens: LabelMap; groups: { 'quan-tri': string } }
  x1: { forbidden: { heading: string }; notFound: { heading: string } }
  errors: { server: string; network: string }
  admin: { subnav: string }
  audit: {
    tableLabel: string
    actions: LabelMap
    objectTypes: LabelMap
    fields: LabelMap
    empty: string
    filters: { group: string; object: string }
  }
  blocks: { empty: string; preview: { berth: string; gate: string; sideF: string; sideH: string } }
  equipment: {
    types: Record<EquipmentType, string>
    status: Record<EquipmentStatus, string>
    tableLabel: string
    columns: LabelMap
    noBlocks: string
    create: string
    editLabel: string
    assignLabel: string
    toMaintenanceLabel: string
    toActiveLabel: string
    statusActions: {
      MAINTENANCE: { question: string; submit: string; submitting: string }
      ACTIVE: { question: string; submit: string }
      rtgQueue: string
      keep: string
      retry: string
    }
    loading: string
    refreshError: string
    error: string
    retry: string
    empty: string
    toast: { created: string; updated: string; maintenance: string; active: string; blocks: string }
    form: {
      createHeading: string
      editHeading: string
      code: string
      codeUppercase: string
      type: string
      typePlaceholder: string
      typeReadOnly: string
      submitCreate: string
      submitUpdate: string
      cancel: string
      summaryCreate: string
      summaryUpdate: string
      reload: string
      loadError: string
      notFound: string
      backToList: string
      errors: { codeRequired: string; codeInvalid: string; typeRequired: string }
    }
    assignForm: {
      heading: string
      owner: string
      selected: string
      selectedNone: string
      submit: string
      cancel: string
      reload: string
      loadError: string
      notRtg: string
      noBlocks: string
      toBlocks: string
    }
  }
}
const screens = common.shell.screens
const eq = common.equipment
const form = eq.form
const assignForm = eq.assignForm
const statusActions = eq.statusActions

type RoleKey = 'CUSTOMER' | 'GATE' | 'RTG_OPERATOR' | 'DISPATCHER_ADMIN' | 'MANAGER'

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
const LIST_URL = /\/quan-tri\/thiet-bi$/
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

// Câu của máy chủ.
const STALE_MESSAGE = 'Dữ liệu vừa được người khác sửa. Tải lại rồi thử lại.'
const VALIDATION_MESSAGE = 'Dữ liệu chưa hợp lệ. Kiểm lại các ô được đánh dấu.'
const CODE_TAKEN = 'Mã thiết bị đã có. Chọn mã khác.'
const NOT_AUTHENTICATED = { code: 'NOT_AUTHENTICATED', message: 'Bạn chưa đăng nhập.', fields: {} }

const F_CODES = Array.from({ length: 12 }, (_, index) => `F${index + 1}`)
const H_CODES = Array.from({ length: 12 }, (_, index) => `H${index + 1}`)
const CODES = [...F_CODES, ...H_CODES]

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Dữ liệu
// ---------------------------------------------------------------------------------------

interface EquipmentJson {
  code: string
  type: EquipmentType
  status: EquipmentStatus
  version: number
  blocks: string[]
}

function equipmentJson(code: string, type: EquipmentType, extra: Partial<EquipmentJson> = {}): EquipmentJson {
  return { code, type, status: 'ACTIVE', version: 1, blocks: [], ...extra }
}

function listJson<T>(items: readonly T[]) {
  return { items, count: items.length }
}

/** 24 block giả (mã như cấu hình mặc định), cùng dạng BlockOut (trang gán block chỉ dùng mã). */
function defaultBlocks() {
  return CODES.map((code) => ({
    code,
    rows: 6,
    bays: 75,
    tiers: 4,
    tier_limit: 4,
    direction: 'EXPORT',
    special_zone: 'NONE',
    reefer_plugs: 0,
    layout_version: 1,
    is_code_locked: false,
  }))
}

/** Mã thiết bị riêng của một test: `E2E-<loại>-<5 ký tự>` (lệnh dọn xóa theo tiền tố `E2E-`). */
function uniqueCode(kind: string): string {
  return `E2E-${kind}-${randomUUID().slice(0, 5).toUpperCase()}`
}

/** Theo vị trí F1…F12 rồi H1…H12. */
function byPosition(codes: readonly string[]): string[] {
  return CODES.filter((code) => codes.includes(code))
}

function isEquipmentApi(request: Request): boolean {
  return new URL(request.url()).pathname.startsWith('/api/equipment')
}

/** GET /api/equipment giả (lệnh ghi đi tiếp tới route khác hoặc máy chủ). */
async function mockList(page: Page, respond: () => { status?: number; json: unknown } | Promise<{ status?: number; json: unknown }>) {
  await page.route(
    (url) => url.pathname === '/api/equipment',
    async (route) => {
      if (route.request().method() !== 'GET') return route.continue()
      const answer = await respond()
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
}

/** GET /api/blocks giả. */
async function mockBlocks(page: Page, items: unknown[] = defaultBlocks()) {
  await page.route(
    (url) => url.pathname === '/api/blocks',
    (route) => (route.request().method() === 'GET' ? route.fulfill({ json: listJson(items) }) : route.continue()),
  )
}

function deferred() {
  let resolve: () => void = () => {}
  const promise = new Promise<void>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

/** Sau khi `armed()` đúng, GET /api/me (route guard) trả 401 như phiên đã mất; `gate` giữ phản
 *  hồi lại để màn cũ còn hiện trong lúc kiểm. */
async function mockSessionGone(page: Page, armed: () => boolean, gate?: Promise<void>) {
  await page.route('**/api/me', async (route) => {
    if (!armed()) return route.continue()
    if (gate) await gate
    return route.fulfill({ status: 401, json: NOT_AUTHENTICATED })
  })
}

function idempotencyKeyOf(request: Request): string {
  return request.headers()['idempotency-key'] ?? ''
}

// ---------------------------------------------------------------------------------------
// API thật với phiên và token CSRF của context
// ---------------------------------------------------------------------------------------

async function csrfHeaders(context: BrowserContext): Promise<Record<string, string>> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  return { 'X-CSRFToken': token! }
}

async function listEquipmentApi(context: BrowserContext): Promise<EquipmentJson[]> {
  const response = await context.request.get('/api/equipment')
  expect(response.status(), 'GET /api/equipment').toBe(200)
  return ((await response.json()) as { items: EquipmentJson[] }).items
}

async function createEquipmentApi(context: BrowserContext, code: string, type: EquipmentType): Promise<EquipmentJson> {
  const response = await context.request.post('/api/equipment', { headers: await csrfHeaders(context), data: { code, type } })
  expect(response.status(), `thêm ${code}: ${await response.text()}`).toBe(200)
  return (await response.json()) as EquipmentJson
}

async function assignBlocksApi(context: BrowserContext, rtg: EquipmentJson, blocks: string[]) {
  const response = await context.request.put(`/api/equipment/${rtg.code}/blocks`, {
    headers: await csrfHeaders(context),
    data: { version: rtg.version, blocks },
  })
  expect(response.status(), `gán ${blocks.join(', ')} cho ${rtg.code}: ${await response.text()}`).toBe(200)
}

/** `count` block bãi đang có mà chưa RTG nào phụ trách (ưu tiên `preferred`), theo vị trí. */
async function freeBlocks(context: BrowserContext, count: number, preferred: readonly string[] = []): Promise<string[]> {
  const response = await context.request.get('/api/blocks')
  expect(response.status(), 'GET /api/blocks').toBe(200)
  const yard = ((await response.json()) as { items: { code: string }[] }).items.map((block) => block.code)
  const taken = new Set((await listEquipmentApi(context)).flatMap((item) => item.blocks))
  const free = yard.filter((code) => !taken.has(code))
  const chosen = [...preferred.filter((code) => free.includes(code)), ...free.filter((code) => !preferred.includes(code))]
  expect(chosen.length, `cần ${count} block chưa có RTG phụ trách (beforeAll chưa nạp được bãi?)`).toBeGreaterThanOrEqual(count)
  return byPosition(chosen.slice(0, count))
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
const table = (page: Page) => page.getByRole('region', { name: eq.tableLabel })
const bodyRows = (page: Page) => table(page).locator('tbody tr:not([data-slot=expanded-row])')
const rowOf = (page: Page, code: string) =>
  bodyRows(page).filter({ has: page.locator('td:first-child', { hasText: new RegExp(`^${code}$`) }) })
const cell = (row: Locator, index: number) => row.locator('td').nth(index)
const createLink = (page: Page) => page.getByRole('link', { name: eq.create, exact: true })
const editLink = (page: Page, code: string) => page.getByRole('link', { name: fill(eq.editLabel, { code }), exact: true })
const assignLink = (page: Page, code: string) => page.getByRole('link', { name: fill(eq.assignLabel, { code }), exact: true })
const toMaintenance = (page: Page, code: string) =>
  page.getByRole('button', { name: fill(eq.toMaintenanceLabel, { code }), exact: true })
const toActive = (page: Page, code: string) => page.getByRole('button', { name: fill(eq.toActiveLabel, { code }), exact: true })
const panel = (page: Page) => page.locator('[data-slot=equipment-status-panel]')
const queueNote = (page: Page) => panel(page).getByText(statusActions.rtgQueue, { exact: true })
/** Ô bắt buộc theo nhãn ("Mã thiết bị (bắt buộc)"). */
const input = (page: Page, label: string) => page.getByLabel(`${label} ${common.form.required}`, { exact: true })
const fieldError = (page: Page, id: string) => page.locator(`#${id}-loi`)
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const toast = (page: Page, text: string) => page.locator('[data-slot=toast]').filter({ hasText: text })
const summary = (page: Page) => page.getByRole('alert')
const picker = (page: Page) => page.locator('[data-slot=block-picker]')
const checkbox = (page: Page, code: string) => picker(page).getByRole('checkbox', { name: code, exact: true })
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

/** Ghi lại mọi request tới API thiết bị của trang. */
function watchEquipmentApi(page: Page): string[] {
  const seen: string[] = []
  page.on('request', (request) => {
    if (isEquipmentApi(request)) seen.push(`${request.method()} ${request.url()}`)
  })
  return seen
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

test('mở D10: "Thiết bị" là mục subnav sau "Tàu/chuyến", "Cấu hình bãi", trước "Tài khoản"; bảng mã, loại, trạng thái ("Bảo trì" là chip-paused, "Hoạt động" chữ thường), block phụ trách; nút theo loại', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockList(page, () => ({
    json: listJson([
      equipmentJson('QC15', 'STS'),
      equipmentJson('RTG-07', 'RTG', { status: 'MAINTENANCE', blocks: ['F5', 'F6'] }),
      equipmentJson('RTG-08', 'RTG'),
    ]),
  }))
  await page.goto('/quan-tri/cau-hinh-bai')
  const items = subnav(page).getByRole('link')
  await expect(items).toHaveText([
    screens['tau-chuyen'],
    screens.import,
    screens['cau-hinh-bai'],
    screens['thiet-bi'],
    screens['tai-khoan'],
    screens['api-key'],
  ])
  await items.nth(3).click()

  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(screens['thiet-bi'])
  await expect(heading(page)).toBeFocused()
  await expect(page).toHaveTitle(fill(common.app.documentTitle, { page: screens['thiet-bi'] }))
  await expect(adminNavLink(page)).toHaveAttribute('aria-current', 'page')
  await expect(items.nth(3)).toHaveAttribute('aria-current', 'page')
  for (const index of [0, 1, 2, 4]) {
    await expect(items.nth(index)).not.toHaveAttribute('aria-current', 'page')
  }

  // Bảng: đủ cột theo thứ tự, dòng theo thứ tự máy chủ trả (STS trước RTG).
  await expect(table(page).getByRole('columnheader')).toHaveText(Object.values(eq.columns))
  await expect(bodyRows(page).locator('td:first-child')).toHaveText(['QC15', 'RTG-07', 'RTG-08'])
  await expect(createLink(page)).toHaveAttribute('href', '/quan-tri/thiet-bi/them')

  const sts = rowOf(page, 'QC15')
  await expect(cell(sts, 1)).toHaveText(eq.types.STS)
  await expect(cell(sts, 2)).toHaveText(eq.status.ACTIVE)
  await expect(cell(sts, 2).locator('[data-slot=chip]')).toHaveCount(0)
  await expect(cell(sts, 3)).toHaveText(eq.noBlocks)
  const maintenance = rowOf(page, 'RTG-07')
  await expect(cell(maintenance, 1)).toHaveText(eq.types.RTG)
  await expect(cell(maintenance, 2).locator('[data-slot=chip][data-variant=paused]')).toHaveText(eq.status.MAINTENANCE)
  await expect(cell(maintenance, 3)).toHaveText('F5, F6')
  await expect(cell(rowOf(page, 'RTG-08'), 3)).toHaveText(eq.noBlocks)
  for (const code of ['STS', 'RTG', 'ACTIVE', 'MAINTENANCE']) {
    await expect(table(page).getByRole('cell', { name: code, exact: true })).toHaveCount(0)
  }

  // Nút của hàng: "Sửa" mọi thiết bị, "Gán block" chỉ RTG, nút trạng thái theo trạng thái hiện tại.
  await expect(editLink(page, 'QC15')).toHaveAttribute('href', '/quan-tri/thiet-bi/QC15')
  await expect(assignLink(page, 'QC15')).toHaveCount(0)
  await expect(toMaintenance(page, 'QC15')).toBeVisible()
  await expect(assignLink(page, 'RTG-07')).toHaveAttribute('href', '/quan-tri/thiet-bi/RTG-07/gan-block')
  await expect(toActive(page, 'RTG-07')).toBeVisible()
  await expect(toMaintenance(page, 'RTG-07')).toHaveCount(0)
  await expect(toMaintenance(page, 'RTG-08')).toHaveAttribute('aria-expanded', 'false')
  await context.close()
})

test('thêm: mã "e2e-rtg-…", loại RTG thì về D10, toast, dòng E2E-RTG-… "Hoạt động", chưa có block; POST gửi mã chữ hoa', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const code = uniqueCode('RTG')
  await page.goto('/quan-tri/thiet-bi')
  await createLink(page).click()
  await expect(page).toHaveURL(/\/quan-tri\/thiet-bi\/them$/)
  await expect(heading(page)).toHaveText(form.createHeading)
  await expect(heading(page)).toBeFocused()
  // Trang con: mục menu "Quản trị" và mục subnav "Thiết bị" vẫn đang chọn.
  await expect(adminNavLink(page)).toHaveAttribute('aria-current', 'page')
  await expect(subnav(page).getByRole('link', { name: screens['thiet-bi'] })).toHaveAttribute('aria-current', 'page')

  // Form một cột: mã rồi loại; không có ô lý do; "Hủy" không phải nút gửi.
  const formRegion = page.getByRole('form', { name: form.createHeading })
  const fields = formRegion.locator('input, select')
  await expect(fields).toHaveCount(2)
  await expect(fields.nth(0)).toHaveAttribute('id', 'thiet-bi-ma')
  await expect(fields.nth(1)).toHaveAttribute('id', 'thiet-bi-loai')
  await expect(formRegion.getByLabel(common.reasonField.label)).toHaveCount(0)
  await expect(input(page, form.type).locator('option')).toHaveText([form.typePlaceholder, eq.types.STS, eq.types.RTG])
  await expect(button(page, form.cancel)).toHaveAttribute('type', 'button')
  await expect(button(page, form.submitCreate)).toHaveAttribute('type', 'submit')

  await input(page, form.code).fill(code.toLowerCase())
  await input(page, form.type).selectOption('RTG')
  const post = page.waitForRequest((request) => request.method() === 'POST' && new URL(request.url()).pathname === '/api/equipment')
  await button(page, form.submitCreate).click()
  expect((await post).postDataJSON()).toEqual({ code, type: 'RTG' })

  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(screens['thiet-bi'])
  await expect(toast(page, fill(eq.toast.created, { code }))).toBeVisible()
  const row = rowOf(page, code)
  await expect(cell(row, 1)).toHaveText(eq.types.RTG)
  await expect(cell(row, 2)).toHaveText(eq.status.ACTIVE)
  await expect(cell(row, 3)).toHaveText(eq.noBlocks)
  await context.close()
})

test('mã sai, trùng: rỗng, có dấu cách, có dấu, quá ngắn, quá dài thì lỗi dưới ô mã, không gửi; mã đã có (khác hoa thường) thì lỗi 422 của máy chủ dưới ô mã, ở cả trang thêm và trang sửa', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const existing = await createEquipmentApi(context, uniqueCode('DUP'), 'STS')
  const posts: unknown[] = []
  page.on('request', (request) => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/api/equipment') posts.push(request.postDataJSON())
  })
  await page.goto('/quan-tri/thiet-bi/them')
  const code = input(page, form.code)
  const type = input(page, form.type)
  const invalid = fill(form.errors.codeInvalid, { min: 2, max: 20 })

  // Kiểm khi rời ô: lỗi ngay dưới ô mã, kèm câu viết hoa.
  await code.focus()
  await code.blur()
  await expect(code).toHaveAttribute('aria-invalid', 'true')
  await expect(fieldError(page, 'thiet-bi-ma')).toHaveText(form.errors.codeRequired)
  for (const value of ['a b', 'RTG 07', 'Đ1', 'A', 'X'.repeat(21), 'rtg_07', '   ']) {
    await code.fill(value)
    await code.blur()
    await expect(fieldError(page, 'thiet-bi-ma'), value).toHaveText(value.trim() === '' ? form.errors.codeRequired : invalid)
  }
  // Khoảng trắng đầu/cuối và chữ thường hợp lệ (máy chủ bỏ khoảng trắng, viết hoa).
  await code.fill('  rtg-07  ')
  await code.blur()
  await expect(code).not.toHaveAttribute('aria-invalid', 'true')
  await expect(fieldError(page, 'thiet-bi-ma')).toHaveCount(0)

  // Gửi khi mã sai và chưa chọn loại: dòng tổng nhận focus, có link tới từng ô lỗi; không gửi.
  // (Rời ô trước khi bấm, như các form khác: lỗi khi rời ô hiện dòng tổng, làm nút dịch xuống.)
  await code.fill('a b')
  await code.blur()
  await page.getByRole('button', { name: form.submitCreate, exact: true }).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toContainText(form.summaryCreate)
  await expect(summary(page).getByRole('link')).toHaveText([form.code, form.type])
  await expect(fieldError(page, 'thiet-bi-loai')).toHaveText(form.errors.typeRequired)
  await summary(page).getByRole('link', { name: form.type, exact: true }).click()
  await expect(type).toBeFocused()
  expect(posts).toEqual([])

  // Mã đã có (gõ chữ thường): máy chủ trả 422 ở `code`, lỗi dưới ô mã, dữ liệu giữ nguyên.
  await code.fill(existing.code.toLowerCase())
  await type.selectOption('RTG')
  await page.getByRole('button', { name: form.submitCreate, exact: true }).click()
  await expect(fieldError(page, 'thiet-bi-ma')).toHaveText(CODE_TAKEN)
  await expect(summary(page)).toBeFocused()
  await expect(summary(page).getByRole('link')).toHaveText([form.code])
  await expect(summary(page)).not.toContainText(VALIDATION_MESSAGE)
  await expect(code).toHaveValue(existing.code.toLowerCase())
  await expect(type).toHaveValue('RTG')
  expect(posts).toEqual([{ code: existing.code, type: 'RTG' }])
  expect((await listEquipmentApi(context)).filter((item) => item.code === existing.code)).toHaveLength(1)

  // Trang sửa: đổi sang mã đã có cũng là lỗi dưới ô mã.
  const other = await createEquipmentApi(context, uniqueCode('DUP'), 'RTG')
  await page.goto(`/quan-tri/thiet-bi/${other.code}`)
  const editCode = input(page, form.code)
  await expect(editCode).toHaveValue(other.code)
  await editCode.fill(existing.code)
  await page.getByRole('button', { name: form.submitUpdate, exact: true }).click()
  await expect(fieldError(page, 'thiet-bi-ma')).toHaveText(CODE_TAKEN)
  await expect(summary(page)).toContainText(form.summaryUpdate)
  await context.close()
})

test('sửa: đổi mã thì về D10, toast, dòng mang mã mới; loại chỉ đọc; "Hủy" về D10 không gửi', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const created = await createEquipmentApi(context, uniqueCode('REN'), 'RTG')
  const renamed = uniqueCode('REN')
  await page.goto('/quan-tri/thiet-bi')
  await editLink(page, created.code).click()
  await expect(page).toHaveURL(new RegExp(`/quan-tri/thiet-bi/${created.code}$`))
  const editHeading = fill(form.editHeading, { code: created.code })
  await expect(heading(page)).toHaveText(editHeading)
  await expect(heading(page)).toBeFocused()
  await expect(subnav(page).getByRole('link', { name: screens['thiet-bi'] })).toHaveAttribute('aria-current', 'page')

  const formRegion = page.getByRole('form', { name: editHeading })
  const kind = formRegion.getByLabel(form.type, { exact: true })
  await expect(kind).toHaveValue(eq.types.RTG)
  await expect(kind).toHaveAttribute('readonly', '')
  await expect(kind).toHaveAccessibleDescription(form.typeReadOnly)

  // "Hủy": về D10, không gửi gì.
  const patches: unknown[] = []
  page.on('request', (request) => {
    if (request.method() === 'PATCH' && isEquipmentApi(request)) patches.push(request.postDataJSON())
  })
  await input(page, form.code).fill(renamed)
  await button(page, form.cancel).click()
  await expect(page).toHaveURL(LIST_URL)
  expect(patches).toEqual([])

  await editLink(page, created.code).click()
  await input(page, form.code).fill(renamed.toLowerCase())
  await button(page, form.submitUpdate).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(toast(page, fill(eq.toast.updated, { code: renamed }))).toBeVisible()
  expect(patches).toEqual([{ version: created.version, code: renamed }])
  await expect(cell(rowOf(page, renamed), 1)).toHaveText(eq.types.RTG)
  await expect(rowOf(page, created.code)).toHaveCount(0)
  await context.close()
})

test('sửa trùng lúc: version cũ thì câu của máy chủ ở đầu form kèm "Tải lại"; tải lại thì form theo bản mới, lưu gửi version mới', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = { version: 3, code: 'RTG-31' }
  const current = () => [equipmentJson('QC15', 'STS'), equipmentJson(server.code, 'RTG', { version: server.version, blocks: ['H2'] })]
  await mockList(page, () => ({ json: listJson(current()) }))
  const patches: { version: number; code?: string }[] = []
  await page.route('**/api/equipment/RTG-31', async (route) => {
    if (route.request().method() !== 'PATCH') return route.continue()
    const body = route.request().postDataJSON() as { version: number; code?: string }
    patches.push(body)
    if (body.version !== server.version) {
      return route.fulfill({ status: 409, json: { code: 'STALE_VERSION', message: STALE_MESSAGE, fields: {} } })
    }
    server.version += 1
    server.code = body.code ?? server.code
    return route.fulfill({ json: current()[1] })
  })
  await page.goto('/quan-tri/thiet-bi/RTG-31')
  await expect(input(page, form.code)).toHaveValue('RTG-31')

  // Người khác vừa sửa thiết bị (đổi trạng thái, gán block): máy chủ đã sang version 4.
  server.version = 4
  await input(page, form.code).fill('rtg-32')
  await button(page, form.submitUpdate).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toContainText(STALE_MESSAGE)
  await expect(input(page, form.code)).toHaveValue('rtg-32')
  expect(patches).toEqual([{ version: 3, code: 'RTG-32' }])

  // "Tải lại": form dựng lại theo bản mới (bỏ thay đổi đang nhập), focus vào ô mã; chỉ đọc lại,
  // không gửi form.
  const reload = summary(page).getByRole('button', { name: form.reload, exact: true })
  await expect(reload).toHaveAttribute('type', 'button')
  await reload.click()
  await expect(input(page, form.code)).toHaveValue('RTG-31')
  await expect(input(page, form.code)).toBeFocused()
  await expect(summary(page)).toHaveCount(0)
  expect(patches).toHaveLength(1)

  await input(page, form.code).fill('RTG-32')
  await button(page, form.submitUpdate).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(toast(page, fill(eq.toast.updated, { code: 'RTG-32' }))).toBeVisible()
  expect(patches[1]).toEqual({ version: 4, code: 'RTG-32' })
  await expect(rowOf(page, 'RTG-32')).toHaveCount(1)
  await context.close()
})

test('bảo trì RTG (AC): khối báo trước "Lệnh chưa làm…" trên nút xác nhận; mỗi lần bấm một key, mạng hay 5xx thì "Thử lại" cùng key; xong thì chip "Bảo trì", block giữ nguyên (cả khi mở lại D10); 409 thì câu máy chủ và nạp lại danh sách', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const rtg = await createEquipmentApi(context, uniqueCode('RTG'), 'RTG')
  const blocks = await freeBlocks(context, 2, ['F5', 'F6'])
  await assignBlocksApi(context, rtg, blocks)
  const blocksText = blocks.join(', ')

  const keys: string[] = []
  const bodies: unknown[] = []
  const replies: ('network' | 'error' | 'real' | 'conflict')[] = ['network', 'error', 'real', 'conflict']
  await page.route(
    (url) => url.pathname === `/api/equipment/${rtg.code}/status`,
    async (route) => {
      keys.push(idempotencyKeyOf(route.request()))
      bodies.push(route.request().postDataJSON())
      const reply = replies.shift()
      if (reply === 'network') return route.abort('connectionreset')
      if (reply === 'error') return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
      if (reply === 'conflict') {
        return route.fulfill({
          status: 409,
          json: { code: 'INVALID_TRANSITION', message: `${rtg.code} đang hoạt động.`, fields: {} },
        })
      }
      return route.continue()
    },
  )
  await page.goto('/quan-tri/thiet-bi')
  const row = rowOf(page, rtg.code)
  await expect(cell(row, 3)).toHaveText(blocksText)

  // Mở khối: câu hỏi nêu thiết bị, câu báo trước nằm trên nút xác nhận, focus ở "Giữ nguyên";
  // không có ô lý do.
  const opener = toMaintenance(page, rtg.code)
  await opener.click()
  await expect(opener).toHaveAttribute('aria-expanded', 'true')
  await expect(panel(page)).toBeVisible()
  await expect(panel(page)).toContainText(fill(statusActions.MAINTENANCE.question, { code: rtg.code }))
  await expect(button(page, statusActions.keep)).toBeFocused()
  await expect(panel(page).getByRole('textbox')).toHaveCount(0)
  const confirm = panel(page).getByRole('button', { name: statusActions.MAINTENANCE.submit, exact: true })
  await expect(confirm).toHaveAccessibleDescription(statusActions.rtgQueue)
  const note = await box(queueNote(page))
  expect(note.y + note.height, 'câu báo trước nằm trên nút xác nhận').toBeLessThanOrEqual((await box(confirm)).y)

  // Lần bấm thứ nhất: mất mạng. "Thử lại" gửi lại cùng key (máy chủ lỗi 500), rồi lần nữa (thành công).
  await confirm.click()
  const alert = panel(page).getByRole('alert')
  await expect(alert).toContainText(common.errors.network)
  const retry = alert.getByRole('button', { name: statusActions.retry, exact: true })
  await retry.click()
  await expect(alert).toContainText(common.errors.server)
  await alert.getByRole('button', { name: statusActions.retry, exact: true }).click()

  await expect(toast(page, fill(eq.toast.maintenance, { code: rtg.code }))).toBeVisible()
  expect(keys).toHaveLength(3)
  expect(keys[0]).toMatch(UUID)
  expect(keys[1]).toBe(keys[0])
  expect(keys[2]).toBe(keys[0])
  expect(bodies[0]).toEqual({ status: 'MAINTENANCE' })
  await expect(panel(page)).toHaveCount(0)
  await expect(cell(row, 2).locator('[data-slot=chip][data-variant=paused]')).toHaveText(eq.status.MAINTENANCE)
  await expect(cell(row, 3)).toHaveText(blocksText)
  await expect(toActive(page, rtg.code)).toBeFocused()

  // AC: mở lại D10, dòng vẫn có chip "Bảo trì" và vẫn ghi các block cũ.
  await page.goto('/quan-tri/thiet-bi')
  await expect(cell(row, 2).locator('[data-slot=chip][data-variant=paused]')).toHaveText(eq.status.MAINTENANCE)
  await expect(cell(row, 3)).toHaveText(blocksText)
  const saved = (await listEquipmentApi(context)).find((item) => item.code === rtg.code)
  expect(saved).toMatchObject({ status: 'MAINTENANCE', blocks })

  // Chuyển hoạt động: không có câu báo trước. Máy chủ trả 409: câu của máy chủ trong khối, khối
  // vẫn mở, danh sách nạp lại; lần bấm mới là key mới.
  await toActive(page, rtg.code).click()
  await expect(panel(page)).toContainText(fill(statusActions.ACTIVE.question, { code: rtg.code }))
  await expect(queueNote(page)).toHaveCount(0)
  const reread = page.waitForRequest(
    (request) => request.method() === 'GET' && new URL(request.url()).pathname === '/api/equipment',
  )
  await panel(page).getByRole('button', { name: statusActions.ACTIVE.submit, exact: true }).click()
  await expect(panel(page).getByRole('alert')).toContainText(`${rtg.code} đang hoạt động.`)
  await expect(panel(page).getByRole('button', { name: statusActions.retry })).toHaveCount(0)
  await reread
  expect(keys).toHaveLength(4)
  expect(keys[3]).not.toBe(keys[0])
  expect(bodies[3]).toEqual({ status: 'ACTIVE' })
  await expect(panel(page)).toBeVisible()
  await context.close()
})

test('bảo trì STS: khối không có câu về hàng đợi; Esc, "Giữ nguyên" hay bấm lại nút thì đóng, focus về nút; không gửi gì', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockList(page, () => ({ json: listJson([equipmentJson('QC15', 'STS'), equipmentJson('RTG-07', 'RTG')]) }))
  const posted: string[] = []
  page.on('request', (request) => {
    if (request.method() === 'POST' && isEquipmentApi(request)) posted.push(request.url())
  })
  await page.goto('/quan-tri/thiet-bi')
  const opener = toMaintenance(page, 'QC15')

  await opener.click()
  await expect(panel(page)).toContainText(fill(statusActions.MAINTENANCE.question, { code: 'QC15' }))
  await expect(queueNote(page)).toHaveCount(0)
  await expect(button(page, statusActions.keep)).toBeFocused()
  await expect(opener).toHaveAttribute('aria-controls', 'thiet-bi-QC15-xac-nhan')
  await page.keyboard.press('Escape')
  await expect(panel(page)).toHaveCount(0)
  await expect(opener).toBeFocused()
  await expect(opener).toHaveAttribute('aria-expanded', 'false')

  await opener.click()
  await expect(panel(page)).toBeVisible()
  await opener.click()
  await expect(panel(page)).toHaveCount(0)

  // Mỗi lúc một khối: mở khối của RTG-07 thì khối của QC15 đóng; RTG có câu báo trước.
  await opener.click()
  await toMaintenance(page, 'RTG-07').click()
  await expect(panel(page)).toHaveCount(1)
  await expect(panel(page)).toContainText(fill(statusActions.MAINTENANCE.question, { code: 'RTG-07' }))
  await expect(queueNote(page)).toBeVisible()
  await button(page, statusActions.keep).click()
  await expect(panel(page)).toHaveCount(0)
  await expect(toMaintenance(page, 'RTG-07')).toBeFocused()
  expect(posted).toEqual([])
  await context.close()
})

test('gán: chọn hai block chưa có RTG rồi lưu thì về D10, dòng ghi hai block đó; PUT gửi version và tập theo vị trí; mở lại thì ô đã chọn sẵn', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const rtg = await createEquipmentApi(context, uniqueCode('RTG'), 'RTG')
  const chosen = await freeBlocks(context, 2)
  await page.goto('/quan-tri/thiet-bi')
  await assignLink(page, rtg.code).click()
  await expect(page).toHaveURL(new RegExp(`/quan-tri/thiet-bi/${rtg.code}/gan-block$`))
  await expect(heading(page)).toHaveText(fill(assignForm.heading, { code: rtg.code }))
  await expect(heading(page)).toBeFocused()
  await expect(subnav(page).getByRole('link', { name: screens['thiet-bi'] })).toHaveAttribute('aria-current', 'page')

  // 24 ô xếp như xem trước của D9: cột F bên trái, H bên phải, F1/H1 trên cùng, cầu tàu ở trên.
  const left = picker(page).getByRole('list', { name: common.blocks.preview.sideF, exact: true })
  const right = picker(page).getByRole('list', { name: common.blocks.preview.sideH, exact: true })
  await expect(left.getByRole('checkbox')).toHaveCount(12)
  await expect(right.getByRole('checkbox')).toHaveCount(12)
  await expect(left.locator('[data-block]').first()).toHaveAttribute('data-block', 'F1')
  await expect(right.locator('[data-block]').last()).toHaveAttribute('data-block', 'H12')
  const berth = await box(picker(page).getByText(common.blocks.preview.berth, { exact: true }))
  const f1 = await box(checkbox(page, 'F1'))
  const f2 = await box(checkbox(page, 'F2'))
  const h1 = await box(checkbox(page, 'H1'))
  expect(berth.y + berth.height, 'cầu tàu ở trên F1').toBeLessThanOrEqual(f1.y)
  expect(f1.y, 'F1 trên F2').toBeLessThan(f2.y)
  expect(f1.x, 'F bên trái H').toBeLessThan(h1.x)
  expect(Math.abs(f1.y - h1.y), 'F1 thẳng hàng H1').toBeLessThan(2)

  // RTG mới chưa phụ trách block nào.
  await expect(picker(page).getByRole('checkbox', { checked: true })).toHaveCount(0)
  await expect(page.getByText(fill(assignForm.selectedNone, { code: rtg.code }), { exact: true })).toBeVisible()
  // Chọn theo thứ tự ngược vị trí: PUT vẫn gửi theo vị trí.
  for (const code of [...chosen].reverse()) await checkbox(page, code).check()
  await expect(page.getByText(fill(assignForm.selected, { count: 2 }), { exact: true })).toBeVisible()
  await expect(button(page, assignForm.cancel)).toHaveAttribute('type', 'button')

  const put = page.waitForRequest((request) => request.method() === 'PUT' && request.url().endsWith(`/api/equipment/${rtg.code}/blocks`))
  await button(page, assignForm.submit).click()
  expect((await put).postDataJSON()).toEqual({ version: rtg.version, blocks: chosen })
  await expect(page).toHaveURL(LIST_URL)
  await expect(toast(page, fill(eq.toast.blocks, { code: rtg.code }))).toBeVisible()
  await expect(cell(rowOf(page, rtg.code), 3)).toHaveText(chosen.join(', '))

  await page.goto(`/quan-tri/thiet-bi/${rtg.code}/gan-block`)
  for (const code of chosen) await expect(checkbox(page, code)).toBeChecked()
  await expect(picker(page).getByRole('checkbox', { checked: true })).toHaveCount(2)
  await context.close()
})

test('gán trùng lúc: version cũ thì câu của máy chủ kèm "Tải lại"; tải lại thì lưới theo bản mới, lưu gửi version mới', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = { version: 2, blocks: ['F1'] }
  await mockList(page, () => ({ json: listJson([equipmentJson('RTG-41', 'RTG', { version: server.version, blocks: server.blocks })]) }))
  await mockBlocks(page)
  const puts: { version: number; blocks: string[] }[] = []
  await page.route('**/api/equipment/RTG-41/blocks', async (route) => {
    const body = route.request().postDataJSON() as { version: number; blocks: string[] }
    puts.push(body)
    if (body.version !== server.version) {
      return route.fulfill({ status: 409, json: { code: 'STALE_VERSION', message: STALE_MESSAGE, fields: {} } })
    }
    server.version += 1
    server.blocks = body.blocks
    return route.fulfill({ json: listJson([equipmentJson('RTG-41', 'RTG', { version: server.version, blocks: server.blocks })]) })
  })
  await page.goto('/quan-tri/thiet-bi/RTG-41/gan-block')
  await expect(checkbox(page, 'F1')).toBeChecked()

  // Người khác vừa gán thêm F2 cho RTG này.
  server.version = 3
  server.blocks = ['F1', 'F2']
  await checkbox(page, 'F3').check()
  await button(page, assignForm.submit).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toContainText(STALE_MESSAGE)
  expect(puts).toEqual([{ version: 2, blocks: ['F1', 'F3'] }])

  const reload = summary(page).getByRole('button', { name: assignForm.reload, exact: true })
  await expect(reload).toHaveAttribute('type', 'button')
  await reload.click()
  await expect(checkbox(page, 'F2')).toBeChecked()
  await expect(checkbox(page, 'F1')).toBeChecked()
  await expect(checkbox(page, 'F3')).not.toBeChecked()
  await expect(checkbox(page, 'F1')).toBeFocused()
  await expect(summary(page)).toHaveCount(0)
  expect(puts).toHaveLength(1)

  await checkbox(page, 'F3').check()
  await button(page, assignForm.submit).click()
  await expect(page).toHaveURL(LIST_URL)
  expect(puts[1]).toEqual({ version: 3, blocks: ['F1', 'F2', 'F3'] })
  await expect(cell(rowOf(page, 'RTG-41'), 3)).toHaveText('F1, F2, F3')
  await context.close()
})

test('block của RTG khác: F6 đang do RTG-07 thì ô ghi "đang do RTG-07 phụ trách" và vẫn chọn được; lưu thì F6 sang RTG này', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const state = [
    equipmentJson('QC15', 'STS'),
    equipmentJson('RTG-07', 'RTG', { version: 5, blocks: ['F5', 'F6'] }),
    equipmentJson('RTG-50', 'RTG'),
  ]
  await mockList(page, () => ({ json: listJson(state) }))
  await mockBlocks(page)
  const puts: unknown[] = []
  await page.route('**/api/equipment/RTG-50/blocks', async (route) => {
    const body = route.request().postDataJSON() as { version: number; blocks: string[] }
    puts.push(body)
    // Như máy chủ: block chuyển khỏi RTG cũ, cả hai RTG tăng version.
    for (const item of state) {
      if (item.code === 'RTG-50') {
        item.blocks = body.blocks
        item.version += 1
      } else if (item.blocks.some((block) => body.blocks.includes(block))) {
        item.blocks = item.blocks.filter((block) => !body.blocks.includes(block))
        item.version += 1
      }
    }
    return route.fulfill({ json: listJson(state) })
  })
  await page.goto('/quan-tri/thiet-bi/RTG-50/gan-block')

  const owner = fill(assignForm.owner, { rtg: 'RTG-07' })
  const f6 = checkbox(page, 'F6')
  await expect(picker(page).locator('[data-block="F6"]')).toContainText(owner)
  await expect(picker(page).locator('[data-block="F5"]')).toContainText(owner)
  await expect(picker(page).locator('[data-block="F7"]')).not.toContainText(owner)
  await expect(f6).toHaveAccessibleDescription(owner)
  await expect(f6).not.toBeChecked()
  await expect(f6).toBeEnabled()
  // Bấm vào câu "đang do …" (trong ô) cũng chọn được.
  await picker(page).locator('[data-block="F6"]').getByText(owner).click()
  await expect(f6).toBeChecked()

  await button(page, assignForm.submit).click()
  await expect(page).toHaveURL(LIST_URL)
  expect(puts).toEqual([{ version: 1, blocks: ['F6'] }])
  await expect(cell(rowOf(page, 'RTG-50'), 3)).toHaveText('F6')
  await expect(cell(rowOf(page, 'RTG-07'), 3)).toHaveText('F5')
  await context.close()
})

test('mã sai: /quan-tri/thiet-bi/x y (và rtg-07, A, cả trang gán block) thấy X1 "không tìm thấy", không gọi API; trang gán block của STS báo STS không gán block; mã không có thì báo không tìm thấy kèm link về D10', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const seen = watchEquipmentApi(page)
  for (const path of ['x y', 'rtg-07', 'A', 'RTG_07', 'x y/gan-block', 'rtg-07/gan-block']) {
    await page.goto(`/quan-tri/thiet-bi/${path}`)
    await expect(heading(page), path).toHaveText(common.x1.notFound.heading)
    await expect(page.getByRole('form')).toHaveCount(0)
  }
  await expect(page).toHaveURL(/\/quan-tri\/thiet-bi\/rtg-07\/gan-block$/)
  await page.waitForLoadState('networkidle')
  expect(seen).toEqual([])

  await mockList(page, () => ({ json: listJson([equipmentJson('QC15', 'STS'), equipmentJson('RTG-07', 'RTG')]) }))
  await mockBlocks(page)

  // STS: không có lưới, câu nêu lý do, link về D10.
  await page.goto('/quan-tri/thiet-bi/QC15/gan-block')
  await expect(heading(page)).toHaveText(fill(assignForm.heading, { code: 'QC15' }))
  await expect(page.getByText(fill(assignForm.notRtg, { code: 'QC15' }), { exact: true })).toBeVisible()
  await expect(page.getByRole('checkbox')).toHaveCount(0)
  await expect(page.getByRole('form')).toHaveCount(0)

  // Mã đúng định dạng mà không có thiết bị (vừa đổi mã, gõ tay): báo không tìm thấy, link về D10.
  // /quan-tri/thiet-bi/THEM là trang sửa của mã THEM, không phải trang thêm.
  for (const path of ['RTG-99', 'RTG-99/gan-block', 'THEM']) {
    await page.goto(`/quan-tri/thiet-bi/${path}`)
    const code = path.split('/')[0]
    await expect(page.getByText(fill(form.notFound, { code }), { exact: true }), path).toBeVisible()
    await expect(page.getByRole('form')).toHaveCount(0)
  }
  await expect(heading(page)).toHaveText(fill(form.editHeading, { code: 'THEM' }))
  await page.getByRole('link', { name: form.backToList, exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
  await context.close()
})

test('Quản lý: D10 chỉ xem (không nút thêm, không cột thao tác); subnav "Tàu/chuyến", "Cấu hình bãi", "Thiết bị"; trang con thấy X1, không gọi API; API ghi 403; chưa có thiết bị thì chỉ câu', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  // API đọc thật: Quản lý được xem.
  expect((await page.request.get('/api/equipment')).status()).toBe(200)

  const state = { items: [equipmentJson('QC15', 'STS'), equipmentJson('RTG-07', 'RTG', { status: 'MAINTENANCE', blocks: ['F5', 'F6'] })] }
  await mockList(page, () => ({ json: listJson(state.items) }))
  await page.goto(SESSIONS.MANAGER.home)
  await adminNavLink(page).click()
  await expect(subnav(page).getByRole('link')).toHaveText([screens['tau-chuyen'], screens['cau-hinh-bai'], screens['thiet-bi']])
  await subnav(page).getByRole('link', { name: screens['thiet-bi'], exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(screens['thiet-bi'])

  // Chỉ xem: bảng không có cột thao tác; không nút thêm, không "Sửa", "Gán block", nút trạng thái.
  await expect(bodyRows(page)).toHaveCount(2)
  const { actions, ...readColumns } = eq.columns
  expect(actions).toBeTruthy()
  await expect(table(page).getByRole('columnheader')).toHaveText(Object.values(readColumns))
  await expect(cell(rowOf(page, 'RTG-07'), 2).locator('[data-slot=chip][data-variant=paused]')).toHaveText(eq.status.MAINTENANCE)
  await expect(cell(rowOf(page, 'RTG-07'), 3)).toHaveText('F5, F6')
  await expect(createLink(page)).toHaveCount(0)
  await expect(table(page).getByRole('link')).toHaveCount(0)
  await expect(table(page).getByRole('button')).toHaveCount(0)

  // Mở thẳng trang con: X1 "không có quyền", không gọi API thiết bị.
  const seen = watchEquipmentApi(page)
  for (const path of ['them', 'RTG-07', 'RTG-07/gan-block', 'x y']) {
    await page.goto(`/quan-tri/thiet-bi/${path}`)
    await expect(heading(page), path).toHaveText(common.x1.forbidden.heading)
  }
  await page.waitForLoadState('networkidle')
  expect(seen).toEqual([])

  // API ghi thật: 403.
  const headers = await csrfHeaders(context)
  expect((await page.request.post('/api/equipment', { headers, data: { code: 'E2E-QL-1', type: 'RTG' } })).status()).toBe(403)
  expect((await page.request.patch('/api/equipment/RTG-07', { headers, data: { version: 1 } })).status()).toBe(403)
  expect(
    (
      await page.request.post('/api/equipment/RTG-07/status', {
        headers: { ...headers, 'Idempotency-Key': randomUUID() },
        data: { status: 'ACTIVE' },
      })
    ).status(),
  ).toBe(403)
  expect((await page.request.put('/api/equipment/RTG-07/blocks', { headers, data: { version: 1, blocks: [] } })).status()).toBe(403)

  // Chưa có thiết bị: chỉ câu, không có nút.
  state.items = []
  await page.goto('/quan-tri/thiet-bi')
  await expect(page.getByText(eq.empty, { exact: true })).toBeVisible()
  await expect(createLink(page)).toHaveCount(0)
  await context.close()
})

test('vai trò khác (Cổng, Lái RTG, Khách hàng): D10 và trang con thấy X1, không gọi API thiết bị; API thật 403 (Lái RTG: 200, chỉ RTG của mình)', async ({
  browser,
}) => {
  for (const role of OTHER_ROLES) {
    const { context, page } = await openAs(browser, role)
    const seen = watchEquipmentApi(page)
    for (const path of ['/quan-tri/thiet-bi', '/quan-tri/thiet-bi/them', '/quan-tri/thiet-bi/RTG-07', '/quan-tri/thiet-bi/RTG-07/gan-block']) {
      await page.goto(path)
      await expect(heading(page), `${role} ${path}`).toHaveText(common.x1.forbidden.heading)
      await expect(page.getByRole('link', { name: common.shell.groups['quan-tri'], exact: true })).toHaveCount(0)
    }
    await page.waitForLoadState('networkidle')
    expect(seen, role).toEqual([])
    // Lái RTG đọc được RTG của mình (story 4.1): e2e-rtg thường chưa được gán ca hiện tại nên danh
    // sách rỗng; e2e/phan-cong-ca.spec.ts (chạy song song) có thể vừa gán một RTG `E2E-RTG-…`, hay luồng
    // thật của e2e/cabin.spec.ts vừa gán RTG thật của block có container e2e, khi đó danh sách chỉ có
    // đúng RTG đó.
    const list = await page.request.get('/api/equipment')
    if (role === 'RTG_OPERATOR') {
      expect(list.status(), role).toBe(200)
      const own = (await list.json()) as { items: { code: string; type: string }[]; count: number }
      expect(own.count, role).toBeLessThanOrEqual(1)
      expect(own.items.length, role).toBe(own.count)
      for (const item of own.items) expect(item.type, role).toBe('RTG')
    } else {
      expect(list.status(), role).toBe(403)
    }
    await context.close()
  }
})

test('S3: gán block xong thì nhật ký có "Gán block", đối tượng "Thiết bị <mã>", trước/sau là danh sách block', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const rtg = await createEquipmentApi(context, uniqueCode('LOG'), 'RTG')
  const chosen = await freeBlocks(context, 2)
  await page.goto(`/quan-tri/thiet-bi/${rtg.code}/gan-block`)
  for (const code of chosen) await checkbox(page, code).check()
  await button(page, assignForm.submit).click()
  await expect(toast(page, fill(eq.toast.blocks, { code: rtg.code }))).toBeVisible()

  // Lọc qua chip "Đối tượng": có lựa chọn "Thiết bị", gửi object_type=Equipment.
  await page.goto('/nhat-ky')
  const filters = page.getByRole('group', { name: common.audit.filters.group })
  await filters.getByRole('button', { name: common.audit.filters.object, exact: true }).click()
  const filtered = page.waitForRequest((request) => {
    const url = new URL(request.url())
    return url.pathname === '/api/audit-entries' && url.searchParams.get('object_type') === 'Equipment'
  })
  await page
    .getByRole('dialog', { name: common.audit.filters.object })
    .getByRole('button', { name: common.audit.objectTypes.Equipment, exact: true })
    .click()
  await filtered
  await expect(page).toHaveURL(/loai-doi-tuong=Equipment/)

  // Mới nhất trước: dòng đầu của thiết bị này là lần gán vừa rồi; trước đó là lần thêm.
  const object = `${common.audit.objectTypes.Equipment} ${rtg.code}`
  const rows = auditRows(page).filter({ hasText: object })
  const fields = common.audit.fields
  await expect(cell(rows.first(), 2)).toHaveText(common.audit.actions.EQUIPMENT_BLOCKS)
  await expect(cell(rows.first(), 3)).toContainText(object)
  await expect(cell(rows.first(), 4).getByRole('listitem')).toHaveText([`${fields.blocks}: ${common.audit.empty} → ${chosen.join(', ')}`])
  await expect(cell(rows.nth(1), 2)).toHaveText(common.audit.actions.EQUIPMENT_CREATE)
  await context.close()
})

test('S3 (nhật ký giả): thêm, sửa mã, đổi trạng thái, bỏ gán block hiện nhãn hành động, loại, trạng thái bằng tiếng Việt', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const entry = (id: number, action: string, before: unknown, after: unknown, code = 'RTG-07') => ({
    id,
    occurred_at: '2026-11-23T03:00:00Z',
    actor_kind: 'USER',
    actor_id: 7,
    actor_label: SESSIONS.DISPATCHER_ADMIN.username,
    on_behalf_of: null,
    action,
    object_type: 'Equipment',
    object_id: 12,
    object_code: code,
    before,
    after,
    reason: '',
    correlation_id: '3f1d2c4b-5a6e-4f70-8b91-a2b3c4d5e6f7',
  })
  const entries = [
    entry(9004, 'EQUIPMENT_BLOCKS', { blocks: ['F5', 'H1'] }, { blocks: [] }),
    entry(9003, 'EQUIPMENT_STATUS', { status: 'ACTIVE' }, { status: 'MAINTENANCE' }),
    entry(9002, 'EQUIPMENT_UPDATE', { code: 'RTG-7' }, { code: 'RTG-07' }),
    entry(9001, 'EQUIPMENT_CREATE', null, { code: 'RTG-7', type: 'RTG', status: 'ACTIVE' }, 'RTG-7'),
  ]
  await page.route('**/api/audit-entries*', (route) => route.fulfill({ json: { items: entries, next_cursor: null } }))
  await page.goto('/nhat-ky?loai-doi-tuong=Equipment')

  const fields = common.audit.fields
  const empty = common.audit.empty
  const expected = [
    [common.audit.actions.EQUIPMENT_BLOCKS, [`${fields.blocks}: F5, H1 → ${empty}`]],
    [common.audit.actions.EQUIPMENT_STATUS, [`${fields.status}: ${eq.status.ACTIVE} → ${eq.status.MAINTENANCE}`]],
    [common.audit.actions.EQUIPMENT_UPDATE, [`${fields.code}: RTG-7 → RTG-07`]],
    [
      common.audit.actions.EQUIPMENT_CREATE,
      [`${fields.code}: ${empty} → RTG-7`, `${fields.type}: ${empty} → ${eq.types.RTG}`, `${fields.status}: ${empty} → ${eq.status.ACTIVE}`],
    ],
  ] as const
  await expect(auditRows(page)).toHaveCount(expected.length)
  for (const [index, [action, lines]] of expected.entries()) {
    const row = auditRows(page).nth(index)
    await expect(cell(row, 2)).toHaveText(action)
    await expect(cell(row, 3)).toContainText(common.audit.objectTypes.Equipment)
    await expect(cell(row, 4).getByRole('listitem')).toHaveText([...lines])
  }
  await context.close()
})

test('trạng thái tải: skeleton khi tải lần đầu; lỗi tải kèm "Thử lại" (D10, trang sửa, trang gán block); chưa có thiết bị: "Chưa có thiết bị nào." kèm nút thêm', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = { mode: 'slow' as 'slow' | 'error' | 'ok' | 'empty' }
  const gate = deferred()
  await mockList(page, async () => {
    if (server.mode === 'slow') await gate.promise
    if (server.mode === 'error') return { status: 500, json: { detail: 'Internal Server Error' } }
    if (server.mode === 'empty') return { json: listJson([]) }
    return { json: listJson([equipmentJson('QC15', 'STS'), equipmentJson('RTG-07', 'RTG')]) }
  })
  await mockBlocks(page)
  await page.goto('/quan-tri/thiet-bi')

  await expect(table(page)).toHaveAttribute('aria-busy', 'true')
  await expect(table(page).locator('[data-slot=skeleton-row]')).toHaveCount(6)
  await expect(page.getByRole('status').filter({ hasText: eq.loading })).toBeVisible()
  gate.resolve()
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(table(page)).not.toHaveAttribute('aria-busy', 'true')

  // Lỗi tải: thông điệp thay bảng, kèm "Thử lại"; thử lại được thì focus về vùng bảng.
  server.mode = 'error'
  await page.reload()
  const alert = page.getByRole('alert').filter({ hasText: eq.error })
  await expect(alert).toContainText(common.errors.server)
  await expect(table(page)).toHaveCount(0)
  server.mode = 'ok'
  await alert.getByRole('button', { name: eq.retry, exact: true }).click()
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(table(page)).toBeFocused()
  await expect(page.getByRole('status').filter({ hasText: eq.refreshError })).toHaveCount(0)

  // Nạp lại ngầm lỗi (sau 409 của đổi trạng thái): bảng cũ vẫn hiện, không thay bằng lỗi tải;
  // dòng trạng thái báo dữ liệu có thể chưa mới.
  await page.route(
    (url) => url.pathname === '/api/equipment/RTG-07/status',
    (route) =>
      route.fulfill({ status: 409, json: { code: 'INVALID_TRANSITION', message: 'RTG-07 đang bảo trì.', fields: {} } }),
  )
  server.mode = 'error'
  const reread = page.waitForResponse(
    (response) => response.request().method() === 'GET' && new URL(response.url()).pathname === '/api/equipment',
  )
  await toMaintenance(page, 'RTG-07').click()
  await panel(page).getByRole('button', { name: statusActions.MAINTENANCE.submit, exact: true }).click()
  expect((await reread).status()).toBe(500)
  await expect(page.getByRole('status').filter({ hasText: eq.refreshError })).toBeVisible()
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(page.getByRole('alert').filter({ hasText: eq.error })).toHaveCount(0)

  // Trang sửa và trang gán block: lỗi tải kèm "Thử lại"; thử lại được thì form hiện ra.
  for (const [path, message, ready] of [
    ['/quan-tri/thiet-bi/RTG-07', form.loadError, () => input(page, form.code)],
    ['/quan-tri/thiet-bi/RTG-07/gan-block', assignForm.loadError, () => checkbox(page, 'F1')],
  ] as const) {
    server.mode = 'error'
    await page.goto(path)
    const loadError = page.getByRole('alert').filter({ hasText: message })
    await expect(loadError, path).toContainText(common.errors.server)
    await expect(page.getByRole('form')).toHaveCount(0)
    server.mode = 'ok'
    await loadError.getByRole('button', { name: eq.retry, exact: true }).click()
    await expect(ready(), path).toBeVisible()
    await expect(loadError).toHaveCount(0)
  }

  // Chưa có thiết bị: câu, kèm nút chính "Thêm thiết bị".
  server.mode = 'empty'
  await page.goto('/quan-tri/thiet-bi')
  await expect(page.getByText(eq.empty, { exact: true })).toBeVisible()
  await expect(table(page)).toHaveCount(0)
  await expect(createLink(page)).toBeVisible()
  await context.close()
})

test('gán khi bãi chưa có block: báo kèm link sang D9 và link về D10, không có lưới', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockList(page, () => ({ json: listJson([equipmentJson('RTG-07', 'RTG')]) }))
  await mockBlocks(page, [])
  await page.goto('/quan-tri/thiet-bi/RTG-07/gan-block')
  await expect(page.getByText(assignForm.noBlocks, { exact: true })).toBeVisible()
  await expect(page.getByRole('checkbox')).toHaveCount(0)
  await expect(page.getByRole('link', { name: form.backToList, exact: true })).toHaveAttribute('href', '/quan-tri/thiet-bi')
  await page.getByRole('link', { name: assignForm.toBlocks, exact: true }).click()
  await expect(page).toHaveURL(/\/quan-tri\/cau-hinh-bai$/)
  await expect(page.getByText(common.blocks.empty, { exact: true })).toBeVisible()
  await context.close()
})

test('phản hồi về muộn: đang gửi đổi trạng thái thì "Sửa", "Gán block", nút trạng thái của mọi hàng và "Giữ nguyên" aria-disabled, bấm ép hay Esc không đổi gì; phản hồi về thì chip "Bảo trì", toast, các nút dùng lại được', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let current = [
    equipmentJson('QC15', 'STS'),
    equipmentJson('RTG-07', 'RTG', { blocks: ['F5'] }),
    equipmentJson('RTG-08', 'RTG'),
  ]
  await mockList(page, () => ({ json: listJson(current) }))
  const gate = deferred()
  const sent: string[] = []
  await page.route(
    (url) => /^\/api\/equipment\/[^/]+\/status$/.test(url.pathname),
    async (route) => {
      sent.push(new URL(route.request().url()).pathname)
      await gate.promise
      current = current.map((item) => (item.code === 'RTG-07' ? { ...item, status: 'MAINTENANCE' as const, version: 2 } : item))
      return route.fulfill({ json: current.find((item) => item.code === 'RTG-07') })
    },
  )
  await page.goto('/quan-tri/thiet-bi')

  await toMaintenance(page, 'RTG-07').click()
  await panel(page).getByRole('button', { name: statusActions.MAINTENANCE.submit, exact: true }).click()
  await expect(
    panel(page).getByRole('button', { name: statusActions.MAINTENANCE.submitting, exact: true }),
  ).toHaveAttribute('aria-busy', 'true')

  // Mọi nút thao tác của mọi hàng chờ, kể cả nút đã mở khối và "Giữ nguyên".
  const keep = button(page, statusActions.keep)
  for (const control of [
    editLink(page, 'QC15'),
    toMaintenance(page, 'QC15'),
    editLink(page, 'RTG-07'),
    assignLink(page, 'RTG-07'),
    toMaintenance(page, 'RTG-07'),
    editLink(page, 'RTG-08'),
    assignLink(page, 'RTG-08'),
    toMaintenance(page, 'RTG-08'),
    keep,
  ]) {
    await expect(control).toHaveAttribute('aria-disabled', 'true')
  }
  // Bấm ép, Esc: không mở khối khác, không đóng khối đang gửi, không rời bảng, không gửi thêm.
  await toMaintenance(page, 'QC15').click({ force: true })
  await toMaintenance(page, 'RTG-07').click({ force: true })
  await keep.click({ force: true })
  await keep.focus()
  await page.keyboard.press('Escape')
  await editLink(page, 'RTG-08').click({ force: true })
  await assignLink(page, 'RTG-08').click({ force: true })
  await expect(page).toHaveURL(LIST_URL)
  await expect(panel(page)).toHaveCount(1)
  await expect(panel(page)).toContainText(fill(statusActions.MAINTENANCE.question, { code: 'RTG-07' }))
  expect(sent).toEqual(['/api/equipment/RTG-07/status'])

  gate.resolve()
  await expect(panel(page)).toHaveCount(0)
  const row = rowOf(page, 'RTG-07')
  await expect(cell(row, 2).locator('[data-slot=chip][data-variant=paused]')).toHaveText(eq.status.MAINTENANCE)
  await expect(cell(row, 3)).toHaveText('F5')
  await expect(toast(page, fill(eq.toast.maintenance, { code: 'RTG-07' }))).toBeVisible()
  await expect(toActive(page, 'RTG-07')).toBeFocused()
  // Xong thì các nút dùng lại được.
  for (const control of [
    editLink(page, 'QC15'),
    toMaintenance(page, 'QC15'),
    editLink(page, 'RTG-07'),
    assignLink(page, 'RTG-07'),
    toActive(page, 'RTG-07'),
    editLink(page, 'RTG-08'),
    assignLink(page, 'RTG-08'),
    toMaintenance(page, 'RTG-08'),
  ]) {
    await expect(control).not.toHaveAttribute('aria-disabled', 'true')
  }
  await context.close()
})

test('401: thêm, sửa, gán block, đổi trạng thái nhận 401 NOT_AUTHENTICATED thì về trang đăng nhập, màn không hiện role=alert', async ({
  browser,
}) => {
  const cases: { name: string; path: string; act: (page: Page) => Promise<void> }[] = [
    {
      name: 'thêm',
      path: '/quan-tri/thiet-bi/them',
      act: async (page) => {
        await input(page, form.code).fill('E2E-401-1')
        await input(page, form.type).selectOption('RTG')
        await button(page, form.submitCreate).click()
      },
    },
    {
      name: 'sửa',
      path: '/quan-tri/thiet-bi/RTG-07',
      act: async (page) => {
        await input(page, form.code).fill('RTG-70')
        await button(page, form.submitUpdate).click()
      },
    },
    {
      name: 'gán block',
      path: '/quan-tri/thiet-bi/RTG-07/gan-block',
      act: async (page) => {
        await checkbox(page, 'F2').check()
        await button(page, assignForm.submit).click()
      },
    },
    {
      name: 'đổi trạng thái',
      path: '/quan-tri/thiet-bi',
      act: async (page) => {
        await toMaintenance(page, 'RTG-07').click()
        await panel(page).getByRole('button', { name: statusActions.MAINTENANCE.submit, exact: true }).click()
      },
    },
  ]
  for (const { name, path, act } of cases) {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    await mockList(page, () => ({ json: listJson([equipmentJson('QC15', 'STS'), equipmentJson('RTG-07', 'RTG', { blocks: ['F1'] })]) }))
    await mockBlocks(page)
    // Mọi lệnh ghi (POST/PATCH /api/equipment…, PUT …/blocks, POST …/status) trả 401.
    let rejected = false
    await page.route(
      (url) => url.pathname.startsWith('/api/equipment'),
      (route) => {
        if (route.request().method() === 'GET') return route.fallback()
        rejected = true
        return route.fulfill({ status: 401, json: NOT_AUTHENTICATED })
      },
    )
    // Giữ trang đăng nhập chờ một lúc: màn cũ còn hiện trong lúc chuyển trang.
    const gate = deferred()
    await mockSessionGone(page, () => rejected, gate.promise)
    await page.goto(path)
    await act(page)
    await expect.poll(() => rejected, name).toBe(true)
    // Màn còn hiện (form, hoặc khối đổi trạng thái) nhưng không có dòng lỗi.
    if (name === 'đổi trạng thái') await expect(panel(page), name).toHaveCount(1)
    else await expect(page.getByRole('form'), name).toBeVisible()
    await expect(page.getByRole('alert'), name).toHaveCount(0)
    gate.resolve()
    await expect(page, name).toHaveURL(/\/dang-nhap$/)
    await expect(page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }), name).toBeVisible()
    await expect(page.getByRole('alert'), name).toHaveCount(0)
    await context.close()
  }
})

// Dữ liệu giả chung của hai test "không cuộn ngang" (tách làm hai để mỗi test dưới hạn 30 giây
// khi máy tải nặng).
const LONGEST_CODE = 'E2E-ABCDEFGHIJKLMNOP'
const OVERFLOW_WIDTHS = [390, 1024, 1280, 1440] as const

async function mockOverflowData(page: Page) {
  await mockList(page, () => ({
    json: listJson([
      equipmentJson('QC15', 'STS', { status: 'MAINTENANCE' }),
      equipmentJson('RTG-07', 'RTG', { blocks: CODES }),
      equipmentJson(LONGEST_CODE, 'RTG', { status: 'MAINTENANCE', blocks: ['F5'] }),
    ]),
  }))
  await mockBlocks(page)
}

test('không cuộn ngang ở 390, 1024, 1280, 1440 px: D10 kể cả khối xác nhận; từ 1024 px bảng không bị cắt', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { width: 390, height: 844 })
  await mockOverflowData(page)
  for (const width of OVERFLOW_WIDTHS) {
    await page.setViewportSize({ width, height: 844 })
    await page.goto('/quan-tri/thiet-bi')
    await expect(bodyRows(page)).toHaveCount(3)
    await toMaintenance(page, 'RTG-07').click()
    await expect(queueNote(page)).toBeVisible()
    expect(await horizontalOverflow(page), `D10 cuộn ngang ở ${width}px`).toBe(0)
    if (width >= 1024) {
      // Từ 1024 px vùng bảng chỉ cắt (không cuộn): bảng phải vừa khung, nút cuối hàng nằm trọn.
      expect(await tableOverflow(page), `bảng bị cắt ở ${width}px`).toBeLessThanOrEqual(0)
      const region = await box(table(page))
      const last = await box(toActive(page, LONGEST_CODE))
      expect(last.x + last.width, `nút trạng thái bị cắt ở ${width}px`).toBeLessThanOrEqual(region.x + region.width)
    }
    // Khối xác nhận nằm trọn trong khung đang thấy của vùng bảng.
    const panelBox = await box(panel(page))
    const tableBox = await box(table(page))
    expect(panelBox.x + panelBox.width, `khối xác nhận tràn ở ${width}px`).toBeLessThanOrEqual(tableBox.x + tableBox.width)
  }
  await context.close()
})

test('không cuộn ngang ở 390, 1024, 1280, 1440 px: trang thêm, trang sửa (kèm dòng lỗi), trang gán block', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { width: 390, height: 844 })
  await mockOverflowData(page)
  for (const width of OVERFLOW_WIDTHS) {
    await page.setViewportSize({ width, height: 844 })
    for (const path of ['/quan-tri/thiet-bi/them', `/quan-tri/thiet-bi/${LONGEST_CODE}`]) {
      await page.goto(path)
      await input(page, form.code).fill('')
      await page.getByRole('button', { name: path.endsWith('them') ? form.submitCreate : form.submitUpdate, exact: true }).click()
      await expect(summary(page)).toBeVisible()
      expect(await horizontalOverflow(page), `${path} cuộn ngang ở ${width}px`).toBe(0)
    }

    await page.goto(`/quan-tri/thiet-bi/${LONGEST_CODE}/gan-block`)
    await expect(checkbox(page, 'H12')).toBeVisible()
    expect(await horizontalOverflow(page), `trang gán block cuộn ngang ở ${width}px`).toBe(0)
    const pickerBox = await box(picker(page))
    const h12 = await box(picker(page).locator('[data-block="H12"]'))
    expect(h12.x + h12.width, `ô H12 tràn ở ${width}px`).toBeLessThanOrEqual(pickerBox.x + pickerBox.width)
  }
  await context.close()
})
