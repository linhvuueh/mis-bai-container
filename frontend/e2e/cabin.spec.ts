import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import {
  expect,
  test,
  type APIResponse,
  type Browser,
  type BrowserContext,
  type Locator,
  type Page,
  type Route,
} from '@playwright/test'

import type { CabinActionOut, CabinOrderOut, CabinOrdersOut, MeShiftOut, OrderStatus } from '../src/client/types.gen.ts'
import { COOLDOWN_MS } from '../src/features/cabin/cabin-orders.ts'
import { currentShift } from '../src/features/cabin/shift-label.ts'
import { containerCheckDigit } from '../src/lib/container-number.ts'
import { ACQUIRE_TIMEOUT_MS, acquireLock, E2E_CONTAINERS_LOCK, RTG_SHIFT_LOCK } from './locks.ts'

// I/O Matrix story 4.5 phần B: R1 · Cabin RTG có lệnh: thẻ lệnh hiện tại (order-card), tối đa 3 dòng xem
// trước, thanh đáy một nút chính ("Bắt đầu" → "Hoàn thành"), kết quả và lỗi của hai thao tác.
//
// - Mọi dòng của I/O Matrix (trừ "Luồng thật") dùng GET /api/cabin/orders, POST
//   /api/work-orders/{id}/start|complete giả (page.route) và GET /api/me thật nhưng thay `shift` bằng
//   phân công giả RTG-07: không ghi CSDL.
// - Kích thước khung (320, 360×800, 390×844, xoay ngang): không cuộn ngang, vùng chạm ≥ 48px, nút chính
//   cao ≥ 56px, thanh đáy không che dòng cuối.
// - Một test đi tới API thật và có ghi: Điều độ tạo lệnh dời (TRANSFER) cho container e2e EZEU 000001 6
//   sang một ô trống tier 1 cùng bay, gán e2e-rtg vào RTG phụ trách block đó cho ca hiện tại; Lái RTG bấm
//   "Bắt đầu" rồi "Hoàn thành"; D2 thấy container ở ô mới trong ≤ 5 giây. Container đã có lệnh (lệnh e2e
//   chỉ được dọn ở đầu scripts/check.sh e2e), block không có RTG hoạt động, RTG đó còn lệnh khác hay đã có
//   người được gán thì test tự bỏ qua kèm lý do. Phân công được dọn trong `finally`. Test giữ hai khóa
//   của e2e/locks.ts, lấy theo thứ tự: phân công ca của e2e-rtg (e2e/phan-cong-ca.spec.ts cũng gán), rồi
//   container e2e (e2e/block-bay.spec.ts, e2e/container.spec.ts cũng dùng).
//
// Mỗi vai trò đăng nhập một lần mỗi worker (`sessionOf`). Chữ giao diện đọc từ file dịch.

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  errors: { network: string; server: string }
  freshness: { stale: string; refresh: string }
  queue: { source: Record<'MANUAL' | 'SUGGESTION' | 'FALLBACK', string> }
  cabin: {
    idle: string
    maintenance: string
    ordersError: string
    card: { from: string; to: string; sts: string; cutoff: string; next: string }
    action: {
      start: string
      starting: string
      complete: string
      completing: string
      suspended: string
      targetChanged: string
      retry: string
    }
    announce: { started: string; done: string; suspended: string }
  }
  loadError: { retry: string }
}
const cab = common.cabin

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const PHONE = { width: 390, height: 844 }
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
/** Thay đổi hiện trên R1 và D2 trong ≤ 5 giây (NFR-03; poll 3 giây). */
const FRESH = { timeout: 5_000 }
const RTG_USER = 'e2e-rtg'
/** Container e2e cố định đang ở bãi (mis/operations/management/commands/seed_e2e_containers.py). */
const E2E_NUMBER = 'EZEU0000016'
const E2E_DISPLAY = 'EZEU 000001 6'

type RoleKey = 'DISPATCHER_ADMIN' | 'RTG_OPERATOR'
const SESSIONS: Record<RoleKey, { username: string; home: RegExp; viewport: typeof DESKTOP }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: /\/bai$/, viewport: DESKTOP },
  RTG_OPERATOR: { username: RTG_USER, home: /\/cabin$/, viewport: PHONE },
}
const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Tiện ích
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function login(page: Page, username: string) {
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
}

async function sessionOf(browser: Browser, role: RoleKey) {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: SESSIONS[role].viewport })
  const page = await context.newPage()
  await login(page, SESSIONS[role].username)
  await expect(page, role).toHaveURL(SESSIONS[role].home)
  const state = (await context.storageState()).cookies
  cookies.set(role, state)
  await context.close()
  return state
}

async function openAs(browser: Browser, role: RoleKey, viewport = SESSIONS[role].viewport) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport, storageState: { cookies: saved, origins: [] } })
  return { context, page: await context.newPage() }
}

async function csrfHeaders(context: BrowserContext): Promise<Record<string, string>> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  return { 'X-CSRFToken': token! }
}

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

async function box(locator: Locator) {
  const value = await locator.boundingBox()
  expect(value, 'phần tử có khung').not.toBeNull()
  return value!
}

/** Số container hợp lệ (đúng chữ số kiểm tra) từ 10 ký tự đầu, mã chủ sở hữu giả lập. */
function containerNumber(prefix: string): { number: string; display: string } {
  const digit = containerCheckDigit(prefix)
  expect(digit, prefix).not.toBeNull()
  const number = `${prefix}${digit}`
  return { number, display: `${number.slice(0, 4)} ${number.slice(4, 10)} ${number.slice(10)}` }
}

const card = (page: Page) => page.locator('[data-slot=order-card]')
const previews = (page: Page) => page.locator('[data-slot=order-preview]')
const primary = (page: Page) => page.locator('[data-slot=cabin-primary]')
const actionError = (page: Page) => page.locator('[data-slot=cabin-action-error]')
const blockedNote = (page: Page) => page.locator('[data-slot=cabin-blocked]')
const liveRegion = (page: Page) => page.locator('[data-slot=cabin-announcement]')
const actionBar = (page: Page) => page.locator('[data-slot=field-action-bar]')
const statusChip = (page: Page) => card(page).locator('[data-slot=order-status]')

