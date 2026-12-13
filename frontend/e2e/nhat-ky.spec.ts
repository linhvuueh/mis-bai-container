import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 1.6 phần B: màn S3 · Nhật ký (/nhat-ky). Dữ liệu nhật ký của CSDL local
// và CI khác nhau, nên các trạng thái của S3 kiểm bằng GET /api/audit-entries giả
// (page.route); đường thật chỉ kiểm 200 và 403 qua page.request. Trình duyệt e2e ở múi UTC
// (playwright.config.ts), nên giờ hiển thị phải đổi sang giờ Việt Nam mới khớp.
//
// Mỗi vai trò đăng nhập một lần (beforeAll), các test dùng lại phiên đó; các test trong file
// chạy nối tiếp. Chữ giao diện đọc từ file dịch.
test.describe.configure({ mode: 'serial' })

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  app: { documentTitle: string }
  form: { required: string }
  login: { username: string; password: string; submit: string }
  chipFilter: { clear: string }
  shell: { mainNav: string; screens: Record<string, string> }
  x1: { forbidden: { heading: string } }
  errors: { network: string; server: string }
  audit: {
    tableLabel: string
    columns: Record<'actor' | 'time' | 'action' | 'object' | 'change' | 'reason', string>
    filterByActor: string
    onBehalfOf: string
    historyLabel: string
    filters: Record<string, string>
    actorKinds: Record<string, string>
    loading: string
    error: string
    retry: string
    emptyFiltered: string
    emptyAll: string
    clearFilters: string
    nextPage: string
    latestPage: string
  }
  roles: Record<string, string>
}
const audit = common.audit

type RoleKey = 'CUSTOMER' | 'GATE' | 'RTG_OPERATOR' | 'DISPATCHER_ADMIN' | 'MANAGER'

const ACCOUNTS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich' },
  // Đăng nhập ở cỡ máy tính: GATE từ 1024px vào G6 (story 3.5 phần B).
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
  RTG_OPERATOR: { username: 'e2e-rtg', home: '/cabin' },
}
const AUDIT_ROLES: readonly RoleKey[] = ['DISPATCHER_ADMIN', 'MANAGER']
const OTHER_ROLES: readonly RoleKey[] = ['CUSTOMER', 'GATE', 'RTG_OPERATOR']

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const PHONE = { width: 390, height: 844 }
const AUDIT_API = '**/api/audit-entries*'

const sessions = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Dữ liệu giả, cùng dạng AuditEntryOut (mới nhất trước, như máy chủ trả).
// ---------------------------------------------------------------------------------------

interface Entry {
  id: number
  occurred_at: string
  actor_kind: 'USER' | 'API_KEY' | 'SYSTEM'
  actor_id: number | null
  actor_label: string
  on_behalf_of: number | null
  action: string
  object_type: string
  object_id: number
  object_code: string
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
  reason: string
  correlation_id: string
}

const CORRELATION = '3f1d2c4b-5a6e-4f70-8b91-a2b3c4d5e6f7'

/** 17:30 UTC ngày 20/11 là 00:30 ngày 21/11 giờ Việt Nam. */
const SET_PASSWORD: Entry = {
  id: 103,
  occurred_at: '2026-11-20T17:30:00Z',
  actor_kind: 'USER',
  actor_id: 7,
  actor_label: 'e2e-dieu-do',
  on_behalf_of: null,
  action: 'USER_INITIAL_PASSWORD_SET',
  object_type: 'User',
  object_id: 12,
  object_code: 'e2e-doi-mat-khau',
  before: { must_change_password: true },
  after: { must_change_password: false },
  reason: '',
  correlation_id: CORRELATION,
}
const CREATE_BY_SYSTEM: Entry = {
  id: 102,
  occurred_at: '2026-11-20T09:15:00Z',
  actor_kind: 'SYSTEM',
  actor_id: null,
  actor_label: 'Hệ thống',
  on_behalf_of: null,
  action: 'USER_CREATE',
  object_type: 'User',
  object_id: 12,
  object_code: 'e2e-doi-mat-khau',
  before: null,
  after: { role: 'MANAGER', must_change_password: true },
  reason: '',
  correlation_id: CORRELATION,
}
/** Hành động, loại đối tượng và khóa chưa có nhãn; làm thay một tài khoản; lý do hai dòng. */
const UNKNOWN_BY_KEY: Entry = {
  id: 101,
  occurred_at: '2026-11-19T02:00:00Z',
  actor_kind: 'API_KEY',
  actor_id: 3,
  actor_label: 'khoa-tich-hop',
  on_behalf_of: 9,
  action: 'BLOCK_PAUSE',
  // Loại chưa có nhãn trong file dịch (Block đã có nhãn từ story 2.1).
  object_type: 'Vessel',
  object_id: 5,
  object_code: 'VSL-05',
  // Khóa `state` chưa có nhãn (`status` đã có nhãn từ story 2.2, nhật ký thiết bị).
  before: { state: 'OPEN', limits: { tier: 4, zones: ['DG'] } },
  after: { state: null },
  reason: 'Bảo trì cẩu.\nMở lại sau ca.',
  correlation_id: CORRELATION,
}
const ENTRIES = [SET_PASSWORD, CREATE_BY_SYSTEM, UNKNOWN_BY_KEY]

function pageOf(items: Entry[], nextCursor: string | null = null) {
  return { items, next_cursor: nextCursor }
}

type Answer = { status?: number; json: unknown } | 'abort'

/** GET /api/audit-entries giả: `respond` nhận query của request. Trả danh sách query đã gửi. */
async function mockAudit(
  page: Page,
  respond: (params: URLSearchParams) => Answer | Promise<Answer>,
): Promise<URLSearchParams[]> {
  const seen: URLSearchParams[] = []
  await page.route(AUDIT_API, async (route) => {
    const params = new URL(route.request().url()).searchParams
    seen.push(params)
    const answer = await respond(params)
    if (answer === 'abort') return route.abort()
    return route.fulfill({ status: answer.status ?? 200, json: answer.json })
  })
  return seen
}

