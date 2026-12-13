import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page, type Request } from '@playwright/test'

import { E2E_GATE_LANE, selectGateLane } from './gate-lane.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 3.5 phần B: G6 · Import cờ hải quan của GATE (/import-co-hai-quan), màn đầu và nav
// của GATE theo độ rộng, loại "Cờ hải quan" ở D8.
//
// - Mọi API import đi qua API giả (page.route): GET /api/imports/kinds, GET /api/imports/templates/
//   CUSTOMS_STATUS, POST /api/imports, GET /api/imports/{id}, POST /api/imports/{id}/commit, GET
//   /api/imports/{id}/errors. Không có lần import nào tới máy chủ. Nhưng file này vẫn ghi vào CSDL
//   dev: mỗi lần đăng nhập thật (GATE hai lần; Điều độ/Quản trị, Quản lý, Khách hàng mỗi vai trò một
//   lần) tạo phiên và cập nhật lần đăng nhập cuối của tài khoản e2e.
// - GATE đăng nhập thật ở 1280×800 (máy tính: vào G6) và ở 390×844 (điện thoại: chọn làn rồi vào G1,
//   story 5.1 phần B). Điều độ/Quản trị (D8), Quản lý và Khách hàng đăng nhập thật để kiểm quyền.
//
// Các test chạy nối tiếp; mỗi vai trò đăng nhập một lần (`sessionOf`), trừ hai test màn đầu của GATE.
// Chữ giao diện đọc từ file dịch; câu của máy chủ (mis/gate/imports.py, mis/common/imports) ghi thẳng ở
// đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  app: { documentTitle: string }
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { screens: LabelMap; mainNav: string; fieldMenu: { nav: string; open: string; withCount: string } }
  x1: { forbidden: { heading: string }; backTo: string }
  gateLane: { submit: string }
  imports: {
    kind: string
    runKind: string
    template: string
    file: string
    wrongTemplate: string
    wrongExtension: string
    submit: string
    retry: string
    committing: string
    totals: string
    commit: string
    downloadErrors: string
    filter: { errors: string }
    tableLabel: string
    committed: string
    viewContainers: string
    viewLookup: string
    importAnother: string
    notFound: string
    chooseAnother: string
    next: string
    toast: string
    customs: { label: string; templateName: string }
  }
}
const screens = common.shell.screens
const im = common.imports

type RoleKey = 'GATE' | 'DISPATCHER_ADMIN' | 'MANAGER' | 'CUSTOMER'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  // Đăng nhập ở cỡ máy tính (WIDE): GATE vào G6.
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich' },
}

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const WIDE = { width: 1280, height: 800 }
const PHONE = { width: 390, height: 844 }
const G6 = '/import-co-hai-quan'
const KIND = 'CUSTOMS_STATUS'
/** Nhãn loại và câu sai mẫu của máy chủ (mis/gate/imports.py: LABEL, TEMPLATE_NAME). */
const KIND_LABEL = 'Cờ hải quan'
const MISMATCH = 'File không đúng mẫu cờ hải quan. Tải file mẫu.'
const NO_OPEN_VISIT = 'Container không có lượt đang mở.'
const HEADER = ['Số container', 'Cờ hải quan']
const TEMPLATE_FILE = 'mau-import-customs-status.xlsx'

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Phiên, tiện ích
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function signIn(page: Page, role: RoleKey) {
  await page.goto(loginPath(role))
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(SESSIONS[role].username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
}

async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: WIDE })
  const page = await context.newPage()
  await signIn(page, role)
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
  // Phiên GATE mang sẵn làn (e2e/gate-lane.ts): mở ở khung hẹp thì không bị chuyển về /chon-lan.
  if (role === 'GATE') await selectGateLane(context)
  const state = (await context.storageState()).cookies
  cookies.set(role, state)
  await context.close()
  return state
}

