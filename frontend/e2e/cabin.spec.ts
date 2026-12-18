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

import type {
  CabinActionOut,
  CabinOrderOut,
  CabinOrdersOut,
  IncidentOut,
  MeShiftOut,
  OrderStatus,
  WorkOrderOut,
} from '../src/client/types.gen.ts'
import { COOLDOWN_MS } from '../src/features/cabin/cabin-orders.ts'
import { cabinHeaderTitle, currentShift } from '../src/features/cabin/shift-label.ts'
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
// I/O Matrix story 4.6 phần A (giả, không ghi CSDL): mất mạng (`context.setOffline` kèm API giả trả lỗi
// mạng), dữ liệu cũ (poll 5xx quá 15 giây, `page.clock`), kết nối lại, bỏ dải, đang gửi khi mất mạng, bảo
// trì + mất kết nối, lệnh tạm dừng + mất kết nối, Wake Lock (`navigator.wakeLock` giả); khung 320 và xoay
// ngang có dải mất kết nối. POST gửi đi đếm qua sự kiện `request` của trang.
//
// I/O Matrix story 4.6 phần B (giả, không ghi CSDL): lệnh mới (dải "Lệnh mới", câu đọc một lần, rung qua
// `navigator.vibrate` giả, chip "Mới"), đang chạm, chạm lại, lệnh đang làm, lệnh chen lên đầu, đổi nội dung,
// hoàn thành của chính mình, lần đầu, dải mất; khung 320 có dải. Đổi `mock.data` lúc chạy, giờ trôi bằng
// `page.clock` (nhịp poll 3 giây, bỏ giữ 1 giây sau khi thả tay), chạm bằng `page.mouse`.
//
// I/O Matrix story 4.7 phần B (giả, không ghi CSDL): bước "Báo sự cố" (POST /api/work-orders/{id}/incident giả,
// `mock.onIncident`): mở bước hai, gửi được (kèm đang chạm danh sách, chạm đúp chỉ một POST), "Khác" thiếu
// ghi chú (và 422 tại `note`), hủy, ô đích đổi, mất kết nối, lệnh đang làm, lệnh tạm dừng, lỗi mạng/5xx, sai
// trạng thái/403, lệnh hiện tại đổi khi bước hai mở; khung 320 và xoay ngang khi bước hai mở. Chip của lệnh
// Tạm dừng là "Tạm dừng · chờ Điều độ chọn ô mới" ở mọi test.
//
// R1 máy tính (01/12/2026, giả, không ghi CSDL): ở 1440×900 top bar có nav "Cabin RTG", dòng phụ RTG · block
// · ca, khung `page`, hai cột, nút cỡ app ngay dưới thẻ, "Bắt đầu" bấm được; bước "Báo sự cố" và đổi cỡ 1440 ↔
// 390 giữ bước hai đang mở; chạm thẻ vẫn giữ danh sách, dải "Lệnh mới" ở cột phải; 1024 và 1280 không cuộn
// ngang; chưa gán RTG (câu cỡ app); không có lệnh kế tiếp ("Chưa có lệnh kế tiếp."); cột phải cao hơn thẻ
// thì hàng nút vẫn sát dưới thẻ.
//
// I/O Matrix story 4.8 phần C (giả, không ghi CSDL): ô đích đổi (chip "Đã đổi", ô cũ gạch ngang, dòng "Ô đích
// đổi: … · Misu", nút "Đã xem", vùng assertive đọc một lần, rung qua `navigator.vibrate` giả, "Hoàn thành"
// aria-disabled kèm lý do; không có vibrate thì không lỗi), "Đã xem" (POST /api/work-orders/{id}/ack-target giả,
// `mock.onAck`: một POST kèm Idempotency-Key, phần báo mất, câu polite, focus về nút chính), đổi tiếp, ô vừa đổi
// khi xem (409 TARGET_CHANGED), 403 và lỗi mạng/5xx của "Đã xem", mất kết nối, lần đầu (không đọc), dòng xem
// trước (chip "Đã đổi"), máy chủ chặn "Hoàn thành" (409 TARGET_NOT_ACKED); ở 390×844, thêm một ca ở 1440×900.
//
// I/O Matrix story 5.6 phần B (giả, không ghi CSDL): lệnh đảo hiện tại bước 1/2 ("Đảo 1/2 cho L-0931" ngay
// dưới dòng đầu, mã lệnh chữ mono), dòng xem trước của lệnh đảo bước 2/2 (chữ chuỗi thay nhãn loại), lệnh
// được phục vụ khi chuỗi xong ("Đã đảo 2/2 · container ở tier trên cùng"), lệnh thường không có dòng đảo; khung
// 320 có lệnh đảo.
//
// I/O Matrix story 4.11 phần B (giả, không ghi CSDL; POST /api/work-orders/{id}/undo giả, `mock.onUndo`;
// /api/meta thật với `cabin_undo_seconds` cố định 5): sau "Hoàn thành" nút "Hoàn tác" chiếm chỗ nút chính 5
// giây (khóa 1 giây đầu), rồi "Bắt đầu" lệnh kế (khóa 1 giây); hết lệnh thì nút ở dưới khối "chưa có lệnh";
// hoàn tác đạt (câu polite, lệnh quay lại Đang làm ở thẻ hiện tại, nút "Hoàn thành"); 409 UNDO_NOT_ALLOWED
// (dải lý do còn qua lần poll, mất khi "Đóng"); lỗi mạng ("Thử lại" cùng key); mất kết nối (aria-disabled kèm
// dòng lý do, không gửi); khung 320, 360×800, 390×844, xoay ngang. Giờ trôi bằng `page.clock`.
//
// Mỗi vai trò đăng nhập một lần mỗi worker (`sessionOf`). Chữ giao diện đọc từ file dịch.

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  errors: { network: string; server: string }
  freshness: { stale: string; refresh: string }
  queue: { source: Record<'MANUAL' | 'SUGGESTION' | 'FALLBACK', string>; loadTarget: string }
  cabin: {
    idle: string
    unassigned: string
    maintenance: string
    ordersError: string
    card: {
      from: string
      to: string
      sts: string
      cutoff: string
      next: string
      noNext: string
      reshuffle: string
      reshuffled: string
    }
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
    connection: { lost: string; reconnected: string; blocked: string }
    live: {
      one: string
      many: string
      new: string
      position: Record<'current' | 'next' | 'second' | 'third' | 'queue', string>
    }
    incident: {
      report: string
      title: string
      kindLegend: string
      kind: Record<'SLOT_TAKEN' | 'WRONG_POSITION' | 'OTHER', string>
      noteLabel: string
      cancel: string
      submit: string
      submitting: string
      needKind: string
      needNote: string
      announce: string
      paused: string
    }
    targetChange: {
      chip: string
      old: string
      label: string
      ack: string
      acking: string
      acked: string
      blocked: string
      announce: string
    }
    undo: Record<'action' | 'undoing' | 'hint' | 'done' | 'failed' | 'dismiss', string>
  }
  loadError: { retry: string }
  shell: { mainNav: string; screens: { cabin: string }; fieldMenu: { open: string } }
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
const connectionBanner = (page: Page) => page.getByRole('main').locator('[data-slot=banner][data-connection]')
const offlineNote = (page: Page) => page.locator('[data-slot=cabin-offline]')
const mainBanners = (page: Page) => page.getByRole('main').locator('[data-slot=banner]')
const liveBanner = (page: Page) => page.getByRole('main').locator('[data-slot=banner][data-live=new-orders]')
const newChip = (scope: Locator) => scope.locator('[data-slot=new-chip]')
const undoButton = (page: Page) => page.locator('[data-slot=cabin-undo]')
const undoHint = (page: Page) => page.locator('[data-slot=cabin-undo-hint]')
const undoError = (page: Page) => page.getByRole('main').locator('[data-slot=banner][data-undo=error]')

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
/** `cabin_undo_seconds` của /api/meta trong các test giả (mặc định của máy chủ). */
const UNDO_SECONDS = 5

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
    target_change: null,
    reshuffle: null,
    reshuffled: null,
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
      target_change: null,
    },
    reason,
  }
}