/** GET /api/meta thật (đọc một lần lúc đặt route), chỉ thay `server_now`: "bây giờ" của máy chủ
 *  mà SPA dùng (src/lib/server-clock.ts) biết trước. */
async function mockServerNow(page: Page, serverNow: string) {
  const response = await page.request.get('/api/meta')
  expect(response.status(), 'GET /api/meta').toBe(200)
  const json = { ...((await response.json()) as Record<string, unknown>), server_now: serverNow }
  await page.route('**/api/meta', (route) => route.fulfill({ json }))
}

function deferred() {
  let resolve: () => void = () => {}
  const promise = new Promise<void>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

/** Query của request nhật ký kế tiếp (đặt chờ trước khi thao tác). */
function nextAuditQuery(page: Page): Promise<URLSearchParams> {
  return page
    .waitForRequest((request) => new URL(request.url()).pathname === '/api/audit-entries')
    .then((request) => new URL(request.url()).searchParams)
}

/** Các tham số lọc đã gửi, để so trọn bộ (không tính `limit`). */
function sent(params: URLSearchParams): Record<string, string> {
  return Object.fromEntries([...params.entries()].filter(([key]) => key !== 'limit'))
}

// ---------------------------------------------------------------------------------------
// Tiện ích trang
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

/** Trang mới đã đăng nhập bằng vai trò `role`; `timezoneId` thay múi UTC mặc định. */
async function openAs(browser: Browser, role: RoleKey, viewport = DESKTOP, timezoneId?: string) {
  const cookies = sessions.get(role)
  expect(cookies, `chưa có phiên của ${role}`).toBeDefined()
  const context = await browser.newContext({
    viewport,
    timezoneId,
    storageState: { cookies: cookies!, origins: [] },
  })
  return { context, page: await context.newPage() }
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const table = (page: Page) => page.getByRole('region', { name: audit.tableLabel })
const bodyRows = (page: Page) => table(page).locator('tbody tr')
const filters = (page: Page) => page.getByRole('group', { name: audit.filters.group })
const chip = (page: Page, label: string) => filters(page).getByRole('button', { name: label, exact: true })
const clearChip = (page: Page, label: string, value: string) =>
  page.getByRole('button', { name: fill(common.chipFilter.clear, { label, value }), exact: true })
const actorButton = (page: Page, name: string) =>
  page.getByRole('button', { name: fill(audit.filterByActor, { name }), exact: true }).first()

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

/** Bảng rộng hơn khung của vùng bảng bao nhiêu px (> 0 là vùng đang cuộn ngang). */
async function tableOverflow(page: Page): Promise<number> {
  return page.evaluate<number>(
    "(() => { const r = document.querySelector('[data-slot=data-table]'); const t = r.querySelector('table'); return Math.max(t.offsetWidth, t.scrollWidth) - r.clientWidth })()",
  )
}

/** Số ô có nội dung tràn khỏi ô (chữ bị cắt hoặc lòi ra ngoài). */
async function overflowingCells(page: Page): Promise<number> {
  return page.evaluate<number>(
    "[...document.querySelectorAll('[data-slot=data-table] td')].filter((td) => td.scrollWidth > td.clientWidth + 1).length",
  )
}

/** `document` của trang, cho hàm chạy trong trình duyệt (tsconfig.node của e2e không có
 *  kiểu DOM). */
type PageGlobal = { document: { activeElement: unknown } }

/** Tab cho tới khi `target` có focus (tối đa `limit` lần). */
async function tabTo(page: Page, target: Locator, limit = 80) {
  for (let presses = 0; presses < limit; presses += 1) {
    await page.keyboard.press('Tab')
    const focused = await target.evaluate(
      (element: unknown) => element === (globalThis as unknown as PageGlobal).document.activeElement,
    )
    if (focused) return
  }
  throw new Error(`Tab ${limit} lần chưa tới được phần tử cần tìm`)
}

test.beforeAll(async ({ browser }) => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
  for (const role of Object.keys(ACCOUNTS) as RoleKey[]) {
    const context = await browser.newContext({ viewport: DESKTOP })
    const page = await context.newPage()
    await page.goto(loginPath(role))
    await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(ACCOUNTS[role].username)
    await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: common.login.submit, exact: true }).click()
    await expect(page, role).toHaveURL(new RegExp(`${ACCOUNTS[role].home}$`))
    // Phiên GATE mang sẵn làn (e2e/gate-lane.ts): mở ở khung hẹp thì không bị chuyển về /chon-lan.
    if (role === 'GATE') await selectGateLane(context)
    // Nhãn vai trò dùng chung (`roles`, cột "Trước → sau" của S3, D11) phải khớp nhãn của
    // máy chủ (mis/common/roles.py, trả qua GET /api/me).
    const me = (await (await page.request.get('/api/me')).json()) as { role: string; role_label: string }
    expect(me.role, role).toBe(role)
    expect(common.roles[role], `roles.${role}`).toBe(me.role_label)
    sessions.set(role, (await context.storageState()).cookies)
    await context.close()
  }
})

// ---------------------------------------------------------------------------------------
// I/O Matrix
// ---------------------------------------------------------------------------------------

