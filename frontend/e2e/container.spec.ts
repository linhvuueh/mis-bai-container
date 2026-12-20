import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { fillReason, reasonChoice, reasonText } from './reason.ts'
import { ACQUIRE_TIMEOUT_MS, acquireLock, E2E_CONTAINERS_LOCK } from './locks.ts'

// I/O Matrix story 2.9 phần B: D7 · Container (/container, /container/<số>), ô tìm ở top bar
// (phím `/`), ô số container (src/components/ui/container-number-input.tsx) và link "Xem
// container" của D2.
//
// - Các trạng thái kiểm bằng GET /api/containers và GET /api/containers/{number} giả (page.route,
//   như e2e/block-bay.spec.ts) với dữ liệu cố định, số container đúng chữ số kiểm tra.
// - Vài test đi tới API thật, trên dữ liệu e2e cố định của `manage.py seed_e2e_containers`
//   (scripts/check.sh e2e chạy trước Playwright): EZEU 000001 6 có một lượt cũ đã rời (đặt, dời,
//   lên tàu) và một lượt trong bãi; EZEU 000002 1 bị giữ (chưa thông quan).
// - Story 3.4 phần B: nút "Cập nhật cờ hải quan" và "Gỡ cảnh báo" ở lượt đang mở (Điều độ/Quản trị có,
//   Quản lý không) qua API giả, không ghi CSDL. G5 của GATE ở e2e/tra-cuu-container.spec.ts.
//
// Các test trong file chạy nối tiếp. Mỗi vai trò đăng nhập một lần (`sessionOf`). Chữ giao diện
// đọc từ file dịch.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { mainNav: string; screens: LabelMap; groups: LabelMap; search: { label: string; placeholder: string } }
  x1: { forbidden: { heading: string } }
  audit: { history: string }
  freshness: { refresh: string }
  yardOverview: { kinds: LabelMap }
  reasonField: { label: string; missing: string; other: string }
  yardBlock: { panel: { heading: string; viewContainer: string; causes: LabelMap }; alertKinds: LabelMap }
  containerFacts: { customs: LabelMap; alert: LabelMap; cancel: string }
  containers: {
    dash: string
    number: { placeholder: string; ok: string; checkDigit: string; format: string }
    stages: LabelMap
    list: {
      searchLabel: string
      filters: LabelMap
      ordering: LabelMap
      tableLabel: string
      columns: LabelMap
      held: string
      eligible: string
      alertCount: string
      range: string
      pagination: string
      previous: string
      next: string
      empty: string
      pageEmpty: string
      firstPage: string
      error: string
    }
    detail: {
      breadcrumb: { label: string; list: string }
      notFound: string
      backToList: string
      latest: string
      visitSummary: string
      noVessel: string
      held: string
      loadOrder: { heading: string }
      eligible: { load: string; deliver: string }
      condition: { load: string; deliver: string }
      timeline: LabelMap
    }
  }
}
const c = common.containers

type RoleKey = 'GATE' | 'DISPATCHER_ADMIN' | 'MANAGER'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
  // Đăng nhập ở cỡ máy tính: GATE từ 1024px vào G6 (story 3.5 phần B).
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
}

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const LIST_PATH = '/api/containers'
const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

/** Số của dữ liệu e2e cố định (mis/operations/management/commands/seed_e2e_containers.py). */
const E2E_A = 'EZEU0000016'
const E2E_B = 'EZEU0000021'

// ---------------------------------------------------------------------------------------
// Dữ liệu giả, cùng dạng ContainerListItemOut, ContainerLookupOut
// ---------------------------------------------------------------------------------------

const CREATED_AT = '2026-11-25T03:15:00Z'
/** CREATED_AT theo giờ Việt Nam. */
const CREATED_SHORT = '10:15 25/11'

const display = (number: string) => `${number.slice(0, 4)} ${number.slice(4, 10)} ${number.slice(10)}`

function slotJson(code: string) {
  const [block, bay, row, tier] = code.split('-')
  return { block_code: block, bay: Number(bay), row: Number(row), tier: Number(tier), code }
}

let nextId = 500

function itemJson(number: string, extra: Record<string, unknown> = {}) {
  nextId += 1
  return {
    id: nextId,
    number,
    number_display: display(number),
    stage: 'IN_YARD',
    kind: 'GP',
    direction: 'EXPORT',
    vessel_visit: { id: 7, label: 'MIS ANNA / 245N' },
    pod: 'SGSIN',
    customs_status: 'CLEARED',
    load_eligible: true,
    deliver_eligible: false,
    held: false,
    slot: slotJson('F5-31-2-3'),
    open_alert_count: 0,
    created_at: CREATED_AT,
    ...extra,
  }
}

/** Số container hợp lệ (iso6346.py --generate), mã chủ sở hữu giả lập. */
const NUMBERS = ['TCXU4923887', 'MINU8010875', 'HPXU1476979', 'TCXU1454277', 'MINU5612101', 'BRVU7460728']

interface EventJson {
  id: number
  kind: 'PLACE' | 'MOVE' | 'REMOVE'
  cause: string
  src: ReturnType<typeof slotJson> | null
  dst: ReturnType<typeof slotJson> | null
  exit_via: 'VESSEL' | 'TRUCK' | null
  occurred_at: string
  reverses_id: number | null
  suggestion_source: string | null
}

function eventJson(id: number, kind: EventJson['kind'], extra: Partial<EventJson> = {}): EventJson {
  return {
    id,
    kind,
    cause: 'SEED',
    src: null,
    dst: null,
    exit_via: null,
    occurred_at: CREATED_AT,
    reverses_id: null,
    suggestion_source: null,
    ...extra,
  }
}

function visitJson(number: string, extra: Record<string, unknown> = {}) {
  nextId += 1
  return {
    id: nextId,
    number,
    number_display: display(number),
    stage: 'IN_YARD',
    kind: 'GP',
    direction: 'EXPORT',
    vessel_visit: { id: 7, label: 'MIS ANNA / 245N' },
    pod: 'SGSIN',
    customs_status: 'CLEARED',
    load_eligible: true,
    deliver_eligible: false,
    held: false,
    held_reasons: [],
    open_alerts: [],
    slot: slotJson('F5-32-1-1'),
    created_at: CREATED_AT,
    exit_via: null,
    vgm_kg: 21800,
    imdg_class: null,
    set_temperature_c: null,
    events: [eventJson(nextId * 10, 'PLACE', { dst: slotJson('F5-32-1-1') })],
    ...extra,
  }
}

/** TCXU 075954 3: lượt IN_YARD mới (bị giữ, cảnh báo Sai seal) và lượt cũ đã rời lên tàu
 *  (PLACE seed, MOVE theo lệnh, REMOVE VESSEL). */