/** Phản hồi 200 của POST …/incident: lệnh đã Tạm dừng. */
function incidentJson(of: CabinOrderOut): IncidentOut {
  return {
    order: {
      id: of.id,
      code: of.code,
      kind: of.kind,
      container: of.container,
      rtg_code: MOCK_RTG,
      status: 'SUSPENDED',
      target: of.target,
      target_source: of.target_source,
      version: of.version + 1,
      target_change: null,
    },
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
  kind: 'start' | 'complete' | 'incident' | 'ack' | 'undo'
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
  /** Số lần GET /api/me tiếp theo trả 500. */
  failMe: number
  /** Đặt thì GET /api/cabin/orders chờ promise này rồi mới trả. */
  hold: Promise<void> | null
  /** Mất mạng (đặt qua `setOffline`): mọi API giả trả lỗi mạng. */
  offline: boolean
  /** Số POST /api/work-orders/… trang đã phát ra (đếm qua sự kiện `request`, kể cả khi bị chặn mạng). */
  posts: number
  calls: ActionCall[]
  onStart?: ActionHandler
  onComplete?: ActionHandler
  /** POST /api/work-orders/{id}/incident (story 4.7 phần B). */
  onIncident?: ActionHandler
  /** POST /api/work-orders/{id}/ack-target ("Đã xem", story 4.8 phần C). */
  onAck?: ActionHandler
  /** POST /api/work-orders/{id}/undo ("Hoàn tác", story 4.11 phần B). */
  onUndo?: ActionHandler
}

/** GET /api/me (thật, thay `shift`), GET /api/cabin/orders và POST start/complete/incident/ack-target giả. */
async function mockCabin(page: Page, data: CabinOrdersOut, shift: MeShiftOut | null = shiftJson()): Promise<CabinMock> {
  const mock: CabinMock = { shift, data, reads: 0, failReads: 0, failMe: 0, hold: null, offline: false, posts: 0, calls: [] }
  page.on('request', (request) => {
    if (request.method() === 'POST' && new URL(request.url()).pathname.startsWith('/api/work-orders/')) mock.posts += 1
  })
  await page.route(
    (url) => url.pathname === '/api/me',
    async (route) => {
      if (mock.offline) return route.abort('internetdisconnected').catch(() => {})
      if (mock.failMe > 0) {
        mock.failMe -= 1
        return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
      }
      // Trang hủy yêu cầu giữa chừng (đổi trang, đóng context) thì bỏ qua lỗi trả lời.
      try {
        const response = await route.fetch()
        const json = (await response.json()) as Record<string, unknown>
        await route.fulfill({ response, json: { ...json, shift: mock.shift } })
      } catch {
        // Yêu cầu đã bị hủy.
      }
    },
  )
  // GET /api/meta thật, cố định `cabin_undo_seconds` (story 4.11 phần B) để test không phụ thuộc cấu hình.
  await page.route(
    (url) => url.pathname === '/api/meta',
    async (route) => {
      try {
        const response = await route.fetch()
        const json = (await response.json()) as Record<string, unknown>
        await route.fulfill({ response, json: { ...json, cabin_undo_seconds: UNDO_SECONDS } })
      } catch {
        // Yêu cầu đã bị hủy.
      }
    },
  )
  await page.route(
    (url) => url.pathname === '/api/cabin/orders',
    async (route) => {
      mock.reads += 1
      if (mock.hold) await mock.hold
      // Lần đọc bị trang hủy trong lúc chờ (vd. "Thử lại" chen ngang) thì bỏ qua lỗi trả lời.
      try {
        if (mock.offline) {
          await route.abort('internetdisconnected')
        } else if (mock.failReads > 0) {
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
    (url) => /^\/api\/work-orders\/\d+\/(start|complete|incident|ack-target|undo)$/.test(url.pathname),
    async (route) => {
      const request = route.request()
      const [, , , id, kind] = new URL(request.url()).pathname.split('/')
      const call: ActionCall = {
        kind: (kind === 'ack-target' ? 'ack' : kind) as ActionCall['kind'],
        id: Number(id),
        key: request.headers()['idempotency-key'] ?? '',
        body: request.postData() ? request.postDataJSON() : null,
      }
      mock.calls.push(call)
      if (mock.offline) return route.abort('internetdisconnected').catch(() => {})
      const handler = {
        start: mock.onStart,
        complete: mock.onComplete,
        incident: mock.onIncident,
        ack: mock.onAck,
        undo: mock.onUndo,
      }[call.kind]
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

/** Mất mạng / có mạng lại: trình duyệt offline (`navigator.onLine`, sự kiện `offline`/`online`) và mọi API
 *  giả trả lỗi mạng. */
async function setOffline(context: BrowserContext, mock: CabinMock, offline: boolean) {
  mock.offline = offline
  await context.setOffline(offline)
}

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
  await expect(previews(page).nth(1).locator('[data-slot=chip][data-variant=paused]')).toHaveText(cab.incident.paused)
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

test('story 6.5 phần B: lệnh xếp tàu (LOAD, không ô đích): thẻ "Xếp tàu · L-…", từ ô trong bãi tới "Làn xe · STS", chip cut-off cảnh báo khi còn ≤ 6 giờ; dòng xem trước cũng ghi "Làn xe · STS"', async ({
  browser,
}) => {
  // Cut-off còn 4 giờ 20 phút (trừ nửa phút: đếm ngược làm tròn lên, nên chip ghi 4 giờ 20 phút, hay 4
  // giờ 19 phút nếu trang mở chậm).
  const cutOff = new Date(Date.now() + (4 * 60 + 20) * 60_000 - 30_000).toISOString()
  const loadOrder = (id: number) =>
    orderJson(id, 'RELEASED', {
      kind: 'LOAD',
      kind_label: 'Xếp tàu',
      source: slotJson('F6-20-1-1'),
      target: null,
      target_source: null,
      cut_off: cutOff,
      priority_reason: 'Cut-off còn 4 giờ 20 phút',
    })
  const current = loadOrder(941)
  const next = [loadOrder(942), orderJson(943)]
  const { context, page } = await openCabin(browser, ordersJson(current, next, 3))

  await expect(card(page).getByRole('heading', { level: 2 })).toHaveText('Xếp tàu · L-0941')
  await expect(card(page).locator('[data-slot=order-source]')).toHaveText('F6-20-1-1')
  await expect(card(page).locator('[data-slot=order-target]')).toHaveText(common.queue.loadTarget)
  await expect(card(page).locator('[data-slot=order-target]')).not.toHaveText('—')
  const cutoff = card(page).locator('[data-slot=order-cutoff]')
  await expect(cutoff).toHaveAttribute('data-variant', 'warning')
  await expect(cutoff).toContainText(/^Cut-off còn 4 giờ (19|20) phút/)
  // Chưa có STS thật: không có dòng STS; không ô đích nên không chip nguồn.
  await expect(card(page).locator('[data-slot=order-sts]')).toHaveCount(0)
  await expect(card(page).locator('[data-slot=order-target-source]')).toHaveCount(0)

  await expect(previews(page).nth(0)).toContainText(
    `Xếp tàu · L-0942 · ${next[0].container.number_display} → ${cab.card.to} ${common.queue.loadTarget}`,
  )
  // Lệnh khác vẫn ghi ô đích.
  await expect(previews(page).nth(1)).toContainText(`→ ${cab.card.to} ${next[1].target!.code}`)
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

  await expect(statusChip(page)).toHaveText(cab.incident.paused)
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
  // Story 4.11 phần B: "Hoàn tác" chiếm chỗ nút chính trong `cabin_undo_seconds` giây, rồi tới "Bắt đầu".
  await expect(undoButton(page)).toHaveText(cab.undo.action)
  await expect(primary(page)).toHaveText(cab.action.start, { timeout: 15_000 })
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
// I/O Matrix story 4.6 phần A: mất kết nối, khóa bộ gửi, Wake Lock (giả)
// ---------------------------------------------------------------------------------------

test('mất mạng: dải "Mất kết nối, đang thử lại" ngay (role status), nút aria-disabled kèm "Mất kết nối, chưa gửi được.", thẻ và lệnh kế tiếp giữ nguyên; chạm nút nhiều lần không gửi POST nào', async ({
  browser,
}) => {
  const current = orderJson(931)
  const next = [orderJson(932), orderJson(933)]
  const { context, page, mock } = await openCabin(browser, ordersJson(current, next))
  await expect(primary(page)).toHaveText(cab.action.start)
  // Lần mở màn đầu khi đang có mạng: không có dải nào.
  await expect(connectionBanner(page)).toHaveCount(0)
  await expect(mainBanners(page)).toHaveCount(0)

  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await expect(connectionBanner(page)).toHaveAttribute('role', 'status')
  await expect(connectionBanner(page)).toHaveAttribute('data-variant', 'warning')
  await expect(connectionBanner(page)).toHaveText(cab.connection.lost)
  await expect(primary(page)).toHaveText(cab.action.start)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(offlineNote(page)).toHaveText(cab.connection.blocked)
  await expect(primary(page)).toHaveAccessibleDescription(cab.connection.blocked)
  // Dữ liệu cũ giữ nguyên, không skeleton.
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await expect(previews(page)).toHaveCount(2)
  await expect(statusChip(page)).toHaveText('Đã phát hành')

  for (let index = 0; index < 4; index += 1) await primary(page).click({ force: true })
  await primary(page).focus()
  await page.keyboard.press('Enter')
  await page.keyboard.press('Space')
  await page.waitForTimeout(300)
  expect(mock.posts).toBe(0)
  expect(mock.calls).toEqual([])
  await expect(actionError(page)).toHaveCount(0)
  await expect(liveRegion(page)).toHaveText('')
  // Vẫn offline qua các nhịp poll: thẻ vẫn giữ, dải vẫn hiện.
  await page.waitForTimeout(3_500)
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  expect(mock.posts).toBe(0)
  await context.close()
})

test('dữ liệu cũ: có mạng nhưng poll lệnh lỗi 5xx quá 15 giây thì như mất mạng (dải, nút khóa, không gửi); poll lại được thì "Đã kết nối lại"', async ({
  browser,
}) => {
  const { context, page, mock } = await openCabin(browser, ordersJson(orderJson(931)), PHONE, undefined, true)
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await pauseClock(page)

  mock.failReads = 1_000
  const failed = page.waitForResponse((response) => isOrdersRead(response.url()) && response.status() === 500)
  await page.clock.runFor(3_001)
  await failed
  await page.evaluate('0')
  // Chưa tới 15 giây: chưa coi là mất kết nối.
  await expect(connectionBanner(page)).toHaveCount(0)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  await page.clock.runFor(16_000)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await expect(connectionBanner(page)).toHaveText(cab.connection.lost)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(primary(page)).toHaveAccessibleDescription(cab.connection.blocked)
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await primary(page).click({ force: true })
  await primary(page).click({ force: true })
  expect(mock.posts).toBe(0)

  // Máy chủ trả lời lại: lần poll kế tiếp tải được, dải đổi sang "Đã kết nối lại", nút bấm được.
  mock.failReads = 0
  const recovered = page.waitForResponse((response) => isOrdersRead(response.url()) && response.status() === 200)
  await page.clock.runFor(3_001)
  await recovered
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'reconnected')
  await expect(connectionBanner(page)).toHaveText(cab.connection.reconnected)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  await expect(offlineNote(page)).toHaveCount(0)
  await context.close()
})

test('kết nối lại (offline → online): "Đã kết nối lại" (role status) thay dải mất kết nối, đọc lại lệnh ngay (không chờ nhịp poll), nút bấm được và gửi được', async ({
  browser,
}) => {
  const current = orderJson(931)
  const { context, page, mock } = await openCabin(browser, ordersJson(current), PHONE, undefined, true)
  mock.onStart = async (route) => {
    mock.data = ordersJson({ ...current, status: 'IN_PROGRESS', status_label: 'Đang làm', started_by_me: true })
    await route.fulfill({ json: actionJson('STARTED', current) })
  }
  await expect(primary(page)).toHaveText(cab.action.start)
  // Giờ đứng yên: không có nhịp poll nào, mọi lần đọc sau đây là đọc lại khi có mạng.
  await pauseClock(page)

  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  // Trong lúc mất mạng, Điều độ đổi ô đích: máy về thì thấy ngay.
  mock.data = ordersJson({ ...current, target: slotJson('F6-40-4-1'), target_version: 2 })
  const readsBefore = mock.reads
  const reread = page.waitForResponse((response) => isOrdersRead(response.url()) && response.status() === 200)

  await setOffline(context, mock, false)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'reconnected')
  await expect(connectionBanner(page)).toHaveAttribute('role', 'status')
  await expect(connectionBanner(page)).toHaveAttribute('data-variant', 'success')
  await expect(connectionBanner(page)).toHaveText(cab.connection.reconnected)
  await expect(mainBanners(page)).toHaveCount(1)
  await reread
  expect(mock.reads).toBeGreaterThan(readsBefore)
  await expect(card(page).locator('[data-slot=order-target]')).toHaveText('F6-40-4-1')
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  await expect(offlineNote(page)).toHaveCount(0)

  await primary(page).click()
  await expect(statusChip(page)).toHaveText('Đang làm')
  expect(mock.calls).toHaveLength(1)
  expect(mock.calls[0].body).toEqual({ target_version: 2, rtg_id: MOCK_RTG_ID })
  await context.close()
})

test('bỏ dải: "Đã kết nối lại" mất ở lần chạm kế tiếp, ở lần bấm phím kế tiếp, hoặc khi mất kết nối lần nữa', async ({
  browser,
}) => {
  const { context, page, mock } = await openCabin(browser, ordersJson(orderJson(931)))
  await expect(card(page)).toBeVisible()

  // Chạm màn (vào thẻ, không phải nút).
  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await setOffline(context, mock, false)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'reconnected')
  await card(page).click()
  await expect(connectionBanner(page)).toHaveCount(0)
  await expect(mainBanners(page)).toHaveCount(0)

  // Bấm phím.
  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await setOffline(context, mock, false)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'reconnected')
  await page.keyboard.press('Shift')
  await expect(connectionBanner(page)).toHaveCount(0)

  // Mất kết nối lần nữa: dải mất kết nối thay chỗ.
  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await setOffline(context, mock, false)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'reconnected')
  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await expect(mainBanners(page)).toHaveCount(1)
  expect(mock.posts).toBe(0)
  await context.close()
})

test('đang gửi khi mất mạng: bấm "Hoàn thành" rồi offline, yêu cầu đang bay lỗi mạng như cũ kèm "Thử lại"; "Thử lại" aria-disabled tới khi có mạng, rồi gửi lại cùng Idempotency-Key', async ({
  browser,
}) => {
  const current = orderJson(931, 'IN_PROGRESS', { started_by_me: true })
  const next = [orderJson(932)]
  const { context, page, mock } = await openCabin(browser, ordersJson(current, next))
  const answer = gate()
  mock.onComplete = async (route) => {
    await answer.promise
    // Mạng rớt giữa chừng: yêu cầu đang bay không tới được máy chủ (trình duyệt có thể đã tự hủy).
    await route.abort('internetdisconnected').catch(() => {})
  }
  await primary(page).click()
  await expect(primary(page)).toHaveText(cab.action.completing)
  await expect(primary(page)).toHaveAttribute('aria-busy', 'true')

  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  answer.open()
  await expect(actionError(page)).toContainText(common.errors.network)
  const retry = actionError(page).getByRole('button', { name: cab.action.retry, exact: true })
  await expect(retry).toHaveAttribute('aria-disabled', 'true')
  await expect(retry).toHaveAccessibleDescription(cab.connection.blocked)
  await expect(primary(page)).toHaveText(cab.action.complete)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(offlineNote(page)).toHaveText(cab.connection.blocked)
  // Thẻ vẫn là lệnh đang làm.
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await retry.click({ force: true })
  await primary(page).click({ force: true })
  await page.waitForTimeout(300)
  expect(mock.posts).toBe(1)
  expect(mock.calls).toHaveLength(1)
  // Dòng lỗi giữ nguyên trong lúc mất mạng.
  await expect(actionError(page)).toContainText(common.errors.network)

  // Có mạng: "Thử lại" bấm được, gửi lại cùng key và cùng thân.
  mock.onComplete = async (route) => {
    mock.data = ordersJson(next[0])
    await route.fulfill({ json: actionJson('DONE', current) })
  }
  await setOffline(context, mock, false)
  await expect(retry).not.toHaveAttribute('aria-disabled')
  await expect(offlineNote(page)).toHaveCount(0)
  await retry.click()
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.done, { code: 'L-0931' }))
  await expect(card(page)).toHaveAttribute('data-order-id', '932')
  expect(mock.calls).toHaveLength(2)
  expect(mock.calls[1].key).toMatch(UUID)
  expect(mock.calls[1].key).toBe(mock.calls[0].key)
  expect(mock.calls[1].body).toEqual(mock.calls[0].body)
  await context.close()
})

test('bảo trì + mất kết nối: chỉ dải mất kết nối (thay dải bảo trì); kết nối lại thì dải bảo trì trở lại ngay, không có "Đã kết nối lại"', async ({
  browser,
}) => {
  const { context, page, mock } = await openCabin(
    browser,
    ordersJson(orderJson(931, 'IN_PROGRESS', { started_by_me: true })),
    PHONE,
    shiftJson('MAINTENANCE'),
  )
  const maintenance = fill(cab.maintenance, { rtg: MOCK_RTG })
  await expect(mainBanners(page)).toHaveText([maintenance])

  await setOffline(context, mock, true)
  await expect(mainBanners(page)).toHaveCount(1)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await expect(mainBanners(page)).toHaveText([cab.connection.lost])
  await expect(page.getByRole('main').getByText(maintenance, { exact: true })).toHaveCount(0)
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')

  await setOffline(context, mock, false)
  await expect(mainBanners(page)).toHaveText([maintenance])
  await expect(connectionBanner(page)).toHaveCount(0)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  await context.close()
})

test('dữ liệu cũ của ca: GET /api/me lỗi 5xx (lệnh vẫn tải được) thì chưa mất kết nối tới đúng 15 giây sau lần lỗi đầu, quá 15 giây thì dải và nút khóa; chưa gán RTG cũng vậy', async ({
  browser,
}) => {
  const isMeRead = (url: string) => new URL(url).pathname === '/api/me'
  for (const assigned of [true, false]) {
    const label = assigned ? 'đã gán' : 'chưa gán'
    const { context, page, mock } = await openCabin(
      browser,
      ordersJson(orderJson(931)),
      PHONE,
      assigned ? undefined : null,
      true,
    )
    if (assigned) await expect(card(page), label).toHaveAttribute('data-order-id', '931')
    else await expect(page.locator('[data-cabin-state=unassigned]'), label).toBeVisible()
    await pauseClock(page)

    mock.failMe = 1_000
    const failed = page.waitForResponse((response) => isMeRead(response.url()) && response.status() === 500)
    await page.clock.runFor(3_001)
    await failed
    await page.evaluate('0')
    // Ngay dưới 15 giây kể từ lần lỗi đầu: chưa mất kết nối.
    await page.clock.runFor(14_900)
    await expect(connectionBanner(page), label).toHaveCount(0)
    if (assigned) await expect(primary(page), label).not.toHaveAttribute('aria-disabled')
    // Quá 15 giây: mất kết nối.
    await page.clock.runFor(200)
    await expect(connectionBanner(page), label).toHaveAttribute('data-connection', 'lost')
    await expect(connectionBanner(page), label).toHaveText(cab.connection.lost)
    if (assigned) {
      await expect(primary(page), label).toHaveAttribute('aria-disabled', 'true')
      await expect(primary(page), label).toHaveAccessibleDescription(cab.connection.blocked)
      await expect(card(page), label).toHaveAttribute('data-order-id', '931')
    } else {
      await expect(page.locator('[data-cabin-state=unassigned]'), label).toBeVisible()
    }
    expect(mock.posts, label).toBe(0)
    await context.close()
  }
})

test('chưa gán RTG + mất kết nối: dải "Mất kết nối, đang thử lại" vẫn hiện trên câu "Ca này chưa được gán RTG…"', async ({
  browser,
}) => {
  const { context, page, mock } = await openCabin(browser, ordersJson(null), PHONE, null)
  await expect(page.locator('[data-cabin-state=unassigned]')).toBeVisible()
  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await expect(page.locator('[data-cabin-state=unassigned]')).toBeVisible()
  await context.close()
})

test('lệnh tạm dừng + mất kết nối: lý do tạm dừng được ưu tiên (không có dòng mất kết nối cạnh nút)', async ({ browser }) => {
  const current = orderJson(931, 'SUSPENDED', { issue: 'Ô đích đã có container.' })
  const { context, page, mock } = await openCabin(browser, ordersJson(current))
  await expect(blockedNote(page)).toHaveText(cab.action.suspended)

  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(blockedNote(page)).toHaveText(cab.action.suspended)
  await expect(primary(page)).toHaveAccessibleDescription(cab.action.suspended)
  await expect(offlineNote(page)).toHaveCount(0)
  await context.close()
})

/** `navigator.wakeLock` giả, cài trước khi trang chạy: ghi lại các lần xin và nhả vào `window.__wake`.
 *  `mode`: `ok` cấp khóa, `deny` từ chối, `missing` không có API. Chuỗi (tsconfig của e2e không có kiểu DOM). */
function wakeLockStub(mode: 'ok' | 'deny' | 'missing'): string {
  return `(() => {
    const record = { requests: [], released: 0 }
    let current = null
    window.__wake = record
    // Trình duyệt tự nhả khóa khi tab ẩn: đánh dấu khóa đang giữ là đã nhả (không tính vào record.released).
    window.__wakeHide = () => {
      if (current) current.released = true
    }
    const api = {
      request: async (type) => {
        record.requests.push(type)
        if (${JSON.stringify(mode)} === 'deny') throw new DOMException('Không cho phép', 'NotAllowedError')
        const sentinel = {
          type,
          released: false,
          release: async () => {
            if (sentinel.released) return
            sentinel.released = true
            record.released += 1
          },
          addEventListener() {},
          removeEventListener() {},
        }
        current = sentinel
        return sentinel
      },
    }
    Object.defineProperty(Navigator.prototype, 'wakeLock', {
      configurable: true,
      get: () => (${JSON.stringify(mode)} === 'missing' ? undefined : api),
    })
  })()`
}

async function openCabinWithWakeLock(browser: Browser, mode: 'ok' | 'deny' | 'missing', shift?: MeShiftOut | null) {
  const session = await openAs(browser, 'RTG_OPERATOR')
  const errors: string[] = []
  session.page.on('pageerror', (error) => errors.push(error.message))
  await session.page.addInitScript(wakeLockStub(mode))
  const mock = await mockCabin(session.page, ordersJson(orderJson(931)), shift === undefined ? shiftJson() : shift)
  await session.page.goto('/cabin')
  const wake = () => session.page.evaluate<{ requests: string[]; released: number }>('window.__wake')
  return { ...session, mock, errors, wake }
}

test('Wake Lock có hỗ trợ: đã có phân công thì xin khóa màn hình ("screen"); bỏ phân công thì nhả', async ({ browser }) => {
  const { context, page, mock, errors, wake } = await openCabinWithWakeLock(browser, 'ok')
  await expect(card(page)).toBeVisible()
  await expect.poll(async () => (await wake()).requests).toEqual(['screen'])
  expect((await wake()).released).toBe(0)

  mock.shift = null
  await expect(page.locator('[data-cabin-state=unassigned]')).toBeVisible(FRESH)
  await expect.poll(async () => (await wake()).released).toBe(1)
  expect((await wake()).requests).toEqual(['screen'])
  expect(errors).toEqual([])
  await context.close()
})

test('Wake Lock: tab ẩn thì trình duyệt nhả khóa, không xin lại trong lúc ẩn; hiện lại (visibilitychange → visible) thì xin lại', async ({
  browser,
}) => {
  const { context, page, errors, wake } = await openCabinWithWakeLock(browser, 'ok')
  await expect(card(page)).toBeVisible()
  await expect.poll(async () => (await wake()).requests).toEqual(['screen'])

  // Chuỗi (tsconfig của e2e không có kiểu DOM).
  const setVisibility = (state: 'hidden' | 'visible') =>
    page.evaluate(`(() => {
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => '${state}' })
      if ('${state}' === 'hidden') window.__wakeHide()
      document.dispatchEvent(new Event('visibilitychange'))
    })()`)

  await setVisibility('hidden')
  await page.waitForTimeout(300)
  expect((await wake()).requests).toEqual(['screen'])

  await setVisibility('visible')
  await expect.poll(async () => (await wake()).requests).toEqual(['screen', 'screen'])
  await page.waitForTimeout(300)
  expect((await wake()).requests).toEqual(['screen', 'screen'])
  expect(errors).toEqual([])
  await context.close()
})

test('Wake Lock: chưa gán RTG thì không xin; trình duyệt không có API hoặc từ chối thì màn chạy bình thường, không lỗi, không hiện gì', async ({
  browser,
}) => {
  const unassigned = await openCabinWithWakeLock(browser, 'ok', null)
  await expect(unassigned.page.locator('[data-cabin-state=unassigned]')).toBeVisible()
  await unassigned.page.waitForTimeout(300)
  expect((await unassigned.wake()).requests).toEqual([])
  await unassigned.context.close()

  for (const mode of ['missing', 'deny'] as const) {
    const { context, page, errors, wake } = await openCabinWithWakeLock(browser, mode)
    await expect(card(page), mode).toBeVisible()
    await expect(primary(page), mode).not.toHaveAttribute('aria-disabled')
    if (mode === 'deny') await expect.poll(async () => (await wake()).requests, mode).toEqual(['screen'])
    await page.waitForTimeout(300)
    expect(errors, mode).toEqual([])
    await expect(page.getByRole('main').getByRole('alert'), mode).toHaveCount(0)
    await expect(mainBanners(page), mode).toHaveCount(0)
    await context.close()
  }
})

// ---------------------------------------------------------------------------------------
// I/O Matrix story 4.6 phần B: lệnh mới tự hiện, giữ danh sách khi chạm (giả)
// ---------------------------------------------------------------------------------------

/** Thời gian giữ sau khi thả tay (src/features/cabin/cabin-live.ts `HOLD_RELEASE_MS`). */
const HOLD_RELEASE_MS = 1_000

/** `navigator.vibrate` giả, cài trước khi trang chạy: ghi các lần rung vào `window.__vibrations`. `mode`: `ok`
 *  rung được, `throw` ném lỗi, `missing` không có API. Chuỗi (tsconfig của e2e không có kiểu DOM). */
function vibrateStub(mode: 'ok' | 'throw' | 'missing'): string {
  return `(() => {
    window.__vibrations = []
    if (${JSON.stringify(mode)} === 'missing') {
      delete Navigator.prototype.vibrate
      return
    }
    Navigator.prototype.vibrate = function (pattern) {
      window.__vibrations.push(pattern)
      if (${JSON.stringify(mode)} === 'throw') throw new Error('Rung bị chặn')
      return true
    }
  })()`
}

/** Mở R1 với `navigator.vibrate` giả và đồng hồ giả (chưa dừng: lần tải đầu chạy như thường). */
async function openLive(
  browser: Browser,
  data: CabinOrdersOut,
  { vibrate = 'ok', viewport = PHONE }: { vibrate?: 'ok' | 'throw' | 'missing'; viewport?: typeof PHONE } = {},
) {
  const session = await openAs(browser, 'RTG_OPERATOR', viewport)
  const errors: string[] = []
  session.page.on('pageerror', (error) => errors.push(error.message))
  await session.page.addInitScript(vibrateStub(vibrate))
  await session.page.clock.install()
  const mock = await mockCabin(session.page, data)
  await session.page.goto('/cabin')
  const vibrations = () => session.page.evaluate<unknown[]>('window.__vibrations')
  return { ...session, mock, errors, vibrations }
}

/** Đồng hồ đã dừng (`pauseClock`): đổi dữ liệu máy chủ (nếu có), cho tới nhịp poll kế tiếp, chờ lần đọc lệnh
 *  đó trả về rồi cho giờ trôi thêm 50ms để trang xử lý xong. */
async function nextPoll(page: Page, mock: CabinMock, data?: CabinOrdersOut) {
  if (data) mock.data = data
  const read = page.waitForResponse((response) => isOrdersRead(response.url()) && response.status() === 200)
  await page.clock.runFor(3_001)
  await read
  await page.evaluate('0')
  await page.clock.runFor(50)
}

/** Đặt ngón tay (chuột) xuống giữa phần tử, chưa nhấc. */
async function pressOn(page: Page, target: Locator) {
  const area = await box(target)
  await page.mouse.move(area.x + area.width / 2, area.y + area.height / 2)
  await page.mouse.down()
}

/** Mã lệnh của các dòng xem trước, theo thứ tự trên màn. */
async function previewIds(page: Page): Promise<string[]> {
  // Chuỗi (tsconfig của e2e không có kiểu DOM).
  return page.evaluate<string[]>(
    `[...document.querySelectorAll('[data-slot=order-preview]')].map((item) => item.getAttribute('data-order-id'))`,
  )
}

/** Đánh dấu câu đang có trong vùng `aria-live`: câu được đọc lại (span mới) thì dấu mất. */
async function markAnnouncement(page: Page) {
  await page.evaluate(`document.querySelector('[data-slot=cabin-announcement] span').dataset.seen = '1'`)
}

test('lệnh mới: lần đầu không dải, không câu, không "Mới"; poll có L-1215 ở next[0] thì dải "Lệnh mới: L-1215, ở vị trí Tiếp theo" (info gọn, không role) ngay trên lệnh kế tiếp, câu đọc đúng một lần, rung 200ms, chip "Mới"; không có vibrate hoặc vibrate lỗi thì không lỗi', async ({
  browser,
}) => {
  for (const mode of ['ok', 'missing', 'throw'] as const) {
    const current = orderJson(1200, 'IN_PROGRESS', { started_by_me: true })
    const { context, page, mock, errors, vibrations } = await openLive(browser, ordersJson(current, [orderJson(1210)]), {
      vibrate: mode,
    })
    await expect(card(page), mode).toHaveAttribute('data-order-id', '1200')
    await expect(previews(page), mode).toHaveCount(1)
    // Lần đầu: không dải, không câu, không "Mới".
    await expect(liveBanner(page), mode).toHaveCount(0)
    await expect(liveRegion(page), mode).toHaveText('')
    await expect(page.locator('[data-slot=new-chip]'), mode).toHaveCount(0)
    await expect(page.locator('[data-new]'), mode).toHaveCount(0)
    expect(await vibrations(), mode).toEqual([])
    await pauseClock(page)

    await nextPoll(page, mock, ordersJson(current, [orderJson(1215), orderJson(1210)]))
    const sentence = fill(cab.live.one, { code: 'L-1215', position: cab.live.position.next })
    await expect(liveBanner(page), mode).toHaveText(sentence)
    await expect(liveBanner(page), mode).toHaveAttribute('data-variant', 'info')
    await expect(liveBanner(page), mode).not.toHaveAttribute('role')
    await expect(liveRegion(page), mode).toHaveText(sentence)
    expect(await previewIds(page), mode).toEqual(['1215', '1210'])
    await expect(previews(page).nth(0), mode).toHaveAttribute('data-new', 'true')
    await expect(newChip(previews(page).nth(0)), mode).toHaveText(cab.live.new)
    await expect(previews(page).nth(1), mode).not.toHaveAttribute('data-new')
    await expect(card(page), mode).not.toHaveAttribute('data-new')
    await expect(card(page), mode).toHaveAttribute('data-order-id', '1200')
    // Dải nằm giữa thẻ hiện tại và khối lệnh kế tiếp.
    const bannerBox = await box(liveBanner(page))
    const cardBox = await box(card(page))
    const nextBox = await box(page.locator('[data-slot=order-next]'))
    expect(bannerBox.y, 'dải dưới thẻ').toBeGreaterThanOrEqual(cardBox.y + cardBox.height)
    expect(bannerBox.y + bannerBox.height, 'dải trên lệnh kế tiếp').toBeLessThanOrEqual(nextBox.y)
    await expect.poll(vibrations, { message: mode }).toEqual(mode === 'missing' ? [] : [200])

    // Nhịp poll sau không đổi gì: câu không đọc lại, không rung lại, dải vẫn giữ (không tự ẩn).
    await markAnnouncement(page)
    await nextPoll(page, mock)
    await page.clock.runFor(10_000)
    await expect(liveBanner(page), mode).toHaveText(sentence)
    await expect(liveRegion(page).locator('span[data-seen]'), mode).toHaveCount(1)
    expect(await vibrations(), mode).toEqual(mode === 'missing' ? [] : [200])
    expect(errors, mode).toEqual([])
    await context.close()
  }
})

test('đang chạm: ngón tay giữ trên danh sách thì lệnh mới không làm danh sách dịch (qua nhiều nhịp poll); thả tay 1 giây sau mới áp, kèm dải và câu', async ({
  browser,
}) => {
  const current = orderJson(1200, 'IN_PROGRESS', { started_by_me: true })
  const { context, page, mock, vibrations } = await openLive(browser, ordersJson(current, [orderJson(1210)]))
  await expect(previews(page)).toHaveCount(1)
  await pauseClock(page)

  await pressOn(page, previews(page).nth(0))
  await nextPoll(page, mock, ordersJson(current, [orderJson(1215), orderJson(1210)]))
  await nextPoll(page, mock)
  await page.waitForTimeout(200)
  expect(await previewIds(page)).toEqual(['1210'])
  await expect(liveBanner(page)).toHaveCount(0)
  await expect(liveRegion(page)).toHaveText('')
  expect(await vibrations()).toEqual([])

  await page.mouse.up()
  await page.clock.runFor(HOLD_RELEASE_MS - 100)
  await page.waitForTimeout(200)
  expect(await previewIds(page), 'chưa tới 1 giây').toEqual(['1210'])
  await expect(liveBanner(page)).toHaveCount(0)

  await page.clock.runFor(150)
  const sentence = fill(cab.live.one, { code: 'L-1215', position: cab.live.position.next })
  await expect(liveBanner(page)).toHaveText(sentence)
  await expect(liveRegion(page)).toHaveText(sentence)
  expect(await previewIds(page)).toEqual(['1215', '1210'])
  await expect(previews(page).nth(0)).toHaveAttribute('data-new', 'true')
  await expect.poll(vibrations).toEqual([200])
  await context.close()
})

test('chạm lại: thả tay rồi chạm lại trong 1 giây thì tiếp tục giữ, chưa áp; thả hẳn 1 giây sau mới áp', async ({ browser }) => {
  const current = orderJson(1200, 'IN_PROGRESS', { started_by_me: true })
  const { context, page, mock } = await openLive(browser, ordersJson(current, [orderJson(1210)]))
  await expect(previews(page)).toHaveCount(1)
  await pauseClock(page)

  await pressOn(page, previews(page).nth(0))
  await nextPoll(page, mock, ordersJson(current, [orderJson(1215), orderJson(1210)]))
  await page.mouse.up()
  await page.clock.runFor(600)
  // Chạm lại (vào thẻ) trong 1 giây: hẹn bỏ giữ bị hủy.
  await pressOn(page, card(page))
  await page.clock.runFor(1_500)
  await page.waitForTimeout(200)
  expect(await previewIds(page)).toEqual(['1210'])
  await expect(liveBanner(page)).toHaveCount(0)

  await page.mouse.up()
  await page.clock.runFor(HOLD_RELEASE_MS - 100)
  await page.waitForTimeout(200)
  expect(await previewIds(page)).toEqual(['1210'])
  await page.clock.runFor(150)
  await expect(liveBanner(page)).toHaveText(fill(cab.live.one, { code: 'L-1215', position: cab.live.position.next }))
  expect(await previewIds(page)).toEqual(['1215', '1210'])
  await context.close()
})

/** Sự kiện chạm giả trên vùng lệnh: `pointerdown`/`pointercancel` của ngón tay (`pointerType` touch) và
 *  `touchend` không còn ngón nào. Chuỗi (tsconfig của e2e không có kiểu DOM). */
async function touchEvent(page: Page, kind: 'down' | 'cancel' | 'end') {
  await page.evaluate(`(() => {
    const target = document.querySelector('[data-slot=order-card]')
    const kind = ${JSON.stringify(kind)}
    if (kind === 'end') {
      const event = typeof TouchEvent === 'function'
        ? new TouchEvent('touchend', { bubbles: true, touches: [] })
        : new Event('touchend', { bubbles: true })
      target.dispatchEvent(event)
      return
    }
    const type = kind === 'down' ? 'pointerdown' : 'pointercancel'
    target.dispatchEvent(new PointerEvent(type, { bubbles: true, pointerId: 41, pointerType: 'touch', isPrimary: true }))
  })()`)
}

test('ngón tay kéo thành cuộn: pointercancel của ngón tay không bỏ giữ (ngón tay còn trên màn), lệnh mới chờ; touchend không còn ngón nào thì 1 giây sau mới áp', async ({
  browser,
}) => {
  const current = orderJson(1200, 'IN_PROGRESS', { started_by_me: true })
  const { context, page, mock } = await openLive(browser, ordersJson(current, [orderJson(1210)]))
  await expect(previews(page)).toHaveCount(1)
  await pauseClock(page)

  await touchEvent(page, 'down')
  await touchEvent(page, 'cancel')
  await nextPoll(page, mock, ordersJson(current, [orderJson(1215), orderJson(1210)]))
  await page.clock.runFor(HOLD_RELEASE_MS + 500)
  await page.waitForTimeout(200)
  expect(await previewIds(page), 'vẫn đang chạm').toEqual(['1210'])
  await expect(liveBanner(page)).toHaveCount(0)

  await touchEvent(page, 'end')
  await page.clock.runFor(HOLD_RELEASE_MS - 100)
  await page.waitForTimeout(200)
  expect(await previewIds(page), 'chưa tới 1 giây').toEqual(['1210'])
  await page.clock.runFor(150)
  await expect(liveBanner(page)).toHaveText(fill(cab.live.one, { code: 'L-1215', position: cab.live.position.next }))
  expect(await previewIds(page)).toEqual(['1215', '1210'])
  await context.close()
})

test('không bao giờ có sự kiện nhấc tay: trang ẩn (visibilitychange → hidden) hoặc cửa sổ mất focus (blur) thì bỏ giữ 1 giây sau, lệnh mới áp', async ({
  browser,
}) => {
  for (const leave of ['hidden', 'blur'] as const) {
    const current = orderJson(1200, 'IN_PROGRESS', { started_by_me: true })
    const { context, page, mock } = await openLive(browser, ordersJson(current, [orderJson(1210)]))
    await expect(previews(page), leave).toHaveCount(1)
    await pauseClock(page)

    // Chuột nhấn giữ trên thẻ, không bao giờ nhả.
    await pressOn(page, card(page))
    await nextPoll(page, mock, ordersJson(current, [orderJson(1215), orderJson(1210)]))
    await page.waitForTimeout(200)
    expect(await previewIds(page), leave).toEqual(['1210'])

    await page.evaluate(
      leave === 'hidden'
        ? `(() => {
            Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' })
            document.dispatchEvent(new Event('visibilitychange'))
          })()`
        : `window.dispatchEvent(new Event('blur'))`,
    )
    await page.clock.runFor(HOLD_RELEASE_MS - 100)
    await page.waitForTimeout(200)
    expect(await previewIds(page), `${leave}: chưa tới 1 giây`).toEqual(['1210'])
    await page.clock.runFor(150)
    await expect.poll(() => previewIds(page), { message: leave }).toEqual(['1215', '1210'])
    await expect(liveBanner(page), leave).toHaveText(fill(cab.live.one, { code: 'L-1215', position: cab.live.position.next }))
    await context.close()
  }
})

test('đang giữ rồi bấm "Hoàn thành" (trong 1 giây sau khi thả tay): kết quả áp ngay, lệnh kế tiếp lên thẻ trước khi hết 1 giây, không dải "Lệnh mới"', async ({
  browser,
}) => {
  const current = orderJson(1200, 'IN_PROGRESS', { started_by_me: true })
  const next = [orderJson(1210), orderJson(1211)]
  const { context, page, mock } = await openLive(browser, ordersJson(current, next))
  mock.onComplete = async (route) => {
    mock.data = ordersJson(next[0], next.slice(1))
    await route.fulfill({ json: actionJson('DONE', current) })
  }
  await expect(primary(page)).toHaveText(cab.action.complete)
  await pauseClock(page)

  // Chạm vùng lệnh rồi thả: còn giữ tới 1 giây sau (đồng hồ dừng, nên giữ suốt bước sau).
  await pressOn(page, card(page))
  await page.mouse.up()
  await primary(page).click()
  await expect(card(page)).toHaveAttribute('data-order-id', '1210')
  expect(await previewIds(page)).toEqual(['1211'])
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.done, { code: 'L-1200' }))
  await expect(liveBanner(page)).toHaveCount(0)
  await expect(page.locator('[data-new]')).toHaveCount(0)

  // Hết giữ và lần đọc lại xong: vẫn không có dải.
  await page.clock.runFor(HOLD_RELEASE_MS + 50)
  await nextPoll(page, mock)
  await expect(card(page)).toHaveAttribute('data-order-id', '1210')
  await expect(liveBanner(page)).toHaveCount(0)
  expect(mock.calls).toHaveLength(1)
  await context.close()
})