test('mở S3 từ menu: h1 "Nhật ký", mục menu aria-current, bảng mới nhất trước, giờ Việt Nam; API thật 200', async ({
  browser,
}) => {
  for (const role of AUDIT_ROLES) {
    const { context, page } = await openAs(browser, role)
    await mockAudit(page, () => ({ json: pageOf(ENTRIES) }))
    await page.goto(ACCOUNTS[role].home)
    const navLink = page.getByRole('navigation', { name: common.shell.mainNav }).getByRole('link', {
      name: common.shell.screens['nhat-ky'],
    })
    await navLink.click()

    await expect(page).toHaveURL(/\/nhat-ky$/)
    await expect(heading(page)).toHaveText(common.shell.screens['nhat-ky'])
    await expect(heading(page)).toBeFocused()
    await expect(page).toHaveTitle(fill(common.app.documentTitle, { page: common.shell.screens['nhat-ky'] }))
    await expect(navLink).toHaveAttribute('aria-current', 'page')

    // Cột đúng thứ tự; "Lúc nào" là cột đang sắp (giảm dần), không cột nào bấm để sắp.
    const headers = table(page).getByRole('columnheader')
    await expect(headers).toHaveText(Object.values(audit.columns))
    await expect(headers.nth(1)).toHaveAttribute('aria-sort', 'descending')
    await expect(table(page).locator('th[aria-sort]')).toHaveCount(1)
    await expect(headers.getByRole('button')).toHaveCount(0)

    // Đúng thứ tự máy chủ trả (mới nhất trước); chỉ đọc: không có nút sửa hay xóa.
    await expect(bodyRows(page)).toHaveCount(3)
    await expect(bodyRows(page).nth(0).locator('td').nth(0)).toHaveText(SET_PASSWORD.actor_label)
    await expect(bodyRows(page).nth(1).locator('td').nth(0)).toHaveText(CREATE_BY_SYSTEM.actor_label)
    await expect(bodyRows(page).nth(2).locator('td').nth(0)).toContainText(UNKNOWN_BY_KEY.actor_label)
    await expect(table(page).getByRole('button', { name: /^(Sửa|Xóa)/ })).toHaveCount(0)

    // Trình duyệt ở UTC, giờ hiện theo Asia/Ho_Chi_Minh, 24 giờ.
    expect(await page.evaluate<string>('Intl.DateTimeFormat().resolvedOptions().timeZone')).toBe('UTC')
    const first = bodyRows(page).nth(0).locator('td')
    await expect(first.nth(1)).toHaveText('00:30:00 21/11/2026')
    await expect(first.nth(2)).toHaveText('Đặt mật khẩu lần đầu')
    await expect(first.nth(3)).toContainText('Tài khoản e2e-doi-mat-khau')
    await expect(first.nth(4)).toHaveText('Phải đổi mật khẩu: Có → Không')
    await expect(first.nth(5)).toHaveText('—')
    await expect(bodyRows(page).nth(1).locator('td').nth(1)).toHaveText('16:15:00 20/11/2026')

    // Đường thật: vai trò được xem nhật ký gọi được API.
    expect((await page.request.get('/api/audit-entries')).status(), role).toBe(200)
    await context.close()
  }
})

test('sai vai trò mở /nhat-ky: X1 "không có quyền", không gọi API nhật ký; API thật 403', async ({ browser }) => {
  for (const role of OTHER_ROLES) {
    const { context, page } = await openAs(browser, role)
    const auditRequests: string[] = []
    page.on('request', (request) => {
      if (new URL(request.url()).pathname === '/api/audit-entries') auditRequests.push(request.url())
    })
    await page.goto('/nhat-ky?loai-tac-nhan=USER')
    await expect(heading(page), role).toHaveText(common.x1.forbidden.heading)
    await expect(page.getByRole('region', { name: audit.tableLabel })).toHaveCount(0)
    await page.waitForLoadState('networkidle')
    expect(auditRequests, role).toEqual([])
    expect((await page.request.get('/api/audit-entries')).status(), role).toBe(403)
    await context.close()
  }
})

test('đang tải lần đầu: skeleton đúng hình bảng, vùng bảng aria-busy', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const gate = deferred()
  await mockAudit(page, async () => {
    await gate.promise
    return { json: pageOf(ENTRIES) }
  })
  await page.goto('/nhat-ky')

  await expect(table(page)).toHaveAttribute('aria-busy', 'true')
  await expect(table(page).getByRole('columnheader')).toHaveText(Object.values(audit.columns))
  await expect(table(page).locator('[data-slot=skeleton-row]')).not.toHaveCount(0)
  await expect(table(page).locator('[data-slot=skeleton-row]').first().locator('td')).toHaveCount(6)
  await expect(page.getByRole('status').filter({ hasText: audit.loading })).toBeVisible()

  gate.resolve()
  await expect(bodyRows(page)).toHaveCount(3)
  await expect(table(page).locator('[data-slot=skeleton-row]')).toHaveCount(0)
  await expect(table(page)).not.toHaveAttribute('aria-busy', 'true')
  await context.close()
})

test('lỗi tải: "Không tải được nhật ký." + "Thử lại", bộ lọc giữ nguyên; "Thử lại" gọi lại API', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server = { mode: 'error' as 'error' | 'offline' | 'ok' }
  const seen = await mockAudit(page, () => {
    if (server.mode === 'offline') return 'abort'
    if (server.mode === 'error') return { status: 500, json: { detail: 'Internal Server Error' } }
    // Có trang sau (log thật quá 50 dòng): focus vẫn phải về vùng bảng, không về "Trang sau".
    return { json: pageOf(ENTRIES, 'c1') }
  })
  await page.goto('/nhat-ky?loai-tac-nhan=USER')

  const alert = page.getByRole('alert').filter({ hasText: audit.error })
  await expect(alert).toBeVisible()
  await expect(alert).toContainText(common.errors.server)
  await expect(heading(page)).toHaveText(common.shell.screens['nhat-ky'])
  await expect(clearChip(page, audit.filters.actor, audit.actorKinds.USER)).toBeVisible()
  await expect(table(page)).toHaveCount(0)

  // Mất mạng: thông điệp lỗi mạng, vẫn "Thử lại".
  server.mode = 'offline'
  await alert.getByRole('button', { name: audit.retry, exact: true }).click()
  await expect(alert).toContainText(common.errors.network)
  expect(seen).toHaveLength(2)

  server.mode = 'ok'
  const retry = nextAuditQuery(page)
  await alert.getByRole('button', { name: audit.retry, exact: true }).click()
  expect(sent(await retry)).toEqual({ actor_kind: 'USER' })
  await expect(bodyRows(page)).toHaveCount(3)
  await expect(alert).toHaveCount(0)
  await expect(clearChip(page, audit.filters.actor, audit.actorKinds.USER)).toBeVisible()
  // Nút "Thử lại" biến mất: focus về vùng bảng, không rơi về <body> hay xuống "Trang sau".
  await expect(page.getByRole('button', { name: audit.nextPage })).toBeVisible()
  await expect(table(page)).toBeFocused()
  await context.close()
})