async function openAs(browser: Browser, role: RoleKey, viewport = WIDE) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport, storageState: { cookies: saved, origins: [] } })
  return { context, page: await context.newPage() }
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const fieldNav = (page: Page) => page.getByRole('navigation', { name: common.shell.fieldMenu.nav })
const button = (scope: Page | Locator, name: string) => scope.getByRole('button', { name, exact: true })
const fileInput = (page: Page) => page.getByLabel(im.file, { exact: true })
const kindLine = (page: Page) => page.locator('[data-slot=fixed-kind]')
const table = (page: Page) => page.getByRole('region', { name: im.tableLabel })
const bodyRows = (page: Page) => table(page).locator('tbody tr')
const banner = (page: Page, variant: 'blocked' | 'success' | 'warning') => page.locator(`[data-slot=banner][data-variant=${variant}]`)
const totals = (page: Page) => page.locator('[data-slot=totals]')
const toast = (page: Page, text: string) => page.locator('[data-slot=toast]').filter({ hasText: text })

function totalsText(valid: number, errors: number) {
  return fill(im.totals, { valid, errors })
}

function csv(rows: readonly (readonly string[])[]): Buffer {
  return Buffer.from(rows.map((row) => row.join(',')).join('\r\n') + '\r\n', 'utf8')
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&')
}

/** Request tới API import (mọi đường dẫn dưới `/api/imports`). */
function isImportsApi(request: Request): boolean {
  return new URL(request.url()).pathname.startsWith('/api/imports')
}

// ---------------------------------------------------------------------------------------
// API import giả
// ---------------------------------------------------------------------------------------

interface RowJson {
  row: number
  status: 'VALID' | 'ERROR'
  action: 'CREATE' | 'UPDATE' | 'UNCHANGED' | null
  values: Record<string, unknown>
  errors: { field: string | null; code: string; message: string }[]
}

type Phase = 'VALIDATING' | 'VALIDATED' | 'COMMITTING' | 'COMMITTED' | 'FAILED'

interface ImportJson {
  id: number
  kind: string
  kind_label: string
  file_name: string
  phase: Phase
  created_at: string
  progress_done: number
  progress_total: number | null
  validation: { total: number; valid: number; errors: number; create: number; update: number; unchanged: number } | null
  commit: { total: number; create: number; update: number; unchanged: number; skipped: number } | null
  can_commit: boolean
  error: { code: string; message: string } | null
  rows: RowJson[]
  commit_rows: RowJson[]
}

const COLUMNS = [
  { field: 'number', header: HEADER[0], required: true },
  { field: 'customs_status', header: HEADER[1], required: true },
]

/** Số container hợp lệ thứ `n` (giá trị hiển thị, máy chủ đã kiểm). */
function numberOf(n: number): string {
  return `TCXU${String(100000 + n).padStart(6, '0')}0`
}

function validRow(row: number, action: RowJson['action'] = 'UPDATE'): RowJson {
  return { row, status: 'VALID', action, values: { number: numberOf(row), customs_status: 'CLEARED' }, errors: [] }
}

function errorRow(row: number): RowJson {
  return {
    row,
    status: 'ERROR',
    action: null,
    values: { number: numberOf(row), customs_status: 'CLEARED' },
    errors: [{ field: 'number', code: 'VALIDATION_ERROR', message: NO_OPEN_VISIT }],
  }
}

/** 118 dòng hợp lệ (dòng 2–119) và 2 dòng lỗi (dòng 120, 121). */
function fileRows(): RowJson[] {
  return [...Array.from({ length: 118 }, (_, index) => validRow(index + 2)), errorRow(120), errorRow(121)]
}

function importJson(id: number, rows: RowJson[], extra: Partial<ImportJson> = {}): ImportJson {
  const valid = rows.filter((row) => row.status === 'VALID')
  const count = (action: RowJson['action']) => valid.filter((row) => row.action === action).length
  return {
    id,
    kind: KIND,
    kind_label: KIND_LABEL,
    file_name: 'co-hai-quan.csv',
    phase: 'VALIDATED',
    created_at: '2026-11-28T03:00:00Z',
    progress_done: rows.length,
    progress_total: rows.length,
    validation: {
      total: rows.length,
      valid: valid.length,
      errors: rows.length - valid.length,
      create: count('CREATE'),
      update: count('UPDATE'),
      unchanged: count('UNCHANGED'),
    },
    commit: null,
    can_commit: valid.length > 0,
    error: null,
    rows,
    commit_rows: [],
    ...extra,
  }
}

