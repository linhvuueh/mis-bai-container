import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page, type Request } from '@playwright/test'

// I/O Matrix story 2.10 phần C: D8 · Import (/quan-tri/import), lối vào từ D4.
//
// - Luồng thật đi tới máy chủ và worker-tasks thật (`scripts/check.sh e2e` bật và khởi động lại
//   worker-tasks trước Playwright): CSV một chuyến "E2E …" hợp lệ và một dòng Bến 3, xem trước, lọc,
//   tải file mẫu và danh sách lỗi, nhập, thấy chuyến ở D4, mở lại bằng URL không poll. API không xóa
//   được chuyến: `check.sh e2e` chạy `manage.py reset_e2e_vessel_visits` trước và sau Playwright.
// - Luồng thật import container (story 2.11 phần A): CSV hai container mã chủ `EZI` (một gắn chuyến
//   "E2E …" tạo qua API), xem trước, nhập, "Xem container" mở D7 và thấy hai số. API không xóa được
//   lượt container: `check.sh e2e` chạy `manage.py reset_e2e_containers` (trước
//   `reset_e2e_vessel_visits`) trước và sau Playwright.
// - Luồng thật import tồn bãi (story 2.11 phần B): CSV ba container mã chủ `EZY` vào vùng ô trống dành
//   riêng (`YARD_BLOCK`, `YARD_BAYS`), xem trước, nhập, "Xem tổng quan bãi" mở D1, D2 thấy container ở
//   đúng ô. `reset_e2e_containers` nhấc các container `EZYU…` khỏi bãi trước và sau Playwright.
// - Luồng thật import danh sách dỡ (story 6.1 phần B): từ D4 "Import danh sách dỡ" mở D8 với loại chọn
//   sẵn, CSV một container `EZI` của chuyến "E2E …" tạo qua API và một dòng sai chữ số kiểm tra, nhập,
//   "Xem tàu/chuyến" về D4 thấy "Số lệnh" của chuyến là 1. Kế hoạch, dòng danh sách và lệnh của chuyến
//   e2e do `reset_e2e_vessel_visits` và `reset_e2e_containers` dọn.
// - Các trạng thái còn lại (sai mẫu từ máy chủ, 0 dòng hợp lệ, đang nhập, nhập lỗi rồi thử lại, 409,
//   404, phân trang, bố cục) dùng lần import giả bằng page.route; loại import và GET /api/meta là
//   của máy chủ thật.
//
// Các test trong file chạy nối tiếp. Chữ giao diện đọc từ file dịch; câu của máy chủ
// (mis/common/imports/reader.py, mis/catalog/rules/vessel_visit.py) ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  app: { documentTitle: string }
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { mainNav: string; screens: LabelMap; groups: { 'quan-tri': string } }
  x1: { forbidden: { heading: string } }
  admin: { subnav: string }
  freshness: { refresh: string }
  errors: { server: string }
  vesselVisits: { tableLabel: string; import: string; importDischarge: string; importLoad: string; columns: LabelMap }
  containers: { stages: LabelMap; list: { tableLabel: string } }
  yardBlock: { headingBay: string }
  imports: {
    kind: string
    kindPlaceholder: string
    runKind: string
    kindUnknown: string
    template: string
    file: string
    noFile: string
    wrongTemplate: string
    wrongExtension: string
    tooLarge: string
    submit: string
    downloadError: string
    validating: string
    notFound: string
    chooseAnother: string
    retry: string
    committing: string
    progressLabel: string
    progressValue: string
    totals: string
    actionTotals: string
    noValidRows: string
    commit: string
    downloadErrors: string
    filter: { label: string; all: string; errors: string }
    tableLabel: string
    skippedTableLabel: string
    columns: LabelMap
    status: LabelMap
    action: LabelMap
    range: string
    next: string
    previous: string
    committed: string
    skipped: string
    viewVesselVisits: string
    viewContainers: string
    viewYard: string
    importAnother: string
    toast: string
  }
}
const screens = common.shell.screens
const im = common.imports

type RoleKey = 'DISPATCHER_ADMIN' | 'MANAGER'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
}

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const KIND = 'VESSEL_VISITS'
const KIND_LABEL = 'Tàu/chuyến'
/** Tiêu đề cột của mẫu tàu/chuyến (mis/operations/imports.py). */
const HEADER = ['Tên tàu', 'Số chuyến', 'Hãng tàu', 'Bến', 'ETA', 'ETB', 'ETD', 'Cut-off']
const BERTH_INVALID = 'Bến là 1 hoặc 2.'
const CONTAINER_KIND = 'CONTAINERS'
const CONTAINER_KIND_LABEL = 'Container'
const YARD_KIND = 'YARD_INVENTORY'
const YARD_KIND_LABEL = 'Tồn bãi ban đầu'
/** Loại cờ hải quan (mis/gate/imports.py, story 3.5): Điều độ/Quản trị cũng dùng được ở D8. */
const CUSTOMS_KIND_LABEL = 'Cờ hải quan'
/** Danh sách dỡ/xếp (mis/operations/vessel_list_imports.py, story 6.1): cùng cột với mẫu container. */
const DISCHARGE_KIND = 'DISCHARGE_LIST'
const DISCHARGE_KIND_LABEL = 'Danh sách dỡ'
const LOAD_KIND_LABEL = 'Danh sách xếp'
const LOAD_KIND = 'LOAD_LIST'
/** Câu sai chữ số kiểm tra của máy chủ (mis/containers/rules/iso6346.py). */
const CHECK_DIGIT_INVALID = 'Sai chữ số kiểm tra (ISO 6346). Kiểm lại từng ký tự của số container.'
/** Câu chuyến không có của máy chủ (mis/containers/imports.py `VESSEL_VISIT_NOT_FOUND`). */
const VISIT_NOT_FOUND = 'Không có chuyến {{name}} / {{voyage}} ở Tàu/chuyến.'
/** Tiêu đề cột của mẫu container (mis/containers/imports.py). */
const CONTAINER_HEADER = [
  'Số container',
  'Hướng hàng',
  'Loại hàng',
  'Lớp IMDG',
  'VGM (kg)',
  'Nhiệt độ cài đặt (°C)',
  'Số seal',
  'Tên tàu',
  'Số chuyến',
  'Cảng đích (POD)',
  'Hãng tàu',
]
/** Tiêu đề cột của mẫu tồn bãi (mis/yard/imports.py): Số container, Ô, rồi 10 cột còn lại của mẫu container. */
const YARD_HEADER = [CONTAINER_HEADER[0], 'Ô', ...CONTAINER_HEADER.slice(1)]
/**
 * Vùng ô trống dành riêng cho luồng thật tồn bãi: block H9 (khu nhập thường theo cấu hình mặc định),
 * bay 33–38. `seed_e2e_containers` chỉ đặt ở block xuất (F6, H6, F2, H2, F1, H1, F4, H4), test D9 chỉ
 * sửa F3 và H5; seed demo chỉ rải container ở H9 vào bay lẻ, nên bay 34, 36, 38 luôn trống. Test
 * chọn bay đầu tiên còn trống hẳn trong vùng này (đọc GET /api/yard/blocks/H9); `reset_e2e_containers`
 * nhấc các container `EZYU…` ra trước và sau Playwright, nên vùng trống lại cho lần chạy sau.
 */
const YARD_BLOCK = 'H9'
const YARD_BAYS = [38, 37, 36, 35, 34, 33]
/** Thời gian chờ worker-tasks thật kiểm hoặc ghi xong một lần import. */
const WORKER_TIMEOUT = 45_000

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Tiện ích
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&')
}