test('rỗng có lọc: "Không có bản ghi nào khớp bộ lọc." + "Xóa bộ lọc" về /nhat-ky', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await mockAudit(page, (params) => ({ json: pageOf(params.has('actor_kind') ? [] : ENTRIES) }))
  await page.goto('/nhat-ky?loai-tac-nhan=USER&trang=abc')

  await expect(page.getByText(audit.emptyFiltered, { exact: true })).toBeVisible()
  await expect(page.getByText(audit.emptyAll, { exact: true })).toHaveCount(0)
  const clear = page.getByRole('link', { name: audit.clearFilters, exact: true })
  const request = nextAuditQuery(page)
  await clear.click()
  expect(sent(await request)).toEqual({})
  await expect(page).toHaveURL(/\/nhat-ky$/)
  await expect(bodyRows(page)).toHaveCount(3)
  // Link vừa bấm biến mất: focus về chip đầu tiên của bộ lọc.
  await expect(chip(page, audit.filters.actor)).toBeFocused()
  await context.close()
})

test('rỗng không lọc: "Chưa có bản ghi nào.", không có "Xóa bộ lọc"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockAudit(page, () => ({ json: pageOf([]) }))
  await page.goto('/nhat-ky')

  await expect(page.getByText(audit.emptyAll, { exact: true })).toBeVisible()
  await expect(page.getByText(audit.emptyFiltered, { exact: true })).toHaveCount(0)
  await expect(page.getByRole('link', { name: audit.clearFilters })).toHaveCount(0)
  await expect(page.getByRole('button', { name: audit.nextPage })).toHaveCount(0)
  await context.close()
})