test('lệnh đang làm: máy chủ đổi thứ tự lệnh kế tiếp thì thẻ hiện tại giữ nguyên, không dải; máy chủ đưa lệnh Đang làm khác lên đầu thì lệnh đang làm vẫn ở thẻ hiện tại', async ({
  browser,
}) => {
  const current = orderJson(931, 'IN_PROGRESS', { started_by_me: true })
  const { context, page, mock } = await openLive(
    browser,
    ordersJson(current, [orderJson(932), orderJson(933), orderJson(934)]),
  )
  await expect(previews(page)).toHaveCount(3)
  await pauseClock(page)

  await nextPoll(page, mock, ordersJson(current, [orderJson(934), orderJson(932), orderJson(933)]))
  await expect.poll(() => previewIds(page)).toEqual(['934', '932', '933'])
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await expect(primary(page)).toHaveText(cab.action.complete)
  await expect(liveBanner(page)).toHaveCount(0)
  await expect(liveRegion(page)).toHaveText('')
  await expect(page.locator('[data-new]')).toHaveCount(0)

  // Máy chủ trả một lệnh Đang làm khác ở `current` (L-0940), lệnh đang làm L-0931 ở next[0].
  await nextPoll(
    page,
    mock,
    ordersJson(orderJson(940, 'IN_PROGRESS'), [current, orderJson(934), orderJson(932)], 5),
  )
  await expect.poll(() => previewIds(page)).toEqual(['940', '934', '932'])
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await expect(primary(page)).toHaveText(cab.action.complete)
  await context.close()
})

test('lệnh chen lên đầu: lệnh hiện tại còn Đã phát hành, máy chủ đưa L-1220 lên đầu thì L-1220 thành thẻ hiện tại (áp sau 1 giây nếu đang chạm), dải "Lệnh mới: L-1220, ở vị trí hiện tại", lệnh cũ xuống "Tiếp theo"', async ({
  browser,
}) => {
  const { context, page, mock } = await openLive(browser, ordersJson(orderJson(1201), [orderJson(1202)]))
  await expect(card(page)).toHaveAttribute('data-order-id', '1201')
  await pauseClock(page)

  await pressOn(page, card(page))
  await nextPoll(page, mock, ordersJson(orderJson(1220), [orderJson(1201), orderJson(1202)]))
  await page.waitForTimeout(200)
  await expect(card(page)).toHaveAttribute('data-order-id', '1201')
  await page.mouse.up()
  await page.clock.runFor(HOLD_RELEASE_MS + 50)

  const sentence = fill(cab.live.one, { code: 'L-1220', position: cab.live.position.current })
  await expect(card(page)).toHaveAttribute('data-order-id', '1220')
  await expect(card(page)).toHaveAttribute('data-new', 'true')
  await expect(newChip(card(page))).toHaveText(cab.live.new)
  await expect(liveBanner(page)).toHaveText(sentence)
  await expect(liveRegion(page)).toHaveText(sentence)
  expect(await previewIds(page)).toEqual(['1201', '1202'])
  await expect(page.locator('[data-slot=order-preview][data-new]')).toHaveCount(0)
  await expect(primary(page)).toHaveText(cab.action.start)
  // Lệnh hiện tại vừa đổi: nút khóa 1 giây, chạm đang tới không "Bắt đầu" nhầm L-1220.
  // (Không bấm thử: chạm ngoài vùng lệnh làm dải mất, dải còn được kiểm bên dưới.)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await page.clock.runFor(COOLDOWN_MS)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')

  // Lần áp sau (chỉ đổi nội dung): lệnh vào thẳng vị trí hiện tại không làm dải mất.
  await nextPoll(page, mock, ordersJson(orderJson(1220, 'RELEASED', { priority_reason: 'Lý do khác.' }), [orderJson(1201), orderJson(1202)]))
  await expect(card(page).locator('[data-slot=priority-reason]')).toHaveText('Lý do khác.')
  await expect(liveBanner(page)).toHaveText(sentence)
  await context.close()
})

test('đổi nội dung: lý do, ô đích hay trạng thái một dòng đổi thì áp ngay, kể cả khi đang chạm; không dải, không câu, không "Mới"', async ({
  browser,
}) => {
  const current = orderJson(931)
  const next = [orderJson(932), orderJson(933)]
  const { context, page, mock, vibrations } = await openLive(browser, ordersJson(current, next))
  await expect(previews(page)).toHaveCount(2)
  await pauseClock(page)

  await pressOn(page, card(page))
  await nextPoll(
    page,
    mock,
    ordersJson(
      { ...current, priority_reason: 'Lý do mới.', target: slotJson('F6-40-4-1'), target_version: 2 },
      [orderJson(932, 'SUSPENDED', { issue: 'Ô đích đã có container.' }), orderJson(933)],
    ),
  )
  await expect(card(page).locator('[data-slot=priority-reason]')).toHaveText('Lý do mới.')
  await expect(card(page).locator('[data-slot=order-target]')).toHaveText('F6-40-4-1')
  await expect(previews(page).nth(0).locator('[data-slot=chip][data-variant=paused]')).toHaveText(cab.incident.paused)
  expect(await previewIds(page)).toEqual(['932', '933'])
  await expect(liveBanner(page)).toHaveCount(0)
  await expect(liveRegion(page)).toHaveText('')
  await expect(page.locator('[data-new]')).toHaveCount(0)
  await page.mouse.up()
  await page.clock.runFor(HOLD_RELEASE_MS + 50)
  await expect(liveBanner(page)).toHaveCount(0)
  expect(await vibrations()).toEqual([])
  await context.close()
})

test('hoàn thành của chính mình (200 DONE): lệnh kế tiếp lên ngay, không dải "Lệnh mới"; lệnh cũ đang khuất lộ ra sau lần đọc lại cũng không phải lệnh mới', async ({
  browser,
}) => {
  const current = orderJson(931, 'IN_PROGRESS', { started_by_me: true })
  const next = [orderJson(932), orderJson(933), orderJson(934)]
  // count 5: còn một lệnh khuất (L-0935) sau 3 lệnh kế tiếp.
  const { context, page, mock, vibrations } = await openLive(browser, ordersJson(current, next, 5))
  mock.onComplete = async (route) => {
    mock.data = ordersJson(next[0], [orderJson(933), orderJson(934), orderJson(935)], 4)
    await route.fulfill({ json: actionJson('DONE', current) })
  }
  await expect(primary(page)).toHaveText(cab.action.complete)

  await primary(page).click()
  await expect(card(page)).toHaveAttribute('data-order-id', '932')
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.done, { code: 'L-0931' }))
  // Lần đọc lại ngay sau kết quả: L-0935 lộ ra ở "thứ 3".
  await expect.poll(() => previewIds(page)).toEqual(['933', '934', '935'])
  await page.waitForTimeout(300)
  await expect(liveBanner(page)).toHaveCount(0)
  await expect(page.locator('[data-new]')).toHaveCount(0)
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.done, { code: 'L-0931' }))
  expect(await vibrations()).toEqual([])
  await context.close()
})