// ---------------------------------------------------------------------------------------
// Dữ liệu giả, cùng dạng CabinOrdersOut, CabinActionOut
// ---------------------------------------------------------------------------------------

const STATUS_LABELS: Record<OrderStatus, string> = {
  PLANNING: 'Đang lập',
  PENDING_APPROVAL: 'Chờ duyệt',
  RELEASED: 'Đã phát hành',
  IN_PROGRESS: 'Đang làm',
  SUSPENDED: 'Tạm dừng',
  DONE: 'Hoàn thành',
  CANCELLED: 'Đã hủy',
}
const MOCK_RTG_ID = 990507
const MOCK_RTG = 'RTG-07'

function slotJson(code: string) {
  const [block_code, bay, row, tier] = code.split('-')
  return { code, block_code, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

const NUMBERS = [
  containerNumber('TCXU075954'),
  containerNumber('MINU483505'),
  containerNumber('VNLU898988'),
  containerNumber('BRVU187916'),
  containerNumber('TCXU922213'),
]

function orderJson(
  id: number,
  status: OrderStatus = 'RELEASED',
  extra: Partial<CabinOrderOut> = {},
): CabinOrderOut {
  const number = NUMBERS[id % NUMBERS.length]
  return {
    id,
    code: `L-${String(id).padStart(4, '0')}`,
    kind: 'TRANSFER',
    kind_label: 'Dời container',
    status,
    status_label: STATUS_LABELS[status],
    container: { id: id + 5000, number: number.number, number_display: number.display },
    source: slotJson(`F5-31-${(id % 6) + 1}-3`),
    target: slotJson(`F6-12-${(id % 6) + 1}-1`),
    target_source: 'MANUAL',
    target_version: 1,
    rtg_id: MOCK_RTG_ID,
    priority_reason: 'Theo thời điểm tạo lệnh.',
    issue: null,
    cut_off: null,
    sts: null,
    started_by_me: false,
    version: 2,
    ...extra,
  }
}

function ordersJson(current: CabinOrderOut | null, next: CabinOrderOut[] = [], count?: number): CabinOrdersOut {
  return { rtg_code: MOCK_RTG, current, next, count: count ?? (current ? 1 + next.length : 0) }
}

const OUTCOME_STATUS: Record<CabinActionOut['outcome'], OrderStatus> = {
  STARTED: 'IN_PROGRESS',
  SUSPENDED: 'SUSPENDED',
  DONE: 'DONE',
}

function actionJson(
  outcome: CabinActionOut['outcome'],
  of: CabinOrderOut,
  reason: CabinActionOut['reason'] = null,
): CabinActionOut {
  return {
    outcome,
    order: {
      id: of.id,
      code: of.code,
      kind: of.kind,
      container: of.container,
      rtg_code: MOCK_RTG,
      status: OUTCOME_STATUS[outcome],
      target: of.target,
      target_source: of.target_source,
      version: of.version + 1,
    },
    reason,
  }
}

function errorJson(code: string, message: string) {
  return { code, message, fields: {} }
}

function shiftJson(rtgStatus: MeShiftOut['rtg_status'] = 'ACTIVE'): MeShiftOut {
  const now = currentShift(Date.now())
  return {
    id: 990601,
    date: now.date,
    shift: now.shift,
    shift_label: now.shift === 'DAY' ? 'Ca ngày' : 'Ca đêm',
    rtg_code: MOCK_RTG,
    rtg_status: rtgStatus,
    blocks: ['F5', 'F6'],
    blocks_label: 'F5–F6',
  }
}

interface ActionCall {
  kind: 'start' | 'complete'
  id: number
  key: string
  body: unknown
}

type ActionHandler = (route: Route, call: ActionCall) => Promise<void>

interface CabinMock {
  /** Phân công giả trong GET /api/me. */
  shift: MeShiftOut | null
  /** Phản hồi của GET /api/cabin/orders. */
  data: CabinOrdersOut
  /** Số lần GET /api/cabin/orders. */
  reads: number
  /** Số lần GET /api/cabin/orders tiếp theo trả 500. */
  failReads: number
  /** Đặt thì GET /api/cabin/orders chờ promise này rồi mới trả. */
  hold: Promise<void> | null
  calls: ActionCall[]
  onStart?: ActionHandler
  onComplete?: ActionHandler
}

/** GET /api/me (thật, thay `shift`), GET /api/cabin/orders và POST start/complete giả. */
async function mockCabin(page: Page, data: CabinOrdersOut, shift: MeShiftOut | null = shiftJson()): Promise<CabinMock> {
  const mock: CabinMock = { shift, data, reads: 0, failReads: 0, hold: null, calls: [] }
  await page.route(
    (url) => url.pathname === '/api/me',
    async (route) => {
      const response = await route.fetch()
      const json = (await response.json()) as Record<string, unknown>
      await route.fulfill({ response, json: { ...json, shift: mock.shift } })
    },
  )
  await page.route(
    (url) => url.pathname === '/api/cabin/orders',
    async (route) => {
      mock.reads += 1
      if (mock.hold) await mock.hold
      // Lần đọc bị trang hủy trong lúc chờ (vd. "Thử lại" chen ngang) thì bỏ qua lỗi trả lời.
      try {
        if (mock.failReads > 0) {
          mock.failReads -= 1
          await route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
        } else {
          await route.fulfill({ json: mock.data })
        }
      } catch {
        // Yêu cầu đã bị hủy.
      }
    },
  )
  await page.route(
    (url) => /^\/api\/work-orders\/\d+\/(start|complete)$/.test(url.pathname),
    async (route) => {
      const request = route.request()
      const [, , , id, kind] = new URL(request.url()).pathname.split('/')
      const call: ActionCall = {
        kind: kind as ActionCall['kind'],
        id: Number(id),
        key: request.headers()['idempotency-key'] ?? '',
        body: request.postDataJSON(),
      }
      mock.calls.push(call)
      const handler = call.kind === 'start' ? mock.onStart : mock.onComplete
      if (handler) return handler(route, call)
      return route.abort()
    },
  )
  return mock
}

/** Một promise và hàm để kết thúc nó. */
function gate(): { promise: Promise<void>; open: () => void } {
  let open = () => {}
  const promise = new Promise<void>((resolve) => {
    open = resolve
  })
  return { promise, open }
}

/** `clock`: cài đồng hồ giả của trang trước khi mở (`page.clock`), để test tự cho giờ trôi. */
async function openCabin(
  browser: Browser,
  data: CabinOrdersOut,
  viewport = PHONE,
  shift?: MeShiftOut | null,
  clock = false,
) {
  const session = await openAs(browser, 'RTG_OPERATOR', viewport)
  if (clock) await session.page.clock.install()
  const mock = await mockCabin(session.page, data, shift === undefined ? shiftJson() : shift)
  await session.page.goto('/cabin')
  return { ...session, mock }
}

/** Dừng đồng hồ giả của trang (đã `clock` khi mở): từ đây giờ chỉ trôi bằng `page.clock.runFor`. */
async function pauseClock(page: Page) {
  const now = await page.evaluate<number>('Date.now()')
  await page.clock.pauseAt(new Date(now + 1000))
}

const isOrdersRead = (url: string) => new URL(url).pathname === '/api/cabin/orders'

// ---------------------------------------------------------------------------------------
// I/O Matrix (giả)
// ---------------------------------------------------------------------------------------

test('có lệnh: thẻ lệnh hiện tại (loại · mã, chip trạng thái, số container, từ → đến, chip nguồn, dòng lý do), 3 dòng xem trước chỉ để xem, nút "Bắt đầu"; LOAD có STS, cut-off, sự cố hiện sau lần poll', async ({
  browser,
}) => {
  const current = orderJson(931)
  const next = [orderJson(932), orderJson(933, 'SUSPENDED', { issue: 'Ô đích đã có container.' }), orderJson(934)]
  const { context, page, mock } = await openCabin(browser, ordersJson(current, next, 6))

  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await expect(card(page)).toHaveAttribute('aria-labelledby', /.+/)
  await expect(card(page).getByRole('heading', { level: 2 })).toHaveText('Dời container · L-0931')
  await expect(statusChip(page)).toHaveText('Đã phát hành')
  await expect(statusChip(page)).toHaveAttribute('data-variant', 'released')
  await expect(card(page).locator('[data-slot=order-container]')).toHaveText(current.container.number_display)
  await expect(card(page).locator('[data-slot=order-source]')).toHaveText(current.source!.code)
  await expect(card(page).locator('[data-slot=order-target]')).toHaveText(current.target!.code)
  await expect(card(page).locator('[data-slot=order-route]')).toContainText(cab.card.from)
  await expect(card(page).locator('[data-slot=order-route]')).toContainText(cab.card.to)
  await expect(card(page).locator('[data-slot=order-target-source]')).toHaveText(common.queue.source.MANUAL)
  await expect(card(page).locator('[data-slot=priority-reason]')).toHaveText(current.priority_reason)
  await expect(card(page).locator('[data-slot=order-issue]')).toHaveCount(0)
  await expect(card(page).locator('[data-slot=order-sts]')).toHaveCount(0)
  await expect(card(page).locator('[data-slot=order-cutoff]')).toHaveCount(0)
  // Thẻ: viền 2px mực, bo 16px, đệm 16px; khối tuyến đường bo 12px, đệm 12px; ô đích 40px.
  // Chuỗi (tsconfig của e2e không có kiểu DOM), như `horizontalOverflow`.
  const style = await page.evaluate<Record<string, string>>(`(() => {
    const element = document.querySelector('[data-slot=order-card]')
    const css = getComputedStyle(element)
    const route = getComputedStyle(element.querySelector('[data-slot=order-route]'))
    const target = getComputedStyle(element.querySelector('[data-slot=order-target]'))
    return {
      border: css.borderTopWidth,
      radius: css.borderTopLeftRadius,
      padding: css.paddingTop,
      routeRadius: route.borderTopLeftRadius,
      routePadding: route.paddingTop,
      targetSize: target.fontSize,
      targetWeight: target.fontWeight,
    }
  })()`)
  expect(style).toEqual({
    border: '2px',
    radius: '16px',
    padding: '16px',
    routeRadius: '12px',
    routePadding: '12px',
    targetSize: '40px',
    targetWeight: '600',
  })

  // Lệnh kế tiếp: đúng 3 dòng, "loại · mã · số container → ô đích", chip khi khác Đã phát hành.
  await expect(page.getByRole('heading', { name: cab.card.next, exact: true })).toBeVisible()
  await expect(previews(page)).toHaveCount(3)
  for (const [index, order] of next.entries()) {
    await expect(previews(page).nth(index)).toContainText(
      `${order.kind_label} · ${order.code} · ${order.container.number_display} → ${cab.card.to} ${order.target!.code}`,
    )
  }
  await expect(previews(page).nth(0).locator('[data-slot=chip]')).toHaveCount(0)
  await expect(previews(page).nth(1).locator('[data-slot=chip][data-variant=paused]')).toHaveText('Tạm dừng')
  await expect(previews(page).nth(2).locator('[data-slot=chip]')).toHaveCount(0)
  // Chỉ để xem: không có gì bấm hay focus được trong dòng.
  await expect(page.locator('[data-slot=order-next]').locator('a, button, input, [tabindex]')).toHaveCount(0)

  await expect(primary(page)).toHaveText(cab.action.start)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  await expect(blockedNote(page)).toHaveCount(0)
  await expect(actionError(page)).toHaveCount(0)

  // Lệnh xếp tàu có cut-off còn 4 giờ (≤ 6 giờ: chip cảnh báo), STS và nguồn MIP, kèm câu sự cố.
  const cutOff = new Date(Date.now() + 4 * 3_600_000).toISOString()
  mock.data = ordersJson(
    { ...current, kind: 'LOAD', kind_label: 'Xếp tàu', cut_off: cutOff, sts: 'QC17', target_source: 'SUGGESTION', issue: 'VGM vượt giới hạn.' },
    next,
    6,
  )
  await expect(card(page).getByRole('heading', { level: 2 })).toHaveText('Xếp tàu · L-0931', FRESH)
  await expect(card(page).locator('[data-slot=order-sts]')).toHaveText(`${cab.card.sts} QC17`)
  await expect(card(page).locator('[data-slot=order-cutoff]')).toHaveAttribute('data-variant', 'warning')
  await expect(card(page).locator('[data-slot=order-cutoff]')).toContainText(/^Cut-off còn (3|4) giờ/)
  await expect(card(page).locator('[data-slot=order-target-source]')).toHaveText(common.queue.source.SUGGESTION)
  await expect(card(page).locator('[data-slot=order-issue]')).toHaveText('VGM vượt giới hạn.')
  expect(mock.calls).toEqual([])
  await context.close()
})

test('bắt đầu đạt (200 STARTED): chip "Đang làm", nút thành "Hoàn thành" và khóa 1 giây (chạm đúp không gửi "Hoàn thành"), thân {target_version, rtg_id} kèm Idempotency-Key, câu "Đã bắt đầu …"', async ({
  browser,
}) => {
  const current = orderJson(931, 'RELEASED', { target_version: 4 })
  const next = [orderJson(932)]
  const { context, page, mock } = await openCabin(browser, ordersJson(current, next), PHONE, undefined, true)
  mock.onStart = async (route) => {
    mock.data = ordersJson({ ...current, status: 'IN_PROGRESS', status_label: 'Đang làm', started_by_me: true }, next)
    await route.fulfill({ json: actionJson('STARTED', current) })
  }
  await expect(primary(page)).toHaveText(cab.action.start)
  // Lần hiện đầu không đọc gì.
  await expect(liveRegion(page)).toHaveText('')
  // Giờ đứng yên: 1 giây khóa chỉ hết khi test cho đồng hồ chạy.
  await pauseClock(page)

  await primary(page).click()
  await expect(statusChip(page)).toHaveText('Đang làm')
  await expect(statusChip(page)).toHaveAttribute('data-variant', 'in-progress')
  await expect(primary(page)).toHaveText(cab.action.complete)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  // Chạm đúp trong lúc khóa: không gửi gì, nút vẫn khóa.
  await primary(page).click({ force: true })
  await primary(page).click({ force: true })
  await page.evaluate('0')
  await page.waitForTimeout(300)
  expect(mock.calls).toHaveLength(1)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  // Gần hết 1 giây vẫn khóa; quá 1 giây thì nhận chạm.
  await page.clock.runFor(COOLDOWN_MS - 100)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await page.clock.runFor(101)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  expect(mock.calls).toHaveLength(1)
  expect(mock.calls[0]).toEqual({
    kind: 'start',
    id: 931,
    key: expect.stringMatching(UUID),
    body: { target_version: 4, rtg_id: MOCK_RTG_ID },
  })
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.started, { code: 'L-0931' }))
  await context.close()
})