test('lọc: chip, tên ở cột Ai, "Hôm nay", "Tự chọn"; URL đổi, bỏ cursor, request mang đúng cặp tham số', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  // Cố định đồng hồ lúc ngày UTC (20/11) khác ngày Việt Nam (01:00 ngày 21/11): "Hôm nay" tính
  // theo múi trình duyệt (UTC) sẽ lệch một ngày. "Hôm nay" theo giờ máy chủ (`server_now` của
  // GET /api/meta), nên máy chủ giả cùng mốc đó.
  await page.clock.setFixedTime(new Date('2026-11-20T18:00:00Z'))
  await mockServerNow(page, '2026-11-20T18:00:00Z')
  await mockAudit(page, () => ({ json: pageOf(ENTRIES) }))
  await page.goto('/nhat-ky?trang=abc')
  await expect(bodyRows(page)).toHaveCount(3)

  // Chip "Tác nhân" mở danh sách: Người dùng / Khóa API / Hệ thống.
  await chip(page, audit.filters.actor).click()
  const actorPopover = page.getByRole('dialog', { name: audit.filters.actor })
  await expect(actorPopover.getByRole('button')).toHaveText([
    audit.actorKinds.USER,
    audit.actorKinds.API_KEY,
    audit.actorKinds.SYSTEM,
  ])
  let request = nextAuditQuery(page)
  await actorPopover.getByRole('button', { name: audit.actorKinds.USER }).click()
  expect(sent(await request)).toEqual({ actor_kind: 'USER' })
  await expect(page).toHaveURL(/\/nhat-ky\?loai-tac-nhan=USER$/)
  await expect(actorPopover).toHaveCount(0)
  const userChip = clearChip(page, audit.filters.actor, audit.actorKinds.USER)
  await expect(userChip).toBeFocused()
  await expect(filters(page)).toContainText(`${audit.filters.actor}: ${audit.actorKinds.USER}`)

  // Lọc đúng một người: bấm tên ở cột Ai (nút thật). Chip hiện tên.
  request = nextAuditQuery(page)
  await actorButton(page, SET_PASSWORD.actor_label).click()
  expect(sent(await request)).toEqual({ actor_kind: 'USER', actor_id: '7' })
  expect(Object.fromEntries(new URL(page.url()).searchParams)).toEqual({
    'loai-tac-nhan': 'USER',
    'tac-nhan': '7',
    'ten-tac-nhan': SET_PASSWORD.actor_label,
  })
  const personChip = clearChip(page, audit.filters.actor, SET_PASSWORD.actor_label)
  await expect(personChip).toBeVisible()

  // Xóa chip: bỏ cả cặp tác nhân, focus về chip.
  request = nextAuditQuery(page)
  await personChip.click()
  expect(sent(await request)).toEqual({})
  await expect(page).toHaveURL(/\/nhat-ky$/)
  await expect(chip(page, audit.filters.actor)).toBeFocused()

  // Hệ thống: chỉ lọc theo loại.
  request = nextAuditQuery(page)
  await actorButton(page, CREATE_BY_SYSTEM.actor_label).click()
  expect(sent(await request)).toEqual({ actor_kind: 'SYSTEM' })
  await expect(clearChip(page, audit.filters.actor, audit.actorKinds.SYSTEM)).toBeVisible()

  // Đối tượng: loại đối tượng có nhãn trong file dịch ("Tài khoản", "Block"); AND với tác nhân.
  await chip(page, audit.filters.object).click()
  request = nextAuditQuery(page)
  await page.getByRole('dialog', { name: audit.filters.object }).getByRole('button', { name: 'Tài khoản' }).click()
  expect(sent(await request)).toEqual({ actor_kind: 'SYSTEM', object_type: 'User' })
  await clearChip(page, audit.filters.actor, audit.actorKinds.SYSTEM).click()
  await expect(chip(page, audit.filters.actor)).toBeFocused()
  await clearChip(page, audit.filters.object, 'Tài khoản').click()
  await expect(page).toHaveURL(/\/nhat-ky$/)
  // Xóa xong, focus về chip "Đối tượng" sau khi màn nhận URL mới. Chờ việc đó xong rồi mới mở
  // popover khác: focus đến muộn sẽ đóng popover vừa mở (Radix đóng khi focus ra ngoài).
  await expect(chip(page, audit.filters.object)).toBeFocused()

  // "Hôm nay" (giờ Việt Nam là ngày 21/11): từ 00:00 ngày 21 đến 00:00 ngày 22, +07:00.
  await chip(page, audit.filters.time).click()
  const timePopover = page.getByRole('dialog', { name: audit.filters.time })
  request = nextAuditQuery(page)
  await timePopover.getByRole('button', { name: audit.filters.today, exact: true }).click()
  expect(sent(await request)).toEqual({ from: '2026-11-21T00:00:00+07:00', to: '2026-11-22T00:00:00+07:00' })
  expect(Object.fromEntries(new URL(page.url()).searchParams)).toEqual({ tu: '2026-11-21', den: '2026-11-21' })
  const todayChip = clearChip(page, audit.filters.time, audit.filters.today)
  await expect(todayChip).toBeFocused()
  await todayChip.click()

  // "7 ngày qua": hôm nay và 6 ngày trước; chip ghi khoảng ngày.
  await chip(page, audit.filters.time).click()
  request = nextAuditQuery(page)
  await timePopover.getByRole('button', { name: audit.filters.last7, exact: true }).click()
  expect(sent(await request)).toEqual({ from: '2026-11-15T00:00:00+07:00', to: '2026-11-22T00:00:00+07:00' })
  await clearChip(page, audit.filters.time, '15/11/2026 – 21/11/2026').click()

  // "Tự chọn": chưa nhập ngày nào hay đến ngày trước từ ngày thì báo ngay ở ô, không gửi.
  await chip(page, audit.filters.time).click()
  const fromInput = timePopover.getByLabel(audit.filters.from, { exact: true })
  const toInput = timePopover.getByLabel(audit.filters.to, { exact: true })
  const applyButton = timePopover.getByRole('button', { name: audit.filters.apply, exact: true })
  const urlBefore = page.url()
  const extra: string[] = []
  page.on('request', (r) => {
    if (new URL(r.url()).pathname === '/api/audit-entries') extra.push(r.url())
  })

  // Hai ô trống: lỗi ở "Từ ngày", focus về ô đó.
  await applyButton.click()
  await expect(fromInput).toHaveAttribute('aria-invalid', 'true')
  await expect(fromInput).toHaveAccessibleDescription(audit.filters.pickDate)
  await expect(fromInput).toBeFocused()
  await expect(timePopover).toBeVisible()

  await fromInput.fill('2026-11-15')
  await expect(fromInput).not.toHaveAttribute('aria-invalid', 'true')
  await toInput.fill('2026-11-10')
  const toBeforeFrom = fill(audit.filters.toBeforeFrom, { from: '15/11/2026' })
  await expect(toInput).toHaveAttribute('aria-invalid', 'true')
  await expect(toInput).toHaveAccessibleDescription(toBeforeFrom)
  await applyButton.click()
  await expect(toInput).toBeFocused()
  await expect(timePopover).toBeVisible()
  // Kiểm sự vắng mặt: chờ đủ lâu cho một lần điều hướng (GET /api/me rồi request nhật ký).
  await page.waitForTimeout(500)
  expect(page.url()).toBe(urlBefore)
  expect(extra).toEqual([])

  // Sửa lại: đến ngày gồm trọn ngày đó (to là 00:00 ngày sau).
  await fromInput.fill('2026-11-10')
  await toInput.fill('2026-11-15')
  await expect(toInput).not.toHaveAttribute('aria-invalid', 'true')
  request = nextAuditQuery(page)
  await timePopover.getByRole('button', { name: audit.filters.apply, exact: true }).click()
  expect(sent(await request)).toEqual({ from: '2026-11-10T00:00:00+07:00', to: '2026-11-16T00:00:00+07:00' })
  await expect(clearChip(page, audit.filters.time, '10/11/2026 – 15/11/2026')).toBeFocused()
  expect(Object.fromEntries(new URL(page.url()).searchParams)).toEqual({ tu: '2026-11-10', den: '2026-11-15' })

  // Đồng hồ máy khách chậm 1 giờ 30 phút, còn ở 23:30 ngày 20/11 giờ Việt Nam, trong khi máy chủ
  // đã sang 01:00 ngày 21/11: "Hôm nay" (request và nhãn chip) vẫn là 21/11 theo giờ máy chủ. Tải
  // lại trang để SPA đo lại độ lệch đồng hồ.
  await page.clock.setFixedTime(new Date('2026-11-20T16:30:00Z'))
  await page.goto('/nhat-ky')
  expect(
    await page.evaluate<string>("new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Ho_Chi_Minh' }).format(Date.now())"),
    'ngày theo đồng hồ máy khách',
  ).toBe('2026-11-20')
  await expect(bodyRows(page)).toHaveCount(3)
  await chip(page, audit.filters.time).click()
  request = nextAuditQuery(page)
  await page
    .getByRole('dialog', { name: audit.filters.time })
    .getByRole('button', { name: audit.filters.today, exact: true })
    .click()
  expect(sent(await request)).toEqual({ from: '2026-11-21T00:00:00+07:00', to: '2026-11-22T00:00:00+07:00' })
  await expect(clearChip(page, audit.filters.time, audit.filters.today)).toBeVisible()
  await context.close()
})