/** Phần tóm tắt (không có dòng) của một lần import: câu trả lời 202 của POST /api/imports và commit. */
function summaryJson(json: ImportJson) {
  const summary: Partial<ImportJson> = { ...json }
  delete summary.rows
  delete summary.commit_rows
  return summary
}

/** GET /api/imports/kinds giả (GATE chỉ thấy loại cờ hải quan) và file mẫu giả. */
async function mockKinds(page: Page, kinds = [{ kind: KIND, label: KIND_LABEL, columns: COLUMNS }]) {
  await page.route(
    (url) => url.pathname === '/api/imports/kinds',
    (route) => route.fulfill({ json: { items: kinds } }),
  )
  await page.route(
    (url) => url.pathname.startsWith('/api/imports/templates/'),
    (route) =>
      route.fulfill({
        status: 200,
        headers: {
          'content-type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
          'content-disposition': `attachment; filename="${TEMPLATE_FILE}"`,
        },
        body: Buffer.from('PK'),
      }),
  )
}

/** GET /api/imports/{id} giả: `respond` nhận số lần gọi (từ 1). */
async function mockImport(page: Page, id: number, respond: (call: number) => { status?: number; json: unknown }) {
  let calls = 0
  await page.route(
    (url) => url.pathname === `/api/imports/${id}`,
    (route) => {
      if (route.request().method() !== 'GET') return route.fallback()
      calls += 1
      const answer = respond(calls)
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
}

/** POST /api/imports/{id}/commit giả (202); trả danh sách Idempotency-Key đã nhận. */
async function mockCommit(page: Page, id: number, onCommit: () => void, json: ImportJson): Promise<string[]> {
  const keys: string[] = []
  await page.route(
    (url) => url.pathname === `/api/imports/${id}/commit`,
    (route) => {
      keys.push(route.request().headers()['idempotency-key'])
      onCommit()
      return route.fulfill({ status: 202, json: summaryJson(json) })
    },
  )
  return keys
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Màn đầu và nav của GATE
// ---------------------------------------------------------------------------------------

test('màn đầu máy tính: GATE đăng nhập ở 1280×800, không có next → /import-co-hai-quan; nav-pill "Import cờ hải quan" đứng đầu và đang chọn; dòng loại "Cờ hải quan" + "Tải file mẫu", không có ô chọn loại', async ({
  browser,
}) => {
  const context = await browser.newContext({ viewport: WIDE })
  const page = await context.newPage()
  await mockKinds(page)
  await signIn(page, 'GATE')

  await expect(page).toHaveURL(new RegExp(`${G6}$`))
  await expect(heading(page)).toHaveText(screens['import-co-hai-quan'])
  await expect(heading(page)).toBeFocused()
  await expect(page).toHaveTitle(fill(common.app.documentTitle, { page: screens['import-co-hai-quan'] }))
  const pills = mainNav(page).getByRole('link')
  await expect(pills).toHaveText([screens['import-co-hai-quan'], /^Chờ duyệt/, screens['da-xu-ly'], screens['tra-cuu-container']])
  await expect(pills.first()).toHaveAttribute('aria-current', 'page')
  for (const index of [1, 2, 3]) await expect(pills.nth(index)).not.toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })).toHaveCount(0)

  // Loại cố định: không có ô chọn loại, chỉ một dòng ghi loại kèm nút tải file mẫu.
  await expect(page.getByLabel(im.kind, { exact: true })).toHaveCount(0)
  await expect(kindLine(page)).toContainText(fill(im.runKind, { label: im.customs.label }))
  const download = page.waitForEvent('download')
  await button(kindLine(page), im.template).click()
  expect((await download).suggestedFilename()).toBe(TEMPLATE_FILE)

  // Trang gốc cũng vào G6 ở cỡ này.
  await page.goto('/')
  await expect(page).toHaveURL(new RegExp(`${G6}$`))
  // Máy tính không đòi làn; phiên lưu lại vẫn chọn làn để test sau mở ở điện thoại vào thẳng màn.
  await selectGateLane(context)
  cookies.set('GATE', (await context.storageState()).cookies)
  await context.close()
})

