import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request, type Route } from '@playwright/test'

import { addDays, currentShift } from '../src/features/cabin/shift-label.ts'
import { ACQUIRE_TIMEOUT_MS, acquireLock, RTG_SHIFT_LOCK } from './locks.ts'

// I/O Matrix story 4.1 phần B: D11 · khung "Gán RTG theo ca" (gán, xem, bỏ gán) và cabin R1 ban đầu
// (header "RTG · block · ca", ba trạng thái, tự cập nhật ≤ 5 giây), nhãn S3 của nhật ký phân công.
//
// - Luồng thật đi tới máy chủ thật: Điều độ (e2e-dieu-do) gán e2e-rtg vào ca hiện tại với một RTG
//   `E2E-RTG-…` tạo qua API (lệnh dọn `reset_e2e_equipment` xóa thiết bị `E2E-*`, kéo theo phân công,
//   CASCADE); Lái RTG thấy header và "Chưa có lệnh"; RTG chuyển bảo trì rồi hoạt động lại; Điều độ bỏ
//   gán có lý do; cabin về "chưa gán". Gán trùng nhận 409 `SHIFT_TAKEN`; ca đã qua nhận 422 ở `date`.
// - RTG tạo ở đây không phụ trách block nào, nên header là "E2E-RTG-… · Ca ngày" (bỏ đoạn block) và
//   các file ghi thiết bị khác (thiet-bi.spec.ts) không bị đụng block.
// - e2e/shell.spec.ts và e2e/cho-duyet.spec.ts cũng đăng nhập e2e-rtg (chạy song song): chúng chấp
//   nhận header và cabin ở cả trạng thái "đã gán" (RTG `E2E-…`). Lượt trước bỏ dở mà còn phân công của
//   e2e-rtg thì beforeAll bỏ gán trước.
// - Lỗi của bỏ gán (404, 409) và "Thử lại" (cùng Idempotency-Key) dùng API phân công và thiết bị giả
//   bằng page.route: không ghi CSDL.
// - e2e/cabin.spec.ts (luồng thật, story 4.5 phần B) cũng gán e2e-rtg vào ca hiện tại: file này giữ
//   khóa `RTG_SHIFT_LOCK` (e2e/locks.ts) từ beforeAll tới afterAll, để hai file không gán hay bỏ gán chéo.
// - Gần lúc đổi ca (06:00, 18:00 giờ cảng) test có thể lệch ca giữa chừng; ca tính bằng cùng hàm của
//   app (src/features/cabin/shift-label.ts).
//
// Các test trong file chạy nối tiếp, dùng chung hai RTG và phiên của hai vai trò (đăng nhập một lần).
test.describe.configure({ mode: 'serial' })

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  reasonField: { label: string; missing: string }
  shell: { screens: { cabin: string } }
  roles: Record<string, string>
  shifts: Record<'DAY' | 'NIGHT', string>
  equipment: { status: Record<'ACTIVE' | 'MAINTENANCE', string> }
  cabin: { unassigned: string; idle: string; maintenance: string }
  errors: { network: string; server: string }
  audit: {
    tableLabel: string
    empty: string
    actions: Record<string, string>
    fields: Record<string, string>
  }
  accounts: {
    shift: {
      openLabel: string
      heading: string
      rtg: string
      rtgPlaceholder: string
      date: string
      shift: string
      options: Record<'DAY' | 'NIGHT', string>
      submit: string
      assigned: string
      removed: string
      listLabel: string
      listEmpty: string
      removeLabel: string
      removeSubmit: string
      keep: string
      close: string
      retry: string
    }
  }
}
const sh = common.accounts.shift

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const PHONE = { width: 390, height: 844 }
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
/** Thay đổi hiện trên R1 trong ≤ 5 giây (NFR-03; poll 3 giây). */
const FRESH = { timeout: 5_000 }
const RTG_USER = 'e2e-rtg'
const GATE_USER = 'e2e-vao-thang'

type RoleKey = 'DISPATCHER_ADMIN' | 'RTG_OPERATOR'
const SESSIONS: Record<RoleKey, { username: string; home: RegExp; viewport: typeof DESKTOP }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: /\/bai$/, viewport: DESKTOP },
  RTG_OPERATOR: { username: RTG_USER, home: /\/cabin$/, viewport: PHONE },
}
const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

interface AssignmentJson {
  id: number
  date: string
  shift: 'DAY' | 'NIGHT'
  shift_label: string
  rtg_code: string
  removable: boolean
}

