import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page, type Request } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 1.7 phần B: trang Quản trị và màn D11 · Tài khoản (/quan-tri/tai-khoan,
// trang tạo /quan-tri/tai-khoan/tao, trang sửa /quan-tri/tai-khoan/<id>), chip, dải mật khẩu
// tạm, toast, nhãn S3 của nhật ký tài khoản. Luồng tạo và sửa đi tới máy chủ thật; các ca 409,
// lỗi tải và dữ liệu cố định (đủ ba trạng thái, tổng lớn hơn 200) giả bằng page.route.
//
// Tài khoản tạo trong e2e không xóa được qua API: `scripts/check.sh e2e` chạy
// `manage.py reset_e2e_created_accounts` trước và sau Playwright. Chạy tay (hay lần chạy bị ngắt)
// vẫn có thể để lại tài khoản cũ, nên tên đăng nhập và mã số thuế là ngẫu nhiên. Tên đăng nhập mới bắt đầu bằng "a" + mốc thời gian đảo ngược: tài khoản mới
// hơn xếp trước (máy chủ sắp theo tên đăng nhập, bảng nạp 200 dòng đầu), nên dòng vừa tạo luôn
// có trong bảng dù CSDL đã có hàng trăm tài khoản e2e cũ. Không đổi vai trò của e2e-dieu-do.
//
// Mỗi vai trò đăng nhập một lần (beforeAll), các test dùng lại phiên đó và chạy nối tiếp: các
// test sau dùng tài khoản do test trước tạo. Chữ giao diện đọc từ file dịch; câu lỗi do máy chủ
// soạn (mis/identity/rules/accounts.py, mis/common/errors.py) ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  app: { documentTitle: string }
  form: { required: string }
  login: { username: string; password: string; submit: string }
  initialPassword: { heading: string; newPassword: string; confirm: string; submit: string }
  roles: LabelMap
  shell: {
    mainNav: string
    screens: LabelMap
    groups: { 'bao-cao': string; 'quan-tri': string }
    theme: { light: string; dark: string }
  }
  x1: { forbidden: { heading: string }; notFound: { heading: string } }
  errors: { server: string; network: string }
  admin: { subnav: string; subnavHint: string }
  audit: { tableLabel: string; actions: LabelMap }
  accounts: {
    tableLabel: string
    columns: LabelMap
    status: LabelMap
    neverLoggedIn: string
    editLabel: string
    create: string
    loading: string
    error: string
    retry: string
    partial: string
    temporaryPassword: { title: string; notice: string; copy: string; copied: string; copyFailed: string; close: string }
    toast: { created: string; updated: string }
    form: {
      createHeading: string
      editHeading: string
      role: string
      roleHint: string
      lastAdmin: string
      customerRoleFixed: string
      name: string
      username: string
      companyName: string
      taxCode: string
      contactPerson: string
      contactPhone: string
      usernameSuggested: string
      submitCreate: string
      submittingCreate: string
      submitUpdate: string
      cancel: string
      summaryCreate: string
      summaryUpdate: string
      reload: string
      loadError: string
      backToList: string
      errors: LabelMap
    }
  }
}
const accounts = common.accounts
const form = accounts.form

type RoleKey = 'CUSTOMER' | 'GATE' | 'RTG_OPERATOR' | 'DISPATCHER_ADMIN' | 'MANAGER'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich' },
  // Đăng nhập ở cỡ máy tính: GATE từ 1024px vào G6 (story 3.5 phần B).
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
  RTG_OPERATOR: { username: 'e2e-rtg', home: '/cabin' },
}
const OTHER_ROLES: readonly RoleKey[] = ['MANAGER', 'CUSTOMER', 'GATE', 'RTG_OPERATOR']

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const LIST_URL = /\/quan-tri\/tai-khoan$/
const CREATE_URL = /\/quan-tri\/tai-khoan\/tao$/
/** Mục đầu của Quản trị, nơi /quan-tri chuyển tới (D4 · Tàu/chuyến, story 2.3). */
const ADMIN_HOME_URL = /\/quan-tri\/tau-chuyen$/

// Câu của máy chủ.
const USERNAME_TAKEN = 'Tên đăng nhập đã có. Chọn tên khác.'
const TAX_CODE_TAKEN = 'Mã số thuế đã có ở một doanh nghiệp khác.'
const STALE_MESSAGE = 'Dữ liệu vừa được người khác sửa. Tải lại rồi thử lại.'
const LAST_ADMIN_MESSAGE = 'Đây là Điều độ/Quản trị cuối cùng còn hoạt động. Không đổi được vai trò.'

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

/** Tài khoản do test tạo, dùng lại ở test sau. */
interface Created {
  id: number
  username: string
  password: string
}
let staff: Created | undefined
let customer: (Created & { companyName: string; taxCode: string }) | undefined

// ---------------------------------------------------------------------------------------
// Dữ liệu
// ---------------------------------------------------------------------------------------

let sequence = 0

/** Tên đăng nhập mới, hợp lệ, xếp trước mọi tài khoản e2e cũ (xem đầu file). */
function uniqueUsername(): string {
  sequence += 1
  const reverseTime = (8_000_000_000_000 - Date.now()).toString(36).padStart(9, '0')
  return `a${reverseTime}${sequence}${Math.random().toString(36).slice(2, 5)}`
}

/** Mã số thuế ngẫu nhiên 10 chữ số. */
function uniqueTaxCode(): string {
  return Array.from({ length: 10 }, () => Math.floor(Math.random() * 10)).join('')
}

interface AccountJson {
  id: number
  username: string
  name: string
  role: RoleKey
  company: { name: string; tax_code: string; contact_person: string; contact_phone: string } | null
  status: 'ACTIVE' | 'PENDING_PASSWORD_CHANGE' | 'LOCKED'
  last_login: string | null
  is_last_active_admin: boolean
  version: number
}

/** Tài khoản giả, cùng dạng AccountOut. */
function accountJson(patch: Partial<AccountJson> & Pick<AccountJson, 'id' | 'username'>): AccountJson {
  return {
    name: '',
    role: 'GATE',
    company: null,
    status: 'ACTIVE',
    last_login: null,
    is_last_active_admin: false,
    version: 1,
    ...patch,
  }
}

const MOCK_PENDING = accountJson({
  id: 990101,
  username: 'cho-doi-mat-khau',
  name: 'Nguyễn Như Quỳnh',
  role: 'GATE',
  status: 'PENDING_PASSWORD_CHANGE',
})
/** 17:30 UTC ngày 20/11 là 00:30 ngày 21/11 giờ Việt Nam. */
const MOCK_ACTIVE = accountJson({
  id: 990102,
  username: 'dang-hoat-dong',
  name: 'Công ty TNHH Vận tải Minh Long',
  role: 'CUSTOMER',
  company: {
    name: 'Công ty TNHH Vận tải Minh Long',
    tax_code: '0312345678',
    contact_person: 'Hoàng Hải Trang',
    contact_phone: '0901 234 567',
  },
  last_login: '2026-11-20T17:30:00Z',
})
/** Chưa có tên: chỉ hiện tên đăng nhập. */
const MOCK_LOCKED = accountJson({
  id: 990103,
  username: 'da-khoa',
  role: 'MANAGER',
  status: 'LOCKED',
  last_login: '2026-11-19T02:00:00Z',
})
const MOCK_ACCOUNTS = [MOCK_PENDING, MOCK_ACTIVE, MOCK_LOCKED]

function isListRequest(url: URL): boolean {
  return url.pathname === '/api/accounts'
}

/** GET /api/accounts giả. */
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