test('màn đầu điện thoại: GATE đăng nhập ở 390×844 → /chon-lan, chọn làn IN → /vao-cong; header "Vào cổng · Chờ duyệt · Đã xử lý · Container", không có mục Import; mở /import-co-hai-quan vẫn xem được trong khung hiện trường', async ({
  browser,
}) => {
  const context = await browser.newContext({ viewport: PHONE })
  const page = await context.newPage()
  await signIn(page, 'GATE')

  // Chưa có làn: trang chọn làn trước (story 5.1 phần B).
  await expect(page).toHaveURL(/\/chon-lan$/)
  await page.getByRole('radio', { name: E2E_GATE_LANE.label, exact: true }).check()
  await page.getByRole('button', { name: common.gateLane.submit, exact: true }).click()
  // Làn e2e là làn IN: màn đầu là G2 · Vào cổng (story 5.4 phần B).
  await expect(page).toHaveURL(/\/vao-cong$/)
  await expect(heading(page)).toHaveText(screens['vao-cong'])
  await expect(fieldNav(page).getByRole('link')).toHaveText([
    screens['vao-cong'],
    /^Chờ duyệt/,
    screens['da-xu-ly'],
    screens['tra-cuu-container'],
  ])
  await expect(page.getByRole('link', { name: screens['import-co-hai-quan'] })).toHaveCount(0)

  // Mở thẳng URL: không chặn, khung hiện trường (nút "Cài đặt"), vẫn không có mục Import.
  await mockKinds(page)
  await page.goto(G6)
  await expect(heading(page)).toHaveText(screens['import-co-hai-quan'])
  await expect(page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })).toBeVisible()
  await expect(mainNav(page)).toHaveCount(0)
  await expect(fieldNav(page).getByRole('link')).toHaveCount(4)
  await expect(kindLine(page)).toContainText(fill(im.runKind, { label: im.customs.label }))
  await context.close()
})

test('next hợp lệ: GATE đã đăng nhập mở /dang-nhap?next=/da-xu-ly ở 1280×800 → /da-xu-ly như cũ', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'GATE')
  await page.goto(`/dang-nhap?next=${encodeURIComponent('/da-xu-ly')}`)
  await expect(page).toHaveURL(/\/da-xu-ly$/)
  await expect(heading(page)).toHaveText(screens['da-xu-ly'])
  // `next` không xem được (D8) thì bỏ, về màn đầu theo độ rộng.
  await page.goto(`/dang-nhap?next=${encodeURIComponent('/quan-tri/import')}`)
  await expect(page).toHaveURL(new RegExp(`${G6}$`))
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Luồng G6 (API giả)
// ---------------------------------------------------------------------------------------

test('file hợp lệ: gửi đúng loại CUSTOMS_STATUS, URL không có loai; "118 dòng hợp lệ · 2 dòng lỗi", "Nhập 118 dòng hợp lệ", "Tải danh sách lỗi"; lọc dòng lỗi giữ trên URL của G6', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  const id = 990201
  await mockKinds(page)
  const uploads: Request[] = []
  await page.route(
    (url) => url.pathname === '/api/imports',
    (route) => {
      if (route.request().method() !== 'POST') return route.fallback()
      uploads.push(route.request())
      return route.fulfill({ status: 202, json: summaryJson(importJson(id, [], { phase: 'VALIDATING', validation: null })) })
    },
  )
  await mockImport(page, id, () => ({ json: importJson(id, fileRows()) }))
  await page.route(
    (url) => url.pathname === `/api/imports/${id}/errors`,
    (route) =>
      route.fulfill({
        headers: { 'content-disposition': `attachment; filename="loi-import-${id}.xlsx"` },
        contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        body: Buffer.from('PK'),
      }),
  )
  await page.goto(G6)

  await fileInput(page).setInputFiles({
    name: 'co-hai-quan.csv',
    mimeType: 'text/csv',
    buffer: csv([HEADER, [numberOf(2), 'Đủ']]),
  })
  await button(page, im.submit).click()
  await expect(page).toHaveURL(new RegExp(`${G6}\\?lan=${id}$`))
  expect(uploads).toHaveLength(1)
  // multipart/form-data: phần `kind` mang đúng loại cố định của G6.
  const body = uploads[0].postDataBuffer()?.toString('utf8') ?? ''
  expect(body).toMatch(/name="kind"\r?\n\r?\nCUSTOMS_STATUS\r?\n/)

  await expect(totals(page)).toHaveText(totalsText(118, 2))
  await expect(button(page, fill(im.commit, { n: 118 }))).toBeVisible()
  await expect(page.getByText(fill(im.runKind, { label: KIND_LABEL }), { exact: true })).toBeVisible()
  await expect(bodyRows(page)).toHaveCount(100)
  const download = page.waitForEvent('download')
  await button(page, im.downloadErrors).click()
  expect((await download).suggestedFilename()).toBe(`loi-import-${id}.xlsx`)

  await button(page, im.filter.errors).click()
  await expect(page).toHaveURL(new RegExp(`${G6}\\?lan=${id}&loc=loi$`))
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(bodyRows(page).first()).toContainText(NO_OPEN_VISIT)
  await context.close()
})