function twoVisits() {
  const number = 'TCXU0759543'
  return {
    number,
    number_display: display(number),
    visits: [
      visitJson(number, {
        created_at: '2026-11-25T05:00:00Z',
        customs_status: 'NOT_CLEARED',
        load_eligible: false,
        held: true,
        held_reasons: [
          { code: 'NOT_CLEARED', message: 'Chưa đủ điều kiện qua khu vực giám sát.' },
          { code: 'OPEN_ALERT', message: 'Container còn cảnh báo mở: Sai seal.' },
        ],
        open_alerts: [{ id: 501, kind: 'SEAL_MISMATCH', detail: 'Seal thực tế VN 88413 khác seal khai báo VN 88412.' }],
        events: [eventJson(90, 'PLACE', { dst: slotJson('F5-32-1-1'), occurred_at: '2026-11-25T05:01:00Z' })],
      }),
      visitJson(number, {
        stage: 'DEPARTED',
        exit_via: 'VESSEL',
        slot: null,
        vessel_visit: { id: 3, label: 'MIS BELLA / 112S' },
        created_at: '2026-11-20T01:00:00Z',
        events: [
          eventJson(11, 'PLACE', { dst: slotJson('F5-31-2-3'), occurred_at: '2026-11-20T01:05:00Z' }),
          eventJson(12, 'MOVE', {
            cause: 'ORDER',
            src: slotJson('F5-31-2-3'),
            dst: slotJson('F5-32-1-1'),
            occurred_at: '2026-11-20T02:00:00Z',
          }),
          eventJson(13, 'REMOVE', {
            cause: 'ORDER',
            src: slotJson('F5-32-1-1'),
            exit_via: 'VESSEL',
            occurred_at: '2026-11-20T03:30:00Z',
          }),
        ],
      }),
    ],
  }
}

type Answer = { status?: number; json?: unknown }

const NOT_FOUND = { status: 404, json: { code: 'NOT_FOUND', message: 'Không tìm thấy.', fields: {} } }

/** API D7 giả: `list` nhận query của GET /api/containers; `lookup` nhận số trên đường dẫn. */
async function mockContainers(
  page: Page,
  {
    list = () => ({ json: { items: [], count: 0 } }),
    lookup = () => NOT_FOUND,
  }: {
    list?: (query: URLSearchParams, request: Request) => Answer
    lookup?: (number: string, request: Request) => Answer
  },
) {
  await page.route(
    (url) => url.pathname === LIST_PATH || url.pathname.startsWith(`${LIST_PATH}/`),
    async (route) => {
      const url = new URL(route.request().url())
      const answer =
        url.pathname === LIST_PATH
          ? list(url.searchParams, route.request())
          : lookup(decodeURIComponent(url.pathname.slice(LIST_PATH.length + 1)), route.request())
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  await page.route(
    (url) => url.pathname === '/api/vessel-visits',
    (route) =>
      route.fulfill({
        json: {
          items: [
            { id: 7, vessel_name: 'MIS ANNA', voyage_no: '245N', line: 'MIS', berth: 1, eta: CREATED_AT, etb: CREATED_AT, etd: CREATED_AT, cutoff: CREATED_AT, version: 1, order_count: 0 },
            { id: 3, vessel_name: 'MIS BELLA', voyage_no: '112S', line: 'MIS', berth: 2, eta: CREATED_AT, etb: CREATED_AT, etd: CREATED_AT, cutoff: CREATED_AT, version: 1, order_count: 0 },
          ],
          count: 2,
        },
      }),
  )
}

function recordListRequests(page: Page): URLSearchParams[] {
  const requests: URLSearchParams[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.pathname === LIST_PATH && request.headers()['x-mis-poll'] !== '1') requests.push(url.searchParams)
  })
  return requests
}

// ---------------------------------------------------------------------------------------
// Tiện ích
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await login(page, SESSIONS[role].username)
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
  // Phiên GATE mang sẵn làn (e2e/gate-lane.ts): mở ở khung hẹp thì không bị chuyển về /chon-lan.
  if (role === 'GATE') await selectGateLane(context)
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

async function login(page: Page, username: string) {
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const searchBox = (page: Page) => page.getByRole('searchbox', { name: common.shell.search.label })
const numberInput = (page: Page) => page.getByLabel(c.list.searchLabel, { exact: true })
const numberStatus = (page: Page) => page.locator('[data-slot="container-number-status"]')
const table = (page: Page) => page.getByRole('region', { name: c.list.tableLabel })
const bodyRows = (page: Page) => table(page).locator('tbody tr')
const visits = (page: Page) => page.locator('[data-slot="visit"]')
const milestones = (page: Page, visit = visits(page).first()) => visit.locator('[data-slot="milestone"]')

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// I/O Matrix: ô tìm ở top bar, ô số container
// ---------------------------------------------------------------------------------------

test('phím `/`: ở /bai (con trỏ không ở ô nhập) đưa con trỏ vào ô tìm; gõ `/` trong ô số container thì không', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto('/bai')
  await expect(heading(page)).toBeFocused()
  const box = searchBox(page)
  await expect(box).toHaveAttribute('type', 'search')
  await expect(box).toHaveAttribute('placeholder', common.shell.search.placeholder)
  // Cao 44px, rộng 200px; nằm sau nav, trước nút giao diện.
  const size = await box.boundingBox()
  expect(size?.height).toBeCloseTo(44, 0)
  expect(size?.width).toBeCloseTo(200, 0)
  await page.keyboard.press('/')
  await expect(box).toBeFocused()
  await expect(box).toHaveValue('')

  await mockContainers(page, {})
  await page.goto('/container')
  await numberInput(page).focus()
  await page.keyboard.press('/')
  await expect(numberInput(page)).toBeFocused()
  await expect(box).not.toBeFocused()
  await context.close()
})

