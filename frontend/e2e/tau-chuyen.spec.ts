import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page, type Request } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { fillReason, reasonChoice } from './reason.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 2.3 phần B: D4 · Tàu/chuyến (/quan-tri/tau-chuyen), trang thêm
// (/quan-tri/tau-chuyen/them), trang sửa (/quan-tri/tau-chuyen/<id>), đếm ngược cut-off theo giờ
// máy chủ, nhãn S3 của nhật ký tàu/chuyến. Story 6.1 phần B: cột "Số lệnh" (`order_count`) và hai nút
// "Import danh sách dỡ"/"Import danh sách xếp" mở D8 với loại chọn sẵn. Repo chưa có unit test frontend, nên luật ở máy khách
// (rules.ts), giờ máy chủ (src/lib/server-clock.ts) và định dạng (src/lib/format.ts) được phủ ở
// đây.
//
// - Luồng thật (thêm, trùng, sửa, nhật ký) đi tới máy chủ thật với chuyến có tên tàu `E2E …`
//   riêng của từng test. API không xóa được chuyến: `scripts/check.sh e2e` chạy
//   `manage.py reset_e2e_vessel_visits` trước và sau Playwright để CSDL dev không giữ chuyến rác.
// - Đếm ngược, lệch đồng hồ, sửa trùng lúc, luồng lỗi, các trạng thái hiển thị: API giả bằng
//   page.route. `server_now` của GET /api/meta được thay bằng một mốc cố định (SERVER_NOW), nên
//   "bây giờ" của máy chủ biết trước; lệch đồng hồ máy khách dùng page.clock.
//
// Các test trong file chạy nối tiếp; không file e2e nào khác ghi chuyến. Mỗi vai trò đăng nhập
// một lần, ở test đầu tiên cần tới vai trò đó (`sessionOf`), các test sau dùng lại phiên. Chữ giao diện đọc từ file dịch; câu của máy
// chủ (mis/catalog/rules/vessel_visit.py, mis/common/errors.py) và cách viết đếm ngược (đã chốt ở
// spec, UX-DR55) ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  app: { documentTitle: string }
  form: { required: string }
  login: { username: string; password: string; submit: string }
  reasonField: { label: string }
  shell: { mainNav: string; screens: LabelMap; groups: { 'quan-tri': string } }
  x1: { forbidden: { heading: string }; notFound: { heading: string } }
  errors: { server: string }
  admin: { subnav: string }
  imports: { kind: string }
  audit: {
    tableLabel: string
    actions: LabelMap
    objectTypes: LabelMap
    fields: LabelMap
    empty: string
    filters: { group: string; object: string }
  }
  vesselVisits: {
    tableLabel: string
    columns: LabelMap
    berth: string
    create: string
    import: string
    importDischarge: string
    importLoad: string
    noOrderCount: string
    editLabel: string
    loading: string
    refreshError: string
    error: string
    retry: string
    partial: string
    empty: string
    toast: { created: string; updated: string }
    form: {
      createHeading: string
      editHeading: string
      vesselName: string
      voyageNo: string
      line: string
      berth: string
      berthPlaceholder: string
      schedule: string
      scheduleHint: string
      eta: string
      etb: string
      etd: string
      cutoff: string
      submitCreate: string
      submitUpdate: string
      cancel: string
      summaryCreate: string
      summaryUpdate: string
      reload: string
      loadError: string
      notFound: string
      backToList: string
      errors: LabelMap
    }
  }
}
const screens = common.shell.screens
const vv = common.vesselVisits
const form = vv.form
const errors = form.errors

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
const LIST_URL = /\/quan-tri\/tau-chuyen$/
const CREATE_URL = /\/quan-tri\/tau-chuyen\/them$/

// Câu của máy chủ.
const STALE_MESSAGE = 'Dữ liệu vừa được người khác sửa. Tải lại rồi thử lại.'
const VALIDATION_MESSAGE = 'Dữ liệu chưa hợp lệ. Kiểm lại các ô được đánh dấu.'
const VISIT_TAKEN = 'Tàu này đã có chuyến cùng số chuyến. Nhập số chuyến khác.'
/** Nhãn loại danh sách xếp ở ô "Loại dữ liệu" của D8 (mis/operations/vessel_list_imports.py). */
const LOAD_KIND_LABEL = 'Danh sách xếp'
const NOT_AUTHENTICATED = { code: 'NOT_AUTHENTICATED', message: 'Bạn chưa đăng nhập.', fields: {} }

/** "Bây giờ" của máy chủ trong các test dùng API giả: 10:00 15/11/2026 giờ Việt Nam. */
const SERVER_NOW = Date.parse('2026-11-15T03:00:00.000Z')
const MINUTE = 60_000
const HOUR = 60 * MINUTE

/** id ô của form (src/features/vessel-visits/vessel-visit-form-screens.tsx), theo thứ tự hiện. */
const IDS = {
  vessel_name: 'tau-chuyen-ten-tau',
  voyage_no: 'tau-chuyen-so-chuyen',
  line: 'tau-chuyen-hang-tau',
  berth: 'tau-chuyen-ben',
  eta: 'tau-chuyen-eta',
  etb: 'tau-chuyen-etb',
  etd: 'tau-chuyen-etd',
  cutoff: 'tau-chuyen-cut-off',
} as const
type Field = keyof typeof IDS
const FIELDS = Object.keys(IDS) as Field[]
const LABELS: Record<Field, string> = {
  vessel_name: form.vesselName,
  voyage_no: form.voyageNo,
  line: form.line,
  berth: form.berth,
  eta: form.eta,
  etb: form.etb,
  etd: form.etd,
  cutoff: form.cutoff,
}

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Dữ liệu
// ---------------------------------------------------------------------------------------

interface VisitJson {
  id: number
  vessel_name: string
  voyage_no: string
  line: string
  berth: number
  eta: string
  etb: string
  etd: string
  cutoff: string
  version: number
  /** Số lệnh chưa hủy của chuyến (story 6.1); null với vai trò không được xem. */
  order_count: number | null
}

function iso(time: number): string {
  return new Date(time).toISOString()
}

/** Một chuyến giả: lịch quanh SERVER_NOW, cut-off `cutoffIn` ms sau SERVER_NOW. */
function visitJson(id: number, vessel: string, voyage: string, extra: Partial<VisitJson> & { cutoffIn?: number } = {}): VisitJson {
  const { cutoffIn = 10 * HOUR, ...rest } = extra
  const cutoff = SERVER_NOW + cutoffIn
  return {
    id,
    vessel_name: vessel,
    voyage_no: voyage,
    line: 'MSC',
    berth: 1,
    eta: iso(cutoff - HOUR),
    etb: iso(cutoff + 2 * HOUR),
    etd: iso(cutoff + 20 * HOUR),
    cutoff: iso(cutoff),
    version: 1,
    order_count: 0,
    ...rest,
  }
}

function pageJson(items: readonly VisitJson[], count = items.length) {
  return { items, count }
}

/** Tên tàu riêng của một test: `E2E <5 ký tự>` (lệnh dọn xóa theo tiền tố "E2E "). */
function uniqueVessel(): string {
  return `E2E ${randomUUID().slice(0, 5).toUpperCase()}`
}

function code(visit: Pick<VisitJson, 'vessel_name' | 'voyage_no'>): string {
  return `${visit.vessel_name} / ${visit.voyage_no}`
}

function isVisitsApi(request: Request): boolean {
  return new URL(request.url()).pathname.startsWith('/api/vessel-visits')
}

/** GET /api/vessel-visits giả (lệnh ghi đi tiếp tới route khác hoặc máy chủ). */
async function mockList(page: Page, respond: () => { status?: number; json: unknown } | Promise<{ status?: number; json: unknown }>) {
  await page.route(
    (url) => url.pathname === '/api/vessel-visits',
    async (route) => {
      if (route.request().method() !== 'GET') return route.fallback()
      const answer = await respond()
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
}

/** GET /api/meta thật (đọc một lần lúc đặt route), chỉ thay `server_now` (độ lệch đồng hồ đo từ
 *  trường này). Trả tĩnh, không gọi máy chủ trong lúc route chạy: test đóng context khi meta còn
 *  đang tải cũng không lỗi. */
async function mockServerNow(page: Page, serverNow = SERVER_NOW) {
  const response = await page.request.get('/api/meta')
  expect(response.status(), 'GET /api/meta').toBe(200)
  const json = { ...((await response.json()) as Record<string, unknown>), server_now: iso(serverNow) }
  await page.route('**/api/meta', (route) => route.fulfill({ json }))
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

// ---------------------------------------------------------------------------------------
// API thật với phiên và token CSRF của context
// ---------------------------------------------------------------------------------------

async function csrfHeaders(context: BrowserContext): Promise<Record<string, string>> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  return { 'X-CSRFToken': token! }
}

async function listVisitsApi(context: BrowserContext): Promise<VisitJson[]> {
  const response = await context.request.get('/api/vessel-visits?limit=200')
  expect(response.status(), 'GET /api/vessel-visits').toBe(200)
  return ((await response.json()) as { items: VisitJson[] }).items
}

/** Thêm một chuyến thật (lịch tháng 1/2025, cut-off đã qua) qua API. */
async function createVisitApi(context: BrowserContext, vessel: string, voyage = '245N'): Promise<VisitJson> {
  const response = await context.request.post('/api/vessel-visits', {
    headers: await csrfHeaders(context),
    data: {
      vessel_name: vessel,
      voyage_no: voyage,
      line: 'MSC',
      berth: 2,
      eta: '2025-01-10T06:00:00+07:00',
      etb: '2025-01-10T09:00:00+07:00',
      etd: '2025-01-11T09:00:00+07:00',
      cutoff: '2025-01-10T05:00:00+07:00',
    },
  })
  expect(response.status(), `thêm ${vessel}: ${await response.text()}`).toBe(200)
  return (await response.json()) as VisitJson
}

// ---------------------------------------------------------------------------------------
// Tiện ích trang
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&')
}

/** Cookie phiên của vai trò: đăng nhập lần đầu cần tới (không đăng nhập cả 5 vai trò ngay đầu
 *  file, để lúc mọi worker cùng khởi động máy chủ dev bớt tải), rồi dùng lại. */
async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await login(page, SESSIONS[role].username, PASSWORD, role)
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
  // Phiên GATE mang sẵn làn (e2e/gate-lane.ts): mở ở khung hẹp thì không bị chuyển về /chon-lan.
  if (role === 'GATE') await selectGateLane(context)
  const state = (await context.storageState()).cookies
  cookies.set(role, state)
  await context.close()
  return state
}