test('sai đuôi ở máy: câu "File không đúng mẫu cờ hải quan. Tải file mẫu." + "Chỉ nhận file .xlsx hoặc .csv.", không gửi POST /api/imports', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  await mockKinds(page)
  const posts: string[] = []
  page.on('request', (request) => {
    if (isImportsApi(request) && request.method() === 'POST') posts.push(request.url())
  })
  await page.goto(G6)
  await fileInput(page).setInputFiles({ name: 'co-hai-quan.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF') })
  // Câu kiểm ở máy trùng câu của máy chủ.
  expect(fill(im.wrongTemplate, { label: im.customs.templateName })).toBe(MISMATCH)
  const errors = page.locator(`[id="${await fileInput(page).getAttribute('id')}-loi"] p`)
  await expect(errors).toHaveText([MISMATCH, im.wrongExtension])
  await button(page, im.submit).click()
  await expect(fileInput(page)).toBeFocused()
  expect(posts).toEqual([])
  await context.close()
})

test('sai mẫu: 422 IMPORT_TEMPLATE_MISMATCH → câu máy chủ "File không đúng mẫu cờ hải quan. Tải file mẫu." + "Tải file mẫu"; giữ ở bước chọn file', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  await mockKinds(page)
  await page.route(
    (url) => url.pathname === '/api/imports',
    (route) =>
      route.request().method() === 'POST'
        ? route.fulfill({
            status: 422,
            json: { code: 'IMPORT_TEMPLATE_MISMATCH', message: MISMATCH, fields: { file: ['Thiếu cột: Cờ hải quan.'] } },
          })
        : route.fallback(),
  )
  await page.goto(G6)
  await fileInput(page).setInputFiles({ name: 'thieu-cot.csv', mimeType: 'text/csv', buffer: csv([[HEADER[0]], [numberOf(2)]]) })
  await button(page, im.submit).click()

  const blocked = banner(page, 'blocked')
  await expect(blocked).toHaveAttribute('role', 'alert')
  await expect(blocked.locator('.banner-title')).toHaveText(MISMATCH)
  await expect(blocked.locator('li')).toHaveText(['Thiếu cột: Cờ hải quan.'])
  await expect(blocked).toBeFocused()
  const download = page.waitForEvent('download')
  await button(blocked, im.template).click()
  expect((await download).suggestedFilename()).toBe(TEMPLATE_FILE)
  await expect(page).toHaveURL(new RegExp(`${G6}$`))
  await expect(fileInput(page)).toHaveCount(1)
  await context.close()
})