test('bắt đầu, bị đè (200 SUSPENDED, BURIED): chip-paused và câu lý do ngay, nút "Bắt đầu" aria-disabled kèm lý do; câu sự cố của máy chủ thay vào sau lần đọc lại', async ({
  browser,
}) => {
  const current = orderJson(931)
  const { context, page, mock } = await openCabin(browser, ordersJson(current, [orderJson(932)]))
  const REASON = 'Container đang bị đè: có container ở tier trên.'
  const SERVER_ISSUE = 'Bị đè bởi container ở tier trên.'
  const reread = gate()
  mock.onStart = async (route) => {
    // Lần đọc lại sau kết quả chờ tới khi test mở: thấy được trạng thái ngay sau kết quả.
    mock.hold = reread.promise
    mock.data = ordersJson(
      { ...current, status: 'SUSPENDED', status_label: 'Tạm dừng', issue: SERVER_ISSUE },
      [orderJson(932)],
    )
    await route.fulfill({ json: actionJson('SUSPENDED', current, { code: 'BURIED', message: REASON }) })
  }
  await primary(page).click()

  await expect(statusChip(page)).toHaveText('Tạm dừng')
  await expect(statusChip(page)).toHaveAttribute('data-variant', 'paused')
  await expect(card(page).locator('[data-slot=order-issue]')).toHaveText(REASON)
  await expect(primary(page)).toHaveText(cab.action.start)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(blockedNote(page)).toHaveText(cab.action.suspended)
  await expect(primary(page)).toHaveAccessibleDescription(cab.action.suspended)
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.suspended, { code: 'L-0931', reason: REASON }))
  await primary(page).click({ force: true })

  mock.hold = null
  reread.open()
  await expect(card(page).locator('[data-slot=order-issue]')).toHaveText(SERVER_ISSUE, FRESH)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  expect(mock.calls).toHaveLength(1)
  await context.close()
})