test('dải mất: lệnh trong dải lên vị trí hiện tại ở lần áp sau (lệnh trước xong); chạm trong vùng lệnh thì dải giữ, chạm ngoài vùng thì dải mất (chip "Mới" giữ)', async ({
  browser,
}) => {
  const current = orderJson(1200, 'IN_PROGRESS', { started_by_me: true })
  const { context, page, mock } = await openLive(browser, ordersJson(current, [orderJson(1210)]))
  await expect(previews(page)).toHaveCount(1)
  await pauseClock(page)

  // Lệnh trong dải lên vị trí hiện tại (L-1200 xong): dải mất.
  await nextPoll(page, mock, ordersJson(current, [orderJson(1215), orderJson(1210)]))
  await expect(liveBanner(page)).toHaveText(fill(cab.live.one, { code: 'L-1215', position: cab.live.position.next }))
  await nextPoll(page, mock, ordersJson(orderJson(1215), [orderJson(1210)]))
  await expect(card(page)).toHaveAttribute('data-order-id', '1215')
  await expect(liveBanner(page)).toHaveCount(0)

  // Hai lệnh mới: "2 lệnh mới: L-1216, L-1217".
  await nextPoll(page, mock, ordersJson(orderJson(1215), [orderJson(1210), orderJson(1216), orderJson(1217)]))
  await expect(liveBanner(page)).toHaveText(fill(cab.live.many, { count: 2, codes: 'L-1216, L-1217' }))
  await expect(liveRegion(page)).toHaveText(fill(cab.live.many, { count: 2, codes: 'L-1216, L-1217' }))

  // Chạm trong vùng lệnh (dòng xem trước, rồi chính dải): dải giữ.
  await previews(page).nth(0).click()
  await liveBanner(page).click()
  await page.clock.runFor(HOLD_RELEASE_MS + 50)
  await expect(liveBanner(page)).toBeVisible()

  // Chạm ngoài vùng (nền thanh đáy): dải mất, chip "Mới" còn.
  await actionBar(page).click({ position: { x: 4, y: 4 } })
  await expect(liveBanner(page)).toHaveCount(0)
  await expect(page.locator('[data-slot=order-preview][data-new]')).toHaveCount(2)
  expect(mock.calls).toEqual([])
  await context.close()
})

// ---------------------------------------------------------------------------------------
// I/O Matrix story 4.7 phần B: bước "Báo sự cố" (giả)
// ---------------------------------------------------------------------------------------

const reportButton = (page: Page) => page.locator('[data-slot=cabin-report]')
const incidentStep = (page: Page) => page.locator('[data-slot=cabin-incident]')
const incidentSubmit = (page: Page) => page.locator('[data-slot=cabin-incident-submit]')
const incidentCancel = (page: Page) => page.locator('[data-slot=cabin-incident-cancel]')
const incidentError = (page: Page) => page.locator('[data-slot=cabin-incident-error]')
const incidentBlocked = (page: Page) => page.locator('[data-slot=cabin-incident-blocked]')
const kindRadio = (page: Page, kind: keyof typeof cab.incident.kind) =>
  incidentStep(page).getByRole('radio', { name: cab.incident.kind[kind], exact: true })
const noteInput = (page: Page) => incidentStep(page).getByRole('textbox')
/** Ô lựa chọn (nhãn bọc radio) của một loại sự cố. */
const kindOption = (page: Page, kind: keyof typeof cab.incident.kind) =>
  incidentStep(page)
    .locator('label')
    .filter({ has: page.getByRole('radio', { name: cab.incident.kind[kind], exact: true }) })