test('trang sau: cursor vào URL, giữ dòng cũ với aria-busy khi tải; Back về trang trước; "Về trang mới nhất"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  const gate = { next: deferred() }
  await mockAudit(page, async (params) => {
    if (params.get('cursor') === 'c1') {
      await gate.next.promise
      return { json: pageOf([UNKNOWN_BY_KEY]) }
    }
    return { json: pageOf([SET_PASSWORD, CREATE_BY_SYSTEM], 'c1') }
  })
  await page.goto('/nhat-ky')
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(page.getByRole('button', { name: audit.latestPage })).toHaveCount(0)

  const request = nextAuditQuery(page)
  await page.getByRole('button', { name: audit.nextPage }).click()
  expect(sent(await request)).toEqual({ cursor: 'c1' })
  await expect(page).toHaveURL(/\/nhat-ky\?trang=c1$/)
  // Đang tải trang mới: dòng cũ còn đó, vùng bảng aria-busy, không có skeleton.
  await expect(table(page)).toHaveAttribute('aria-busy', 'true')
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(table(page).locator('[data-slot=skeleton-row]')).toHaveCount(0)

  gate.next.resolve()
  await expect(bodyRows(page)).toHaveCount(1)
  await expect(bodyRows(page).first()).toContainText(UNKNOWN_BY_KEY.actor_label)
  await expect(table(page)).not.toHaveAttribute('aria-busy', 'true')
  // Hết next_cursor: không còn "Trang sau"; focus sang "Về trang mới nhất".
  await expect(page.getByRole('button', { name: audit.nextPage })).toHaveCount(0)
  await expect(page.getByRole('button', { name: audit.latestPage })).toBeFocused()

  // Back của trình duyệt: về trang trước.
  await page.goBack()
  await expect(page).toHaveURL(/\/nhat-ky$/)
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(page.getByRole('button', { name: audit.nextPage })).toBeVisible()

  // "Về trang mới nhất" bỏ cursor.
  await page.goForward()
  await expect(page).toHaveURL(/\/nhat-ky\?trang=c1$/)
  await expect(bodyRows(page)).toHaveCount(1)
  await page.getByRole('button', { name: audit.latestPage }).click()
  await expect(page).toHaveURL(/\/nhat-ky$/)
  await expect(bodyRows(page)).toHaveCount(2)
  await context.close()
})

test('"Trang sau" tải lỗi: nút trang biến mất, focus vào "Thử lại" của thông báo lỗi', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await mockAudit(page, (params) =>
    params.get('cursor') === 'c1'
      ? { status: 500, json: { detail: 'Internal Server Error' } }
      : { json: pageOf([SET_PASSWORD, CREATE_BY_SYSTEM], 'c1') },
  )
  await page.goto('/nhat-ky')
  await expect(bodyRows(page)).toHaveCount(2)

  await page.getByRole('button', { name: audit.nextPage }).click()
  const alert = page.getByRole('alert').filter({ hasText: audit.error })
  await expect(alert).toBeVisible()
  await expect(page.getByRole('button', { name: audit.nextPage })).toHaveCount(0)
  await expect(alert.getByRole('button', { name: audit.retry, exact: true })).toBeFocused()
  await context.close()
})

test('URL sai: bỏ tham số sai, không gửi lên API; 422 (cursor hỏng) hiện lỗi kèm "Xóa bộ lọc"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockAudit(page, (params) =>
    params.get('cursor') === 'hong'
      ? {
          status: 422,
          json: {
            code: 'VALIDATION_ERROR',
            message: 'Dữ liệu chưa hợp lệ. Kiểm lại các ô được đánh dấu.',
            fields: { cursor: ['Con trỏ trang không hợp lệ. Tải lại danh sách từ trang đầu.'] },
          },
        }
      : { json: pageOf(ENTRIES) },
  )

  const cases: [string, Record<string, string>][] = [
    // id không phải số nguyên dương, ngày không có thật: bỏ; giá trị đúng còn lại vẫn gửi.
    ['loai-doi-tuong=User&doi-tuong=abc&tu=2026-02-30&den=2026-11-15', { object_type: 'User', to: '2026-11-16T00:00:00+07:00' }],
    ['loai-doi-tuong=User&doi-tuong=0&tu=2026-13-01', { object_type: 'User' }],
    ['loai-doi-tuong=User&doi-tuong=1.5', { object_type: 'User' }],
    // id không kèm loại: bỏ.
    ['doi-tuong=5&ma-doi-tuong=x&tac-nhan=7&ten-tac-nhan=y', {}],
    // Loại lạ, Hệ thống kèm id, khoảng ngày ngược.
    ['loai-tac-nhan=ROBOT&tac-nhan=7', {}],
    ['loai-tac-nhan=SYSTEM&tac-nhan=7', { actor_kind: 'SYSTEM' }],
    ['tu=2026-11-20&den=2026-11-10', {}],
    ['loai-doi-tuong=User%20x&doi-tuong=5', {}],
    // Năm 9999: đến ngày cộng một ngày thành năm 5 chữ số, máy chủ không đọc được.
    ['tu=2026-11-10&den=9999-12-31', { from: '2026-11-10T00:00:00+07:00' }],
  ]
  for (const [search, expected] of cases) {
    const request = nextAuditQuery(page)
    await page.goto(`/nhat-ky?${search}`)
    expect(sent(await request), search).toEqual(expected)
    await expect(bodyRows(page)).toHaveCount(3)
  }

  // Cursor hỏng: máy chủ trả 422; thử lại vô ích nên chỉ có "Xóa bộ lọc".
  await page.goto('/nhat-ky?trang=hong')
  const alert = page.getByRole('alert').filter({ hasText: audit.error })
  await expect(alert).toBeVisible()
  await expect(alert).toContainText('Con trỏ trang không hợp lệ.')
  await expect(alert.getByRole('button', { name: audit.retry })).toHaveCount(0)
  const request = nextAuditQuery(page)
  await alert.getByRole('link', { name: audit.clearFilters, exact: true }).click()
  expect(sent(await request)).toEqual({})
  await expect(page).toHaveURL(/\/nhat-ky$/)
  await expect(bodyRows(page)).toHaveCount(3)
  await context.close()
})