test('đang gửi "Hoàn thành": "Đang hoàn thành…", aria-busy, giữ kích thước, chạm lần hai không gửi; 200 DONE: câu "Đã hoàn thành …", lệnh kế tiếp lên đầu', async ({
  browser,
}) => {
  const current = orderJson(931, 'IN_PROGRESS', { started_by_me: true })
  const next = [orderJson(932), orderJson(933), orderJson(934)]
  const { context, page, mock } = await openCabin(browser, ordersJson(current, next, 5))
  const answer = gate()
  mock.onComplete = async (route) => {
    await answer.promise
    mock.data = ordersJson(next[0], next.slice(1), 4)
    await route.fulfill({ json: actionJson('DONE', current) })
  }
  await expect(primary(page)).toHaveText(cab.action.complete)
  const before = await box(primary(page))
  expect(before.height).toBeGreaterThanOrEqual(56)

  await primary(page).click()
  await expect(primary(page)).toHaveText(cab.action.completing)
  await expect(primary(page)).toHaveAttribute('aria-busy', 'true')
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  const during = await box(primary(page))
  expect([during.width, during.height]).toEqual([before.width, before.height])
  await primary(page).click({ force: true })
  await primary(page).click({ force: true })
  expect(mock.calls).toHaveLength(1)

  answer.open()
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.done, { code: 'L-0931' }))
  await expect(card(page)).toHaveAttribute('data-order-id', '932')
  await expect(previews(page)).toHaveCount(2)
  await expect(primary(page)).toHaveText(cab.action.start)
  await expect(primary(page)).not.toHaveAttribute('aria-busy')
  expect(mock.calls).toEqual([
    { kind: 'complete', id: 931, key: expect.stringMatching(UUID), body: { target_version: 1, rtg_id: MOCK_RTG_ID } },
  ])
  await context.close()
})