/** Dữ liệu dùng chung của các test (đặt ở beforeAll). */
let rtgUserId = 0
let rtgA = ''
let rtgB = ''
/** Phân công do luồng chính tạo (cho test nhật ký). */
let created: AssignmentJson | undefined
/** Nhả khóa phân công ca của e2e-rtg (afterAll). */
let releaseShiftLock: (() => void) | undefined

// ---------------------------------------------------------------------------------------
// Tiện ích
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

/** "29/11/2026" từ "2026-11-29". */
function displayDate(date: string): string {
  const [year, month, day] = date.split('-')
  return `${day}/${month}/${year}`
}

/** Mã RTG riêng của lượt chạy: `E2E-RTG-<5 ký tự>`. */
function uniqueCode(): string {
  return `E2E-RTG-${randomUUID().slice(0, 5).toUpperCase()}`
}

async function login(page: Page, username: string) {
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
}

async function openAs(browser: Browser, role: RoleKey, viewport = SESSIONS[role].viewport) {
  const saved = cookies.get(role)
  expect(saved, `chưa có phiên của ${role}`).toBeDefined()
  const context = await browser.newContext({ viewport, storageState: { cookies: saved!, origins: [] } })
  return { context, page: await context.newPage() }
}

async function csrfHeaders(context: BrowserContext): Promise<Record<string, string>> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  return { 'X-CSRFToken': token! }
}

async function createRtgApi(context: BrowserContext, code: string) {
  const response = await context.request.post('/api/equipment', {
    headers: await csrfHeaders(context),
    data: { code, type: 'RTG' },
  })
  expect(response.status(), `thêm ${code}: ${await response.text()}`).toBe(200)
}

async function setRtgStatusApi(context: BrowserContext, code: string, status: 'ACTIVE' | 'MAINTENANCE') {
  const response = await context.request.post(`/api/equipment/${code}/status`, {
    headers: { ...(await csrfHeaders(context)), 'Idempotency-Key': randomUUID() },
    data: { status },
  })
  expect(response.status(), `${code} → ${status}: ${await response.text()}`).toBe(200)
}

async function assignmentsApi(context: BrowserContext): Promise<AssignmentJson[]> {
  const response = await context.request.get(`/api/shift-assignments?user_id=${rtgUserId}`)
  expect(response.status(), 'GET /api/shift-assignments').toBe(200)
  return ((await response.json()) as { items: AssignmentJson[] }).items
}

async function assignApi(context: BrowserContext, rtgCode: string): Promise<AssignmentJson> {
  const now = currentShift(Date.now())
  const response = await context.request.post('/api/shift-assignments', {
    headers: { ...(await csrfHeaders(context)), 'Idempotency-Key': randomUUID() },
    data: { user_id: rtgUserId, rtg_code: rtgCode, date: now.date, shift: now.shift },
  })
  expect(response.status(), `gán ${rtgCode}: ${await response.text()}`).toBe(201)
  return (await response.json()) as AssignmentJson
}

async function removeApi(context: BrowserContext, assignmentId: number) {
  const response = await context.request.post(`/api/shift-assignments/${assignmentId}/remove`, {
    headers: { ...(await csrfHeaders(context)), 'Idempotency-Key': randomUUID() },
    data: { reason: 'Dọn dữ liệu e2e' },
  })
  expect([204, 404], `bỏ gán ${assignmentId}: ${await response.text()}`).toContain(response.status())
}

/** Bỏ mọi phân công còn bỏ được của e2e-rtg (lượt trước bỏ dở, hoặc test trước để lại). */
async function clearAssignments(context: BrowserContext) {
  for (const item of await assignmentsApi(context)) {
    if (item.removable) await removeApi(context, item.id)
  }
}

function isAssignRequest(request: Request): boolean {
  return request.method() === 'POST' && new URL(request.url()).pathname === '/api/shift-assignments'
}

const table = (page: Page) => page.getByRole('region', { name: /Bảng tài khoản/ })
const opener = (page: Page, username: string) =>
  page.getByRole('button', { name: fill(sh.openLabel, { username }), exact: true })
const panel = (page: Page) => page.locator('[data-slot=shift-assignment-panel]')
const rtgSelect = (page: Page) => panel(page).getByLabel(`${sh.rtg} ${common.form.required}`, { exact: true })
const dateInput = (page: Page) => panel(page).getByLabel(`${sh.date} ${common.form.required}`, { exact: true })
const shiftRadio = (page: Page, shift: 'DAY' | 'NIGHT') =>
  panel(page).getByRole('radio', { name: sh.options[shift], exact: true })
const submit = (page: Page) => panel(page).getByRole('button', { name: sh.submit, exact: true })
const notice = (page: Page) => panel(page).locator('[data-slot=shift-assignment-notice]')
const assignmentRows = (page: Page) => panel(page).locator('[data-slot=shift-assignment]')
const reasonInput = (page: Page) =>
  panel(page).getByLabel(`${common.reasonField.label} ${common.form.required}`, { exact: true })