test('lỗi giữa chừng: FAILED IMPORT_ABORTED kèm câu dòng dừng và số dòng đã ghi → câu máy chủ + "Thử lại"; bấm thì gửi commit lại (Idempotency-Key) và theo dõi tiến độ', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  const id = 990202
  const rows = fileRows()
  const aborted = 'Import dừng ở dòng 102. Đã ghi 100 dòng; bấm "Thử lại" để ghi tiếp.'
  let committed = false
  await mockKinds(page)
  await mockImport(page, id, () =>
    committed
      ? { json: importJson(id, rows, { phase: 'COMMITTING', progress_done: 100, progress_total: 118, can_commit: false }) }
      : { json: importJson(id, rows, { phase: 'FAILED', error: { code: 'IMPORT_ABORTED', message: aborted } }) },
  )
  const keys = await mockCommit(
    page,
    id,
    () => {
      committed = true
    },
    importJson(id, rows, { phase: 'COMMITTING', can_commit: false }),
  )
  await page.goto(`${G6}?lan=${id}`)

  const blocked = banner(page, 'blocked')
  await expect(blocked).toHaveText(new RegExp(`^${escapeRegExp(aborted)}`))
  await expect(totals(page)).toHaveText(totalsText(118, 2))
  await expect(bodyRows(page)).toHaveCount(100)
  await button(blocked, im.retry).click()

  await expect(page.getByRole('status').filter({ hasText: fill(im.committing, { n: 118 }) })).toBeVisible()
  const bar = page.getByRole('progressbar')
  await expect(bar).toHaveAttribute('aria-valuenow', '100')
  await expect(bar).toHaveAttribute('aria-valuemax', '118')
  expect(keys).toHaveLength(1)
  expect(keys[0]).toMatch(/^[0-9a-f-]{36}$/)
  await expect(banner(page, 'blocked')).toHaveCount(0)
  await context.close()
})

test('nhập xong: "Nhập 118 dòng hợp lệ" → COMMITTING → COMMITTED; dải kết quả, toast, link "Tra cứu container" mở G5; "Import file khác" về G6 không có loai', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  const id = 990203
  const rows = fileRows()
  let committed = false
  // Số lần đọc sau khi commit đã gửi: lần đầu (đọc lại ngay sau 202) là COMMITTING, các lần poll sau
  // là COMMITTED.
  let readsAfterCommit = 0
  await mockKinds(page)
  await mockImport(page, id, () => {
    if (!committed) return { json: importJson(id, rows) }
    readsAfterCommit += 1
    if (readsAfterCommit === 1) {
      return { json: importJson(id, rows, { phase: 'COMMITTING', progress_done: 0, progress_total: 118, can_commit: false }) }
    }
    return {
      json: importJson(id, rows, {
        phase: 'COMMITTED',
        can_commit: false,
        commit: { total: 118, create: 0, update: 110, unchanged: 8, skipped: 0 },
        commit_rows: rows.filter((row) => row.status === 'VALID'),
      }),
    }
  })
  const keys = await mockCommit(
    page,
    id,
    () => {
      committed = true
    },
    importJson(id, rows, { phase: 'COMMITTING', can_commit: false }),
  )
  await page.goto(`${G6}?lan=${id}`)
  await expect(totals(page)).toHaveText(totalsText(118, 2))
  await button(page, fill(im.commit, { n: 118 })).click()

  const success = banner(page, 'success')
  await expect(success).toContainText(fill(im.committed, { n: 118, create: 0, update: 110, unchanged: 8 }), { timeout: 15_000 })
  await expect(toast(page, fill(im.toast, { n: 118, file: 'co-hai-quan.csv' }))).toBeVisible()
  expect(keys).toHaveLength(1)
  // D8 có "Xem container" (D7); G6 của GATE dẫn sang G5.
  await expect(page.getByRole('link', { name: im.viewContainers, exact: true })).toHaveCount(0)
  await expect(page.getByRole('link', { name: im.importAnother, exact: true })).toHaveAttribute('href', G6)
  const lookup = page.getByRole('link', { name: im.viewLookup, exact: true })
  await expect(lookup).toHaveAttribute('href', '/tra-cuu-container')
  await lookup.click()
  await expect(page).toHaveURL(/\/tra-cuu-container$/)
  await expect(heading(page)).toHaveText(screens['tra-cuu-container'])
  await context.close()
})

test('lan không có: 404 → "Không tìm thấy lần import này." + "Chọn file khác" về đúng /import-co-hai-quan (không loai), ô chọn file hiện', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  const id = 990205
  await mockKinds(page)
  await mockImport(page, id, () => ({ status: 404, json: { code: 'NOT_FOUND', message: 'Không tìm thấy dữ liệu yêu cầu.', fields: {} } }))
  await page.goto(`${G6}?lan=${id}`)

  const blocked = banner(page, 'blocked')
  await expect(blocked.locator('.banner-title')).toHaveText(im.notFound)
  await button(blocked, im.chooseAnother).click()
  await expect(page).toHaveURL(new RegExp(`${G6}$`))
  await expect(fileInput(page)).toBeVisible()
  await expect(kindLine(page)).toContainText(fill(im.runKind, { label: im.customs.label }))
  await context.close()
})