test('ô đích đổi (409 TARGET_CHANGED): câu máy chủ + "Ô đích vừa đổi, đã tải lại lệnh." trong alert, thẻ tải lại ô đích mới; bấm lại gửi target_version mới', async ({
  browser,
}) => {
  const current = orderJson(931)
  const { context, page, mock } = await openCabin(browser, ordersJson(current))
  const MESSAGE = 'Ô đích của lệnh vừa đổi. Xem lại lệnh rồi làm tiếp.'
  const moved = { ...current, target: slotJson('F6-40-4-1'), target_version: 2 }
  mock.onStart = async (route) => {
    mock.data = ordersJson(moved)
    mock.onStart = async (again) => {
      mock.data = ordersJson({ ...moved, status: 'IN_PROGRESS', status_label: 'Đang làm' })
      await again.fulfill({ json: actionJson('STARTED', moved) })
    }
    await route.fulfill({ status: 409, json: errorJson('TARGET_CHANGED', MESSAGE) })
  }
  await expect(card(page).locator('[data-slot=order-target]')).toHaveText(current.target!.code)
  const readsBefore = mock.reads
  await primary(page).click()

  await expect(actionError(page)).toHaveAttribute('role', 'alert')
  await expect(actionError(page)).toHaveText(`${MESSAGE} ${cab.action.targetChanged}`)
  await expect(actionError(page).getByRole('button')).toHaveCount(0)
  await expect(card(page).locator('[data-slot=order-target]')).toHaveText('F6-40-4-1')
  expect(mock.reads).toBeGreaterThan(readsBefore)

  await primary(page).click()
  await expect(statusChip(page)).toHaveText('Đang làm')
  await expect(actionError(page)).toHaveCount(0)
  expect(mock.calls).toHaveLength(2)
  expect(mock.calls[1].body).toEqual({ target_version: 2, rtg_id: MOCK_RTG_ID })
  expect(mock.calls[1].key).toMatch(UUID)
  expect(mock.calls[1].key).not.toBe(mock.calls[0].key)
  await context.close()
})

test('chờ lệnh khác (409 ORDER_WAITING), sai trạng thái (409), không thuộc RTG (403): chỉ câu máy chủ, lệnh không đổi; lệnh hiện tại đổi sang lệnh khác thì dòng lỗi mất', async ({
  browser,
}) => {
  const current = orderJson(931)
  const { context, page, mock } = await openCabin(browser, ordersJson(current, [orderJson(932)]))
  const answers: [number, string, string][] = [
    [409, 'ORDER_WAITING', 'Chờ lệnh L-0930 hoàn thành trước.'],
    [409, 'INVALID_TRANSITION', 'Trạng thái hiện tại không cho phép thao tác này.'],
    [403, 'FORBIDDEN', 'Lệnh này không thuộc RTG của bạn trong ca hiện tại.'],
  ]
  mock.onStart = async (route) => {
    const [status, code, message] = answers[mock.calls.length - 1]
    await route.fulfill({ status, json: errorJson(code, message) })
  }
  for (const [, , message] of answers) {
    await primary(page).click()
    await expect(actionError(page)).toHaveText(message)
    await expect(actionError(page).getByRole('button')).toHaveCount(0)
    await expect(statusChip(page)).toHaveText('Đã phát hành')
    await expect(primary(page)).toHaveText(cab.action.start)
    await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  }
  expect(mock.calls).toHaveLength(3)

  // Lệnh hiện tại đổi (poll): dòng lỗi của lệnh cũ mất.
  mock.data = ordersJson(orderJson(932))
  await expect(card(page)).toHaveAttribute('data-order-id', '932', FRESH)
  await expect(actionError(page)).toHaveCount(0)
  await context.close()
})

test('mạng lỗi, rồi 5xx: câu lỗi kèm "Thử lại"; "Thử lại" gửi lại cùng Idempotency-Key và cùng thân', async ({ browser }) => {
  const current = orderJson(931, 'RELEASED', { target_version: 3 })
  const { context, page, mock } = await openCabin(browser, ordersJson(current))
  const plan: ('abort' | 500 | 200)[] = ['abort', 500, 200]
  mock.onStart = async (route) => {
    const step = plan.shift()
    if (step === 'abort') return route.abort('internetdisconnected')
    if (step === 500) return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
    mock.data = ordersJson({ ...current, status: 'IN_PROGRESS', status_label: 'Đang làm' })
    return route.fulfill({ json: actionJson('STARTED', current) })
  }
  await primary(page).click()
  await expect(actionError(page)).toContainText(common.errors.network)
  const retry = actionError(page).getByRole('button', { name: cab.action.retry, exact: true })
  await expect(retry).toBeVisible()
  expect((await box(retry)).height).toBeGreaterThanOrEqual(48)
  await retry.click()
  await expect(actionError(page)).toContainText(common.errors.server)
  await retry.click()
  await expect(statusChip(page)).toHaveText('Đang làm')
  await expect(actionError(page)).toHaveCount(0)
  expect(mock.calls).toHaveLength(3)
  expect(mock.calls[0].key).toMatch(UUID)
  for (const call of mock.calls) {
    expect(call.key).toBe(mock.calls[0].key)
    expect(call.body).toEqual({ target_version: 3, rtg_id: MOCK_RTG_ID })
  }
  await context.close()
})