const headerTitle = (page: Page) => page.getByRole('banner').locator('[data-slot=field-header-title]')
const cabinMain = (page: Page) => page.getByRole('main')
const liveRegion = (page: Page) => page.locator('[data-slot=cabin-announcement]')
/** Câu trên màn cabin, không tính vùng aria-live (sr-only, cũng trong `main`, có khi mang cùng câu). */
const screenText = (page: Page, text: string) =>
  cabinMain(page).locator('p:not([data-slot=cabin-announcement])').getByText(text, { exact: true })

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

// ---------------------------------------------------------------------------------------
// Chuẩn bị
// ---------------------------------------------------------------------------------------

test.beforeAll(async ({ browser }) => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
  // Có thể phải chờ luồng thật của e2e/cabin.spec.ts nhả phân công của e2e-rtg.
  test.setTimeout(ACQUIRE_TIMEOUT_MS + 2 * 60_000)
  releaseShiftLock = await acquireLock(RTG_SHIFT_LOCK)
  for (const role of Object.keys(SESSIONS) as RoleKey[]) {
    const context = await browser.newContext({ viewport: SESSIONS[role].viewport })
    const page = await context.newPage()
    await login(page, SESSIONS[role].username)
    await expect(page, role).toHaveURL(SESSIONS[role].home)
    cookies.set(role, (await context.storageState()).cookies)
    await context.close()
  }

  const { context } = await openAs(browser, 'DISPATCHER_ADMIN')
  const accounts = await context.request.get('/api/accounts?limit=200')
  expect(accounts.status(), 'GET /api/accounts').toBe(200)
  const items = ((await accounts.json()) as { items: { id: number; username: string }[] }).items
  const account = items.find((item) => item.username === RTG_USER)
  expect(account, `tài khoản ${RTG_USER}`).toBeDefined()
  rtgUserId = account!.id

  rtgA = uniqueCode()
  rtgB = uniqueCode()
  await createRtgApi(context, rtgA)
  await createRtgApi(context, rtgB)
  await clearAssignments(context)
  await context.close()
})

test.afterAll(async ({ browser }) => {
  try {
    if (!cookies.has('DISPATCHER_ADMIN')) return
    const { context } = await openAs(browser, 'DISPATCHER_ADMIN')
    await clearAssignments(context)
    await context.close()
  } finally {
    releaseShiftLock?.()
  }
})

// ---------------------------------------------------------------------------------------
// Luồng chính
// ---------------------------------------------------------------------------------------