test('link "Lịch sử": mở S3 lọc sẵn đối tượng, chip hiện mã; không có quyền list_audit_entries thì không hiện', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockAudit(page, () => ({ json: pageOf(ENTRIES) }))
  await page.goto('/nhat-ky?loai-tac-nhan=USER&trang=abc')
  await expect(bodyRows(page)).toHaveCount(3)

  const object = `Tài khoản ${SET_PASSWORD.object_code}`
  const history = page.getByRole('link', { name: fill(audit.historyLabel, { object }), exact: true }).first()
  await expect(history).toHaveText('Lịch sử')
  const request = nextAuditQuery(page)
  await history.click()
  // Đối tượng thay cho mọi bộ lọc cũ và cursor.
  expect(sent(await request)).toEqual({ object_type: 'User', object_id: '12' })
  expect(Object.fromEntries(new URL(page.url()).searchParams)).toEqual({
    'loai-doi-tuong': 'User',
    'doi-tuong': '12',
    'ma-doi-tuong': SET_PASSWORD.object_code,
  })
  await expect(clearChip(page, audit.filters.object, object)).toBeVisible()
  await context.close()

  // Tài khoản không có quyền `list_audit_entries` (GET /api/me giả): không hiện link.
  const other = await openAs(browser, 'DISPATCHER_ADMIN')
  const me = (await (await other.page.request.get('/api/me')).json()) as { permissions: string[] }
  await other.page.route('**/api/me', (route) =>
    route.fulfill({ json: { ...me, permissions: me.permissions.filter((id) => id !== 'list_audit_entries') } }),
  )
  await mockAudit(other.page, () => ({ json: pageOf(ENTRIES) }))
  await other.page.goto('/nhat-ky')
  await expect(bodyRows(other.page)).toHaveCount(3)
  await expect(bodyRows(other.page).first()).toContainText(object)
  await expect(other.page.getByRole('link', { name: /^Lịch sử/ })).toHaveCount(0)
  await other.context.close()
})

test('dữ liệu dài: lý do 500 ký tự và nhiều khóa xuống dòng trong ô; trang không cuộn ngang ở 390, 1024, 1440 px', async ({
  browser,
}) => {
  // Đúng 500 ký tự (mức tối đa của `reason`).
  const reason = `${'Đảo chuyển container sang block dự phòng vì cẩu RTG bảo trì đột xuất. '.repeat(8).slice(0, 499)}.`
  const longCode = 'TCXU0759543'.repeat(12)
  const long: Entry = {
    ...UNKNOWN_BY_KEY,
    id: 200,
    actor_label: 'khoa-tich-hop-voi-he-thong-quan-ly-cang-ten-rat-dai-khong-co-khoang-trang',
    object_code: longCode,
    before: {
      role: 'GATE',
      must_change_password: true,
      state: 'OPEN',
      slot: 'F5-31-2-1',
      vessel: null,
      tags: ['DG', 'RF', 'OOG'],
      limits: { tier: 4, weight_kg: 30480, zones: ['F1', 'F2', 'F3', 'F4', 'F5', 'F6'] },
      note: longCode,
    },
    after: { role: 'DISPATCHER_ADMIN', must_change_password: false, state: 'PAUSED', slot: 'H2-07-1-3', extra: 1 },
    reason,
  }
  expect(reason).toHaveLength(500)
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockAudit(page, () => ({ json: pageOf([long, SET_PASSWORD]) }))
  await page.goto('/nhat-ky')

  const cells = bodyRows(page).first().locator('td')
  await expect(cells.nth(5)).toHaveText(reason)
  const changes = cells.nth(4).getByRole('listitem')
  await expect(changes).toHaveText([
    'Vai trò: Cổng → Điều độ/Quản trị',
    'Phải đổi mật khẩu: Có → Không',
    'state: OPEN → PAUSED',
    'slot: F5-31-2-1 → H2-07-1-3',
    'vessel: — → —',
    // Danh sách chuỗi nối bằng dấu phẩy (như block phụ trách của RTG, story 2.2); object vẫn
    // là JSON gọn.
    'tags: DG, RF, OOG → —',
    'limits: {"tier":4,"weight_kg":30480,"zones":["F1","F2","F3","F4","F5","F6"]} → —',
    `note: ${longCode} → —`,
    'extra: — → 1',
  ])
  // Hành động, loại đối tượng chưa có nhãn: hiện mã gốc; làm thay tài khoản: dòng phụ.
  await expect(cells.nth(2)).toHaveText('BLOCK_PAUSE')
  await expect(cells.nth(3)).toContainText(`Vessel ${longCode}`)
  await expect(cells.nth(0)).toContainText(fill(audit.onBehalfOf, { id: 9 }))

  for (const width of [1440, 1024, 390]) {
    await page.setViewportSize({ width, height: 900 })
    await expect(bodyRows(page)).toHaveCount(2)
    expect(await horizontalOverflow(page), `trang cuộn ngang ở ${width}px`).toBe(0)
    expect(await overflowingCells(page), `ô bị tràn ở ${width}px`).toBe(0)
    if (width >= 1024) {
      // Từ 1024px bảng vừa khung: ô xuống dòng, không có chữ bị cắt mất.
      expect(await tableOverflow(page), `bảng tràn khung ở ${width}px`).toBe(0)
    } else {
      // Dưới 1024px: bảng cuộn ngang trong vùng riêng (có nhãn, nhận focus).
      expect(await tableOverflow(page), `vùng bảng không cuộn ngang ở ${width}px`).toBeGreaterThan(0)
      await expect(table(page)).toHaveAttribute('tabindex', '0')
    }
  }

  // Cỡ chữ gốc lớn (20px): từ 1024px vùng bảng chỉ cắt, không cuộn, nên không độ rộng tối
  // thiểu (rem) nào được đẩy bảng rộng hơn vùng.
  await page.setViewportSize({ width: 1024, height: 900 })
  await page.evaluate("document.documentElement.style.fontSize = '20px'")
  await expect(bodyRows(page)).toHaveCount(2)
  expect(await tableOverflow(page), 'bảng tràn khung ở 1024px, chữ gốc 20px').toBeLessThanOrEqual(0)
  expect(await overflowingCells(page), 'ô bị tràn ở 1024px, chữ gốc 20px').toBe(0)
  expect(await horizontalOverflow(page), 'trang cuộn ngang ở 1024px, chữ gốc 20px').toBe(0)
  await context.close()
})