test('mở bước hai: "Báo sự cố" (nút ngoại lệ ≥ 48px, cách nút chính ≥ 24px) mở bước hai ngay trên trang giữa thẻ và lệnh kế tiếp, focus radio đầu; thanh đáy "Hủy" + "Gửi báo sự cố" (aria-disabled, "Chọn loại sự cố."); "Hủy" đóng và trả focus', async ({
  browser,
}) => {
  const current = orderJson(931)
  const { context, page, mock } = await openCabin(browser, ordersJson(current, [orderJson(932), orderJson(933)]))
  await expect(reportButton(page)).toHaveText(cab.incident.report)
  await expect(reportButton(page)).not.toHaveAttribute('aria-disabled')
  await expect(reportButton(page)).toHaveAttribute('data-variant', 'exception')
  // Nút ngoại lệ ở trên nút chính, cao ≥ 48px, cách ≥ 24px (spacing.6).
  const exception = await box(reportButton(page))
  const main = await box(primary(page))
  expect(exception.height).toBeGreaterThanOrEqual(48)
  expect(main.y - (exception.y + exception.height), 'khoảng cách hai nút').toBeGreaterThanOrEqual(24)

  await reportButton(page).click()
  await expect(incidentStep(page)).toBeVisible()
  await expect(incidentStep(page).getByRole('heading', { level: 2 })).toHaveText(fill(cab.incident.title, { code: 'L-0931' }))
  await expect(incidentStep(page)).toHaveAttribute('aria-labelledby', /.+/)
  await expect(kindRadio(page, 'SLOT_TAKEN')).toBeFocused()
  await expect(incidentStep(page).getByRole('radio')).toHaveCount(3)
  for (const kind of ['SLOT_TAKEN', 'WRONG_POSITION', 'OTHER'] as const) {
    await expect(kindRadio(page, kind)).not.toBeChecked()
    // Ô lựa chọn (nhãn bọc radio) cao ≥ 48px.
    const option = await box(kindOption(page, kind))
    expect(option.height, kind).toBeGreaterThanOrEqual(48)
  }
  // Ghi chú tùy chọn khi chưa chọn "Khác": nhãn không kèm "(bắt buộc)".
  await expect(incidentStep(page).getByLabel(cab.incident.noteLabel, { exact: true })).toHaveAttribute('maxlength', '500')
  await expect(noteInput(page)).toHaveAttribute('placeholder', /^Ví dụ: /)
  // Không modal: bước hai nằm giữa thẻ hiện tại và lệnh kế tiếp.
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const cardBox = await box(card(page))
  const stepBox = await box(incidentStep(page))
  const nextBox = await box(page.locator('[data-slot=order-next]'))
  expect(stepBox.y).toBeGreaterThanOrEqual(cardBox.y + cardBox.height)
  expect(stepBox.y + stepBox.height).toBeLessThanOrEqual(nextBox.y)

  // Thanh đáy: "Hủy" (ngoại lệ) và "Gửi báo sự cố" (chính); "Bắt đầu" và "Báo sự cố" không hiện.
  await expect(primary(page)).toHaveCount(0)
  await expect(reportButton(page)).toHaveCount(0)
  await expect(incidentCancel(page)).toHaveText(cab.incident.cancel)
  await expect(incidentSubmit(page)).toHaveText(cab.incident.submit)
  await expect(incidentSubmit(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(incidentBlocked(page)).toHaveText(cab.incident.needKind)
  await expect(incidentSubmit(page)).toHaveAccessibleDescription(cab.incident.needKind)
  await incidentSubmit(page).click({ force: true })
  await page.waitForTimeout(200)
  expect(mock.posts).toBe(0)

  // "Hủy": đóng, focus về "Báo sự cố", nút chính trở lại; mở lại thì lựa chọn cũ đã bỏ.
  await kindRadio(page, 'WRONG_POSITION').check()
  await incidentCancel(page).click()
  await expect(incidentStep(page)).toHaveCount(0)
  await expect(reportButton(page)).toBeFocused()
  await expect(primary(page)).toHaveText(cab.action.start)
  await reportButton(page).click()
  await expect(kindRadio(page, 'WRONG_POSITION')).not.toBeChecked()
  expect(mock.calls).toEqual([])
  await context.close()
})

test('"Báo sự cố" khóa khi đang gửi "Bắt đầu" và trong 1 giây sau khi trạng thái lệnh đổi: aria-disabled, chạm (kể cả cưỡng) không mở bước hai; hết khóa thì mở được', async ({
  browser,
}) => {
  const current = orderJson(931)
  const next = [orderJson(932)]
  const { context, page, mock } = await openCabin(browser, ordersJson(current, next), PHONE, undefined, true)
  const answer = gate()
  mock.onStart = async (route) => {
    await answer.promise
    mock.data = ordersJson({ ...current, status: 'IN_PROGRESS', status_label: 'Đang làm', started_by_me: true }, next)
    await route.fulfill({ json: actionJson('STARTED', current) })
  }
  await expect(reportButton(page)).not.toHaveAttribute('aria-disabled')
  // Giờ đứng yên: 1 giây khóa chỉ hết khi test cho đồng hồ chạy.
  await pauseClock(page)

  await primary(page).click()
  await expect(primary(page)).toHaveText(cab.action.starting)
  await expect(reportButton(page)).toHaveAttribute('aria-disabled', 'true')
  await reportButton(page).click({ force: true })
  await page.waitForTimeout(200)
  await expect(incidentStep(page)).toHaveCount(0)

  answer.open()
  await expect(primary(page)).toHaveText(cab.action.complete)
  await expect(reportButton(page)).toHaveAttribute('aria-disabled', 'true')
  await reportButton(page).click({ force: true })
  await page.waitForTimeout(200)
  await expect(incidentStep(page)).toHaveCount(0)
  await page.clock.runFor(COOLDOWN_MS)
  await expect(reportButton(page)).not.toHaveAttribute('aria-disabled')
  await reportButton(page).click()
  await expect(incidentStep(page)).toBeVisible()
  expect(mock.calls).toHaveLength(1)
  await context.close()
})

test('gửi được (đang chạm danh sách): một POST kèm Idempotency-Key dù chạm đúp, "Đang gửi…" aria-busy giữ cỡ; bước hai đóng, câu "Đã báo sự cố …", lệnh độc lập kế tiếp lên đầu ngay (không chờ bỏ giữ, không dải "Lệnh mới"), lệnh bị dừng có chip "Tạm dừng · chờ Điều độ chọn ô mới"; nút khóa 1 giây', async ({
  browser,
}) => {
  const current = orderJson(931, 'RELEASED', { target_version: 3 })
  const next = [orderJson(932), orderJson(933)]
  const { context, page, mock, vibrations } = await openLive(browser, ordersJson(current, next))
  const answer = gate()
  const reread = gate()
  mock.onIncident = async (route) => {
    await answer.promise
    // Lần đọc lại ngay sau kết quả chờ tới khi test mở: thấy được trạng thái ngay sau kết quả.
    mock.hold = reread.promise
    mock.data = ordersJson(orderJson(932), [
      orderJson(931, 'SUSPENDED', { target_version: 3, issue: 'Ô đích đã có container.' }),
      orderJson(933),
    ])
    await route.fulfill({ json: incidentJson(current) })
  }
  await expect(reportButton(page)).toBeVisible()
  await pauseClock(page)

  // Chạm danh sách rồi thả: còn giữ tới 1 giây sau (đồng hồ dừng).
  await pressOn(page, card(page))
  await page.mouse.up()
  await reportButton(page).click()
  await kindRadio(page, 'SLOT_TAKEN').check()
  await expect(incidentSubmit(page)).not.toHaveAttribute('aria-disabled')
  await expect(incidentBlocked(page)).toHaveCount(0)
  const before = await box(incidentSubmit(page))
  await incidentSubmit(page).click()
  await expect(incidentSubmit(page)).toHaveText(cab.incident.submitting)
  await expect(incidentSubmit(page)).toHaveAttribute('aria-busy', 'true')
  await expect(incidentCancel(page)).toHaveAttribute('aria-disabled', 'true')
  const during = await box(incidentSubmit(page))
  expect([during.width, during.height]).toEqual([before.width, before.height])
  // Chạm đúp trong lúc gửi: không có POST thứ hai.
  await incidentSubmit(page).click({ force: true })
  await incidentSubmit(page).click({ force: true })
  expect(mock.calls).toHaveLength(1)

  answer.open()
  await expect(incidentStep(page)).toHaveCount(0)
  await expect(liveRegion(page)).toHaveText(fill(cab.incident.announce, { code: 'L-0931' }))
  // Ngay sau kết quả (lần đọc lại chưa về): lệnh tạm dừng tại chỗ, nút chính nhận focus.
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await expect(statusChip(page)).toHaveAttribute('data-variant', 'paused')
  await expect(statusChip(page)).toHaveText(cab.incident.paused)
  await expect(reportButton(page)).toHaveCount(0)
  await expect(primary(page)).toBeFocused()

  // Lần đọc lại: áp ngay dù vẫn đang giữ (đồng hồ mới chạy 50ms trong 1 giây giữ).
  mock.hold = null
  reread.open()
  await expect.poll(async () => {
    await page.clock.runFor(10)
    return card(page).getAttribute('data-order-id')
  }).toBe('932')
  expect(await previewIds(page)).toEqual(['931', '933'])
  await expect(previews(page).nth(0).locator('[data-slot=chip][data-variant=paused]')).toHaveText(cab.incident.paused)
  await expect(liveBanner(page)).toHaveCount(0)
  await expect(page.locator('[data-new]')).toHaveCount(0)
  await expect(liveRegion(page)).toHaveText(fill(cab.incident.announce, { code: 'L-0931' }))
  expect(await vibrations()).toEqual([])
  // Lệnh hiện tại mới: nút khóa 1 giây; "Báo sự cố" hiện lại cho L-0932.
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(reportButton(page)).toBeVisible()
  await expect(reportButton(page)).toHaveAttribute('aria-disabled', 'true')
  await page.clock.runFor(COOLDOWN_MS)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  await expect(reportButton(page)).not.toHaveAttribute('aria-disabled')

  expect(mock.posts).toBe(1)
  expect(mock.calls).toEqual([
    {
      kind: 'incident',
      id: 931,
      key: expect.stringMatching(UUID),
      body: { kind: 'SLOT_TAKEN', note: null, target_version: 3, rtg_id: MOCK_RTG_ID },
    },
  ])
  await context.close()
})

test('"Khác" thiếu ghi chú: "Gửi báo sự cố" aria-disabled kèm "Cần ghi chú cho sự cố Khác.", chạm không gửi; có ghi chú thì gửi kèm ghi chú; 422 tại `note` hiện dưới ô ghi chú, sửa thì mất', async ({
  browser,
}) => {
  const current = orderJson(931)
  const { context, page, mock } = await openCabin(browser, ordersJson(current))
  const NOTE_ERROR = 'Ghi chú tối đa 500 ký tự.'
  mock.onIncident = async (route) =>
    route.fulfill({
      status: 422,
      json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { note: [NOTE_ERROR] } },
    })
  await reportButton(page).click()
  await kindRadio(page, 'OTHER').check()
  // "Khác": ghi chú bắt buộc.
  await expect(incidentStep(page).getByLabel(`${cab.incident.noteLabel} ${common.form.required}`, { exact: true })).toBeVisible()
  await expect(incidentSubmit(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(incidentBlocked(page)).toHaveText(cab.incident.needNote)
  await expect(incidentSubmit(page)).toHaveAccessibleDescription(cab.incident.needNote)
  await incidentSubmit(page).click({ force: true })
  await noteInput(page).fill('   ')
  await expect(incidentSubmit(page)).toHaveAttribute('aria-disabled', 'true')
  await noteInput(page).press('Enter')
  await page.waitForTimeout(200)
  expect(mock.posts).toBe(0)

  await noteInput(page).fill('  Cẩu bị kẹt, không hạ được.  ')
  await expect(incidentSubmit(page)).not.toHaveAttribute('aria-disabled')
  await expect(incidentBlocked(page)).toHaveCount(0)
  await incidentSubmit(page).click()
  await expect(noteInput(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(incidentStep(page)).toContainText(NOTE_ERROR)
  await expect(incidentError(page)).toHaveCount(0)
  await expect(incidentStep(page)).toBeVisible()
  await noteInput(page).fill('Cẩu bị kẹt.')
  await expect(noteInput(page)).not.toHaveAttribute('aria-invalid')
  expect(mock.calls).toHaveLength(1)
  expect(mock.calls[0].body).toEqual({ kind: 'OTHER', note: 'Cẩu bị kẹt, không hạ được.', target_version: 1, rtg_id: MOCK_RTG_ID })
  await context.close()
})

test('ô đích đổi (409 TARGET_CHANGED): câu máy chủ + "Ô đích vừa đổi, đã tải lại lệnh." trong alert của bước hai, đọc lại lệnh; gửi lại dùng target_version mới, key mới', async ({
  browser,
}) => {
  const current = orderJson(931)
  const { context, page, mock } = await openCabin(browser, ordersJson(current, [orderJson(932)]))
  const MESSAGE = 'Ô đích của lệnh vừa đổi. Xem lại lệnh rồi làm tiếp.'
  const moved = { ...current, target: slotJson('F6-40-4-1'), target_version: 2 }
  mock.onIncident = async (route) => {
    mock.data = ordersJson(moved, [orderJson(932)])
    mock.onIncident = async (again) => {
      mock.data = ordersJson(orderJson(932), [{ ...moved, status: 'SUSPENDED', status_label: 'Tạm dừng' }])
      await again.fulfill({ json: incidentJson(moved) })
    }
    await route.fulfill({ status: 409, json: errorJson('TARGET_CHANGED', MESSAGE) })
  }
  await reportButton(page).click()
  await kindRadio(page, 'SLOT_TAKEN').check()
  const readsBefore = mock.reads
  await incidentSubmit(page).click()

  await expect(incidentError(page)).toHaveAttribute('role', 'alert')
  await expect(incidentError(page)).toHaveText(`${MESSAGE} ${cab.action.targetChanged}`)
  await expect(incidentError(page).getByRole('button')).toHaveCount(0)
  await expect(card(page).locator('[data-slot=order-target]')).toHaveText('F6-40-4-1')
  expect(mock.reads).toBeGreaterThan(readsBefore)
  // Bước hai vẫn mở, lựa chọn còn nguyên.
  await expect(kindRadio(page, 'SLOT_TAKEN')).toBeChecked()

  await incidentSubmit(page).click()
  await expect(incidentStep(page)).toHaveCount(0)
  await expect(card(page)).toHaveAttribute('data-order-id', '932')
  expect(mock.calls).toHaveLength(2)
  expect(mock.calls[1].body).toEqual({ kind: 'SLOT_TAKEN', note: null, target_version: 2, rtg_id: MOCK_RTG_ID })
  expect(mock.calls[1].key).toMatch(UUID)
  expect(mock.calls[1].key).not.toBe(mock.calls[0].key)
  await context.close()
})

test('sai trạng thái (409 INVALID_TRANSITION), không thuộc RTG (403): chỉ câu máy chủ trong alert của bước hai, không "Thử lại", đọc lại lệnh; lệnh hiện tại đổi sang lệnh khác hoặc cùng lệnh sang Tạm dừng thì bước hai đóng, không gửi, focus không rơi', async ({
  browser,
}) => {
  const current = orderJson(931)
  const { context, page, mock } = await openCabin(browser, ordersJson(current, [orderJson(932)]))
  const answers: [number, string, string][] = [
    [409, 'INVALID_TRANSITION', 'Trạng thái hiện tại không cho phép thao tác này.'],
    [403, 'PERMISSION_DENIED', 'Lệnh này không thuộc RTG của bạn trong ca hiện tại.'],
  ]
  mock.onIncident = async (route) => {
    const [status, code, message] = answers[mock.calls.length - 1]
    await route.fulfill({ status, json: errorJson(code, message) })
  }
  await reportButton(page).click()
  await kindRadio(page, 'WRONG_POSITION').check()
  for (const [, , message] of answers) {
    const readsBefore = mock.reads
    await incidentSubmit(page).click()
    await expect(incidentError(page)).toHaveText(message)
    // Lệnh có thể đã đổi trạng thái hay RTG: đọc lại ngay.
    await expect.poll(() => mock.reads).toBeGreaterThan(readsBefore)
    await expect(incidentError(page).getByRole('button')).toHaveCount(0)
    await expect(incidentStep(page)).toBeVisible()
    await expect(card(page)).toHaveAttribute('data-order-id', '931')
  }
  expect(mock.calls).toHaveLength(2)

  // Poll đưa lệnh khác lên vị trí hiện tại: bước hai đóng, không gửi gì thêm.
  mock.data = ordersJson(orderJson(940), [current, orderJson(932)])
  await expect(card(page)).toHaveAttribute('data-order-id', '940', FRESH)
  await expect(incidentStep(page)).toHaveCount(0)
  await expect(incidentCancel(page)).toHaveCount(0)
  await expect(reportButton(page)).toBeVisible()
  await expect(primary(page)).toHaveText(cab.action.start)
  expect(mock.calls).toHaveLength(2)

  // Cùng lệnh hết báo sự cố được (poll: Tạm dừng) trong lúc focus ở trong bước hai: bước hai đóng, focus về
  // nút chính (không còn "Báo sự cố"), không gửi.
  await expect(reportButton(page)).not.toHaveAttribute('aria-disabled')
  await reportButton(page).click()
  await expect(kindRadio(page, 'SLOT_TAKEN')).toBeFocused()
  mock.data = ordersJson(orderJson(940, 'SUSPENDED', { issue: 'Ô đích đã có container.' }), [current, orderJson(932)])
  await expect(statusChip(page)).toHaveText(cab.incident.paused, FRESH)
  await expect(incidentStep(page)).toHaveCount(0)
  await expect(reportButton(page)).toHaveCount(0)
  await expect(primary(page)).toBeFocused()
  expect(mock.calls).toHaveLength(2)
  await context.close()
})

test('lỗi mạng, rồi 5xx: câu lỗi kèm "Thử lại" trong bước hai; "Thử lại" hay bấm lại "Gửi báo sự cố" gửi lại cùng Idempotency-Key, cùng thân; sửa lựa chọn sau lỗi thì lần gửi sau là key mới', async ({
  browser,
}) => {
  const current = orderJson(931, 'RELEASED', { target_version: 5 })
  const { context, page, mock } = await openCabin(browser, ordersJson(current, [orderJson(932)]))
  const plan: ('abort' | 500 | 200)[] = ['abort', 500, 'abort', 200]
  mock.onIncident = async (route) => {
    const step = plan.shift()
    if (step === 'abort') return route.abort('internetdisconnected')
    if (step === 500) return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
    mock.data = ordersJson(orderJson(932), [{ ...current, status: 'SUSPENDED', status_label: 'Tạm dừng' }])
    return route.fulfill({ json: incidentJson(current) })
  }
  await reportButton(page).click()
  await kindRadio(page, 'SLOT_TAKEN').check()
  await incidentSubmit(page).click()
  await expect(incidentError(page)).toHaveAttribute('role', 'alert')
  await expect(incidentError(page)).toContainText(common.errors.network)
  const retry = incidentError(page).getByRole('button', { name: cab.action.retry, exact: true })
  await expect(retry).toBeVisible()
  expect((await box(retry)).height).toBeGreaterThanOrEqual(48)
  // Bấm lại nút chính "Gửi báo sự cố" (không sửa lựa chọn) cũng là thử lại: cùng key, cùng thân.
  await incidentSubmit(page).click()
  await expect(incidentError(page)).toContainText(common.errors.server)
  expect(mock.calls).toHaveLength(2)
  expect(mock.calls[1].key).toBe(mock.calls[0].key)
  expect(mock.calls[1].body).toEqual(mock.calls[0].body)
  await retry.click()
  await expect(incidentError(page)).toContainText(common.errors.network)
  expect(mock.calls).toHaveLength(3)
  for (const call of mock.calls) {
    expect(call.key).toBe(mock.calls[0].key)
    expect(call.body).toEqual({ kind: 'SLOT_TAKEN', note: null, target_version: 5, rtg_id: MOCK_RTG_ID })
  }

  // Sửa lựa chọn: "Thử lại" (gửi lựa chọn cũ) mất; gửi lần sau là yêu cầu mới.
  await kindRadio(page, 'WRONG_POSITION').check()
  await expect(incidentError(page)).toHaveCount(0)
  await incidentSubmit(page).click()
  await expect(incidentStep(page)).toHaveCount(0)
  await expect(card(page)).toHaveAttribute('data-order-id', '932')
  expect(mock.calls).toHaveLength(4)
  expect(mock.calls[3].key).toMatch(UUID)
  expect(mock.calls[3].key).not.toBe(mock.calls[0].key)
  expect(mock.calls[3].body).toEqual({ kind: 'WRONG_POSITION', note: null, target_version: 5, rtg_id: MOCK_RTG_ID })
  await context.close()
})

test('mất kết nối: "Báo sự cố" aria-disabled kèm "Mất kết nối, chưa gửi được." (không mở); bước hai đang mở thì "Gửi báo sự cố" aria-disabled kèm dòng đó, chạm hay Enter không gửi', async ({
  browser,
}) => {
  const current = orderJson(931)
  const { context, page, mock } = await openCabin(browser, ordersJson(current, [orderJson(932)]))
  await expect(reportButton(page)).toBeVisible()

  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await expect(reportButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(reportButton(page)).toHaveAccessibleDescription(cab.connection.blocked)
  // Dòng mất kết nối dùng chung với nút chính: chỉ một dòng.
  await expect(offlineNote(page)).toHaveCount(1)
  await expect(offlineNote(page)).toHaveText(cab.connection.blocked)
  await reportButton(page).click({ force: true })
  await expect(incidentStep(page)).toHaveCount(0)

  await setOffline(context, mock, false)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'reconnected')
  await expect(reportButton(page)).not.toHaveAttribute('aria-disabled')
  await reportButton(page).click()
  await kindRadio(page, 'SLOT_TAKEN').check()
  await expect(incidentSubmit(page)).not.toHaveAttribute('aria-disabled')

  await setOffline(context, mock, true)
  await expect(incidentSubmit(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(offlineNote(page)).toHaveText(cab.connection.blocked)
  await expect(incidentSubmit(page)).toHaveAccessibleDescription(cab.connection.blocked)
  for (let index = 0; index < 3; index += 1) await incidentSubmit(page).click({ force: true })
  await noteInput(page).press('Enter')
  await page.waitForTimeout(300)
  expect(mock.posts).toBe(0)
  expect(mock.calls).toEqual([])
  await expect(incidentStep(page)).toBeVisible()
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await context.close()
})

test('lệnh đang làm: báo sự cố được; máy chủ giữ lệnh ở vị trí hiện tại với chip "Tạm dừng · chờ Điều độ chọn ô mới"; lệnh tạm dừng thì không có nút "Báo sự cố"', async ({
  browser,
}) => {
  const current = orderJson(931, 'IN_PROGRESS', { started_by_me: true })
  const next = [orderJson(932)]
  const { context, page, mock } = await openCabin(browser, ordersJson(current, next))
  const SERVER_ISSUE = 'Container không đúng vị trí.'
  mock.onIncident = async (route) => {
    mock.data = ordersJson({ ...current, status: 'SUSPENDED', status_label: 'Tạm dừng', issue: SERVER_ISSUE }, next)
    await route.fulfill({ json: incidentJson(current) })
  }
  await expect(primary(page)).toHaveText(cab.action.complete)
  await reportButton(page).click()
  await kindRadio(page, 'WRONG_POSITION').check()
  await incidentSubmit(page).click()

  await expect(incidentStep(page)).toHaveCount(0)
  await expect(liveRegion(page)).toHaveText(fill(cab.incident.announce, { code: 'L-0931' }))
  await expect(card(page).locator('[data-slot=order-issue]')).toHaveText(SERVER_ISSUE, FRESH)
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await expect(statusChip(page)).toHaveAttribute('data-variant', 'paused')
  await expect(statusChip(page)).toHaveText(cab.incident.paused)
  await expect(reportButton(page)).toHaveCount(0)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(blockedNote(page)).toHaveText(cab.action.suspended)
  expect(await previewIds(page)).toEqual(['932'])
  expect(mock.calls).toEqual([
    {
      kind: 'incident',
      id: 931,
      key: expect.stringMatching(UUID),
      body: { kind: 'WRONG_POSITION', note: null, target_version: 1, rtg_id: MOCK_RTG_ID },
    },
  ])
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Chuỗi đảo (story 5.6 phần B)
// ---------------------------------------------------------------------------------------

const reshuffleRow = (page: Page) => card(page).locator('[data-slot=order-reshuffle]')
const reshuffledRow = (page: Page) => card(page).locator('[data-slot=order-reshuffled]')

/** Lệnh đảo bước `step`/2 phục vụ L-0931 (id 940 + step). */
function reshuffleJson(step: number, status: OrderStatus = 'RELEASED'): CabinOrderOut {
  return orderJson(940 + step, status, {
    kind: 'RESHUFFLE',
    kind_label: 'Đảo chuyển',
    target_source: 'FALLBACK',
    reshuffle: { step, total: 2, serves_code: 'L-0931' },
  })
}

test('chuỗi đảo: thẻ lệnh đảo bước 1/2 ghi "Đảo 1/2 cho L-0931" ngay dưới dòng đầu; dòng xem trước của bước 2/2 ghi "Đảo 2/2 cho L-0931" thay nhãn loại; chuỗi xong thì lệnh chính ghi "Đã đảo 2/2 · container ở tier trên cùng"; lệnh thường không có dòng nào', async ({
  browser,
}) => {
  const current = reshuffleJson(1)
  const second = reshuffleJson(2)
  const served = orderJson(931)
  const plain = orderJson(935)
  const { context, page, mock } = await openCabin(browser, ordersJson(current, [second, served, plain]))

  // Thẻ hiện tại: dòng đầu là nhãn loại của máy chủ, dòng đảo ngay dưới, trước số container.
  await expect(card(page)).toHaveAttribute('data-order-id', '941')
  await expect(card(page).getByRole('heading', { level: 2 })).toHaveText('Đảo chuyển · L-0941')
  await expect(reshuffleRow(page)).toHaveText(fill(cab.card.reshuffle, { step: 1, total: 2, code: 'L-0931' }))
  await expect(reshuffleRow(page)).toHaveText('Đảo 1/2 cho L-0931')
  await expect(reshuffleRow(page).getByText('L-0931', { exact: true })).toHaveCSS('font-family', /JetBrains Mono/)
  await expect(reshuffledRow(page)).toHaveCount(0)
  const heading = await box(card(page).getByRole('heading', { level: 2 }))
  const row = await box(reshuffleRow(page))
  const container = await box(card(page).locator('[data-slot=order-container]'))
  expect(row.y, 'dòng đảo dưới dòng đầu').toBeGreaterThanOrEqual(heading.y + heading.height - 0.5)
  expect(row.y + row.height, 'dòng đảo trên số container').toBeLessThanOrEqual(container.y + 0.5)

  // Lệnh kế tiếp: lệnh đảo bước 2/2 ghi chữ chuỗi thay nhãn loại; lệnh chính và lệnh thường giữ nhãn loại.
  await expect(previews(page)).toHaveCount(3)
  await expect(previews(page).nth(0)).toContainText(
    `${fill(cab.card.reshuffle, { step: 2, total: 2, code: 'L-0931' })} · ${second.code} · ${second.container.number_display} → ${cab.card.to} ${second.target!.code}`,
  )
  await expect(previews(page).nth(0)).not.toContainText(second.kind_label)
  await expect(previews(page).nth(0).getByText('L-0931', { exact: true })).toHaveCSS('font-family', /JetBrains Mono/)
  for (const [index, order] of [served, plain].entries()) {
    await expect(previews(page).nth(index + 1)).toContainText(
      `${order.kind_label} · ${order.code} · ${order.container.number_display}`,
    )
    await expect(previews(page).nth(index + 1)).not.toContainText('Đảo ')
  }

  // Cả chuỗi xong: lệnh chính lên đầu với `reshuffled {total: 2}`.
  mock.data = ordersJson({ ...served, reshuffled: { total: 2 } }, [plain])
  await expect(card(page)).toHaveAttribute('data-order-id', '931', FRESH)
  await expect(card(page).getByRole('heading', { level: 2 })).toHaveText('Dời container · L-0931')
  await expect(reshuffledRow(page)).toHaveText(fill(cab.card.reshuffled, { total: 2 }))
  await expect(reshuffledRow(page)).toHaveText('Đã đảo 2/2 · container ở tier trên cùng')
  await expect(reshuffleRow(page)).toHaveCount(0)
  await expect(previews(page).nth(0)).toContainText(`${plain.kind_label} · ${plain.code}`)

  // Lệnh thường: không có dòng đảo nào, thẻ như trước story 5.6.
  mock.data = ordersJson(plain, [orderJson(936)])
  await expect(card(page)).toHaveAttribute('data-order-id', '935', FRESH)
  await expect(reshuffleRow(page)).toHaveCount(0)
  await expect(reshuffledRow(page)).toHaveCount(0)
  await expect(previews(page).nth(0)).not.toContainText('Đảo ')
  expect(mock.calls).toEqual([])
  await context.close()
})

test('khung 320 (cỡ hiển thị lớn), lệnh đảo: dòng "Đảo 1/2 cho L-0931" thấy được ngay dưới dòng đầu, nằm trong thẻ, không cuộn ngang', async ({
  browser,
}) => {
  const viewport = { width: 320, height: 640 }
  const { context, page } = await openCabin(browser, ordersJson(reshuffleJson(1), [reshuffleJson(2), orderJson(931)]), viewport)
  await expect(reshuffleRow(page)).toHaveText('Đảo 1/2 cho L-0931')
  await expect(reshuffleRow(page)).toBeInViewport()
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0)
  const cardBox = await box(card(page))
  const row = await box(reshuffleRow(page))
  expect(row.x + row.width, 'dòng đảo trong thẻ').toBeLessThanOrEqual(cardBox.x + cardBox.width + 0.5)
  await previews(page).nth(0).scrollIntoViewIfNeeded()
  await expect(previews(page).nth(0)).toContainText('Đảo 2/2 cho L-0931')
  expect((await box(previews(page).nth(0))).height).toBeGreaterThanOrEqual(48)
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

// Story 4.6 phần A: dải mất kết nối và dòng "Mất kết nối, chưa gửi được." ở khung hẹp nhất và xoay ngang.
for (const frame of FRAMES.filter((item) => item.viewport.width === 320 || item.landscape)) {
  test(`khung ${frame.name}, mất kết nối: dải, thẻ, 3 dòng xem trước, dòng lý do và nút đều thấy được, không cuộn ngang`, async ({
    browser,
  }) => {
    const current = orderJson(931, 'RELEASED', {
      kind: 'LOAD',
      kind_label: 'Xếp tàu',
      cut_off: new Date(Date.now() + 30 * 3_600_000).toISOString(),
      sts: 'QC17',
      target: slotJson('H12-75-6-5'),
      priority_reason: 'Xếp tàu Sông Hậu 2611W, cut-off còn 30 giờ.',
    })
    const next = [orderJson(932, 'SUSPENDED'), orderJson(933), orderJson(934, 'IN_PROGRESS')]
    const { context, page, mock } = await openCabin(browser, ordersJson(current, next), frame.viewport)
    await expect(card(page)).toBeVisible()
    await setOffline(context, mock, true)
    await expect(connectionBanner(page)).toHaveText(cab.connection.lost)
    await expect(offlineNote(page)).toHaveText(cab.connection.blocked)
    await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
    expect(await horizontalOverflow(page), frame.name).toBeLessThanOrEqual(0)

    for (const target of [
      connectionBanner(page),
      card(page),
      ...[0, 1, 2].map((index) => previews(page).nth(index)),
      offlineNote(page),
      primary(page),
    ]) {
      await target.scrollIntoViewIfNeeded()
      await expect(target).toBeInViewport()
    }
    expect((await box(primary(page))).height, 'nút chính').toBeGreaterThanOrEqual(56)
    // Dải không tràn khỏi khối chính.
    const banner = await box(connectionBanner(page))
    const main = await box(page.getByRole('main'))
    expect(banner.x + banner.width, 'dải').toBeLessThanOrEqual(main.x + main.width + 0.5)

    const cardBox = await box(card(page))
    if (frame.landscape) {
      const button = await box(primary(page))
      expect(button.x, 'nút ở cột phải').toBeGreaterThanOrEqual(cardBox.x + cardBox.width)
    } else {
      await page.evaluate('window.scrollTo(0, document.documentElement.scrollHeight)')
      const last = await box(previews(page).nth(2))
      const bar = await box(actionBar(page))
      expect(last.y + last.height, 'dòng cuối không nằm dưới thanh đáy').toBeLessThanOrEqual(bar.y + 0.5)
    }
    await context.close()
  })
}

// Story 4.6 phần B: dải "Lệnh mới" ở khung hẹp nhất.
test('khung 320 (cỡ hiển thị lớn), lệnh mới: dải "Lệnh mới", thẻ, 3 dòng xem trước (chip "Mới") và nút đều thấy được, không cuộn ngang, dải không tràn', async ({
  browser,
}) => {
  const current = orderJson(931, 'IN_PROGRESS', {
    started_by_me: true,
    kind: 'LOAD',
    kind_label: 'Xếp tàu',
    cut_off: new Date(Date.now() + 30 * 3_600_000).toISOString(),
    sts: 'QC17',
    target: slotJson('H12-75-6-5'),
    priority_reason: 'Xếp tàu Sông Hậu 2611W, cut-off còn 30 giờ.',
  })
  const { context, page, mock } = await openLive(browser, ordersJson(current, [orderJson(932, 'SUSPENDED'), orderJson(933)]), {
    viewport: { width: 320, height: 640 },
  })
  await expect(previews(page)).toHaveCount(2)
  await pauseClock(page)
  await nextPoll(page, mock, ordersJson(current, [orderJson(932, 'SUSPENDED'), orderJson(933), orderJson(1234)]))
  await expect(liveBanner(page)).toHaveText(fill(cab.live.one, { code: 'L-1234', position: cab.live.position.third }))
  await expect(newChip(previews(page).nth(2))).toBeVisible()
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0)

  for (const target of [card(page), liveBanner(page), ...[0, 1, 2].map((index) => previews(page).nth(index)), primary(page)]) {
    await target.scrollIntoViewIfNeeded()
    await expect(target).toBeInViewport()
  }
  for (const index of [0, 1, 2]) {
    expect((await box(previews(page).nth(index))).height, `dòng ${index + 1}`).toBeGreaterThanOrEqual(48)
  }
  const banner = await box(liveBanner(page))
  const main = await box(page.getByRole('main'))
  expect(banner.x + banner.width, 'dải').toBeLessThanOrEqual(main.x + main.width + 0.5)
  const chip = await box(newChip(previews(page).nth(2)))
  const row = await box(previews(page).nth(2))
  expect(chip.x + chip.width, 'chip "Mới"').toBeLessThanOrEqual(row.x + row.width + 0.5)
  await page.evaluate('window.scrollTo(0, document.documentElement.scrollHeight)')
  const last = await box(previews(page).nth(2))
  const bar = await box(actionBar(page))
  expect(last.y + last.height, 'dòng cuối không nằm dưới thanh đáy').toBeLessThanOrEqual(bar.y + 0.5)
  await context.close()
})

// Story 4.7 phần B: bước hai "Báo sự cố" đang mở ở khung hẹp nhất và xoay ngang.
for (const frame of FRAMES.filter((item) => item.viewport.width === 320 || item.landscape)) {
  test(`khung ${frame.name}, bước hai "Báo sự cố" mở (lệnh LOAD: 2 lựa chọn): tiêu đề, các lựa chọn, ô ghi chú, dòng lý do, "Hủy" và "Gửi báo sự cố" đều thấy được, không cuộn ngang, vùng chạm ≥ 48px`, async ({
    browser,
  }) => {
    const current = orderJson(931, 'RELEASED', {
      kind: 'LOAD',
      kind_label: 'Xếp tàu',
      cut_off: new Date(Date.now() + 30 * 3_600_000).toISOString(),
      sts: 'QC17',
      target: slotJson('H12-75-6-5'),
      priority_reason: 'Xếp tàu Sông Hậu 2611W, cut-off còn 30 giờ.',
    })
    const next = [orderJson(932, 'SUSPENDED'), orderJson(933), orderJson(934)]
    const { context, page } = await openCabin(browser, ordersJson(current, next), frame.viewport)
    await expect(card(page)).toBeVisible()
    await reportButton(page).click()
    await kindRadio(page, 'OTHER').check()
    await expect(incidentBlocked(page)).toHaveText(cab.incident.needNote)
    expect(await horizontalOverflow(page), frame.name).toBeLessThanOrEqual(0)

    // Lệnh xếp tàu (LOAD) không có ô đích trong bãi: không có "Ô đích đã có container" (máy chủ luôn từ chối).
    await expect(kindRadio(page, 'SLOT_TAKEN')).toHaveCount(0)
    await expect(incidentStep(page).getByRole('radio')).toHaveCount(2)
    const options = (['WRONG_POSITION', 'OTHER'] as const).map((kind) => kindOption(page, kind))
    for (const target of [
      incidentStep(page).getByRole('heading', { level: 2 }),
      ...options,
      noteInput(page),
      incidentBlocked(page),
      incidentCancel(page),
      incidentSubmit(page),
    ]) {
      await target.scrollIntoViewIfNeeded()
      await expect(target).toBeInViewport()
    }
    for (const option of options) expect((await box(option)).height, 'lựa chọn').toBeGreaterThanOrEqual(48)
    expect((await box(noteInput(page))).height, 'ô ghi chú').toBeGreaterThanOrEqual(48)
    expect((await box(incidentCancel(page))).height, '"Hủy"').toBeGreaterThanOrEqual(48)
    expect((await box(incidentSubmit(page))).height, '"Gửi báo sự cố"').toBeGreaterThanOrEqual(56)
    // Bước hai và các lựa chọn không tràn khỏi khối chính.
    const main = await box(page.getByRole('main'))
    const step = await box(incidentStep(page))
    expect(step.x + step.width, 'bước hai').toBeLessThanOrEqual(main.x + main.width + 0.5)
    for (const option of options) {
      const area = await box(option)
      expect(area.x + area.width, 'lựa chọn').toBeLessThanOrEqual(step.x + step.width + 0.5)
    }

    if (frame.landscape) {
      // Xoay ngang: nút ở cột phải, cạnh nội dung.
      const button = await box(incidentSubmit(page))
      expect(button.x, 'nút ở cột phải').toBeGreaterThanOrEqual(step.x + step.width)
    } else {
      // Cuộn hết trang: dòng xem trước cuối nằm trên thanh đáy cố định.
      await page.evaluate('window.scrollTo(0, document.documentElement.scrollHeight)')
      const last = await box(previews(page).nth(2))
      const bar = await box(actionBar(page))
      expect(last.y + last.height, 'dòng cuối không nằm dưới thanh đáy').toBeLessThanOrEqual(bar.y + 0.5)
    }
    await context.close()
  })
}

// ---------------------------------------------------------------------------------------
// R1 máy tính (01/12/2026, giả): từ 1024px Lái RTG dùng top bar, R1 trong khung `page` hai cột, nút cỡ app
// ngay dưới thẻ (FieldActions `inline`)
// ---------------------------------------------------------------------------------------

const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const settingsButton = (page: Page) => page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })
const subtitle = (page: Page) => page.locator('[data-slot=cabin-subtitle]')
const sideColumn = (page: Page) => page.locator('[data-slot=cabin-side]')
const actionRow = (page: Page) => page.locator('[data-slot=field-action-row]')

test('máy tính 1440×900: top bar có nav "Cabin RTG" (không nút "Cài đặt"), dòng phụ RTG · block · ca dưới h1, khung ≤ 1240px, hai cột (thẻ trái, "Tiếp theo" phải), nút cỡ app ngay dưới thẻ trong trang (không thanh đáy), bấm "Bắt đầu" được', async ({
  browser,
}) => {
  const current = orderJson(931)
  const next = [orderJson(932), orderJson(933), orderJson(934)]
  const shift = shiftJson()
  const { context, page, mock } = await openCabin(browser, ordersJson(current, next), DESKTOP, shift)
  mock.onStart = async (route) => {
    mock.data = ordersJson({ ...current, status: 'IN_PROGRESS', status_label: 'Đang làm', started_by_me: true }, next)
    await route.fulfill({ json: actionJson('STARTED', current) })
  }
  await expect(card(page)).toHaveAttribute('data-order-id', '931')

  // Top bar như Điều độ: nav-pill một mục "Cabin RTG" đang chọn; không có header hiện trường.
  await expect(mainNav(page).getByRole('link')).toHaveText([common.shell.screens.cabin])
  await expect(mainNav(page).getByRole('link')).toHaveAttribute('aria-current', 'page')
  await expect(settingsButton(page)).toHaveCount(0)
  await expect(page.locator('[data-slot=field-header-title]')).toHaveCount(0)

  // Dòng phụ ngay dưới h1: chữ dòng đầu header hiện trường ("RTG-07 · F5–F6 · Ca ngày").
  await expect(subtitle(page)).toHaveText(cabinHeaderTitle(shift, 'Lái RTG'))
  const h1 = await box(page.getByRole('heading', { level: 1 }))
  const sub = await box(subtitle(page))
  expect(sub.y, 'dòng phụ dưới h1').toBeGreaterThanOrEqual(h1.y + h1.height)
  expect(sub.y - (h1.y + h1.height), 'dòng phụ sát h1').toBeLessThanOrEqual(12)
  await expect(page.locator('[data-slot=freshness]')).toBeVisible()

  // Khung `page`: nội dung tối đa 1240px (cộng lề 24px mỗi bên).
  const main = await box(page.getByRole('main'))
  expect(main.width, 'khung page').toBeLessThanOrEqual(1240 + 48 + 0.5)

  // Hai cột: thẻ bên trái (khoảng 2/3), "Tiếp theo" bên phải, cùng mép trên.
  const cardBox = await box(card(page))
  const side = await box(sideColumn(page))
  await expect(sideColumn(page).locator('[data-slot=order-next]')).toBeVisible()
  await expect(previews(page)).toHaveCount(3)
  expect(side.x, 'cột phải').toBeGreaterThanOrEqual(cardBox.x + cardBox.width)
  expect(Math.abs(side.y - cardBox.y), 'cùng mép trên').toBeLessThanOrEqual(1)
  expect(cardBox.width / (cardBox.width + side.width), 'cột trái ~2/3').toBeGreaterThan(0.6)
  expect(cardBox.width / (cardBox.width + side.width), 'cột trái ~2/3').toBeLessThan(0.72)

  // Nút trong luồng trang ngay dưới thẻ, cỡ app (44px); không có thanh đáy cố định.
  await expect(actionBar(page)).toHaveCount(0)
  await expect(actionRow(page)).toBeVisible()
  await expect(actionRow(page)).toHaveCSS('position', 'static')
  const row = await box(actionRow(page))
  expect(row.y, 'hàng nút dưới thẻ').toBeGreaterThanOrEqual(cardBox.y + cardBox.height)
  expect(row.y - (cardBox.y + cardBox.height), 'hàng nút sát thẻ').toBeLessThanOrEqual(24)
  expect(row.x + row.width, 'hàng nút ở cột trái').toBeLessThanOrEqual(cardBox.x + cardBox.width + 0.5)
  await expect(primary(page)).toHaveText(cab.action.start)
  await expect(primary(page)).toHaveAttribute('data-size', 'default')
  expect(Math.abs((await box(primary(page))).height - 44), '"Bắt đầu" cỡ app').toBeLessThanOrEqual(0.5)
  await expect(reportButton(page)).toHaveText(cab.incident.report)
  await expect(reportButton(page)).toHaveAttribute('data-variant', 'exception')
  await expect(reportButton(page)).toHaveAttribute('data-size', 'default')
  expect(Math.abs((await box(reportButton(page))).height - 44), '"Báo sự cố" cỡ app').toBeLessThanOrEqual(0.5)
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0)

  // Bấm "Bắt đầu": gửi một lần (Idempotency-Key), nút thành "Hoàn thành", câu đọc như ở điện thoại.
  await primary(page).click()
  await expect(primary(page)).toHaveText(cab.action.complete)
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.started, { code: 'L-0931' }))
  expect(mock.calls.map((call) => [call.kind, call.id])).toEqual([['start', 931]])
  expect(mock.calls[0].key).toMatch(UUID)
  await context.close()
})

test('máy tính: bước "Báo sự cố" mở ngay dưới thẻ ở cột trái, hàng nút "Gửi báo sự cố" (aria-disabled kèm lý do) + "Hủy" ngay dưới; đổi cỡ 1440 → 390 → 1440 giữ bước hai, lựa chọn, ghi chú đang gõ và focus', async ({
  browser,
}) => {
  const current = orderJson(931)
  const { context, page, mock } = await openCabin(browser, ordersJson(current, [orderJson(932)]), DESKTOP)
  await reportButton(page).click()
  await expect(incidentStep(page)).toBeVisible()
  await expect(kindRadio(page, 'SLOT_TAKEN')).toBeFocused()
  // Cột trái: thẻ, bước hai, rồi hàng nút; "Bắt đầu" không hiện.
  const cardBox = await box(card(page))
  const step = await box(incidentStep(page))
  const side = await box(sideColumn(page))
  expect(step.y).toBeGreaterThanOrEqual(cardBox.y + cardBox.height)
  expect(step.x + step.width, 'bước hai ở cột trái').toBeLessThanOrEqual(side.x)
  const row = await box(actionRow(page))
  expect(row.y).toBeGreaterThanOrEqual(step.y + step.height)
  expect(row.y - (step.y + step.height), 'hàng nút sát bước hai').toBeLessThanOrEqual(24)
  await expect(primary(page)).toHaveCount(0)
  await expect(incidentSubmit(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(incidentBlocked(page)).toHaveText(cab.incident.needKind)
  await expect(incidentSubmit(page)).toHaveAccessibleDescription(cab.incident.needKind)
  await expect(incidentCancel(page)).toHaveAttribute('data-variant', 'exception')
  expect(Math.abs((await box(incidentSubmit(page))).height - 44), '"Gửi báo sự cố" cỡ app').toBeLessThanOrEqual(0.5)

  const note = 'Container lạ ở ô đích, chưa có trên lệnh'
  await kindRadio(page, 'WRONG_POSITION').check()
  await noteInput(page).fill(note)
  await expect(noteInput(page)).toBeFocused()

  // Thu xuống điện thoại: header hiện trường, thanh đáy; bước hai, lựa chọn, ghi chú và focus còn nguyên.
  await page.setViewportSize(PHONE)
  await expect(settingsButton(page)).toBeVisible()
  await expect(mainNav(page)).toHaveCount(0)
  await expect(subtitle(page)).toHaveCount(0)
  await expect(actionBar(page)).toBeVisible()
  await expect(actionRow(page)).toHaveCount(0)
  await expect(incidentStep(page)).toBeVisible()
  await expect(kindRadio(page, 'WRONG_POSITION')).toBeChecked()
  await expect(noteInput(page)).toHaveValue(note)
  await expect(noteInput(page)).toBeFocused()
  await expect(incidentSubmit(page)).toHaveAttribute('data-size', 'field-primary')
  await expect(incidentCancel(page)).toHaveAttribute('data-size', 'field')

  // Mở rộng lại: top bar, hàng nút trong trang; vẫn còn nguyên.
  await page.setViewportSize(DESKTOP)
  await expect(mainNav(page)).toBeVisible()
  await expect(actionRow(page)).toBeVisible()
  await expect(actionBar(page)).toHaveCount(0)
  await expect(kindRadio(page, 'WRONG_POSITION')).toBeChecked()
  await expect(noteInput(page)).toHaveValue(note)
  await expect(noteInput(page)).toBeFocused()

  // "Hủy" đóng bước hai, focus về "Báo sự cố" như ở điện thoại.
  await incidentCancel(page).click()
  await expect(incidentStep(page)).toHaveCount(0)
  await expect(reportButton(page)).toBeFocused()
  await expect(primary(page)).toHaveText(cab.action.start)
  expect(mock.calls).toEqual([])
  await context.close()
})

test('máy tính: chạm thẻ giữ danh sách (lệnh mới chờ tới 1 giây sau khi thả tay); dải "Lệnh mới" nằm ở cột phải, trên "Tiếp theo"', async ({
  browser,
}) => {
  const current = orderJson(1200, 'IN_PROGRESS', { started_by_me: true })
  const { context, page, mock } = await openLive(browser, ordersJson(current, [orderJson(1210)]), { viewport: DESKTOP })
  await expect(previews(page)).toHaveCount(1)
  await pauseClock(page)

  // Chạm vào thẻ (vùng lệnh là `display: contents` ở máy tính: sự kiện vẫn nổi lên vùng).
  await pressOn(page, card(page))
  await nextPoll(page, mock, ordersJson(current, [orderJson(1215), orderJson(1210)]))
  await page.waitForTimeout(200)
  expect(await previewIds(page), 'đang chạm: danh sách giữ nguyên').toEqual(['1210'])
  await expect(liveBanner(page)).toHaveCount(0)
  await page.mouse.up()
  await page.clock.runFor(HOLD_RELEASE_MS - 100)
  await page.waitForTimeout(200)
  expect(await previewIds(page), 'chưa tới 1 giây').toEqual(['1210'])
  await page.clock.runFor(150)
  await expect(liveBanner(page)).toHaveText(fill(cab.live.one, { code: 'L-1215', position: cab.live.position.next }))
  expect(await previewIds(page)).toEqual(['1215', '1210'])
  await expect(sideColumn(page).locator('[data-slot=banner][data-live=new-orders]')).toBeVisible()
  const banner = await box(liveBanner(page))
  const nextBox = await box(page.locator('[data-slot=order-next]'))
  expect(banner.y + banner.height, 'dải trên "Tiếp theo"').toBeLessThanOrEqual(nextBox.y)
  await context.close()
})

test('máy tính 1024 và 1280: top bar, hai cột, không cuộn ngang (kể cả khi bước hai mở và lệnh dài)', async ({ browser }) => {
  const current = orderJson(931, 'RELEASED', {
    kind: 'LOAD',
    kind_label: 'Xếp tàu',
    cut_off: new Date(Date.now() + 30 * 3_600_000).toISOString(),
    sts: 'QC17',
    target: slotJson('H12-75-6-5'),
    priority_reason: 'Xếp tàu Sông Hậu 2611W, cut-off còn 30 giờ, ưu tiên trước các lệnh dời trong cùng block.',
  })
  const next = [orderJson(932, 'SUSPENDED', { issue: 'Ô đích đã có container.' }), orderJson(933), orderJson(934)]
  const { context, page } = await openCabin(browser, ordersJson(current, next), { width: 1024, height: 768 })
  await expect(card(page)).toBeVisible()
  for (const width of [1024, 1280]) {
    await page.setViewportSize({ width, height: 800 })
    await expect(mainNav(page), `${width}px`).toBeVisible()
    await expect(sideColumn(page), `${width}px`).toBeVisible()
    expect(await horizontalOverflow(page), `${width}px`).toBeLessThanOrEqual(0)
    if (!(await incidentStep(page).isVisible())) await reportButton(page).click()
    await kindRadio(page, 'OTHER').check()
    await expect(incidentBlocked(page)).toHaveText(cab.incident.needNote)
    expect(await horizontalOverflow(page), `${width}px, bước hai mở`).toBeLessThanOrEqual(0)
    const cardBox = await box(card(page))
    const side = await box(sideColumn(page))
    expect(side.x, `${width}px: cột phải`).toBeGreaterThanOrEqual(cardBox.x + cardBox.width)
  }
  await context.close()
})

test('máy tính 1440×900, chưa gán RTG: top bar, dòng phụ "Lái RTG", câu trạng thái cỡ app (16px), không cuộn ngang', async ({
  browser,
}) => {
  const { context, page } = await openCabin(browser, ordersJson(null), DESKTOP, null)
  const state = page.locator('[data-cabin-state=unassigned]')
  await expect(state).toBeVisible()
  await expect(mainNav(page).getByRole('link')).toHaveText([common.shell.screens.cabin])
  await expect(settingsButton(page)).toHaveCount(0)
  await expect(subtitle(page)).toHaveText(cabinHeaderTitle(null, 'Lái RTG'))
  const sentence = state.getByText(cab.unassigned, { exact: true })
  await expect(sentence).toBeVisible()
  await expect(sentence).toHaveCSS('font-size', '16px')
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0)
  await context.close()
})

test('máy tính: không có lệnh kế tiếp (và không có dải "Lệnh mới") thì cột phải có tiêu đề "Tiếp theo" kèm "Chưa có lệnh kế tiếp."; điện thoại không có câu này', async ({
  browser,
}) => {
  const { context, page } = await openCabin(browser, ordersJson(orderJson(931), []), DESKTOP)
  await expect(card(page)).toBeVisible()
  const empty = sideColumn(page).locator('[data-slot=order-next-empty]')
  await expect(empty.getByRole('heading', { level: 2 })).toHaveText(cab.card.next)
  await expect(empty).toContainText(cab.card.noNext)
  await expect(page.locator('[data-slot=order-next]')).toHaveCount(0)

  await page.setViewportSize(PHONE)
  await expect(actionBar(page)).toBeVisible()
  await expect(page.locator('[data-slot=order-next-empty]')).toHaveCount(0)
  await expect(page.getByText(cab.card.noNext, { exact: true })).toHaveCount(0)
  await context.close()
})

test('máy tính: cột phải (dải "Lệnh mới" + 3 lệnh kế tiếp) cao hơn thẻ ngắn + hàng nút thì hàng nút vẫn sát dưới thẻ', async ({
  browser,
}) => {
  // Thẻ ngắn: không có dòng STS / cut-off / chip nguồn.
  const current = orderJson(1200, 'IN_PROGRESS', { started_by_me: true, target_source: null })
  const paused = { issue: 'Ô đích đã có container.' }
  const { context, page, mock } = await openLive(browser, ordersJson(current, [orderJson(1210, 'SUSPENDED', paused)]), {
    viewport: DESKTOP,
  })
  await expect(previews(page)).toHaveCount(1)
  await pauseClock(page)
  await nextPoll(
    page,
    mock,
    ordersJson(current, [
      orderJson(1215, 'SUSPENDED', paused),
      orderJson(1216, 'SUSPENDED', paused),
      orderJson(1210, 'SUSPENDED', paused),
    ]),
  )
  await expect(liveBanner(page)).toBeVisible()
  await expect(previews(page)).toHaveCount(3)
  await expect(card(page).locator('[data-slot=order-footer]')).toHaveCount(0)

  const cardBox = await box(card(page))
  const side = await box(sideColumn(page))
  const row = await box(actionRow(page))
  expect(side.height, 'cột phải cao hơn thẻ + hàng nút').toBeGreaterThan(cardBox.height + row.height)
  expect(row.y, 'hàng nút dưới thẻ').toBeGreaterThanOrEqual(cardBox.y + cardBox.height)
  expect(row.y - (cardBox.y + cardBox.height), 'hàng nút sát thẻ').toBeLessThanOrEqual(24)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Ô đích đổi (story 4.8 phần C, giả)
// ---------------------------------------------------------------------------------------

const tc = cab.targetChange
const CHANGE = { from: 'F5-31-2-3', by: 'Misu', at: '2026-12-02T08:00:00Z' }
const changeLine = (page: Page) => card(page).locator('[data-slot=order-target-change-line]')
const changedChip = (page: Page) => card(page).locator('[data-slot=order-target-changed]')
const oldTarget = (page: Page) => card(page).locator('[data-slot=order-target-old]')
const ackButton = (page: Page) => card(page).locator('[data-slot=cabin-target-ack-button]')
const ackError = (page: Page) => card(page).locator('[data-slot=cabin-target-ack-error]')
const targetBlocked = (page: Page) => page.locator('[data-slot=cabin-target-blocked]')
const assertiveRegion = (page: Page) => page.locator('[data-slot=cabin-target-changed]')
const previewChanged = (row: Locator) => row.locator('[data-slot=order-preview-changed]')

/** Lệnh L-0931 Đang làm, ô đích F6-12-3-1, `target_version` 2; `change` thì kèm lần đổi chưa xem (từ F5-31-2-3,
 *  do Misu). */
function targetOrder(change: boolean, extra: Partial<CabinOrderOut> = {}): CabinOrderOut {
  return orderJson(931, 'IN_PROGRESS', {
    started_by_me: true,
    source: slotJson('F5-30-1-1'),
    target: slotJson('F6-12-3-1'),
    target_version: 2,
    target_change: change ? CHANGE : null,
    ...extra,
  })
}

/** Phản hồi 200 của POST …/ack-target: lệnh không còn `target_change`. */
function ackJson(of: CabinOrderOut): WorkOrderOut {
  return {
    id: of.id,
    code: of.code,
    kind: of.kind,
    container: of.container,
    rtg_code: MOCK_RTG,
    status: of.status,
    target: of.target,
    target_source: of.target_source,
    version: of.version,
    target_change: null,
  }
}

/** Phần báo ô đích đổi trên thẻ không còn (DOM như lệnh không có `target_change`). */
async function expectNoChange(page: Page) {
  for (const locator of [changeLine(page), changedChip(page), oldTarget(page), ackButton(page)]) {
    await expect(locator).toHaveCount(0)
  }
  await expect(card(page).locator('[data-slot=order-target-change]')).toHaveCount(0)
}

test('ô đích đổi (poll): chip "Đã đổi", ô cũ gạch ngang, dòng "Ô đích đổi: F5-31-2-3 → F6-12-3-1 · Misu", nút "Đã xem" (≥ 48px) ngay dưới dòng đó trong thẻ; vùng assertive đọc đúng một lần, rung 200ms; "Hoàn thành" aria-disabled kèm lý do, chạm không gửi; không có vibrate thì không lỗi', async ({
  browser,
}) => {
  for (const mode of ['ok', 'missing'] as const) {
    const next = [orderJson(932)]
    const { context, page, mock, errors, vibrations } = await openLive(
      browser,
      ordersJson(targetOrder(false, { target_version: 1 }), next),
      { vibrate: mode },
    )
    await expect(card(page), mode).toHaveAttribute('data-order-id', '931')
    await expect(primary(page), mode).toHaveText(cab.action.complete)
    await expect(primary(page), mode).not.toHaveAttribute('aria-disabled')
    await expectNoChange(page)
    await expect(assertiveRegion(page), mode).toHaveAttribute('aria-live', 'assertive')
    await expect(assertiveRegion(page), mode).toHaveText('')
    await pauseClock(page)

    await nextPoll(page, mock, ordersJson(targetOrder(true), next))
    await expect(changedChip(page), mode).toHaveText(tc.chip)
    await expect(changedChip(page), mode).toHaveAttribute('data-variant', 'warning')
    await expect(oldTarget(page), mode).toHaveText(`${tc.old} F5-31-2-3`)
    await expect(oldTarget(page), mode).toHaveCSS('text-decoration-line', 'line-through')
    await expect(card(page).locator('[data-slot=order-target]'), mode).toHaveText('F6-12-3-1')
    await expect(changeLine(page), mode).toHaveText(`${tc.label} F5-31-2-3 → F6-12-3-1 · Misu`)
    await expect(ackButton(page), mode).toHaveText(tc.ack)
    await expect(ackButton(page), mode).not.toHaveAttribute('aria-disabled')
    const lineBox = await box(changeLine(page))
    const ackBox = await box(ackButton(page))
    expect(ackBox.height, 'nút "Đã xem" cỡ hiện trường').toBeGreaterThanOrEqual(48)
    expect(ackBox.y, 'nút ngay dưới dòng thay đổi').toBeGreaterThanOrEqual(lineBox.y + lineBox.height)
    const sentence = fill(tc.announce, { code: 'L-0931', from: 'F5-31-2-3', to: 'F6-12-3-1' })
    await expect(assertiveRegion(page), mode).toHaveText(sentence)
    await expect.poll(vibrations, { message: mode }).toEqual(mode === 'missing' ? [] : [200])
    // Vùng polite không đọc gì (không phải lệnh mới).
    await expect(liveRegion(page), mode).toHaveText('')

    await expect(primary(page), mode).toHaveAttribute('aria-disabled', 'true')
    await expect(targetBlocked(page), mode).toHaveText(tc.blocked)
    await expect(primary(page), mode).toHaveAccessibleDescription(tc.blocked)
    await primary(page).click({ force: true })

    // Nhịp poll sau không đổi gì: không đọc lại, không rung lại.
    await page.evaluate(`document.querySelector('[data-slot=cabin-target-changed] span').dataset.seen = '1'`)
    await nextPoll(page, mock)
    await expect(assertiveRegion(page).locator('span[data-seen]'), mode).toHaveCount(1)
    expect(await vibrations(), mode).toEqual(mode === 'missing' ? [] : [200])
    expect(mock.posts, mode).toBe(0)
    expect(errors, mode).toEqual([])
    await context.close()
  }
})

test('"Đã xem": một POST kèm Idempotency-Key và {target_version} dù chạm đúp, "Đang gửi…" aria-busy; được thì phần báo mất ngay (trước lần đọc lại), câu polite "Đã xem ô đích mới F6-12-3-1.", focus về "Hoàn thành" (khóa 1 giây: Enter lặp không hoàn thành nhầm), rồi bấm được', async ({
  browser,
}) => {
  const changed = targetOrder(true)
  const next = [orderJson(932)]
  const { context, page, mock } = await openCabin(browser, ordersJson(changed, next), PHONE, undefined, true)
  const answer = gate()
  const reread = gate()
  mock.onAck = async (route) => {
    await answer.promise
    // Lần đọc lại sau kết quả chờ tới khi test mở: thấy được màn ngay sau kết quả.
    mock.hold = reread.promise
    mock.data = ordersJson(targetOrder(false), next)
    await route.fulfill({ json: ackJson(changed) })
  }
  mock.onComplete = async (route) => {
    mock.data = ordersJson(next[0])
    await route.fulfill({ json: actionJson('DONE', changed) })
  }
  await expect(ackButton(page)).toHaveText(tc.ack)
  const before = await box(ackButton(page))
  // Giờ đứng yên: 1 giây khóa sau "Đã xem" chỉ hết khi test cho đồng hồ chạy.
  await pauseClock(page)

  await ackButton(page).click()
  await expect(ackButton(page)).toHaveText(tc.acking)
  await expect(ackButton(page)).toHaveAttribute('aria-busy', 'true')
  const during = await box(ackButton(page))
  expect([during.width, during.height]).toEqual([before.width, before.height])
  await ackButton(page).click({ force: true })
  await ackButton(page).click({ force: true })
  expect(mock.calls).toHaveLength(1)

  answer.open()
  await expectNoChange(page)
  await expect(liveRegion(page)).toHaveText(fill(tc.acked, { slot: 'F6-12-3-1' }))
  await expect(primary(page)).toBeFocused()
  await expect(targetBlocked(page)).toHaveCount(0)
  // "Hoàn thành" vừa nhận focus nhưng khóa 1 giây: Enter lặp hay chạm đúp không gửi gì.
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await page.keyboard.press('Enter')
  await page.keyboard.press('Enter')
  await primary(page).click({ force: true })
  await page.clock.runFor(COOLDOWN_MS - 100)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await page.clock.runFor(101)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  expect(mock.calls).toEqual([{ kind: 'ack', id: 931, key: expect.stringMatching(UUID), body: { target_version: 2 } }])

  // Lần đọc lại (không còn `target_change`) không làm phần báo hiện lại.
  mock.hold = null
  reread.open()
  await page.waitForTimeout(300)
  await expectNoChange(page)
  await primary(page).click()
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.done, { code: 'L-0931' }))
  expect(mock.calls[1]).toEqual({
    kind: 'complete',
    id: 931,
    key: expect.stringMatching(UUID),
    body: { target_version: 2, rtg_id: MOCK_RTG_ID },
  })
  await context.close()
})

test('đổi tiếp: ô đích lại đổi (target_version +1) khi chưa xem thì vùng assertive đọc lần nữa với ô mới, dòng giữ ô đã biết; "Đã xem" gửi target_version mới', async ({
  browser,
}) => {
  const { context, page, mock, vibrations } = await openLive(browser, ordersJson(targetOrder(true)))
  await expect(changeLine(page)).toHaveText(`${tc.label} F5-31-2-3 → F6-12-3-1 · Misu`)
  // Lần đầu: không đọc.
  await expect(assertiveRegion(page)).toHaveText('')
  await pauseClock(page)

  const moved = targetOrder(true, {
    target: slotJson('F6-40-4-1'),
    target_version: 3,
    target_change: { ...CHANGE, by: 'Mina' },
  })
  await nextPoll(page, mock, ordersJson(moved))
  await expect(assertiveRegion(page)).toHaveText(fill(tc.announce, { code: 'L-0931', from: 'F5-31-2-3', to: 'F6-40-4-1' }))
  await expect(changeLine(page)).toHaveText(`${tc.label} F5-31-2-3 → F6-40-4-1 · Mina`)
  await expect(oldTarget(page)).toHaveText(`${tc.old} F5-31-2-3`)
  await expect.poll(vibrations).toEqual([200])

  mock.onAck = async (route) => {
    mock.data = ordersJson(targetOrder(false, { target: slotJson('F6-40-4-1'), target_version: 3 }))
    await route.fulfill({ json: ackJson(moved) })
  }
  await ackButton(page).click()
  await expectNoChange(page)
  expect(mock.calls).toEqual([{ kind: 'ack', id: 931, key: expect.stringMatching(UUID), body: { target_version: 3 } }])
  await context.close()
})

test('ô vừa đổi khi xem (409 TARGET_CHANGED): câu máy chủ + "Ô đích vừa đổi, đã tải lại lệnh." trong alert của thẻ, đọc lại lệnh (ô mới, vùng assertive đọc); bấm lại gửi target_version mới, key mới', async ({
  browser,
}) => {
  const { context, page, mock } = await openCabin(browser, ordersJson(targetOrder(true)))
  const MESSAGE = 'Ô đích của lệnh vừa đổi. Xem lại lệnh rồi làm tiếp.'
  const moved = targetOrder(true, { target: slotJson('F6-40-4-1'), target_version: 3 })
  mock.onAck = async (route) => {
    mock.data = ordersJson(moved)
    mock.onAck = async (again) => {
      mock.data = ordersJson(targetOrder(false, { target: slotJson('F6-40-4-1'), target_version: 3 }))
      await again.fulfill({ json: ackJson(moved) })
    }
    await route.fulfill({ status: 409, json: errorJson('TARGET_CHANGED', MESSAGE) })
  }
  const readsBefore = mock.reads
  await ackButton(page).click()

  await expect(ackError(page)).toHaveAttribute('role', 'alert')
  await expect(ackError(page)).toHaveText(`${MESSAGE} ${cab.action.targetChanged}`)
  await expect(ackError(page).getByRole('button')).toHaveCount(0)
  await expect(changeLine(page)).toHaveText(`${tc.label} F5-31-2-3 → F6-40-4-1 · Misu`)
  await expect(assertiveRegion(page)).toHaveText(fill(tc.announce, { code: 'L-0931', from: 'F5-31-2-3', to: 'F6-40-4-1' }))
  expect(mock.reads).toBeGreaterThan(readsBefore)

  await ackButton(page).click()
  await expectNoChange(page)
  await expect(ackError(page)).toHaveCount(0)
  expect(mock.calls).toHaveLength(2)
  expect(mock.calls[1].body).toEqual({ target_version: 3 })
  expect(mock.calls[1].key).toMatch(UUID)
  expect(mock.calls[1].key).not.toBe(mock.calls[0].key)
  await context.close()
})

test('"Đã xem" bị từ chối (403): câu máy chủ trong alert của thẻ, không "Thử lại", đọc lại; lỗi mạng rồi 5xx: câu lỗi kèm "Thử lại", gửi lại cùng Idempotency-Key, cùng thân', async ({
  browser,
}) => {
  {
    const { context, page, mock } = await openCabin(browser, ordersJson(targetOrder(true)))
    const MESSAGE = 'Lệnh này không thuộc RTG của bạn trong ca hiện tại.'
    mock.onAck = (route) => route.fulfill({ status: 403, json: errorJson('PERMISSION_DENIED', MESSAGE) })
    const readsBefore = mock.reads
    await ackButton(page).click()
    await expect(ackError(page)).toHaveAttribute('role', 'alert')
    await expect(ackError(page)).toHaveText(MESSAGE)
    await expect(ackError(page).getByRole('button')).toHaveCount(0)
    await expect.poll(() => mock.reads).toBeGreaterThan(readsBefore)
    await expect(changeLine(page)).toBeVisible()
    await expect(ackButton(page)).not.toHaveAttribute('aria-disabled')
    await context.close()
  }
  {
    const { context, page, mock } = await openCabin(browser, ordersJson(targetOrder(true)))
    const plan: ('abort' | 500 | 200)[] = ['abort', 500, 200]
    mock.onAck = async (route) => {
      const step = plan.shift()
      if (step === 'abort') return route.abort('internetdisconnected')
      if (step === 500) return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
      mock.data = ordersJson(targetOrder(false))
      return route.fulfill({ json: ackJson(targetOrder(true)) })
    }
    await ackButton(page).click()
    await expect(ackError(page)).toContainText(common.errors.network)
    const retry = ackError(page).getByRole('button', { name: cab.action.retry, exact: true })
    expect((await box(retry)).height).toBeGreaterThanOrEqual(48)
    await retry.click()
    await expect(ackError(page)).toContainText(common.errors.server)
    await retry.click()
    await expectNoChange(page)
    expect(mock.calls).toHaveLength(3)
    expect(mock.calls[0].key).toMatch(UUID)
    for (const call of mock.calls) {
      expect(call.key).toBe(mock.calls[0].key)
      expect(call.body).toEqual({ target_version: 2 })
    }
    await context.close()
  }
})

test('mất kết nối: "Đã xem" aria-disabled kèm "Mất kết nối, chưa gửi được.", chạm không gửi; phần báo giữ nguyên; nút chính khóa vì mất kết nối (ưu tiên trên "chưa xem")', async ({
  browser,
}) => {
  const { context, page, mock } = await openCabin(browser, ordersJson(targetOrder(true)))
  await expect(ackButton(page)).not.toHaveAttribute('aria-disabled')
  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveText(cab.connection.lost)
  await expect(ackButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(ackButton(page)).toHaveAccessibleDescription(cab.connection.blocked)
  await expect(offlineNote(page)).toHaveText(cab.connection.blocked)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(primary(page)).toHaveAccessibleDescription(cab.connection.blocked)
  await expect(targetBlocked(page)).toHaveCount(0)
  await ackButton(page).click({ force: true })
  await ackButton(page).click({ force: true })
  await page.waitForTimeout(300)
  expect(mock.posts).toBe(0)
  expect(mock.calls).toHaveLength(0)
  await expect(changeLine(page)).toHaveText(`${tc.label} F5-31-2-3 → F6-12-3-1 · Misu`)
  await expect(ackButton(page)).toHaveText(tc.ack)
  await context.close()
})

test('lần đầu: mở R1 khi lệnh đã có target_change thì hiện phần báo nhưng vùng assertive không đọc, không rung; lệnh Đã phát hành: "Bắt đầu" không bị khóa', async ({
  browser,
}) => {
  const current = targetOrder(true, { status: 'RELEASED', status_label: 'Đã phát hành', started_by_me: false })
  const { context, page, mock, errors, vibrations } = await openLive(browser, ordersJson(current, [orderJson(932)]))
  await expect(changeLine(page)).toHaveText(`${tc.label} F5-31-2-3 → F6-12-3-1 · Misu`)
  await expect(changedChip(page)).toHaveText(tc.chip)
  await expect(ackButton(page)).toHaveText(tc.ack)
  await expect(primary(page)).toHaveText(cab.action.start)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  await expect(targetBlocked(page)).toHaveCount(0)
  await pauseClock(page)
  await nextPoll(page, mock)
  await nextPoll(page, mock)
  await expect(assertiveRegion(page)).toHaveText('')
  expect(await vibrations()).toEqual([])
  expect(errors).toEqual([])
  await context.close()
})

test('dòng xem trước: lệnh trong next có target_change thì dòng có chip nhỏ "Đã đổi", không có nút; thẻ hiện tại không có target_change thì không có phần báo', async ({
  browser,
}) => {
  const next = [orderJson(932, 'RELEASED', { target_change: CHANGE }), orderJson(933)]
  const { context, page } = await openCabin(browser, ordersJson(targetOrder(false), next))
  await expect(previews(page)).toHaveCount(2)
  await expect(previewChanged(previews(page).nth(0))).toHaveText(tc.chip)
  await expect(previewChanged(previews(page).nth(0))).toHaveAttribute('data-variant', 'warning')
  await expect(previews(page).nth(0).getByRole('button')).toHaveCount(0)
  await expect(previewChanged(previews(page).nth(1))).toHaveCount(0)
  await expectNoChange(page)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  await expect(assertiveRegion(page)).toHaveText('')
  await context.close()
})

test('máy chủ chặn (409 TARGET_NOT_ACKED khi bấm "Hoàn thành"): câu máy chủ, đọc lại lệnh (thẻ hiện "Ô đích đổi" và "Đã xem"), "Hoàn thành" aria-disabled kèm lý do; "Đã xem" được thì dòng lỗi mất', async ({
  browser,
}) => {
  const { context, page, mock } = await openCabin(browser, ordersJson(targetOrder(false)))
  const MESSAGE = 'Ô đích đã đổi. Bấm "Đã xem" trước khi hoàn thành.'
  mock.onComplete = async (route) => {
    mock.data = ordersJson(targetOrder(true))
    await route.fulfill({ status: 409, json: errorJson('TARGET_NOT_ACKED', MESSAGE) })
  }
  mock.onAck = async (route) => {
    mock.data = ordersJson(targetOrder(false))
    await route.fulfill({ json: ackJson(targetOrder(true)) })
  }
  const readsBefore = mock.reads
  await primary(page).click()
  await expect(actionError(page)).toHaveAttribute('role', 'alert')
  await expect(actionError(page)).toHaveText(MESSAGE)
  await expect(actionError(page).getByRole('button')).toHaveCount(0)
  await expect(changeLine(page)).toHaveText(`${tc.label} F5-31-2-3 → F6-12-3-1 · Misu`)
  expect(mock.reads).toBeGreaterThan(readsBefore)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(primary(page)).toHaveAccessibleDescription(tc.blocked)

  await ackButton(page).click()
  await expectNoChange(page)
  await expect(actionError(page)).toHaveCount(0)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  await context.close()
})

test('máy tính 1440×900: phần báo ô đích đổi trong thẻ ở cột trái, nút "Đã xem" cỡ app (44px, không trải hết thẻ), chip "Đã đổi" ở dòng xem trước cột phải, không cuộn ngang; "Đã xem" được thì focus về "Hoàn thành"', async ({
  browser,
}) => {
  const next = [orderJson(932, 'RELEASED', { target_change: CHANGE })]
  const { context, page, mock } = await openCabin(browser, ordersJson(targetOrder(true), next), DESKTOP)
  mock.onAck = async (route) => {
    mock.data = ordersJson(targetOrder(false), next)
    await route.fulfill({ json: ackJson(targetOrder(true)) })
  }
  await expect(mainNav(page)).toBeVisible()
  await expect(actionBar(page)).toHaveCount(0)
  await expect(changeLine(page)).toHaveText(`${tc.label} F5-31-2-3 → F6-12-3-1 · Misu`)
  await expect(changedChip(page)).toHaveText(tc.chip)
  await expect(oldTarget(page)).toHaveCSS('text-decoration-line', 'line-through')
  await expect(previewChanged(sideColumn(page).locator('[data-slot=order-preview]').nth(0))).toHaveText(tc.chip)
  const cardBox = await box(card(page))
  const ackBox = await box(ackButton(page))
  expect(Math.abs(ackBox.height - 44), 'nút cỡ app').toBeLessThanOrEqual(0.5)
  expect(ackBox.width, 'nút không trải hết thẻ').toBeLessThan(cardBox.width / 2)
  expect(ackBox.y + ackBox.height, 'nút trong thẻ').toBeLessThanOrEqual(cardBox.y + cardBox.height)
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(primary(page)).toHaveAccessibleDescription(tc.blocked)

  await ackButton(page).click()
  await expectNoChange(page)
  await expect(primary(page)).toBeFocused()
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  await expect(liveRegion(page)).toHaveText(fill(tc.acked, { slot: 'F6-12-3-1' }))
  expect(mock.calls).toEqual([{ kind: 'ack', id: 931, key: expect.stringMatching(UUID), body: { target_version: 2 } }])
  await context.close()
})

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
    await expect(cell).toHaveAccessibleName(`${target.code}, Giữ chỗ, ${E2E_DISPLAY}`)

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

// ---------------------------------------------------------------------------------------
// Story 4.11 phần B: nút "Hoàn tác" (giả, không ghi CSDL)
// ---------------------------------------------------------------------------------------

/** Phản hồi 200 của POST …/undo: lệnh quay lại Đang làm. */
function undoJson(of: CabinOrderOut): { order: WorkOrderOut } {
  return {
    order: {
      id: of.id,
      code: of.code,
      kind: of.kind,
      container: of.container,
      rtg_code: MOCK_RTG,
      status: 'IN_PROGRESS',
      target: of.target,
      target_source: of.target_source,
      version: of.version + 2,
      target_change: null,
    },
  }
}

/** Mở cabin với lệnh Đang làm L-0931 (và lệnh kế `next`), đồng hồ giả dừng; bấm "Hoàn thành" (200 DONE). */
async function completeFirst(browser: Browser, next: CabinOrderOut[], viewport = PHONE) {
  const current = orderJson(931, 'IN_PROGRESS', { started_by_me: true })
  const opened = await openCabin(browser, ordersJson(current, next), viewport, undefined, true)
  const { page, mock } = opened
  mock.onComplete = async (route) => {
    mock.data = next.length > 0 ? ordersJson(next[0], next.slice(1)) : ordersJson(null)
    await route.fulfill({ json: actionJson('DONE', current) })
  }
  await expect(primary(page)).toHaveText(cab.action.complete)
  await pauseClock(page)
  const before = await box(primary(page))
  await primary(page).click()
  await expect(liveRegion(page)).toHaveText(fill(cab.announce.done, { code: 'L-0931' }))
  return { ...opened, current, before }
}

test('hiện nút: sau "Hoàn thành" (200 DONE) nút "Hoàn tác" ở đúng chỗ nút chính, cùng kích thước, phụ đề "Hoàn tác Hoàn thành lệnh L-0931", khóa 1 giây đầu; 5 giây thì mất, "Bắt đầu" lệnh kế quay lại và khóa 1 giây', async ({
  browser,
}) => {
  const { context, page, mock, before } = await completeFirst(browser, [orderJson(932), orderJson(933)])
  await expect(card(page)).toHaveAttribute('data-order-id', '932')
  await expect(undoButton(page)).toHaveText(cab.undo.action)
  await expect(primary(page)).toHaveCount(0)
  await expect(undoHint(page)).toHaveText(fill(cab.undo.hint, { code: 'L-0931' }))
  await expect(undoButton(page)).toHaveAccessibleDescription(fill(cab.undo.hint, { code: 'L-0931' }))
  // Cùng chỗ, cùng kích thước nút chính (thanh đáy).
  await expect(actionBar(page).locator('[data-slot=cabin-undo]')).toHaveCount(1)
  const shown = await box(undoButton(page))
  expect([shown.width, shown.height]).toEqual([before.width, before.height])
  // 1 giây đầu: chạm đúp "Hoàn thành" không hoàn tác nhầm.
  await expect(undoButton(page)).toHaveAttribute('aria-disabled', 'true')
  await undoButton(page).click({ force: true })
  await page.clock.runFor(COOLDOWN_MS)
  await expect(undoButton(page)).not.toHaveAttribute('aria-disabled')

  // Hết 5 giây (tính từ lúc nhận response): nút mất, "Bắt đầu" lệnh kế quay lại, khóa 1 giây.
  await page.clock.runFor(UNDO_SECONDS * 1_000 - COOLDOWN_MS - 100)
  await expect(undoButton(page)).toBeVisible()
  await page.clock.runFor(200)
  await expect(undoButton(page)).toHaveCount(0)
  await expect(undoHint(page)).toHaveCount(0)
  await expect(primary(page)).toHaveText(cab.action.start)
  await expect(primary(page)).toHaveAttribute('aria-disabled', 'true')
  await page.clock.runFor(COOLDOWN_MS)
  await expect(primary(page)).not.toHaveAttribute('aria-disabled')
  expect(mock.calls.map((call) => call.kind)).toEqual(['complete'])
  await context.close()
})

test('hết lệnh: sau "Hoàn thành" không còn lệnh thì khối "chưa có lệnh" và nút "Hoàn tác" vẫn hiện tới hết hạn', async ({
  browser,
}) => {
  const { context, page } = await completeFirst(browser, [])
  await expect(page.locator('[data-slot=cabin-state][data-cabin-state=idle]')).toHaveText(fill(cab.idle, { rtg: MOCK_RTG }))
  await expect(card(page)).toHaveCount(0)
  await expect(undoButton(page)).toHaveText(cab.undo.action)
  await expect(undoHint(page)).toHaveText(fill(cab.undo.hint, { code: 'L-0931' }))
  expect((await box(undoButton(page))).height).toBeGreaterThanOrEqual(56)
  await page.clock.runFor(UNDO_SECONDS * 1_000 + 100)
  await expect(undoButton(page)).toHaveCount(0)
  await expect(actionBar(page)).toHaveCount(0)
  await expect(page.locator('[data-slot=cabin-state][data-cabin-state=idle]')).toBeVisible()
  await context.close()
})

test('hoàn tác đạt (200): "Đang hoàn tác…" aria-busy, chạm lần hai không gửi; một POST kèm Idempotency-Key; câu "Đã hoàn tác lệnh L-0931. Lệnh quay lại Đang làm."; lệnh quay lại thẻ hiện tại, Đang làm, nút "Hoàn thành"', async ({
  browser,
}) => {
  const next = [orderJson(932)]
  const { context, page, mock, current } = await completeFirst(browser, next)
  const answer = gate()
  mock.onUndo = async (route) => {
    await answer.promise
    mock.data = ordersJson(current, next)
    await route.fulfill({ json: undoJson(current) })
  }
  await page.clock.runFor(COOLDOWN_MS)
  const before = await box(undoButton(page))
  await undoButton(page).click()
  await expect(undoButton(page)).toHaveText(cab.undo.undoing)
  await expect(undoButton(page)).toHaveAttribute('aria-busy', 'true')
  const during = await box(undoButton(page))
  expect([during.width, during.height]).toEqual([before.width, before.height])
  await undoButton(page).click({ force: true })
  // Đang gửi thì nút giữ cả khi quá hạn.
  await page.clock.runFor(UNDO_SECONDS * 1_000)
  await expect(undoButton(page)).toHaveText(cab.undo.undoing)
  expect(mock.calls.filter((call) => call.kind === 'undo')).toHaveLength(1)

  answer.open()
  await expect(liveRegion(page)).toHaveText(fill(cab.undo.done, { code: 'L-0931' }))
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  await expect(statusChip(page)).toHaveText(STATUS_LABELS.IN_PROGRESS)
  await expect(undoButton(page)).toHaveCount(0)
  await expect(primary(page)).toHaveText(cab.action.complete)
  await expect(liveBanner(page)).toHaveCount(0)
  await expect(undoError(page)).toHaveCount(0)
  expect(mock.calls[1]).toEqual({ kind: 'undo', id: 931, key: expect.stringMatching(UUID), body: null })
  await context.close()
})

test('bị từ chối (409 UNDO_NOT_ALLOWED): dải lý do (role alert) với câu máy chủ, nút "Hoàn tác" mất, lệnh không quay lại; dải còn sau lần poll kế, mất khi Lái RTG bấm thao tác khác ("Báo sự cố")', async ({
  browser,
}) => {
  const MESSAGE = 'Đã có thay đổi ở chồng đích sau khi hoàn thành, không hoàn tác được.'
  const { context, page, mock } = await completeFirst(browser, [orderJson(932)])
  mock.onUndo = (route) => route.fulfill({ status: 409, json: errorJson('UNDO_NOT_ALLOWED', MESSAGE) })
  await page.clock.runFor(COOLDOWN_MS)
  await undoButton(page).click()

  await expect(undoError(page)).toHaveAttribute('role', 'alert')
  await expect(undoError(page)).toContainText(fill(cab.undo.failed, { code: 'L-0931' }))
  await expect(undoError(page)).toContainText(MESSAGE)
  await expect(undoError(page).getByRole('button', { name: cab.action.retry, exact: true })).toHaveCount(0)
  await expect(undoButton(page)).toHaveCount(0)
  await expect(primary(page)).toHaveText(cab.action.start)
  await expect(card(page)).toHaveAttribute('data-order-id', '932')

  // Lần poll kế (lệnh DONE đã rời danh sách): dải vẫn còn, lệnh không quay lại.
  await page.clock.runFor(3_001)
  await page.clock.runFor(3_001)
  await expect(undoError(page)).toContainText(MESSAGE)
  await expect(card(page)).toHaveAttribute('data-order-id', '932')
  // Thao tác khác (hết 1 giây khóa sau khi nút "Hoàn tác" nhường chỗ): dải mất.
  const report = page.locator('[data-slot=cabin-report]')
  await expect(report).not.toHaveAttribute('aria-disabled')
  await report.click()
  await expect(undoError(page)).toHaveCount(0)
  expect(mock.calls.filter((call) => call.kind === 'undo')).toHaveLength(1)
  await context.close()
})

test('bị từ chối (409) rồi bấm "Đóng": dải mất; trong lúc nút "Hoàn tác" còn hiện, "Báo sự cố" của lệnh kế aria-disabled', async ({
  browser,
}) => {
  const { context, page, mock } = await completeFirst(browser, [orderJson(932)])
  const report = page.locator('[data-slot=cabin-report]')
  // Lời mời còn: bước hai "Báo sự cố" không mở được.
  await page.clock.runFor(COOLDOWN_MS)
  await expect(undoButton(page)).toBeVisible()
  await expect(report).toHaveAttribute('aria-disabled', 'true')
  await report.click({ force: true })
  await expect(page.locator('[data-slot=cabin-incident]')).toHaveCount(0)
  mock.onUndo = (route) => route.fulfill({ status: 409, json: errorJson('UNDO_NOT_ALLOWED', 'Đã quá thời gian hoàn tác.') })
  await undoButton(page).click()
  await expect(undoError(page)).toContainText('Đã quá thời gian hoàn tác.')
  await undoError(page).getByRole('button', { name: cab.undo.dismiss, exact: true }).click()
  await expect(undoError(page)).toHaveCount(0)
  await context.close()
})

test('lỗi mạng: dải lỗi kèm "Thử lại"; "Thử lại" gửi lại cùng Idempotency-Key, được thì dải mất và lệnh quay lại', async ({
  browser,
}) => {
  const next = [orderJson(932)]
  const { context, page, mock, current } = await completeFirst(browser, next)
  mock.onUndo = async (route) => {
    mock.onUndo = async (again) => {
      mock.data = ordersJson(current, next)
      await again.fulfill({ json: undoJson(current) })
    }
    await route.fulfill({ status: 503, json: { detail: 'Service Unavailable' } })
  }
  await page.clock.runFor(COOLDOWN_MS)
  await undoButton(page).click()
  await expect(undoError(page)).toContainText(common.errors.server)
  await expect(undoButton(page)).toHaveText(cab.undo.action)
  await undoError(page).getByRole('button', { name: cab.action.retry, exact: true }).click()
  await expect(liveRegion(page)).toHaveText(fill(cab.undo.done, { code: 'L-0931' }))
  await expect(undoError(page)).toHaveCount(0)
  await expect(card(page)).toHaveAttribute('data-order-id', '931')
  const undos = mock.calls.filter((call) => call.kind === 'undo')
  expect(undos).toHaveLength(2)
  expect(undos[1].key).toBe(undos[0].key)
  await context.close()
})

test('lỗi mạng rồi bấm chính nút "Hoàn tác": gửi lại cùng Idempotency-Key (không phải yêu cầu mới)', async ({
  browser,
}) => {
  const next = [orderJson(932)]
  const { context, page, mock, current } = await completeFirst(browser, next)
  mock.onUndo = async (route) => {
    mock.onUndo = async (again) => {
      mock.data = ordersJson(current, next)
      await again.fulfill({ json: undoJson(current) })
    }
    await route.abort('failed')
  }
  await page.clock.runFor(COOLDOWN_MS)
  await undoButton(page).click()
  await expect(undoError(page)).toContainText(common.errors.network)
  await expect(undoButton(page)).toHaveText(cab.undo.action)
  await undoButton(page).click()
  await expect(liveRegion(page)).toHaveText(fill(cab.undo.done, { code: 'L-0931' }))
  await expect(undoError(page)).toHaveCount(0)
  const undos = mock.calls.filter((call) => call.kind === 'undo')
  expect(undos).toHaveLength(2)
  expect(undos[1].key).toMatch(UUID)
  expect(undos[1].key).toBe(undos[0].key)
  await context.close()
})

test('mất kết nối: nút "Hoàn tác" aria-disabled kèm dòng "Mất kết nối, chưa gửi được.", chạm không gửi', async ({
  browser,
}) => {
  const { context, page, mock } = await completeFirst(browser, [orderJson(932)])
  await page.clock.runFor(COOLDOWN_MS)
  const posts = mock.posts
  await setOffline(context, mock, true)
  await expect(connectionBanner(page)).toHaveAttribute('data-connection', 'lost')
  await expect(undoButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(offlineNote(page)).toHaveText(cab.connection.blocked)
  await expect(undoButton(page)).toHaveAccessibleDescription(
    `${fill(cab.undo.hint, { code: 'L-0931' })} ${cab.connection.blocked}`,
  )
  await undoButton(page).click({ force: true })
  await page.waitForTimeout(300)
  expect(mock.posts).toBe(posts)
  expect(mock.calls.filter((call) => call.kind === 'undo')).toHaveLength(0)
  await context.close()
})

for (const frame of FRAMES) {
  test(`khung ${frame.name}: nút "Hoàn tác" không tràn, cùng kích thước nút chính, không cuộn ngang`, async ({ browser }) => {
    const { context, page, before } = await completeFirst(browser, [orderJson(932), orderJson(933)], frame.viewport)
    await expect(undoButton(page)).toBeVisible()
    await undoButton(page).scrollIntoViewIfNeeded()
    await expect(undoButton(page)).toBeInViewport()
    const shown = await box(undoButton(page))
    expect([shown.width, shown.height], frame.name).toEqual([before.width, before.height])
    expect(shown.height).toBeGreaterThanOrEqual(56)
    const hint = await box(undoHint(page))
    expect(hint.x + hint.width, 'phụ đề không tràn').toBeLessThanOrEqual(frame.viewport.width + 0.5)
    expect(await horizontalOverflow(page), frame.name).toBeLessThanOrEqual(0)
    await context.close()
  })
}