test('luồng chính: Điều độ gán e2e-rtg vào ca hiện tại → Lái RTG thấy "RTG · ca" và "Chưa có lệnh" (≤ 5 giây) → RTG bảo trì → Điều độ bỏ gán có lý do → cabin về "chưa gán"', async ({
  browser,
}) => {
  test.setTimeout(90_000)
  const now = currentShift(Date.now())
  const shiftLabel = common.shifts[now.shift]

  // Lái RTG mở cabin trước: chưa được gán, header "Lái RTG".
  const rtg = await openAs(browser, 'RTG_OPERATOR')
  await rtg.page.goto('/cabin')
  await expect(rtg.page.getByRole('heading', { level: 1 })).toHaveText(common.shell.screens.cabin)
  await expect(screenText(rtg.page, common.cabin.unassigned)).toBeVisible()
  await expect(headerTitle(rtg.page)).toHaveText(common.roles.RTG_OPERATOR)
  // Lần hiện đầu không đọc gì: vùng aria-live chỉ đọc khi trạng thái đổi.
  await expect(liveRegion(rtg.page)).toHaveText('')

  // D11: nút "Gán RTG theo ca" chỉ ở hàng Lái RTG.
  const admin = await openAs(browser, 'DISPATCHER_ADMIN')
  await admin.page.goto('/quan-tri/tai-khoan')
  await expect(table(admin.page)).toBeVisible()
  await expect(opener(admin.page, GATE_USER)).toHaveCount(0)
  const open = opener(admin.page, RTG_USER)
  await expect(open).toHaveAttribute('aria-expanded', 'false')
  await open.click()
  await expect(panel(admin.page)).toHaveCount(1)
  await expect(open).toHaveAttribute('aria-expanded', 'true')
  await expect(open).toHaveAttribute('aria-controls', (await panel(admin.page).getAttribute('id')) ?? '')
  await expect(panel(admin.page)).toContainText(fill(sh.heading, { username: RTG_USER }))
  await expect(rtgSelect(admin.page)).toBeFocused()

  // Mặc định là ngày và ca hiện tại; `min` là ngày của ca hiện tại. Ô RTG chỉ có RTG.
  await expect(dateInput(admin.page)).toHaveValue(now.date)
  await expect(dateInput(admin.page)).toHaveAttribute('min', now.date)
  await expect(shiftRadio(admin.page, now.shift)).toBeChecked()
  await expect(rtgSelect(admin.page).locator('option', { hasText: rtgA })).toHaveCount(1)
  await expect(rtgSelect(admin.page).locator('option').first()).toHaveText(sh.rtgPlaceholder)
  await expect(assignmentRows(admin.page)).toHaveCount(0)
  await expect(panel(admin.page).getByText(sh.listEmpty, { exact: true })).toBeVisible()

  // Gán: Idempotency-Key (UUID), thân đúng; danh sách cập nhật, thông báo, form giữ nguyên.
  await rtgSelect(admin.page).selectOption(rtgA)
  const post = admin.page.waitForRequest(isAssignRequest)
  const answer = admin.page.waitForResponse((response) => isAssignRequest(response.request()))
  await submit(admin.page).click()
  const request = await post
  expect(request.headers()['idempotency-key'] ?? '').toMatch(UUID)
  expect(request.postDataJSON()).toEqual({ user_id: rtgUserId, rtg_code: rtgA, date: now.date, shift: now.shift })
  expect((await answer).status()).toBe(201)
  created = (await (await answer).json()) as AssignmentJson
  const line = `${displayDate(now.date)} · ${shiftLabel} · ${rtgA}`
  await expect(notice(admin.page)).toHaveText(
    fill(sh.assigned, { rtg: rtgA, username: RTG_USER, shift: shiftLabel, date: displayDate(now.date) }),
  )
  await expect(notice(admin.page)).toHaveAttribute('role', 'status')
  await expect(assignmentRows(admin.page).filter({ hasText: line })).toHaveCount(1)
  await expect(rtgSelect(admin.page)).toHaveValue(rtgA)

  // Lái RTG: header và màn đổi trong ≤ 5 giây; RTG không phụ trách block nên bỏ đoạn block.
  await expect(headerTitle(rtg.page)).toHaveText(`${rtgA} · ${shiftLabel}`, FRESH)
  const idle = fill(common.cabin.idle, { rtg: rtgA })
  const idleLine = screenText(rtg.page, idle)
  await expect(idleLine).toBeVisible()
  await expect(liveRegion(rtg.page)).toHaveText(idle)
  const outline = rtg.page.locator('[data-slot=container-outline]')
  await expect(outline).toBeVisible()
  await expect(outline).toHaveAttribute('aria-hidden', 'true')

  // RTG chuyển bảo trì: chỉ banner-warning, không câu "Chưa có lệnh"; hoạt động lại thì quay về.
  await setRtgStatusApi(admin.context, rtgA, 'MAINTENANCE')
  const maintenance = fill(common.cabin.maintenance, { rtg: rtgA })
  const banner = cabinMain(rtg.page).locator('[data-slot=banner][data-variant=warning]')
  await expect(banner).toHaveText(maintenance, FRESH)
  // `announce={false}`: dải không tự đọc (không `role`), để chỉ vùng aria-live đọc một câu.
  await expect(banner).not.toHaveAttribute('role')
  await expect(idleLine).toHaveCount(0)
  await expect(liveRegion(rtg.page)).toHaveText(maintenance)
  await setRtgStatusApi(admin.context, rtgA, 'ACTIVE')
  await expect(idleLine).toBeVisible(FRESH)

  // Bỏ gán: ô lý do ngay tại dòng; chưa có lý do thì nút xác nhận aria-disabled kèm "Cần lý do để lưu".
  const row = assignmentRows(admin.page).filter({ hasText: line })
  await row.getByRole('button', { name: fill(sh.removeLabel, { line }), exact: true }).click()
  await expect(reasonInput(admin.page)).toBeFocused()
  const confirm = row.locator('form').getByRole('button', { name: sh.removeSubmit, exact: true })
  await expect(confirm).toHaveAttribute('aria-disabled', 'true')
  await expect(row.getByText(common.reasonField.missing, { exact: true })).toBeVisible()
  await expect(confirm).toHaveAttribute('aria-describedby', /.+/)
  const reason = 'Đổi người lái vì nghỉ ốm'
  await reasonInput(admin.page).fill(reason)
  await expect(confirm).not.toHaveAttribute('aria-disabled', 'true')
  const removal = admin.page.waitForRequest(
    (sent) => sent.method() === 'POST' && new URL(sent.url()).pathname === `/api/shift-assignments/${created!.id}/remove`,
  )
  await confirm.click()
  const removeRequest = await removal
  expect(removeRequest.headers()['idempotency-key'] ?? '').toMatch(UUID)
  expect(removeRequest.postDataJSON()).toEqual({ reason })
  await expect(assignmentRows(admin.page).filter({ hasText: line })).toHaveCount(0)
  await expect(notice(admin.page)).toHaveText(
    fill(sh.removed, { rtg: rtgA, shift: shiftLabel, date: displayDate(now.date) }),
  )

  // Cabin về "chưa gán", header "Lái RTG", trong ≤ 5 giây.
  await expect(screenText(rtg.page, common.cabin.unassigned)).toBeVisible(FRESH)
  await expect(headerTitle(rtg.page)).toHaveText(common.roles.RTG_OPERATOR)
  await expect(liveRegion(rtg.page)).toHaveText(common.cabin.unassigned)

  // Esc đóng khung, focus về nút đã mở.
  await rtgSelect(admin.page).focus()
  await admin.page.keyboard.press('Escape')
  await expect(panel(admin.page)).toHaveCount(0)
  await expect(open).toBeFocused()

  await rtg.context.close()
  await admin.context.close()
})

