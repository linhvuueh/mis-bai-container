import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 7.1 phần B: D12 · API key (/quan-tri/api-key), mục cuối trang Quản trị. Điều độ cấp key
// `unity` (dải key một lần, sao chép), nút cấp của Unity chuyển `aria-disabled`, thu hồi qua hộp xác nhận
// (dòng chuyển "Đã thu hồi"), cấp lại được; key vừa cấp gọi GET /api/ext/v1/unity/ping: 200 trước khi thu
// hồi, 401 sau khi thu hồi. Vai trò khác không thấy mục "API key" và mở URL thì thấy X1.
//
// Chạy trên máy chủ thật, CSDL dev có thể đã có key `unity` từ lần chạy trước: test đầu thu hồi key đang
// hoạt động (nếu có) qua giao diện trước khi cấp. Test thu hồi cấp lại một key rồi thu hồi nốt, nên mỗi lần
// chạy để lại hai key `unity` đã thu hồi và không để lại key dùng được. Key, audit API_KEY_* không xóa được
// qua API (chưa có lệnh reset_e2e cho API key).
//
// Mỗi vai trò đăng nhập một lần (beforeAll), các test chạy nối tiếp và dùng lại key do test trước cấp.
// Chữ giao diện đọc từ file dịch.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { mainNav: string; screens: LabelMap; groups: { 'quan-tri': string } }
  x1: { forbidden: { heading: string } }
  admin: { subnav: string }
  apiKeys: {
    systems: LabelMap
    tableLabel: string
    status: LabelMap
    neverUsed: string
    empty: string
    issueLabel: string
    issueBlocked: string
    issued: { title: string; notice: string; copy: string; copied: string; hide: string }
    replayed: { title: string; message: string }
    loading: string
    revokeLabel: string
    revokeDialog: { title: string; question: string; confirm: string; keep: string }
  }
}
const apiKeys = common.apiKeys

type RoleKey = 'CUSTOMER' | 'GATE' | 'RTG_OPERATOR' | 'DISPATCHER_ADMIN' | 'MANAGER'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich' },
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
  RTG_OPERATOR: { username: 'e2e-rtg', home: '/cabin' },
}
const OTHER_ROLES: readonly RoleKey[] = ['MANAGER', 'CUSTOMER', 'GATE', 'RTG_OPERATOR']

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const LIST_URL = /\/quan-tri\/api-key$/
const PING_URL = '/api/ext/v1/unity/ping'
const UNITY = apiKeys.systems.unity

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

