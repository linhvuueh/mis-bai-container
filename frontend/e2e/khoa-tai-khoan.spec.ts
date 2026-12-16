import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request, type Route } from '@playwright/test'
import { fillReason, reasonChoice, reasonText } from './reason.ts'

// I/O Matrix story 1.8 phần B: khóa, mở khóa, đặt lại mật khẩu trên D11 (/quan-tri/tai-khoan).
// Nút trên hàng, khối xác nhận mở ngay dưới hàng, ô lý do dùng chung, bộ gửi hành động
// (Idempotency-Key theo lần bấm), dải mật khẩu tạm khi đặt lại, nhãn S3.
//
// Luồng khóa, mở khóa, đặt lại đi tới máy chủ thật, chỉ trên tài khoản do test tạo (không
// khóa hay đặt lại tài khoản e2e-*). Các ca lỗi (409, 422, mạng, 5xx, `replayed`) và các hàng
// cố định (quản trị cuối, hàng của chính mình) giả bằng page.route.
//
// Tài khoản tạo ở đây được `manage.py reset_e2e_created_accounts` dọn trước và sau Playwright
// (`scripts/check.sh e2e`). Tên đăng nhập mới bắt đầu bằng "a" + mốc thời gian đảo ngược (như
// e2e/tai-khoan.spec.ts):
// tài khoản mới hơn xếp trước, nên luôn nằm trong 200 dòng đầu của bảng. Điều độ/Quản trị
// đăng nhập một lần (beforeAll); các test chạy nối tiếp, test sau dùng tài khoản test trước
// tạo. Chữ giao diện đọc từ file dịch; câu do máy chủ soạn ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  initialPassword: { newPassword: string; confirm: string; submit: string }
  shell: { theme: { light: string; dark: string }; mainNav: string; screens: LabelMap; groups: LabelMap }
  admin: { subnav: string }
  errors: { server: string; network: string }
  reasonField: {
    label: string
    hint: string
    missing: string
    choose: string
    other: string
    presets: Record<'accountLock' | 'accountUnlock', string[]>
  }
  audit: { tableLabel: string; actions: LabelMap; fields: LabelMap; yes: string; no: string; empty: string }
  accounts: {
    tableLabel: string
    status: LabelMap
    lockLabel: string
    unlockLabel: string
    resetPasswordLabel: string
    editLabel: string
    lock: string
    unlock: string
    resetPassword: string
    lastAdminLock: string
    ownReset: string
    create: string
    error: string
    actions: {
      lock: { question: string; submit: string; submitting: string; placeholder: string }
      unlock: { question: string; submit: string; submitting: string; placeholder: string }
      reset: { question: string; submit: string; submitting: string }
      keep: string
      retry: string
    }
    temporaryPassword: { title: string; resetNotice: string; replayed: string; copy: string; close: string }
    toast: { locked: string; unlocked: string; passwordReset: string; created: string }
    form: { role: string; name: string; username: string; submitCreate: string }
  }
}
const accounts = common.accounts
const actions = accounts.actions

const ADMIN = 'e2e-dieu-do'
const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const LIST_URL = /\/quan-tri\/tai-khoan$/
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/

// Câu của máy chủ (mis/common/errors.py, mis/identity/rules/accounts.py, mis/identity/adapters.py).
const REASON_REQUIRED_MESSAGE = 'Cần nhập lý do cho thao tác này.'
const INVALID_TRANSITION_MESSAGE = 'Trạng thái hiện tại không cho phép thao tác này.'
const IDEMPOTENCY_MISMATCH_MESSAGE = 'Yêu cầu gửi lại khác yêu cầu ban đầu.'
const LAST_ADMIN_LOCK_MESSAGE = 'Không khóa được: đây là tài khoản Điều độ/Quản trị cuối cùng còn hoạt động.'
const ACCOUNT_LOCKED_MESSAGE = 'Tài khoản này đã bị khóa. Liên hệ Điều độ/Quản trị.'

let adminCookies: Awaited<ReturnType<BrowserContext['storageState']>>['cookies'] = []

/** Tài khoản do test tạo, dùng lại ở test sau. */
interface Created {
  id: number
  username: string
  password: string
}
/** Khóa rồi mở khóa (chưa đổi mật khẩu lần đầu). */
let lockedOnce: (Created & { lockReason: string; unlockReason: string }) | undefined
/** Đã đặt lại mật khẩu. */
let resetOnce: Created | undefined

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

type Status = 'ACTIVE' | 'PENDING_PASSWORD_CHANGE' | 'LOCKED'