test('phân trang: 250 dòng, 100 dòng một trang; "Trang sau" ghi `?lan=<id>&trang=2`, không có loai', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'GATE')
  const id = 990206
  const rows = Array.from({ length: 250 }, (_, index) => (index % 10 === 9 ? errorRow(index + 2) : validRow(index + 2)))
  await mockKinds(page)
  await mockImport(page, id, () => ({ json: importJson(id, rows) }))
  await page.goto(`${G6}?lan=${id}`)

  await expect(totals(page)).toHaveText(totalsText(225, 25))
  await expect(bodyRows(page)).toHaveCount(100)
  await button(page, im.next).click()
  await expect(page).toHaveURL(new RegExp(`${G6}\\?lan=${id}&trang=2$`))
  await expect(bodyRows(page)).toHaveCount(100)
  await expect(bodyRows(page).first().locator('td').first()).toHaveText('102')
  await context.close()
})

// ---------------------------------------------------------------------------------------
// D8, quyền
// ---------------------------------------------------------------------------------------

test('D8 loại mới: Điều độ/Quản trị nhập xong lần import "Cờ hải quan" → link "Xem container" tới /container', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const id = 990204
  const rows = [validRow(2), validRow(3)]
  await mockImport(page, id, () => ({
    json: importJson(id, rows, {
      phase: 'COMMITTED',
      can_commit: false,
      commit: { total: 2, create: 0, update: 2, unchanged: 0, skipped: 0 },
      commit_rows: rows,
    }),
  }))
  await page.goto(`/quan-tri/import?loai=${KIND}&lan=${id}`)
  await expect(banner(page, 'success')).toContainText(fill(im.committed, { n: 2, create: 0, update: 2, unchanged: 0 }))
  await expect(page.getByRole('link', { name: im.viewContainers, exact: true })).toHaveAttribute('href', '/container')
  await expect(page.getByRole('link', { name: im.viewLookup, exact: true })).toHaveCount(0)
  await expect(page.getByRole('link', { name: im.importAnother, exact: true })).toHaveAttribute(
    'href',
    `/quan-tri/import?loai=${KIND}`,
  )
  await context.close()
})

test('GATE vào D8: /quan-tri/import thấy X1, không gọi API import; link về màn đầu theo độ rộng (máy tính: Import cờ hải quan, điện thoại ở làn IN: Vào cổng)', async ({
  browser,
}) => {
  for (const [viewport, home, label] of [
    [WIDE, G6, screens['import-co-hai-quan']],
    [PHONE, '/vao-cong', screens['vao-cong']],
  ] as const) {
    const { context, page } = await openAs(browser, 'GATE', viewport)
    const seen: string[] = []
    page.on('request', (request) => {
      if (isImportsApi(request)) seen.push(request.url())
    })
    await page.goto('/quan-tri/import')
    await expect(heading(page)).toHaveText(common.x1.forbidden.heading)
    expect(seen, `${viewport.width}px`).toEqual([])
    await page.getByRole('link', { name: fill(common.x1.backTo, { page: label }), exact: true }).click()
    await expect(page, `${viewport.width}px`).toHaveURL(new RegExp(`${home}$`))
    await expect(heading(page)).toHaveText(label)
    await context.close()
  }
})

test('vai trò khác vào G6: Điều độ/Quản trị, Quản lý, Khách hàng mở /import-co-hai-quan thấy X1, không gọi API import', async ({
  browser,
}) => {
  for (const role of ['DISPATCHER_ADMIN', 'MANAGER', 'CUSTOMER'] as const) {
    const { context, page } = await openAs(browser, role)
    const seen: string[] = []
    page.on('request', (request) => {
      if (isImportsApi(request)) seen.push(request.url())
    })
    await page.goto(G6)
    await expect(heading(page), role).toHaveText(common.x1.forbidden.heading)
    await expect(page.getByRole('link', { name: screens['import-co-hai-quan'], exact: true }), role).toHaveCount(0)
    expect(seen, role).toEqual([])
    await context.close()
  }
})