async function openAs(browser: Browser, role: RoleKey, options: { viewport?: { width: number; height: number }; timezoneId?: string } = {}) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({
    viewport: options.viewport ?? DESKTOP,
    timezoneId: options.timezoneId,
    storageState: { cookies: saved, origins: [] },
  })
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
const table = (page: Page) => page.getByRole('region', { name: vv.tableLabel })
const bodyRows = (page: Page) => table(page).locator('tbody tr')
const rowOf = (page: Page, visitCode: string) =>
  bodyRows(page).filter({ has: page.locator('td:first-child', { hasText: new RegExp(`^${escapeRegExp(visitCode)}$`) }) })
const cell = (row: Locator, index: number) => row.locator('td').nth(index)
/** Cột của D4: 0 tàu, 1 hãng tàu, 2 bến, 3 ETA, 4 ETB, 5 ETD, 6 cut-off, 7 số lệnh, 8 "Sửa". */
const CUTOFF_COLUMN = 6
const ORDERS_COLUMN = 7
const warningChip = (row: Locator) => cell(row, CUTOFF_COLUMN).locator('[data-slot=chip][data-variant=warning]')
const createLink = (page: Page) => page.getByRole('link', { name: vv.create, exact: true })
/** Ba nút import của D4 (quyền `start_import`), theo thứ tự hiện. */
const importLinks = (page: Page) =>
  [vv.import, vv.importDischarge, vv.importLoad].map((name) => page.getByRole('link', { name, exact: true }))
const editLink = (page: Page, visitCode: string) => page.getByRole('link', { name: fill(vv.editLabel, { code: visitCode }), exact: true })
/** Ô bắt buộc theo nhãn ("Tên tàu (bắt buộc)"). */
const input = (page: Page, field: Field) => page.getByLabel(`${LABELS[field]} ${common.form.required}`, { exact: true })
const fieldError = (page: Page, field: Field) => page.locator(`#${IDS[field]}-loi`)
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const toast = (page: Page, text: string) => page.locator('[data-slot=toast]').filter({ hasText: text })
const summary = (page: Page) => page.getByRole('alert')
const auditRows = (page: Page) => page.getByRole('region', { name: common.audit.tableLabel }).locator('tbody tr')

/** Điền form (chỉ các ô được truyền); ngày giờ dạng "2025-01-15T14:00" (giờ Việt Nam). */
async function fillForm(page: Page, values: Partial<Record<Field, string>>) {
  for (const field of FIELDS) {
    const value = values[field]
    if (value === undefined) continue
    if (field === 'berth') await input(page, field).selectOption(value)
    else await input(page, field).fill(value)
  }
}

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

/** Ghi lại mọi request tới API chuyến của trang. */
function watchVisitsApi(page: Page): string[] {
  const seen: string[] = []
  page.on('request', (request) => {
    if (isVisitsApi(request)) seen.push(`${request.method()} ${request.url()}`)
  })
  return seen
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Menu, bảng
// ---------------------------------------------------------------------------------------

test('mở D4: "Quản trị" và /quan-tri mở D4, "Tàu/chuyến" là mục subnav đầu; bảng tàu "MSC ANNA / 245N", hãng tàu, "Bến 1", ETA/ETB/ETD giờ ngắn theo giờ Việt Nam, cut-off, "Sửa"; "Đang hiện n/tổng chuyến"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockServerNow(page)
  const anna = visitJson(990101, 'MSC ANNA', '245N', {
    line: 'MSC',
    berth: 1,
    eta: '2026-11-15T05:00:00Z',
    etb: '2026-11-15T07:00:00Z',
    etd: '2026-11-16T01:00:00Z',
    cutoff: '2026-11-15T01:00:00Z',
    order_count: 3,
  })
  const bella = visitJson(990102, 'CMA CGM BELLA', '0FL3RS1MA', { line: 'CMA CGM', berth: 2, cutoffIn: 30 * HOUR, order_count: 0 })
  await mockList(page, () => ({ json: pageJson([anna, bella], 250) }))
  await page.goto('/bai')
  await adminNavLink(page).click()

  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(screens['tau-chuyen'])
  await expect(heading(page)).toBeFocused()
  await expect(page).toHaveTitle(fill(common.app.documentTitle, { page: screens['tau-chuyen'] }))
  await expect(adminNavLink(page)).toHaveAttribute('aria-current', 'page')
  const items = subnav(page).getByRole('link')
  // D8 · Import (story 2.10 phần C) đứng ngay sau Tàu/chuyến, chỉ Điều độ/Quản trị.
  await expect(items).toHaveText([
    screens['tau-chuyen'],
    screens.import,
    screens['cau-hinh-bai'],
    screens['thiet-bi'],
    screens['tai-khoan'],
    screens['api-key'],
  ])
  await expect(items.first()).toHaveAttribute('aria-current', 'page')
  await expect(items.nth(1)).not.toHaveAttribute('aria-current', 'page')
  await expect(items.nth(2)).not.toHaveAttribute('aria-current', 'page')

  // Bảng: đủ cột theo thứ tự, ETA đang sắp tăng; dòng theo thứ tự máy chủ trả.
  await expect(table(page).getByRole('columnheader')).toHaveText(Object.values(vv.columns))
  await expect(table(page).getByRole('columnheader', { name: vv.columns.eta, exact: true })).toHaveAttribute('aria-sort', 'ascending')
  await expect(bodyRows(page).locator('td:first-child')).toHaveText([code(anna), code(bella)])
  const row = rowOf(page, 'MSC ANNA / 245N')
  // Giờ ngắn "giờ:phút ngày/tháng" theo giờ Việt Nam (trình duyệt để múi UTC).
  await expect(row.locator('td')).toHaveText([
    'MSC ANNA / 245N',
    'MSC',
    fill(vv.berth, { berth: 1 }),
    '12:00 15/11',
    '14:00 15/11',
    '08:00 16/11',
    'Đã qua cut-off · 08:00 15/11',
    '3',
    // Nút "Hủy chuyến" của story 6.6 phần B đứng sau "Sửa".
    'SửaHủy chuyến',
  ])
  await expect(cell(rowOf(page, code(bella)), 2)).toHaveText('Bến 2')
  await expect(cell(rowOf(page, code(bella)), ORDERS_COLUMN)).toHaveText('0')
  await expect(editLink(page, code(anna))).toHaveAttribute('href', '/quan-tri/tau-chuyen/990101')
  await expect(createLink(page)).toHaveAttribute('href', '/quan-tri/tau-chuyen/them')
  // Tổng lớn hơn số dòng: như D11.
  await expect(page.getByText(fill(vv.partial, { shown: 2, count: 250 }), { exact: true })).toBeVisible()

  // /quan-tri chuyển tới D4 (mục đầu của Quản trị).
  await page.goto('/quan-tri')
  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(screens['tau-chuyen'])
  await context.close()
})

// ---------------------------------------------------------------------------------------
// I/O Matrix
// ---------------------------------------------------------------------------------------