test('ô số: gõ `tcxu 0759543` hiện `TCXU 075954 3`, đọc "Đúng chữ số kiểm tra"; `TCXU0759544` đọc câu sai chữ số kiểm tra; sao chép ra chuỗi liền', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await mockContainers(page, {})
  await page.goto('/container')

  const input = numberInput(page)
  await expect(input).toHaveAttribute('placeholder', c.number.placeholder)
  await expect(input).toHaveAttribute('autocapitalize', 'characters')
  await expect(input).toHaveAttribute('autocorrect', 'off')
  await expect(input).toHaveAttribute('spellcheck', 'false')
  await expect(numberStatus(page)).toHaveAttribute('aria-live', 'polite')
  await expect(input).toHaveAttribute('aria-describedby', (await numberStatus(page).getAttribute('id'))!)

  await input.pressSequentially('tcxu 0759543')
  await expect(input).toHaveValue('TCXU 075954 3')
  await expect(input).toHaveCSS('font-family', /mono/i)
  await expect(numberStatus(page)).toHaveText(c.number.ok)
  await expect(input).not.toHaveAttribute('aria-invalid', 'true')

  // Sao chép: chọn hết rồi Ctrl+C, clipboard nhận chuỗi liền.
  await input.focus()
  await page.keyboard.press('ControlOrMeta+A')
  await page.keyboard.press('ControlOrMeta+C')
  expect(await page.evaluate<string>('navigator.clipboard.readText()')).toBe('TCXU0759543')

  await input.fill('')
  await input.pressSequentially('TCXU0759544')
  await expect(input).toHaveValue('TCXU 075954 4')
  await expect(numberStatus(page)).toHaveText(c.number.checkDigit)
  await expect(input).toHaveAttribute('aria-invalid', 'true')

  // Ký tự lạ báo ngay, chưa đủ 11 ký tự.
  await input.fill('TC-')
  await expect(numberStatus(page)).toHaveText(c.number.format)

  // Dán 12 ký tự: không cắt bớt, báo sai dạng.
  await input.fill('TCXU07595439')
  await expect(input).toHaveValue('TCXU 075954 39')
  await expect(numberStatus(page)).toHaveText(c.number.format)

  // Backspace ngay sau khoảng trắng tách nhóm: xóa ký tự trước nó, con trỏ ở đúng chỗ.
  await input.fill('')
  await input.pressSequentially('TCXU07')
  await expect(input).toHaveValue('TCXU 07')
  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('Backspace')
  await expect(input).toHaveValue('TCX0 7')
  expect(await input.evaluate((element) => (element as unknown as { selectionStart: number }).selectionStart)).toBe(3)
  await context.close()
})

test('ô tìm: `TC-X` không điều hướng, ô mang aria-invalid và câu sai dạng; `TCXU0759544` (sai chữ số kiểm tra) mở danh sách `?so=`, không mở trang số', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockContainers(page, {})
  await page.goto('/bai')
  await expect(heading(page)).toBeFocused()
  await page.keyboard.press('/')
  await page.keyboard.type('TC-X')
  await expect(searchBox(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(page.locator('[data-slot="top-bar-search-status"]')).toHaveText(c.number.format)
  await expect(searchBox(page)).toHaveAttribute('aria-describedby', (await page.locator('[data-slot="top-bar-search-status"]').getAttribute('id'))!)
  // Quá thời gian chờ ngừng gõ (300 ms) vẫn ở /bai.
  await page.waitForTimeout(800)
  await expect(page).toHaveURL(/\/bai$/)

  await searchBox(page).fill('')
  await expect(searchBox(page)).not.toHaveAttribute('aria-invalid', 'true')
  await page.keyboard.type('TCXU0759544')
  await expect(page).toHaveURL(/\/container\?so=TCXU0759544$/)
  await expect(heading(page)).toHaveText(common.shell.screens.container)
  await context.close()
})

test('ô tìm: tìm một đoạn ở /container rồi bấm menu "Tổng quan bãi" thì h1 nhận focus, ô tìm trống', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockContainers(page, {})
  await page.goto('/container')
  await expect(heading(page)).toBeFocused()
  await page.keyboard.press('/')
  await page.keyboard.type('MINU')
  await expect(page).toHaveURL(/\/container\?so=MINU$/)
  // Tìm lại đúng trang đang mở (Enter): không đổi màn, không trao nhận.
  await page.keyboard.press('Enter')
  await page
    .getByRole('navigation', { name: common.shell.mainNav })
    .getByRole('link', { name: common.shell.screens.bai, exact: true })
    .click()
  await expect(page).toHaveURL(/\/bai$/)
  await expect(heading(page)).toBeFocused()
  await expect(searchBox(page)).toHaveValue('')
  await context.close()
})

// ---------------------------------------------------------------------------------------
// I/O Matrix: danh sách
// ---------------------------------------------------------------------------------------

test('lọc URL: /container?giai-doan=IN_YARD&bi-giu=co gọi stage=IN_YARD&held=true, bảng đúng dòng, tải lại vẫn giữ lọc', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  const requests = recordListRequests(page)
  await mockContainers(page, {
    list: (query) => {
      const items =
        query.get('held') === 'true'
          ? [itemJson('TCXU0759543', { held: true, load_eligible: false, open_alert_count: 2, customs_status: 'NOT_CLEARED' })]
          : []
      return { json: { count: items.length, items } }
    },
  })
  await page.goto('/container?giai-doan=IN_YARD&bi-giu=co')
  await expect(heading(page)).toHaveText(common.shell.screens.container)
  await expect(page).toHaveTitle(new RegExp(`^${common.shell.screens.container} ·`))
  await expect(bodyRows(page)).toHaveCount(1)
  const query = requests[0]
  expect(query.getAll('stage')).toEqual(['IN_YARD'])
  expect(query.get('held')).toBe('true')
  expect(query.get('limit')).toBe('50')
  expect(query.get('offset')).toBe('0')

  await expect(table(page).getByRole('columnheader')).toHaveText([
    c.list.columns.number,
    c.list.columns.stage,
    c.list.columns.kind,
    c.list.columns.vessel,
    c.list.columns.pod,
    c.list.columns.slot,
    c.list.columns.condition,
    c.list.columns.alerts,
    c.list.columns.created,
  ])
  await expect(bodyRows(page).first().getByRole('cell')).toHaveText([
    'TCXU 075954 3',
    c.stages.IN_YARD,
    common.yardOverview.kinds.GP,
    'MIS ANNA / 245N',
    'SGSIN',
    'F5-31-2-3',
    c.list.held,
    fill(c.list.alertCount, { count: 2 }),
    CREATED_SHORT,
  ])
  await expect(bodyRows(page).first().locator('[data-slot="chip"][data-variant="blocked"]')).toHaveText(c.list.held)
  await expect(bodyRows(page).first().locator('[data-slot="chip"][data-variant="warning"]')).toBeVisible()
  // Số container là link sang trang số.
  await expect(bodyRows(page).first().getByRole('link')).toHaveAttribute('href', '/container/TCXU0759543')
  // Chip đang lọc, có "Xóa bộ lọc"; lọc giai đoạn thì không còn câu "chưa rời cảng".
  const filters = page.getByRole('group', { name: c.list.filters.group })
  await expect(filters).toContainText(`${c.list.filters.stage}: ${c.stages.IN_YARD}`)
  await expect(filters).toContainText(`${c.list.filters.held}: ${c.list.filters.heldYes}`)
  await expect(page.locator('[data-slot="default-scope"]')).toHaveCount(0)

  await page.reload()
  await expect(bodyRows(page)).toHaveCount(1)
  const reloaded = requests.at(-1)!
  expect(reloaded.getAll('stage')).toEqual(['IN_YARD'])
  expect(reloaded.get('held')).toBe('true')

  // "Xóa bộ lọc": về danh sách mặc định, ghi rõ chỉ hiện lượt chưa rời cảng.
  await page.getByRole('button', { name: c.list.filters.clear, exact: true }).click()
  await expect(page).toHaveURL(/\/container$/)
  await expect(page.locator('[data-slot="default-scope"]')).toHaveText(c.list.filters.defaultScope)
  await expect(page.getByText(c.list.empty, { exact: true })).toBeVisible()
  await context.close()
})