/** Giá trị chữ cái của ISO 6346 (A = 10, bỏ các bội của 11). */
function letterValue(letter: string): number {
  let value = 10
  for (let code = 'A'.charCodeAt(0); code < letter.charCodeAt(0); code += 1) {
    value += 1
    if (value % 11 === 0) value += 1
  }
  return value
}

/** Số container loại `U` của mã chủ `owner`, sê-ri 6 chữ số, đúng chữ số kiểm tra ISO 6346. */
function e2eNumber(owner: string, serial: number): string {
  const prefix = `${owner}U${String(serial).padStart(6, '0')}`
  const sum = [...prefix].reduce(
    (total, char, index) => total + (/\d/.test(char) ? Number(char) : letterValue(char)) * 2 ** index,
    0,
  )
  return `${prefix}${(sum % 11) % 10}`
}

/** Số container mã chủ `EZI` (lệnh dọn `reset_e2e_containers` xóa theo tiền tố "EZIU"). */
function eziNumber(serial: number): string {
  return e2eNumber('EZI', serial)
}

/** Số container mã chủ `EZY` của import tồn bãi (lệnh dọn `reset_e2e_containers` nhấc khỏi bãi các
 *  số "EZYU…"). */
function ezyNumber(serial: number): string {
  return e2eNumber('EZY', serial)
}

/** Dạng hiển thị của số container: `EZIU 000001 0`. */
function displayNumber(number: string): string {
  return `${number.slice(0, 4)} ${number.slice(4, 10)} ${number.slice(10)}`
}

async function csrfHeaders(context: BrowserContext): Promise<Record<string, string>> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  return { 'X-CSRFToken': token! }
}

/** Tên tàu riêng của test: `E2E <5 ký tự>` (lệnh dọn xóa theo tiền tố "E2E "). */
function uniqueVessel(): string {
  return `E2E ${randomUUID().slice(0, 5).toUpperCase()}`
}