test('thêm (I/O): đủ trường, giờ đúng thứ tự thì về D4, toast, dòng mới đúng giờ Việt Nam; POST gửi chữ đã làm sạch, bến là số, giờ kèm +07:00', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const vessel = uniqueVessel()
  const visitCode = `${vessel} / 245N`
  await page.goto('/quan-tri/tau-chuyen')
  await createLink(page).click()
  await expect(page).toHaveURL(CREATE_URL)
  await expect(heading(page)).toHaveText(form.createHeading)
  await expect(heading(page)).toBeFocused()
  // Trang con: mục menu "Quản trị" và mục subnav "Tàu/chuyến" vẫn đang chọn.
  await expect(adminNavLink(page)).toHaveAttribute('aria-current', 'page')
  await expect(subnav(page).getByRole('link', { name: screens['tau-chuyen'] })).toHaveAttribute('aria-current', 'page')

  // Form một cột: tên tàu, số chuyến, hãng tàu, bến, rồi nhóm "Lịch tàu" (ETA, ETB, ETD, cut-off,
  // ô datetime-local); không có ô lý do; nút khác nút gửi là type="button".
  const formRegion = page.getByRole('form', { name: form.createHeading })
  const controls = formRegion.locator('input, select')
  await expect(controls).toHaveCount(FIELDS.length)
  for (const [index, field] of FIELDS.entries()) await expect(controls.nth(index)).toHaveAttribute('id', IDS[field])
  for (const field of ['eta', 'etb', 'etd', 'cutoff'] as const) {
    await expect(input(page, field)).toHaveAttribute('type', 'datetime-local')
  }
  const schedule = formRegion.getByRole('group', { name: form.schedule })
  await expect(schedule).toHaveAccessibleDescription(form.scheduleHint)
  await expect(schedule.locator('input')).toHaveCount(4)
  await expect(formRegion.getByLabel(common.reasonField.label)).toHaveCount(0)
  await expect(input(page, 'berth').locator('option')).toHaveText([form.berthPlaceholder, 'Bến 1', 'Bến 2'])
  await expect(button(page, form.cancel)).toHaveAttribute('type', 'button')
  await expect(button(page, form.submitCreate)).toHaveAttribute('type', 'submit')

  await fillForm(page, {
    vessel_name: `  ${vessel.toLowerCase().replace(' ', '   ')} `,
    voyage_no: ' 245n ',
    line: '  MSC  ',
    berth: '1',
    eta: '2025-01-15T12:00',
    etb: '2025-01-15T14:00',
    etd: '2025-01-16T08:00',
    cutoff: '2025-01-15T08:00',
  })
  const post = page.waitForRequest((request) => request.method() === 'POST' && new URL(request.url()).pathname === '/api/vessel-visits')
  await button(page, form.submitCreate).click()
  expect((await post).postDataJSON()).toEqual({
    vessel_name: vessel,
    voyage_no: '245N',
    line: 'MSC',
    berth: 1,
    eta: '2025-01-15T12:00:00+07:00',
    etb: '2025-01-15T14:00:00+07:00',
    etd: '2025-01-16T08:00:00+07:00',
    cutoff: '2025-01-15T08:00:00+07:00',
  })

  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(screens['tau-chuyen'])
  await expect(toast(page, fill(vv.toast.created, { code: visitCode }))).toBeVisible()
  await expect(rowOf(page, visitCode).locator('td')).toHaveText([
    visitCode,
    'MSC',
    'Bến 1',
    '12:00 15/01',
    '14:00 15/01',
    '08:00 16/01',
    'Đã qua cut-off · 08:00 15/01',
    '0',
    'SửaHủy chuyến',
  ])
  // Máy chủ lưu UTC: 12:00 giờ Việt Nam là 05:00 UTC.
  const saved = (await listVisitsApi(context)).find((visit) => visit.vessel_name === vessel)
  expect(saved, 'chuyến vừa thêm').toBeDefined()
  expect(Date.parse(saved!.eta)).toBe(Date.parse('2025-01-15T05:00:00Z'))
  expect(Date.parse(saved!.cutoff)).toBe(Date.parse('2025-01-15T01:00:00Z'))
  await context.close()
})

test('múi giờ trình duyệt (I/O): trình duyệt ở UTC hay New York, nhập 14:00 thì gửi …T14:00:00+07:00; trang sửa hiện giờ đã lưu theo giờ Việt Nam', async ({
  browser,
}) => {
  for (const timezoneId of ['UTC', 'America/New_York']) {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { timezoneId })
    const visit = visitJson(990201, 'MSC ANNA', '245N', {
      eta: '2026-11-15T05:00:00Z',
      etb: '2026-11-15T07:00:00Z',
      etd: '2026-11-16T01:00:00Z',
      cutoff: '2026-11-15T01:00:00Z',
    })
    await mockList(page, () => ({ json: pageJson([visit]) }))
    const bodies: unknown[] = []
    await page.route(
      (url) => url.pathname.startsWith('/api/vessel-visits'),
      async (route) => {
        if (route.request().method() === 'GET') return route.fallback()
        bodies.push(route.request().postDataJSON())
        return route.fulfill({ json: { ...visit, id: 990202, version: 2 } })
      },
    )
    expect(await page.evaluate<string>('Intl.DateTimeFormat().resolvedOptions().timeZone'), 'múi trình duyệt').toBe(timezoneId)

    await page.goto('/quan-tri/tau-chuyen/them')
    await fillForm(page, {
      vessel_name: 'MSC ANNA',
      voyage_no: '246S',
      line: 'MSC',
      berth: '2',
      eta: '2026-11-15T12:00',
      etb: '2026-11-15T14:00',
      etd: '2026-11-16T08:00',
      cutoff: '2026-11-15T08:00',
    })
    await button(page, form.submitCreate).click()
    await expect(page, timezoneId).toHaveURL(LIST_URL)
    expect(bodies[0], timezoneId).toMatchObject({
      eta: '2026-11-15T12:00:00+07:00',
      etb: '2026-11-15T14:00:00+07:00',
      etd: '2026-11-16T08:00:00+07:00',
      cutoff: '2026-11-15T08:00:00+07:00',
    })

    // Trang sửa: giờ UTC đã lưu hiện theo giờ Việt Nam (07:00 UTC là 14:00).
    await page.goto('/quan-tri/tau-chuyen/990201')
    await expect(input(page, 'eta'), timezoneId).toHaveValue('2026-11-15T12:00')
    await expect(input(page, 'etb')).toHaveValue('2026-11-15T14:00')
    await expect(input(page, 'etd')).toHaveValue('2026-11-16T08:00')
    await expect(input(page, 'cutoff')).toHaveValue('2026-11-15T08:00')
    await expect(input(page, 'berth')).toHaveValue('1')
    // Đổi ETB sang 15:30: PATCH chỉ gửi version và ETB, kèm +07:00.
    await input(page, 'etb').fill('2026-11-15T15:30')
    await button(page, form.submitUpdate).click()
    await expect(page).toHaveURL(LIST_URL)
    expect(bodies[1], timezoneId).toEqual({ version: 1, etb: '2026-11-15T15:30:00+07:00' })
    await context.close()
  }
})

test('sai luật (I/O): thiếu trường, ETB trước ETA, ETD trước ETB, cut-off từ ETB trở đi, số chuyến sai, tên quá dài thì lỗi dưới đúng ô, không gửi; 422 fields của máy chủ hiện đúng ô', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  // POST giả: máy chủ trả 422 theo trường (không thêm chuyến nào).
  const posts: unknown[] = []
  await page.route(
    (url) => url.pathname === '/api/vessel-visits',
    (route) => {
      if (route.request().method() !== 'POST') return route.fallback()
      posts.push(route.request().postDataJSON())
      return route.fulfill({
        status: 422,
        json: {
          code: 'VALIDATION_ERROR',
          message: VALIDATION_MESSAGE,
          fields: { line: ['Có ký tự không hợp lệ.'], etd: ['ETD phải bằng hoặc sau ETB.'] },
        },
      })
    },
  )
  await page.goto('/quan-tri/tau-chuyen/them')

  // Gửi form trống: dòng tổng nhận focus, có link tới cả 8 ô theo thứ tự; lỗi dưới từng ô.
  await button(page, form.submitCreate).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toContainText(form.summaryCreate)
  await expect(summary(page).getByRole('link')).toHaveText(FIELDS.map((field) => LABELS[field]))
  const required: Record<Field, string> = {
    vessel_name: errors.vesselNameRequired,
    voyage_no: errors.voyageNoRequired,
    line: errors.lineRequired,
    berth: errors.berthRequired,
    eta: errors.etaRequired,
    etb: errors.etbRequired,
    etd: errors.etdRequired,
    cutoff: errors.cutoffRequired,
  }
  for (const field of FIELDS) {
    await expect(fieldError(page, field), field).toHaveText(required[field])
    await expect(input(page, field)).toHaveAttribute('aria-invalid', 'true')
  }
  await summary(page).getByRole('link', { name: LABELS.cutoff, exact: true }).click()
  await expect(input(page, 'cutoff')).toBeFocused()

  // Kiểm khi rời ô: số chuyến không có chữ hay số, tên tàu quá 60 ký tự.
  await fillForm(page, { voyage_no: '--//' })
  await input(page, 'voyage_no').blur()
  await expect(fieldError(page, 'voyage_no')).toHaveText(fill(errors.voyageNoInvalid, { max: 20 }))
  await fillForm(page, { vessel_name: 'A'.repeat(61) })
  await input(page, 'vessel_name').blur()
  await expect(fieldError(page, 'vessel_name')).toHaveText(fill(errors.tooLong, { max: 60 }))
  // Khoảng trắng thừa và chữ thường hợp lệ (máy chủ gộp khoảng trắng, viết hoa).
  await fillForm(page, { vessel_name: '  msc   anna ', voyage_no: ' 245n ' })
  await input(page, 'voyage_no').blur()
  await input(page, 'vessel_name').blur()
  await expect(fieldError(page, 'vessel_name')).toHaveCount(0)
  await expect(fieldError(page, 'voyage_no')).toHaveCount(0)

  // Thứ tự: ETB trước ETA thì lỗi ở ETB (ô đứng sau); rời ô ETA cũng kiểm lại ETB.
  await fillForm(page, { eta: '2026-11-15T14:00', etb: '2026-11-15T12:00' })
  await input(page, 'etb').blur()
  await expect(fieldError(page, 'etb')).toHaveText(errors.etbBeforeEta)
  await expect(fieldError(page, 'eta')).toHaveCount(0)
  await fillForm(page, { eta: '2026-11-15T11:00' })
  await input(page, 'eta').blur()
  await expect(fieldError(page, 'etb')).toHaveCount(0)
  // ETB bằng ETA là hợp lệ.
  await fillForm(page, { eta: '2026-11-15T12:00' })
  await input(page, 'eta').blur()
  await expect(fieldError(page, 'etb')).toHaveCount(0)
  // ETD trước ETB: lỗi ở ETD.
  await fillForm(page, { etd: '2026-11-15T11:59' })
  await input(page, 'etd').blur()
  await expect(fieldError(page, 'etd')).toHaveText(errors.etdBeforeEtb)
  // Cut-off bằng ETB, rồi sau ETB: lỗi ở cut-off; trước ETB thì hết lỗi.
  for (const value of ['2026-11-15T12:00', '2026-11-15T13:00']) {
    await fillForm(page, { cutoff: value })
    await input(page, 'cutoff').blur()
    await expect(fieldError(page, 'cutoff'), value).toHaveText(errors.cutoffNotBeforeEtb)
  }
  await fillForm(page, { cutoff: '2026-11-15T11:59' })
  await input(page, 'cutoff').blur()
  await expect(fieldError(page, 'cutoff')).toHaveCount(0)

  // Gửi khi còn lỗi (ETD, các ô trống): không gửi gì.
  await button(page, form.submitCreate).click()
  await expect(summary(page).getByRole('link')).toHaveText([LABELS.line, LABELS.berth, LABELS.etd])
  expect(posts).toEqual([])

  // Đủ và đúng thứ tự: gửi; máy chủ trả 422 theo trường thì lỗi dưới đúng ô, dữ liệu giữ nguyên,
  // dòng tổng chỉ liệt kê ô lỗi (không lặp câu chung của máy chủ).
  await fillForm(page, { line: 'MSC', berth: '2', etd: '2026-11-16T08:00' })
  await button(page, form.submitCreate).click()
  await expect(fieldError(page, 'line')).toHaveText('Có ký tự không hợp lệ.')
  await expect(fieldError(page, 'etd')).toHaveText('ETD phải bằng hoặc sau ETB.')
  await expect(summary(page)).toBeFocused()
  await expect(summary(page).getByRole('link')).toHaveText([LABELS.line, LABELS.etd])
  await expect(summary(page)).not.toContainText(VALIDATION_MESSAGE)
  await expect(input(page, 'vessel_name')).toHaveValue('  msc   anna ')
  await expect(input(page, 'etd')).toHaveValue('2026-11-16T08:00')
  expect(posts).toHaveLength(1)
  expect(posts[0]).toMatchObject({ vessel_name: 'MSC ANNA', voyage_no: '245N', berth: 2, cutoff: '2026-11-15T11:59:00+07:00' })
  await context.close()
})