/** Key `unity` do test cấp: chuỗi key và prefix, dùng lại ở test sau. */
let issued: { key: string; prefix: string } | undefined

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function openAs(browser: Browser, role: RoleKey, options: { permissions?: string[] } = {}) {
  const saved = cookies.get(role)
  expect(saved, `chưa có phiên của ${role}`).toBeDefined()
  const context = await browser.newContext({
    viewport: DESKTOP,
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
const subnav = (page: Page) => page.getByRole('navigation', { name: common.admin.subnav })
const table = (page: Page) => page.getByRole('region', { name: apiKeys.tableLabel })
const rowOf = (page: Page, prefix: string) => table(page).locator('tbody tr').filter({ hasText: `${prefix}…` })
const issueButton = (page: Page) =>
  page.getByRole('button', { name: fill(apiKeys.issueLabel, { system: UNITY }), exact: true })
const revokeButton = (page: Page, prefix: string) =>
  page.getByRole('button', { name: fill(apiKeys.revokeLabel, { prefix, system: UNITY }), exact: true })
const dialog = (page: Page) => page.getByRole('dialog', { name: apiKeys.revokeDialog.title })
const banner = (page: Page) => page.locator('[data-slot=banner]')
const secret = (page: Page) => page.locator('[data-slot=api-key-secret]')

function isApiKeysUrl(url: URL): boolean {
  return url.pathname.startsWith('/api/api-keys')
}

/** Chặn mọi request API key khớp `match` (không tới máy chủ) và ghi lại; trả danh sách đã ghi. */
async function recordApiKeyRequests(page: Page, match: (request: Request) => boolean): Promise<string[]> {
  const seen: string[] = []
  await page.route(isApiKeysUrl, (route) => {
    if (!match(route.request())) return route.continue()
    seen.push(`${route.request().method()} ${route.request().url()}`)
    return route.abort()
  })
  return seen
}

/** Chờ hai khung hình: handler của lần bấm đã chạy và request (nếu có) đã được phát. */
async function settle(page: Page) {
  await page.evaluate('new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))')
}

/** Chờ danh sách tải xong (không còn skeleton hay aria-busy) trước khi đọc trạng thái nút. */
async function waitForList(page: Page) {
  await expect(page.getByText(apiKeys.loading, { exact: true })).toHaveCount(0)
  await expect(table(page).or(page.getByText(apiKeys.empty, { exact: true }))).toBeVisible()
  await expect(page.locator('[data-slot=data-table][aria-busy]')).toHaveCount(0)
}

/** Mở D12 từ subnav Quản trị (mục cuối "API key"). */
async function openFromSubnav(page: Page) {
  await page.goto('/quan-tri')
  const items = subnav(page).getByRole('link')
  await expect(items.last()).toHaveText(common.shell.screens['api-key'])
  await items.last().click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(heading(page)).toHaveText(common.shell.screens['api-key'])
}

/** Thu hồi key `prefix` qua hộp xác nhận; chờ dòng chuyển "Đã thu hồi". */
async function revokeViaDialog(page: Page, prefix: string) {
  await revokeButton(page, prefix).click()
  await expect(dialog(page)).toBeVisible()
  await expect(dialog(page)).toContainText(fill(apiKeys.revokeDialog.question, { prefix, system: UNITY }))
  await dialog(page).getByRole('button', { name: apiKeys.revokeDialog.confirm, exact: true }).click()
  await expect(dialog(page)).toHaveCount(0)
  await expect(rowOf(page, prefix)).toContainText(apiKeys.status.REVOKED)
}

/** Cấp key `unity` qua giao diện; trả chuỗi key và prefix đọc từ dải key mới. */
async function issueUnity(page: Page): Promise<{ key: string; prefix: string }> {
  await expect(issueButton(page)).not.toHaveAttribute('aria-disabled', 'true')
  await issueButton(page).click()
  await expect(banner(page)).toContainText(fill(apiKeys.issued.title, { system: UNITY }))
  await expect(banner(page)).toContainText(fill(apiKeys.issued.notice, { system: UNITY }))
  const key = ((await secret(page).textContent()) ?? '').trim()
  expect(key).toMatch(/^mis_[A-Za-z0-9_-]{40,}$/)
  return { key, prefix: key.slice(0, 12) }
}

test.beforeAll(async ({ browser }) => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
  for (const role of Object.keys(SESSIONS) as RoleKey[]) {
    const context = await browser.newContext({ viewport: DESKTOP })
    const page = await context.newPage()
    await login(page, SESSIONS[role].username, PASSWORD, role)
    await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
    if (role === 'GATE') await selectGateLane(context)
    cookies.set(role, (await context.storageState()).cookies)
    await context.close()
  }
})

test('Điều độ cấp key unity: dải key một lần, sao chép; nút cấp Unity chuyển aria-disabled kèm "Thu hồi key hiện tại trước"; ping 200', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { permissions: ['clipboard-read', 'clipboard-write'] })
  await openFromSubnav(page)
  await waitForList(page)

  // Lần chạy trước để lại key unity đang hoạt động: thu hồi trước khi cấp.
  if ((await issueButton(page).getAttribute('aria-disabled')) === 'true') {
    const activeRow = table(page).locator('tbody tr').filter({ hasText: UNITY }).filter({ hasText: apiKeys.status.ACTIVE })
    const prefix = ((await activeRow.locator('.mono-id').nth(1).textContent()) ?? '').replace('…', '').trim()
    await revokeViaDialog(page, prefix)
  }

  issued = await issueUnity(page)
  const row = rowOf(page, issued.prefix)
  await expect(row).toContainText(UNITY)
  await expect(row).toContainText(apiKeys.status.ACTIVE)
  await expect(row).toContainText(apiKeys.neverUsed)

  // Nút cấp Unity khóa (vẫn focus được), bấm không gọi API.
  await expect(issueButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(issueButton(page)).not.toHaveAttribute('disabled')
  await issueButton(page).focus()
  await expect(issueButton(page)).toBeFocused()
  await expect(page.getByText(apiKeys.issueBlocked, { exact: true }).first()).toBeVisible()
  const posts = await recordApiKeyRequests(page, (request) => request.method() === 'POST')
  // force: Playwright coi aria-disabled là không bấm được; người dùng vẫn bấm được.
  await issueButton(page).click({ force: true })
  await settle(page)
  expect(posts).toEqual([])
  await page.unrouteAll()

  // Sao chép.
  await banner(page).getByRole('button', { name: apiKeys.issued.copy, exact: true }).click()
  await expect(banner(page).getByRole('button', { name: apiKeys.issued.copied, exact: true })).toBeVisible()
  expect(await page.evaluate<string>('navigator.clipboard.readText()')).toBe(issued.key)

  // Key vừa cấp gọi được API ngoài.
  const ping = await page.request.get(PING_URL, { headers: { Authorization: `Bearer ${issued.key}` } })
  expect(ping.status()).toBe(200)
  expect(await ping.json()).toMatchObject({ scope: 'unity', key_prefix: issued.prefix })
  // Key unity gọi API của phạm vi khác: 403.
  const wrongScope = await page.request.get('/api/ext/v1/optimizer/ping', {
    headers: { Authorization: `Bearer ${issued.key}` },
  })
  expect(wrongScope.status()).toBe(403)
  expect(await wrongScope.json()).toMatchObject({ code: 'PERMISSION_DENIED' })

  // Rời màn (mục subnav khác) rồi quay lại: dải key không còn (key chỉ nằm trong state của màn).
  await subnav(page).getByRole('link', { name: common.shell.screens['tai-khoan'], exact: true }).click()
  await expect(heading(page)).toHaveText(common.shell.screens['tai-khoan'])
  await subnav(page).getByRole('link', { name: common.shell.screens['api-key'], exact: true }).click()
  await expect(page).toHaveURL(LIST_URL)
  await expect(rowOf(page, issued.prefix)).toBeVisible()
  await expect(secret(page)).toHaveCount(0)
  await expect(banner(page)).toHaveCount(0)
  await context.close()
})

test('thu hồi qua hộp xác nhận: dòng chuyển "Đã thu hồi"; key bị từ chối 401 ngay; cấp lại được', async ({ browser }) => {
  expect(issued, 'cần key do test trước cấp').toBeDefined()
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto('/quan-tri/api-key')
  await waitForList(page)

  // "Giữ nguyên" đóng hộp, không thu hồi.
  await revokeButton(page, issued!.prefix).click()
  await expect(dialog(page)).toContainText(UNITY)
  await dialog(page).getByRole('button', { name: apiKeys.revokeDialog.keep, exact: true }).click()
  await expect(dialog(page)).toHaveCount(0)
  await expect(rowOf(page, issued!.prefix)).toContainText(apiKeys.status.ACTIVE)

  await revokeViaDialog(page, issued!.prefix)
  await expect(issueButton(page)).not.toHaveAttribute('aria-disabled', 'true')

  const ping = await page.request.get(PING_URL, { headers: { Authorization: `Bearer ${issued!.key}` } })
  expect(ping.status()).toBe(401)
  expect(await ping.json()).toMatchObject({ code: 'NOT_AUTHENTICATED' })

  // Cấp lại, rồi thu hồi luôn để không để lại key dùng được trong CSDL dev.
  const again = await issueUnity(page)
  expect(again.key).not.toBe(issued!.key)
  // "Đã lưu, ẩn key": dải biến mất, focus về nút "Cấp key" của Unity.
  await banner(page).getByRole('button', { name: apiKeys.issued.hide, exact: true }).click()
  await expect(secret(page)).toHaveCount(0)
  await expect(issueButton(page)).toBeFocused()
  await revokeViaDialog(page, again.prefix)
  await context.close()
})

test('cấp key lỗi 503 rồi bấm lại: gửi lại cùng Idempotency-Key; phản hồi phát lại (key: null) hiện cảnh báo, không có key, không có "Sao chép"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto('/quan-tri/api-key')
  await waitForList(page)
  await expect(issueButton(page)).not.toHaveAttribute('aria-disabled', 'true')

  // POST /api/api-keys giả: lần đầu 503, lần hai trả phản hồi đã lưu không có key. GET vẫn tới máy chủ thật
  // (unity không có key đang hoạt động sau test trước, nên màn không tự chuyển sang cảnh báo sau lỗi 503).
  const idempotencyKeys: string[] = []
  const prefix = 'mis_RePlAy01'
  await page.route(isApiKeysUrl, async (route) => {
    const request = route.request()
    if (request.method() !== 'POST' || new URL(request.url()).pathname !== '/api/api-keys') return route.continue()
    idempotencyKeys.push((await request.headerValue('Idempotency-Key')) ?? '')
    if (idempotencyKeys.length === 1) {
      return route.fulfill({ status: 503, json: { code: 'SERVICE_UNAVAILABLE', message: 'Máy chủ đang bận.', fields: {} } })
    }
    return route.fulfill({
      status: 201,
      json: {
        id: 990701,
        scope: 'unity',
        prefix,
        created_at: '2026-12-06T03:00:00Z',
        created_by: { id: 1, username: SESSIONS.DISPATCHER_ADMIN.username },
        last_used_at: null,
        revoked_at: null,
        status: 'ACTIVE',
        key: null,
        replayed: true,
      },
    })
  })

  await issueButton(page).click()
  await expect(page.getByRole('alert').filter({ hasText: 'Máy chủ đang bận.' })).toBeVisible()
  await issueButton(page).click()
  await expect.poll(() => idempotencyKeys.length).toBe(2)
  expect(idempotencyKeys[0]).not.toBe('')
  expect(idempotencyKeys[1]).toBe(idempotencyKeys[0])

  const warning = page.locator('[data-slot=banner][data-variant=warning]')
  await expect(warning).toContainText(fill(apiKeys.replayed.title, { system: UNITY }))
  await expect(warning).toContainText(fill(apiKeys.replayed.message, { prefix }))
  await expect(secret(page)).toHaveCount(0)
  await expect(page.getByRole('button', { name: apiKeys.issued.copy, exact: true })).toHaveCount(0)
  await page.unrouteAll()
  await context.close()
})

test('vai trò khác: không có mục "API key", mở /quan-tri/api-key thấy X1, không gọi API key; API thật 403', async ({
  browser,
}) => {
  for (const role of OTHER_ROLES) {
    const { context, page } = await openAs(browser, role)
    const seen = await recordApiKeyRequests(page, () => true)
    if (role === 'MANAGER') {
      await page.goto('/quan-tri')
      await expect(subnav(page).getByRole('link', { name: common.shell.screens['api-key'], exact: true })).toHaveCount(0)
    }
    await page.goto('/quan-tri/api-key')
    await expect(heading(page), role).toHaveText(common.x1.forbidden.heading)
    await expect(table(page)).toHaveCount(0)
    await settle(page)
    expect(seen, role).toEqual([])
    await page.unrouteAll()
    expect((await page.request.get('/api/api-keys')).status(), role).toBe(403)
    await context.close()
  }
})