async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(SESSIONS[role].username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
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

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const subnav = (page: Page) => page.getByRole('navigation', { name: common.admin.subnav })
const button = (scope: Page | Locator, name: string) => scope.getByRole('button', { name, exact: true })
const kindSelect = (page: Page) => page.getByLabel(im.kind, { exact: true })
const fileInput = (page: Page) => page.getByLabel(im.file, { exact: true })
const table = (page: Page, label = im.tableLabel) => page.getByRole('region', { name: label })
const bodyRows = (page: Page, label = im.tableLabel) => table(page, label).locator('tbody tr')
const toast = (page: Page, text: string) => page.locator('[data-slot=toast]').filter({ hasText: text })
const banner = (page: Page, variant: 'blocked' | 'success' | 'warning') => page.locator(`[data-slot=banner][data-variant=${variant}]`)
const totals = (page: Page) => page.locator('[data-slot=totals]')
const actionTotals = (page: Page) => page.locator('[data-slot=actions-total]')

function totalsText(valid: number, errors: number) {
  return fill(im.totals, { valid, errors })
}

function csv(rows: readonly (readonly string[])[]): Buffer {
  return Buffer.from(rows.map((row) => row.join(',')).join('\r\n') + '\r\n', 'utf8')
}

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

/** Request tới API import: đúng `/api/imports<path>` khi có `path` (`''` là chính `/api/imports`),
 *  không thì mọi đường dẫn dưới `/api/imports`. */
function isImportsApi(request: Request, path?: string): boolean {
  const pathname = new URL(request.url()).pathname
  return path !== undefined ? pathname === `/api/imports${path}` : pathname.startsWith('/api/imports')
}

// ---------------------------------------------------------------------------------------
// Lần import giả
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

function validRow(row: number, vessel = 'MSC ANNA', voyage = `${row}N`, action: RowJson['action'] = 'CREATE'): RowJson {
  return { row, status: 'VALID', action, values: { vessel_name: vessel, voyage_no: voyage, berth: 1 }, errors: [] }
}

function errorRow(row: number, vessel = 'MSC BELLA', voyage = `${row}S`): RowJson {
  return {
    row,
    status: 'ERROR',
    action: null,
    values: { vessel_name: vessel, voyage_no: voyage, berth: null },
    errors: [{ field: 'berth', code: 'VALIDATION_ERROR', message: BERTH_INVALID }],
  }
}

/** Lần import giả: tổng tính từ các dòng. */
function importJson(id: number, rows: RowJson[], extra: Partial<ImportJson> = {}): ImportJson {
  const valid = rows.filter((row) => row.status === 'VALID')
  const count = (action: RowJson['action']) => valid.filter((row) => row.action === action).length
  return {
    id,
    kind: KIND,
    kind_label: KIND_LABEL,
    file_name: 'lich-tau.xlsx',
    phase: 'VALIDATED',
    created_at: '2026-11-25T03:00:00Z',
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

/** GET /api/imports/{id} giả: `respond` nhận số lần gọi (từ 1) và request. */
async function mockImport(
  page: Page,
  id: number,
  respond: (call: number, request: Request) => { status?: number; json: unknown },
) {
  let calls = 0
  await page.route(
    (url) => url.pathname === `/api/imports/${id}`,
    async (route) => {
      if (route.request().method() !== 'GET') return route.fallback()
      calls += 1
      const answer = respond(calls, route.request())
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Luồng thật
// ---------------------------------------------------------------------------------------

test('luồng thật: D4 "Import từ file" mở D8 (subnav sau Tàu/chuyến), tải file mẫu, CSV 1 chuyến hợp lệ + 1 dòng Bến 3 → "1 dòng hợp lệ · 1 dòng lỗi", lọc dòng lỗi giữ khi tải lại, tải danh sách lỗi, nhập → banner, toast, chuyến hiện ở D4; mở lại bằng URL không poll', async ({
  browser,
}) => {
  test.setTimeout(150_000)
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const vessel = uniqueVessel()
  const broken = uniqueVessel()

  await page.goto('/quan-tri/tau-chuyen')
  await page.getByRole('link', { name: common.vesselVisits.import, exact: true }).click()
  await expect(page).toHaveURL(new RegExp(`/quan-tri/import\\?loai=${KIND}$`))
  await expect(heading(page)).toHaveText(screens.import)
  await expect(page).toHaveTitle(fill(common.app.documentTitle, { page: screens.import }))
  const items = subnav(page).getByRole('link')
  await expect(items).toHaveText([screens['tau-chuyen'], screens.import, screens['cau-hinh-bai'], screens['thiet-bi'], screens['tai-khoan'], screens['api-key']])
  await expect(items.nth(1)).toHaveAttribute('aria-current', 'page')

  // Bước chọn: loại chọn sẵn, file chưa chọn.
  await expect(kindSelect(page)).toHaveValue(KIND)
  await expect(kindSelect(page).locator('option:checked')).toHaveText(KIND_LABEL)
  await expect(page.locator('[data-slot=file-name]')).toHaveText(im.noFile)

  // File mẫu: Blob của máy chủ, tên theo Content-Disposition.
  const templateDownload = page.waitForEvent('download')
  await button(page, im.template).click()
  expect((await templateDownload).suggestedFilename()).toBe('mau-import-vessel-visits.xlsx')

  await fileInput(page).setInputFiles({
    name: 'lich-tau-e2e.csv',
    mimeType: 'text/csv',
    buffer: csv([
      HEADER,
      [vessel, '245N', 'MSC', '1', '10/01/2020 06:00', '10/01/2020 09:00', '11/01/2020 09:00', '10/01/2020 05:00'],
      [broken, '245N', 'MSC', '3', '10/01/2020 06:00', '10/01/2020 09:00', '11/01/2020 09:00', '10/01/2020 05:00'],
    ]),
  })
  await expect(page.locator('[data-slot=file-name]')).toContainText('lich-tau-e2e.csv')
  await expect(page.locator('[data-slot=file-name]')).toContainText(' B')
  const started = page.waitForResponse((response) => isImportsApi(response.request(), '') && response.request().method() === 'POST')
  await button(page, im.submit).click()
  expect((await started).status()).toBe(202)
  await expect(page).toHaveURL(/[?&]lan=\d+/)
  const id = Number(new URL(page.url()).searchParams.get('lan'))

  // Xem trước sau khi worker kiểm xong.
  await expect(totals(page)).toHaveText(totalsText(1, 1), { timeout: WORKER_TIMEOUT })
  await expect(actionTotals(page)).toHaveText(fill(im.actionTotals, { create: 1, update: 0, unchanged: 0 }))
  await expect(page.getByRole('main').getByRole('heading', { level: 2 })).toHaveText('lich-tau-e2e.csv')
  await expect(table(page).getByRole('columnheader')).toHaveText(Object.values(im.columns))
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(bodyRows(page).nth(0).locator('td')).toHaveText(['2', im.status.VALID, im.action.CREATE, `${vessel} · 245N`, '—', '—'])
  await expect(bodyRows(page).nth(1).locator('td')).toHaveText(['3', im.status.ERROR, '—', `${broken} · 245N`, 'Bến', `Bến: ${BERTH_INVALID}`])
  // Chip trạng thái có icon, không chỉ có màu.
  await expect(bodyRows(page).nth(1).locator('[data-slot=chip][data-variant=blocked] svg')).toHaveCount(1)
  // Đã xong: không có dòng độ mới (không poll).
  await expect(button(page, common.freshness.refresh)).toHaveCount(0)

  // Lọc dòng lỗi: URL `loc=loi`, tổng vẫn tính trên mọi dòng; tải lại vẫn đúng lần import và bộ lọc.
  await button(page, im.filter.errors).click()
  await expect(page).toHaveURL(/[?&]loc=loi/)
  await expect(button(page, im.filter.errors)).toHaveAttribute('aria-pressed', 'true')
  await expect(bodyRows(page)).toHaveCount(1)
  await expect(totals(page)).toHaveText(totalsText(1, 1))
  await page.reload()
  await expect(bodyRows(page)).toHaveCount(1)
  await expect(bodyRows(page).locator('td').first()).toHaveText('3')
  expect(new URL(page.url()).searchParams.get('lan')).toBe(String(id))
  await button(page, im.filter.all).click()
  await expect(bodyRows(page)).toHaveCount(2)

  // Danh sách lỗi: xlsx của máy chủ.
  const errorsDownload = page.waitForEvent('download')
  await button(page, im.downloadErrors).click()
  expect((await errorsDownload).suggestedFilename()).toBe(`loi-import-${id}.xlsx`)

  // Nhập: POST commit kèm Idempotency-Key, poll tới COMMITTED.
  const commitRequest = page.waitForRequest((request) => isImportsApi(request, `/${id}/commit`))
  await button(page, fill(im.commit, { n: 1 })).click()
  expect((await commitRequest).headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/)
  await expect(banner(page, 'success')).toHaveText(fill(im.committed, { n: 1, create: 1, update: 0, unchanged: 0 }), {
    timeout: WORKER_TIMEOUT,
  })
  await expect(toast(page, fill(im.toast, { n: 1, file: 'lich-tau-e2e.csv' }))).toBeVisible()
  await expect(page.getByRole('link', { name: im.importAnother, exact: true })).toHaveAttribute('href', `/quan-tri/import?loai=${KIND}`)

  await page.getByRole('link', { name: im.viewVesselVisits, exact: true }).click()
  await expect(heading(page)).toHaveText(screens['tau-chuyen'])
  const d4Rows = page.getByRole('region', { name: common.vesselVisits.tableLabel }).locator('tbody tr td:first-child')
  await expect(d4Rows.filter({ hasText: new RegExp(`^${escapeRegExp(`${vessel} / 245N`)}$`) })).toHaveCount(1)
  await expect(d4Rows.filter({ hasText: new RegExp(`^${escapeRegExp(broken)}`) })).toHaveCount(0)

  // Mở lại bằng URL: hiện lại kết quả, không poll.
  const polls: string[] = []
  page.on('request', (request) => {
    if (isImportsApi(request) && request.headers()['x-mis-poll']) polls.push(request.url())
  })
  await page.goto(`/quan-tri/import?loai=${KIND}&lan=${id}`)
  await expect(banner(page, 'success')).toHaveText(fill(im.committed, { n: 1, create: 1, update: 0, unchanged: 0 }))
  await expect(toast(page, fill(im.toast, { n: 1, file: 'lich-tau-e2e.csv' }))).toHaveCount(0)
  await page.waitForTimeout(4_000)
  expect(polls).toEqual([])
  await context.close()
})

test('luồng thật container: D8 không chọn sẵn loại khi có nhiều loại; chọn Container, CSV 2 container EZI (1 gắn chuyến E2E, nhãn "nhập") → "2 dòng hợp lệ · 0 dòng lỗi", 2 thêm mới; nhập → "Xem container" mở D7 thấy hai số ở giai đoạn Dự kiến', async ({
  browser,
}) => {
  test.setTimeout(150_000)
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const vessel = uniqueVessel()
  // Mở một trang để có cookie csrftoken trước khi gọi API ghi.
  await page.goto('/quan-tri/import')
  const created = await context.request.post('/api/vessel-visits', {
    headers: await csrfHeaders(context),
    data: {
      vessel_name: vessel,
      voyage_no: '245N',
      line: 'MSC',
      berth: 1,
      eta: '2020-01-10T06:00:00+07:00',
      etb: '2020-01-10T09:00:00+07:00',
      etd: '2020-01-11T09:00:00+07:00',
      cutoff: '2020-01-10T05:00:00+07:00',
    },
  })
  expect(created.status(), `tạo chuyến e2e: ${await created.text()}`).toBe(200)
  // Sê-ri ngẫu nhiên: lần chạy lại (retry) không gặp lượt EXPECTED của lần trước.
  const serial = 100_000 + Math.floor(Math.random() * 800_000)
  const first = eziNumber(serial)
  const second = eziNumber(serial + 1)

  // Nhiều loại đã đăng ký (theo mã loại: CONTAINERS, CUSTOMS_STATUS, DISCHARGE_LIST, LOAD_LIST,
  // VESSEL_VISITS, YARD_INVENTORY): ô "Loại dữ liệu" không chọn sẵn.
  await expect(kindSelect(page).locator('option:not([disabled])')).toHaveText([
    CONTAINER_KIND_LABEL,
    CUSTOMS_KIND_LABEL,
    DISCHARGE_KIND_LABEL,
    LOAD_KIND_LABEL,
    KIND_LABEL,
    YARD_KIND_LABEL,
  ])
  await expect(kindSelect(page)).toHaveValue('')
  await expect(kindSelect(page).locator('option:checked')).toHaveText(im.kindPlaceholder)
  await kindSelect(page).selectOption(CONTAINER_KIND)
  await expect(page).toHaveURL(new RegExp(`/quan-tri/import\\?loai=${CONTAINER_KIND}$`))

  const templateDownload = page.waitForEvent('download')
  await button(page, im.template).click()
  expect((await templateDownload).suggestedFilename()).toBe('mau-import-containers.xlsx')

  await fileInput(page).setInputFiles({
    name: 'container-e2e.csv',
    mimeType: 'text/csv',
    buffer: csv([
      CONTAINER_HEADER,
      [displayNumber(first), 'Xuất', 'GP', '', '20400', '', '', '', '', 'SGSIN', 'MSC'],
      [second.toLowerCase(), 'nhập', 'gp', '', '', '', '', vessel.toLowerCase(), '245n', '', ''],
    ]),
  })
  await button(page, im.submit).click()
  await expect(page).toHaveURL(/[?&]lan=\d+/)

  await expect(totals(page)).toHaveText(totalsText(2, 0), { timeout: WORKER_TIMEOUT })
  await expect(actionTotals(page)).toHaveText(fill(im.actionTotals, { create: 2, update: 0, unchanged: 0 }))
  await expect(page.getByText(fill(im.runKind, { label: CONTAINER_KIND_LABEL }), { exact: true })).toBeVisible()
  await expect(bodyRows(page)).toHaveCount(2)
  await expect(bodyRows(page).nth(0).locator('td').nth(2)).toHaveText(im.action.CREATE)
  await expect(bodyRows(page).nth(1).locator('td').nth(2)).toHaveText(im.action.CREATE)

  await button(page, fill(im.commit, { n: 2 })).click()
  await expect(banner(page, 'success')).toHaveText(fill(im.committed, { n: 2, create: 2, update: 0, unchanged: 0 }), {
    timeout: WORKER_TIMEOUT,
  })
  await expect(toast(page, fill(im.toast, { n: 2, file: 'container-e2e.csv' }))).toBeVisible()
  await expect(page.getByRole('link', { name: im.viewVesselVisits, exact: true })).toHaveCount(0)

  await page.getByRole('link', { name: im.viewContainers, exact: true }).click()
  await expect(page).toHaveURL(/\/container$/)
  await expect(heading(page)).toHaveText(screens.container)
  for (const number of [first, second]) {
    await page.goto(`/container?so=${number}`)
    const rows = page.getByRole('region', { name: common.containers.list.tableLabel }).locator('tbody tr')
    const match = rows.filter({ has: page.getByRole('link', { name: new RegExp(escapeRegExp(displayNumber(number))) }) })
    await expect(match).toHaveCount(1)
    await expect(match.getByRole('cell').nth(1)).toHaveText(common.containers.stages.EXPECTED)
  }
  await context.close()
})

test('luồng thật danh sách dỡ: D4 "Import danh sách dỡ" mở D8 với "Danh sách dỡ" chọn sẵn; CSV 1 container EZI của chuyến E2E + 1 dòng sai chữ số kiểm tra + 1 dòng chuyến không có → "1 dòng hợp lệ · 2 dòng lỗi"; nhập → "Xem tàu/chuyến" về D4, "Số lệnh" của chuyến là 1', async ({
  browser,
}) => {
  test.setTimeout(150_000)
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const vessel = uniqueVessel()
  // Mở D4 trước: có cookie csrftoken để gọi API ghi.
  await page.goto('/quan-tri/tau-chuyen')
  const created = await context.request.post('/api/vessel-visits', {
    headers: await csrfHeaders(context),
    data: {
      vessel_name: vessel,
      voyage_no: '245N',
      line: 'MSC',
      berth: 1,
      eta: '2020-01-10T06:00:00+07:00',
      etb: '2020-01-10T09:00:00+07:00',
      etd: '2020-01-11T09:00:00+07:00',
      cutoff: '2020-01-10T05:00:00+07:00',
    },
  })
  expect(created.status(), `tạo chuyến e2e: ${await created.text()}`).toBe(200)
  // Sê-ri ngẫu nhiên: lần chạy lại (retry) không gặp lượt EXPECTED của lần trước. Dải 910 000–990 001
  // tách hẳn dải của luồng thật container (100 000–900 000), nên hai test không trùng số.
  const serial = 910_000 + Math.floor(Math.random() * 80_000)
  const number = eziNumber(serial)
  const correct = eziNumber(serial + 1)
  const broken = `${correct.slice(0, 10)}${(Number(correct.slice(10)) + 1) % 10}`
  const elsewhere = eziNumber(serial + 2)

  // D4 đọc lại để thấy chuyến vừa tạo; DA thấy ba nút import, mỗi nút chọn sẵn đúng loại.
  await page.reload()
  await expect(page.getByRole('link', { name: common.vesselVisits.importLoad, exact: true })).toHaveAttribute(
    'href',
    '/quan-tri/import?loai=LOAD_LIST',
  )
  await page.getByRole('link', { name: common.vesselVisits.importDischarge, exact: true }).click()
  await expect(page).toHaveURL(new RegExp(`/quan-tri/import\\?loai=${DISCHARGE_KIND}$`))
  await expect(heading(page)).toHaveText(screens.import)
  await expect(kindSelect(page)).toHaveValue(DISCHARGE_KIND)
  await expect(kindSelect(page).locator('option:checked')).toHaveText(DISCHARGE_KIND_LABEL)

  await fileInput(page).setInputFiles({
    name: 'danh-sach-do-e2e.csv',
    mimeType: 'text/csv',
    buffer: csv([
      CONTAINER_HEADER,
      [number, 'Nhập', 'GP', '', '', '', '', vessel, '245N', '', 'MSC'],
      [broken, 'Nhập', 'GP', '', '', '', '', vessel, '245N', '', 'MSC'],
      // Chuyến 999N của tàu này không có ở Tàu/chuyến.
      [elsewhere, 'Nhập', 'GP', '', '', '', '', vessel, '999N', '', 'MSC'],
    ]),
  })
  await button(page, im.submit).click()
  await expect(page).toHaveURL(/[?&]lan=\d+/)

  // Xem trước: dòng 2 hợp lệ (thêm mới), dòng 3 lỗi ở cột số container, dòng 4 lỗi ở cột tên tàu.
  await expect(totals(page)).toHaveText(totalsText(1, 2), { timeout: WORKER_TIMEOUT })
  await expect(page.getByText(fill(im.runKind, { label: DISCHARGE_KIND_LABEL }), { exact: true })).toBeVisible()
  await expect(bodyRows(page)).toHaveCount(3)
  const validCells = bodyRows(page).nth(0).locator('td')
  await expect(validCells.nth(0)).toHaveText('2')
  await expect(validCells.nth(1)).toHaveText(im.status.VALID)
  await expect(validCells.nth(2)).toHaveText(im.action.CREATE)
  const errorCells = bodyRows(page).nth(1).locator('td')
  await expect(errorCells.nth(0)).toHaveText('3')
  await expect(errorCells.nth(1)).toHaveText(im.status.ERROR)
  await expect(errorCells.nth(4)).toHaveText(CONTAINER_HEADER[0])
  await expect(errorCells.nth(5)).toHaveText(`${CONTAINER_HEADER[0]}: ${CHECK_DIGIT_INVALID}`)
  const voyageCells = bodyRows(page).nth(2).locator('td')
  const vesselHeader = CONTAINER_HEADER[7]
  await expect(voyageCells.nth(0)).toHaveText('4')
  await expect(voyageCells.nth(1)).toHaveText(im.status.ERROR)
  await expect(voyageCells.nth(4)).toHaveText(vesselHeader)
  await expect(voyageCells.nth(5)).toHaveText(`${vesselHeader}: ${fill(VISIT_NOT_FOUND, { name: vessel, voyage: '999N' })}`)

  // Nhập: kết quả, link về D4.
  await button(page, fill(im.commit, { n: 1 })).click()
  await expect(banner(page, 'success')).toHaveText(fill(im.committed, { n: 1, create: 1, update: 0, unchanged: 0 }), {
    timeout: WORKER_TIMEOUT,
  })
  await expect(toast(page, fill(im.toast, { n: 1, file: 'danh-sach-do-e2e.csv' }))).toBeVisible()
  await expect(page.getByRole('link', { name: im.importAnother, exact: true })).toHaveAttribute(
    'href',
    `/quan-tri/import?loai=${DISCHARGE_KIND}`,
  )

  // D4 đọc lại: "Số lệnh" của chuyến là 1 (cột tìm theo tiêu đề).
  await page.getByRole('link', { name: im.viewVesselVisits, exact: true }).click()
  await expect(heading(page)).toHaveText(screens['tau-chuyen'])
  const d4 = page.getByRole('region', { name: common.vesselVisits.tableLabel })
  const visitRow = d4
    .locator('tbody tr')
    .filter({ has: page.locator('td:first-child', { hasText: new RegExp(`^${escapeRegExp(`${vessel} / 245N`)}$`) }) })
  await expect(visitRow).toHaveCount(1)
  const ordersColumn = (await d4.getByRole('columnheader').allTextContents()).indexOf(common.vesselVisits.columns.orders)
  expect(ordersColumn, 'cột "Số lệnh" của D4').toBeGreaterThan(0)
  await expect(visitRow.locator('td').nth(ordersColumn)).toHaveText('1')
  await context.close()
})

test('luồng thật tồn bãi: CSV 3 container EZY ở vùng ô dành riêng của H9 (tier 2 đứng trước tier 1) → "3 dòng hợp lệ · 0 dòng lỗi", 3 thêm mới; nhập → "Xem tổng quan bãi" mở D1; D2 thấy container ở đúng ô', async ({
  browser,
}) => {
  test.setTimeout(150_000)
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto(`/quan-tri/import?loai=${YARD_KIND}`)
  await expect(kindSelect(page)).toHaveValue(YARD_KIND)

  // Bay trống hẳn đầu tiên của vùng dành riêng (docstring YARD_BAYS).
  const blockResponse = await context.request.get(`/api/yard/blocks/${YARD_BLOCK}`)
  expect(blockResponse.status(), `đọc block ${YARD_BLOCK}: ${await blockResponse.text()}`).toBe(200)
  const block = (await blockResponse.json()) as { bays: { bay: number; occupied: number; reserved: number }[] }
  const bay = YARD_BAYS.find((candidate) => {
    const item = block.bays.find((entry) => entry.bay === candidate)
    return item !== undefined && item.occupied === 0 && item.reserved === 0
  })
  expect(bay, `vùng ô dành riêng ${YARD_BLOCK} bay ${YARD_BAYS.join(', ')} phải còn một bay trống`).toBeDefined()
  // Sê-ri ngẫu nhiên: lần chạy lại (retry) không gặp lượt của lần trước.
  const serial = 100_000 + Math.floor(Math.random() * 800_000)
  const upper = ezyNumber(serial)
  const lower = ezyNumber(serial + 1)
  const beside = ezyNumber(serial + 2)
  const slot = (row: number, tier: number) => `${YARD_BLOCK}-${bay}-${row}-${tier}`

  await fileInput(page).setInputFiles({
    name: 'ton-bai-e2e.csv',
    mimeType: 'text/csv',
    buffer: csv([
      YARD_HEADER,
      // Tier 2 đứng trước tier 1 cùng chồng: máy chủ ghi tier 1 trước.
      [upper, slot(1, 2), 'Nhập', 'GP', '', '', '', '', '', '', '', ''],
      [displayNumber(lower), slot(1, 1).toLowerCase(), 'nhap', 'gp', '', '', '', '', '', '', '', ''],
      [beside, slot(2, 1), 'Nhập', 'GP', '', '20400', '', '', '', '', 'SGSIN', 'MSC'],
    ]),
  })
  await button(page, im.submit).click()
  await expect(page).toHaveURL(/[?&]lan=\d+/)

  await expect(totals(page)).toHaveText(totalsText(3, 0), { timeout: WORKER_TIMEOUT })
  await expect(actionTotals(page)).toHaveText(fill(im.actionTotals, { create: 3, update: 0, unchanged: 0 }))
  await expect(page.getByText(fill(im.runKind, { label: YARD_KIND_LABEL }), { exact: true })).toBeVisible()
  await expect(bodyRows(page)).toHaveCount(3)

  await button(page, fill(im.commit, { n: 3 })).click()
  await expect(banner(page, 'success')).toHaveText(fill(im.committed, { n: 3, create: 3, update: 0, unchanged: 0 }), {
    timeout: WORKER_TIMEOUT,
  })
  await expect(toast(page, fill(im.toast, { n: 3, file: 'ton-bai-e2e.csv' }))).toBeVisible()

  await page.getByRole('link', { name: im.viewYard, exact: true }).click()
  await expect(page).toHaveURL(/\/bai$/)
  await expect(heading(page)).toHaveText(screens.bai)

  // D2: mặt cắt của bay có ba container ở đúng ô, tier 2 nằm trên tier 1.
  await page.goto(`/bai/${YARD_BLOCK}/${bay}`)
  await expect(heading(page)).toHaveText(fill(common.yardBlock.headingBay, { code: YARD_BLOCK, bay: bay! }))
  const cell = (row: number, tier: number) => page.getByRole('grid').locator(`[data-cell="${row}-${tier}"]`)
  for (const [row, tier, number] of [
    [1, 1, lower],
    [1, 2, upper],
    [2, 1, beside],
  ] as const) {
    await expect(cell(row, tier)).toHaveAccessibleName(new RegExp(`^${slot(row, tier)}, ${escapeRegExp(displayNumber(number))}`))
  }
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Bước chọn
// ---------------------------------------------------------------------------------------

test('sai đuôi, quá dung lượng: báo ngay ở máy, không gửi POST /api/imports; loại không có trên URL thì báo và cho chọn lại', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const posts: string[] = []
  page.on('request', (request) => {
    if (isImportsApi(request, '') && request.method() === 'POST') posts.push(request.url())
  })
  await page.goto(`/quan-tri/import?loai=${KIND}`)
  await expect(kindSelect(page)).toHaveValue(KIND)

  await fileInput(page).setInputFiles({ name: 'lich-tau.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4') })
  const errors = page.locator(`[id="${await fileInput(page).getAttribute('id')}-loi"] p`)
  await expect(errors).toHaveText([fill(im.wrongTemplate, { label: KIND_LABEL }), im.wrongExtension])
  await expect(fileInput(page)).toHaveAttribute('aria-invalid', 'true')
  await button(page, im.submit).click()
  await expect(fileInput(page)).toBeFocused()

  const meta = (await (await page.request.get('/api/meta')).json()) as { import_max_bytes: number }
  expect(meta.import_max_bytes).toBe(5 * 1024 * 1024)
  await fileInput(page).setInputFiles({
    name: 'lich-tau.xlsx',
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    buffer: Buffer.alloc(6 * 1024 * 1024, 1),
  })
  await expect(errors).toHaveText([fill(im.tooLarge, { mb: 5 })])
  await expect(page.locator('[data-slot=file-name]')).toContainText('6 MB')
  await button(page, im.submit).click()
  expect(posts).toEqual([])

  // Loại chưa đăng ký: báo ở ô chọn, chọn lại được.
  await page.goto('/quan-tri/import?loai=KHONG_CO')
  await expect(page.getByText(im.kindUnknown, { exact: true })).toBeVisible()
  await expect(kindSelect(page)).toHaveAttribute('aria-invalid', 'true')
  await kindSelect(page).selectOption(KIND)
  await expect(page).toHaveURL(new RegExp(`\\?loai=${KIND}$`))
  await expect(page.getByText(im.kindUnknown, { exact: true })).toHaveCount(0)
  await context.close()
})

test('sai mẫu từ máy chủ: 422 IMPORT_TEMPLATE_MISMATCH kèm fields.file → banner-blocked câu + "Thiếu cột: ETB." + "Tải file mẫu"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const message = `File không đúng mẫu ${KIND_LABEL}. Tải file mẫu.`
  await page.route(
    (url) => url.pathname === '/api/imports',
    (route) =>
      route.request().method() === 'POST'
        ? route.fulfill({ status: 422, json: { code: 'IMPORT_TEMPLATE_MISMATCH', message, fields: { file: ['Thiếu cột: ETB.'] } } })
        : route.fallback(),
  )
  await page.goto(`/quan-tri/import?loai=${KIND}`)
  // Chờ danh sách loại về (bấm "Kiểm file" sớm hơn thì màn báo "Chọn loại dữ liệu.", không gửi).
  await expect(kindSelect(page)).toHaveValue(KIND)
  await fileInput(page).setInputFiles({ name: 'thieu-cot.csv', mimeType: 'text/csv', buffer: csv([HEADER.slice(0, 5)]) })
  await button(page, im.submit).click()

  const blocked = banner(page, 'blocked')
  await expect(blocked).toHaveAttribute('role', 'alert')
  await expect(blocked.locator('.banner-title')).toHaveText(message)
  await expect(blocked.locator('li')).toHaveText(['Thiếu cột: ETB.'])
  await expect(blocked).toBeFocused()
  const download = page.waitForEvent('download')
  await button(blocked, im.template).click()
  expect((await download).suggestedFilename()).toBe('mau-import-vessel-visits.xlsx')
  // Vẫn ở bước chọn.
  expect(new URL(page.url()).searchParams.get('lan')).toBeNull()
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Các pha (API giả)
// ---------------------------------------------------------------------------------------

test('0 dòng hợp lệ: banner-warning "File không có dòng hợp lệ. Tải danh sách lỗi.", nút Nhập khóa và không gửi commit', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const id = 990001
  await mockImport(page, id, () => ({ json: importJson(id, [errorRow(2), errorRow(3)]) }))
  const commits: string[] = []
  page.on('request', (request) => {
    if (isImportsApi(request, `/${id}/commit`)) commits.push(request.url())
  })
  await page.goto(`/quan-tri/import?loai=${KIND}&lan=${id}`)

  await expect(totals(page)).toHaveText(totalsText(0, 2))
  await expect(banner(page, 'warning')).toHaveText(im.noValidRows)
  const commit = button(page, fill(im.commit, { n: 0 }))
  await expect(commit).toHaveAttribute('aria-disabled', 'true')
  await commit.click({ force: true })
  await expect(button(page, im.downloadErrors)).toBeVisible()
  expect(commits).toEqual([])
  await context.close()
})

test('đang nhập: COMMITTING 0/312 → "Đang import 312 dòng…" + thanh tiến độ, poll (X-MIS-Poll) tới COMMITTED, banner kèm dòng bị bỏ và bảng lý do, toast', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const id = 990002
  const rows = Array.from({ length: 312 }, (_, index) => validRow(index + 2))
  const skippedRow = { ...errorRow(5, 'MSC ANNA', '5N'), errors: [{ field: 'voyage_no', code: 'VALIDATION_ERROR', message: 'Trùng chuyến với dòng 2.' }] }
  const polls: (string | undefined)[] = []
  await mockImport(page, id, (call, request) => {
    polls.push(request.headers()['x-mis-poll'])
    if (call === 1) return { json: importJson(id, rows, { phase: 'COMMITTING', progress_done: 0, progress_total: 312, can_commit: false }) }
    return {
      json: importJson(id, rows, {
        phase: 'COMMITTED',
        can_commit: false,
        commit: { total: 312, create: 300, update: 10, unchanged: 1, skipped: 1 },
        commit_rows: [validRow(2), skippedRow],
      }),
    }
  })
  await page.goto(`/quan-tri/import?loai=${KIND}&lan=${id}`)

  await expect(page.getByRole('status').filter({ hasText: fill(im.committing, { n: 312 }) })).toBeVisible()
  const bar = page.getByRole('progressbar', { name: im.progressLabel })
  await expect(bar).toHaveAttribute('aria-valuenow', '0')
  await expect(bar).toHaveAttribute('aria-valuemax', '312')
  await expect(bar).toHaveAttribute('aria-valuetext', fill(im.progressValue, { done: 0, total: 312 }))
  await expect(button(page, common.freshness.refresh)).toBeVisible()
  await expect(button(page, fill(im.commit, { n: 312 }))).toHaveCount(0)

  const success = banner(page, 'success')
  await expect(success).toContainText(fill(im.committed, { n: 311, create: 300, update: 10, unchanged: 1 }), { timeout: 10_000 })
  await expect(success).toContainText(fill(im.skipped, { n: 1 }))
  await expect(toast(page, fill(im.toast, { n: 311, file: 'lich-tau.xlsx' }))).toBeVisible()
  expect(polls[0]).toBeUndefined()
  expect(polls[1]).toBe('1')
  const skipped = bodyRows(page, im.skippedTableLabel)
  await expect(skipped).toHaveCount(1)
  await expect(skipped.locator('td')).toHaveText(['5', 'MSC ANNA · 5N', 'Số chuyến', 'Số chuyến: Trùng chuyến với dòng 2.'])
  await expect(page.getByRole('link', { name: im.viewVesselVisits, exact: true })).toHaveAttribute('href', '/quan-tri/tau-chuyen')
  // Xong: thôi poll.
  const count = polls.length
  await page.waitForTimeout(4_000)
  expect(polls.length).toBe(count)
  await context.close()
})

test('danh sách xếp đã nhập (giả): COMMITTED của LOAD_LIST → "Xem tàu/chuyến" về D4, "Nhập file khác" giữ loại LOAD_LIST', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const id = 990012
  const rows = [validRow(2), validRow(3)]
  await mockImport(page, id, () => ({
    json: importJson(id, rows, {
      kind: LOAD_KIND,
      kind_label: LOAD_KIND_LABEL,
      file_name: 'danh-sach-xep.csv',
      phase: 'COMMITTED',
      can_commit: false,
      commit: { total: 2, create: 2, update: 0, unchanged: 0, skipped: 0 },
    }),
  }))
  await page.goto(`/quan-tri/import?loai=${LOAD_KIND}&lan=${id}`)

  await expect(banner(page, 'success')).toHaveText(fill(im.committed, { n: 2, create: 2, update: 0, unchanged: 0 }))
  await expect(page.getByRole('link', { name: im.viewVesselVisits, exact: true })).toHaveAttribute('href', '/quan-tri/tau-chuyen')
  await expect(page.getByRole('link', { name: im.importAnother, exact: true })).toHaveAttribute('href', `/quan-tri/import?loai=${LOAD_KIND}`)
  await context.close()
})

test('nhập lỗi rồi thử lại: FAILED IMPORT_ABORTED, can_commit → banner câu lỗi + "Thử lại", bảng vẫn hiện; bấm thì gửi commit lại (Idempotency-Key) và poll tiếp', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const id = 990003
  const rows = [validRow(2), validRow(3), errorRow(4)]
  const aborted = 'Import dừng ở dòng 3. Chưa dòng nào được ghi.'
  let committed = false
  // Giữ lần đọc lại sau commit để kiểm nút còn khóa trong lúc chờ.
  let release: () => void = () => {}
  const gate = new Promise<void>((done) => {
    release = done
  })
  await page.route(
    (url) => url.pathname === `/api/imports/${id}`,
    async (route) => {
      if (route.request().method() !== 'GET') return route.fallback()
      if (!committed) {
        return route.fulfill({ json: importJson(id, rows, { phase: 'FAILED', error: { code: 'IMPORT_ABORTED', message: aborted } }) })
      }
      await gate
      return route.fulfill({
        json: importJson(id, rows, { phase: 'COMMITTING', progress_done: 0, progress_total: 2, can_commit: false }),
      })
    },
  )
  const keys: string[] = []
  await page.route(
    (url) => url.pathname === `/api/imports/${id}/commit`,
    (route) => {
      keys.push(route.request().headers()['idempotency-key'])
      committed = true
      const summary = { ...importJson(id, rows, { phase: 'COMMITTING', can_commit: false }) } as Partial<ImportJson>
      delete summary.rows
      delete summary.commit_rows
      return route.fulfill({ status: 202, json: summary })
    },
  )
  await page.goto(`/quan-tri/import?loai=${KIND}&lan=${id}`)

  const blocked = banner(page, 'blocked')
  await expect(blocked).toHaveText(new RegExp(`^${escapeRegExp(aborted)}`))
  await expect(bodyRows(page)).toHaveCount(3)
  await expect(totals(page)).toHaveText(totalsText(2, 1))
  await button(blocked, im.retry).click()
  // 202 đã về, lần đọc lại chưa về: dữ liệu vẫn FAILED + can_commit nhưng nút vẫn khóa, bấm ép không
  // gửi commit lần hai.
  await expect.poll(() => keys.length).toBe(1)
  const pending = blocked.getByRole('button')
  await expect(pending).toHaveAttribute('aria-disabled', 'true')
  await pending.click({ force: true })
  release()
  await expect(page.getByRole('status').filter({ hasText: fill(im.committing, { n: 2 }) })).toBeVisible()
  expect(keys).toHaveLength(1)
  expect(keys[0]).toMatch(/^[0-9a-f-]{36}$/)
  await expect(banner(page, 'blocked')).toHaveCount(0)
  await context.close()
})

test('409 khi nhập: IMPORT_NO_VALID_ROWS → hiện câu của máy chủ và tải lại lần import', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const id = 990004
  const message = 'Không có dòng hợp lệ nào để ghi.'
  let refused = false
  let reads = 0
  await mockImport(page, id, () => {
    reads += 1
    return refused
      ? { json: importJson(id, [errorRow(2)]) }
      : { json: importJson(id, [validRow(2)]) }
  })
  await page.route(
    (url) => url.pathname === `/api/imports/${id}/commit`,
    (route) => {
      refused = true
      return route.fulfill({ status: 409, json: { code: 'IMPORT_NO_VALID_ROWS', message, fields: {} } })
    },
  )
  await page.goto(`/quan-tri/import?loai=${KIND}&lan=${id}`)
  await expect(totals(page)).toHaveText(totalsText(1, 0))
  await button(page, fill(im.commit, { n: 1 })).click()

  await expect(banner(page, 'blocked')).toHaveText(message)
  await expect(totals(page)).toHaveText(totalsText(0, 1))
  await expect(banner(page, 'warning')).toHaveText(im.noValidRows)
  expect(reads).toBe(2)
  await context.close()
})

test('đang kiểm: VALIDATING 2 dòng → status "Đang kiểm 2 dòng…" + dòng độ mới, poll (X-MIS-Poll) tới VALIDATED rồi hiện xem trước', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const id = 990008
  const rows = [validRow(2), errorRow(3)]
  const polls: (string | undefined)[] = []
  await mockImport(page, id, (call, request) => {
    polls.push(request.headers()['x-mis-poll'])
    if (call === 1) {
      return {
        json: importJson(id, [], { phase: 'VALIDATING', progress_done: 0, progress_total: 2, validation: null, can_commit: false }),
      }
    }
    return { json: importJson(id, rows) }
  })
  await page.goto(`/quan-tri/import?loai=${KIND}&lan=${id}`)

  await expect(page.getByRole('status').filter({ hasText: fill(im.validating, { n: 2 }) })).toBeVisible()
  await expect(button(page, common.freshness.refresh)).toBeVisible()
  await expect(table(page)).toHaveCount(0)
  await expect(totals(page)).toHaveText(totalsText(1, 1), { timeout: 10_000 })
  await expect(bodyRows(page)).toHaveCount(2)
  expect(polls[0]).toBeUndefined()
  expect(polls[1]).toBe('1')
  await context.close()
})

test('kiểm thất bại: FAILED, validation null → banner-blocked câu lỗi + "Chọn file khác" về bước chọn; không có Nhập, Thử lại, bảng', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const id = 990009
  const message = 'Việc nền gặp lỗi bất ngờ.'
  await mockImport(page, id, () => ({
    json: importJson(id, [], {
      phase: 'FAILED',
      validation: null,
      can_commit: false,
      error: { code: 'TASK_HANDLER_FAILED', message },
    }),
  }))
  await page.goto(`/quan-tri/import?loai=${KIND}&lan=${id}`)

  const blocked = banner(page, 'blocked')
  await expect(blocked).toHaveText(new RegExp(`^${escapeRegExp(message)}`))
  await expect(page.getByRole('button', { name: /^Nhập / })).toHaveCount(0)
  await expect(button(page, im.retry)).toHaveCount(0)
  await expect(table(page)).toHaveCount(0)
  await expect(totals(page)).toHaveCount(0)
  await button(blocked, im.chooseAnother).click()
  await expect(page).toHaveURL(new RegExp(`/quan-tri/import\\?loai=${KIND}$`))
  await expect(kindSelect(page)).toHaveValue(KIND)
  await context.close()
})