test('chip lọc chuyến (nhãn TÊN TÀU / SỐ CHUYẾN) và sắp xếp ghi vào URL, gửi vessel_visit_id và ordering; ô số gửi `q` sau khi ngừng gõ', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordListRequests(page)
  await mockContainers(page, { list: () => ({ json: { count: 1, items: [itemJson(NUMBERS[0])] } }) })
  await page.goto('/container')
  await expect(bodyRows(page)).toHaveCount(1)

  const filters = page.getByRole('group', { name: c.list.filters.group })
  await filters.getByRole('button', { name: c.list.filters.vessel, exact: true }).click()
  await page.getByRole('dialog', { name: c.list.filters.vessel }).getByRole('button', { name: 'MIS BELLA / 112S' }).click()
  await expect.poll(() => requests.at(-1)?.getAll('vessel_visit_id')).toEqual(['3'])
  await expect(filters).toContainText(`${c.list.filters.vessel}: MIS BELLA / 112S`)

  await page.getByLabel(c.list.ordering.label).selectOption('number')
  await expect.poll(() => requests.at(-1)?.get('ordering')).toBe('number')
  await expect(page).toHaveURL(/sap-xep=number/)
  await expect(table(page).getByRole('columnheader', { name: c.list.columns.number })).toHaveAttribute('aria-sort', 'ascending')

  await numberInput(page).pressSequentially('tcxu 07')
  await expect.poll(() => requests.at(-1)?.get('q')).toBe('TCXU07')
  await expect(page).toHaveURL(/so=TCXU07/)
  await context.close()
})

test('`bi-giu=khong` gửi held=false; dòng lượt đã rời ghi "—" ở cột Điều kiện, không chip; `so=759543` (chỉ chữ số) gửi q=759543', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordListRequests(page)
  await mockContainers(page, {
    list: () => ({ json: { count: 1, items: [itemJson(NUMBERS[3], { stage: 'DEPARTED', slot: null })] } }),
  })
  await page.goto('/container?bi-giu=khong')
  await expect(bodyRows(page)).toHaveCount(1)
  expect(requests[0].get('held')).toBe('false')
  const condition = bodyRows(page).first().getByRole('cell').nth(6)
  await expect(condition).toHaveText(c.dash)
  await expect(condition.locator('[data-slot="chip"]')).toHaveCount(0)

  await page.goto('/container?so=759543')
  await expect(bodyRows(page)).toHaveCount(1)
  expect(requests.at(-1)?.get('q')).toBe('759543')
  await expect(numberInput(page)).toHaveValue('7595 43')
  await context.close()
})

test('trang quá số lượt: `trang=5` của 120 lượt (máy chủ trả rỗng) ghi "Trang 5 không có lượt nào.", "Về trang đầu" bỏ `trang`', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockContainers(page, {
    list: (query) => ({
      json: { count: 120, items: query.get('offset') === '0' ? [itemJson(NUMBERS[0])] : [] },
    }),
  })
  await page.goto('/container?trang=5')
  await expect(page.getByRole('status').filter({ hasText: fill(c.list.pageEmpty, { page: 5 }) })).toBeVisible()
  await page.getByRole('button', { name: c.list.firstPage, exact: true }).click()
  await expect(page).toHaveURL(/\/container$/)
  await expect(bodyRows(page)).toHaveCount(1)
  await context.close()
})

test('phân trang: 120 lượt, trang=2 gọi offset=50 và ghi "51–100 trong 120 lượt"; "Trang sau" sang 101–120, "Trang trước" về', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordListRequests(page)
  await mockContainers(page, {
    list: (query) => {
      const offset = Number(query.get('offset'))
      const size = Math.min(50, 120 - offset)
      return {
        json: {
          count: 120,
          items: Array.from({ length: size }, (_, index) => itemJson(NUMBERS[(offset + index) % NUMBERS.length])),
        },
      }
    },
  })
  await page.goto('/container?trang=2')
  await expect(bodyRows(page)).toHaveCount(50)
  expect(requests[0].get('offset')).toBe('50')
  await expect(page.locator('[data-slot="range"]')).toHaveText(fill(c.list.range, { from: 51, to: 100, count: 120 }))
  const pages = page.getByRole('navigation', { name: c.list.pagination })
  await expect(pages.getByRole('button')).toHaveText([c.list.previous, c.list.next])

  await pages.getByRole('button', { name: c.list.next }).click()
  await expect(page).toHaveURL(/trang=3/)
  await expect(page.locator('[data-slot="range"]')).toHaveText(fill(c.list.range, { from: 101, to: 120, count: 120 }))
  await expect(pages.getByRole('button')).toHaveText([c.list.previous])
  await pages.getByRole('button', { name: c.list.previous }).click()
  await expect(page.locator('[data-slot="range"]')).toHaveText(fill(c.list.range, { from: 51, to: 100, count: 120 }))
  await context.close()
})

test('rỗng: lọc không khớp thì "Không có lượt nào khớp bộ lọc."; 422 thì báo lỗi kèm "Xóa bộ lọc"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let invalid = false
  await mockContainers(page, {
    list: () =>
      invalid
        ? { status: 422, json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { q: ['Đoạn số sai.'] } } }
        : { json: { count: 0, items: [] } },
  })
  await page.goto('/container?so=ZZZZ')
  await expect(page.getByRole('status').filter({ hasText: c.list.empty })).toBeVisible()
  await expect(table(page)).toHaveCount(0)

  invalid = true
  await page.goto('/container?so=QQQQ')
  const alert = page.getByRole('alert').filter({ hasText: c.list.error })
  await expect(alert).toContainText('Đoạn số sai.')
  await alert.getByRole('button', { name: c.list.filters.clear }).click()
  await expect(page).toHaveURL(/\/container$/)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// I/O Matrix: trang một số
// ---------------------------------------------------------------------------------------