test('trùng (I/O): tàu + số chuyến đã có (gõ chữ thường) thì lỗi 422 của máy chủ dưới ô số chuyến, ở cả trang thêm và trang sửa', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const existing = await createVisitApi(context, uniqueVessel())
  await page.goto('/quan-tri/tau-chuyen/them')
  await fillForm(page, {
    vessel_name: existing.vessel_name.toLowerCase(),
    voyage_no: existing.voyage_no.toLowerCase(),
    line: 'MSC',
    berth: '1',
    eta: '2025-02-01T06:00',
    etb: '2025-02-01T09:00',
    etd: '2025-02-02T09:00',
    cutoff: '2025-02-01T05:00',
  })
  await button(page, form.submitCreate).click()
  await expect(fieldError(page, 'voyage_no')).toHaveText(VISIT_TAKEN)
  await expect(summary(page)).toBeFocused()
  await expect(summary(page).getByRole('link')).toHaveText([LABELS.voyage_no])
  await expect(input(page, 'voyage_no')).toHaveValue(existing.voyage_no.toLowerCase())
  expect((await listVisitsApi(context)).filter((visit) => visit.vessel_name === existing.vessel_name)).toHaveLength(1)

  // Trang sửa: đổi chuyến khác sang cặp đã có cũng là lỗi dưới ô số chuyến.
  const other = await createVisitApi(context, existing.vessel_name, '246S')
  await page.goto(`/quan-tri/tau-chuyen/${other.id}`)
  await expect(input(page, 'voyage_no')).toHaveValue('246S')
  await fillForm(page, { voyage_no: existing.voyage_no })
  await button(page, form.submitUpdate).click()
  await expect(fieldError(page, 'voyage_no')).toHaveText(VISIT_TAKEN)
  await expect(summary(page)).toContainText(form.summaryUpdate)
  await context.close()
})

test('sửa: "Sửa" mở trang sửa; "Hủy" về D4 không gửi; đổi cut-off thì PATCH chỉ gửi version và cut-off, về D4 kèm toast, dòng mang giờ mới; S3 có "Sửa chuyến", "Tàu/chuyến <tàu> / 245N", giờ trước/sau theo giờ Việt Nam', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const created = await createVisitApi(context, uniqueVessel())
  const visitCode = code(created)
  await page.goto('/quan-tri/tau-chuyen')
  await editLink(page, visitCode).click()
  await expect(page).toHaveURL(new RegExp(`/quan-tri/tau-chuyen/${created.id}$`))
  await expect(heading(page)).toHaveText(form.editHeading)
  await expect(heading(page)).toBeFocused()
  await expect(subnav(page).getByRole('link', { name: screens['tau-chuyen'] })).toHaveAttribute('aria-current', 'page')
  await expect(input(page, 'vessel_name')).toHaveValue(created.vessel_name)
  await expect(input(page, 'berth')).toHaveValue('2')
  await expect(input(page, 'cutoff')).toHaveValue('2025-01-10T05:00')

  const patches: unknown[] = []
  page.on('request', (request) => {
    if (request.method() === 'PATCH' && isVisitsApi(request)) patches.push(request.postDataJSON())
  })
  await fillForm(page, { cutoff: '2025-01-10T06:30' })
  await button(page, form.cancel).click()
  await expect(page).toHaveURL(LIST_URL)
  expect(patches).toEqual([])

  await editLink(page, visitCode).click()
  // Chữ thường, khoảng trắng thừa ở tên tàu: sau khi làm sạch là không đổi, không gửi.
  await fillForm(page, { vessel_name: `  ${created.vessel_name.toLowerCase()} `, cutoff: '2025-01-10T06:30' })
  await button(page, form.submitUpdate).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(toast(page, fill(vv.toast.updated, { code: visitCode }))).toBeVisible()
  expect(patches).toEqual([{ version: created.version, cutoff: '2025-01-10T06:30:00+07:00' }])
  await expect(cell(rowOf(page, visitCode), CUTOFF_COLUMN)).toHaveText('Đã qua cut-off · 06:30 10/01')

  // S3: lọc qua chip "Đối tượng" có lựa chọn "Tàu/chuyến" (object_type=VesselVisit).
  await page.goto('/nhat-ky')
  const filters = page.getByRole('group', { name: common.audit.filters.group })
  await filters.getByRole('button', { name: common.audit.filters.object, exact: true }).click()
  const filtered = page.waitForRequest((request) => {
    const url = new URL(request.url())
    return url.pathname === '/api/audit-entries' && url.searchParams.get('object_type') === 'VesselVisit'
  })
  await page
    .getByRole('dialog', { name: common.audit.filters.object })
    .getByRole('button', { name: common.audit.objectTypes.VesselVisit, exact: true })
    .click()
  await filtered
  await expect(page).toHaveURL(/loai-doi-tuong=VesselVisit/)

  // Mới nhất trước: lần sửa cut-off, rồi lần thêm. Giờ trước/sau theo giờ Việt Nam (trình duyệt
  // để múi UTC): 05:00 giờ Việt Nam là 22:00 UTC ngày trước.
  const object = `${common.audit.objectTypes.VesselVisit} ${visitCode}`
  const rows = auditRows(page).filter({ hasText: object })
  await expect(cell(rows.first(), 2)).toHaveText(common.audit.actions.VESSEL_VISIT_UPDATE)
  await expect(cell(rows.first(), 3)).toContainText(object)
  await expect(cell(rows.first(), 4).getByRole('listitem')).toHaveText([
    `${common.audit.fields.cutoff}: 05:00:00 10/01/2025 → 06:30:00 10/01/2025`,
  ])
  await expect(cell(rows.nth(1), 2)).toHaveText(common.audit.actions.VESSEL_VISIT_CREATE)
  await context.close()
})