test('tải file lỗi: file mẫu trả 500 → toast lỗi (data-tone=error) kèm câu lỗi; nút bấm lại được và lần sau tải được', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const templateUrl = (url: URL) => url.pathname === `/api/imports/templates/${KIND}`
  await page.route(templateUrl, (route) => route.fulfill({ status: 500, contentType: 'text/plain', body: 'Internal Server Error' }))
  await page.goto(`/quan-tri/import?loai=${KIND}`)
  await expect(kindSelect(page)).toHaveValue(KIND)

  await button(page, im.template).click()
  const errorToast = page.locator('[data-slot=toast][data-tone=error]')
  await expect(errorToast).toHaveText(fill(im.downloadError, { message: common.errors.server }))
  await expect(errorToast.locator('svg')).toHaveCount(1)

  await page.unroute(templateUrl)
  const download = page.waitForEvent('download')
  await button(page, im.template).click()
  expect((await download).suggestedFilename()).toBe('mau-import-vessel-visits.xlsx')
  await context.close()
})

test('lan không có: 404 → "Không tìm thấy lần import này." + "Chọn file khác" về bước chọn', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const id = 990005
  await mockImport(page, id, () => ({ status: 404, json: { code: 'NOT_FOUND', message: 'Không tìm thấy dữ liệu yêu cầu.', fields: {} } }))
  await page.goto(`/quan-tri/import?loai=${KIND}&lan=${id}`)

  const blocked = banner(page, 'blocked')
  await expect(blocked.locator('.banner-title')).toHaveText(im.notFound)
  await button(blocked, im.chooseAnother).click()
  await expect(page).toHaveURL(new RegExp(`/quan-tri/import\\?loai=${KIND}$`))
  await expect(kindSelect(page)).toHaveValue(KIND)
  await context.close()
})