test('nhiều lượt: lượt IN_YARD mới mở sẵn trước, lượt cũ gập (aria-expanded) và mở được; bị giữ có chip, lý do, cảnh báo', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await mockContainers(page, { lookup: (number) => (number === 'TCXU0759543' ? { json: twoVisits() } : NOT_FOUND) })
  await page.goto('/container/tcxu%20075954%203')

  await expect(heading(page)).toHaveText('TCXU 075954 3')
  await expect(heading(page)).toBeFocused()
  const crumbs = page.getByRole('navigation', { name: c.detail.breadcrumb.label })
  await expect(crumbs.getByRole('link')).toHaveText([c.detail.breadcrumb.list])
  await expect(crumbs.locator('[aria-current="page"]')).toHaveText('TCXU 075954 3')
  // Trang con của D7: mục menu "Container" đang chọn.
  await expect(
    page.getByRole('navigation', { name: common.shell.mainNav }).getByRole('link', { name: common.shell.screens.container }),
  ).toHaveAttribute('aria-current', 'page')

  await expect(visits(page)).toHaveCount(2)
  const latest = visits(page).first()
  await expect(latest.getByRole('heading', { level: 2 })).toHaveText(c.detail.latest)
  await expect(latest.locator('[data-field="stage"]')).toHaveText(c.stages.IN_YARD)
  await expect(latest.locator('[data-field="slot"]')).toHaveText('F5-32-1-1')
  await expect(latest.locator('[data-field="vgm"]')).toHaveText('21.800 kg')
  // Bị giữ: chip "Bị giữ", lý do, chip-warning cảnh báo kèm câu.
  const condition = latest.locator('[data-slot="visit-condition"]')
  await expect(condition).toContainText(c.detail.condition.load)
  await expect(condition.locator('[data-slot="chip"][data-variant="blocked"]')).toHaveText(c.detail.held)
  await expect(latest.locator('[data-slot="visit-held-reasons"] li')).toHaveText([
    'Chưa đủ điều kiện qua khu vực giám sát.',
    'Container còn cảnh báo mở: Sai seal.',
  ])
  const alerts = latest.locator('[data-slot="visit-alerts"]')
  await expect(alerts.locator('[data-slot="chip"][data-variant="warning"]')).toHaveText(common.yardBlock.alertKinds.SEAL_MISMATCH)
  await expect(alerts).toContainText('Seal thực tế VN 88413 khác seal khai báo VN 88412.')
  // Lịch sử: S3 lọc sẵn đối tượng Container, id lượt.
  const history = latest.getByRole('link', { name: new RegExp(common.audit.history) })
  await expect(history).toHaveAttribute('href', new RegExp(`loai-doi-tuong=Container&doi-tuong=\\d+`))

  const older = visits(page).nth(1)
  const toggle = older.getByRole('button')
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await expect(toggle).toHaveText(
    fill(c.detail.visitSummary, { stage: c.stages.DEPARTED, vessel: 'MIS BELLA / 112S', date: '08:00:00 20/11/2026' }),
  )
  await expect(milestones(page, older)).toHaveCount(0)
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  await expect(older.locator('[data-field="stage"]')).toHaveText(c.stages.DEPARTED)
  // Lượt đã rời: không chip điều kiện, ghi "—" (máy chủ tính điều kiện không theo giai đoạn).
  await expect(older.locator('[data-slot="visit-condition"] [data-slot="chip"]')).toHaveCount(0)
  await expect(older.locator('[data-slot="condition-none"]')).toHaveText(c.dash)
  await context.close()
})

test('story 6.5 phần B: khối "Lệnh xếp tàu": lệnh bị giữ có mã, trạng thái, chip "Bị giữ" và hai câu lý do; đã phát hành thì không chip; không có lệnh thì không khối', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  const number = 'TCXU0759543'
  let loadOrder: Record<string, unknown> | null = {
    code: 'L-0931',
    status: 'PENDING_APPROVAL',
    status_label: 'Chờ duyệt',
    held: true,
    reasons: ['Container chưa vào bãi.', 'Chưa đủ điều kiện qua khu vực giám sát.'],
  }
  await mockContainers(page, {
    lookup: (wanted) =>
      wanted === number
        ? {
            json: {
              number,
              number_display: display(number),
              visits: [
                visitJson(number, {
                  stage: 'EXPECTED',
                  slot: null,
                  events: [],
                  customs_status: 'NOT_CLEARED',
                  load_eligible: false,
                  held: true,
                  held_reasons: [{ code: 'NOT_CLEARED', message: 'Chưa đủ điều kiện qua khu vực giám sát.' }],
                  load_order: loadOrder,
                }),
              ],
            },
          }
        : NOT_FOUND,
  })
  await page.goto(`/container/${number}`)
  await expect(heading(page)).toHaveText('TCXU 075954 3')

  const block = visits(page).first().locator('[data-slot="visit-load-order"]')
  await expect(block).toContainText(c.detail.loadOrder.heading)
  await expect(block.locator('[data-slot="load-order-code"]')).toHaveText('L-0931')
  await expect(block.locator('[data-slot="load-order-status"]')).toHaveText('Chờ duyệt')
  const chip = block.locator('[data-slot="load-order-held"]')
  await expect(chip).toHaveText(c.detail.held)
  await expect(chip).toHaveAttribute('data-variant', 'blocked')
  await expect(block.locator('[data-slot="load-order-reasons"] li')).toHaveText([
    'Container chưa vào bãi.',
    'Chưa đủ điều kiện qua khu vực giám sát.',
  ])

  // Lệnh đã phát hành (hết vướng): khối còn, không chip, không lý do. Đọc lại bằng "Làm mới".
  loadOrder = { code: 'L-0931', status: 'RELEASED', status_label: 'Đã phát hành', held: false, reasons: [] }
  await page.getByRole('button', { name: common.freshness.refresh, exact: true }).click()
  await expect(block.locator('[data-slot="load-order-status"]')).toHaveText('Đã phát hành')
  await expect(block.locator('[data-slot="load-order-held"]')).toHaveCount(0)
  await expect(block.locator('[data-slot="load-order-reasons"]')).toHaveCount(0)

  // Không còn lệnh xếp hoạt động (null): không khối.
  loadOrder = null
  await page.getByRole('button', { name: common.freshness.refresh, exact: true }).click()
  await expect(visits(page).first().locator('[data-slot="visit-load-order"]')).toHaveCount(0)
  await context.close()
})