test('sửa trùng lúc (I/O): version cũ thì câu của máy chủ ở đầu form kèm "Tải lại"; tải lại thì form theo bản mới, lưu gửi version mới', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = visitJson(990301, 'MSC ANNA', '245N', { version: 3, line: 'MSC' })
  await mockList(page, () => ({ json: pageJson([visitJson(990300, 'CMA CGM BELLA', '1'), server]) }))
  const patches: Record<string, unknown>[] = []
  await page.route('**/api/vessel-visits/990301', async (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback()
    const body = route.request().postDataJSON() as Record<string, unknown> & { version: number }
    patches.push(body)
    if (body.version !== server.version) {
      return route.fulfill({ status: 409, json: { code: 'STALE_VERSION', message: STALE_MESSAGE, fields: {} } })
    }
    Object.assign(server, body, { version: server.version + 1 })
    return route.fulfill({ json: server })
  })
  await page.goto('/quan-tri/tau-chuyen/990301')
  await expect(input(page, 'line')).toHaveValue('MSC')

  // Trang sửa, luật kiểm trên bản sau khi sửa: chỉ đổi ETA sang sau ETB đã lưu (22:00 15/11) thì
  // lỗi ở ô ETB (ô không đổi), không gửi PATCH. Đặt lại ETA cũ thì hết lỗi.
  await expect(input(page, 'eta')).toHaveValue('2026-11-15T19:00')
  await expect(input(page, 'etb')).toHaveValue('2026-11-15T22:00')
  // Rời ô trước khi bấm, như các form khác: lỗi khi rời ô hiện dòng tổng, làm nút dịch xuống.
  await fillForm(page, { eta: '2026-11-15T23:00' })
  await input(page, 'eta').blur()
  await expect(fieldError(page, 'etb')).toHaveText(errors.etbBeforeEta)
  await button(page, form.submitUpdate).click()
  await expect(fieldError(page, 'etb')).toHaveText(errors.etbBeforeEta)
  await expect(summary(page)).toBeFocused()
  await expect(summary(page).getByRole('link')).toHaveText([LABELS.etb])
  expect(patches).toEqual([])
  await fillForm(page, { eta: '2026-11-15T19:00' })
  await input(page, 'eta').blur()
  await expect(fieldError(page, 'etb')).toHaveCount(0)

  // Người khác vừa sửa chuyến (đổi hãng tàu): máy chủ đã sang version 4.
  Object.assign(server, { version: 4, line: 'MSC Mediterranean' })
  await fillForm(page, { voyage_no: '245s' })
  await button(page, form.submitUpdate).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toContainText(STALE_MESSAGE)
  await expect(input(page, 'voyage_no')).toHaveValue('245s')
  expect(patches).toEqual([{ version: 3, voyage_no: '245S' }])

  // "Tải lại": form dựng lại theo bản mới (bỏ thay đổi đang nhập), focus vào ô đầu; chỉ đọc lại,
  // không gửi form.
  const reload = summary(page).getByRole('button', { name: form.reload, exact: true })
  await expect(reload).toHaveAttribute('type', 'button')
  await reload.click()
  await expect(input(page, 'line')).toHaveValue('MSC Mediterranean')
  await expect(input(page, 'voyage_no')).toHaveValue('245N')
  await expect(input(page, 'vessel_name')).toBeFocused()
  await expect(summary(page)).toHaveCount(0)
  expect(patches).toHaveLength(1)

  await fillForm(page, { voyage_no: '245S' })
  await button(page, form.submitUpdate).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(toast(page, fill(vv.toast.updated, { code: 'MSC ANNA / 245S' }))).toBeVisible()
  expect(patches[1]).toEqual({ version: 4, voyage_no: '245S' })
  await context.close()
})

test('số lệnh và nút import danh sách (I/O, story 6.1): cột "Số lệnh" sau cut-off, căn phải ("3", "0", null là "—"); DA có "Import từ file", "Import danh sách dỡ", "Import danh sách xếp" mở D8 với loại chọn sẵn', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockServerNow(page)
  const many = visitJson(990301, 'MSC ANNA', '301N', { order_count: 3 })
  const none = visitJson(990302, 'MSC ANNA', '302N', { order_count: 0 })
  // Phòng hờ: máy chủ chỉ trả null cho vai trò không mở được D4.
  const hidden = visitJson(990303, 'MSC ANNA', '303N', { order_count: null })
  await mockList(page, () => ({ json: pageJson([many, none, hidden]) }))
  await page.goto('/quan-tri/tau-chuyen')
  await expect(bodyRows(page)).toHaveCount(3)

  const headers = table(page).getByRole('columnheader')
  await expect(headers.nth(CUTOFF_COLUMN)).toHaveText(vv.columns.cutoff)
  await expect(headers.nth(ORDERS_COLUMN)).toHaveText(vv.columns.orders)
  await expect(cell(rowOf(page, code(many)), ORDERS_COLUMN)).toHaveText('3')
  await expect(cell(rowOf(page, code(none)), ORDERS_COLUMN)).toHaveText('0')
  await expect(cell(rowOf(page, code(hidden)), ORDERS_COLUMN)).toHaveText(vv.noOrderCount)
  await expect(cell(rowOf(page, code(many)), ORDERS_COLUMN)).toHaveCSS('text-align', 'right')
  await expect(cell(rowOf(page, code(many)), ORDERS_COLUMN)).toHaveCSS('font-variant-numeric', 'tabular-nums')

  // Ba nút import, mỗi nút chọn sẵn đúng loại qua `?loai=`.
  const [visits, discharge, load] = importLinks(page)
  await expect(visits).toHaveAttribute('href', '/quan-tri/import?loai=VESSEL_VISITS')
  await expect(discharge).toHaveAttribute('href', '/quan-tri/import?loai=DISCHARGE_LIST')
  await expect(load).toHaveAttribute('href', '/quan-tri/import?loai=LOAD_LIST')

  // "Import danh sách xếp": D8 với "Danh sách xếp" chọn sẵn (loại do máy chủ thật trả).
  await load.click()
  await expect(page).toHaveURL(/\/quan-tri\/import\?loai=LOAD_LIST$/)
  await expect(heading(page)).toHaveText(screens.import)
  const kind = page.getByLabel(common.imports.kind, { exact: true })
  await expect(kind).toHaveValue('LOAD_LIST')
  await expect(kind.locator('option:checked')).toHaveText(LOAD_KIND_LABEL)
  await context.close()
})

test('đếm ngược (I/O, AC): theo giờ máy chủ, còn ≤ 6 giờ là chip-warning ("còn 4 giờ 20 phút · 14:20 15/11", "còn 5 giờ", "còn 45 phút"); 30 giờ, 3 ngày, đã qua là chữ thường; không nằm trong vùng aria-live', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const meta = (await (await page.request.get('/api/meta')).json()) as { cutoff_warning_hours: number }
  expect(meta.cutoff_warning_hours, 'ngưỡng MIS_CUTOFF_WARNING_HOURS').toBe(6)
  await mockServerNow(page)
  // Cut-off tính từ SERVER_NOW (10:00 15/11 giờ Việt Nam).
  const cases: [string, number, string, boolean][] = [
    ['A1', 4 * HOUR + 20 * MINUTE, 'còn 4 giờ 20 phút · 14:20 15/11', true],
    ['A2', 5 * HOUR, 'còn 5 giờ · 15:00 15/11', true],
    ['A3', 45 * MINUTE, 'còn 45 phút · 10:45 15/11', true],
    ['A4', 6 * HOUR, 'còn 6 giờ · 16:00 15/11', true],
    ['A5', 6 * HOUR + MINUTE, 'còn 6 giờ 1 phút · 16:01 15/11', false],
    ['A6', 30 * HOUR, 'còn 30 giờ · 16:00 16/11', false],
    ['A7', 3 * 24 * HOUR + 2 * HOUR, 'còn 3 ngày 2 giờ · 12:00 18/11', false],
    ['A8', 48 * HOUR, 'còn 2 ngày · 10:00 17/11', false],
    ['A9', -HOUR, 'Đã qua cut-off · 09:00 15/11', false],
  ]
  await mockList(page, () => ({
    json: pageJson(cases.map(([voyage, cutoffIn], index) => visitJson(990400 + index, 'MSC ANNA', voyage, { cutoffIn }))),
  }))
  await page.goto('/quan-tri/tau-chuyen')
  await expect(bodyRows(page)).toHaveCount(cases.length)
  for (const [voyage, , text, warning] of cases) {
    const row = rowOf(page, `MSC ANNA / ${voyage}`)
    await expect(cell(row, CUTOFF_COLUMN), voyage).toHaveText(text)
    await expect(warningChip(row), voyage).toHaveCount(warning ? 1 : 0)
    if (warning) await expect(warningChip(row)).toHaveText(text)
  }
  // Chip có icon (không chỉ có màu).
  await expect(warningChip(rowOf(page, 'MSC ANNA / A1')).locator('svg')).toHaveCount(1)
  // Bảng (và đếm ngược) không nằm trong vùng aria-live hay role=status.
  expect(
    await page.evaluate<boolean>(
      "document.querySelector('[data-slot=data-table]').closest('[aria-live], [role=status], [role=log], [role=alert]') === null",
    ),
  ).toBe(true)
  await expect(table(page).locator('[aria-live]')).toHaveCount(0)
  await context.close()
})

test('lệch đồng hồ (I/O): máy khách nhanh 2 giờ so với máy chủ thì đếm ngược theo giờ máy chủ; tự cập nhật mỗi phút', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  // Đồng hồ trình duyệt nhanh 2 giờ: 12:00 15/11 giờ Việt Nam, trong khi máy chủ là 10:00.
  await page.clock.install({ time: new Date(SERVER_NOW + 2 * HOUR) })
  await mockServerNow(page)
  await mockList(page, () => ({
    json: pageJson([
      visitJson(990501, 'MSC ANNA', '245N', { cutoffIn: 4 * HOUR + 20 * MINUTE }),
      visitJson(990502, 'MSC ANNA', '246S', { cutoffIn: 45 * MINUTE }),
      visitJson(990503, 'MSC ANNA', '247N', { cutoffIn: 90 * MINUTE + 30 * HOUR }),
    ]),
  }))
  await page.goto('/quan-tri/tau-chuyen')
  const anna = rowOf(page, 'MSC ANNA / 245N')
  // Theo đồng hồ máy khách sẽ là "còn 2 giờ 20 phút"; theo máy chủ là 4 giờ 20 phút.
  await expect(warningChip(anna)).toHaveText('còn 4 giờ 20 phút · 14:20 15/11')
  await expect(cell(rowOf(page, 'MSC ANNA / 246S'), CUTOFF_COLUMN)).toHaveText('còn 45 phút · 10:45 15/11')
  await expect(cell(rowOf(page, 'MSC ANNA / 247N'), CUTOFF_COLUMN)).toHaveText('còn 31 giờ 30 phút · 17:30 16/11')
  const listCalls = watchVisitsApi(page)

  // Một phút sau: chữ tự đổi, không đọc lại API.
  await page.clock.runFor(MINUTE)
  await expect(warningChip(anna)).toHaveText('còn 4 giờ 19 phút · 14:20 15/11')
  await expect(cell(rowOf(page, 'MSC ANNA / 246S'), CUTOFF_COLUMN)).toHaveText('còn 44 phút · 10:45 15/11')
  // 44 phút sau nữa (như máy ngủ rồi mở lại: hẹn giờ đến hạn chạy một lần): cut-off 10:45 đã
  // qua, chip thành chữ thường.
  await page.clock.fastForward(44 * MINUTE)
  await expect(cell(rowOf(page, 'MSC ANNA / 246S'), CUTOFF_COLUMN)).toHaveText('Đã qua cut-off · 10:45 15/11')
  await expect(warningChip(rowOf(page, 'MSC ANNA / 246S'))).toHaveCount(0)
  await expect(warningChip(anna)).toHaveText('còn 3 giờ 35 phút · 14:20 15/11')
  expect(listCalls).toEqual([])
  await context.close()
})