interface AccountJson {
  id: number
  username: string
  name: string
  role: 'CUSTOMER' | 'GATE' | 'RTG_OPERATOR' | 'DISPATCHER_ADMIN' | 'MANAGER'
  company: null
  status: Status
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

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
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

async function openAdmin(browser: Browser, viewport = DESKTOP) {
  const context = await browser.newContext({ viewport, storageState: { cookies: adminCookies, origins: [] } })
  return { context, page: await context.newPage() }
}

async function login(page: Page, username: string, password: string) {
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(password)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
}

/** Đăng nhập bằng mật khẩu tạm rồi đặt mật khẩu mới; dừng ở màn đầu. Trả mật khẩu mới. */
async function activate(page: Page, username: string, temporaryPassword: string, home: RegExp): Promise<string> {
  await login(page, username, temporaryPassword)
  await expect(page).toHaveURL(/\/dang-nhap\/mat-khau-moi$/)
  const newPassword = `Mat-khau-moi-${Date.now()}`
  await page.getByLabel(`${common.initialPassword.newPassword} ${common.form.required}`, { exact: true }).fill(newPassword)
  await page.getByLabel(`${common.initialPassword.confirm} ${common.form.required}`, { exact: true }).fill(newPassword)
  await page.getByRole('button', { name: common.initialPassword.submit, exact: true }).click()
  await expect(page).toHaveURL(home)
  return newPassword
}

const table = (page: Page) => page.getByRole('region', { name: accounts.tableLabel })
/** Hàng dữ liệu (không tính hàng mở rộng chứa khối xác nhận). */
const dataRows = (page: Page) => table(page).locator('tbody tr:not([data-slot=expanded-row])')
const rowOf = (page: Page, username: string) => dataRows(page).filter({ hasText: username })
const statusCell = (page: Page, username: string) => rowOf(page, username).locator('td').nth(3)
const lockButton = (page: Page, username: string) =>
  page.getByRole('button', { name: fill(accounts.lockLabel, { username }), exact: true })
const unlockButton = (page: Page, username: string) =>
  page.getByRole('button', { name: fill(accounts.unlockLabel, { username }), exact: true })
const resetButton = (page: Page, username: string) =>
  page.getByRole('button', { name: fill(accounts.resetPasswordLabel, { username }), exact: true })
const panels = (page: Page) => page.locator('[data-slot=account-action-panel]')
const panel = (page: Page) => panels(page).first()
const reasonSelect = (page: Page) => reasonChoice(page)
const reasonInput = (page: Page) => reasonText(page)
const panelButton = (page: Page, name: string) => panel(page).getByRole('button', { name, exact: true })
const banners = (page: Page) => page.locator('[data-slot=banner]')
const passwordText = (page: Page) => page.locator('[data-slot=temporary-password]')
const toast = (page: Page, text: string) => page.locator('[data-slot=toast]').filter({ hasText: text })
const auditRows = (page: Page) => page.getByRole('region', { name: common.audit.tableLabel }).locator('tbody tr')

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

/** Tỷ lệ tương phản WCAG giữa màu chữ của phần tử khớp `selector` và nền không trong suốt gần
 *  nhất từ chính nó trở lên (như e2e/tai-khoan.spec.ts). */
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

/** id của tài khoản lấy từ link "Sửa" của hàng. */
async function accountIdOf(page: Page, username: string): Promise<number> {
  const href = await page.getByRole('link', { name: fill(accounts.editLabel, { username }), exact: true }).getAttribute('href')
  const id = Number(href?.split('/').pop())
  expect(Number.isInteger(id) && id > 0, `id của ${username}: ${href}`).toBe(true)
  return id
}

/** Tạo tài khoản nhân viên qua D11 (máy chủ thật); dừng ở bảng, dải mật khẩu tạm đã đóng. */
async function createStaff(page: Page, role: AccountJson['role'], name: string): Promise<Created> {
  const username = uniqueUsername()
  await page.goto('/quan-tri/tai-khoan/tao')
  await page.getByLabel(`${accounts.form.role} ${common.form.required}`, { exact: true }).selectOption(role)
  await page.getByLabel(`${accounts.form.name} ${common.form.required}`, { exact: true }).fill(name)
  await page.getByLabel(`${accounts.form.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByRole('button', { name: accounts.form.submitCreate, exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(banners(page)).toContainText(fill(accounts.temporaryPassword.title, { username }))
  const password = (await passwordText(page).textContent()) ?? ''
  expect(password.length, 'mật khẩu tạm').toBeGreaterThanOrEqual(10)
  await banners(page).getByRole('button', { name: accounts.temporaryPassword.close, exact: true }).click()
  await expect(banners(page)).toHaveCount(0)
  await expect(rowOf(page, username)).toBeVisible()
  return { id: await accountIdOf(page, username), username, password }
}

/** POST thao tác trên tài khoản `id` (lock, unlock, reset-password). */
function isActionRequest(request: Request, id: number, action: 'lock' | 'unlock' | 'reset-password'): boolean {
  return request.method() === 'POST' && new URL(request.url()).pathname === `/api/accounts/${id}/${action}`
}

function idempotencyKeyOf(request: Request): string {
  return request.headers()['idempotency-key'] ?? ''
}

/** GET /api/accounts giả. */
async function mockList(page: Page, items: () => AccountJson[]) {
  await page.route(
    (url) => url.pathname === '/api/accounts',
    async (route) => {
      if (route.request().method() !== 'GET') return route.continue()
      const list = items()
      return route.fulfill({ json: { count: list.length, items: list } })
    },
  )
}

/** POST thao tác giả trên các tài khoản giả (id 99xxxx). */
async function mockActions(page: Page, handler: (route: Route, id: number, action: string) => Promise<void> | void) {
  await page.route(/\/api\/accounts\/99\d{4}\/(lock|unlock|reset-password)$/, async (route) => {
    const parts = new URL(route.request().url()).pathname.split('/')
    await handler(route, Number(parts[3]), parts[4])
  })
}

function errorJson(code: string, message: string, fields: Record<string, string[]> = {}) {
  return { code, message, fields }
}

test.beforeAll(async ({ browser }) => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await login(page, ADMIN, PASSWORD)
  await expect(page).toHaveURL(/\/bai$/)
  adminCookies = (await context.storageState()).cookies
  await context.close()
})

// ---------------------------------------------------------------------------------------
// I/O Matrix
// ---------------------------------------------------------------------------------------

test('khóa: khối dưới hàng nêu tài khoản và hậu quả; gửi Idempotency-Key (UUID) và lý do; nút chờ "Đang khóa…"; hàng thành "Đã khóa", nút "Mở khóa tài khoản" nhận focus; toast', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const created = await createStaff(page, 'GATE', 'Lê Tuấn Việt')
  const { username } = created

  // Cột cuối: "Sửa", "Khóa tài khoản", "Đặt lại mật khẩu"; tên đọc kèm tên đăng nhập.
  const actionsCell = rowOf(page, username).locator('td').nth(5)
  await expect(actionsCell.getByRole('link')).toHaveText([/Sửa/])
  await expect(actionsCell.getByRole('button')).toHaveText([accounts.lock, accounts.resetPassword])
  await expect(lockButton(page, username)).toHaveAttribute('aria-expanded', 'false')

  await lockButton(page, username).click()
  await expect(panels(page)).toHaveCount(1)
  // Khối nằm ở hàng ngay dưới hàng của tài khoản, một ô phủ hết các cột.
  const expandedRow = table(page).locator('tbody tr[data-slot=expanded-row]')
  await expect(expandedRow.locator('td')).toHaveAttribute('colspan', '6')
  expect(
    await rowOf(page, username).evaluate((row: unknown) => (row as { nextElementSibling: { dataset: { slot?: string } } | null }).nextElementSibling?.dataset.slot),
  ).toBe('expanded-row')
  await expect(lockButton(page, username)).toHaveAttribute('aria-expanded', 'true')
  await expect(lockButton(page, username)).toHaveAttribute('aria-controls', (await panel(page).getAttribute('id')) ?? '')
  await expect(panel(page)).toContainText(fill(actions.lock.question, { username }))
  await expect(page.getByRole('form', { name: fill(actions.lock.question, { username }) })).toBeVisible()
  await expect(reasonSelect(page)).toBeFocused()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  const reason = `Nghỉ việc từ ngày 20/11/2026 (${username})`
  await fillReason(page, `  ${reason}  `)

  // Máy chủ chậm: nút chính "Đang khóa…" (aria-busy), "Giữ nguyên" chờ, Esc không đóng khối.
  const gate = deferred()
  await page.route(`**/api/accounts/${created.id}/lock`, async (route) => {
    await gate.promise
    await route.continue()
  })
  const post = page.waitForRequest((request) => isActionRequest(request, created.id, 'lock'))
  await panelButton(page, actions.lock.submit).click()
  const request = await post
  expect(idempotencyKeyOf(request)).toMatch(UUID)
  expect(request.postDataJSON()).toEqual({ reason })
  const pending = panelButton(page, actions.lock.submitting)
  await expect(pending).toHaveAttribute('aria-busy', 'true')
  await expect(pending).toHaveAttribute('aria-disabled', 'true')
  await expect(panelButton(page, actions.keep)).toHaveAttribute('aria-disabled', 'true')
  await pending.focus()
  await page.keyboard.press('Escape')
  await expect(panels(page)).toHaveCount(1)
  // Chưa có phản hồi: hàng chưa đổi, chưa có toast.
  await expect(statusCell(page, username)).toHaveText(accounts.status.PENDING_PASSWORD_CHANGE)
  gate.resolve()

  // Máy chủ trả lời: khối đóng, hàng đổi tại chỗ, focus về nút của hàng (đã thành "Mở khóa").
  await expect(panels(page)).toHaveCount(0)
  await expect(statusCell(page, username)).toHaveText(accounts.status.LOCKED)
  await expect(statusCell(page, username).locator('[data-slot=chip]')).toHaveAttribute('data-variant', 'cancelled')
  await expect(unlockButton(page, username)).toBeFocused()
  await expect(unlockButton(page, username)).toHaveText(accounts.unlock)
  await expect(unlockButton(page, username)).toHaveAttribute('aria-expanded', 'false')
  await expect(toast(page, fill(accounts.toast.locked, { username }))).toBeVisible()

  // Tải lại: máy chủ thật đã khóa.
  await page.reload()
  await expect(statusCell(page, username)).toHaveText(accounts.status.LOCKED)
  lockedOnce = { ...created, lockReason: reason, unlockReason: '' }
  await context.close()
})

test('thiếu lý do: ô lý do nhận focus, nhãn "Lý do (bắt buộc)", placeholder "Ví dụ:", tối đa 500 ký tự; nút aria-disabled kèm "Cần lý do để lưu", không gửi; REASON_REQUIRED của máy chủ hiện dưới ô', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const active = accountJson({ id: 990801, username: 'thieu-ly-do', name: 'Thiếu Lý Do' })
  const locked = accountJson({ id: 990802, username: 'thieu-ly-do-khoa', status: 'LOCKED', role: 'MANAGER' })
  await mockList(page, () => [active, locked])
  const posts: unknown[] = []
  await mockActions(page, (route) => {
    posts.push(route.request().postDataJSON())
    return route.fulfill({
      status: 422,
      json: errorJson('REASON_REQUIRED', REASON_REQUIRED_MESSAGE, { reason: [REASON_REQUIRED_MESSAGE] }),
    })
  })
  await page.goto('/quan-tri/tai-khoan')

  for (const [account, kind] of [
    [active, 'lock'],
    [locked, 'unlock'],
  ] as const) {
    const opener = kind === 'lock' ? lockButton(page, account.username) : unlockButton(page, account.username)
    await opener.click()
    await expect(reasonSelect(page)).toBeFocused()
    // Danh sách lý do của đúng thao tác, cuối là "Khác"; chọn "Khác" thì hiện ô chữ và focus vào đó.
    const presets = common.reasonField.presets[kind === 'lock' ? 'accountLock' : 'accountUnlock']
    await expect(reasonSelect(page).getByRole('option')).toHaveText([common.reasonField.choose, ...presets, common.reasonField.other])
    await expect(reasonInput(page)).toHaveCount(0)
    await reasonSelect(page).selectOption({ label: common.reasonField.other })
    await expect(reasonInput(page)).toBeFocused()
    await expect(reasonInput(page)).toHaveAttribute('placeholder', /^Ví dụ: /)
    await expect(reasonInput(page)).toHaveAttribute('maxlength', '500')
    await expect(reasonInput(page)).toHaveAccessibleDescription(fill(common.reasonField.hint, { max: 500 }))
    const submit = panelButton(page, actions[kind].submit)
    await expect(submit).toHaveAttribute('aria-disabled', 'true')
    await expect(submit).toHaveAccessibleDescription(common.reasonField.missing)
    await expect(panel(page).getByText(common.reasonField.missing, { exact: true })).toBeVisible()
    // "Cần lý do để lưu" đứng ngay cạnh nút (cùng hàng).
    const submitBox = await submit.boundingBox()
    const noteBox = await panel(page).getByText(common.reasonField.missing, { exact: true }).boundingBox()
    expect(Math.abs((noteBox?.y ?? 0) + (noteBox?.height ?? 0) / 2 - ((submitBox?.y ?? 0) + (submitBox?.height ?? 0) / 2))).toBeLessThan(8)
    expect((noteBox?.x ?? 0) - ((submitBox?.x ?? 0) + (submitBox?.width ?? 0))).toBeLessThanOrEqual(16)

    // Chỉ khoảng trắng: vẫn chưa có lý do; bấm nút hay Enter đều không gửi.
    await fillReason(page, '    ')
    await expect(submit).toHaveAttribute('aria-disabled', 'true')
    // aria-disabled: Playwright coi là vô hiệu, nên bấm ép (force) để thử đúng việc nút chặn bấm.
    await submit.click({ force: true })
    await reasonInput(page).press('Enter')
    await expect(panels(page)).toHaveCount(1)
    expect(posts).toEqual([])
    await panelButton(page, actions.keep).click()
  }

  // Chọn lý do có sẵn thì lưu được ngay; đổi lại "Khác" thì lại thiếu lý do.
  await lockButton(page, active.username).click()
  await reasonSelect(page).selectOption({ label: 'Nghỉ việc' })
  await expect(panelButton(page, actions.lock.submit)).not.toHaveAttribute('aria-disabled', 'true')
  await reasonSelect(page).selectOption({ label: common.reasonField.other })
  await expect(panelButton(page, actions.lock.submit)).toHaveAttribute('aria-disabled', 'true')
  await panelButton(page, actions.keep).click()

  // Không gõ quá 500 ký tự.
  await lockButton(page, active.username).click()
  await fillReason(page, 'a'.repeat(501))
  await expect(reasonInput(page)).toHaveValue('a'.repeat(500))

  // Máy chủ vẫn báo thiếu lý do: câu của máy chủ dưới ô, ô aria-invalid, khối vẫn mở.
  await fillReason(page, 'Có lý do')
  const submit = panelButton(page, actions.lock.submit)
  await expect(submit).not.toHaveAttribute('aria-disabled', 'true')
  await expect(panel(page).getByText(common.reasonField.missing, { exact: true })).toHaveCount(0)
  await submit.click()
  await expect(reasonInput(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(reasonInput(page)).toHaveAccessibleDescription(
    `${REASON_REQUIRED_MESSAGE} ${fill(common.reasonField.hint, { max: 500 })}`,
  )
  await expect(reasonInput(page)).toHaveValue('Có lý do')
  expect(posts).toEqual([{ reason: 'Có lý do' }])
  // Sửa lý do thì lỗi của ô mất.
  await fillReason(page, 'Có lý do rõ hơn')
  await expect(reasonInput(page)).not.toHaveAttribute('aria-invalid', 'true')
  // Gõ trùng một lý do có sẵn (khác hoa/thường, thừa dấu chấm): ghi đúng câu có sẵn.
  await fillReason(page, ' nghỉ  việc. ')
  await submit.click()
  await expect.poll(() => posts.at(-1)).toEqual({ reason: 'Nghỉ việc' })
  await context.close()
})

test('mở khóa: chip về trạng thái trước khi khóa ("Chờ đổi mật khẩu"), nút "Khóa tài khoản" nhận focus, toast; người đó đăng nhập lại được', async ({
  browser,
}) => {
  expect(lockedOnce, 'cần tài khoản do test "khóa" tạo').toBeDefined()
  const account = lockedOnce!
  const { context, page } = await openAdmin(browser)
  await page.goto('/quan-tri/tai-khoan')
  await expect(statusCell(page, account.username)).toHaveText(accounts.status.LOCKED)

  await unlockButton(page, account.username).click()
  await expect(panel(page)).toContainText(fill(actions.unlock.question, { username: account.username }))
  await expect(reasonSelect(page)).toBeFocused()
  const reason = `Đi làm lại từ ngày 01/12/2026 (${account.username})`
  await fillReason(page, reason)
  const post = page.waitForRequest((request) => isActionRequest(request, account.id, 'unlock'))
  await reasonInput(page).press('Enter')
  const request = await post
  expect(idempotencyKeyOf(request)).toMatch(UUID)
  expect(request.postDataJSON()).toEqual({ reason })

  await expect(panels(page)).toHaveCount(0)
  // Trước khi khóa tài khoản chưa đổi mật khẩu lần đầu: về "Chờ đổi mật khẩu".
  await expect(statusCell(page, account.username)).toHaveText(accounts.status.PENDING_PASSWORD_CHANGE)
  await expect(lockButton(page, account.username)).toBeFocused()
  await expect(toast(page, fill(accounts.toast.unlocked, { username: account.username }))).toBeVisible()
  lockedOnce = { ...account, unlockReason: reason }

  // Đăng nhập lại được (mật khẩu tạm lúc tạo vẫn dùng được: sang bước đặt mật khẩu mới).
  const user = await browser.newContext({ viewport: DESKTOP })
  const userPage = await user.newPage()
  await login(userPage, account.username, account.password)
  await expect(userPage).toHaveURL(/\/dang-nhap\/mat-khau-moi$/)
  await user.close()
  await context.close()
})

test('AC, người bị khóa: tài khoản Cổng đang đăng nhập ở trình duyệt khác bị khóa trên D11; thao tác tiếp theo về C2; đăng nhập đúng mật khẩu thấy câu "đã bị khóa"; mở khóa xong đăng nhập được', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const created = await createStaff(page, 'GATE', 'Bùi Minh Hoàng')

  // Người dùng Cổng đăng nhập ở trình duyệt khác và đang ở màn đầu (cỡ máy tính: G6, story 3.5 phần B).
  const user = await browser.newContext({ viewport: DESKTOP })
  const userPage = await user.newPage()
  const password = await activate(userPage, created.username, created.password, /\/import-co-hai-quan$/)

  // Điều độ/Quản trị khóa trên D11.
  await page.reload()
  await expect(statusCell(page, created.username)).toHaveText(accounts.status.ACTIVE)
  await lockButton(page, created.username).click()
  await fillReason(page, 'Mất thẻ nhân viên, chờ cấp lại')
  await panelButton(page, actions.lock.submit).click()
  await expect(statusCell(page, created.username)).toHaveText(accounts.status.LOCKED)

  // Thao tác tiếp theo của người bị khóa: về trang đăng nhập.
  await userPage.reload()
  await expect(userPage).toHaveURL(/\/dang-nhap/)
  // Đăng nhập lại đúng mật khẩu: câu riêng của tài khoản bị khóa, vẫn ở C2.
  await login(userPage, created.username, password)
  await expect(userPage.getByText(ACCOUNT_LOCKED_MESSAGE, { exact: true })).toBeVisible()
  await expect(userPage).toHaveURL(/\/dang-nhap/)

  // Điều độ/Quản trị mở khóa: người đó đăng nhập được, về màn Cổng.
  await unlockButton(page, created.username).click()
  await fillReason(page, 'Đã cấp lại thẻ nhân viên')
  await panelButton(page, actions.unlock.submit).click()
  await expect(statusCell(page, created.username)).toHaveText(accounts.status.ACTIVE)
  await login(userPage, created.username, password)
  await expect(userPage).toHaveURL(/\/import-co-hai-quan$/)
  await user.close()
  await context.close()
})

test('đặt lại: khối không có ô lý do, focus vào "Giữ nguyên"; gửi Idempotency-Key; dải mật khẩu tạm trên cùng bảng ("lần đăng nhập tới"); chip "Chờ đổi mật khẩu"; toast; đăng nhập bằng mật khẩu tạm thì sang bước đặt mật khẩu mới', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser, DESKTOP)
  const created = await createStaff(page, 'RTG_OPERATOR', 'Phạm Thanh Ngân')
  const user = await browser.newContext({ viewport: DESKTOP })
  const userPage = await user.newPage()
  const oldPassword = await activate(userPage, created.username, created.password, /\/cabin$/)
  await user.close()

  await page.reload()
  await expect(statusCell(page, created.username)).toHaveText(accounts.status.ACTIVE)
  await resetButton(page, created.username).click()
  await expect(panel(page)).toContainText(fill(actions.reset.question, { username: created.username }))
  await expect(reasonSelect(page)).toHaveCount(0)
  await expect(panelButton(page, actions.keep)).toBeFocused()
  await expect(resetButton(page, created.username)).toHaveAttribute('aria-expanded', 'true')

  const post = page.waitForRequest((request) => isActionRequest(request, created.id, 'reset-password'))
  await panelButton(page, actions.reset.submit).click()
  const request = await post
  expect(idempotencyKeyOf(request)).toMatch(UUID)
  expect(request.postData()).toBeNull()

  // Dải mật khẩu tạm: banner-info trên cùng (trên "Tạo tài khoản"), tiêu đề nêu tài khoản,
  // mật khẩu mono, "Sao chép", "Đóng", câu "lần đăng nhập tới".
  const banner = banners(page)
  await expect(banner).toHaveCount(1)
  await expect(banner).toHaveAttribute('data-variant', 'info')
  await expect(banner).toContainText(fill(accounts.temporaryPassword.title, { username: created.username }))
  await expect(banner).toContainText(accounts.temporaryPassword.resetNotice)
  await expect(banner.getByRole('button')).toHaveText([accounts.temporaryPassword.copy, accounts.temporaryPassword.close])
  await expect(passwordText(page)).toHaveCSS('font-family', /JetBrains Mono/)
  const bannerBox = await banner.boundingBox()
  const createBox = await page.getByRole('link', { name: accounts.create, exact: true }).boundingBox()
  expect(bannerBox?.y ?? 0).toBeLessThan(createBox?.y ?? 0)
  const temporaryPassword = (await passwordText(page).textContent()) ?? ''
  expect(temporaryPassword.length).toBeGreaterThanOrEqual(10)
  expect(temporaryPassword).not.toBe(created.password)

  await expect(panels(page)).toHaveCount(0)
  await expect(statusCell(page, created.username)).toHaveText(accounts.status.PENDING_PASSWORD_CHANGE)
  await expect(resetButton(page, created.username)).toBeFocused()
  await expect(toast(page, fill(accounts.toast.passwordReset, { username: created.username }))).toBeVisible()
  // Mật khẩu chỉ trong bộ nhớ của màn: không vào storage.
  expect(await page.evaluate<string>('JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage })')).not.toContain(
    temporaryPassword,
  )

  // Mật khẩu cũ hết hiệu lực; mật khẩu tạm đăng nhập được và phải đặt mật khẩu mới.
  const again = await browser.newContext({ viewport: DESKTOP })
  const againPage = await again.newPage()
  await login(againPage, created.username, oldPassword)
  await expect(againPage).toHaveURL(/\/dang-nhap/)
  await expect(againPage.getByRole('alert').first()).toBeVisible()
  await login(againPage, created.username, temporaryPassword)
  await expect(againPage).toHaveURL(/\/dang-nhap\/mat-khau-moi$/)
  await again.close()

  // "Đóng": dải mất, focus sang "Tạo tài khoản".
  await banner.getByRole('button', { name: accounts.temporaryPassword.close, exact: true }).click()
  await expect(banners(page)).toHaveCount(0)
  await expect(page.getByRole('link', { name: accounts.create, exact: true })).toBeFocused()
  resetOnce = { ...created, password: temporaryPassword }
  await context.close()
})

test('gửi lại: phản hồi replayed (không có mật khẩu) thì dải báo không xem lại được, không có "Sao chép"', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const account = accountJson({ id: 990901, username: 'gui-lai', name: 'Gửi Lại' })
  let current = account
  await mockList(page, () => [current])
  await mockActions(page, (route) => {
    current = { ...account, status: 'PENDING_PASSWORD_CHANGE', version: 2 }
    return route.fulfill({ json: { ...current, temporary_password: null, replayed: true } })
  })
  await page.goto('/quan-tri/tai-khoan')
  await resetButton(page, account.username).click()
  await panelButton(page, actions.reset.submit).click()

  const banner = banners(page)
  await expect(banner).toHaveCount(1)
  await expect(banner).toContainText(fill(accounts.temporaryPassword.title, { username: account.username }))
  await expect(banner).toContainText(accounts.temporaryPassword.replayed)
  await expect(banner.getByRole('button')).toHaveText([accounts.temporaryPassword.close])
  await expect(passwordText(page)).toHaveCount(0)
  await expect(statusCell(page, account.username)).toHaveText(accounts.status.PENDING_PASSWORD_CHANGE)
  await expect(toast(page, fill(accounts.toast.passwordReset, { username: account.username }))).toBeVisible()
  await context.close()
})

test('quản trị cuối: nút khóa aria-disabled kèm lý do, không mở khối; máy chủ trả 409 LAST_ACTIVE_ADMIN thì thông điệp trong khối, khối vẫn mở, giữ lý do', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const lastAdmin = accountJson({ id: 991001, username: 'quan-tri-cuoi', name: 'Quản trị cuối', role: 'DISPATCHER_ADMIN', is_last_active_admin: true })
  const otherAdmin = accountJson({ id: 991002, username: 'quan-tri-khac', name: 'Quản trị khác', role: 'DISPATCHER_ADMIN' })
  await mockList(page, () => [lastAdmin, otherAdmin])
  const posts: number[] = []
  await mockActions(page, (route, id) => {
    posts.push(id)
    return route.fulfill({ status: 409, json: errorJson('LAST_ACTIVE_ADMIN', LAST_ADMIN_LOCK_MESSAGE) })
  })
  await page.goto('/quan-tri/tai-khoan')

  const blocked = lockButton(page, lastAdmin.username)
  await expect(blocked).toHaveAttribute('aria-disabled', 'true')
  await expect(blocked).toHaveAccessibleDescription(accounts.lastAdminLock)
  await expect(rowOf(page, lastAdmin.username).getByText(accounts.lastAdminLock, { exact: true })).toBeVisible()
  // Vẫn nhận focus (đọc được lý do) nhưng bấm hay Enter không mở khối.
  await blocked.click({ force: true })
  await blocked.focus()
  await page.keyboard.press('Enter')
  await expect(panels(page)).toHaveCount(0)
  // Đặt lại mật khẩu của quản trị khác vẫn làm được.
  await expect(resetButton(page, lastAdmin.username)).not.toHaveAttribute('aria-disabled', 'true')

  // Máy chủ từ chối (vd. quản trị kia vừa bị khóa ở nơi khác): câu nguyên văn trong khối.
  await lockButton(page, otherAdmin.username).click()
  await fillReason(page, 'Chuyển công tác')
  await panelButton(page, actions.lock.submit).click()
  const alert = panel(page).getByRole('alert')
  await expect(alert).toHaveText(LAST_ADMIN_LOCK_MESSAGE)
  await expect(alert.getByRole('button', { name: actions.retry })).toHaveCount(0)
  await expect(panels(page)).toHaveCount(1)
  await expect(reasonInput(page)).toHaveValue('Chuyển công tác')
  await expect(statusCell(page, otherAdmin.username)).toHaveText(accounts.status.ACTIVE)
  expect(posts).toEqual([otherAdmin.id])
  await context.close()
})

test('hàng của mình: "Đặt lại mật khẩu" aria-disabled kèm lý do, không mở khối; tự khóa vẫn mở được khối xác nhận', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const self = accountJson({ id: 991101, username: ADMIN, name: 'Điều độ e2e', role: 'DISPATCHER_ADMIN' })
  const other = accountJson({ id: 991102, username: 'nguoi-khac', name: 'Người Khác' })
  await mockList(page, () => [self, other])
  await page.goto('/quan-tri/tai-khoan')

  const own = resetButton(page, ADMIN)
  await expect(own).toHaveAttribute('aria-disabled', 'true')
  await expect(own).toHaveAccessibleDescription(accounts.ownReset)
  await expect(rowOf(page, ADMIN).getByText(accounts.ownReset, { exact: true })).toBeVisible()
  await own.click({ force: true })
  await expect(panels(page)).toHaveCount(0)
  // Hàng người khác: không có dòng lý do, nút dùng được.
  await expect(resetButton(page, other.username)).not.toHaveAttribute('aria-disabled', 'true')
  await expect(rowOf(page, other.username).getByText(accounts.ownReset, { exact: true })).toHaveCount(0)

  // Tự khóa: có bước xác nhận như mọi tài khoản (không gửi ở test này).
  await expect(lockButton(page, ADMIN)).not.toHaveAttribute('aria-disabled', 'true')
  await lockButton(page, ADMIN).click()
  await expect(panel(page)).toContainText(fill(actions.lock.question, { username: ADMIN }))
  await panelButton(page, actions.keep).click()
  await expect(panels(page)).toHaveCount(0)
  await context.close()
})

test('lỗi mạng rồi "Thử lại": gửi lại cùng Idempotency-Key và cùng lý do; 5xx cũng vậy; lần bấm mới sau khi có phản hồi thì key khác', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const account = accountJson({ id: 991201, username: 'mat-mang', name: 'Mất Mạng' })
  let current = account
  await mockList(page, () => [current])
  const sent: { action: string; key: string; body: unknown }[] = []
  const plan: ('abort' | 500 | 409 | 200)[] = ['abort', 200, 500, 409, 200]
  await mockActions(page, (route, _id, action) => {
    const request = route.request()
    sent.push({ action, key: idempotencyKeyOf(request), body: request.postDataJSON() })
    const step = plan.shift()
    if (step === 'abort') return route.abort('internetdisconnected')
    if (step === 500) return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
    if (step === 409) return route.fulfill({ status: 409, json: errorJson('INVALID_TRANSITION', INVALID_TRANSITION_MESSAGE) })
    current = { ...current, status: action === 'lock' ? 'LOCKED' : 'ACTIVE', version: current.version + 1 }
    return route.fulfill({ json: current })
  })
  await page.goto('/quan-tri/tai-khoan')

  // Lần 1 mất phản hồi: thông điệp lỗi mạng kèm "Thử lại"; khối vẫn mở, lý do còn.
  await lockButton(page, account.username).click()
  await fillReason(page, 'Nghỉ phép dài hạn')
  await panelButton(page, actions.lock.submit).click()
  const alert = panel(page).getByRole('alert')
  await expect(alert).toContainText(common.errors.network)
  await expect(reasonInput(page)).toHaveValue('Nghỉ phép dài hạn')
  await expect(statusCell(page, account.username)).toHaveText(accounts.status.ACTIVE)
  await alert.getByRole('button', { name: actions.retry, exact: true }).click()

  // "Thử lại": cùng key, cùng lý do; thành công thì khối đóng, hàng "Đã khóa".
  await expect(panels(page)).toHaveCount(0)
  await expect(statusCell(page, account.username)).toHaveText(accounts.status.LOCKED)
  await expect(unlockButton(page, account.username)).toBeFocused()
  expect(sent).toHaveLength(2)
  expect(sent[0].key).toMatch(UUID)
  expect(sent[1].key).toBe(sent[0].key)
  expect(sent[1].body).toEqual(sent[0].body)
  expect(sent[0].body).toEqual({ reason: 'Nghỉ phép dài hạn' })

  // Lần bấm mới (mở khóa) sau khi đã có phản hồi: key mới. 5xx thì "Thử lại" vẫn cùng key.
  await unlockButton(page, account.username).click()
  await fillReason(page, 'Đi làm lại')
  await panelButton(page, actions.unlock.submit).click()
  await expect(alert).toContainText(common.errors.server)
  await alert.getByRole('button', { name: actions.retry, exact: true }).click()
  // Lần thử lại nhận 409 (máy chủ đã trả lời): thông điệp, không còn "Thử lại".
  await expect(alert).toHaveText(INVALID_TRANSITION_MESSAGE)
  await expect(alert.getByRole('button', { name: actions.retry })).toHaveCount(0)
  expect(sent).toHaveLength(4)
  expect(sent[2].key).toMatch(UUID)
  expect(sent[2].key).not.toBe(sent[0].key)
  expect(sent[3].key).toBe(sent[2].key)
  // Bấm lại nút chính sau phản hồi 409: lần bấm mới, key mới.
  await panelButton(page, actions.unlock.submit).click()
  await expect(panels(page)).toHaveCount(0)
  await expect(statusCell(page, account.username)).toHaveText(accounts.status.ACTIVE)
  expect(sent).toHaveLength(5)
  expect(sent[4].key).toMatch(UUID)
  expect(new Set(sent.map((item) => item.key)).size).toBe(3)
  await context.close()
})

test('lỗi nghiệp vụ: 409 hoặc 422 hiện nguyên thông điệp máy chủ trong khối, khối vẫn mở, giữ lý do; sửa lý do sau lỗi mạng thì bỏ "Thử lại"', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const account = accountJson({ id: 991301, username: 'loi-nghiep-vu', name: 'Lỗi Nghiệp Vụ' })
  await mockList(page, () => [account])
  const answers = [
    { status: 409, json: errorJson('INVALID_TRANSITION', INVALID_TRANSITION_MESSAGE) },
    { status: 422, json: errorJson('IDEMPOTENCY_MISMATCH', IDEMPOTENCY_MISMATCH_MESSAGE) },
  ]
  let aborted = false
  await mockActions(page, (route) => {
    const answer = answers.shift()
    if (answer) return route.fulfill(answer)
    aborted = true
    return route.abort('internetdisconnected')
  })
  await page.goto('/quan-tri/tai-khoan')
  await lockButton(page, account.username).click()
  await fillReason(page, 'Sai vai trò')

  const alert = panel(page).getByRole('alert')
  await panelButton(page, actions.lock.submit).click()
  await expect(alert).toHaveText(INVALID_TRANSITION_MESSAGE)
  await expect(panels(page)).toHaveCount(1)
  await expect(reasonInput(page)).toHaveValue('Sai vai trò')
  // Lỗi chung của khối, không phải lỗi của ô lý do.
  await expect(reasonInput(page)).not.toHaveAttribute('aria-invalid', 'true')
  await expect(panelButton(page, actions.lock.submit)).toBeFocused()

  await panelButton(page, actions.lock.submit).click()
  await expect(alert).toHaveText(IDEMPOTENCY_MISMATCH_MESSAGE)
  await expect(alert.getByRole('button', { name: actions.retry })).toHaveCount(0)
  await expect(reasonInput(page)).toHaveValue('Sai vai trò')

  // Lỗi mạng rồi sửa lý do: "Thử lại" (sẽ gửi lý do cũ) không còn; lần gửi sau là lần bấm mới.
  await panelButton(page, actions.lock.submit).click()
  await expect(alert.getByRole('button', { name: actions.retry, exact: true })).toBeVisible()
  expect(aborted).toBe(true)
  await fillReason(page, 'Sai vai trò, đã xác minh')
  await expect(panel(page).getByRole('alert')).toHaveCount(0)
  await context.close()
})

test('một khối: đang mở khối hàng A, bấm nút hàng B thì khối A đóng, khối B mở; bấm lại nút đang mở thì đóng', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const first = accountJson({ id: 991401, username: 'hang-a', name: 'Hàng A' })
  const second = accountJson({ id: 991402, username: 'hang-b', name: 'Hàng B' })
  await mockList(page, () => [first, second])
  await page.goto('/quan-tri/tai-khoan')

  await lockButton(page, first.username).click()
  await expect(panels(page)).toHaveCount(1)
  await expect(panel(page)).toContainText(fill(actions.lock.question, { username: first.username }))
  await fillReason(page, 'Đang nhập dở')

  await resetButton(page, second.username).click()
  await expect(panels(page)).toHaveCount(1)
  await expect(panel(page)).toContainText(fill(actions.reset.question, { username: second.username }))
  await expect(table(page).locator('tbody tr[data-slot=expanded-row]')).toHaveCount(1)
  await expect(lockButton(page, first.username)).toHaveAttribute('aria-expanded', 'false')
  await expect(resetButton(page, second.username)).toHaveAttribute('aria-expanded', 'true')
  // Khối B ngay dưới hàng B.
  expect(
    await rowOf(page, second.username).evaluate(
      (row: unknown) => (row as { nextElementSibling: { dataset: { slot?: string } } | null }).nextElementSibling?.dataset.slot,
    ),
  ).toBe('expanded-row')

  // Cùng hàng, đổi thao tác: khối dựng lại, lý do trống.
  await lockButton(page, second.username).click()
  await expect(panel(page)).toContainText(fill(actions.lock.question, { username: second.username }))
  await expect(reasonSelect(page)).toHaveValue('')

  // Bấm lại nút đang mở: khối đóng, focus vẫn ở nút.
  await lockButton(page, second.username).click()
  await expect(panels(page)).toHaveCount(0)
  await expect(lockButton(page, second.username)).toBeFocused()
  await context.close()
})

test('bàn phím: Enter mở khối; Esc hoặc "Giữ nguyên" đóng khối, focus về nút đã mở nó; Tab theo thứ tự đọc trong khối', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const account = accountJson({ id: 991501, username: 'ban-phim', name: 'Bàn Phím' })
  await mockList(page, () => [account])
  const actionRequests: string[] = []
  page.on('request', (request) => {
    if (/\/api\/accounts\/\d+\/(lock|unlock|reset-password)$/.test(new URL(request.url()).pathname)) {
      actionRequests.push(request.url())
    }
  })
  await page.goto('/quan-tri/tai-khoan')

  // Khóa: Enter mở, focus vào ô lý do; Tab: nút chính, "Giữ nguyên"; Esc đóng.
  await lockButton(page, account.username).focus()
  await page.keyboard.press('Enter')
  await expect(reasonSelect(page)).toBeFocused()
  await fillReason(page, 'Có lý do')
  await page.keyboard.press('Tab')
  await expect(panelButton(page, actions.lock.submit)).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(panelButton(page, actions.keep)).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(panels(page)).toHaveCount(0)
  await expect(lockButton(page, account.username)).toBeFocused()

  // Đặt lại: Enter mở, focus vào "Giữ nguyên" (nút thường, không gửi form); Enter trên "Giữ
  // nguyên" đóng khối và không gửi request đặt lại.
  await resetButton(page, account.username).focus()
  await page.keyboard.press('Enter')
  await expect(panelButton(page, actions.keep)).toBeFocused()
  await expect(panelButton(page, actions.keep)).toHaveAttribute('type', 'button')
  await page.keyboard.press('Enter')
  await expect(panels(page)).toHaveCount(0)
  await expect(resetButton(page, account.username)).toBeFocused()
  await page.waitForLoadState('networkidle')
  expect(actionRequests).toEqual([])

  // "Giữ nguyên" bằng chuột cũng trả focus về nút đã mở.
  await lockButton(page, account.username).click()
  await panelButton(page, actions.keep).click()
  await expect(panels(page)).toHaveCount(0)
  await expect(lockButton(page, account.username)).toBeFocused()
  await context.close()
})

test('S3: nhật ký có "Khóa tài khoản" kèm lý do, "Mở khóa tài khoản", "Đặt lại mật khẩu"; "Đang hoạt động: Có → Không"', async ({
  browser,
}) => {
  expect(lockedOnce, 'cần tài khoản do test "khóa" và "mở khóa" dùng').toBeDefined()
  expect(resetOnce, 'cần tài khoản do test "đặt lại" dùng').toBeDefined()
  const { context, page } = await openAdmin(browser)
  const rowOfAction = (action: string) =>
    auditRows(page).filter({ has: page.locator('td:nth-child(3)', { hasText: new RegExp(`^${action}$`) }) })
  const changesOf = (action: string) => rowOfAction(action).locator('td').nth(4).getByRole('listitem')
  const reasonOf = (action: string) => rowOfAction(action).locator('td').nth(5)
  const isActive = common.audit.fields.is_active

  const locked = lockedOnce!
  await page.goto(`/nhat-ky?loai-doi-tuong=User&doi-tuong=${locked.id}&ma-doi-tuong=${locked.username}`)
  await expect(rowOfAction(common.audit.actions.USER_LOCK)).toHaveCount(1)
  await expect(changesOf(common.audit.actions.USER_LOCK)).toHaveText([`${isActive}: ${common.audit.yes} → ${common.audit.no}`])
  await expect(reasonOf(common.audit.actions.USER_LOCK)).toHaveText(locked.lockReason)
  await expect(rowOfAction(common.audit.actions.USER_LOCK).locator('td').nth(0)).toHaveText(ADMIN)
  await expect(changesOf(common.audit.actions.USER_UNLOCK)).toHaveText([`${isActive}: ${common.audit.no} → ${common.audit.yes}`])
  await expect(reasonOf(common.audit.actions.USER_UNLOCK)).toHaveText(locked.unlockReason)

  const reset = resetOnce!
  await page.goto(`/nhat-ky?loai-doi-tuong=User&doi-tuong=${reset.id}&ma-doi-tuong=${reset.username}`)
  await expect(rowOfAction(common.audit.actions.USER_PASSWORD_RESET)).toHaveCount(1)
  await expect(changesOf(common.audit.actions.USER_PASSWORD_RESET)).toHaveText([
    `${common.audit.fields.must_change_password}: ${common.audit.empty} → ${common.audit.yes}`,
  ])
  await expect(reasonOf(common.audit.actions.USER_PASSWORD_RESET)).toHaveText(common.audit.empty)
  // Không có mật khẩu trong nhật ký.
  await expect(page.getByText(reset.password)).toHaveCount(0)
  await context.close()
})

test('hẹp và theme: khối xác nhận, ô lý do, dải mật khẩu tạm đọc được ở 1440 và 390px, Sáng và Tối; trang không cuộn ngang; ở 390px khối nằm trọn trong khung dù bảng cuộn ngang', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const longCompany = 'Công ty Cổ phần Vận tải và Dịch vụ Logistics Quốc tế Đông Nam Á Thái Bình Dương'.slice(0, 80)
  const long = { ...accountJson({ id: 991601, username: 'a-ten-dang-nhap-dai-ba-muoi-k', name: longCompany, role: 'CUSTOMER' }) }
  const lastAdmin = accountJson({ id: 991602, username: 'quan-tri-cuoi-hep', role: 'DISPATCHER_ADMIN', is_last_active_admin: true })
  const self = accountJson({ id: 991603, username: ADMIN, role: 'DISPATCHER_ADMIN' })
  const locked = accountJson({ id: 991604, username: 'da-khoa-hep', role: 'MANAGER', status: 'LOCKED' })
  let current = [long, lastAdmin, self, locked]
  await mockList(page, () => current)
  await mockActions(page, (route, id) => {
    const account = current.find((item) => item.id === id)!
    // Đặt lại không mở khóa: tài khoản đang khóa vẫn "Đã khóa".
    const status: Status = account.status === 'LOCKED' ? 'LOCKED' : 'PENDING_PASSWORD_CHANGE'
    const updated = { ...account, status, version: account.version + 1 }
    current = current.map((item) => (item.id === id ? updated : item))
    return route.fulfill({ json: { ...updated, temporary_password: 'Tam-Thoi-1234567', replayed: false } })
  })
  await page.goto('/quan-tri/tai-khoan')
  await expect(dataRows(page)).toHaveCount(4)

  // Dải mật khẩu tạm (đặt lại) và khối khóa đang mở cùng lúc.
  await resetButton(page, locked.username).click()
  await panelButton(page, actions.reset.submit).click()
  await expect(banners(page)).toHaveCount(1)
  await unlockButton(page, locked.username).click()
  await fillReason(page, 'Đi làm lại')

  for (const width of [1440, 1024, 390]) {
    await page.setViewportSize({ width, height: 900 })
    await expect(panel(page)).toBeVisible()
    expect(await horizontalOverflow(page), `trang cuộn ngang ở ${width}px`).toBe(0)
    if (width === 390) {
      // Bảng cuộn ngang trong vùng riêng; khối dính mép trái, nằm trọn trong khung.
      await table(page).evaluate((region: unknown) => {
        ;(region as { scrollLeft: number }).scrollLeft = 10_000
      })
    }
    const box = await panel(page).boundingBox()
    const regionBox = await table(page).boundingBox()
    expect(box?.x ?? -1, `khối lệch trái ở ${width}px`).toBeGreaterThanOrEqual(regionBox?.x ?? 0)
    expect((box?.x ?? 0) + (box?.width ?? 0), `khối tràn phải ở ${width}px`).toBeLessThanOrEqual(
      (regionBox?.x ?? 0) + (regionBox?.width ?? 0) + 1,
    )
    // Ô lý do nằm trọn theo chiều ngang trong khung nhìn (cuộn dọc trang là bình thường).
    const inputBox = await reasonInput(page).boundingBox()
    expect(inputBox?.x ?? -1).toBeGreaterThanOrEqual(0)
    expect((inputBox?.x ?? 0) + (inputBox?.width ?? 0), `ô lý do tràn phải ở ${width}px`).toBeLessThanOrEqual(width)
  }

  for (const theme of [common.shell.theme.light, common.shell.theme.dark]) {
    await page.getByRole('button', { name: theme, exact: true }).click()
    for (const selector of [
      '[data-slot=account-action-panel] p',
      '[data-slot=account-action-panel] label',
      '[data-slot=account-action-panel] input',
      '[data-slot=banner] p',
      '[data-slot=temporary-password]',
    ]) {
      expect(await contrastOf(page, selector), `${selector}, theme ${theme}`).toBeGreaterThanOrEqual(4.5)
    }
  }
  await page.getByRole('button', { name: common.shell.theme.light, exact: true }).click()

  // 1440px: nút của hàng không cắt chữ, hai dòng lý do (quản trị cuối, hàng của mình) hiện đủ.
  await page.setViewportSize(DESKTOP)
  await expect(rowOf(page, lastAdmin.username).getByText(accounts.lastAdminLock, { exact: true })).toBeVisible()
  await expect(rowOf(page, ADMIN).getByText(accounts.ownReset, { exact: true })).toBeVisible()
  const overflowingButtons = await table(page)
    .locator('tbody td:last-child [data-slot=button]')
    .evaluateAll((buttons: unknown[]) =>
      buttons.filter((button) => {
        const element = button as { scrollWidth: number; clientWidth: number }
        return element.scrollWidth > element.clientWidth
      }).length,
    )
  expect(overflowingButtons).toBe(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Đang gửi, phản hồi về muộn, quá giờ, trang không an toàn
// ---------------------------------------------------------------------------------------

test('phản hồi về muộn: đang gửi thì mọi nút thao tác của mọi hàng (kể cả "Sửa" và nút mở khối) aria-disabled, không mở được khối khác; phản hồi về thì hàng A "Đã khóa", toast, focus về nút của A', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const first = accountJson({ id: 991701, username: 'cham-a', name: 'Chậm A' })
  const second = accountJson({ id: 991702, username: 'cham-b', name: 'Chậm B' })
  let current = [first, second]
  await mockList(page, () => current)
  const gate = deferred()
  const sent: string[] = []
  await mockActions(page, async (route, id, action) => {
    sent.push(`${action} ${id}`)
    await gate.promise
    current = current.map((item) => (item.id === id ? { ...item, status: 'LOCKED' as const, version: 2 } : item))
    return route.fulfill({ json: current.find((item) => item.id === id) })
  })
  await page.goto('/quan-tri/tai-khoan')

  await lockButton(page, first.username).click()
  await fillReason(page, 'Nghỉ việc')
  await panelButton(page, actions.lock.submit).click()
  await expect(panelButton(page, actions.lock.submitting)).toHaveAttribute('aria-busy', 'true')

  // Mọi nút thao tác của mọi hàng chờ, kể cả "Sửa" và nút đã mở khối.
  const editLink = (username: string) => page.getByRole('link', { name: fill(accounts.editLabel, { username }), exact: true })
  for (const control of [
    editLink(first.username),
    lockButton(page, first.username),
    resetButton(page, first.username),
    editLink(second.username),
    lockButton(page, second.username),
    resetButton(page, second.username),
  ]) {
    await expect(control).toHaveAttribute('aria-disabled', 'true')
  }
  // Bấm ép vẫn không mở khối khác, không đóng khối đang gửi, không rời bảng.
  await resetButton(page, second.username).click({ force: true })
  await lockButton(page, first.username).click({ force: true })
  await editLink(second.username).click({ force: true })
  await expect(page).toHaveURL(LIST_URL)
  await expect(panels(page)).toHaveCount(1)
  await expect(panel(page)).toContainText(fill(actions.lock.question, { username: first.username }))
  expect(sent).toEqual([`lock ${first.id}`])

  gate.resolve()
  await expect(panels(page)).toHaveCount(0)
  await expect(statusCell(page, first.username)).toHaveText(accounts.status.LOCKED)
  await expect(toast(page, fill(accounts.toast.locked, { username: first.username }))).toBeVisible()
  await expect(unlockButton(page, first.username)).toBeFocused()
  // Xong thì các nút dùng lại được.
  await expect(lockButton(page, second.username)).not.toHaveAttribute('aria-disabled', 'true')
  await expect(editLink(second.username)).not.toHaveAttribute('aria-disabled', 'true')
  await context.close()
})

test('đặt lại rồi rời bảng khi máy chủ chưa trả lời: quay lại bảng trong hạn vẫn thấy dải mật khẩu tạm', async ({ browser }) => {
  const { context, page } = await openAdmin(browser)
  const account = accountJson({ id: 991801, username: 'roi-bang', name: 'Rời Bảng' })
  await mockList(page, () => [account])
  const gate = deferred()
  await mockActions(page, async (route) => {
    await gate.promise
    return route.fulfill({
      json: { ...account, status: 'PENDING_PASSWORD_CHANGE', version: 2, temporary_password: 'Roi-Bang-Tam-1234', replayed: false },
    })
  })
  await page.goto('/quan-tri/tai-khoan')
  await resetButton(page, account.username).click()
  await panelButton(page, actions.reset.submit).click()
  await expect(panelButton(page, actions.reset.submitting)).toBeVisible()

  // Rời bảng (menu chính) trong lúc chờ; máy chủ trả lời khi bảng đã gỡ.
  const mainNav = page.getByRole('navigation', { name: common.shell.mainNav })
  await mainNav.getByRole('link', { name: common.shell.screens['nhat-ky'] }).click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.shell.screens['nhat-ky'])
  gate.resolve()
  await expect(toast(page, fill(accounts.toast.passwordReset, { username: account.username }))).toBeVisible()

  // Quay lại bảng ("Quản trị" mở mục đầu D4 · Tàu/chuyến, rồi subnav "Tài khoản"): dải mật
  // khẩu tạm của lần đặt lại vẫn hiện (một lần).
  await mainNav.getByRole('link', { name: common.shell.groups['quan-tri'], exact: true }).click()
  await expect(page).toHaveURL(/\/quan-tri\/tau-chuyen$/)
  await page
    .getByRole('navigation', { name: common.admin.subnav })
    .getByRole('link', { name: common.shell.screens['tai-khoan'], exact: true })
    .click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(banners(page)).toHaveCount(1)
  await expect(banners(page)).toContainText(fill(accounts.temporaryPassword.title, { username: account.username }))
  await expect(banners(page)).toContainText(accounts.temporaryPassword.resetNotice)
  await expect(passwordText(page)).toHaveText('Roi-Bang-Tam-1234')
  // Tải lại thì mất.
  await page.reload()
  await expect(dataRows(page)).toHaveCount(1)
  await expect(banners(page)).toHaveCount(0)
  await context.close()
})

test('quá giờ chờ: máy chủ treo 30 giây thì thành lỗi mạng kèm "Thử lại" (khối và bảng không kẹt); thử lại gửi cùng key', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  await page.clock.install()
  const account = accountJson({ id: 991901, username: 'treo-may', name: 'Treo Máy' })
  let current = account
  await mockList(page, () => [current])
  const hang = deferred()
  const keys: string[] = []
  await mockActions(page, async (route) => {
    keys.push(idempotencyKeyOf(route.request()))
    if (keys.length === 1) {
      await hang.promise
      // Trình duyệt đã hủy request (quá giờ): không còn gì để trả.
      await route.abort().catch(() => {})
      return
    }
    current = { ...account, status: 'LOCKED', version: 2 }
    return route.fulfill({ json: current })
  })
  await page.goto('/quan-tri/tai-khoan')
  await lockButton(page, account.username).click()
  await fillReason(page, 'Máy chủ treo')
  await panelButton(page, actions.lock.submit).click()
  await expect(panelButton(page, actions.lock.submitting)).toHaveAttribute('aria-busy', 'true')
  await expect(lockButton(page, account.username)).toHaveAttribute('aria-disabled', 'true')

  await page.clock.fastForward(30_000)
  const alert = panel(page).getByRole('alert')
  await expect(alert).toContainText(common.errors.network)
  await expect(panelButton(page, actions.lock.submit)).not.toHaveAttribute('aria-busy', 'true')
  await expect(lockButton(page, account.username)).not.toHaveAttribute('aria-disabled', 'true')
  hang.resolve()

  await alert.getByRole('button', { name: actions.retry, exact: true }).click()
  await expect(statusCell(page, account.username)).toHaveText(accounts.status.LOCKED)
  expect(keys).toHaveLength(2)
  expect(keys[0]).toMatch(UUID)
  expect(keys[1]).toBe(keys[0])
  await context.close()
})

test('trang không an toàn (không có crypto.randomUUID): khóa vẫn gửi Idempotency-Key dạng UUID v4', async ({ browser }) => {
  const { context, page } = await openAdmin(browser)
  await page.addInitScript('delete Crypto.prototype.randomUUID')
  const account = accountJson({ id: 992001, username: 'khong-an-toan', name: 'Không An Toàn' })
  await mockList(page, () => [account])
  const keys: string[] = []
  await mockActions(page, (route) => {
    keys.push(idempotencyKeyOf(route.request()))
    return route.fulfill({ json: { ...account, status: 'LOCKED', version: 2 } })
  })
  await page.goto('/quan-tri/tai-khoan')
  expect(await page.evaluate<string>('typeof crypto.randomUUID')).toBe('undefined')

  for (let round = 0; round < 2; round += 1) {
    if (round === 1) await page.reload()
    await lockButton(page, account.username).click()
    await fillReason(page, 'Thử trên HTTP')
    await panelButton(page, actions.lock.submit).click()
    await expect(panels(page)).toHaveCount(0)
  }
  expect(keys).toHaveLength(2)
  expect(keys[0]).toMatch(UUID)
  expect(keys[1]).toMatch(UUID)
  expect(keys[1]).not.toBe(keys[0])
  await context.close()
})

test('sau lỗi mạng hoặc 5xx, bấm nút chính (hay Enter) là thử lại cùng key khi lý do chưa đổi; sửa lý do thì lần gửi sau key mới', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const account = accountJson({ id: 992101, username: 'bam-lai', name: 'Bấm Lại' })
  let current = account
  await mockList(page, () => [current])
  const sent: { key: string; body: unknown }[] = []
  const plan: ('abort' | 500 | 200)[] = ['abort', 500, 'abort', 200]
  await mockActions(page, (route) => {
    sent.push({ key: idempotencyKeyOf(route.request()), body: route.request().postDataJSON() })
    const step = plan.shift()
    if (step === 'abort') return route.abort('internetdisconnected')
    if (step === 500) return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
    current = { ...account, status: 'LOCKED', version: 2 }
    return route.fulfill({ json: current })
  })
  await page.goto('/quan-tri/tai-khoan')
  await lockButton(page, account.username).click()
  await fillReason(page, 'Nghỉ phép')
  await reasonInput(page).press('Enter')
  const alert = panel(page).getByRole('alert')
  await expect(alert).toContainText(common.errors.network)
  await expect(alert.getByRole('button', { name: actions.retry, exact: true })).toHaveAttribute('type', 'button')

  // Enter trong ô lý do (nút mặc định của khối là nút chính): thử lại cùng key.
  await reasonInput(page).press('Enter')
  await expect(alert).toContainText(common.errors.server)
  expect(sent).toHaveLength(2)
  expect(sent[1].key).toBe(sent[0].key)

  // Sửa lý do sau lỗi: "Thử lại" mất; lần gửi sau là lần bấm mới (key mới, lý do mới).
  await fillReason(page, 'Nghỉ phép dài hạn')
  await expect(panel(page).getByRole('alert')).toHaveCount(0)
  await panelButton(page, actions.lock.submit).click()
  await expect(alert).toContainText(common.errors.network)
  expect(sent).toHaveLength(3)
  expect(sent[2].key).not.toBe(sent[0].key)
  expect(sent[2].body).toEqual({ reason: 'Nghỉ phép dài hạn' })

  // Bấm nút chính (chuột) sau lỗi mạng: cùng key với lần vừa lỗi.
  await panelButton(page, actions.lock.submit).click()
  await expect(panels(page)).toHaveCount(0)
  await expect(statusCell(page, account.username)).toHaveText(accounts.status.LOCKED)
  expect(sent).toHaveLength(4)
  expect(sent[3].key).toBe(sent[2].key)
  expect(sent[3].body).toEqual(sent[2].body)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Tự khóa, 401, nạp lại danh sách, nhiều dải mật khẩu
// ---------------------------------------------------------------------------------------

/** Sau khi `armed()` đúng, GET /api/me trả 401 (phiên đã bị máy chủ hủy); chờ `gate` nếu có. */
async function mockSessionGone(page: Page, armed: () => boolean, gate?: Promise<void>) {
  await page.route('**/api/me', async (route) => {
    if (!armed()) return route.continue()
    if (gate) await gate
    return route.fulfill({ status: 401, json: errorJson('NOT_AUTHENTICATED', 'Bạn chưa đăng nhập.') })
  })
}

test('tự khóa chính mình (API giả): khóa xong về trang đăng nhập, kèm toast', async ({ browser }) => {
  const { context, page } = await openAdmin(browser)
  const self = accountJson({ id: 992201, username: ADMIN, name: 'Điều độ e2e', role: 'DISPATCHER_ADMIN' })
  const other = accountJson({ id: 992202, username: 'quan-tri-con-lai', role: 'DISPATCHER_ADMIN' })
  await mockList(page, () => [self, other])
  let locked = false
  await mockActions(page, (route) => {
    locked = true
    return route.fulfill({ json: { ...self, status: 'LOCKED', version: 2 } })
  })
  await mockSessionGone(page, () => locked)
  await page.goto('/quan-tri/tai-khoan')

  await lockButton(page, ADMIN).click()
  await expect(panel(page)).toContainText(fill(actions.lock.question, { username: ADMIN }))
  await fillReason(page, 'Thử tự khóa')
  await panelButton(page, actions.lock.submit).click()
  await expect(page).toHaveURL(/\/dang-nhap$/)
  await expect(page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true })).toBeVisible()
  await expect(toast(page, fill(accounts.toast.locked, { username: ADMIN }))).toBeVisible()
  await context.close()
})

test('401 trong khối: khóa nhận 401 NOT_AUTHENTICATED thì về trang đăng nhập, khối không hiện role=alert', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const account = accountJson({ id: 992301, username: 'het-phien', name: 'Hết Phiên' })
  await mockList(page, () => [account])
  let rejected = false
  await mockActions(page, (route) => {
    rejected = true
    return route.fulfill({ status: 401, json: errorJson('NOT_AUTHENTICATED', 'Bạn chưa đăng nhập.') })
  })
  // Giữ trang đăng nhập chờ một lúc: bảng (và khối) còn hiện trong lúc chuyển trang.
  const gate = deferred()
  await mockSessionGone(page, () => rejected, gate.promise)
  await page.goto('/quan-tri/tai-khoan')

  await lockButton(page, account.username).click()
  await fillReason(page, 'Có lý do')
  await panelButton(page, actions.lock.submit).click()
  await expect.poll(() => rejected).toBe(true)
  await expect(panelButton(page, actions.lock.submit)).not.toHaveAttribute('aria-busy', 'true')
  await expect(panels(page)).toHaveCount(1)
  await expect(panel(page).getByRole('alert')).toHaveCount(0)
  gate.resolve()
  await expect(page).toHaveURL(/\/dang-nhap$/)
  await expect(page.getByRole('alert')).toHaveCount(0)
  await context.close()
})

test('lỗi 409: nạp lại danh sách ngầm, khối vẫn mở, giữ lý do; hàng hiện trạng thái mới của máy chủ', async ({ browser }) => {
  const { context, page } = await openAdmin(browser)
  const account = accountJson({ id: 992401, username: 'da-doi', name: 'Đã Đổi' })
  let current = account
  let gets = 0
  await page.route(
    (url) => url.pathname === '/api/accounts',
    async (route) => {
      if (route.request().method() !== 'GET') return route.continue()
      gets += 1
      return route.fulfill({ json: { count: 1, items: [current] } })
    },
  )
  await mockActions(page, (route) => {
    // Nơi khác vừa khóa tài khoản này.
    current = { ...account, status: 'LOCKED', version: 2 }
    return route.fulfill({ status: 409, json: errorJson('INVALID_TRANSITION', INVALID_TRANSITION_MESSAGE) })
  })
  await page.goto('/quan-tri/tai-khoan')
  await expect(dataRows(page)).toHaveCount(1)
  expect(gets).toBe(1)

  await lockButton(page, account.username).click()
  await fillReason(page, 'Nghỉ việc')
  await panelButton(page, actions.lock.submit).click()
  await expect(panel(page).getByRole('alert')).toHaveText(INVALID_TRANSITION_MESSAGE)
  await expect(statusCell(page, account.username)).toHaveText(accounts.status.LOCKED)
  expect(gets).toBe(2)
  await expect(panels(page)).toHaveCount(1)
  await expect(reasonInput(page)).toHaveValue('Nghỉ việc')
  await context.close()
})

test('nạp lại ngầm lỗi thì giữ bảng: không thay bảng bằng thông báo lỗi tải ngay sau thao tác', async ({ browser }) => {
  const { context, page } = await openAdmin(browser)
  const admin = accountJson({ id: 992501, username: 'quan-tri-a', role: 'DISPATCHER_ADMIN' })
  const target = accountJson({ id: 992502, username: 'quan-tri-b', role: 'DISPATCHER_ADMIN' })
  let gets = 0
  await page.route(
    (url) => url.pathname === '/api/accounts',
    async (route) => {
      if (route.request().method() !== 'GET') return route.continue()
      gets += 1
      if (gets > 1) return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
      return route.fulfill({ json: { count: 2, items: [admin, target] } })
    },
  )
  await mockActions(page, (route) => route.fulfill({ json: { ...target, status: 'LOCKED', version: 2 } }))
  await page.goto('/quan-tri/tai-khoan')
  await lockButton(page, target.username).click()
  await fillReason(page, 'Chuyển công tác')
  await panelButton(page, actions.lock.submit).click()
  await expect(statusCell(page, target.username)).toHaveText(accounts.status.LOCKED)
  await expect.poll(() => gets).toBe(2)
  await page.waitForLoadState('networkidle')
  await expect(table(page)).toBeVisible()
  await expect(dataRows(page)).toHaveCount(2)
  await expect(page.getByRole('alert').filter({ hasText: accounts.error })).toHaveCount(0)
  await context.close()
})

test('khóa một quản trị xong thì nạp lại danh sách: quản trị còn lại thành "quản trị cuối", nút khóa aria-disabled kèm lý do, không tải lại trang', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const first = accountJson({ id: 992601, username: 'quan-tri-mot', role: 'DISPATCHER_ADMIN' })
  const second = accountJson({ id: 992602, username: 'quan-tri-hai', role: 'DISPATCHER_ADMIN' })
  let current = [first, second]
  let gets = 0
  await page.route(
    (url) => url.pathname === '/api/accounts',
    async (route) => {
      if (route.request().method() !== 'GET') return route.continue()
      gets += 1
      return route.fulfill({ json: { count: current.length, items: current } })
    },
  )
  await mockActions(page, (route) => {
    const lockedSecond = { ...second, status: 'LOCKED' as const, version: 2 }
    current = [{ ...first, is_last_active_admin: true }, lockedSecond]
    return route.fulfill({ json: lockedSecond })
  })
  await page.goto('/quan-tri/tai-khoan')
  await expect(lockButton(page, first.username)).not.toHaveAttribute('aria-disabled', 'true')
  // Đánh dấu trên trang: tải lại trang thì dấu mất.
  await page.evaluate('window.__chuaTaiLai = true')

  await lockButton(page, second.username).click()
  await fillReason(page, 'Chuyển công tác')
  await panelButton(page, actions.lock.submit).click()
  await expect(statusCell(page, second.username)).toHaveText(accounts.status.LOCKED)
  await expect(lockButton(page, first.username)).toHaveAttribute('aria-disabled', 'true')
  await expect(lockButton(page, first.username)).toHaveAccessibleDescription(accounts.lastAdminLock)
  await expect(rowOf(page, first.username).getByText(accounts.lastAdminLock, { exact: true })).toBeVisible()
  expect(gets).toBe(2)
  expect(await page.evaluate<boolean>('window.__chuaTaiLai === true')).toBe(true)
  await context.close()
})

test('nhiều dải mật khẩu: đặt lại A hai lần thì chỉ còn một dải mang mật khẩu thứ hai; đặt lại B thì hai dải, dải của B ở trên', async ({
  browser,
}) => {
  const { context, page } = await openAdmin(browser)
  const first = accountJson({ id: 992701, username: 'dai-a', name: 'Dải A' })
  const second = accountJson({ id: 992702, username: 'dai-b', name: 'Dải B' })
  await mockList(page, () => [first, second])
  const passwords = ['Mat-Khau-A-Mot-1', 'Mat-Khau-A-Hai-2', 'Mat-Khau-B-Mot-3']
  await mockActions(page, (route, id) => {
    const account = id === first.id ? first : second
    return route.fulfill({
      json: { ...account, status: 'PENDING_PASSWORD_CHANGE', temporary_password: passwords.shift(), replayed: false },
    })
  })
  await page.goto('/quan-tri/tai-khoan')

  async function reset(username: string) {
    await resetButton(page, username).click()
    await panelButton(page, actions.reset.submit).click()
    await expect(panels(page)).toHaveCount(0)
  }

  await reset(first.username)
  await expect(passwordText(page)).toHaveText(['Mat-Khau-A-Mot-1'])
  await reset(first.username)
  await expect(banners(page)).toHaveCount(1)
  await expect(passwordText(page)).toHaveText(['Mat-Khau-A-Hai-2'])

  await reset(second.username)
  await expect(banners(page)).toHaveCount(2)
  await expect(banners(page).nth(0)).toContainText(fill(accounts.temporaryPassword.title, { username: second.username }))
  await expect(banners(page).nth(1)).toContainText(fill(accounts.temporaryPassword.title, { username: first.username }))
  await expect(passwordText(page)).toHaveText(['Mat-Khau-B-Mot-3', 'Mat-Khau-A-Hai-2'])
  await context.close()
})