// ---------------------------------------------------------------------------------------
// Tiện ích trang
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function openAs(browser: Browser, role: RoleKey, options: { viewport?: { width: number; height: number }; permissions?: string[] } = {}) {
  const saved = cookies.get(role)
  expect(saved, `chưa có phiên của ${role}`).toBeDefined()
  const context = await browser.newContext({
    viewport: options.viewport ?? DESKTOP,
    permissions: options.permissions,
    storageState: { cookies: saved!, origins: [] },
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
const table = (page: Page) => page.getByRole('region', { name: accounts.tableLabel })
const bodyRows = (page: Page) => table(page).locator('tbody tr')
const rowOf = (page: Page, username: string) => bodyRows(page).filter({ hasText: username })
const editLink = (page: Page, username: string) =>
  page.getByRole('link', { name: fill(accounts.editLabel, { username }), exact: true })
/** Ô bắt buộc theo nhãn ("Họ tên (bắt buộc)"). */
const input = (page: Page, label: string) => page.getByLabel(`${label} ${common.form.required}`, { exact: true })
const roleSelect = (page: Page) => input(page, form.role)
const submitCreate = (page: Page) => page.getByRole('button', { name: form.submitCreate, exact: true })
const submitUpdate = (page: Page) => page.getByRole('button', { name: form.submitUpdate, exact: true })
const banner = (page: Page) => page.locator('[data-slot=banner]')
const passwordText = (page: Page) => page.locator('[data-slot=temporary-password]')
const toast = (page: Page, text: string) => page.locator('[data-slot=toast]').filter({ hasText: text })
const summary = (page: Page) => page.getByRole('alert')
const auditRows = (page: Page) => page.getByRole('region', { name: common.audit.tableLabel }).locator('tbody tr')

/** Mở bảng tài khoản bằng menu: mục "Quản trị" mở mục đầu (D4 · Tàu/chuyến, story 2.3), rồi
 *  mục subnav "Tài khoản". */
async function openAccountsFromMenu(page: Page) {
  await adminNavLink(page).click()
  await expect(page).toHaveURL(ADMIN_HOME_URL)
  await subnav(page).getByRole('link', { name: common.shell.screens['tai-khoan'], exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
}

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

/** Bảng rộng hơn khung của vùng bảng bao nhiêu px (> 0 là vùng đang cuộn ngang). */
async function tableOverflow(page: Page): Promise<number> {
  return page.evaluate<number>(
    "(() => { const r = document.querySelector('[data-slot=data-table]'); const t = r.querySelector('table'); return Math.max(t.offsetWidth, t.scrollWidth) - r.clientWidth })()",
  )
}

/** Tỷ lệ tương phản WCAG giữa màu chữ của phần tử khớp `selector` (thứ `index`) và nền liền
 *  sau nó (nền không trong suốt gần nhất từ chính nó trở lên). Biểu thức dạng chuỗi:
 *  tsconfig.node của e2e không có kiểu DOM. */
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

/** `document` của trang, cho hàm chạy trong trình duyệt. */
type PageGlobal = { document: { activeElement: unknown } }

/** Tab cho tới khi `target` có focus (tối đa `limit` lần). */
async function tabTo(page: Page, target: Locator, limit = 40) {
  for (let presses = 0; presses < limit; presses += 1) {
    await page.keyboard.press('Tab')
    const focused = await target.evaluate(
      (element: unknown) => element === (globalThis as unknown as PageGlobal).document.activeElement,
    )
    if (focused) return
  }
  throw new Error(`Tab ${limit} lần chưa tới được phần tử cần tìm`)
}

/** id của tài khoản lấy từ link "Sửa" của dòng. */
async function accountIdOf(page: Page, username: string): Promise<number> {
  const href = await editLink(page, username).getAttribute('href')
  const id = Number(href?.split('/').pop())
  expect(Number.isInteger(id) && id > 0, `id của ${username}: ${href}`).toBe(true)
  return id
}

/** Tạo tài khoản nhân viên qua D11 (máy chủ thật); dừng ở bảng có dải mật khẩu tạm. */
async function createStaff(page: Page, role: RoleKey = 'GATE', name = 'Nguyễn Quang Minh'): Promise<Created> {
  const username = uniqueUsername()
  await page.goto('/quan-tri/tai-khoan/tao')
  await roleSelect(page).selectOption(role)
  await input(page, form.name).fill(name)
  await input(page, form.username).fill(username)
  await submitCreate(page).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(banner(page)).toContainText(fill(accounts.temporaryPassword.title, { username }))
  const password = (await passwordText(page).textContent()) ?? ''
  expect(password.length, 'mật khẩu tạm').toBeGreaterThanOrEqual(10)
  await expect(rowOf(page, username)).toBeVisible()
  return { id: await accountIdOf(page, username), username, password }
}

function isAccountsApi(request: Request): boolean {
  return new URL(request.url()).pathname.startsWith('/api/accounts')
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
})

// ---------------------------------------------------------------------------------------
// I/O Matrix
// ---------------------------------------------------------------------------------------

test('mở Quản trị: /quan-tri/tai-khoan, h1 "Tài khoản" nhận focus, mục menu và subnav đang chọn, bảng đủ cột', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto('/bai')
  // "Quản trị" đứng sau "Nhật ký"; "Kế hoạch tàu" (D3, story 6.2 phần B) ngay sau "Tổng quan bãi".
  await expect(mainNav(page).getByRole('link')).toHaveText([
    common.shell.screens.bai,
    common.shell.screens['ke-hoach-tau'],
    common.shell.screens['hang-doi'],
    common.shell.screens['luot-xe-cong'],
    common.shell.screens.container,
    common.shell.groups['bao-cao'],
    common.shell.screens['nhat-ky'],
    common.shell.groups['quan-tri'],
  ])
  await expect(adminNavLink(page)).not.toHaveAttribute('aria-current', 'page')

  // "Quản trị" mở mục đầu (D4 · Tàu/chuyến, story 2.3); "Tài khoản" là mục cuối của subnav.
  await adminNavLink(page).click()
  await expect(page).toHaveURL(ADMIN_HOME_URL)
  const listRequest = page.waitForRequest((request) => isListRequest(new URL(request.url())))
  await subnav(page).getByRole('link', { name: common.shell.screens['tai-khoan'], exact: true }).click()
  expect(new URL((await listRequest).url()).searchParams.get('limit')).toBe('200')

  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(common.shell.screens['tai-khoan'])
  await expect(heading(page)).toBeFocused()
  await expect(page).toHaveTitle(fill(common.app.documentTitle, { page: common.shell.screens['tai-khoan'] }))
  await expect(adminNavLink(page)).toHaveAttribute('aria-current', 'page')

  // Subnav: panel 240px bo 16px đệm 8px; mục "Tàu/chuyến", "Cấu hình bãi", "Thiết bị" rồi "Tài
  // khoản" (đang chọn: nền mint chữ 600).
  const subnavItems = subnav(page).getByRole('link')
  await expect(subnavItems).toHaveText([
    common.shell.screens['tau-chuyen'],
    common.shell.screens.import,
    common.shell.screens['cau-hinh-bai'],
    common.shell.screens['thiet-bi'],
    common.shell.screens['tai-khoan'],
    common.shell.screens['api-key'],
  ])
  for (const index of [0, 1, 2, 3, 5]) {
    await expect(subnavItems.nth(index)).not.toHaveAttribute('aria-current', 'page')
  }
  const item = subnavItems.nth(4)
  await expect(item).toHaveAttribute('aria-current', 'page')
  await expect(item).toHaveCSS('background-color', 'rgb(209, 255, 202)')
  await expect(item).toHaveCSS('font-weight', '600')
  await expect(item).toHaveCSS('font-size', '14px')
  await expect(item).toHaveCSS('border-radius', '8px')
  expect((await item.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(44)
  expect((await subnav(page).boundingBox())?.width).toBe(240)
  await expect(subnav(page)).toHaveCSS('border-radius', '16px')
  await expect(subnav(page)).toHaveCSS('padding', '8px')
  await expect(item.locator('svg')).toHaveCount(0)
  // Nội dung cách subnav 16px.
  const navBox = await subnav(page).boundingBox()
  const headingBox = await heading(page).boundingBox()
  expect(Math.round((headingBox?.x ?? 0) - ((navBox?.x ?? 0) + (navBox?.width ?? 0)))).toBe(16)

  // Bảng thật: đủ cột theo thứ tự, có dòng. Nội dung từng dòng kiểm trên danh sách giả (test
  // sau), vì CSDL local tích lũy tài khoản e2e nên vị trí của một tài khoản cố định không chắc
  // nằm trong 200 dòng đầu.
  await expect(table(page).getByRole('columnheader')).toHaveText(Object.values(accounts.columns))
  await expect(bodyRows(page).first()).toBeVisible()
  await expect(table(page)).not.toHaveAttribute('aria-busy', 'true')
  await expect(page.getByRole('link', { name: accounts.create, exact: true })).toBeVisible()

  // /quan-tri chuyển tới mục đầu tiên xem được (D4 · Tàu/chuyến).
  await page.goto('/quan-tri')
  await expect(page).toHaveURL(ADMIN_HOME_URL)
  await expect(heading(page)).toHaveText(common.shell.screens['tau-chuyen'])
  expect((await page.request.get('/api/accounts')).status()).toBe(200)
  await context.close()
})

test('bảng: chip đúng trạng thái, tên trống chỉ hiện tên đăng nhập, "Đang hiện n/tổng"; skeleton; lỗi tải + "Thử lại"; chip đọc được ở theme Tối', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = { mode: 'slow' as 'slow' | 'error' | 'ok' }
  const gate = deferred()
  await mockList(page, async () => {
    if (server.mode === 'slow') await gate.promise
    if (server.mode === 'error') return { status: 500, json: { detail: 'Internal Server Error' } }
    return { json: { count: 250, items: MOCK_ACCOUNTS } }
  })
  await page.goto('/quan-tri/tai-khoan')

  // Lần tải đầu: skeleton đúng hình bảng, vùng bảng aria-busy.
  await expect(table(page)).toHaveAttribute('aria-busy', 'true')
  await expect(table(page).locator('[data-slot=skeleton-row]').first().locator('td')).toHaveCount(6)
  await expect(page.getByRole('status').filter({ hasText: accounts.loading })).toBeVisible()
  gate.resolve()
  await expect(bodyRows(page)).toHaveCount(3)
  await expect(table(page)).not.toHaveAttribute('aria-busy', 'true')
  await expect(page.getByText(fill(accounts.partial, { shown: 3, count: 250 }), { exact: true })).toBeVisible()

  const pending = bodyRows(page).nth(0).locator('td')
  await expect(pending.nth(0)).toHaveText(`${MOCK_PENDING.name}${MOCK_PENDING.username}`)
  await expect(pending.nth(0).locator('.mono-id')).toHaveText(MOCK_PENDING.username)
  await expect(pending.nth(1)).toHaveText(common.roles.GATE)
  await expect(pending.nth(2)).toHaveText('—')
  await expect(pending.nth(3)).toHaveText(accounts.status.PENDING_PASSWORD_CHANGE)
  await expect(pending.nth(4)).toHaveText(accounts.neverLoggedIn)
  await expect(pending.nth(5).getByRole('link')).toHaveAccessibleName(fill(accounts.editLabel, { username: MOCK_PENDING.username }))
  await expect(pending.nth(5).getByRole('link')).toHaveText('Sửa')
  await expect(pending.nth(5).getByRole('link')).toHaveAttribute('href', `/quan-tri/tai-khoan/${MOCK_PENDING.id}`)

  const active = bodyRows(page).nth(1).locator('td')
  await expect(active.nth(2)).toHaveText(MOCK_ACTIVE.company!.name)
  await expect(active.nth(3)).toHaveText(accounts.status.ACTIVE)
  await expect(active.nth(4)).toHaveText('00:30:00 21/11/2026')

  const locked = bodyRows(page).nth(2).locator('td')
  await expect(locked.nth(0)).toHaveText(MOCK_LOCKED.username)
  await expect(locked.nth(3)).toHaveText(accounts.status.LOCKED)

  // Chip: pending viền nét đứt, success đặc, cancelled nền mist; icon bên trái, cao ≥ 28px,
  // bo tròn, chữ 13px; không phải nút (không đổi con trỏ).
  const chips = table(page).locator('[data-slot=chip]')
  await expect(chips).toHaveCount(3)
  await expect(chips.nth(0)).toHaveAttribute('data-variant', 'pending')
  await expect(chips.nth(1)).toHaveAttribute('data-variant', 'success')
  await expect(chips.nth(2)).toHaveAttribute('data-variant', 'cancelled')
  await expect(chips.nth(0)).toHaveCSS('border-top-style', 'dashed')
  await expect(chips.nth(1)).toHaveCSS('background-color', 'rgb(36, 92, 57)')
  await expect(chips.nth(2)).toHaveCSS('background-color', 'rgb(243, 243, 243)')
  for (let index = 0; index < 3; index += 1) {
    const chip = chips.nth(index)
    await expect(chip.locator(':scope > svg')).toHaveCount(1)
    await expect(chip).toHaveCSS('font-size', '13px')
    // rounded-full của Tailwind v4 là calc(infinity * 1px).
    await expect(chip).toHaveCSS('border-radius', /^(9999px|[\d.]+e\+\d+px)$/)
    await expect(chip).toHaveCSS('cursor', 'auto')
    expect((await chip.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(28)
    expect(await contrastOf(page, '[data-slot=chip]', index), `chip ${index}, theme Sáng`).toBeGreaterThanOrEqual(4.5)
  }

  // Theme Tối: chip vẫn đạt 4,5:1.
  await page.getByRole('button', { name: common.shell.theme.dark, exact: true }).click()
  await expect(page.locator('html')).toHaveClass(/(^|\s)dark(\s|$)/)
  for (let index = 0; index < 3; index += 1) {
    expect(await contrastOf(page, '[data-slot=chip]', index), `chip ${index}, theme Tối`).toBeGreaterThanOrEqual(4.5)
  }
  await page.getByRole('button', { name: common.shell.theme.light, exact: true }).click()

  // Lỗi tải: thông điệp + câu của máy chủ + "Thử lại"; thử lại được thì về bảng, focus vào
  // vùng bảng (nút vừa bấm đã mất).
  server.mode = 'error'
  await page.reload()
  const alert = page.getByRole('alert').filter({ hasText: accounts.error })
  await expect(alert).toBeVisible()
  await expect(alert).toContainText(common.errors.server)
  await expect(table(page)).toHaveCount(0)
  server.mode = 'ok'
  await alert.getByRole('button', { name: accounts.retry, exact: true }).click()
  await expect(bodyRows(page)).toHaveCount(3)
  await expect(alert).toHaveCount(0)
  await expect(table(page)).toBeFocused()
  await context.close()
})

test('sai vai trò: Quản lý, Cổng, Lái RTG, Khách hàng mở /quan-tri/tai-khoan* thấy X1, không gọi API tài khoản; API thật 403; Quản lý có mục "Quản trị" (D4), vai trò khác không', async ({
  browser,
}) => {
  for (const role of OTHER_ROLES) {
    const { context, page } = await openAs(browser, role)
    // Quản lý xem được D4 · Tàu/chuyến (story 2.3), D9 · Cấu hình bãi (story 2.1) và D10 · Thiết
    // bị (story 2.2): có mục "Quản trị", /quan-tri chuyển tới D4, subnav không có "Tài khoản".
    // Vai trò khác không có mục nào của Quản trị.
    const manager = role === 'MANAGER'
    const seen: string[] = []
    page.on('request', (request) => {
      if (isAccountsApi(request)) seen.push(request.url())
    })
    await page.goto('/quan-tri')
    if (manager) {
      await expect(page, role).toHaveURL(ADMIN_HOME_URL)
      await expect(heading(page), role).toHaveText(common.shell.screens['tau-chuyen'])
      await expect(subnav(page).getByRole('link')).toHaveText([
        common.shell.screens['tau-chuyen'],
        common.shell.screens['cau-hinh-bai'],
        common.shell.screens['thiet-bi'],
      ])
    } else {
      await expect(heading(page), `${role} /quan-tri`).toHaveText(common.x1.forbidden.heading)
      await expect(page).toHaveURL(/\/quan-tri$/)
    }
    for (const path of ['/quan-tri/tai-khoan', '/quan-tri/tai-khoan/tao', '/quan-tri/tai-khoan/1']) {
      await page.goto(path)
      await expect(heading(page), `${role} ${path}`).toHaveText(common.x1.forbidden.heading)
      await expect(page).toHaveURL(new RegExp(`${path}$`))
      await expect(page.getByRole('link', { name: common.shell.groups['quan-tri'], exact: true })).toHaveCount(manager ? 1 : 0)
      await expect(table(page)).toHaveCount(0)
    }
    await page.waitForLoadState('networkidle')
    expect(seen, role).toEqual([])
    expect((await page.request.get('/api/accounts')).status(), role).toBe(403)
    await context.close()
  }
})

test('tạo nhân viên: "Vai trò" đứng đầu, gửi thì nút chờ; về bảng với dải mật khẩu tạm, toast; dòng mới "Chờ đổi mật khẩu"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto('/quan-tri/tai-khoan')
  await page.getByRole('link', { name: accounts.create, exact: true }).click()
  await expect(page).toHaveURL(CREATE_URL)
  await expect(heading(page)).toHaveText(form.createHeading)
  await expect(heading(page)).toBeFocused()
  // Trang con: mục menu "Quản trị" và mục subnav "Tài khoản" vẫn đang chọn.
  await expect(adminNavLink(page)).toHaveAttribute('aria-current', 'page')
  await expect(subnav(page).getByRole('link', { name: common.shell.screens['tai-khoan'] })).toHaveAttribute('aria-current', 'page')

  // Chưa chọn vai trò: chỉ có ô "Vai trò" và gợi ý.
  const formRegion = page.getByRole('form', { name: form.createHeading })
  await expect(formRegion.getByRole('combobox')).toHaveCount(1)
  await expect(formRegion.getByRole('textbox')).toHaveCount(0)
  await expect(roleSelect(page)).toHaveAccessibleDescription(form.roleHint)
  // Lựa chọn: 5 vai trò, nhãn tiếng Việt.
  await expect(roleSelect(page).locator('option:not([disabled])')).toHaveText([
    common.roles.CUSTOMER,
    common.roles.GATE,
    common.roles.RTG_OPERATOR,
    common.roles.DISPATCHER_ADMIN,
    common.roles.MANAGER,
  ])

  await roleSelect(page).selectOption('GATE')
  // Nhân viên: Vai trò, Họ tên, Tên đăng nhập; nhãn có "(bắt buộc)", placeholder "Ví dụ:".
  await expect(formRegion.getByRole('textbox')).toHaveCount(2)
  const fields = formRegion.locator('input, select')
  await expect(fields.nth(0)).toHaveAttribute('id', 'tai-khoan-vai-tro')
  await expect(fields.nth(1)).toHaveAttribute('id', 'tai-khoan-ho-ten')
  await expect(fields.nth(2)).toHaveAttribute('id', 'tai-khoan-ten-dang-nhap')
  await expect(input(page, form.name)).toHaveAttribute('placeholder', /^Ví dụ: /)
  await expect(input(page, form.username)).toHaveAttribute('placeholder', /^Ví dụ: /)

  const username = uniqueUsername()
  await input(page, form.name).fill('  Nguyễn Quang Minh  ')
  await input(page, form.username).fill(username)

  // Gửi: nút chính "Đang tạo tài khoản…" (aria-busy), "Hủy" chờ; máy chủ trả lời xong mới về bảng.
  const gate = deferred()
  await page.route(isListRequest, async (route) => {
    if (route.request().method() === 'POST') await gate.promise
    await route.continue()
  })
  const post = page.waitForRequest((request) => isListRequest(new URL(request.url())) && request.method() === 'POST')
  await submitCreate(page).click()
  expect((await post).postDataJSON()).toEqual({ username, role: 'GATE', name: 'Nguyễn Quang Minh' })
  const pendingButton = page.getByRole('button', { name: form.submittingCreate, exact: true })
  await expect(pendingButton).toHaveAttribute('aria-busy', 'true')
  await expect(page.getByRole('button', { name: form.cancel, exact: true })).toHaveAttribute('aria-disabled', 'true')
  await expect(page).toHaveURL(CREATE_URL)
  gate.resolve()

  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toBeFocused()
  // Toast: góc dưới phải, phẳng, trong vùng role="status".
  const created = toast(page, fill(accounts.toast.created, { username }))
  await expect(created).toBeVisible()
  await expect(page.locator('[data-slot=toast-region]')).toHaveAttribute('role', 'status')
  await expect(created).toHaveCSS('border-top-width', '1px')
  await expect(created).toHaveCSS('border-radius', '12px')
  await expect(created).toHaveCSS('padding', '12px 16px')
  await expect(created).toHaveCSS('font-size', '14px')
  await expect(created.locator('svg')).toHaveCSS('color', 'rgb(36, 92, 57)')
  const toastBox = await created.boundingBox()
  expect((toastBox?.x ?? 0) + (toastBox?.width ?? 0)).toBeGreaterThan(DESKTOP.width - 40)
  expect((toastBox?.y ?? 0) + (toastBox?.height ?? 0)).toBeGreaterThan(DESKTOP.height - 40)

  // Dải mật khẩu tạm: banner-info trên cùng (ngay dưới h1), role="status", mật khẩu mono.
  await expect(banner(page)).toHaveAttribute('role', 'status')
  await expect(banner(page)).toHaveAttribute('data-variant', 'info')
  await expect(banner(page)).toContainText(fill(accounts.temporaryPassword.title, { username }))
  await expect(banner(page)).toContainText(accounts.temporaryPassword.notice)
  await expect(passwordText(page)).toHaveCSS('font-family', /JetBrains Mono/)
  await expect(passwordText(page)).toHaveCSS('font-size', '13px')
  await expect(banner(page).getByRole('button')).toHaveText([accounts.temporaryPassword.copy, accounts.temporaryPassword.close])
  const bannerBox = await banner(page).boundingBox()
  const createBox = await page.getByRole('link', { name: accounts.create, exact: true }).boundingBox()
  expect(bannerBox?.y ?? 0).toBeLessThan(createBox?.y ?? 0)
  const password = (await passwordText(page).textContent()) ?? ''
  expect(password.length).toBeGreaterThanOrEqual(10)

  // Dòng mới: tên, vai trò, không doanh nghiệp, "Chờ đổi mật khẩu", chưa đăng nhập.
  const cells = rowOf(page, username).locator('td')
  await expect(cells.nth(0)).toHaveText(`Nguyễn Quang Minh${username}`)
  await expect(cells.nth(1)).toHaveText(common.roles.GATE)
  await expect(cells.nth(2)).toHaveText('—')
  await expect(cells.nth(3)).toHaveText(accounts.status.PENDING_PASSWORD_CHANGE)
  await expect(cells.nth(4)).toHaveText(accounts.neverLoggedIn)
  staff = { id: await accountIdOf(page, username), username, password }

  // Toast tự ẩn sau 5 giây; dải mật khẩu thì không.
  await expect(created).toHaveCount(0, { timeout: 8000 })
  await expect(banner(page)).toBeVisible()
  await context.close()
})

test('AC: tài khoản Cổng vừa tạo đăng nhập bằng mật khẩu tạm, đặt mật khẩu mới; D11 "Đang hoạt động", S3 "Tạo tài khoản" do người tạo', async ({
  browser,
}) => {
  expect(staff, 'cần tài khoản do test "tạo nhân viên" tạo').toBeDefined()
  const created = staff!
  // Người dùng mới: đăng nhập bằng mật khẩu tạm thì sang bước đặt mật khẩu mới.
  const userContext = await browser.newContext({ viewport: DESKTOP })
  const userPage = await userContext.newPage()
  await login(userPage, created.username, created.password)
  await expect(userPage).toHaveURL(/\/dang-nhap\/mat-khau-moi$/)
  await expect(heading(userPage)).toHaveText(common.initialPassword.heading)
  const newPassword = `Mat-khau-moi-${Date.now()}`
  await userPage.getByLabel(`${common.initialPassword.newPassword} ${common.form.required}`, { exact: true }).fill(newPassword)
  await userPage.getByLabel(`${common.initialPassword.confirm} ${common.form.required}`, { exact: true }).fill(newPassword)
  await userPage.getByRole('button', { name: common.initialPassword.submit, exact: true }).click()
  // Cỡ máy tính: màn đầu của Cổng là G6 (story 3.5 phần B).
  await expect(userPage).toHaveURL(/\/import-co-hai-quan$/)
  await userContext.close()

  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto('/quan-tri/tai-khoan')
  const cells = rowOf(page, created.username).locator('td')
  await expect(cells.nth(3)).toHaveText(accounts.status.ACTIVE)
  await expect(cells.nth(4)).not.toHaveText(accounts.neverLoggedIn)

  await page.goto(`/nhat-ky?loai-doi-tuong=User&doi-tuong=${created.id}&ma-doi-tuong=${created.username}`)
  const createRow = auditRows(page).filter({ has: page.locator('td:nth-child(3)', { hasText: common.audit.actions.USER_CREATE }) })
  await expect(createRow).toHaveCount(1)
  await expect(createRow.locator('td').nth(0)).toHaveText(SESSIONS.DISPATCHER_ADMIN.username)
  await context.close()
})

test('tạo khách hàng: tên đăng nhập gợi ý từ tên doanh nghiệp, tự sửa thì ngừng gợi ý; tạo xong cột Doanh nghiệp có tên', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto('/quan-tri/tai-khoan/tao')
  await roleSelect(page).selectOption('CUSTOMER')

  // Khách hàng: Vai trò, Tên doanh nghiệp, Mã số thuế, Người liên hệ, Số điện thoại, Tên đăng nhập.
  const ids = await page
    .getByRole('form', { name: form.createHeading })
    .locator('input, select')
    .evaluateAll((elements: unknown[]) => elements.map((element) => (element as { id: string }).id))
  expect(ids).toEqual([
    'tai-khoan-vai-tro',
    'tai-khoan-ten-doanh-nghiep',
    'tai-khoan-ma-so-thue',
    'tai-khoan-nguoi-lien-he',
    'tai-khoan-so-dien-thoai',
    'tai-khoan-ten-dang-nhap',
  ])
  await expect(page.getByLabel(`${form.name} ${common.form.required}`, { exact: true })).toHaveCount(0)

  // Gợi ý: bỏ dấu, chữ thường, bỏ "Công ty", "TNHH", nối bằng "-".
  const suffix = Math.random().toString(36).slice(2, 6)
  const companyName = `Công ty TNHH Vận tải Đông Hải ${suffix.toUpperCase()}`
  await input(page, form.companyName).fill(companyName)
  await expect(input(page, form.username)).toHaveValue(`van-tai-dong-hai-${suffix}`)
  await expect(input(page, form.username)).toHaveAccessibleDescription(new RegExp(form.usernameSuggested))
  await input(page, form.companyName).fill(`CÔNG TY CỔ PHẦN MTV Cảng Cát Lái ${suffix}`)
  await expect(input(page, form.username)).toHaveValue(`cang-cat-lai-${suffix}`)
  // Dài quá: cắt còn 30 ký tự, chỗ cắt rơi vào dấu "-" thì bỏ dấu đó
  // ("thuong-mai-dich-vu-van-tai-hp-" → "thuong-mai-dich-vu-van-tai-hp").
  await input(page, form.companyName).fill('Công ty TNHH Thương Mại Dịch Vụ Vận Tải HP Xanh Lá')
  const longSuggestion = await input(page, form.username).inputValue()
  expect(longSuggestion).toBe('thuong-mai-dich-vu-van-tai-hp')
  expect(longSuggestion.length).toBeLessThanOrEqual(30)
  expect(longSuggestion.endsWith('-')).toBe(false)

  // Tự sửa ô tên đăng nhập: ngừng gợi ý.
  const username = uniqueUsername()
  await input(page, form.username).fill(username)
  await input(page, form.companyName).fill(companyName)
  await expect(input(page, form.username)).toHaveValue(username)
  await expect(input(page, form.username)).not.toHaveAccessibleDescription(new RegExp(form.usernameSuggested))

  const taxCode = uniqueTaxCode()
  await input(page, form.taxCode).fill(taxCode)
  await input(page, form.contactPerson).fill('Hoàng Hải Trang')
  await input(page, form.contactPhone).fill('0901 234 567')
  const post = page.waitForRequest((request) => isListRequest(new URL(request.url())) && request.method() === 'POST')
  await submitCreate(page).click()
  expect((await post).postDataJSON()).toEqual({
    username,
    role: 'CUSTOMER',
    company: { name: companyName, tax_code: taxCode, contact_person: 'Hoàng Hải Trang', contact_phone: '0901 234 567' },
  })

  await expect(page).toHaveURL(LIST_URL)
  await expect(toast(page, fill(accounts.toast.created, { username }))).toBeVisible()
  const cells = rowOf(page, username).locator('td')
  await expect(cells.nth(0)).toHaveText(`${companyName}${username}`)
  await expect(cells.nth(1)).toHaveText(common.roles.CUSTOMER)
  await expect(cells.nth(2)).toHaveText(companyName)
  await expect(cells.nth(3)).toHaveText(accounts.status.PENDING_PASSWORD_CHANGE)
  customer = {
    id: await accountIdOf(page, username),
    username,
    password: (await passwordText(page).textContent()) ?? '',
    companyName,
    taxCode,
  }
  await context.close()
})

test('lỗi máy chủ: tên đăng nhập hoặc mã số thuế trùng thì lỗi dưới đúng ô, dòng tổng nhận focus, dữ liệu còn nguyên', async ({
  browser,
}) => {
  expect(customer, 'cần tài khoản do test "tạo khách hàng" tạo').toBeDefined()
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const posts: number[] = []
  page.on('response', (response) => {
    if (isListRequest(new URL(response.url())) && response.request().method() === 'POST') posts.push(response.status())
  })

  // Tên đăng nhập trùng (e2e-dieu-do có sẵn).
  await page.goto('/quan-tri/tai-khoan/tao')
  await roleSelect(page).selectOption('RTG_OPERATOR')
  await input(page, form.name).fill('Trương Xuân Mạnh')
  await input(page, form.username).fill(SESSIONS.DISPATCHER_ADMIN.username)
  await submitCreate(page).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toHaveText(`${form.summaryCreate} ${form.username}.`)
  await expect(input(page, form.username)).toHaveAttribute('aria-invalid', 'true')
  await expect(input(page, form.username)).toHaveAccessibleDescription(new RegExp(`^${USERNAME_TAKEN}`))
  await expect(input(page, form.name)).not.toHaveAttribute('aria-invalid', 'true')
  await expect(roleSelect(page)).toHaveValue('RTG_OPERATOR')
  await expect(input(page, form.name)).toHaveValue('Trương Xuân Mạnh')
  await expect(input(page, form.username)).toHaveValue(SESSIONS.DISPATCHER_ADMIN.username)
  await expect(page).toHaveURL(CREATE_URL)
  // Link trong dòng tổng đưa focus tới ô lỗi; sửa ô thì lỗi của ô mất.
  await summary(page).getByRole('link', { name: form.username }).click()
  await expect(input(page, form.username)).toBeFocused()
  await input(page, form.username).fill(uniqueUsername())
  await expect(input(page, form.username)).not.toHaveAttribute('aria-invalid', 'true')

  // Mã số thuế trùng với doanh nghiệp vừa tạo.
  await page.goto('/quan-tri/tai-khoan/tao')
  await roleSelect(page).selectOption('CUSTOMER')
  const username = uniqueUsername()
  await input(page, form.companyName).fill('Công ty TNHH Trùng Mã')
  await input(page, form.taxCode).fill(customer!.taxCode)
  await input(page, form.contactPerson).fill('Nguyễn Phương Anh')
  await input(page, form.contactPhone).fill('+84 901.234.567')
  await input(page, form.username).fill(username)
  await submitCreate(page).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toHaveText(`${form.summaryCreate} ${form.taxCode}.`)
  await expect(input(page, form.taxCode)).toHaveAttribute('aria-invalid', 'true')
  await expect(input(page, form.taxCode)).toHaveAccessibleDescription(new RegExp(`^${TAX_CODE_TAKEN}`))
  await expect(input(page, form.companyName)).toHaveValue('Công ty TNHH Trùng Mã')
  await expect(input(page, form.taxCode)).toHaveValue(customer!.taxCode)
  await expect(input(page, form.contactPhone)).toHaveValue('+84 901.234.567')
  await expect(input(page, form.username)).toHaveValue(username)
  expect(posts).toEqual([422, 422])
  await context.close()
})

test('lỗi máy khách: bỏ trống ô bắt buộc, định dạng sai thì lỗi khi rời ô và khi gửi; không gọi API', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const posts: string[] = []
  page.on('request', (request) => {
    if (isAccountsApi(request) && request.method() !== 'GET') posts.push(request.url())
  })
  await page.goto('/quan-tri/tai-khoan/tao')
  const errors = form.errors

  // Gửi khi chưa chọn vai trò.
  await submitCreate(page).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toHaveText(`${form.summaryCreate} ${form.role}.`)
  await expect(roleSelect(page)).toHaveAccessibleDescription(new RegExp(`^${errors.roleRequired}`))

  // Rời ô trống: lỗi ngay dưới ô.
  await roleSelect(page).selectOption('MANAGER')
  await expect(roleSelect(page)).not.toHaveAttribute('aria-invalid', 'true')
  await input(page, form.name).focus()
  await page.keyboard.press('Tab')
  await expect(input(page, form.name)).toHaveAttribute('aria-invalid', 'true')
  await expect(input(page, form.name)).toHaveAccessibleDescription(errors.nameRequired)
  // Chỉ khoảng trắng cũng là trống; quá 255 ký tự thì báo độ dài.
  await input(page, form.name).fill('   ')
  await input(page, form.name).blur()
  await expect(input(page, form.name)).toHaveAccessibleDescription(errors.nameRequired)
  await input(page, form.name).fill('A'.repeat(256))
  await input(page, form.name).blur()
  await expect(input(page, form.name)).toHaveAccessibleDescription(fill(errors.tooLong, { max: 255 }))
  await input(page, form.name).fill('Võ Châu Anh')
  await input(page, form.name).blur()
  await expect(input(page, form.name)).not.toHaveAttribute('aria-invalid', 'true')
  // Tên đăng nhập sai luật (chữ hoa, có dấu, quá ngắn).
  for (const value of ['Ab', 'nguyễn-an', '1abc']) {
    await input(page, form.username).fill(value)
    await input(page, form.username).blur()
    await expect(input(page, form.username), value).toHaveAccessibleDescription(new RegExp(`^${errors.usernameInvalid}`))
  }

  // Khách hàng: mã số thuế, số điện thoại sai định dạng.
  await roleSelect(page).selectOption('CUSTOMER')
  for (const value of ['123', '0312345678-12', '031234567a']) {
    await input(page, form.taxCode).fill(value)
    await input(page, form.taxCode).blur()
    await expect(input(page, form.taxCode), value).toHaveAccessibleDescription(new RegExp(`^${errors.taxCodeInvalid}`))
  }
  await input(page, form.taxCode).fill('0312345678-001')
  await input(page, form.taxCode).blur()
  await expect(input(page, form.taxCode)).not.toHaveAttribute('aria-invalid', 'true')
  for (const value of ['12345678', '0901-234-567', '+84 9012 345 678 9999']) {
    await input(page, form.contactPhone).fill(value)
    await input(page, form.contactPhone).blur()
    await expect(input(page, form.contactPhone), value).toHaveAccessibleDescription(
      new RegExp(`^${errors.contactPhoneInvalid.replace(/[+.]/g, '\\$&')}`),
    )
  }

  // Gửi: dòng tổng liệt kê ô lỗi theo thứ tự ô, nhận focus; dữ liệu giữ nguyên.
  await submitCreate(page).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toHaveText(
    `${form.summaryCreate} ${form.companyName}, ${form.contactPerson}, ${form.contactPhone}, ${form.username}.`,
  )
  await expect(input(page, form.companyName)).toHaveAccessibleDescription(errors.companyNameRequired)
  await expect(input(page, form.taxCode)).toHaveValue('0312345678-001')
  await summary(page).getByRole('link', { name: form.contactPhone }).click()
  await expect(input(page, form.contactPhone)).toBeFocused()

  // Kiểm sự vắng mặt: chờ đủ lâu cho một request.
  await page.waitForTimeout(300)
  expect(posts).toEqual([])
  await expect(page).toHaveURL(CREATE_URL)

  // "Hủy" về bảng.
  await page.getByRole('button', { name: form.cancel, exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
  await context.close()
})

test('sao chép: mật khẩu vào clipboard, nút "Đã sao chép" rồi trở lại; không sao chép được thì bôi chọn mật khẩu; Tab tới "Sao chép", "Đóng", "Sửa"; dải, toast và chip đọc được ở theme Sáng và Tối', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { permissions: ['clipboard-read', 'clipboard-write'] })
  const created = await createStaff(page, 'RTG_OPERATOR', 'Đoàn Nguyễn Gia Kiệt')
  await expect(heading(page)).toBeFocused()

  // Tương phản (đo khi toast còn hiện, trước 5 giây): chữ của dải, mật khẩu, toast và chip ở
  // theme Sáng và Tối đạt 4,5:1.
  const createdToast = toast(page, fill(accounts.toast.created, { username: created.username }))
  await expect(createdToast).toBeVisible()
  await expect(banner(page)).toHaveCSS('background-color', 'rgb(62, 66, 71)')
  expect(await contrastOf(page, '[data-slot=banner] p'), 'dải, theme Sáng').toBeGreaterThanOrEqual(4.5)
  expect(await contrastOf(page, '[data-slot=toast] p'), 'toast, theme Sáng').toBeGreaterThanOrEqual(4.5)
  await page.getByRole('button', { name: common.shell.theme.dark, exact: true }).click()
  await expect(banner(page)).toHaveCSS('background-color', 'rgb(208, 208, 208)')
  await expect(createdToast).toHaveCSS('background-color', 'rgb(28, 28, 28)')
  expect(await contrastOf(page, '[data-slot=banner] p'), 'dải, theme Tối').toBeGreaterThanOrEqual(4.5)
  expect(await contrastOf(page, '[data-slot=temporary-password]'), 'mật khẩu, theme Tối').toBeGreaterThanOrEqual(4.5)
  expect(await contrastOf(page, '[data-slot=toast] p'), 'toast, theme Tối').toBeGreaterThanOrEqual(4.5)
  for (let index = 0; index < 2; index += 1) {
    expect(await contrastOf(page, '[data-slot=chip]', index), `chip ${index}, theme Tối`).toBeGreaterThanOrEqual(4.5)
  }
  await page.getByRole('button', { name: common.shell.theme.light, exact: true }).click()
  await expect(createdToast).toHaveCSS('background-color', 'rgb(255, 255, 255)')

  // Bàn phím: từ h1, Tab tới "Sao chép", "Đóng", rồi "Sửa" của dòng.
  await heading(page).focus()
  const copyButton = banner(page).getByRole('button', { name: accounts.temporaryPassword.copy, exact: true })
  const closeButton = banner(page).getByRole('button', { name: accounts.temporaryPassword.close, exact: true })
  await page.keyboard.press('Tab')
  await expect(copyButton).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(closeButton).toBeFocused()
  // Vòng focus hai lớp: 2px on-status sát nút, 2px mực ngoài.
  await expect(closeButton).toHaveCSS('outline-width', '2px')
  await expect(closeButton).toHaveCSS('outline-color', 'rgb(0, 0, 0)')
  await expect(closeButton).toHaveCSS('box-shadow', /rgb\(255, 255, 255\) 0px 0px 0px 2px/)
  await tabTo(page, editLink(page, created.username))

  // Sao chép được.
  await copyButton.click()
  const copied = banner(page).getByRole('button', { name: accounts.temporaryPassword.copied, exact: true })
  await expect(copied).toBeVisible()
  expect(await page.evaluate<string>('navigator.clipboard.readText()')).toBe(created.password)
  // Khoảng 2 giây sau trở lại "Sao chép".
  await expect(copyButton).toBeVisible({ timeout: 4000 })

  // Trình duyệt chặn: mật khẩu được bôi chọn sẵn, kèm câu hướng dẫn.
  await page.evaluate("navigator.clipboard.writeText = () => Promise.reject(new Error('Bị chặn'))")
  await copyButton.click()
  await expect(banner(page)).toContainText(accounts.temporaryPassword.copyFailed)
  expect(await page.evaluate<string>('String(window.getSelection())')).toBe(created.password)
  await context.close()
})

test('mất mật khẩu tạm: "Đóng", tải lại, hoặc rời rồi quay lại bảng thì dải không còn', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')

  // "Đóng": dải mất, focus sang "Tạo tài khoản".
  await createStaff(page)
  await banner(page).getByRole('button', { name: accounts.temporaryPassword.close, exact: true }).click()
  await expect(banner(page)).toHaveCount(0)
  await expect(page.getByRole('link', { name: accounts.create, exact: true })).toBeFocused()

  // Tải lại trang.
  const reloaded = await createStaff(page)
  await page.reload()
  await expect(rowOf(page, reloaded.username)).toBeVisible()
  await expect(banner(page)).toHaveCount(0)
  await expect(page.getByText(reloaded.password)).toHaveCount(0)

  // Rời màn (Nhật ký) rồi quay lại bằng menu.
  const left = await createStaff(page)
  await mainNav(page).getByRole('link', { name: common.shell.screens['nhat-ky'] }).click()
  await expect(page).toHaveURL(/\/nhat-ky/)
  // Chờ màn Nhật ký hiện hẳn (bảng tài khoản đã gỡ khỏi trang).
  await expect(heading(page)).toHaveText(common.shell.screens['nhat-ky'])
  await expect(banner(page)).toHaveCount(0)
  await openAccountsFromMenu(page)
  await expect(rowOf(page, left.username)).toBeVisible()
  await expect(banner(page)).toHaveCount(0)
  // Back của trình duyệt (qua D4, Nhật ký) về bảng cũ (nơi dải đã hiện) cũng không còn.
  await page.goBack()
  await expect(heading(page)).toHaveText(common.shell.screens['tau-chuyen'])
  await page.goBack()
  await expect(heading(page)).toHaveText(common.shell.screens['nhat-ky'])
  await page.goBack()
  await expect(page).toHaveURL(LIST_URL)
  await expect(rowOf(page, left.username)).toBeVisible()
  await expect(banner(page)).toHaveCount(0)
  // Không nằm trong storage.
  expect(await page.evaluate<string>('JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage })')).not.toContain(
    left.password,
  )
  await context.close()
})

test('sửa: tên đăng nhập chỉ đọc, vai trò chỉ trong nhân viên; gửi version và trường đã đổi; về bảng, toast, dòng hiện giá trị mới', async ({
  browser,
}) => {
  expect(staff, 'cần tài khoản do test "tạo nhân viên" tạo').toBeDefined()
  expect(customer, 'cần tài khoản do test "tạo khách hàng" tạo').toBeDefined()
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto('/quan-tri/tai-khoan')

  // Nhân viên (Cổng, đã đổi mật khẩu ở test AC).
  await editLink(page, staff!.username).click()
  await expect(page).toHaveURL(new RegExp(`/quan-tri/tai-khoan/${staff!.id}$`))
  await expect(heading(page)).toHaveText(form.editHeading)
  await expect(heading(page)).toBeFocused()
  await expect(subnav(page).getByRole('link', { name: common.shell.screens['tai-khoan'] })).toHaveAttribute('aria-current', 'page')
  const usernameField = page.getByLabel(form.username, { exact: true })
  await expect(usernameField).toHaveValue(staff!.username)
  await expect(usernameField).toHaveAttribute('readonly', '')
  await expect(roleSelect(page)).toHaveValue('GATE')
  await expect(roleSelect(page).locator('option')).toHaveText([
    common.roles.GATE,
    common.roles.RTG_OPERATOR,
    common.roles.DISPATCHER_ADMIN,
    common.roles.MANAGER,
  ])
  await expect(input(page, form.name)).toHaveValue('Nguyễn Quang Minh')

  const newName = `Nguyễn Lê Gia Bảo ${Math.random().toString(36).slice(2, 6)}`
  await input(page, form.name).fill(newName)
  await roleSelect(page).selectOption('MANAGER')
  const patch = page.waitForRequest((request) => isAccountsApi(request) && request.method() === 'PATCH')
  await submitUpdate(page).click()
  const body = (await patch).postDataJSON() as Record<string, unknown>
  expect(body).toEqual({ version: expect.any(Number), name: newName, role: 'MANAGER' })
  await expect(page).toHaveURL(LIST_URL)
  await expect(toast(page, fill(accounts.toast.updated, { username: staff!.username }))).toBeVisible()
  const cells = rowOf(page, staff!.username).locator('td')
  await expect(cells.nth(0)).toHaveText(`${newName}${staff!.username}`)
  await expect(cells.nth(1)).toHaveText(common.roles.MANAGER)

  // Khách hàng: vai trò chỉ đọc kèm lý do; chỉ gửi trường doanh nghiệp đã đổi.
  await editLink(page, customer!.username).click()
  await expect(heading(page)).toHaveText(form.editHeading)
  const customerRole = page.getByLabel(form.role, { exact: true })
  await expect(customerRole).toHaveValue(common.roles.CUSTOMER)
  await expect(customerRole).toHaveAttribute('readonly', '')
  await expect(customerRole).toHaveAccessibleDescription(form.customerRoleFixed)
  await expect(input(page, form.companyName)).toHaveValue(customer!.companyName)
  await expect(input(page, form.taxCode)).toHaveValue(customer!.taxCode)
  await input(page, form.contactPerson).fill('Hoàng Anh Thư')
  const customerPatch = page.waitForRequest((request) => isAccountsApi(request) && request.method() === 'PATCH')
  await submitUpdate(page).click()
  expect((await customerPatch).postDataJSON()).toEqual({ version: expect.any(Number), company: { contact_person: 'Hoàng Anh Thư' } })
  await expect(page).toHaveURL(LIST_URL)
  await expect(toast(page, fill(accounts.toast.updated, { username: customer!.username }))).toBeVisible()
  await context.close()
})

test('sửa trùng lúc: 409 STALE_VERSION hiện thông điệp máy chủ ở đầu form; "Tải lại" nạp giá trị mới, bỏ thay đổi đang nhập', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const original = accountJson({ id: 990201, username: 'sua-trung-luc', name: 'Tên ban đầu', role: 'GATE', version: 4 })
  const changed = { ...original, name: 'Tên do người khác sửa', role: 'RTG_OPERATOR' as const, version: 5 }
  const state = { reloaded: false }
  const patches: unknown[] = []
  await page.route('**/api/accounts/990201', async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: state.reloaded ? changed : original })
    patches.push(route.request().postDataJSON())
    if (patches.length === 1) {
      state.reloaded = true
      return route.fulfill({ status: 409, json: { code: 'STALE_VERSION', message: STALE_MESSAGE, fields: {} } })
    }
    return route.fulfill({ json: { ...changed, name: 'Tên sau khi tải lại', version: 6 } })
  })

  await page.goto('/quan-tri/tai-khoan/990201')
  await expect(input(page, form.name)).toHaveValue('Tên ban đầu')
  await input(page, form.name).fill('Đang nhập dở')
  await submitUpdate(page).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toContainText(STALE_MESSAGE)
  expect(patches[0]).toEqual({ version: 4, name: 'Đang nhập dở' })
  await expect(input(page, form.name)).toHaveValue('Đang nhập dở')

  await summary(page).getByRole('button', { name: form.reload, exact: true }).click()
  await expect(input(page, form.name)).toHaveValue('Tên do người khác sửa')
  await expect(roleSelect(page)).toHaveValue('RTG_OPERATOR')
  await expect(summary(page)).toHaveCount(0)
  // Nút vừa bấm đã mất: focus vào ô sửa được đầu tiên.
  await expect(roleSelect(page)).toBeFocused()
  // "Tải lại" chỉ nạp lại, không gửi lại PATCH cũ (nút nằm trong form nên phải là type="button").
  await page.waitForTimeout(300)
  expect(patches).toHaveLength(1)

  // Lưu lại: gửi version mới.
  await input(page, form.name).fill('Tên sau khi tải lại')
  await submitUpdate(page).click()
  await expect(page).toHaveURL(LIST_URL)
  expect(patches[1]).toEqual({ version: 5, name: 'Tên sau khi tải lại' })
  await context.close()
})