test('gán trùng: e2e-rtg đã có RTG trong ca thì 409 SHIFT_TAKEN, câu của máy chủ trong alert của khung, form giữ giá trị; ca đã qua thì lỗi dưới ô ngày', async ({
  browser,
}) => {
  const admin = await openAs(browser, 'DISPATCHER_ADMIN')
  const existing = await assignApi(admin.context, rtgA)

  await admin.page.goto('/quan-tri/tai-khoan')
  await opener(admin.page, RTG_USER).click()
  await expect(assignmentRows(admin.page)).toHaveCount(1)

  // Người đã có RTG trong ca: 409.
  await rtgSelect(admin.page).selectOption(rtgB)
  const conflict = admin.page.waitForResponse((response) => isAssignRequest(response.request()))
  await submit(admin.page).click()
  const response = await conflict
  expect(response.status()).toBe(409)
  const body = (await response.json()) as { code: string; message: string }
  expect(body.code).toBe('SHIFT_TAKEN')
  await expect(panel(admin.page).getByRole('alert')).toHaveText(body.message)
  await expect(rtgSelect(admin.page)).toHaveValue(rtgB)
  await expect(assignmentRows(admin.page)).toHaveCount(1)

  // Ca đã qua (ca ngày của hôm trước ngày ca hiện tại): 422 ở `date`, dưới ô ngày.
  const past = addDays(currentShift(Date.now()).date, -1)
  await dateInput(admin.page).fill(past)
  await shiftRadio(admin.page, 'DAY').check()
  const invalid = admin.page.waitForResponse((answer) => isAssignRequest(answer.request()))
  await submit(admin.page).click()
  const pastResponse = await invalid
  expect(pastResponse.status()).toBe(422)
  const pastBody = (await pastResponse.json()) as { fields: Record<string, string[]> }
  expect(pastBody.fields.date?.length ?? 0).toBeGreaterThan(0)
  const dateId = (await dateInput(admin.page).getAttribute('id')) ?? ''
  await expect(admin.page.locator(`#${dateId}-loi`)).toHaveText(pastBody.fields.date.join(' '))
  await expect(dateInput(admin.page)).toHaveAttribute('aria-invalid', 'true')
  expect(await horizontalOverflow(admin.page)).toBe(0)

  await removeApi(admin.context, existing.id)
  await admin.context.close()
})

test('S3: nhật ký có "Gán RTG theo ca" và "Bỏ gán RTG theo ca" (kèm lý do), loại "Phân công ca", ca hiện "Ca ngày"/"Ca đêm"', async ({
  browser,
}) => {
  expect(created, 'cần phân công do luồng chính tạo').toBeDefined()
  const assignment = created!
  const admin = await openAs(browser, 'DISPATCHER_ADMIN')
  const code = `${assignment.rtg_code} ${assignment.date} ${assignment.shift}`
  await admin.page.goto(`/nhat-ky?loai-doi-tuong=ShiftAssignment&doi-tuong=${assignment.id}&ma-doi-tuong=${encodeURIComponent(code)}`)
  const rows = admin.page.getByRole('region', { name: common.audit.tableLabel }).locator('tbody tr')
  const rowOfAction = (action: string) =>
    rows.filter({ has: admin.page.locator('td:nth-child(3)', { hasText: new RegExp(`^${action}$`) }) })
  const createRow = rowOfAction(common.audit.actions.SHIFT_ASSIGNMENT_CREATE)
  const deleteRow = rowOfAction(common.audit.actions.SHIFT_ASSIGNMENT_DELETE)
  await expect(createRow).toHaveCount(1)
  await expect(deleteRow).toHaveCount(1)
  const shiftLabel = common.shifts[assignment.shift]
  const { fields } = common.audit
  // Thứ tự trường theo máy chủ (ngày, ca, tài khoản, RTG, tên đăng nhập).
  await expect(createRow.locator('td').nth(4).getByRole('listitem')).toContainText([
    `${fields.shift}: ${common.audit.empty} → ${shiftLabel}`,
    `${fields.rtg_code}: ${common.audit.empty} → ${assignment.rtg_code}`,
    `${fields.username}: ${common.audit.empty} → ${RTG_USER}`,
  ])
  await expect(deleteRow.locator('td').nth(4).getByRole('listitem')).toContainText([
    `${fields.shift}: ${shiftLabel} → ${common.audit.empty}`,
  ])
  await expect(deleteRow.locator('td').nth(5)).toHaveText('Đổi người lái vì nghỉ ốm')
  await admin.context.close()
})