test('nhãn ngày của chip "Thời gian" và lỗi "Đến ngày" đúng ở múi giờ khác UTC (Việt Nam, múi âm)', async ({
  browser,
}) => {
  // Độ lệch so với UTC (phút, theo getTimezoneOffset) ngày 10/11/2026 của từng múi.
  const offsets: [string, number][] = [
    ['Asia/Ho_Chi_Minh', -420],
    ['America/New_York', 300],
  ]
  for (const [timezoneId, offset] of offsets) {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', DESKTOP, timezoneId)
    await mockAudit(page, () => ({ json: pageOf(ENTRIES) }))
    await page.goto('/nhat-ky?tu=2026-11-10&den=2026-11-15')
    // Chromium có thể gọi múi bằng tên khác (Asia/Saigon): kiểm độ lệch thay cho tên.
    expect(await page.evaluate<number>("new Date('2026-11-10T00:00:00Z').getTimezoneOffset()"), timezoneId).toBe(offset)
    const rangeChip = clearChip(page, audit.filters.time, '10/11/2026 – 15/11/2026')
    await expect(rangeChip, timezoneId).toBeVisible()

    await rangeChip.click()
    await chip(page, audit.filters.time).click()
    const timePopover = page.getByRole('dialog', { name: audit.filters.time })
    await timePopover.getByLabel(audit.filters.from, { exact: true }).fill('2026-11-15')
    const toInput = timePopover.getByLabel(audit.filters.to, { exact: true })
    await toInput.fill('2026-11-10')
    await expect(toInput, timezoneId).toHaveAccessibleDescription(fill(audit.filters.toBeforeFrom, { from: '15/11/2026' }))
    await context.close()
  }
})

// ---------------------------------------------------------------------------------------
// Bàn phím, giao diện
// ---------------------------------------------------------------------------------------

test('bàn phím: Tab tới nút xóa chip, nút tên ở cột Ai, "Trang sau"; Esc đóng popover và trả focus về chip', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockAudit(page, () => ({ json: pageOf(ENTRIES, 'c1') }))
  await page.goto('/nhat-ky?loai-tac-nhan=USER')
  await expect(bodyRows(page)).toHaveCount(3)
  await expect(heading(page)).toBeFocused()

  await tabTo(page, clearChip(page, audit.filters.actor, audit.actorKinds.USER))
  await tabTo(page, actorButton(page, SET_PASSWORD.actor_label))
  await tabTo(page, page.getByRole('button', { name: audit.nextPage }))

  // Mở popover bằng phím, Esc đóng và trả focus về chip.
  const objectChip = chip(page, audit.filters.object)
  await objectChip.focus()
  await page.keyboard.press('Enter')
  const popover = page.getByRole('dialog', { name: audit.filters.object })
  await expect(popover).toBeVisible()
  await expect(objectChip).toHaveAttribute('aria-expanded', 'true')
  await page.keyboard.press('Escape')
  await expect(popover).toHaveCount(0)
  await expect(objectChip).toBeFocused()
  await expect(objectChip).toHaveAttribute('aria-expanded', 'false')
  await context.close()
})

test('giao diện: header dính nền panel chữ label muted, dòng ≥ 40px, chip lọc 36px viền 1px, nút xóa 24px', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  // Đủ dòng để cuộn trang qua header.
  const many = Array.from({ length: 15 }, (_, index) => ({ ...SET_PASSWORD, id: 300 - index }))
  await mockAudit(page, () => ({ json: pageOf(many) }))
  await page.goto('/nhat-ky?loai-tac-nhan=USER')
  await expect(bodyRows(page)).toHaveCount(15)

  const header = table(page).getByRole('columnheader').first()
  await expect(header).toHaveCSS('position', 'sticky')
  await expect(header).toHaveCSS('background-color', 'rgb(255, 255, 255)')
  await expect(header).toHaveCSS('color', 'rgb(92, 92, 87)')
  await expect(header).toHaveCSS('font-size', '13px')
  const cell = bodyRows(page).first().locator('td').first()
  await expect(cell).toHaveCSS('font-size', '14px')
  await expect(cell).toHaveCSS('padding', '6px 10px')
  await expect(cell).toHaveCSS('border-bottom-width', '1px')
  expect((await bodyRows(page).first().boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(40)

  // Header dừng ngay dưới top bar khi cuộn trang.
  await page.evaluate('window.scrollTo(0, 600)')
  const bar = await page.getByRole('banner').boundingBox()
  await expect
    .poll(async () => Math.round((await header.boundingBox())?.y ?? -1))
    .toBe(Math.round((bar?.y ?? 0) + (bar?.height ?? 0)))

  const actorChip = clearChip(page, audit.filters.actor, audit.actorKinds.USER)
  const chipBox = filters(page).locator('[data-slot=chip-filter]').first()
  await expect(chipBox).toHaveCSS('border-top-width', '1px')
  await expect(chipBox).toHaveCSS('border-top-color', 'rgb(92, 92, 87)')
  await expect(chipBox).toHaveCSS('background-color', 'rgb(255, 255, 255)')
  expect((await chipBox.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(36)
  const clearBox = await actorChip.boundingBox()
  expect(clearBox?.width).toBe(24)
  expect(clearBox?.height).toBe(24)
  await context.close()
})

test('không cuộn ngang ở 390, 1024, 1440 px với bộ lọc đã chọn và popover mở', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'MANAGER', PHONE)
  await mockAudit(page, () => ({ json: pageOf(ENTRIES, 'c1') }))
  await page.goto(
    `/nhat-ky?loai-tac-nhan=USER&tac-nhan=7&ten-tac-nhan=${'ten-dang-nhap-rat-dai-'.repeat(5)}&loai-doi-tuong=User&doi-tuong=12&ma-doi-tuong=e2e-doi-mat-khau&tu=2026-11-10&den=2026-11-15`,
  )
  for (const width of [390, 1024, 1440]) {
    await page.setViewportSize({ width, height: 844 })
    await expect(bodyRows(page)).toHaveCount(3)
    expect(await horizontalOverflow(page), `cuộn ngang ở ${width}px`).toBe(0)
  }
  await clearChip(page, audit.filters.time, '10/11/2026 – 15/11/2026').click()
  for (const width of [390, 1024, 1440]) {
    await page.setViewportSize({ width, height: 844 })
    await chip(page, audit.filters.time).click()
    await expect(page.getByRole('dialog', { name: audit.filters.time })).toBeVisible()
    expect(await horizontalOverflow(page), `cuộn ngang khi mở popover ở ${width}px`).toBe(0)
    await page.keyboard.press('Escape')
  }
  await context.close()
})