test('dòng thời gian: "Tạo lượt" → "Vào bãi tại …" → "Dời … → …" → "Rời bãi lên tàu", mỗi mốc có giờ và nguồn; qua GATE kết thúc "Ra cổng" không giờ', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const gateNumber = NUMBERS[1]
  await mockContainers(page, {
    lookup: (number) => {
      if (number === 'TCXU0759543') return { json: twoVisits() }
      if (number === gateNumber) {
        return {
          json: {
            number,
            number_display: display(number),
            visits: [
              visitJson(number, {
                stage: 'DEPARTED',
                exit_via: 'GATE',
                direction: 'IMPORT',
                slot: null,
                events: [
                  eventJson(21, 'PLACE', { cause: 'IMPORT', dst: slotJson('H7-10-1-1') }),
                  eventJson(22, 'REMOVE', { cause: 'UNDO', src: slotJson('H7-10-1-1'), exit_via: 'TRUCK', reverses_id: 21 }),
                ],
              }),
            ],
          },
        }
      }
      return NOT_FOUND
    },
  })
  await page.goto('/container/TCXU0759543')
  const older = visits(page).nth(1)
  await older.getByRole('button').click()
  const steps = milestones(page, older)
  const causes = common.yardBlock.panel.causes
  const timeline = c.detail.timeline
  await expect(steps.locator('[data-slot="milestone-label"]')).toHaveText([
    timeline.created,
    fill(timeline.place, { slot: 'F5-31-2-3' }),
    fill(timeline.move, { from: 'F5-31-2-3', to: 'F5-32-1-1' }),
    timeline.removeVESSEL,
  ])
  await expect(steps.locator('[data-slot="milestone-meta"]')).toHaveText([
    '08:00:00 20/11/2026',
    `08:05:00 20/11/2026 · ${fill(timeline.source, { cause: causes.SEED })}`,
    `09:00:00 20/11/2026 · ${fill(timeline.source, { cause: causes.ORDER })}`,
    `10:30:00 20/11/2026 · ${fill(timeline.source, { cause: causes.ORDER })}`,
  ])
  // Danh sách có thứ tự, mốc là chữ: không chip trong dòng thời gian.
  await expect(older.locator('[data-slot="timeline"] ol')).toHaveCount(1)
  await expect(older.locator('[data-slot="timeline"] [data-slot="chip"]')).toHaveCount(0)

  await page.goto(`/container/${gateNumber}`)
  const steps2 = milestones(page)
  await expect(steps2.locator('[data-slot="milestone-label"]')).toHaveText([
    timeline.created,
    fill(timeline.place, { slot: 'H7-10-1-1' }),
    timeline.removeTRUCK,
    timeline.gateOut,
  ])
  // Hoàn tác ghi nguồn "Hoàn tác"; "Ra cổng" không có giờ.
  await expect(steps2.nth(2).locator('[data-slot="milestone-meta"]')).toContainText(causes.UNDO)
  await expect(steps2.nth(3).locator('[data-slot="milestone-meta"]')).toHaveCount(0)
  await expect(visits(page).first().locator('[data-slot="visit-condition"] [data-slot="chip"]')).toHaveCount(0)
  await expect(visits(page).first().locator('[data-slot="condition-none"]')).toHaveText(c.dash)
  await context.close()
})

test('cờ hải quan và gỡ cảnh báo (story 3.4 phần B): Điều độ/Quản trị có hai nút ở lượt đang mở, lượt đã rời không có; đổi cờ và gỡ cảnh báo hiện dải, chip và lý do đổi theo máy chủ; Quản lý không thấy nút', async ({
  browser,
}) => {
  // Một bộ dữ liệu (id lượt cố định); POST đổi dữ kiện như máy chủ, lần đọc sau trả điều kiện mới.
  const data = twoVisits()
  const latest = data.visits[0] as Record<string, unknown>
  const latestId = latest.id as number
  const posts: Request[] = []
  const lookup = (path: string, request: Request): Answer => {
    if (request.method() === 'POST') {
      posts.push(request)
      if (path === `${latestId}/customs-status`) {
        latest.customs_status = (request.postDataJSON() as { status: string }).status
        latest.held_reasons = [{ code: 'OPEN_ALERT', message: 'Container còn cảnh báo mở: Sai seal.' }]
      } else if (path === `${latestId}/alerts/501/resolve`) {
        latest.open_alerts = []
        latest.held_reasons = []
        latest.held = false
        latest.load_eligible = true
      } else {
        return NOT_FOUND
      }
      return {
        json: {
          container_id: latestId,
          number: data.number,
          number_display: data.number_display,
          customs_status: latest.customs_status,
          held: latest.held,
          held_reasons: latest.held_reasons,
          open_alerts: latest.open_alerts,
        },
      }
    }
    return path === 'TCXU0759543' ? { json: data } : NOT_FOUND
  }

  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockContainers(page, { lookup })
  await page.goto('/container/TCXU0759543')
  const first = visits(page).first()
  const openCustoms = first.getByRole('button', { name: common.containerFacts.customs.open, exact: true })
  const alertRow = first.locator('[data-slot="alert"]')
  await expect(openCustoms).toBeVisible()
  await expect(alertRow.getByRole('button', { name: common.containerFacts.alert.open, exact: true })).toBeVisible()
  // Lượt cũ đã rời: mở ra cũng không có nút thao tác.
  const older = visits(page).nth(1)
  await older.getByRole('button').first().click()
  await expect(older.getByRole('button', { name: common.containerFacts.customs.open })).toHaveCount(0)
  await expect(older.getByRole('button', { name: common.containerFacts.alert.open })).toHaveCount(0)

  // Mỗi lúc một khối: mở đổi cờ rồi mở gỡ cảnh báo thì khối đổi cờ đóng; "Hủy" đóng khối gỡ.
  await openCustoms.click()
  await alertRow.getByRole('button', { name: common.containerFacts.alert.open, exact: true }).click()
  await expect(page.getByRole('form', { name: common.containerFacts.customs.open })).toHaveCount(0)
  await expect(page.locator('[data-slot="alert-form"]')).toHaveCount(1)
  await page.getByRole('button', { name: common.containerFacts.cancel, exact: true }).click()
  await expect(page.locator('[data-slot="alert-form"]')).toHaveCount(0)

  // Đổi cờ: ô lý do mở ngay trong trang (không modal), "Lưu" chờ lý do.
  await openCustoms.click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const reason = reasonChoice(page)
  await expect(reason).toBeFocused()
  const save = page.getByRole('button', { name: common.containerFacts.customs.save, exact: true })
  await expect(save).toHaveAttribute('aria-disabled', 'true')
  await expect(first).toContainText(common.reasonField.missing)
  // Đổi cờ muốn đặt thì danh sách đổi theo, lý do đã chọn của cờ kia bị bỏ. Chữ đã gõ ở "Khác" còn nguyên
  // khi chọn thử một lý do có sẵn rồi quay lại.
  const flag = (name: string) => page.getByRole('radio', { name: new RegExp(`^${name}`) })
  await reason.selectOption({ label: 'Hải quan đã thông quan tờ khai' })
  await flag(common.containerFacts.customs.NOT_CLEARED).check({ force: true })
  await expect(reason).toHaveValue('')
  await expect(reason.locator('option', { hasText: 'Hải quan giữ hàng để kiểm hóa' })).toHaveCount(1)
  await fillReason(page, 'Chờ bổ sung C/O')
  await reason.selectOption({ label: 'Hải quan giữ hàng để kiểm hóa' })
  await expect(reasonText(page)).toHaveCount(0)
  await reason.selectOption({ label: common.reasonField.other })
  await expect(reasonText(page)).toHaveValue('Chờ bổ sung C/O')
  await expect(reasonText(page)).toBeFocused()
  await flag(common.containerFacts.customs.CLEARED).check({ force: true })
  // Chọn một lý do có sẵn, không phải gõ.
  await reason.selectOption({ label: 'Hải quan đã thông quan tờ khai' })
  await save.click({ force: true })
  const notice = page.locator('[data-slot="facts-notice"]')
  await expect(notice).toHaveText(fill(common.containerFacts.customs.done, { status: common.containerFacts.customs.CLEARED }))
  // Ô "Hải quan" của D7 dùng cùng nhãn "Đủ" / "Chưa đủ" với khối đổi cờ.
  await expect(first.locator('[data-field="customs"]')).toHaveText(common.containerFacts.customs.CLEARED)
  await expect(first.locator('[data-slot="visit-held-reasons"] li')).toHaveText(['Container còn cảnh báo mở: Sai seal.'])
  // Còn cảnh báo mở: vẫn "Bị giữ".
  await expect(first.locator('[data-slot="visit-condition"] [data-slot="chip"][data-variant="blocked"]')).toHaveText(c.detail.held)

  // Gỡ cảnh báo: ô lý do mở ngay dưới dòng; gỡ xong cảnh báo biến mất, hết "Bị giữ".
  await alertRow.getByRole('button', { name: common.containerFacts.alert.open, exact: true }).click()
  await expect(reason).toBeFocused()
  await fillReason(page, 'Đã kiểm lại seal')
  await alertRow.getByRole('button', { name: common.containerFacts.alert.submit, exact: true }).click()
  await expect(notice).toHaveText(fill(common.containerFacts.alert.done, { kind: common.yardBlock.alertKinds.SEAL_MISMATCH }))
  await expect(first.locator('[data-slot="alert"]')).toHaveCount(0)
  await expect(first.locator('[data-slot="visit-condition"] [data-slot="chip"][data-variant="success"]')).toHaveText(
    c.detail.eligible.load,
  )
  expect(posts.map((request) => new URL(request.url()).pathname)).toEqual([
    `${LIST_PATH}/${latestId}/customs-status`,
    `${LIST_PATH}/${latestId}/alerts/501/resolve`,
  ])
  expect(posts[0].postDataJSON()).toEqual({ status: 'CLEARED', reason: 'Hải quan đã thông quan tờ khai' })
  expect(posts.every((request) => Boolean(request.headers()['idempotency-key']))).toBe(true)
  await context.close()

  // Quản lý: cùng container bị giữ, không có nút nào (ẩn hẳn, không nút xám).
  const manager = await openAs(browser, 'MANAGER')
  await mockContainers(manager.page, { lookup: (number) => (number === 'TCXU0759543' ? { json: twoVisits() } : NOT_FOUND) })
  await manager.page.goto('/container/TCXU0759543')
  await expect(visits(manager.page).first().locator('[data-slot="visit-alerts"]')).toContainText(
    common.yardBlock.alertKinds.SEAL_MISMATCH,
  )
  await expect(manager.page.getByRole('button', { name: common.containerFacts.customs.open })).toHaveCount(0)
  await expect(manager.page.getByRole('button', { name: common.containerFacts.alert.open })).toHaveCount(0)
  await manager.context.close()
})