test('cabin ở 320, 360×800, 390×844 và xoay ngang, cả ba trạng thái (chưa gán, chưa có lệnh, bảo trì): không cuộn ngang, header tối đa hai dòng', async ({
  browser,
}) => {
  test.setTimeout(60_000)
  const admin = await openAs(browser, 'DISPATCHER_ADMIN')
  const rtg = await openAs(browser, 'RTG_OPERATOR')

  /** Đo ở bốn khung nhìn cho trạng thái đang hiện. */
  async function measure(state: string) {
    for (const viewport of [{ width: 320, height: 640 }, { width: 360, height: 800 }, PHONE, { width: 844, height: 390 }]) {
      await rtg.page.setViewportSize(viewport)
      expect(await horizontalOverflow(rtg.page), `cuộn ngang ở ${viewport.width}px, ${state}`).toBe(0)
      // tsconfig.node của e2e không có kiểu DOM: ép kiểu tối thiểu.
      const lines = await headerTitle(rtg.page).evaluate((element: unknown) => {
        const view = globalThis as unknown as { getComputedStyle: (target: unknown) => { lineHeight: string } }
        const height = (element as { getBoundingClientRect: () => { height: number } }).getBoundingClientRect().height
        return Math.round(height / parseFloat(view.getComputedStyle(element).lineHeight))
      })
      expect(lines, `header ở ${viewport.width}px, ${state}`).toBeLessThanOrEqual(2)
    }
  }

  // Chưa gán.
  await rtg.page.goto('/cabin')
  await expect(screenText(rtg.page, common.cabin.unassigned)).toBeVisible()
  await measure('chưa gán')

  // Đã gán, RTG hoạt động.
  const assignment = await assignApi(admin.context, rtgA)
  await expect(headerTitle(rtg.page)).toHaveText(new RegExp(`^${rtgA}`), FRESH)
  await expect(screenText(rtg.page, fill(common.cabin.idle, { rtg: rtgA }))).toBeVisible()
  await measure('chưa có lệnh')

  // RTG bảo trì (rồi trả về hoạt động).
  await setRtgStatusApi(admin.context, rtgA, 'MAINTENANCE')
  await expect(cabinMain(rtg.page).locator('[data-slot=banner][data-variant=warning]')).toHaveText(
    fill(common.cabin.maintenance, { rtg: rtgA }),
    FRESH,
  )
  await measure('bảo trì')
  await setRtgStatusApi(admin.context, rtgA, 'ACTIVE')

  await removeApi(admin.context, assignment.id)
  await rtg.context.close()
  await admin.context.close()
})

// ---------------------------------------------------------------------------------------
// Lỗi của bỏ gán và "Thử lại": API phân công giả bằng page.route (không ghi CSDL)
// ---------------------------------------------------------------------------------------

const MOCK_RTG = 'E2E-RTG-GIA'

function assignmentJson(id: number, shift: 'DAY' | 'NIGHT', removable = true) {
  return {
    id,
    date: currentShift(Date.now()).date,
    shift,
    shift_label: common.shifts[shift],
    rtg_code: MOCK_RTG,
    rtg_status: 'ACTIVE',
    removable,
    user: { id: rtgUserId, name: RTG_USER },
  }
}

/** GET /api/equipment (một RTG giả) và GET /api/shift-assignments (theo `items()`) giả; POST gán và
 *  POST bỏ gán qua `onAssign`, `onRemove`. */