test('không có lệnh (count 0): "Chưa có lệnh cho RTG-07…" như 4.1B, không có thanh đáy; RTG bảo trì: dải cảnh báo, lệnh Đang làm còn giữ RTG vẫn hiện để làm xong', async ({
  browser,
}) => {
  const { context, page, mock } = await openCabin(browser, ordersJson(null))
  const idle = fill(cab.idle, { rtg: MOCK_RTG })
  await expect(page.getByRole('main').getByText(idle, { exact: true })).toBeVisible()
  await expect(page.locator('[data-cabin-state=idle]')).toBeVisible()
  await expect(page.locator('[data-slot=container-outline]')).toBeVisible()
  await expect(card(page)).toHaveCount(0)
  await expect(primary(page)).toHaveCount(0)
  await expect(actionBar(page)).toHaveCount(0)

  // RTG bảo trì, không lệnh: chỉ dải.
  mock.shift = shiftJson('MAINTENANCE')
  const maintenance = fill(cab.maintenance, { rtg: MOCK_RTG })
  const banner = page.getByRole('main').locator('[data-slot=banner][data-variant=warning]')
  await expect(banner).toHaveText(maintenance, FRESH)
  await expect(page.getByRole('main').getByText(idle, { exact: true })).toHaveCount(0)
  await expect(card(page)).toHaveCount(0)

  // Lệnh Đang làm giữ RTG khi RTG chuyển bảo trì: dải và thẻ, nút "Hoàn thành".
  mock.data = ordersJson(orderJson(931, 'IN_PROGRESS', { started_by_me: true }))
  await expect(card(page)).toHaveAttribute('data-order-id', '931', FRESH)
  await expect(banner).toBeVisible()
  await expect(primary(page)).toHaveText(cab.action.complete)
  // Chỉ một phần tử mang trạng thái màn (e2e/shell.spec.ts kiểm `[data-cabin-state]`).
  await expect(page.getByRole('main').locator('[data-cabin-state]')).toHaveCount(1)
  await context.close()
})

test('độ mới: lệnh không tải lại được (ca vẫn tải được) thì dòng độ mới báo dữ liệu có thể đã cũ; "Làm mới" đọc lại hàng đợi lệnh', async ({
  browser,
}) => {
  const { context, page, mock } = await openCabin(browser, ordersJson(orderJson(931)), PHONE, undefined, true)
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  const stale = page.locator('[data-slot=freshness]').getByText(common.freshness.stale, { exact: true })
  await expect(page.locator('[data-slot=freshness-age]')).toBeVisible()
  await expect(stale).toHaveCount(0)
  await pauseClock(page)

  // Từ lần poll kế tiếp, GET /api/cabin/orders lỗi 500; GET /api/me vẫn trả bình thường.
  mock.failReads = 1_000
  const failed = page.waitForResponse((response) => isOrdersRead(response.url()) && response.status() === 500)
  await page.clock.runFor(3_001)
  await failed
  await page.evaluate('0')
  // Quá 15 giây không cập nhật được (STALE_AFTER_MS): "Dữ liệu có thể đã cũ…", thẻ vẫn giữ.
  await page.clock.runFor(16_000)
  await expect(stale).toBeVisible()
  await expect(page.locator('[data-slot=freshness-age]')).toHaveCount(0)
  await expect(card(page)).toHaveAttribute('data-order-id', '931')

  // "Làm mới" đọc lại hàng đợi lệnh.
  mock.failReads = 0
  const reread = page.waitForRequest((request) => isOrdersRead(request.url()))
  const before = mock.reads
  await page.locator('[data-slot=freshness]').getByRole('button', { name: common.freshness.refresh, exact: true }).click()
  await reread
  await expect.poll(() => mock.reads).toBeGreaterThan(before)
  await context.close()
})