test('lọc và phân trang: 250 dòng, 100 dòng một trang; "Trang sau" ghi `trang=2`; "Chỉ dòng lỗi" về trang đầu, tổng vẫn tính trên mọi dòng', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const id = 990006
  const rows = Array.from({ length: 250 }, (_, index) => (index % 10 === 9 ? errorRow(index + 2) : validRow(index + 2)))
  await mockImport(page, id, () => ({ json: importJson(id, rows) }))
  await page.goto(`/quan-tri/import?loai=${KIND}&lan=${id}`)

  await expect(totals(page)).toHaveText(totalsText(225, 25))
  await expect(bodyRows(page)).toHaveCount(100)
  await expect(page.locator('[data-slot=range]')).toHaveText(fill(im.range, { from: 1, to: 100, count: 250 }))
  await button(page, im.next).click()
  await expect(page).toHaveURL(/[?&]trang=2/)
  await expect(page.locator('[data-slot=range]')).toHaveText(fill(im.range, { from: 101, to: 200, count: 250 }))
  await expect(bodyRows(page).first().locator('td').first()).toHaveText('102')
  await button(page, im.filter.errors).click()
  await expect(page).toHaveURL(/[?&]loc=loi/)
  expect(new URL(page.url()).searchParams.get('trang')).toBeNull()
  await expect(bodyRows(page)).toHaveCount(25)
  await expect(totals(page)).toHaveText(totalsText(225, 25))
  await expect(button(page, im.next)).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Quyền, bố cục
// ---------------------------------------------------------------------------------------

test('quyền: Quản lý mở /quan-tri/import thấy X1, không gọi API import; không có mục D8 trong subnav, không có nút import nào ở D4', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  const seen: string[] = []
  page.on('request', (request) => {
    if (isImportsApi(request)) seen.push(request.url())
  })
  await page.goto(`/quan-tri/import?loai=${KIND}`)
  await expect(heading(page)).toHaveText(common.x1.forbidden.heading)

  await page.goto('/quan-tri/tau-chuyen')
  await expect(heading(page)).toHaveText(screens['tau-chuyen'])
  await expect(subnav(page).getByRole('link')).toHaveText([screens['tau-chuyen'], screens['cau-hinh-bai'], screens['thiet-bi']])
  for (const name of [common.vesselVisits.import, common.vesselVisits.importDischarge, common.vesselVisits.importLoad]) {
    await expect(page.getByRole('link', { name, exact: true }), name).toHaveCount(0)
  }
  expect(seen).toEqual([])
  await context.close()
})