test('sửa rồi "Hủy": về bảng, không gửi PATCH, thay đổi đang nhập bị bỏ', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const original = accountJson({ id: 990202, username: 'huy-khong-luu', name: 'Tên giữ nguyên', role: 'GATE', version: 2 })
  const patches: unknown[] = []
  await page.route('**/api/accounts/990202', async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: original })
    patches.push(route.request().postDataJSON())
    return route.fulfill({ json: { ...original, name: 'Không được lưu', version: 3 } })
  })

  await page.goto('/quan-tri/tai-khoan/990202')
  await expect(input(page, form.name)).toHaveValue('Tên giữ nguyên')
  // Form hợp lệ: nếu "Hủy" là nút gửi thì thay đổi này sẽ bị lưu.
  await input(page, form.name).fill('Không được lưu')
  await page.getByRole('button', { name: form.cancel, exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
  // Kiểm sự vắng mặt: chờ đủ lâu cho một request.
  await page.waitForTimeout(300)
  expect(patches).toEqual([])
  await context.close()
})

test('quản trị cuối: ô vai trò aria-disabled kèm lý do, không đổi được; API 409 LAST_ACTIVE_ADMIN thì hiện thông điệp', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const lastAdmin = accountJson({
    id: 990301,
    username: 'quan-tri-cuoi',
    name: 'Quản trị cuối',
    role: 'DISPATCHER_ADMIN',
    is_last_active_admin: true,
  })
  const otherAdmin = accountJson({ id: 990302, username: 'quan-tri-khac', name: 'Quản trị khác', role: 'DISPATCHER_ADMIN' })
  const patches: unknown[] = []
  await page.route(/\/api\/accounts\/99030[12]$/, async (route) => {
    const id = Number(new URL(route.request().url()).pathname.split('/').pop())
    if (route.request().method() === 'GET') return route.fulfill({ json: id === lastAdmin.id ? lastAdmin : otherAdmin })
    patches.push(route.request().postDataJSON())
    return route.fulfill({ status: 409, json: { code: 'LAST_ACTIVE_ADMIN', message: LAST_ADMIN_MESSAGE, fields: {} } })
  })

  await page.goto(`/quan-tri/tai-khoan/${lastAdmin.id}`)
  await expect(roleSelect(page)).toHaveValue('DISPATCHER_ADMIN')
  await expect(roleSelect(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(roleSelect(page)).toHaveAccessibleDescription(form.lastAdmin)
  await expect(page.getByText(form.lastAdmin, { exact: true })).toBeVisible()
  // Vẫn nhận focus (đọc được lý do) nhưng phím không đổi được giá trị.
  await roleSelect(page).focus()
  await expect(roleSelect(page)).toBeFocused()
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowUp')
  await expect(roleSelect(page)).toHaveValue('DISPATCHER_ADMIN')
  // Sửa họ tên thì không gửi vai trò.
  await input(page, form.name).fill('Quản trị cuối (đã sửa)')
  await submitUpdate(page).click()
  await expect(summary(page)).toContainText(LAST_ADMIN_MESSAGE)
  expect(patches[0]).toEqual({ version: 1, name: 'Quản trị cuối (đã sửa)' })

  // Máy chủ từ chối hạ vai trò: thông điệp nguyên văn ở đầu form, không có "Tải lại".
  await page.goto(`/quan-tri/tai-khoan/${otherAdmin.id}`)
  await expect(roleSelect(page)).not.toHaveAttribute('aria-disabled', 'true')
  await roleSelect(page).selectOption('MANAGER')
  await submitUpdate(page).click()
  await expect(summary(page)).toBeFocused()
  await expect(summary(page)).toContainText(LAST_ADMIN_MESSAGE)
  await expect(summary(page).getByRole('button', { name: form.reload })).toHaveCount(0)
  await expect(roleSelect(page)).toHaveValue('MANAGER')
  expect(patches[1]).toEqual({ version: 1, role: 'MANAGER' })
  await expect(page).toHaveURL(new RegExp(`/quan-tri/tai-khoan/${otherAdmin.id}$`))
  await context.close()
})

test('hẹp: dưới 1024px subnav thành ô chọn ở đầu trang; bảng cuộn trong vùng riêng; không cuộn ngang ở 390, 1023, 1024, 1440px', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { viewport: { width: 390, height: 844 } })
  const longCompany = 'Công ty Cổ phần Vận tải và Dịch vụ Logistics Quốc tế Đông Nam Á Thái Bình Dương'.slice(0, 80)
  const long = accountJson({
    id: 990401,
    username: 'a-ten-dang-nhap-dai-ba-muoi-k',
    name: longCompany,
    role: 'CUSTOMER',
    company: { name: longCompany, tax_code: '0312345678-001', contact_person: 'Hoàng Hải Trang', contact_phone: '0901 234 567' },
    status: 'PENDING_PASSWORD_CHANGE',
  })
  await mockList(page, () => ({ json: { count: 4, items: [long, ...MOCK_ACCOUNTS] } }))
  await page.goto('/quan-tri/tai-khoan')
  await expect(bodyRows(page)).toHaveCount(4)

  const picker = page.getByRole('combobox', { name: common.admin.subnav, exact: true })
  for (const width of [390, 1023, 1024, 1440]) {
    await page.setViewportSize({ width, height: 844 })
    await expect(bodyRows(page)).toHaveCount(4)
    expect(await horizontalOverflow(page), `trang cuộn ngang ở ${width}px`).toBe(0)
    if (width < 1024) {
      await expect(subnav(page)).toBeHidden()
      await expect(picker).toBeVisible()
      await expect(picker).toHaveValue('/quan-tri/tai-khoan')
      await expect(picker.locator('option')).toHaveText([
        common.shell.screens['tau-chuyen'],
        common.shell.screens.import,
        common.shell.screens['cau-hinh-bai'],
        common.shell.screens['thiet-bi'],
        common.shell.screens['tai-khoan'],
        common.shell.screens['api-key'],
      ])
      await expect(picker).toHaveAccessibleDescription(common.admin.subnavHint)
      // Ô chọn ở đầu trang, trên h1.
      expect((await picker.boundingBox())?.y ?? 0).toBeLessThan((await heading(page).boundingBox())?.y ?? 0)
      if (width === 390) {
        // Bảng rộng hơn khung: cuộn ngang trong vùng bảng (có nhãn, nhận focus).
        expect(await tableOverflow(page), `vùng bảng không cuộn ngang ở ${width}px`).toBeGreaterThan(0)
        await expect(table(page)).toHaveAttribute('tabindex', '0')
      }
    } else {
      await expect(subnav(page)).toBeVisible()
      await expect(picker).toBeHidden()
      expect(await tableOverflow(page), `bảng tràn khung ở ${width}px`).toBeLessThanOrEqual(0)
    }
  }

  // Trang tạo (kèm dòng tổng lỗi) và trang sửa cũng không cuộn ngang.
  await page.route('**/api/accounts/990401', (route) => route.fulfill({ json: long }))
  for (const width of [390, 1024]) {
    await page.setViewportSize({ width, height: 844 })
    await page.goto('/quan-tri/tai-khoan/tao')
    await roleSelect(page).selectOption('CUSTOMER')
    await submitCreate(page).click()
    await expect(summary(page)).toBeVisible()
    expect(await horizontalOverflow(page), `trang tạo cuộn ngang ở ${width}px`).toBe(0)
    await page.goto('/quan-tri/tai-khoan/990401')
    await expect(input(page, form.companyName)).toHaveValue(longCompany)
    expect(await horizontalOverflow(page), `trang sửa cuộn ngang ở ${width}px`).toBe(0)
  }
  await context.close()
})