test('404: số hợp lệ chưa vào cảng thì "Chưa có lượt nào của …" và link về danh sách; số sai chữ số kiểm tra báo câu của ô số, không gọi API', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const lookups: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.pathname.startsWith(`${LIST_PATH}/`)) lookups.push(url.pathname)
  })
  await mockContainers(page, {})
  await page.goto(`/container/${NUMBERS[2]}`)
  await expect(page.getByRole('status').filter({ hasText: fill(c.detail.notFound, { number: display(NUMBERS[2]) }) })).toBeVisible()
  await page.getByRole('link', { name: c.detail.backToList, exact: true }).click()
  await expect(page).toHaveURL(/\/container$/)
  await expect(heading(page)).toHaveText(common.shell.screens.container)

  lookups.length = 0
  await page.goto('/container/TCXU0759544')
  await expect(heading(page)).toHaveText('TCXU 075954 4')
  await expect(page.getByRole('alert').filter({ hasText: c.number.checkDigit })).toBeVisible()
  await expect(page.getByRole('link', { name: c.detail.backToList, exact: true })).toBeVisible()
  expect(lookups).toEqual([])
  await context.close()
})

test('từ D2: bấm "Xem container" ở panel ô mở /container/<số> không tải lại trang', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockContainers(page, { lookup: (number) => (number === 'TCXU0759543' ? { json: twoVisits() } : NOT_FOUND) })
  const box = {
    id: 1,
    number: 'TCXU0759543',
    number_display: 'TCXU 075954 3',
    serial: '075954',
    kind: 'GP',
    direction: 'EXPORT',
    customs_status: 'CLEARED',
    load_eligible: true,
    deliver_eligible: false,
    held: false,
    held_reasons: [],
    open_alerts: [],
    imdg_class: null,
    set_temperature_c: null,
    pod: 'SGSIN',
    vessel_visit: null,
    vgm_kg: 21800,
  }
  const summary = { code: 'F5', side: 'F', direction: 'EXPORT', special_zone: 'NONE', rows: 6, bays: 75, tier_limit: 4, capacity: 1800, occupied: 1, fill_percent: 0 }
  await page.route(
    (url) => url.pathname.startsWith('/api/yard/blocks/'),
    (route) => {
      const bay = new URL(route.request().url()).pathname.split('/')[6]
      if (bay === undefined) {
        const bays = Array.from({ length: 75 }, (_, index) => ({ bay: index + 1, capacity: 24, occupied: index === 30 ? 1 : 0, reserved: 0, fill_percent: index === 30 ? 4.1 : 0 }))
        return route.fulfill({ json: { block: summary, bays, generated_at: new Date().toISOString() } })
      }
      return route.fulfill({
        json: {
          bay: 31,
          block: summary,
          rows: 6,
          tiers: 4,
          tier_limit: 4,
          generated_at: new Date().toISOString(),
          cells: [
            {
              slot: slotJson('F5-31-1-1'),
              kind: 'OCCUPIED',
              container: box,
              holder_order_id: null,
              position: { cause: 'SEED', occurred_at: CREATED_AT, suggestion_source: null },
            },
          ],
        },
      })
    },
  )
  await page.goto('/bai/F5/31?o=1-1')
  // Dấu trên `window`: tải lại trang thì mất.
  await page.evaluate('window.d7Marker = true')
  const panel = page.getByRole('region', { name: common.yardBlock.panel.heading })
  await panel.getByRole('link', { name: common.yardBlock.panel.viewContainer }).click()
  await expect(page).toHaveURL(/\/container\/TCXU0759543$/)
  await expect(heading(page)).toHaveText('TCXU 075954 3')
  expect(await page.evaluate<boolean>('window.d7Marker === true')).toBe(true)
  await context.close()
})