test('Quản lý (I/O): D4 chỉ xem (không nút thêm, không nút import, không cột "Sửa"; có cột "Số lệnh"); trang con thấy X1, không gọi API chuyến; API ghi 403; chưa có chuyến thì chỉ câu', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  // API đọc thật: Quản lý được xem.
  expect((await page.request.get('/api/vessel-visits')).status()).toBe(200)

  const state = { items: [visitJson(990601, 'MSC ANNA', '245N', { cutoffIn: 2 * HOUR, order_count: 2 })] }
  await mockList(page, () => ({ json: pageJson(state.items) }))
  await page.goto(SESSIONS.MANAGER.home)
  await adminNavLink(page).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(screens['tau-chuyen'])
  await expect(subnav(page).getByRole('link')).toHaveText([screens['tau-chuyen'], screens['cau-hinh-bai'], screens['thiet-bi']])

  // Chỉ xem: không cột thao tác, không nút thêm, không link hay nút trong bảng.
  await expect(bodyRows(page)).toHaveCount(1)
  const { actions, ...readColumns } = vv.columns
  expect(actions).toBeTruthy()
  await expect(table(page).getByRole('columnheader')).toHaveText(Object.values(readColumns))
  await expect(cell(rowOf(page, 'MSC ANNA / 245N'), ORDERS_COLUMN)).toHaveText('2')
  await expect(createLink(page)).toHaveCount(0)
  // Không có quyền `start_import`: không nút import nào (ẩn hẳn).
  for (const link of importLinks(page)) await expect(link).toHaveCount(0)
  await expect(table(page).getByRole('link')).toHaveCount(0)
  await expect(table(page).getByRole('button')).toHaveCount(0)

  // Mở thẳng trang con: X1 "không có quyền", không gọi API chuyến.
  const seen = watchVisitsApi(page)
  for (const path of ['them', '990601', 'abc']) {
    await page.goto(`/quan-tri/tau-chuyen/${path}`)
    await expect(heading(page), path).toHaveText(common.x1.forbidden.heading)
  }
  await page.waitForLoadState('networkidle')
  expect(seen).toEqual([])

  // API ghi thật: 403.
  const headers = await csrfHeaders(context)
  expect((await page.request.post('/api/vessel-visits', { headers, data: {} })).status()).toBe(403)
  expect((await page.request.patch('/api/vessel-visits/1', { headers, data: { version: 1 } })).status()).toBe(403)

  // Chưa có chuyến: chỉ câu, không có nút.
  state.items = []
  await page.goto('/quan-tri/tau-chuyen')
  await expect(page.getByText(vv.empty, { exact: true })).toBeVisible()
  await expect(createLink(page)).toHaveCount(0)
  for (const link of importLinks(page)) await expect(link).toHaveCount(0)
  await context.close()
})

test('vai trò khác (Cổng, Lái RTG, Khách hàng): D4 và trang con thấy X1, không có mục "Quản trị", không gọi API chuyến', async ({
  browser,
}) => {
  for (const role of OTHER_ROLES) {
    const { context, page } = await openAs(browser, role)
    const seen = watchVisitsApi(page)
    for (const path of ['/quan-tri/tau-chuyen', '/quan-tri/tau-chuyen/them', '/quan-tri/tau-chuyen/1']) {
      await page.goto(path)
      await expect(heading(page), `${role} ${path}`).toHaveText(common.x1.forbidden.heading)
      await expect(page).toHaveURL(new RegExp(`${path}$`))
      await expect(page.getByRole('link', { name: common.shell.groups['quan-tri'], exact: true })).toHaveCount(0)
    }
    await page.waitForLoadState('networkidle')
    expect(seen, role).toEqual([])
    await context.close()
  }
})

test('S3 (nhật ký giả): thêm và sửa chuyến hiện "Thêm chuyến", "Sửa chuyến", "Tàu/chuyến MSC ANNA / 245N", nhãn trường tiếng Việt, giờ theo giờ Việt Nam', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const entry = (id: number, action: string, before: unknown, after: unknown) => ({
    id,
    occurred_at: '2026-11-23T03:00:00Z',
    actor_kind: 'USER',
    actor_id: 7,
    actor_label: SESSIONS.DISPATCHER_ADMIN.username,
    on_behalf_of: null,
    action,
    object_type: 'VesselVisit',
    object_id: 12,
    object_code: 'MSC ANNA / 245N',
    before,
    after,
    reason: '',
    correlation_id: '3f1d2c4b-5a6e-4f70-8b91-a2b3c4d5e6f7',
  })
  const entries = [
    entry(9102, 'VESSEL_VISIT_UPDATE', { cutoff: '2026-11-15T01:00:00+00:00', berth: 1 }, { cutoff: '2026-11-15T02:30:00+00:00', berth: 2 }),
    entry(9101, 'VESSEL_VISIT_CREATE', null, {
      vessel_name: 'MSC ANNA',
      voyage_no: '245N',
      line: 'MSC',
      berth: 1,
      eta: '2026-11-15T05:00:00+00:00',
      etb: '2026-11-15T07:00:00+00:00',
      etd: '2026-11-16T01:00:00+00:00',
      cutoff: '2026-11-15T01:00:00+00:00',
    }),
  ]
  await page.route('**/api/audit-entries*', (route) => route.fulfill({ json: { items: entries, next_cursor: null } }))
  await page.goto('/nhat-ky?loai-doi-tuong=VesselVisit')

  const fields = common.audit.fields
  const empty = common.audit.empty
  await expect(auditRows(page)).toHaveCount(2)
  const update = auditRows(page).nth(0)
  await expect(cell(update, 2)).toHaveText(common.audit.actions.VESSEL_VISIT_UPDATE)
  await expect(cell(update, 2)).toHaveText('Sửa chuyến')
  await expect(cell(update, 3)).toContainText('Tàu/chuyến MSC ANNA / 245N')
  await expect(cell(update, 4).getByRole('listitem')).toHaveText([
    `${fields.cutoff}: 08:00:00 15/11/2026 → 09:30:00 15/11/2026`,
    `${fields.berth}: 1 → 2`,
  ])
  const create = auditRows(page).nth(1)
  await expect(cell(create, 2)).toHaveText('Thêm chuyến')
  await expect(cell(create, 4).getByRole('listitem')).toHaveText([
    `${fields.vessel_name}: ${empty} → MSC ANNA`,
    `${fields.voyage_no}: ${empty} → 245N`,
    `${fields.line}: ${empty} → MSC`,
    `${fields.berth}: ${empty} → 1`,
    `${fields.eta}: ${empty} → 12:00:00 15/11/2026`,
    `${fields.etb}: ${empty} → 14:00:00 15/11/2026`,
    `${fields.etd}: ${empty} → 08:00:00 16/11/2026`,
    `${fields.cutoff}: ${empty} → 08:00:00 15/11/2026`,
  ])
  await context.close()
})