test('S3: nhật ký có "Tạo tài khoản", "Sửa tài khoản"; nhãn Doanh nghiệp, Mã số thuế; "Thông tin cá nhân đã đổi: Họ tên"', async ({
  browser,
}) => {
  expect(staff, 'cần tài khoản do test "tạo nhân viên" tạo').toBeDefined()
  expect(customer, 'cần tài khoản do test "tạo khách hàng" tạo').toBeDefined()
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const changesOf = (action: string) =>
    auditRows(page)
      .filter({ has: page.locator('td:nth-child(3)', { hasText: new RegExp(`^${action}$`) }) })
      .locator('td')
      .nth(4)
      .getByRole('listitem')

  await page.goto(`/nhat-ky?loai-doi-tuong=User&doi-tuong=${staff!.id}&ma-doi-tuong=${staff!.username}`)
  await expect(changesOf(common.audit.actions.USER_UPDATE)).toHaveText([
    `Vai trò: ${common.roles.GATE} → ${common.roles.MANAGER}`,
    'Thông tin cá nhân đã đổi: Họ tên',
  ])
  await expect(changesOf(common.audit.actions.USER_CREATE)).toHaveText([
    `Vai trò: — → ${common.roles.GATE}`,
    'Phải đổi mật khẩu: — → Có',
    'Thông tin cá nhân đã đổi: Họ tên',
  ])

  await page.goto(`/nhat-ky?loai-doi-tuong=User&doi-tuong=${customer!.id}&ma-doi-tuong=${customer!.username}`)
  await expect(changesOf(common.audit.actions.USER_CREATE)).toHaveText([
    `Vai trò: — → ${common.roles.CUSTOMER}`,
    `Doanh nghiệp: — → ${customer!.companyName}`,
    `Mã số thuế: — → ${customer!.taxCode}`,
    'Phải đổi mật khẩu: — → Có',
    'Thông tin cá nhân đã đổi: Người liên hệ, Số điện thoại',
  ])
  await expect(changesOf(common.audit.actions.USER_UPDATE)).toHaveText(['Thông tin cá nhân đã đổi: Người liên hệ'])
  await context.close()
})