interface TabStop {
  name: string
  x: number
  y: number
  outline: boolean
}

/** Phần tử đang focus trong `main`: tên, vị trí (trái, giữa theo chiều dọc), có vòng focus không
 *  (outline ≥ 2px), theo tọa độ của trang (không đổi khi cuộn). Ô file đang ẩn thì đo nút "Chọn file" ngay sau nó (nơi vẽ vòng focus). Mục của
 *  subnav (nav có mục đang chọn) bỏ qua; focus ra ngoài `main` thì null. Chuỗi script vì tsconfig
 *  của e2e không có lib DOM. */
const TAB_STOP_SCRIPT = `(() => {
  const active = document.activeElement
  const main = document.querySelector('main')
  if (!active || !main || !main.contains(active)) return null
  const nav = active.closest('nav')
  if (nav && nav.querySelector('[aria-current=page]')) return { skip: true }
  const painted = active.matches('input[type=file]') ? active.nextElementSibling : active
  const style = getComputedStyle(painted)
  const rect = painted.getBoundingClientRect()
  return {
    name: (active.getAttribute('aria-label') || active.textContent || active.tagName).trim().slice(0, 40),
    x: rect.left + window.scrollX,
    y: rect.top + window.scrollY + rect.height / 2,
    outline: style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) >= 2,
  }
})()`