test('trạng thái tải: skeleton khi tải lần đầu; lỗi tải kèm "Thử lại" (D4, trang sửa); chưa có chuyến: "Chưa có chuyến nào." kèm nút thêm; id sai thì X1, id không có thì báo không tìm thấy', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = { mode: 'slow' as 'slow' | 'error' | 'ok' | 'empty' }
  const gate = deferred()
  const items = [visitJson(990701, 'MSC ANNA', '245N'), visitJson(990702, 'MSC ANNA', '246S')]
  await mockList(page, async () => {
    if (server.mode === 'slow') await gate.promise
    if (server.mode === 'error') return { status: 500, json: { detail: 'Internal Server Error' } }
    if (server.mode === 'empty') return { json: pageJson([]) }
    return { json: pageJson(items) }
  })
  await page.goto('/quan-tri/tau-chuyen')

  await expect(table(page)).toHaveAttribute('aria-busy', 'true')
  await expect(table(page).locator('[data-slot=skeleton-row]')).toHaveCount(6)
  await expect(page.getByRole('status').filter({ hasText: vv.loading })).toBeVisible()
  gate.resolve()
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(table(page)).not.toHaveAttribute('aria-busy', 'true')

  // Lỗi tải: thông điệp thay bảng, kèm "Thử lại"; thử lại được thì focus về vùng bảng.
  server.mode = 'error'
  await page.reload()
  const alert = page.getByRole('alert').filter({ hasText: vv.error })
  await expect(alert).toContainText(common.errors.server)
  await expect(table(page)).toHaveCount(0)
  server.mode = 'ok'
  await alert.getByRole('button', { name: vv.retry, exact: true }).click()
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(table(page)).toBeFocused()

  // Nạp lại ngầm lỗi (quay lại D4 bằng điều hướng trong app, danh sách cũ còn trong cache): giữ
  // dòng cũ, dòng trạng thái báo dữ liệu có thể chưa mới, không thay bảng bằng lỗi tải.
  server.mode = 'error'
  const reread = page.waitForResponse(
    (response) => response.request().method() === 'GET' && new URL(response.url()).pathname === '/api/vessel-visits',
  )
  await createLink(page).click()
  await expect(page).toHaveURL(CREATE_URL)
  await button(page, form.cancel).click()
  expect((await reread).status()).toBe(500)
  await expect(page).toHaveURL(LIST_URL)
  await expect(page.getByRole('status').filter({ hasText: vv.refreshError })).toBeVisible()
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(page.getByRole('alert').filter({ hasText: vv.error })).toHaveCount(0)

  // Trang sửa: lỗi tải kèm "Thử lại"; thử lại được thì form hiện ra.
  server.mode = 'error'
  await page.goto('/quan-tri/tau-chuyen/990702')
  const loadError = page.getByRole('alert').filter({ hasText: form.loadError })
  await expect(loadError).toContainText(common.errors.server)
  await expect(page.getByRole('form')).toHaveCount(0)
  server.mode = 'ok'
  await loadError.getByRole('button', { name: vv.retry, exact: true }).click()
  await expect(input(page, 'voyage_no')).toHaveValue('246S')
  await expect(loadError).toHaveCount(0)

  // id đúng dạng mà không có chuyến: báo không tìm thấy, link về D4.
  await page.goto('/quan-tri/tau-chuyen/990799')
  await expect(page.getByText(form.notFound, { exact: true })).toBeVisible()
  await expect(page.getByRole('form')).toHaveCount(0)
  await page.getByRole('link', { name: form.backToList, exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)

  // id sai dạng: X1 "không tìm thấy", không gọi API chuyến.
  const seen = watchVisitsApi(page)
  for (const id of ['0', '01', 'abc', '-1', '1.5', '99999999999999999']) {
    await page.goto(`/quan-tri/tau-chuyen/${id}`)
    await expect(heading(page), id).toHaveText(common.x1.notFound.heading)
  }
  await page.waitForLoadState('networkidle')
  expect(seen).toEqual([])

  // Chưa có chuyến: câu, kèm nút chính "Thêm chuyến".
  server.mode = 'empty'
  await page.goto('/quan-tri/tau-chuyen')
  await expect(page.getByText(vv.empty, { exact: true })).toBeVisible()
  await expect(table(page)).toHaveCount(0)
  await expect(createLink(page)).toBeVisible()
  await context.close()
})