test('tải lỗi trước lần dữ liệu đầu: "Không tải được hàng đợi lệnh." kèm "Thử lại" (cỡ hiện trường); "Thử lại" tải được thì hiện lệnh', async ({
  browser,
}) => {
  const session = await openAs(browser, 'RTG_OPERATOR')
  const mock = await mockCabin(session.page, ordersJson(orderJson(931)))
  mock.failReads = 1
  const { page, context } = session
  await page.goto('/cabin')
  const alert = page.getByRole('main').getByRole('alert')
  await expect(alert).toContainText(cab.ordersError)
  const retry = alert.getByRole('button', { name: common.loadError.retry, exact: true })
  expect((await box(retry)).height).toBeGreaterThanOrEqual(48)
  await retry.click()
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await expect(alert).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Kích thước khung
// ---------------------------------------------------------------------------------------

const FRAMES = [
  { name: '320 (cỡ hiển thị lớn)', viewport: { width: 320, height: 640 }, landscape: false },
  { name: '360×800', viewport: { width: 360, height: 800 }, landscape: false },
  { name: '390×844', viewport: { width: 390, height: 844 }, landscape: false },
  { name: 'xoay ngang 844×390', viewport: { width: 844, height: 390 }, landscape: true },
]

for (const frame of FRAMES) {
  test(`khung ${frame.name}: thẻ, 3 dòng xem trước và nút đều thấy được, không cuộn ngang, vùng chạm ≥ 48px (nút chính ≥ 56px), thanh đáy không che dòng cuối`, async ({
    browser,
  }) => {
    const current = orderJson(931, 'SUSPENDED', {
      kind: 'LOAD',
      kind_label: 'Xếp tàu',
      issue: 'Ô đích đã có container, chờ Điều độ/Quản trị chọn ô mới.',
      cut_off: new Date(Date.now() + 30 * 3_600_000).toISOString(),
      sts: 'QC17',
      target: slotJson('H12-75-6-5'),
      priority_reason: 'Xếp tàu Sông Hậu 2611W, cut-off còn 30 giờ.',
    })
    const next = [orderJson(932, 'SUSPENDED'), orderJson(933), orderJson(934, 'IN_PROGRESS')]
    const { context, page } = await openCabin(browser, ordersJson(current, next), frame.viewport)
    await expect(card(page)).toBeVisible()
    await expect(previews(page)).toHaveCount(3)
    await expect(blockedNote(page)).toBeVisible()
    expect(await horizontalOverflow(page), frame.name).toBeLessThanOrEqual(0)

    for (const target of [card(page), ...[0, 1, 2].map((index) => previews(page).nth(index)), primary(page)]) {
      await target.scrollIntoViewIfNeeded()
      await expect(target).toBeInViewport()
    }
    expect((await box(primary(page))).height, 'nút chính').toBeGreaterThanOrEqual(56)
    for (const index of [0, 1, 2]) {
      expect((await box(previews(page).nth(index))).height, `dòng ${index + 1}`).toBeGreaterThanOrEqual(48)
    }
    // Không chữ nào tràn khỏi thẻ.
    const cardBox = await box(card(page))
    for (const slot of ['order-container', 'order-target', 'order-source']) {
      const inner = await box(card(page).locator(`[data-slot=${slot}]`))
      expect(inner.x + inner.width, slot).toBeLessThanOrEqual(cardBox.x + cardBox.width + 0.5)
    }

    if (frame.landscape) {
      // Xoay ngang: nút ở cột phải, cạnh nội dung.
      const button = await box(primary(page))
      expect(button.x, 'nút ở cột phải').toBeGreaterThanOrEqual(cardBox.x + cardBox.width)
    } else {
      // Cuộn hết trang: dòng cuối nằm trên thanh đáy cố định.
      await page.evaluate('window.scrollTo(0, document.documentElement.scrollHeight)')
      const last = await box(previews(page).nth(2))
      const bar = await box(actionBar(page))
      expect(last.y + last.height, 'dòng cuối không nằm dưới thanh đáy').toBeLessThanOrEqual(bar.y + 0.5)
    }
    await context.close()
  })
}

// ---------------------------------------------------------------------------------------
// API thật, có ghi
// ---------------------------------------------------------------------------------------

interface SlotJson {
  code: string
  block_code: string
  bay: number
  row: number
  tier: number
}

async function okJson<T>(response: APIResponse, label: string): Promise<T> {
  expect(response.ok(), `${label}: ${response.status()} ${await response.text()}`).toBe(true)
  return (await response.json()) as T
}

test('API thật, luồng chính: Điều độ tạo lệnh dời cho container e2e, gán e2e-rtg vào RTG của block; R1 "Bắt đầu" → "Hoàn thành"; D2 thấy container ở ô mới trong ≤ 5 giây', async ({
  browser,
}) => {
  // Gồm thời gian chờ hai khóa, mỗi khóa tối đa ACQUIRE_TIMEOUT_MS (e2e/phan-cong-ca.spec.ts giữ phân
  // công của e2e-rtg suốt file). Thứ tự khóa theo e2e/locks.ts: phân công trước, container sau.
  test.setTimeout(2 * ACQUIRE_TIMEOUT_MS + 3 * 60_000)
  const releaseShift = await acquireLock(RTG_SHIFT_LOCK)
  let releaseContainers: (() => void) | undefined
  const contexts: BrowserContext[] = []
  let admin: BrowserContext | undefined
  let rtgUserId = 0
  try {
    releaseContainers = await acquireLock(E2E_CONTAINERS_LOCK)
    const opened = await openAs(browser, 'DISPATCHER_ADMIN')
    admin = opened.context
    contexts.push(admin)
    const adminPage = opened.page

    // Container e2e A: lượt đang ở bãi và ô của nó.
    const lookup = await okJson<{ visits: { id: number; slot: SlotJson | null }[] }>(
      await admin.request.get(`/api/containers/${E2E_NUMBER}`),
      'chạy manage.py seed_e2e_containers trước e2e',
    )
    const visit = lookup.visits.find((item) => item.slot !== null)
    expect(visit, `${E2E_NUMBER} đang ở bãi`).toBeDefined()
    const source = visit!.slot!
    const bay = await okJson<{ cells: { slot: SlotJson; active_order: { code: string } | null }[] }>(
      await admin.request.get(`/api/yard/blocks/${source.block_code}/bays/${source.bay}`),
      'GET bay',
    )
    const busy = bay.cells.find((cell) => cell.slot.code === source.code)?.active_order?.code ?? null
    test.skip(
      busy !== null,
      `${E2E_NUMBER} đã có lệnh ${busy} đang hoạt động: lệnh e2e chỉ được dọn ở đầu scripts/check.sh e2e (reset_e2e_work_orders); chạy lại qua check.sh.`,
    )

    // RTG hoạt động phụ trách block nguồn (block làm việc của TRANSFER), chưa có lệnh nào khác.
    const equipment = await okJson<{ items: { code: string; type: string; status: string; blocks: string[] }[] }>(
      await admin.request.get('/api/equipment'),
      'GET /api/equipment',
    )
    const rtg = equipment.items.find(
      (item) => item.type === 'RTG' && item.status === 'ACTIVE' && item.blocks.includes(source.block_code),
    )
    test.skip(!rtg, `Block ${source.block_code} của container e2e không có RTG hoạt động phụ trách: lệnh không tới cabin nào.`)
    const rtgCode = rtg!.code
    const queue = await okJson<{ items: { code: string }[] }>(
      await admin.request.get(`/api/work-orders/queue?rtg=${encodeURIComponent(rtgCode)}&limit=200`),
      'GET hàng đợi',
    )
    test.skip(
      queue.items.length > 0,
      `${rtgCode} còn lệnh ${queue.items.map((item) => item.code).join(', ')}: lệnh e2e không chắc là lệnh hiện tại ở cabin.`,
    )

    // Gán e2e-rtg vào RTG đó cho ca hiện tại (bỏ phân công còn sót của e2e-rtg trước).
    const accounts = await okJson<{ items: { id: number; username: string }[] }>(
      await admin.request.get('/api/accounts?limit=200'),
      'GET /api/accounts',
    )
    rtgUserId = accounts.items.find((item) => item.username === RTG_USER)?.id ?? 0
    expect(rtgUserId, `tài khoản ${RTG_USER}`).toBeGreaterThan(0)
    await clearAssignments(admin, rtgUserId)
    const now = currentShift(Date.now())
    const assign = await admin.request.post('/api/shift-assignments', {
      headers: { ...(await csrfHeaders(admin)), 'Idempotency-Key': randomUUID() },
      data: { user_id: rtgUserId, rtg_code: rtgCode, date: now.date, shift: now.shift },
    })
    test.skip(assign.status() === 409, `${rtgCode} đã có người được gán ca này: ${await assign.text()}`)
    expect(assign.status(), `gán ${rtgCode}: ${await assign.text()}`).toBe(201)

    // Ô đích: một ô tier 1 trống, đạt HC, cùng bay (A và B vẫn chung một bay cho e2e/block-bay.spec.ts).
    const slots = await okJson<{ slots: { slot: SlotJson; eligible: boolean }[] }>(
      await admin.request.get(
        `/api/work-orders/transfer-slots?container_id=${visit!.id}&block=${source.block_code}&bay=${source.bay}`,
      ),
      'GET transfer-slots',
    )
    const floor = slots.slots.filter((item) => item.eligible && item.slot.tier === 1 && item.slot.code !== source.code)
    expect(floor.length, 'có ô tier 1 trống đạt cho A').toBeGreaterThan(0)
    const target = floor[floor.length - 1].slot
    const created = await admin.request.post('/api/work-orders/transfers', {
      headers: { ...(await csrfHeaders(admin)), 'Idempotency-Key': randomUUID() },
      data: { container_id: visit!.id, target: target.code },
    })
    const order = await okJson<{ id: number; code: string; rtg_code: string | null }>(created, 'tạo lệnh dời')
    expect(created.status()).toBe(201)
    expect(order.rtg_code, 'lệnh nhận RTG của block').toBe(rtgCode)

    // R1: lệnh e2e là lệnh hiện tại, nút "Bắt đầu".
    const cabin = await openAs(browser, 'RTG_OPERATOR')
    contexts.push(cabin.context)
    const page = cabin.page
    await page.goto('/cabin')
    await expect(card(page)).toHaveAttribute('data-order-id', String(order.id), FRESH)
    await expect(card(page).getByRole('heading', { level: 2 })).toContainText(order.code)
    await expect(card(page).locator('[data-slot=order-container]')).toHaveText(E2E_DISPLAY)
    await expect(card(page).locator('[data-slot=order-source]')).toHaveText(source.code)
    await expect(card(page).locator('[data-slot=order-target]')).toHaveText(target.code)
    await expect(card(page).locator('[data-slot=order-target-source]')).toHaveText(common.queue.source.MANUAL)

    // D2 của Điều độ mở ở bay đích: ô đích "Giữ chỗ".
    const cell = adminPage
      .locator('[data-slot="bay-section-frame"]')
      .getByRole('grid')
      .locator(`[data-cell="${target.row}-${target.tier}"]`)
    await adminPage.goto(`/bai/${target.block_code}/${target.bay}`)
    await expect(cell).toHaveAccessibleName(`${target.code}, Giữ chỗ`)

    // Bắt đầu → Đang làm → (hết 1 giây khóa) Hoàn thành.
    await primary(page).click()
    await expect(statusChip(page)).toHaveText('Đang làm')
    await expect(liveRegion(page)).toHaveText(fill(cab.announce.started, { code: order.code }))
    await expect(primary(page)).toHaveText(cab.action.complete)
    await expect(primary(page)).not.toHaveAttribute('aria-disabled', { timeout: 3_000 })
    await primary(page).click()
    await expect(liveRegion(page)).toHaveText(fill(cab.announce.done, { code: order.code }))

    // D2 thấy container ở ô mới trong ≤ 5 giây; cabin về "chưa có lệnh".
    await expect(cell).toHaveAccessibleName(new RegExp(`^${target.code}, ${E2E_DISPLAY}`), FRESH)
    await expect(page.getByRole('main').getByText(fill(cab.idle, { rtg: rtgCode }), { exact: true })).toBeVisible(FRESH)
  } finally {
    // Dọn lỗi (bỏ gán, đóng context) vẫn nhả cả hai khóa.
    try {
      if (admin && rtgUserId > 0) await clearAssignments(admin, rtgUserId)
    } finally {
      try {
        for (const context of contexts) await context.close()
      } finally {
        releaseContainers?.()
        releaseShift()
      }
    }
  }
})

/** Bỏ mọi phân công còn bỏ được của e2e-rtg. */
async function clearAssignments(context: BrowserContext, userId: number) {
  const list = await okJson<{ items: { id: number; removable: boolean }[] }>(
    await context.request.get(`/api/shift-assignments?user_id=${userId}`),
    'GET /api/shift-assignments',
  )
  for (const item of list.items) {
    if (!item.removable) continue
    const response = await context.request.post(`/api/shift-assignments/${item.id}/remove`, {
      headers: { ...(await csrfHeaders(context)), 'Idempotency-Key': randomUUID() },
      data: { reason: 'Dọn dữ liệu e2e' },
    })
    expect([204, 404], `bỏ gán ${item.id}: ${await response.text()}`).toContain(response.status())
  }
}