/** Các phần tử nhận focus bằng Tab trong vùng nội dung của D8, theo thứ tự, kèm vị trí và vòng
 *  focus (ô file đang ẩn thì vòng focus vẽ trên nút "Chọn file" ngay sau nó). */
async function tabStops(page: Page, max = 30) {
  const stops: TabStop[] = []
  for (let index = 0; index < max; index += 1) {
    await page.keyboard.press('Tab')
    const stop = await page.evaluate<TabStop | { skip: true } | null>(TAB_STOP_SCRIPT)
    if (stop === null) break
    if (!('skip' in stop)) stops.push(stop)
  }
  return stops
}

function expectVisualOrder(stops: readonly { name: string; x: number; y: number }[]) {
  for (let index = 1; index < stops.length; index += 1) {
    const before = stops[index - 1]
    const after = stops[index]
    const sameLine = Math.abs(after.y - before.y) < 16
    expect(sameLine ? after.x > before.x : after.y > before.y, `${before.name} → ${after.name}`).toBe(true)
  }
}

for (const width of [1440, 1024]) {
  test(`bố cục ${width}px: Tab đi hết bước chọn và màn xem trước theo thứ tự nhìn, mọi control có vòng focus, trang không cuộn ngang; ảnh sáng và tối`, async ({
    browser,
  }, testInfo) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { width, height: 900 })
    const id = 990007
    const rows = Array.from({ length: 120 }, (_, index) =>
      index % 4 === 1
        ? errorRow(index + 2, 'CMA CGM ALEXANDER VON HUMBOLDT', `0FL3RS1MA${index}`)
        : validRow(index + 2, 'MSC ANNA', `${index}N`),
    )
    await mockImport(page, id, () => ({ json: importJson(id, rows, { file_name: 'lich-tau-thang-12-cang-tctt-ban-chot.xlsx' }) }))

    // Bước chọn.
    await page.goto(`/quan-tri/import?loai=${KIND}`)
    await expect(kindSelect(page)).toHaveValue(KIND)
    await heading(page).focus()
    const chooseStops = await tabStops(page)
    // Tên của ô chọn là chữ của mọi lựa chọn (textContent, cắt ở 40 ký tự), theo mã loại: Container, Cờ hải
    // quan, Danh sách dỡ, Danh sách xếp, Tàu/chuyến, Tồn bãi ban đầu.
    const kindLabels = [CONTAINER_KIND_LABEL, CUSTOMS_KIND_LABEL, DISCHARGE_KIND_LABEL, LOAD_KIND_LABEL, KIND_LABEL, YARD_KIND_LABEL]
    expect(chooseStops.map((stop) => stop.name)).toEqual([
      kindLabels.join('').slice(0, 40),
      im.template,
      expect.any(String),
      im.submit,
    ])
    for (const stop of chooseStops) expect(stop.outline, stop.name).toBe(true)
    expectVisualOrder(chooseStops)
    expect(await horizontalOverflow(page)).toBe(0)
    await page.screenshot({ path: testInfo.outputPath(`d8-${width}-chon.png`) })

    // Xem trước.
    await page.goto(`/quan-tri/import?loai=${KIND}&lan=${id}`)
    await expect(totals(page)).toHaveText(totalsText(90, 30))
    await heading(page).focus()
    const previewStops = await tabStops(page, 40)
    expect(previewStops.slice(0, 6).map((stop) => stop.name)).toEqual([
      fill(im.commit, { n: 90 }),
      im.downloadErrors,
      im.chooseAnother,
      im.filter.all,
      im.filter.errors,
      im.tableLabel,
    ])
    for (const stop of previewStops) expect(stop.outline, stop.name).toBe(true)
    expectVisualOrder(previewStops)
    expect(await horizontalOverflow(page)).toBe(0)

    for (const theme of ['light', 'dark'] as const) {
      await page.evaluate(`window.localStorage.setItem('mis-theme', '${theme}')`)
      await page.reload()
      await expect(totals(page)).toHaveText(totalsText(90, 30))
      // Theme đã áp (src/lib/theme.ts: lớp `dark` trên <html>).
      if (theme === 'dark') await expect(page.locator('html')).toHaveClass(/(^|\s)dark(\s|$)/)
      else await expect(page.locator('html')).not.toHaveClass(/(^|\s)dark(\s|$)/)
      expect(await horizontalOverflow(page)).toBe(0)
      await page.screenshot({ path: testInfo.outputPath(`d8-${width}-${theme}.png`), fullPage: true })
    }
    await context.close()
  })
}