test('toast: tối đa 3 cái, cái cũ nhất nhường chỗ, tự ẩn sau 5 giây; mở lại trang sửa thì PATCH gửi version của lần GET mới nhất', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  // Đồng hồ giả, dừng sau khi bảng hiện: toast chỉ tự ẩn khi test tua giờ, nên máy chậm không
  // làm toast cũ ẩn trước lúc đếm.
  await page.clock.install()
  const fake = accountJson({ id: 990501, username: 'luu-nhieu-lan', name: 'Lưu Nhiều Lần', role: 'GATE' })
  await mockList(page, () => ({ json: { count: 1, items: [fake] } }))
  let version = 1
  const reads: number[] = []
  const patches: unknown[] = []
  await page.route('**/api/accounts/990501', async (route) => {
    if (route.request().method() === 'GET') {
      reads.push(version)
      return route.fulfill({ json: { ...fake, version } })
    }
    patches.push(route.request().postDataJSON())
    version += 1
    return route.fulfill({ json: { ...fake, version } })
  })
  await page.goto('/quan-tri/tai-khoan')
  await expect(bodyRows(page)).toHaveCount(1)
  await page.clock.pauseAt(new Date((await page.evaluate<number>('Date.now()')) + 1000))

  // Đồng hồ đứng yên thì react-query (báo kết quả bằng setTimeout 0) cũng đứng: mỗi lần chờ
  // nhích đồng hồ 1 ms cho tới khi điều kiện đúng. Thời gian giả trôi rất ít, không đủ làm
  // toast tự ẩn.
  async function tickUntil(what: string, ready: () => Promise<boolean>) {
    for (let attempt = 0; attempt < 2000; attempt += 1) {
      if (await ready()) return
      await page.clock.runFor(1)
    }
    throw new Error(`Chưa thấy: ${what}`)
  }
  const message = fill(accounts.toast.updated, { username: fake.username })
  const toastCount = () => page.locator('[data-slot=toast]').filter({ hasText: message }).count()
  const startedAt = await page.evaluate<number>('Date.now()')
  for (let round = 1; round <= 4; round += 1) {
    await editLink(page, fake.username).click()
    await tickUntil(`form sửa lượt ${round}`, async () =>
      (await page.evaluate<string>("document.getElementById('tai-khoan-ho-ten')?.value ?? ''")) === fake.name,
    )
    await submitUpdate(page).click()
    await tickUntil(`bảng và toast lượt ${round}`, async () =>
      LIST_URL.test(page.url()) && (await toastCount()) === Math.min(round, 3) && (await editLink(page, fake.username).count()) === 1,
    )
    // Mỗi lần mở trang sửa đọc lại từ máy chủ; PATCH gửi đúng version vừa đọc.
    expect(reads).toHaveLength(round)
    expect(patches[round - 1]).toEqual({ version: reads[round - 1] })
  }
  expect(reads).toEqual([1, 2, 3, 4])
  // Thời gian giả của cả bốn lượt ngắn hơn hẳn 5 giây: toast cũ biến mất là do nhường chỗ.
  expect((await page.evaluate<number>('Date.now()')) - startedAt).toBeLessThan(1000)

  // Tự ẩn sau 5 giây: 4 giây sau vẫn còn đủ 3 cái, quá 5 giây thì hết.
  await page.clock.runFor(4000)
  expect(await toastCount()).toBe(3)
  await page.clock.runFor(1100)
  await tickUntil('toast tự ẩn', async () => (await toastCount()) === 0)
  await context.close()
})