test('401: thêm, sửa nhận 401 NOT_AUTHENTICATED thì về trang đăng nhập, màn không hiện role=alert', async ({ browser }) => {
  const cases: { name: string; path: string; submit: string }[] = [
    { name: 'thêm', path: '/quan-tri/tau-chuyen/them', submit: form.submitCreate },
    { name: 'sửa', path: '/quan-tri/tau-chuyen/990801', submit: form.submitUpdate },
  ]
  for (const { name, path, submit } of cases) {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    await mockList(page, () => ({ json: pageJson([visitJson(990801, 'MSC ANNA', '245N')]) }))
    // Mọi lệnh ghi (POST, PATCH /api/vessel-visits…) trả 401.
    let rejected = false
    await page.route(
      (url) => url.pathname.startsWith('/api/vessel-visits'),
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
    await fillForm(page, {
      vessel_name: 'MSC ANNA',
      voyage_no: '250N',
      line: 'MSC',
      berth: '1',
      eta: '2026-11-15T12:00',
      etb: '2026-11-15T14:00',
      etd: '2026-11-16T08:00',
      cutoff: '2026-11-15T08:00',
    })
    await button(page, submit).click()
    await expect.poll(() => rejected, name).toBe(true)
    await expect(page.getByRole('form'), name).toBeVisible()
    await expect(page.getByRole('alert'), name).toHaveCount(0)
    gate.resolve()
    await expect(page, name).toHaveURL(/\/dang-nhap$/)
    await expect(page.getByRole('alert'), name).toHaveCount(0)
    await context.close()
  }
})

// Dữ liệu dài nhất cho các test "không cuộn ngang": tên tàu 60 ký tự, số chuyến 20 ký tự, hãng
// tàu 60 ký tự, cut-off trong chip.
const LONG_VISIT = visitJson(990901, 'MEDITERRANEAN SHIPPING COMPANY CONTAINER VESSEL LONGNAME XYZ', '2611-S/ABCDEFGHIJKL', {
  line: 'Mediterranean Shipping Company S.A. chi nhánh Việt Nam số 01',
  berth: 2,
  cutoffIn: 4 * HOUR + 20 * MINUTE,
  // Số lệnh bốn chữ số: có dấu phân cách hàng nghìn, cột rộng nhất có thể gặp.
  order_count: 1800,
})
const OVERFLOW_WIDTHS = [390, 1024, 1280, 1440] as const

test('không cuộn ngang ở 390, 1024, 1280, 1440 px: D4 với tên dài và chip; từ 1024 px bảng không bị cắt; trang thêm, trang sửa kèm dòng lỗi', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { viewport: { width: 390, height: 844 } })
  await mockServerNow(page)
  await mockList(page, () => ({
    json: pageJson([LONG_VISIT, visitJson(990902, 'MSC ANNA', '245N', { cutoffIn: 3 * 24 * HOUR })], 250),
  }))
  for (const width of OVERFLOW_WIDTHS) {
    await page.setViewportSize({ width, height: 844 })
    await page.goto('/quan-tri/tau-chuyen')
    await expect(bodyRows(page)).toHaveCount(2)
    await expect(warningChip(rowOf(page, code(LONG_VISIT)))).toBeVisible()
    await expect(cell(rowOf(page, code(LONG_VISIT)), ORDERS_COLUMN)).toHaveText('1.800')
    expect(await horizontalOverflow(page), `D4 cuộn ngang ở ${width}px`).toBe(0)
    if (width >= 1024) {
      // Đo sau khi font web đã nạp (font dự phòng rộng hơn, máy bận thì nạp muộn).
      await page.evaluate('document.fonts.ready.then(() => true)')
      // Từ 1024 px vùng bảng chỉ cắt (không cuộn): bảng phải vừa khung (cả cột "Số lệnh"), nút "Sửa"
      // nằm trọn.
      expect(await tableOverflow(page), `bảng bị cắt ở ${width}px`).toBeLessThanOrEqual(0)
      const region = await box(table(page))
      const edit = await box(editLink(page, code(LONG_VISIT)))
      expect(edit.x + edit.width, `nút "Sửa" bị cắt ở ${width}px`).toBeLessThanOrEqual(region.x + region.width)
    }

    for (const [path, submit] of [
      ['/quan-tri/tau-chuyen/them', form.submitCreate],
      ['/quan-tri/tau-chuyen/990901', form.submitUpdate],
    ] as const) {
      await page.goto(path)
      await input(page, 'vessel_name').fill('')
      await button(page, submit).click()
      await expect(summary(page)).toBeVisible()
      expect(await horizontalOverflow(page), `${path} cuộn ngang ở ${width}px`).toBe(0)
    }
  }
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Hủy chuyến (story 6.6 phần B)
// ---------------------------------------------------------------------------------------

test.describe('Hủy chuyến', () => {
  const texts = common as unknown as {
    vesselVisits: {
      cancelled: string
      cancel: Record<
        | 'open'
        | 'openLabel'
        | 'question'
        | 'questionEmpty'
        | 'kept'
        | 'keptContainers'
        | 'blocked'
        | 'needReason'
        | 'submit'
        | 'keep'
        | 'done'
        | 'already',
        string
      >
      form: { cancelledReadOnly: string }
    }
  }
  const cancel = texts.vesselVisits.cancel
  const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

  /** Hàng của chuyến (kể cả hàng đã hủy: ô đầu có thêm badge "Đã hủy"). */
  const rowWith = (page: Page, visitCode: string) => bodyRows(page).filter({ hasText: visitCode })
  const openButton = (page: Page, visitCode: string) =>
    page.getByRole('button', { name: fill(cancel.openLabel, { code: visitCode }), exact: true })
  /** Khối "Hủy chuyến" mở dưới hàng (section có nhãn là câu hỏi). */
  const panelOf = (page: Page) => page.locator('[data-slot=vessel-visit-cancel-panel]')

  /** Chuyến mang `id` trong GET /api/vessel-visits (`open=true` khi `open`), đọc từng trang 200 dòng
   *  tới khi thấy (CSDL dev có thể có hơn 200 chuyến); không có thì undefined. */
  async function findVisitApi(
    context: BrowserContext,
    id: number,
    open = false,
  ): Promise<(VisitJson & { cancelled_at: string | null }) | undefined> {
    for (let offset = 0; ; ) {
      const response = await context.request.get(`/api/vessel-visits?limit=200&offset=${offset}${open ? '&open=true' : ''}`)
      expect(response.status(), 'GET /api/vessel-visits').toBe(200)
      const page = (await response.json()) as { items: (VisitJson & { cancelled_at: string | null })[]; count: number }
      const found = page.items.find((item) => item.id === id)
      if (found) return found
      offset += page.items.length
      if (page.items.length === 0 || offset >= page.count) return undefined
    }
  }

  /** Thêm một chuyến thật có cut-off sau giờ hiện tại hai ngày (nằm trong `open=true` của K2). */
  async function createOpenVisitApi(context: BrowserContext, vessel: string): Promise<VisitJson> {
    const cutoff = Date.now() + 2 * 24 * HOUR
    const response = await context.request.post('/api/vessel-visits', {
      headers: await csrfHeaders(context),
      data: {
        vessel_name: vessel,
        voyage_no: '245N',
        line: 'MSC',
        berth: 1,
        eta: iso(cutoff - HOUR),
        etb: iso(cutoff + 2 * HOUR),
        etd: iso(cutoff + 20 * HOUR),
        cutoff: iso(cutoff),
      },
    })
    expect(response.status(), `thêm ${vessel}: ${await response.text()}`).toBe(200)
    return (await response.json()) as VisitJson
  }

  test('luồng thật: "Hủy chuyến" mở khối ngay dưới hàng, nút gửi khóa khi chưa có lý do; gửi version + lý do kèm Idempotency-Key; toast, hàng hiện "Đã hủy" (không còn "Sửa", "Hủy chuyến"); K2 không còn chuyến; trang sửa chỉ đọc', async ({
    browser,
  }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const created = await createOpenVisitApi(context, uniqueVessel())
    const visitCode = code(created)
    expect(await findVisitApi(context, created.id, true), 'K2 thấy chuyến trước khi hủy').toBeDefined()

    await page.goto('/quan-tri/tau-chuyen')
    const opener = openButton(page, visitCode)
    await expect(opener).toHaveAttribute('aria-expanded', 'false')
    await opener.click()
    await expect(opener).toHaveAttribute('aria-expanded', 'true')
    const panel = panelOf(page)
    await expect(panel).toBeVisible()
    await expect(opener).toHaveAttribute('aria-controls', (await panel.getAttribute('id'))!)
    // Không modal: khối nằm trong bảng, ngay dưới hàng của chuyến.
    await expect(page.getByRole('dialog')).toHaveCount(0)
    // Chuyến chưa có kế hoạch, lệnh hay container: câu hỏi ngắn (không nêu các số 0).
    await expect(panel.getByRole('heading')).toHaveText(fill(cancel.questionEmpty, { code: visitCode }))
    const reason = reasonChoice(panel)
    await expect(reason).toBeFocused()
    const submit = panel.getByRole('button', { name: cancel.submit, exact: true })
    await expect(submit).toHaveAttribute('aria-disabled', 'true')
    await expect(panel.getByText(cancel.needReason, { exact: true })).toBeVisible()

    // Bấm khi chưa có lý do: không gửi.
    const posts: Request[] = []
    page.on('request', (request) => {
      if (request.method() === 'POST' && new URL(request.url()).pathname === `/api/vessel-visits/${created.id}/cancel`) {
        posts.push(request)
      }
    })
    // aria-disabled: Playwright coi là chưa bấm được, bấm ép (người dùng vẫn chạm được).
    await submit.click({ force: true })
    expect(posts).toEqual([])

    await fillReason(panel, '  Hãng tàu báo tàu bỏ chuyến  ')
    await expect(submit).not.toHaveAttribute('aria-disabled', 'true')
    await submit.click()
    await expect(toast(page, fill(cancel.done, { code: visitCode }))).toBeVisible()
    expect(posts).toHaveLength(1)
    expect(posts[0].headers()['idempotency-key']).toMatch(UUID)
    expect(posts[0].postDataJSON()).toEqual({ version: created.version, reason: 'Hãng tàu báo tàu bỏ chuyến' })

    // Khối đóng; hàng mang badge "Đã hủy", không còn "Sửa" hay "Hủy chuyến".
    await expect(panel).toHaveCount(0)
    const row = rowWith(page, visitCode)
    await expect(cell(row, 0).locator('[data-slot=chip][data-variant=cancelled]')).toHaveText(texts.vesselVisits.cancelled)
    await expect(editLink(page, visitCode)).toHaveCount(0)
    await expect(openButton(page, visitCode)).toHaveCount(0)

    // K2 (`open=true`) không còn chuyến; D4 vẫn thấy, kèm `cancelled_at`.
    expect(await findVisitApi(context, created.id, true), 'K2 không còn chuyến').toBeUndefined()
    const listed = await findVisitApi(context, created.id)
    expect(listed?.cancelled_at).toBeTruthy()

    // Trang sửa (gõ thẳng đường dẫn): chỉ đọc, không có form.
    await page.goto(`/quan-tri/tau-chuyen/${created.id}`)
    await expect(page.getByText(fill(texts.vesselVisits.form.cancelledReadOnly, { code: visitCode }), { exact: true })).toBeVisible()
    await expect(page.getByRole('button', { name: form.submitUpdate, exact: true })).toHaveCount(0)
    await context.close()
  })

  test('xem trước (API giả): có lệnh đang làm hay container chờ vào được giữ thì thêm dòng giữ; còn giao dịch cổng mở thì câu chặn, nút gửi khóa; 409 STALE_VERSION hiện câu trong khối và đọc lại xem trước; "Giữ chuyến" đóng khối, focus về nút', async ({
    browser,
  }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    await mockServerNow(page)
    const visit = visitJson(990701, 'MSC ANNA', '245N', { order_count: 44 })
    await mockList(page, () => ({ json: pageJson([{ ...visit, cancelled_at: null } as VisitJson]) }))
    const impact = {
      vessel_visit_id: visit.id,
      version: visit.version,
      cancelled_at: null,
      plan_count: 2,
      cancel_order_count: 41,
      kept_order_count: 3,
      container_count: 12,
      kept_container_count: 2,
      open_gate_count: 1,
    }
    let impactReads = 0
    await page.route(`**/api/vessel-visits/${visit.id}/cancel-impact`, (route) => {
      impactReads += 1
      return route.fulfill({ json: impact })
    })
    await page.route(`**/api/vessel-visits/${visit.id}/cancel`, (route) =>
      route.fulfill({ status: 409, json: { code: 'STALE_VERSION', message: STALE_MESSAGE, fields: {} } }),
    )

    await page.goto('/quan-tri/tau-chuyen')
    const visitCode = code(visit)
    await openButton(page, visitCode).click()
    const panel = panelOf(page)
    await expect(panel.getByRole('heading')).toHaveText(
      fill(cancel.question, { code: visitCode, plans: 2, orders: 41, containers: 12 }),
    )
    await expect(panel.getByText(fill(cancel.kept, { count: 3 }), { exact: true })).toBeVisible()
    await expect(panel.getByText(fill(cancel.keptContainers, { count: 2 }), { exact: true })).toBeVisible()
    const blocked = fill(cancel.blocked, { count: 1 })
    const submit = panel.getByRole('button', { name: cancel.submit, exact: true })
    await fillReason(panel, 'Tàu bỏ chuyến')
    await expect(panel.getByText(blocked, { exact: true })).toBeVisible()
    await expect(submit).toHaveAttribute('aria-disabled', 'true')

    // Hết giao dịch cổng mở: mở lại khối thì gửi được; 409 thì câu trong khối, đọc lại xem trước.
    impact.open_gate_count = 0
    await panel.getByRole('button', { name: cancel.keep, exact: true }).click()
    await expect(panel).toHaveCount(0)
    await expect(openButton(page, visitCode)).toBeFocused()
    await openButton(page, visitCode).click()
    await fillReason(panel, 'Tàu bỏ chuyến')
    const reads = impactReads
    await panel.getByRole('button', { name: cancel.submit, exact: true }).click()
    await expect(panel.getByRole('alert')).toContainText(STALE_MESSAGE)
    await expect.poll(() => impactReads).toBeGreaterThan(reads)
    await context.close()
  })

  test('Quản lý: không có nút "Hủy chuyến"; API hủy và xem trước 403. Chuyến đã hủy (API giả): badge "Đã hủy", hàng không có nút', async ({
    browser,
  }) => {
    const manager = await openAs(browser, 'MANAGER')
    await mockList(manager.page, () => ({ json: pageJson([visitJson(990801, 'MSC ANNA', '245N')]) }))
    await manager.page.goto('/quan-tri/tau-chuyen')
    await expect(bodyRows(manager.page)).toHaveCount(1)
    await expect(openButton(manager.page, 'MSC ANNA / 245N')).toHaveCount(0)
    await expect(manager.page.getByRole('button', { name: cancel.open, exact: true })).toHaveCount(0)
    const headers = await csrfHeaders(manager.context)
    expect((await manager.page.request.get('/api/vessel-visits/1/cancel-impact')).status()).toBe(403)
    expect(
      (
        await manager.page.request.post('/api/vessel-visits/1/cancel', {
          headers: { ...headers, 'Idempotency-Key': randomUUID() },
          data: { version: 1, reason: 'x' },
        })
      ).status(),
    ).toBe(403)
    await manager.context.close()

    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const cancelledVisit = { ...visitJson(990802, 'MSC ANNA', '246S'), cancelled_at: iso(SERVER_NOW - HOUR) }
    await mockList(page, () => ({ json: pageJson([cancelledVisit as VisitJson, visitJson(990803, 'MSC ANNA', '247N')]) }))
    await page.goto('/quan-tri/tau-chuyen')
    const row = rowWith(page, 'MSC ANNA / 246S')
    await expect(cell(row, 0).locator('[data-slot=chip][data-variant=cancelled]')).toHaveText(texts.vesselVisits.cancelled)
    await expect(row.getByRole('button')).toHaveCount(0)
    await expect(row.getByRole('link')).toHaveCount(0)
    await expect(openButton(page, 'MSC ANNA / 247N')).toBeVisible()
    await context.close()
  })
})