async function mockShiftApi(
  page: Page,
  items: () => unknown[],
  handlers: {
    onAssign?: (route: Route) => Promise<void>
    onRemove?: (route: Route, id: number) => Promise<void>
  },
) {
  const reads = { list: 0 }
  await page.route(
    (url) => url.pathname === '/api/equipment',
    (route) =>
      route.fulfill({
        json: { count: 1, items: [{ code: MOCK_RTG, type: 'RTG', status: 'ACTIVE', blocks: [], version: 1 }] },
      }),
  )
  await page.route(
    (url) => url.pathname === '/api/shift-assignments',
    async (route) => {
      if (route.request().method() === 'GET') {
        reads.list += 1
        const list = items()
        return route.fulfill({ json: { count: list.length, items: list } })
      }
      if (handlers.onAssign) return handlers.onAssign(route)
      return route.abort()
    },
  )
  await page.route(
    (url) => /^\/api\/shift-assignments\/\d+\/remove$/.test(url.pathname),
    async (route) => {
      const id = Number(new URL(route.request().url()).pathname.split('/')[3])
      if (handlers.onRemove) return handlers.onRemove(route, id)
      return route.abort()
    },
  )
  return reads
}

test('bỏ gán gặp 404 hoặc 409: câu của máy chủ trong alert của danh sách, bước lý do đóng, danh sách tải lại', async ({
  browser,
}) => {
  const admin = await openAs(browser, 'DISPATCHER_ADMIN')
  const { page } = admin
  const gone = assignmentJson(991301, 'DAY')
  const ending = assignmentJson(991302, 'NIGHT')
  let items: ReturnType<typeof assignmentJson>[] = [gone, ending]
  const NOT_FOUND = 'Không tìm thấy phân công này.'
  const ENDED = 'Ca này đã kết thúc, không bỏ gán được nữa.'
  const reads = await mockShiftApi(page, () => items, {
    onRemove: async (route, id) => {
      if (id === gone.id) {
        // Đã bị bỏ gán ở nơi khác: 404, danh sách lần sau không còn dòng này.
        items = items.filter((item) => item.id !== gone.id)
        return route.fulfill({ status: 404, json: { code: 'NOT_FOUND', message: NOT_FOUND, fields: {} } })
      }
      // Ca vừa kết thúc: 409, dòng còn nhưng không bỏ gán được nữa.
      items = items.map((item) => (item.id === id ? { ...item, removable: false } : item))
      return route.fulfill({ status: 409, json: { code: 'INVALID_TRANSITION', message: ENDED, fields: {} } })
    },
  })
  await page.goto('/quan-tri/tai-khoan')
  await opener(page, RTG_USER).click()
  await expect(assignmentRows(page)).toHaveCount(2)

  const lineOf = (item: ReturnType<typeof assignmentJson>) =>
    `${displayDate(item.date)} · ${item.shift_label} · ${item.rtg_code}`
  const removeButton = (item: ReturnType<typeof assignmentJson>) =>
    panel(page).getByRole('button', { name: fill(sh.removeLabel, { line: lineOf(item) }), exact: true })
  const listAlert = panel(page).getByRole('alert')

  // 404.
  let before = reads.list
  await removeButton(gone).click()
  await reasonInput(page).fill('Đổi người lái')
  await assignmentRows(page).filter({ hasText: lineOf(gone) }).locator('form [type=submit]').click()
  await expect(listAlert).toHaveText(NOT_FOUND)
  await expect(reasonInput(page)).toHaveCount(0)
  await expect(assignmentRows(page).filter({ hasText: lineOf(gone) })).toHaveCount(0)
  expect(reads.list).toBeGreaterThan(before)

  // 409.
  before = reads.list
  await removeButton(ending).click()
  await reasonInput(page).fill('Đổi người lái')
  await assignmentRows(page).filter({ hasText: lineOf(ending) }).locator('form [type=submit]').click()
  await expect(listAlert).toHaveText(ENDED)
  await expect(reasonInput(page)).toHaveCount(0)
  await expect(removeButton(ending)).toHaveCount(0)
  await expect(assignmentRows(page).filter({ hasText: lineOf(ending) })).toHaveCount(1)
  expect(reads.list).toBeGreaterThan(before)
  await admin.context.close()
})