test('next sau đăng nhập: /quan-tri/tai-khoan/tao và /quan-tri dùng được với Điều độ/Quản trị; Quản lý mở /quan-tri/tai-khoan thì về màn đầu', async ({
  browser,
}) => {
  const cases: [RoleKey, string, RegExp][] = [
    ['DISPATCHER_ADMIN', '/quan-tri/tai-khoan/tao', CREATE_URL],
    // /quan-tri là mục đầu của Quản trị mà vai trò xem được: D4 · Tàu/chuyến (story 2.3).
    ['DISPATCHER_ADMIN', '/quan-tri', ADMIN_HOME_URL],
    ['MANAGER', '/quan-tri/tai-khoan', new RegExp(`${SESSIONS.MANAGER.home}$`)],
  ]
  for (const [role, next, expected] of cases) {
    const context = await browser.newContext({ viewport: DESKTOP })
    const page = await context.newPage()
    await page.goto(`/dang-nhap?next=${encodeURIComponent(next)}`)
    await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(SESSIONS[role].username)
    await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: common.login.submit, exact: true }).click()
    await expect(page, `${role} next=${next}`).toHaveURL(expected)
    await context.close()
  }
})

test('dải mật khẩu: về bảng trong lúc máy chủ chưa trả lời thì bảng đang mở vẫn nhận mật khẩu và dòng mới', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto('/quan-tri/tai-khoan/tao')
  const username = uniqueUsername()
  await roleSelect(page).selectOption('GATE')
  await input(page, form.name).fill('Võ Phan Thanh Hương')
  await input(page, form.username).fill(username)
  // POST chậm: máy chủ chỉ trả lời khi test cho phép.
  const gate = deferred()
  await page.route(isListRequest, async (route) => {
    if (route.request().method() === 'POST') await gate.promise
    await route.continue()
  })
  await submitCreate(page).click()
  await expect(page.getByRole('button', { name: form.submittingCreate, exact: true })).toBeVisible()

  // Về bảng bằng subnav khi POST còn chờ: bảng mở trước lúc mật khẩu được chuyển giao.
  await subnav(page).getByRole('link', { name: common.shell.screens['tai-khoan'] }).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(common.shell.screens['tai-khoan'])
  await expect(bodyRows(page).first()).toBeVisible()
  await expect(banner(page)).toHaveCount(0)

  gate.resolve()
  await expect(banner(page)).toContainText(fill(accounts.temporaryPassword.title, { username }))
  expect(((await passwordText(page).textContent()) ?? '').length).toBeGreaterThanOrEqual(10)
  await expect(toast(page, fill(accounts.toast.created, { username }))).toBeVisible()
  await expect(rowOf(page, username)).toBeVisible()
  await expect(page).toHaveURL(LIST_URL)
  await context.close()
})