test('quyền: GATE mở /container và /container/<số> thấy X1 không có quyền, không gọi API; không có ô tìm, không có link tới D7 (mục "Container" của GATE là G5)', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  const calls: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.pathname.startsWith(LIST_PATH)) calls.push(url.pathname)
  })
  await page.goto('/cho-duyet')
  await expect(searchBox(page)).toHaveCount(0)
  for (const path of ['/container', '/container/TCXU0759543']) {
    await page.goto(path)
    await expect(heading(page)).toHaveText(common.x1.forbidden.heading)
    await expect(searchBox(page)).toHaveCount(0)
    // Không có link tới D7; mục "Container" của GATE là G5 (/tra-cuu-container, story 3.4 phần B).
    await expect(page.locator('a[href="/container"]')).toHaveCount(0)
    await expect(
      page
        .getByRole('navigation', { name: common.shell.mainNav })
        .getByRole('link', { name: common.shell.screens['tra-cuu-container'], exact: true }),
    ).toHaveAttribute('href', '/tra-cuu-container')
  }
  expect(calls).toEqual([])
  await context.close()

  // Điều độ/Quản trị và Quản lý: mục menu "Container" sau "Tổng quan bãi", "Kế hoạch tàu" (D3, story 6.2
  // phần B; chỉ Điều độ/Quản trị), "Hàng đợi" (D5, story 4.4 phần B) và "Lượt xe" (D6, story 5.10 phần B).
  // Quản lý: nhóm "Báo cáo" (màn đầu S1) đứng đầu menu, trước "Tổng quan bãi".
  for (const role of ['DISPATCHER_ADMIN', 'MANAGER'] as const) {
    const session = await openAs(browser, role)
    await session.page.goto('/bai')
    const links = session.page.getByRole('navigation', { name: common.shell.mainNav }).getByRole('link')
    const expected = [
      ...(role === 'MANAGER' ? [common.shell.groups['bao-cao']] : []),
      common.shell.screens.bai,
      ...(role === 'DISPATCHER_ADMIN' ? [common.shell.screens['ke-hoach-tau']] : []),
      common.shell.screens['hang-doi'],
      common.shell.screens['luot-xe-cong'],
      common.shell.screens.container,
    ]
    for (const [index, label] of expected.entries()) await expect(links.nth(index)).toHaveText(label)
    await expect(searchBox(session.page)).toBeVisible()
    await session.context.close()
  }
})

test('không cuộn ngang ở 1280px: danh sách và trang một số', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { width: 1280, height: 800 })
  await mockContainers(page, {
    list: () => ({ json: { count: 6, items: NUMBERS.map((number) => itemJson(number, { vessel_visit: { id: 9, label: 'MIS ANNA MARIA KONSTANTINOPOLIS / 245N-EXTRA' } })) } }),
    lookup: () => ({ json: twoVisits() }),
  })
  await page.goto('/container')
  await expect(bodyRows(page)).toHaveCount(6)
  expect(await horizontalOverflow(page)).toBe(0)
  await page.goto('/container/TCXU0759543')
  await expect(visits(page)).toHaveCount(2)
  expect(await horizontalOverflow(page)).toBe(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// API thật, dữ liệu e2e cố định (seed_e2e_containers)
// ---------------------------------------------------------------------------------------

test('API thật: Quản lý gõ `/` rồi `EZEU` ở /bai thì tới danh sách lọc theo đoạn đó; gõ đủ số A thì tới trang số A; Back về /bai', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await page.goto('/bai')
  await expect(heading(page)).toBeFocused()
  await page.keyboard.press('/')
  await page.keyboard.type('ezeu')
  await expect(page).toHaveURL(/\/container\?so=EZEU$/)
  await expect(heading(page)).toHaveText(common.shell.screens.container)
  // Con trỏ vẫn ở ô tìm để gõ tiếp; ô số của trang theo cùng đoạn.
  await expect(searchBox(page)).toBeFocused()
  await expect(searchBox(page)).toHaveValue('ezeu')
  await expect(numberInput(page)).toHaveValue('EZEU')
  // Danh sách thật: A (lượt trong bãi) và B (bị giữ); lượt cũ đã rời của A không hiện (mặc định).
  const rowA = bodyRows(page).filter({ has: page.getByRole('link', { name: new RegExp(display(E2E_A)) }) })
  const rowB = bodyRows(page).filter({ has: page.getByRole('link', { name: new RegExp(display(E2E_B)) }) })
  await expect(rowA).toHaveCount(1)
  await expect(rowB).toHaveCount(1)
  await expect(rowA.getByRole('cell').nth(1)).toHaveText(c.stages.IN_YARD)
  await expect(rowA.getByRole('cell').nth(6)).toHaveText(c.list.eligible)
  await expect(rowB.getByRole('cell').nth(6)).toHaveText(c.list.held)

  await page.keyboard.type(' 000001 6')
  await expect(page).toHaveURL(new RegExp(`/container/${E2E_A}$`))
  await expect(heading(page)).toHaveText(display(E2E_A))
  await page.goBack()
  await expect(page).toHaveURL(/\/bai$/)
  await context.close()
})

test('API thật: trang số A có hai lượt (trong bãi mở sẵn, đã rời gập) và dòng thời gian khớp GET /api/containers/{number}', async ({
  browser,
}) => {
  // Ô của lượt trong bãi đọc một lần ở đầu: luồng thật của e2e/cabin.spec.ts không được dời A giữa chừng
  // (e2e/locks.ts).
  test.setTimeout(ACQUIRE_TIMEOUT_MS + 2 * 60_000)
  const releaseContainers = await acquireLock(E2E_CONTAINERS_LOCK)
  try {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const response = await context.request.get(`${LIST_PATH}/${E2E_A}`)
    expect(response.status(), 'chạy manage.py seed_e2e_containers trước e2e').toBe(200)
    const lookup = (await response.json()) as ReturnType<typeof twoVisits>
    expect(lookup.visits.map((visit) => visit.stage)).toEqual(['IN_YARD', 'DEPARTED'])
    const [current, old] = lookup.visits

    await page.goto(`/container/${E2E_A}`)
    await expect(visits(page)).toHaveCount(2)
    await expect(visits(page).first().locator('[data-field="slot"]')).toHaveText(current.slot!.code)
    await expect(visits(page).first().locator('[data-slot="chip"][data-variant="success"]')).toHaveText(c.detail.eligible.load)
    const older = visits(page).nth(1)
    await expect(older.getByRole('button')).toHaveAttribute('aria-expanded', 'false')
    await older.getByRole('button').click()
    const [place, move] = old.events
    const timeline = c.detail.timeline
    await expect(milestones(page, older).locator('[data-slot="milestone-label"]')).toHaveText([
      timeline.created,
      fill(timeline.place, { slot: place.dst!.code }),
      fill(timeline.move, { from: move.src!.code, to: move.dst!.code }),
      timeline.removeVESSEL,
    ])
    await expect(milestones(page, older).nth(1).locator('[data-slot="milestone-meta"]')).toContainText(
      common.yardBlock.panel.causes.SEED,
    )

    // Số B: bị giữ vì chưa thông quan.
    await page.goto(`/container/${E2E_B}`)
    await expect(visits(page)).toHaveCount(1)
    await expect(visits(page).first().locator('[data-slot="chip"][data-variant="blocked"]')).toHaveText(c.detail.held)
    await expect(visits(page).first().locator('[data-slot="visit-held-reasons"] li')).toHaveCount(1)
    await context.close()
  } finally {
    releaseContainers()
  }
})