test('"Thử lại" gửi lại cùng Idempotency-Key và cùng thân (gán, bỏ gán); sửa ô hoặc lý do rồi gửi thì key mới', async ({
  browser,
}) => {
  const admin = await openAs(browser, 'DISPATCHER_ADMIN')
  const { page } = admin
  const now = currentShift(Date.now())
  let items: ReturnType<typeof assignmentJson>[] = []
  const assigns: { key: string; body: { shift: 'DAY' | 'NIGHT' } }[] = []
  const removes: { key: string; body: unknown }[] = []
  const assignPlan: ('abort' | 201)[] = ['abort', 201, 'abort', 201]
  const removePlan: ('abort' | 500 | 204)[] = [500, 204]
  await mockShiftApi(page, () => items, {
    onAssign: async (route) => {
      const request = route.request()
      const body = request.postDataJSON() as { shift: 'DAY' | 'NIGHT' }
      assigns.push({ key: request.headers()['idempotency-key'] ?? '', body })
      if (assignPlan.shift() === 'abort') return route.abort('internetdisconnected')
      const created = assignmentJson(991400 + assigns.length, body.shift)
      items = [...items, created]
      return route.fulfill({ status: 201, json: created })
    },
    onRemove: async (route, id) => {
      const request = route.request()
      removes.push({ key: request.headers()['idempotency-key'] ?? '', body: request.postDataJSON() })
      const step = removePlan.shift()
      if (step === 'abort') return route.abort('internetdisconnected')
      if (step === 500) return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
      items = items.filter((item) => item.id !== id)
      return route.fulfill({ status: 204 })
    },
  })
  await page.goto('/quan-tri/tai-khoan')
  await opener(page, RTG_USER).click()
  await expect(panel(page).getByText(sh.listEmpty, { exact: true })).toBeVisible()
  const formAlert = panel(page).getByRole('alert')

  // Gán mất phản hồi: alert lỗi mạng kèm "Thử lại"; "Thử lại" gửi cùng key, cùng thân.
  await rtgSelect(page).selectOption(MOCK_RTG)
  await submit(page).click()
  await expect(formAlert).toContainText(common.errors.network)
  await formAlert.getByRole('button', { name: sh.retry, exact: true }).click()
  await expect(assignmentRows(page)).toHaveCount(1)
  expect(assigns).toHaveLength(2)
  expect(assigns[0].key).toMatch(UUID)
  expect(assigns[1].key).toBe(assigns[0].key)
  expect(assigns[1].body).toEqual(assigns[0].body)

  // Lỗi mạng rồi sửa ô (đổi ca): alert và "Thử lại" biến mất; gửi lại là lần bấm mới, key mới.
  await submit(page).click()
  await expect(formAlert.getByRole('button', { name: sh.retry, exact: true })).toBeVisible()
  const other = now.shift === 'DAY' ? 'NIGHT' : 'DAY'
  await shiftRadio(page, other).check()
  await expect(formAlert).toHaveCount(0)
  await submit(page).click()
  await expect(assignmentRows(page)).toHaveCount(2)
  expect(assigns).toHaveLength(4)
  expect(assigns[3].key).toMatch(UUID)
  expect(assigns[3].key).not.toBe(assigns[2].key)
  expect(assigns[2].key).not.toBe(assigns[0].key)
  expect(assigns[3].body.shift).toBe(other)

  // Bỏ gán gặp 5xx: "Thử lại" ở dòng gửi cùng key, cùng lý do.
  const first = assignmentRows(page).first()
  await first.getByRole('button', { name: new RegExp(`^${sh.removeSubmit} `) }).click()
  await reasonInput(page).fill('Đổi người lái')
  await first.locator('form [type=submit]').click()
  const rowAlert = first.getByRole('alert')
  await expect(rowAlert).toContainText(common.errors.server)
  await rowAlert.getByRole('button', { name: sh.retry, exact: true }).click()
  await expect(assignmentRows(page)).toHaveCount(1)
  expect(removes).toHaveLength(2)
  expect(removes[0].key).toMatch(UUID)
  expect(removes[1].key).toBe(removes[0].key)
  expect(removes[1].body).toEqual({ reason: 'Đổi người lái' })

  // Bỏ gán mất phản hồi rồi sửa lý do: "Thử lại" biến mất; gửi lại là key mới, lý do mới.
  removePlan.push('abort', 204)
  const last = assignmentRows(page).first()
  await last.getByRole('button', { name: new RegExp(`^${sh.removeSubmit} `) }).click()
  await reasonInput(page).fill('Nghỉ ốm')
  await last.locator('form [type=submit]').click()
  await expect(last.getByRole('alert').getByRole('button', { name: sh.retry, exact: true })).toBeVisible()
  await reasonInput(page).fill('Nghỉ ốm cả ca')
  await expect(last.getByRole('alert')).toHaveCount(0)
  await last.locator('form [type=submit]').click()
  await expect(assignmentRows(page)).toHaveCount(0)
  expect(removes).toHaveLength(4)
  expect(removes[3].key).toMatch(UUID)
  expect(removes[3].key).not.toBe(removes[2].key)
  expect(removes[3].body).toEqual({ reason: 'Nghỉ ốm cả ca' })
  await admin.context.close()
})