test('dải mật khẩu: không về được bảng (bị chuyển hướng) thì mật khẩu tự hết hạn, lần mở bảng sau đó không còn', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  // Ngay sau khi tạo, GET /api/me (route guard của bảng) báo một lần là còn cờ đổi mật khẩu:
  // guard chuyển sang bước "Đặt mật khẩu mới", máy chủ thật nói không còn cờ, nên về màn đầu.
  const state = { fakeFlag: false }
  await page.route('**/api/me', async (route) => {
    if (!state.fakeFlag) return route.continue()
    state.fakeFlag = false
    const response = await route.fetch()
    return route.fulfill({ response, json: { ...((await response.json()) as object), must_change_password: true } })
  })
  await page.route(isListRequest, async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    const response = await route.fetch()
    state.fakeFlag = true
    return route.fulfill({ response })
  })

  const username = uniqueUsername()
  await page.goto('/quan-tri/tai-khoan/tao')
  await roleSelect(page).selectOption('GATE')
  await input(page, form.name).fill('Huỳnh Trần Bảo Hương')
  await input(page, form.username).fill(username)
  await submitCreate(page).click()
  await expect(page).toHaveURL(new RegExp(`${SESSIONS.DISPATCHER_ADMIN.home}$`))
  await expect(heading(page)).toHaveText(common.shell.screens.bai)

  // Quá thời hạn chờ (30 giây) rồi mới mở bảng: không còn dải mật khẩu.
  await page.clock.runFor(31_000)
  await openAccountsFromMenu(page)
  await expect(rowOf(page, username)).toBeVisible()
  await expect(banner(page)).toHaveCount(0)
  await context.close()
})

test('Điều độ/Quản trị tự đổi vai trò của mình sang Quản lý: lưu xong về màn đầu của vai trò mới, kèm toast', async ({
  browser,
}) => {
  // Tài khoản Điều độ/Quản trị riêng của test (không đụng e2e-dieu-do).
  const creator = await openAs(browser, 'DISPATCHER_ADMIN')
  const self = await createStaff(creator.page, 'DISPATCHER_ADMIN', 'Trịnh Mai Khanh')
  await creator.context.close()

  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await login(page, self.username, self.password)
  await expect(page).toHaveURL(/\/dang-nhap\/mat-khau-moi$/)
  const newPassword = `Mat-khau-moi-${Date.now()}`
  await page.getByLabel(`${common.initialPassword.newPassword} ${common.form.required}`, { exact: true }).fill(newPassword)
  await page.getByLabel(`${common.initialPassword.confirm} ${common.form.required}`, { exact: true }).fill(newPassword)
  await page.getByRole('button', { name: common.initialPassword.submit, exact: true }).click()
  await expect(page).toHaveURL(new RegExp(`${SESSIONS.DISPATCHER_ADMIN.home}$`))

  await page.goto(`/quan-tri/tai-khoan/${self.id}`)
  await expect(roleSelect(page)).toHaveValue('DISPATCHER_ADMIN')
  await expect(roleSelect(page)).not.toHaveAttribute('aria-disabled', 'true')
  await roleSelect(page).selectOption('MANAGER')
  await submitUpdate(page).click()

  await expect(page).toHaveURL(new RegExp(`${SESSIONS.MANAGER.home}$`))
  // Màn đầu của Quản lý là S1 · Dashboard vận hành (story 8.2).
  await expect(heading(page)).toHaveText(common.shell.screens['bao-cao'])
  await expect(toast(page, fill(accounts.toast.updated, { username: self.username }))).toBeVisible()
  // Menu của Quản lý: "Quản trị" mở mục đầu D4 · Tàu/chuyến (story 2.3), không có "Tài khoản".
  await expect(mainNav(page).getByRole('link')).toHaveText([
    common.shell.screens.bai,
    common.shell.screens['hang-doi'],
    common.shell.screens['luot-xe-cong'],
    common.shell.screens.container,
    common.shell.groups['bao-cao'],
    common.shell.screens['nhat-ky'],
    common.shell.groups['quan-tri'],
  ])
  await expect(adminNavLink(page)).toHaveAttribute('href', '/quan-tri/tau-chuyen')
  await context.close()
})

test('sửa nhân viên chưa có tên: chỉ đổi vai trò thì lưu được, không lỗi ô, không dòng tổng; PATCH đúng { version, role }', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const nameless = accountJson({ id: 990601, username: 'chua-co-ten', name: '', role: 'GATE', version: 7 })
  const patches: unknown[] = []
  await page.route('**/api/accounts/990601', async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: nameless })
    patches.push(route.request().postDataJSON())
    return route.fulfill({ json: { ...nameless, role: 'MANAGER', version: 8 } })
  })
  await page.goto('/quan-tri/tai-khoan/990601')
  await expect(input(page, form.name)).toHaveValue('')
  // Rời ô họ tên còn trống nhưng chưa đổi: máy chủ không kiểm trường không gửi, nên không báo lỗi.
  await input(page, form.name).focus()
  await input(page, form.name).blur()
  await expect(input(page, form.name)).not.toHaveAttribute('aria-invalid', 'true')

  await roleSelect(page).selectOption('MANAGER')
  await submitUpdate(page).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(summary(page)).toHaveCount(0)
  expect(patches).toEqual([{ version: 7, role: 'MANAGER' }])
  await context.close()
})

test('trang sửa lỗi: id sai thì X1 "không tìm thấy", không gọi API; 404 thì lỗi kèm link về danh sách; 500 thì "Thử lại" gọi lại', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const seen: string[] = []
  page.on('request', (request) => {
    if (isAccountsApi(request)) seen.push(new URL(request.url()).pathname)
  })
  for (const id of ['abc', '0', '01', '1.5']) {
    await page.goto(`/quan-tri/tai-khoan/${id}`)
    await expect(heading(page), id).toHaveText(common.x1.notFound.heading)
  }
  await page.waitForLoadState('networkidle')
  expect(seen).toEqual([])

  // 404: thử lại vô ích, chỉ có link về danh sách.
  await page.route('**/api/accounts/990701', (route) =>
    route.fulfill({ status: 404, json: { code: 'NOT_FOUND', message: 'Không tìm thấy dữ liệu yêu cầu.', fields: {} } }),
  )
  await page.goto('/quan-tri/tai-khoan/990701')
  const notFound = page.getByRole('alert').filter({ hasText: form.loadError })
  await expect(notFound).toContainText('Không tìm thấy dữ liệu yêu cầu.')
  await expect(notFound.getByRole('button', { name: accounts.retry })).toHaveCount(0)
  await notFound.getByRole('link', { name: form.backToList, exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)

  // 500 rồi trả lời được: "Thử lại" gọi lại GET và hiện form.
  const fake = accountJson({ id: 990702, username: 'loi-roi-duoc', name: 'Lỗi Rồi Được' })
  let gets = 0
  await page.route('**/api/accounts/990702', (route) => {
    gets += 1
    return gets === 1
      ? route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
      : route.fulfill({ json: fake })
  })
  await page.goto('/quan-tri/tai-khoan/990702')
  const failed = page.getByRole('alert').filter({ hasText: form.loadError })
  await expect(failed).toContainText(common.errors.server)
  await failed.getByRole('button', { name: accounts.retry, exact: true }).click()
  await expect(input(page, form.name)).toHaveValue(fake.name)
  expect(gets).toBe(2)
  await context.close()
})
