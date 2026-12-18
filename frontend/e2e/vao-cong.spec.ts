import { randomInt, randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import {
  expect,
  test,
  type Browser,
  type BrowserContext,
  type FileChooser,
  type Locator,
  type Page,
  type Request,
  type Route,
} from '@playwright/test'

import type { GateInStatusOut, GatePhotoOut, GatePlateCheckIn, GatePlateCheckOut, LaneAttemptOut, TruckVisitOut } from '../src/client/types.gen.ts'
import { containerCheckDigit } from '../src/lib/container-number.ts'
import { selectGateLane } from './gate-lane.ts'
import { fillReason, reasonChoice } from './reason.ts'
import { loginPath } from './login-path.ts'
import { TRUCK_PLATE, truckPhoto } from './truck-photo.ts'

// I/O Matrix story 5.4 phần B: G2 · Vào cổng (/vao-cong) và G3 (trạng thái cuối của cùng route) của GATE
// trên điện thoại ở làn IN. Cùng file: các test của bước Ảnh còn nợ từ story 5.3 phần B (thành phần
// PhotoStep giờ đã gắn vào bước 3 của G2).
//
// - Luồng thật (test đầu): `e2e-khach-hang` đăng ký hạ hàng xuất (EXPORT_DROP) qua API, vào chuyến đầu
//   tiên còn trước cut-off của CSDL dev, số container mã chủ `EZG` sê-ri ngẫu nhiên; `e2e-vao-thang`
//   (GATE, phiên đã chọn làn IN-1, e2e/gate-lane.ts) duyệt qua API, rồi làm 4 bước trên màn: mã lượt,
//   đối chiếu (hai chip "Khớp"), ảnh (setFiles qua hộp chọn file của nút "Chụp ảnh"), xác nhận. G3 hiện
//   trong ≤ 11 giây (NFR-11) với nguồn "Dự phòng", dải thành công nhận focus. `scripts/check.sh e2e`
//   dọn giao dịch của doanh nghiệp e2e trước và sau Playwright (reset_e2e_gate_transactions).
// - Các test còn lại dùng API giả bằng page.route cho lượt `LX-990001` (tra lượt, danh sách/tải/xóa ảnh,
//   file ảnh, xác nhận, trạng thái); GET /api/me và /api/meta thật (meta có thể bị sửa một trường).
// - Camera: Chromium headless không có camera; `getUserMedia` được thay bằng bản giả (mở được, hoặc bị
//   từ chối) trước khi trang chạy.
// - AI đọc biển số: luồng thật tải ảnh đầu xe vẽ sẵn (truck-photo.ts) và chờ "khớp"; API giả mặc định trả khớp,
//   các test "biển số: …" trả không thấy, biển khác, không chạy được, và 409 lúc xác nhận.
//
// Story 5.5 phần B (cuối file, API giả): dải tra lượt theo bảng "Lỗi ở làn cổng" (chưa duyệt, bị từ
// chối, đã gate-in kèm "Xem lượt", đã gate-out), lệch hồ sơ ở bước Đối chiếu (chip, "Cho xe chờ", "Gỡ cảnh
// báo" gửi `seal_override_reason`), "Xe đang chờ" (Mở lượt, Bỏ khỏi danh sách). `mockGate` giả luôn danh
// sách "Xe đang chờ" (mặc định rỗng), "Cho xe chờ" và "Bỏ khỏi danh sách".
//
// Story 5.7 phần B (cuối file, API giả): lượt lấy hàng đi tới bước Xác nhận chỉ với biển số, tài xế, ảnh
// (body không có số container, seal) → G3 lấy hàng ("Lấy hàng tại" block–bay, dòng lệnh lấy ra, không chip
// nguồn); `stage HELD` → dải "Bị giữ", không hỏi lặp, "Cho xe chờ" về tra mã, "Mở container" mở G5; dòng
// `RESOLVED` của "Xe đang chờ" hiện "Đã gate-in", không có nút bỏ.
//
// Các test chạy nối tiếp; mỗi vai trò đăng nhập một lần (`sessionOf`). Chữ giao diện đọc từ file dịch.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { screens: LabelMap; fieldMenu: { nav: string; open: string } }
  gateLane: { change: string }
  reasonField: { missing: string; presets: Record<string, string[]> }
  audit: { truckVisitStatuses: LabelMap }
  gatePhotos: {
    capture: string
    captureMore: string
    retake: string
    listLabel: string
    fromLibrary: string
    tooLarge: string
    retry: string
    plate: LabelMap
    camera: { library: string; unavailable: string }
    file: { choose: string; chooseMore: string; replace: string }
  }
  gateIn: {
    stepsLabel: string
    steps: LabelMap & { position: string }
    code: { label: string; submit: string; notFound: string }
    lookup: LabelMap & { actions: LabelMap }
    visitSummary: LabelMap
    mismatch: LabelMap
    waitingList: LabelMap
    attemptKinds: LabelMap
    waiting: { confirming: string; fallback: string }
    wrongLane: string
    check: { continue: string; match: string }
    photos: { continue: string }
    confirm: { submit: string; retry: string; networkError: string; noSlot: string; photoCount: string; sealOverride: string }
    result: {
      title: string
      blockBay: string
      blockBayLabel: string
      rtg: string
      next: string
      source: LabelMap
      fallbackUsed: string
      pickupBlockBayLabel: string
      pickupRtg: string
      pickupNoRtg: string
    }
    held: { title: string; wait: string; openContainer: string; blocked: string }
    undo: Record<'action' | 'undoing' | 'hint' | 'offline' | 'done' | 'failed' | 'retry' | 'retrying' | 'dismiss', string>
  }
}
const gi = common.gateIn
const photosText = common.gatePhotos
const screens = common.shell.screens

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const PHONE = { width: 390, height: 844 }
const DESKTOP = { width: 1440, height: 900 }
const FIELD_SIZES = [{ width: 320, height: 640 }, { width: 360, height: 800 }, PHONE, { width: 844, height: 390 }]
const HOUR = 3_600_000
/** Ngưỡng xấu nhất từ lúc bấm "Xác nhận gate-in" tới G3 (NFR-11). */
const G3_WITHIN_MS = 11_000

/** Ảnh PNG 1×1 hợp lệ (máy chủ nhận JPEG, PNG, WEBP). */
const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
)
const photoFile = (name = 'anh.png') => ({ name, mimeType: 'image/png', buffer: PNG })

type RoleKey = 'CUSTOMER' | 'GATE' | 'DISPATCHER_ADMIN'
const SESSIONS: Record<RoleKey, { username: string; home: string; viewport: { width: number; height: number } }> = {
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich', viewport: DESKTOP },
  // GATE đăng nhập ở điện thoại vào trang chọn làn trước (story 5.1 phần B); sessionOf chọn làn IN-1 qua
  // API nên phiên đã lưu vào thẳng G2.
  GATE: { username: 'e2e-vao-thang', home: '/chon-lan', viewport: PHONE },
  // Chỉ để tạo chuyến e2e khi CSDL dev không còn chuyến trước cut-off.
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai', viewport: DESKTOP },
}

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Phiên, API thật
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: SESSIONS[role].viewport })
  const page = await context.newPage()
  await page.goto(loginPath(role))
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(SESSIONS[role].username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
  if (role === 'GATE') await selectGateLane(context)
  const state = (await context.storageState()).cookies
  cookies.set(role, state)
  await context.close()
  return state
}

/** `computer`: trình duyệt máy tính, ô chọn file không có `capture`. */
type CameraMode = 'available' | 'denied' | 'computer'

/** `getUserMedia` giả: mở được (luồng không có track) hoặc bị từ chối. Chuỗi: tsconfig.node của e2e
 *  không có kiểu DOM. */
function cameraScript(mode: CameraMode): string {
  const body =
    mode === 'available'
      ? 'return { getTracks: function () { return [] } }'
      : "throw new DOMException('Permission denied', 'NotAllowedError')"
  // `capture`: Chromium máy tính không có, điện thoại có.
  if (mode === 'computer') return ''
  return `HTMLInputElement.prototype.capture ??= ''
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: { getUserMedia: async function () { ${body} } },
  })`
}

async function openAs(browser: Browser, role: RoleKey, options: { viewport?: { width: number; height: number }; camera?: CameraMode } = {}) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({
    viewport: options.viewport ?? SESSIONS[role].viewport,
    storageState: { cookies: saved, origins: [] },
  })
  await context.addInitScript(cameraScript(options.camera ?? 'available'))
  return { context, page: await context.newPage() }
}

async function writeHeaders(context: BrowserContext): Promise<Record<string, string>> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  return { 'X-CSRFToken': token!, 'Idempotency-Key': randomUUID() }
}

/** Ngày hôm nay theo giờ Việt Nam (máy chủ cùng máy với Playwright). */
function vietnamToday(): string {
  return new Date(Date.now() + 7 * HOUR).toISOString().slice(0, 10)
}

/** Số container hợp lệ mã chủ EZG, sê-ri ngẫu nhiên (lệnh dọn e2e xóa theo doanh nghiệp e2e). */
function randomEzgNumber(): string {
  const prefix = `EZGU${String(randomInt(0, 1_000_000)).padStart(6, '0')}`
  return `${prefix}${containerCheckDigit(prefix)}`
}

interface CreatedTransaction {
  id: number
  status: string
  truck_visit_code: string | null
  container_number: string
  seal_no: string | null
}

/** Lịch tàu seed đã cũ (không còn chuyến trước cut-off): Điều độ e2e thêm một chuyến "E2E …" cut-off sau 2
 *  ngày (lệnh reset_e2e_vessel_visits xóa sau khi chạy). */
async function createOpenVisit(browser: Browser): Promise<{ id: number }> {
  const admin = await openAs(browser, 'DISPATCHER_ADMIN')
  const cutoff = Date.now() + 2 * 24 * HOUR
  const iso = (time: number) => new Date(time).toISOString()
  const response = await admin.context.request.post('/api/vessel-visits', {
    headers: await writeHeaders(admin.context),
    data: {
      vessel_name: `E2E VAO CONG ${randomInt(1000, 10_000)}`,
      voyage_no: '245N',
      line: 'MSC',
      berth: 1,
      eta: iso(cutoff - HOUR),
      etb: iso(cutoff + 2 * HOUR),
      etd: iso(cutoff + 20 * HOUR),
      cutoff: iso(cutoff),
    },
  })
  expect(response.status(), `thêm chuyến e2e: ${await response.text()}`).toBe(200)
  const visit = (await response.json()) as { id: number }
  await admin.context.close()
  return visit
}

/** Khách hàng e2e đăng ký hạ hàng xuất vào chuyến đầu tiên còn trước cut-off; GATE e2e duyệt. Trả giao
 *  dịch đã duyệt (có mã lượt `LX-`). */
async function approvedExportDrop(browser: Browser): Promise<CreatedTransaction> {
  const customer = await openAs(browser, 'CUSTOMER')
  const visits = await customer.context.request.get('/api/vessel-visits?open=true&limit=1')
  expect(visits.status(), `GET /api/vessel-visits ${await visits.text()}`).toBe(200)
  const vessel = ((await visits.json()) as { items: { id: number }[] }).items[0] ?? (await createOpenVisit(browser))
  const number = randomEzgNumber()
  const created = await customer.context.request.post('/api/gate-transactions', {
    headers: await writeHeaders(customer.context),
    data: {
      kind: 'EXPORT_DROP',
      container_number: number,
      cargo_kind: 'GP',
      booking_no: `BKG-${number.slice(4, 10)}`,
      declaration_no: `30${String(randomInt(0, 1_000_000_000)).padStart(9, '0')}`,
      vgm_kg: 24600,
      seal_no: `VN${String(randomInt(10_000, 100_000))}`,
      vessel_visit_id: vessel.id,
      expected_date: vietnamToday(),
    },
  })
  expect(created.status(), `POST /api/gate-transactions ${await created.text()}`).toBe(200)
  const transaction = (await created.json()) as CreatedTransaction
  await customer.context.close()

  const gate = await openAs(browser, 'GATE')
  const approved = await gate.context.request.post(`/api/gate-transactions/${transaction.id}/approve`, {
    headers: await writeHeaders(gate.context),
  })
  expect(approved.status(), `POST approve ${await approved.text()}`).toBe(200)
  const result = (await approved.json()) as CreatedTransaction
  await gate.context.close()
  expect(result.truck_visit_code, 'mã lượt sau khi duyệt').toMatch(/^LX-\d+$/)
  return result
}

// ---------------------------------------------------------------------------------------
// Màn, thao tác
// ---------------------------------------------------------------------------------------

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const stepHeading = (page: Page) => page.locator('[data-slot=step-heading]')
const position = (n: number) => fill(gi.steps.position, { n, total: 4, label: gi.steps[['code', 'check', 'photos', 'confirm'][n - 1]] })
/** Tên đọc của bước đã xong trên step indicator (nút quay lại bước đó). */
const doneStep = (n: number) => `${position(n)} ${gi.steps.done}`
const codeInput = (page: Page) => page.locator('#g2-ma-luot')
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
/** Khối kết quả so biển số trên ảnh (bước Ảnh). */
const plateCheck = (page: Page) => page.locator('[data-slot=plate-check]')
const photoList = (page: Page) => page.getByRole('list', { name: photosText.listLabel })
const photoImages = (page: Page) => photoList(page).getByRole('img')
const success = (page: Page) => page.locator('[data-slot=gate-in-success]')

async function horizontalOverflow(page: Page): Promise<number> {
  // Biểu thức dạng chuỗi: tsconfig.node của e2e không có kiểu DOM.
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

/** Bước 1: gõ phần số của mã lượt (tiền tố LX- cố định) rồi Enter. */
async function lookUp(page: Page, code: string) {
  await expect(stepHeading(page)).toHaveText(position(1))
  await codeInput(page).fill(code.replace(/^LX-/, ''))
  await codeInput(page).press('Enter')
  await expect(stepHeading(page)).toHaveText(position(2))
}

/** Bước 2: nhập biển số, tài xế, số container, seal (hai ô "Tiền tố" · "Số seal" khi seal hồ sơ dạng chữ
 *  rồi số); hai chip "Khớp" rồi "Tiếp tục". */
async function check(page: Page, entry: { container: string; seal: string | null }) {
  await page.locator('#g2-bien-so').fill(TRUCK_PLATE)
  await page.locator('#g2-tai-xe').fill('Nguyễn Quang Minh')
  await page.locator('#g2-container').fill(entry.container)
  await expect(page.locator('[data-slot=match-container]')).toHaveText(gi.check.match)
  if (entry.seal) {
    const [, prefix, digits] = /^([A-Z]+)(\d+)$/.exec(entry.seal) ?? []
    await page.locator('#g2-seal').fill(prefix)
    await page.locator('#g2-seal-so').fill(digits)
    await expect(page.locator('#g2-seal-so')).toHaveAttribute('inputmode', 'numeric')
    await expect(page.locator('[data-slot=match-seal]')).toHaveText(gi.check.match)
  }
  await button(page, gi.check.continue).click()
  await expect(stepHeading(page)).toHaveText(position(3))
}

/** Bấm nút mở hộp chọn file, chọn `file` trong hộp. Trả hộp chọn (để đọc input đã mở). */
async function chooseThrough(page: Page, name: string, file = photoFile()): Promise<FileChooser> {
  const chooser = page.waitForEvent('filechooser')
  await button(page, name).click()
  const opened = await chooser
  await opened.setFiles(file)
  return opened
}

// ---------------------------------------------------------------------------------------
// API giả của lượt LX-990001
// ---------------------------------------------------------------------------------------

const MOCK_CODE = 'LX-990001'
const MOCK_CONTAINER = 'TCXU0759543'
const MOCK_SEAL = 'VN88412'

function truckVisitJson(): TruckVisitOut {
  return {
    code: MOCK_CODE,
    created_at: '2026-12-05T01:00:00Z',
    status: 'APPROVED',
    transaction: {
      id: 990401,
      code: 'GD-990401',
      kind: 'EXPORT_DROP',
      status: 'APPROVED',
      company: { id: 1, name: 'Doanh nghiệp giả lập A' },
      container_number: MOCK_CONTAINER,
      container_number_display: 'TCXU 075954 3',
      cargo_kind: 'GP',
      vessel_visit: { id: 7, label: 'CMA CGM BELLA / 0FL3RS1MA' },
      booking_no: 'BKG2611-0457',
      declaration_no: '30612345678',
      document_no: null,
      vgm_kg: 24600,
      imdg_class: null,
      set_temperature_c: null,
      seal_no: MOCK_SEAL,
      line: null,
      expected_date: '2026-12-05',
      truck_visit_code: MOCK_CODE,
      reject_reason: null,
      container_condition: { customs_status: 'CLEARED', held: false, held_reasons: [] },
      decided_at: '2026-12-05T01:00:00Z',
      decided_by: null,
      created_at: '2026-12-05T00:00:00Z',
      visit: { status: 'APPROVED', gated_in_at: null, gated_out_at: null, slot: null },
    },
    gated_in_at: null,
    lane_in: null,
    gated_out_at: null,
    lane_out: null,
    slot: null,
  } as TruckVisitOut
}

function statusJson(extra: Partial<GateInStatusOut>): GateInStatusOut {
  return {
    code: MOCK_CODE,
    kind: 'EXPORT_DROP',
    gated_in_at: null,
    lane_in: 'IN-1',
    order_code: null,
    rtg_code: null,
    slot: null,
    source: null,
    stage: 'WAITING_OPTIMIZER',
    status: 'GATE_IN_PENDING',
    ...extra,
  }
}

/** Một dòng "Xe đang chờ" (cùng dạng LaneAttemptOut). */
function attemptJson(id: number, kind: LaneAttemptOut['kind'], code = MOCK_CODE): LaneAttemptOut {
  return {
    id,
    kind,
    status: 'OPEN',
    lane: 'IN-1',
    lane_direction: 'IN',
    lane_label: 'Làn IN 1',
    created_at: '2026-12-05T03:38:00Z',
    closed_at: null,
    truck_visit_code: code,
    container_number: MOCK_CONTAINER,
    container_number_display: 'TCXU 075954 3',
    order_code: null,
  }
}

const PLACED_MIP = statusJson({
  stage: 'PLACED',
  status: 'GATED_IN',
  gated_in_at: '2026-12-05T02:00:00Z',
  order_code: 'WO-990001',
  rtg_code: 'RTG-07',
  slot: { code: 'F5-31-02-1', block_code: 'F5', bay: 31, row: 2, tier: 1 },
  source: 'MIP',
})

interface GateMock {
  photos: GatePhotoOut[]
  /** Body các lần POST so biển số, và kết quả trả về (mặc định: khớp). */
  plateChecks: GatePlateCheckIn[]
  plate: (body: GatePlateCheckIn) => GatePlateCheckOut
  nextPhotoId: number
  uploads: { source: string | null; size: number }[]
  deletes: number[]
  confirms: Request[]
  /** Số lần GET trạng thái (hỏi lặp). */
  statusGets: number
  /** Trả lời POST xác nhận (theo thứ tự lần gọi, bắt đầu từ 0). */
  onConfirm: (route: Route, call: number) => Promise<void>
  /** Trạng thái trả cho GET hỏi lặp. */
  status: () => GateInStatusOut
  /** Sửa `gate_photo_max_bytes` của GET /api/meta (null: giữ của máy chủ). */
  maxBytes: number | null
  /** Số lần GET /api/meta đã sửa và trả xong. */
  metaServed: number
  /** Danh sách "Xe đang chờ" trả cho GET …/lane-attempts/waiting. */
  waiting: LaneAttemptOut[]
  /** Các lần POST "Cho xe chờ" và cách trả lời (theo thứ tự lần gọi). */
  holds: Request[]
  onHold: (route: Route, call: number) => Promise<void>
  /** Các lần POST "Bỏ khỏi danh sách" (id lần thử) và cách trả lời. */
  dismisses: number[]
  onDismiss: (route: Route, id: number) => Promise<void>
}

/** Trường `source` của một body multipart (latin1: tên trường và giá trị là ASCII). */
function multipartSource(request: Request): string | null {
  const body = request.postDataBuffer()?.toString('latin1') ?? ''
  return /name="source"\r\n\r\n([A-Z]+)/.exec(body)?.[1] ?? null
}

async function mockGate(page: Page, init: Partial<GateMock> = {}): Promise<GateMock> {
  const mock: GateMock = {
    photos: [],
    plateChecks: [],
    plate: () => ({ status: 'MATCH', message: null }),
    nextPhotoId: 501,
    uploads: [],
    deletes: [],
    confirms: [],
    statusGets: 0,
    onConfirm: (route) => route.fulfill({ json: statusJson({}) }),
    status: () => PLACED_MIP,
    maxBytes: null,
    metaServed: 0,
    waiting: [],
    holds: [],
    onHold: (route) => route.fulfill({ json: { outcome: 'HELD_AT_LANE', kind: 'SEAL_MISMATCH', lane_attempt_id: 801, alert_id: 901 } }),
    dismisses: [],
    onDismiss: (route, id) => {
      mock.waiting = mock.waiting.filter((attempt) => attempt.id !== id)
      return route.fulfill({ json: { ...attemptJson(id, 'SEAL_MISMATCH'), status: 'DISMISSED', closed_at: new Date().toISOString() } })
    },
    ...init,
  }

  await page.route(
    (url) => url.pathname === '/api/gate/lane-attempts/waiting',
    (route) => route.fulfill({ json: { items: mock.waiting } }),
  )
  await page.route(
    (url) => /^\/api\/gate\/lane-attempts\/\d+\/dismiss$/.test(url.pathname),
    (route) => {
      const id = Number(new URL(route.request().url()).pathname.split('/')[4])
      mock.dismisses.push(id)
      return mock.onDismiss(route, id)
    },
  )
  await page.route(
    (url) => url.pathname === `/api/gate/truck-visits/${MOCK_CODE}/hold`,
    (route) => {
      mock.holds.push(route.request())
      return mock.onHold(route, mock.holds.length - 1)
    },
  )

  await page.route(
    (url) => url.pathname === '/api/meta',
    async (route) => {
      if (mock.maxBytes === null) return route.fallback()
      // Trang hủy yêu cầu giữa chừng (đổi trang, đóng context) thì bỏ qua lỗi trả lời.
      try {
        const response = await route.fetch()
        const json = (await response.json()) as Record<string, unknown>
        await route.fulfill({ response, json: { ...json, gate_photo_max_bytes: mock.maxBytes } })
        mock.metaServed += 1
      } catch {
        // Yêu cầu đã bị hủy.
      }
    },
  )
  await page.route(
    (url) => url.pathname === `/api/truck-visits/${MOCK_CODE}`,
    (route) => route.fulfill({ json: truckVisitJson() }),
  )
  await page.route(
    (url) => url.pathname === `/api/gate/truck-visits/${MOCK_CODE}/photos`,
    async (route) => {
      const request = route.request()
      if (request.method() === 'GET') return route.fulfill({ json: { items: mock.photos } })
      const source = multipartSource(request)
      const size = request.postDataBuffer()?.length ?? 0
      mock.uploads.push({ source, size })
      const photo: GatePhotoOut = {
        id: mock.nextPhotoId,
        truck_visit_code: MOCK_CODE,
        captured_at: new Date().toISOString(),
        confirmed: false,
        width: 1,
        height: 1,
        size_bytes: PNG.length,
        source: source === 'LIBRARY' ? 'LIBRARY' : 'CAMERA',
      }
      mock.nextPhotoId += 1
      mock.photos.push(photo)
      return route.fulfill({ status: 201, json: photo })
    },
  )
  await page.route(
    (url) => url.pathname === `/api/gate/truck-visits/${MOCK_CODE}/plate-check`,
    (route) => {
      const body = route.request().postDataJSON() as GatePlateCheckIn
      mock.plateChecks.push(body)
      return route.fulfill({ json: mock.plate(body) })
    },
  )
  await page.route(
    (url) => /^\/api\/gate\/photos\/\d+(\/file)?$/.test(url.pathname),
    async (route) => {
      const request = route.request()
      const url = new URL(request.url())
      const id = Number(url.pathname.split('/')[4])
      if (url.pathname.endsWith('/file')) return route.fulfill({ contentType: 'image/png', body: PNG })
      if (request.method() === 'DELETE') {
        mock.deletes.push(id)
        mock.photos = mock.photos.filter((photo) => photo.id !== id)
        return route.fulfill({ status: 204, body: '' })
      }
      return route.fallback()
    },
  )
  await page.route(
    (url) => url.pathname === `/api/gate/truck-visits/${MOCK_CODE}/gate-in`,
    async (route) => {
      const request = route.request()
      if (request.method() === 'GET') {
        mock.statusGets += 1
        return route.fulfill({ json: mock.status() })
      }
      mock.confirms.push(request)
      return mock.onConfirm(route, mock.confirms.length - 1)
    },
  )
  return mock
}

/** Mở G2 với API giả, đi tới bước Ảnh của LX-990001. */
async function openAtPhotos(browser: Browser, init: Partial<GateMock> = {}, camera: CameraMode = 'available', viewport = PHONE) {
  const opened = await openAs(browser, 'GATE', { viewport, camera })
  const mock = await mockGate(opened.page, init)
  await opened.page.goto('/vao-cong')
  await expect(heading(opened.page)).toHaveText(screens['vao-cong'])
  await lookUp(opened.page, MOCK_CODE)
  await check(opened.page, { container: MOCK_CONTAINER, seal: MOCK_SEAL })
  return { ...opened, mock }
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Luồng thật
// ---------------------------------------------------------------------------------------

test('luồng thật: hạ hàng xuất đã duyệt, GATE làn IN nhập mã, đối chiếu "Khớp", chụp ảnh, xác nhận → G3 trong ≤ 11 giây, nguồn "Dự phòng", focus ở dải', async ({
  browser,
}) => {
  test.setTimeout(90_000)
  const transaction = await approvedExportDrop(browser)
  const code = transaction.truck_visit_code!

  const { context, page } = await openAs(browser, 'GATE')
  // Làn IN: màn đầu là G2.
  await page.goto('/')
  await expect(page).toHaveURL(/\/vao-cong$/)
  await expect(heading(page)).toHaveText(screens['vao-cong'])
  await expect(page.getByRole('list', { name: gi.stepsLabel }).locator('[aria-current=step]')).toContainText(gi.steps.code)

  await lookUp(page, code)
  await expect(page.locator('[data-slot=dossier-container]')).toContainText(transaction.container_number.slice(0, 4))
  await check(page, { container: transaction.container_number, seal: transaction.seal_no })

  // AI đọc biển số trên ảnh thật: ảnh đầu xe mang đúng biển đã nhập.
  const chooser = await chooseThrough(page, photosText.capture, truckPhoto())
  expect(await chooser.element().getAttribute('capture')).toBe('environment')
  await expect(photoImages(page)).toHaveCount(1)
  await expect(plateCheck(page)).toHaveText(photosText.plate.match)
  await button(page, gi.photos.continue).click()
  await expect(stepHeading(page)).toHaveText(position(4))

  const started = Date.now()
  await button(page, gi.confirm.submit).click()
  await expect(success(page)).toBeVisible({ timeout: G3_WITHIN_MS })
  expect(Date.now() - started, 'G3 trong ≤ 11 giây').toBeLessThanOrEqual(G3_WITHIN_MS)
  await expect(success(page)).toBeFocused()
  await expect(success(page)).toContainText(fill(gi.result.title, { code }))
  await expect(page.locator('[data-slot=block-bay]')).toHaveText(/^\S+ – bay \d+$/)
  await expect(page.locator('[data-slot=source-chip]')).toHaveText(gi.result.source.FALLBACK)
  await expect(page.locator('[data-slot=fallback-used]')).toHaveText(gi.result.fallbackUsed)
  // Story 5.11 phần B: "Hoàn tác" chiếm chỗ nút chính `gate_undo_seconds` giây (đọc từ /api/meta), rồi "Lượt xe
  // tiếp theo" (khóa 1 giây).
  const meta = (await (await page.request.get('/api/meta')).json()) as { gate_undo_seconds: number }
  const undoWindowMs = meta.gate_undo_seconds * 1_000 + COOLDOWN_MS + 5_000
  await expect(button(page, gi.undo.action)).toBeVisible()
  await expect(button(page, gi.result.next)).toBeVisible({ timeout: undoWindowMs })

  // Tải lại trang: nháp đã xác nhận nên vẫn ở G3, không quay về bước giữa chừng.
  await page.reload()
  await expect(success(page)).toBeVisible()

  // "Lượt xe tiếp theo" (sau lời mời hoàn tác tính lại từ lúc G3 hiện lại): về bước 1, ô mã lượt trống và
  // nhận focus.
  await expect(button(page, gi.result.next)).toBeVisible({ timeout: undoWindowMs })
  await expect(button(page, gi.result.next)).not.toHaveAttribute('aria-disabled', 'true')
  await button(page, gi.result.next).click()
  await expect(stepHeading(page)).toHaveText(position(1))
  await expect(codeInput(page)).toHaveValue('')
  await expect(codeInput(page)).toBeFocused()
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Bước Ảnh (story 5.3 phần B còn nợ), API giả
// ---------------------------------------------------------------------------------------

test('Ảnh: chỉ ô chụp có capture="environment"; chụp gửi nguồn CAMERA; chụp lại thay đúng vị trí rồi xóa ảnh cũ; rời bước rồi quay lại vẫn còn ảnh', async ({
  browser,
}) => {
  const { context, page, mock } = await openAtPhotos(browser)
  const inputs = page.locator('[data-slot=photo-step] input[type=file]')
  await expect(inputs).toHaveCount(2)
  await expect(page.locator('[data-slot=photo-step] input[type=file][capture=environment]')).toHaveCount(1)
  await expect(page.locator('[data-slot=photo-step] input[type=file]:not([capture])')).toHaveCount(1)

  // Chưa có ảnh: "Tiếp tục" chưa mở.
  await expect(button(page, gi.photos.continue)).toHaveAttribute('aria-disabled', 'true')

  const first = await chooseThrough(page, photosText.capture)
  expect(await first.element().getAttribute('capture')).toBe('environment')
  await expect(photoImages(page)).toHaveCount(1)
  await chooseThrough(page, photosText.captureMore)
  await expect(photoImages(page)).toHaveCount(2)
  expect(mock.uploads.map((upload) => upload.source)).toEqual(['CAMERA', 'CAMERA'])

  // Chụp lại ảnh 1: ảnh mới (503) đứng vị trí 1, ảnh 2 (502) giữ chỗ, ảnh cũ (501) bị xóa.
  await chooseThrough(page, fill(photosText.retake, { n: 1 }))
  await expect(photoImages(page).first()).toHaveAttribute('src', /\/api\/gate\/photos\/503\/file$/)
  await expect(photoImages(page).nth(1)).toHaveAttribute('src', /\/api\/gate\/photos\/502\/file$/)
  await expect(photoImages(page)).toHaveCount(2)
  await expect.poll(() => mock.deletes).toEqual([501])

  // Rời bước Ảnh (về "Đối chiếu" từ step indicator) rồi quay lại: hai ảnh còn, đúng thứ tự.
  await page
    .getByRole('list', { name: gi.stepsLabel })
    .getByRole('button', { name: doneStep(2), exact: true })
    .click()
  await expect(stepHeading(page)).toHaveText(position(2))
  await button(page, gi.check.continue).click()
  await expect(stepHeading(page)).toHaveText(position(3))
  await expect(photoImages(page)).toHaveCount(2)
  await expect(photoImages(page).first()).toHaveAttribute('src', /\/api\/gate\/photos\/503\/file$/)
  await expect(photoImages(page).nth(1)).toHaveAttribute('src', /\/api\/gate\/photos\/502\/file$/)

  // Bước Xác nhận: "2 ảnh"; body gửi đúng id theo thứ tự.
  await button(page, gi.photos.continue).click()
  await expect(stepHeading(page)).toHaveText(position(4))
  await button(page, gi.confirm.submit).click()
  await expect(success(page)).toBeVisible({ timeout: G3_WITHIN_MS })
  expect(mock.confirms[0].postDataJSON()).toMatchObject({ photo_ids: [503, 502], container_number: MOCK_CONTAINER })
  await context.close()
})

test('Ảnh: camera bị từ chối thì "Chọn ảnh từ thư viện" mở ô không có capture, gửi nguồn LIBRARY, nhãn "Từ thư viện"', async ({
  browser,
}) => {
  const { context, page, mock } = await openAtPhotos(browser, {}, 'denied')
  const banner = page.locator('[data-slot=camera-banner]')
  await expect(banner).toContainText(photosText.camera.unavailable)
  await expect(button(page, photosText.capture)).toHaveCount(0)

  const chooser = page.waitForEvent('filechooser')
  await banner.getByRole('button', { name: photosText.camera.library }).click()
  const opened = await chooser
  expect(await opened.element().getAttribute('capture')).toBeNull()
  await opened.setFiles(photoFile())
  await expect(photoImages(page)).toHaveCount(1)
  expect(mock.uploads.map((upload) => upload.source)).toEqual(['LIBRARY'])
  await expect(photoList(page).getByText(photosText.fromLibrary, { exact: true })).toBeVisible()
  await context.close()
})

test('máy tính 1280×800: làm trọn 4 bước ngay trong khung top bar; ảnh chọn từ máy ghi nguồn LIBRARY, không có dải camera', async ({
  browser,
}) => {
  const { context, page, mock } = await openAtPhotos(browser, {}, 'computer', { width: 1280, height: 800 })
  await expect(page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })).toHaveCount(0)
  await expect(page.locator('[data-slot=camera-banner]')).toHaveCount(0)
  await expect(button(page, photosText.capture)).toHaveCount(0)
  const first = await chooseThrough(page, photosText.file.choose)
  expect(await first.element().getAttribute('capture')).toBeNull()
  await expect(photoImages(page)).toHaveCount(1)
  await chooseThrough(page, fill(photosText.file.replace, { n: 1 }))
  await expect(photoImages(page).first()).toHaveAttribute('src', /\/api\/gate\/photos\/502\/file$/)
  expect(mock.uploads.map((upload) => upload.source)).toEqual(['LIBRARY', 'LIBRARY'])
  await button(page, gi.photos.continue).click()
  await button(page, gi.confirm.submit).click()
  await expect(success(page)).toBeVisible({ timeout: G3_WITHIN_MS })
  await context.close()
})

test('Ảnh: file lớn hơn gate_photo_max_bytes báo lỗi ngay, không gửi', async ({ browser }) => {
  const { context, page, mock } = await openAtPhotos(browser, { maxBytes: 1_000 })
  // Trang biết giới hạn rồi mới chọn file (trước đó thì máy chủ là bên từ chối).
  await expect.poll(() => mock.metaServed).toBeGreaterThan(0)
  await chooseThrough(page, photosText.capture, { name: 'lon.jpg', mimeType: 'image/jpeg', buffer: Buffer.alloc(5_000, 1) })
  const error = page.locator('[data-slot=photo-error]')
  await expect(error).toHaveAttribute('role', 'alert')
  await expect(error).toContainText(photosText.tooLarge.split('{{')[0].trim())
  // Kiểm cỡ chạy ngay trong lúc chọn file, trước lần gửi: lỗi đã hiện thì không có request nào đã đi, kể
  // cả request đang bay (route giả ghi lại từng POST ngay khi nhận).
  expect(mock.uploads).toEqual([])
  await expect(photoList(page)).toHaveCount(0)
  await expect(button(page, gi.photos.continue)).toHaveAttribute('aria-disabled', 'true')

  // Ảnh vừa cỡ thì gửi được, lỗi biến mất.
  await chooseThrough(page, photosText.capture)
  await expect(photoImages(page)).toHaveCount(1)
  await expect(error).toHaveCount(0)
  expect(mock.uploads).toHaveLength(1)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// AI đọc biển số trên ảnh, API giả
// ---------------------------------------------------------------------------------------

const NOT_FOUND_PLATE: GatePlateCheckOut = {
  status: 'NOT_FOUND',
  message: 'Không thấy biển số xe trong ảnh. Chụp lại đầu xe, rõ biển số, hoặc chọn lý do để cho qua.',
}
const OTHER_PLATE: GatePlateCheckOut = {
  status: 'MISMATCH',
  message: 'Biển số trong ảnh là 29A-999.99, khác biển số đã nhập. Chụp lại hoặc sửa biển số, hoặc chọn lý do để cho qua.',
}
const refusedBanner = (page: Page) => page.locator('[data-slot=plate-refused]')

test('biển số: ảnh không có xe thì dải cảnh báo câu máy chủ, "Tiếp tục" chưa mở; chụp lại ra đúng biển thì "khớp" và đi tiếp', async ({
  browser,
}) => {
  const { context, page, mock } = await openAtPhotos(browser, {
    plate: ({ photo_ids }) => (photo_ids.includes(501) ? NOT_FOUND_PLATE : { status: 'MATCH', message: null }),
  })
  await expect(plateCheck(page)).toHaveCount(0)
  await chooseThrough(page, photosText.capture)
  await expect(refusedBanner(page)).toContainText(NOT_FOUND_PLATE.message!)
  const next = button(page, gi.photos.continue)
  await expect(next).toHaveAttribute('aria-disabled', 'true')
  await expect(next).toHaveAccessibleDescription(photosText.plate.blocked)

  await chooseThrough(page, fill(photosText.retake, { n: 1 }))
  await expect(plateCheck(page)).toHaveText(photosText.plate.match)
  await expect(refusedBanner(page)).toHaveCount(0)
  expect(mock.plateChecks.at(-1)).toEqual({ plate_no: '51C-123.45', photo_ids: [502] })
  await next.click()
  await button(page, gi.confirm.submit).click()
  await expect(success(page)).toBeVisible({ timeout: G3_WITHIN_MS })
  expect(mock.confirms[0].postDataJSON()).not.toHaveProperty('plate_override_reason')
  await context.close()
})

test('biển số: ảnh ra biển khác, "Vẫn cho qua" cần lý do; lý do còn sau khi tải lại, hiện ở Xác nhận và gửi kèm; đổi ảnh thì phải chọn lại', async ({
  browser,
}) => {
  const { context, page, mock } = await openAtPhotos(browser, { plate: () => OTHER_PLATE })
  const reason = common.reasonField.presets.plateOverride[0]
  await chooseThrough(page, photosText.capture)
  await expect(refusedBanner(page)).toContainText('29A-999.99')

  async function allow() {
    await refusedBanner(page).getByRole('button', { name: photosText.plate.allow, exact: true }).click()
    const form = page.getByRole('form', { name: photosText.plate.formLabel })
    await expect(reasonChoice(form)).toBeFocused()
    await expect(form.getByRole('button', { name: photosText.plate.confirm, exact: true })).toHaveAttribute('aria-disabled', 'true')
    await reasonChoice(form).selectOption({ label: reason })
    await form.getByRole('button', { name: photosText.plate.confirm, exact: true }).click()
    await expect(form).toHaveCount(0)
  }
  const allowed = page.locator('[data-slot=plate-allowed]')
  await allow()
  await expect(allowed).toContainText(fill(photosText.plate.allowed, { reason }))
  await expect(allowed).toBeFocused()

  // "Đổi lý do": mở lại danh sách với lý do đang có, chọn câu khác.
  await allowed.getByRole('button', { name: photosText.plate.changeReason, exact: true }).click()
  const again = page.getByRole('form', { name: photosText.plate.formLabel })
  await expect(reasonChoice(again)).toHaveValue(reason)
  await expect(button(page, gi.photos.continue)).toHaveAttribute('aria-disabled', 'true')
  await again.getByRole('button', { name: photosText.plate.confirm, exact: true }).click()

  await page.reload()
  await expect(stepHeading(page)).toHaveText(position(3))
  await expect(allowed).toContainText(fill(photosText.plate.allowed, { reason }))

  // Thêm một ảnh: lý do cũ không còn nói về bộ ảnh này, ô lý do đóng lại.
  await chooseThrough(page, photosText.captureMore)
  await expect(refusedBanner(page)).toBeVisible()
  await expect(allowed).toHaveCount(0)
  await expect(again).toHaveCount(0)
  await allow()

  await button(page, gi.photos.continue).click()
  await expect(page.locator('[data-slot=plate-override-line]')).toHaveText(fill(photosText.plate.allowed, { reason }))
  await button(page, gi.confirm.submit).click()
  await expect(success(page)).toBeVisible({ timeout: G3_WITHIN_MS })
  expect(mock.confirms[0].postDataJSON()).toMatchObject({ photo_ids: [501, 502], plate_override_reason: reason })
  await context.close()
})

test('biển số: bộ đọc không chạy, hoặc không hỏi được, thì báo một dòng và vẫn đi tiếp được', async ({ browser }) => {
  const { context, page } = await openAtPhotos(browser, { plate: () => ({ status: 'UNAVAILABLE', message: null }) })
  await chooseThrough(page, photosText.capture)
  await expect(plateCheck(page)).toHaveText(photosText.plate.unavailable)
  await expect(button(page, gi.photos.continue)).not.toHaveAttribute('aria-disabled')

  await page.route(
    (url) => url.pathname === `/api/gate/truck-visits/${MOCK_CODE}/plate-check`,
    (route) => route.abort('internetdisconnected'),
  )
  await chooseThrough(page, photosText.captureMore)
  await expect(plateCheck(page)).toContainText(photosText.plate.error)
  await expect(plateCheck(page).getByRole('button', { name: photosText.retry, exact: true })).toBeVisible()
  await button(page, gi.photos.continue).click()
  await expect(stepHeading(page)).toHaveText(position(4))
  await context.close()
})

test('biển số: máy chủ không trả lời thì sau khoảng 10 giây thôi chờ, đi tiếp được', async ({ browser }) => {
  const { context, page } = await openAtPhotos(browser)
  await page.route(
    (url) => url.pathname === `/api/gate/truck-visits/${MOCK_CODE}/plate-check`,
    () => undefined,
  )
  await chooseThrough(page, photosText.capture)
  await expect(plateCheck(page)).toHaveText(photosText.plate.checking)
  await expect(button(page, gi.photos.continue)).toHaveAttribute('aria-disabled', 'true')
  await expect(plateCheck(page)).toContainText(photosText.plate.error, { timeout: 15_000 })
  await expect(button(page, gi.photos.continue)).not.toHaveAttribute('aria-disabled')
  await context.close()
})

test('biển số: máy chủ từ chối lúc xác nhận (409 PLATE_NOT_VERIFIED) thì về bước Ảnh với câu của máy chủ, chụp lại thì hết báo', async ({
  browser,
}) => {
  const { context, page } = await openAtPhotos(browser, {
    // Lúc so trước bộ đọc không chạy, lúc xác nhận thì chạy lại được.
    plate: ({ photo_ids }) => ({ status: photo_ids.includes(502) ? 'MATCH' : 'UNAVAILABLE', message: null }),
    onConfirm: (route) =>
      route.fulfill({ status: 409, json: { code: 'PLATE_NOT_VERIFIED', message: NOT_FOUND_PLATE.message, fields: {} } }),
  })
  await toConfirm(page)
  await button(page, gi.confirm.submit).click()
  await expect(stepHeading(page)).toHaveText(position(3))
  await expect(refusedBanner(page)).toContainText(NOT_FOUND_PLATE.message!)
  await expect(button(page, gi.photos.continue)).toHaveAttribute('aria-disabled', 'true')
  await chooseThrough(page, fill(photosText.retake, { n: 1 }))
  await expect(plateCheck(page)).toHaveText(photosText.plate.match)
  await expect(page.getByText(NOT_FOUND_PLATE.message!)).toHaveCount(0)
  await context.close()
})

test('biển số: lý do cho qua có ghi biển số thì máy chủ không nhận (422): về bước Ảnh, lý do bị bỏ để chọn lại', async ({ browser }) => {
  const message = 'Không ghi biển số vào lý do: nhật ký không lưu biển số. Chọn lại lý do cho qua.'
  const { context, page } = await openAtPhotos(browser, {
    plate: () => OTHER_PLATE,
    onConfirm: (route) =>
      route.fulfill({ status: 422, json: { code: 'VALIDATION_ERROR', message, fields: { plate_override_reason: [message] } } }),
  })
  await chooseThrough(page, photosText.capture)
  await refusedBanner(page).getByRole('button', { name: photosText.plate.allow, exact: true }).click()
  const form = page.getByRole('form', { name: photosText.plate.formLabel })
  await fillReason(form, 'Máy đọc ra 29A-999.99')
  await form.getByRole('button', { name: photosText.plate.confirm, exact: true }).click()
  await button(page, gi.photos.continue).click()
  await button(page, gi.confirm.submit).click()
  await expect(stepHeading(page)).toHaveText(position(3))
  await expect(page.getByText(message)).toBeVisible()
  await expect(refusedBanner(page)).toBeVisible()
  await context.close()
})

test('320, 360×800, 390×844, xoay ngang: không cuộn ngang ở bước Đối chiếu, Ảnh (có ảnh) và Xác nhận', async ({ browser }) => {
  const { context, page } = await openAtPhotos(browser, {}, 'available', FIELD_SIZES[0])
  await chooseThrough(page, photosText.capture)
  await chooseThrough(page, photosText.captureMore)
  await expect(photoImages(page)).toHaveCount(2)
  for (const size of FIELD_SIZES) {
    await page.setViewportSize(size)
    expect(await horizontalOverflow(page), `cuộn ngang ở bước Ảnh, ${size.width}×${size.height}`).toBe(0)
  }
  await button(page, gi.photos.continue).click()
  for (const size of FIELD_SIZES) {
    await page.setViewportSize(size)
    expect(await horizontalOverflow(page), `cuộn ngang ở bước Xác nhận, ${size.width}×${size.height}`).toBe(0)
  }
  await page
    .getByRole('list', { name: gi.stepsLabel })
    .getByRole('button', { name: doneStep(2), exact: true })
    .click()
  for (const size of FIELD_SIZES) {
    await page.setViewportSize(size)
    expect(await horizontalOverflow(page), `cuộn ngang ở bước Đối chiếu, ${size.width}×${size.height}`).toBe(0)
  }
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Xác nhận, API giả
// ---------------------------------------------------------------------------------------

test('NO_FEASIBLE_SLOT: dải chặn "Không còn ô hợp lệ…" (role=alert, nhận focus), ở lại bước Xác nhận, gửi lại được', async ({
  browser,
}) => {
  const { context, page, mock } = await openAtPhotos(browser, {
    status: () => statusJson({ stage: 'NO_FEASIBLE_SLOT', status: 'APPROVED' }),
  })
  await chooseThrough(page, photosText.capture)
  await button(page, gi.photos.continue).click()
  await button(page, gi.confirm.submit).click()

  const blocked = page.locator('[data-slot=no-feasible-slot]')
  await expect(blocked).toBeVisible({ timeout: G3_WITHIN_MS })
  await expect(blocked).toHaveAttribute('role', 'alert')
  await expect(blocked).toHaveAttribute('data-variant', 'blocked')
  await expect(blocked).toHaveText(gi.confirm.noSlot)
  await expect(blocked).toBeFocused()
  await expect(stepHeading(page)).toHaveText(position(4))
  await expect(success(page)).toHaveCount(0)
  // Nút trở lại "Xác nhận gate-in" (lần bấm sau là một yêu cầu mới).
  await expect(button(page, gi.confirm.submit)).not.toHaveAttribute('aria-busy', 'true')
  expect(mock.confirms).toHaveLength(1)
  await context.close()
})

test('lỗi mạng khi xác nhận: dải "Chưa gửi được…" kèm "Thử lại" gửi lại cùng Idempotency-Key; xong thì G3 (MIP, block–bay, RTG)', async ({
  browser,
}) => {
  const { context, page, mock } = await openAtPhotos(browser, {
    onConfirm: (route, call) => (call === 0 ? route.abort('internetdisconnected') : route.fulfill({ json: statusJson({}) })),
  })
  await chooseThrough(page, photosText.capture)
  await button(page, gi.photos.continue).click()
  await button(page, gi.confirm.submit).click()

  const error = page.locator('[data-slot=confirm-error]')
  await expect(error).toContainText(gi.confirm.networkError)
  await expect(error).toBeFocused()
  await error.getByRole('button', { name: gi.confirm.retry, exact: true }).click()

  await expect(success(page)).toBeVisible({ timeout: G3_WITHIN_MS })
  await expect(success(page)).toBeFocused()
  expect(mock.confirms).toHaveLength(2)
  const keys = mock.confirms.map((request) => request.headers()['idempotency-key'])
  expect(keys[0]).toMatch(/^[0-9a-f-]{36}$/)
  expect(keys[1]).toBe(keys[0])
  await expect(page.locator('[data-slot=block-bay]')).toHaveText(fill(gi.result.blockBay, { block: 'F5', bay: 31 }))
  await expect(page.locator('[data-slot=rtg-line]')).toHaveText(fill(gi.result.rtg, { rtg: 'RTG-07' }))
  await expect(page.locator('[data-slot=source-chip]')).toHaveText(gi.result.source.MIP)
  await expect(page.locator('[data-slot=fallback-used]')).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Chờ kết quả, tra lượt, lỗi xác nhận, tải lại, làn OUT (API giả)
// ---------------------------------------------------------------------------------------

/** Từ bước Ảnh: chụp một ảnh rồi sang bước Xác nhận. */
async function toConfirm(page: Page) {
  await chooseThrough(page, photosText.capture)
  await expect(photoImages(page)).toHaveCount(1)
  await button(page, gi.photos.continue).click()
  await expect(stepHeading(page)).toHaveText(position(4))
}

const confirmButton = (page: Page) => page.locator('[data-slot=confirm-gate-in]')

test('nhịp nhanh: đang chờ (WAITING_OPTIMIZER) thì hỏi lặp mỗi 1 giây (≥ 3 lần trong 3,5 giây sau khi xác nhận)', async ({
  browser,
}) => {
  const { context, page, mock } = await openAtPhotos(browser, { status: () => statusJson({}) })
  await toConfirm(page)
  expect(mock.statusGets).toBe(0)
  await button(page, gi.confirm.submit).click()
  await expect(confirmButton(page)).toContainText(gi.waiting.confirming)
  await expect.poll(() => mock.statusGets, { timeout: 3_500, intervals: [250] }).toBeGreaterThanOrEqual(3)
  await expect(success(page)).toHaveCount(0)
  await context.close()
})

test('chữ chờ: "Đang xác nhận…" lúc đầu, "Đang dùng luật dự phòng…" sau 5 giây', async ({ browser }) => {
  const { context, page } = await openAtPhotos(browser, { status: () => statusJson({}) })
  await toConfirm(page)
  await button(page, gi.confirm.submit).click()
  await expect(confirmButton(page)).toContainText(gi.waiting.confirming)
  await expect(confirmButton(page)).toHaveAttribute('aria-busy', 'true')
  await expect(confirmButton(page)).toContainText(gi.waiting.fallback, { timeout: 7_000 })
  await expect(page.locator('[data-slot=gate-in-waiting]')).toHaveText(gi.waiting.fallback)
  await context.close()
})

test('chữ chờ: stage FALLBACK thì "Đang dùng luật dự phòng…" ngay, không chờ 5 giây', async ({ browser }) => {
  const { context, page } = await openAtPhotos(browser, {
    onConfirm: (route) => route.fulfill({ json: statusJson({ stage: 'FALLBACK' }) }),
    status: () => statusJson({ stage: 'FALLBACK' }),
  })
  await toConfirm(page)
  await button(page, gi.confirm.submit).click()
  await expect(confirmButton(page)).toContainText(gi.waiting.fallback, { timeout: 2_000 })
  await context.close()
})

test('tra lượt: 404 thì lỗi dưới ô, giữ mã, ở bước 1', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'GATE')
  await mockGate(page)
  await page.route(
    (url) => url.pathname === '/api/truck-visits/LX-404404',
    (route) => route.fulfill({ status: 404, json: { code: 'NOT_FOUND', message: 'Không tìm thấy.', fields: {} } }),
  )
  await page.goto('/vao-cong')
  await expect(stepHeading(page)).toHaveText(position(1))

  await codeInput(page).fill('404404')
  await codeInput(page).press('Enter')
  const notFound = fill(gi.code.notFound, { code: 'LX-404404' })
  await expect(page.getByText(notFound, { exact: true })).toBeVisible()
  await expect(codeInput(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(codeInput(page)).toHaveValue('404404')
  await expect(stepHeading(page)).toHaveText(position(1))
  // Mã không có: "Tra mã lượt" chờ tới khi mã đổi, kèm lý do.
  await expect(button(page, gi.code.submit)).toHaveAttribute('aria-disabled', 'true')
  await expect(page.locator('[data-slot=step-blocked]')).toHaveText(gi.lookup.blocked)
  await context.close()
})

test('409 GATE_IN_MISMATCH: dải với câu của máy chủ; về Đối chiếu thì câu của trường nằm dưới ô số container, dữ liệu giữ nguyên', async ({
  browser,
}) => {
  const MISMATCH = {
    code: 'GATE_IN_MISMATCH',
    message: 'Số container không khớp hồ sơ giao dịch. Kiểm tra lại.',
    fields: { container_number: ['Không khớp hồ sơ giao dịch.'] },
  }
  const { context, page } = await openAtPhotos(browser, {
    onConfirm: (route) => route.fulfill({ status: 409, json: MISMATCH }),
  })
  await toConfirm(page)
  await button(page, gi.confirm.submit).click()

  const error = page.locator('[data-slot=confirm-error]')
  await expect(error).toContainText(MISMATCH.message)
  await expect(error).toBeFocused()
  // Không gửi lại được bằng "Thử lại" (không phải lỗi mạng).
  await expect(error.getByRole('button', { name: gi.confirm.retry, exact: true })).toHaveCount(0)

  await page
    .getByRole('list', { name: gi.stepsLabel })
    .getByRole('button', { name: doneStep(2), exact: true })
    .click()
  await expect(stepHeading(page)).toHaveText(position(2))
  await expect(page.getByText(MISMATCH.fields.container_number[0], { exact: true })).toBeVisible()
  await expect(page.locator('#g2-container')).toHaveValue(/^TCXU\s?075954\s?3$/)
  await expect(page.locator('#g2-bien-so')).toHaveValue('51C-123.45')
  await expect(page.locator('#g2-tai-xe')).toHaveValue('Nguyễn Quang Minh')
  await expect(page.locator('#g2-seal')).toHaveValue('VN')
  await expect(page.locator('#g2-seal-so')).toHaveValue('88412')
  await context.close()
})

test('tải lại trang ở bước Xác nhận (chưa xác nhận): cùng bước, tóm tắt và ảnh giữ nguyên', async ({ browser }) => {
  const { context, page, mock } = await openAtPhotos(browser)
  await toConfirm(page)
  const summary = page.locator('[data-slot=summary]')
  await expect(summary).toContainText('TCXU 075954 3')

  await page.reload()
  await expect(stepHeading(page)).toHaveText(position(4))
  await expect(summary).toContainText(MOCK_CODE)
  await expect(summary).toContainText('TCXU 075954 3')
  await expect(summary).toContainText('VN 88412')
  await expect(summary).toContainText('51C-123.45')
  await expect(summary).toContainText('Nguyễn Quang Minh')
  await expect(summary).toContainText(fill(gi.confirm.photoCount, { count: 1 }))
  expect(mock.confirms).toHaveLength(0)

  // Quay lại bước Ảnh: ảnh vẫn còn.
  await page
    .getByRole('list', { name: gi.stepsLabel })
    .getByRole('button', { name: doneStep(3), exact: true })
    .click()
  await expect(stepHeading(page)).toHaveText(position(3))
  await expect(photoImages(page)).toHaveCount(1)
  await context.close()
})

test('làn OUT: /vao-cong chỉ hiện dải "Chọn làn IN…" kèm "Đổi làn", header không có mục "Vào cổng"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'GATE')
  await page.route(
    (url) => url.pathname === '/api/me',
    async (route) => {
      // Trang hủy yêu cầu giữa chừng (đổi trang, đóng context) thì bỏ qua lỗi trả lời.
      try {
        const response = await route.fetch()
        const json = (await response.json()) as Record<string, unknown>
        await route.fulfill({ response, json: { ...json, lane: { code: 'OUT-1', direction: 'OUT', label: 'Làn OUT 1' } } })
      } catch {
        // Yêu cầu đã bị hủy.
      }
    },
  )
  await page.goto('/vao-cong')
  await expect(heading(page)).toHaveText(screens['vao-cong'])
  const banner = page.locator('[data-slot=wrong-lane]')
  await expect(banner).toContainText(gi.wrongLane)
  await expect(page.locator('[data-slot=step-indicator]')).toHaveCount(0)
  await expect(codeInput(page)).toHaveCount(0)
  const nav = page.getByRole('navigation', { name: common.shell.fieldMenu.nav })
  await expect(nav.getByRole('link', { name: screens['vao-cong'], exact: true })).toHaveCount(0)
  // Làn OUT: mục đầu là G4 · Ra cổng (story 5.8 phần B).
  await expect(nav.getByRole('link').first()).toContainText(screens['ra-cong'])

  await banner.getByRole('button', { name: common.gateLane.change, exact: true }).click()
  await expect(page).toHaveURL(/\/chon-lan$/)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Story 5.5 phần B: lỗi ở làn cổng, "Xe đang chờ" (API giả)
// ---------------------------------------------------------------------------------------

/** Một lượt khác của API giả: `LX-99000n` với giao dịch/lượt sửa theo `patch`. */
async function mockVisit(page: Page, code: string, patch: { status?: TruckVisitOut['status']; transaction?: Partial<TruckVisitOut['transaction']> } & Partial<Pick<TruckVisitOut, 'gated_in_at' | 'lane_in'>>) {
  const base = truckVisitJson()
  const json: TruckVisitOut = {
    ...base,
    ...patch,
    code,
    status: patch.status ?? base.status,
    transaction: { ...base.transaction, truck_visit_code: code, ...patch.transaction },
  }
  await page.route(
    (url) => url.pathname === `/api/truck-visits/${code}`,
    (route) => route.fulfill({ json }),
  )
}

/** Gõ mã rồi Enter, ở lại bước 1 (lượt không gate-in được). */
async function lookUpProblem(page: Page, code: string) {
  await codeInput(page).fill(code.replace(/^LX-/, ''))
  await codeInput(page).press('Enter')
  await expect(page.locator('[data-slot=visit-problem]')).toHaveCount(1)
  await expect(stepHeading(page)).toHaveText(position(1))
}

const lookupButton = (page: Page) => button(page, gi.code.submit)
const problemBanner = (page: Page) => page.locator('[data-slot=visit-problem]')
const mismatchBanner = (page: Page) => page.locator('[data-slot=check-mismatch]')

async function openG2(browser: Browser, init: Partial<GateMock> = {}, viewport = PHONE) {
  const opened = await openAs(browser, 'GATE', { viewport })
  const mock = await mockGate(opened.page, init)
  await opened.page.goto('/vao-cong')
  await expect(stepHeading(opened.page)).toHaveText(position(1))
  return { ...opened, mock }
}

/** Bước 2 với số container và seal tùy ý (biển số, tài xế đúng), rồi bấm "Tiếp tục". */
async function checkWith(page: Page, entry: { container: string; prefix: string; digits: string }) {
  await page.locator('#g2-bien-so').fill('51C-123.45')
  await page.locator('#g2-tai-xe').fill('Nguyễn Quang Minh')
  await page.locator('#g2-container').fill(entry.container)
  await page.locator('#g2-seal').fill(entry.prefix)
  await page.locator('#g2-seal-so').fill(entry.digits)
  await button(page, gi.check.continue).click()
}

/** Số container hợp lệ khác hồ sơ của LX-990001. */
const OTHER_CONTAINER = 'MSCU1234566'

test('tra lượt chưa duyệt: banner-warning đúng câu, "Mở Chờ duyệt"; "Tra mã lượt" aria-disabled kèm lý do tới khi mã đổi', async ({ browser }) => {
  const { context, page } = await openG2(browser)
  await mockVisit(page, 'LX-990011', { transaction: { status: 'PENDING' } })
  await lookUpProblem(page, 'LX-990011')
  await expect(problemBanner(page)).toHaveAttribute('data-variant', 'warning')
  await expect(problemBanner(page)).toContainText(fill(gi.lookup.notApproved, { code: 'LX-990011' }))
  await expect(lookupButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(page.locator('[data-slot=step-blocked]')).toHaveText(gi.lookup.blocked)
  await expect(codeInput(page)).toHaveValue('990011')

  // Enter khi đang chặn: không tra lại (dải giữ nguyên).
  await codeInput(page).press('Enter')
  await expect(problemBanner(page)).toHaveCount(1)
  // Đổi mã: hết chặn, dải bỏ.
  await codeInput(page).fill('99001')
  await expect(lookupButton(page)).not.toHaveAttribute('aria-disabled', 'true')
  await expect(problemBanner(page)).toHaveCount(0)

  await codeInput(page).fill('990011')
  await codeInput(page).press('Enter')
  await problemBanner(page).getByRole('button', { name: gi.lookup.actions.openPending, exact: true }).click()
  await expect(page).toHaveURL(/\/cho-duyet$/)
  await context.close()
})

test('tra lượt bị từ chối: banner-blocked "… đã bị từ chối: Booking không khớp chuyến."', async ({ browser }) => {
  const { context, page } = await openG2(browser)
  await mockVisit(page, 'LX-990012', { transaction: { status: 'REJECTED', reject_reason: 'Booking không khớp chuyến' } })
  await lookUpProblem(page, 'LX-990012')
  await expect(problemBanner(page)).toHaveAttribute('data-variant', 'blocked')
  await expect(problemBanner(page)).toHaveAttribute('role', 'alert')
  await expect(problemBanner(page)).toContainText(fill(gi.lookup.rejected, { code: 'LX-990012', reason: 'Booking không khớp chuyến.' }))
  await expect(problemBanner(page).getByRole('button', { name: gi.lookup.actions.openPending, exact: true })).toHaveCount(0)
  await context.close()
})

test('tra lượt đã gate-in: "… lúc 10:38 ở làn IN 3. Xe ra ở làn OUT."; "Xem lượt" mở khối chỉ đọc, "Đóng" đóng', async ({ browser }) => {
  const { context, page } = await openG2(browser)
  await mockVisit(page, 'LX-990013', {
    status: 'GATED_IN',
    gated_in_at: '2026-12-05T03:38:00Z',
    lane_in: { code: 'IN-3', label: 'Làn IN 3' },
  })
  await lookUpProblem(page, 'LX-990013')
  await expect(problemBanner(page)).toContainText(fill(gi.lookup.gatedInAtLane, { code: 'LX-990013', time: '10:38', lane: 'làn IN 3' }))

  const view = problemBanner(page).getByRole('button', { name: gi.lookup.actions.viewVisit, exact: true })
  await view.click()
  const summary = page.locator('[data-slot=visit-summary]')
  await expect(summary).toBeVisible()
  await expect(summary).toContainText('LX-990013')
  await expect(summary.locator('[data-slot=visit-status-chip]')).toHaveText(common.audit.truckVisitStatuses.GATED_IN)
  await expect(summary).toContainText('TCXU 075954 3')
  await expect(summary).toContainText('10:38')
  await expect(summary).toContainText('Làn IN 3')
  await summary.getByRole('button', { name: gi.visitSummary.close, exact: true }).click()
  await expect(summary).toHaveCount(0)
  await expect(view).toBeFocused()
  await context.close()
})

test('tra lượt đã gate-out: "… đã gate-out." kèm "Xem lượt"; "Lượt xe tiếp theo" xóa mã, bỏ dải, focus ô mã', async ({ browser }) => {
  const { context, page } = await openG2(browser)
  await mockVisit(page, 'LX-990014', { status: 'GATED_OUT', gated_in_at: '2026-12-05T03:38:00Z' })
  await lookUpProblem(page, 'LX-990014')
  await expect(problemBanner(page)).toContainText(fill(gi.lookup.gatedOut, { code: 'LX-990014' }))
  await expect(problemBanner(page).getByRole('button', { name: gi.lookup.actions.viewVisit, exact: true })).toBeVisible()
  await problemBanner(page).getByRole('button', { name: gi.lookup.actions.next, exact: true }).click()
  await expect(problemBanner(page)).toHaveCount(0)
  await expect(codeInput(page)).toHaveValue('')
  await expect(codeInput(page)).toBeFocused()
  await context.close()
})

test('sai container: dải + chip "Sai số container"; "Tiếp tục" aria-disabled; có "Cho xe chờ", không có "Gỡ cảnh báo"; sửa ô thì dải tính lại', async ({
  browser,
}) => {
  const { context, page } = await openG2(browser)
  await lookUp(page, MOCK_CODE)
  await checkWith(page, { container: OTHER_CONTAINER, prefix: 'VN', digits: '88412' })
  await expect(stepHeading(page)).toHaveText(position(2))
  await expect(mismatchBanner(page)).toContainText(fill(gi.mismatch.container, { container: 'TCXU 075954 3' }))
  await expect(mismatchBanner(page)).toBeFocused()
  await expect(page.locator('[data-slot=mismatch-container]')).toHaveText(gi.mismatch.containerChip)
  await expect(button(page, gi.check.continue)).toHaveAttribute('aria-disabled', 'true')
  await expect(page.locator('[data-slot=step-blocked]')).toHaveText(gi.mismatch.blockedContainer)
  await expect(page.locator('[data-slot=hold-at-lane]')).toHaveText(gi.mismatch.hold)
  await expect(mismatchBanner(page).getByRole('button', { name: gi.mismatch.override, exact: true })).toHaveCount(0)

  // Sửa ô container đúng hồ sơ: dải và chip bỏ ngay, "Tiếp tục" đi được.
  await page.locator('#g2-container').fill(MOCK_CONTAINER)
  await expect(mismatchBanner(page)).toHaveCount(0)
  await expect(page.locator('[data-slot=mismatch-container]')).toHaveCount(0)
  await button(page, gi.check.continue).click()
  await expect(stepHeading(page)).toHaveText(position(3))
  await context.close()
})

test('sai seal: "hồ sơ ghi …" + chip "Sai seal"; "Gỡ cảnh báo" cần lý do, xác nhận thì dải info, đi tiếp; xác nhận gửi seal_override_reason', async ({
  browser,
}) => {
  const { context, page, mock } = await openG2(browser, { onConfirm: (route) => route.fulfill({ json: PLACED_MIP }) })
  await lookUp(page, MOCK_CODE)
  await checkWith(page, { container: MOCK_CONTAINER, prefix: 'VN', digits: '99999' })
  await expect(mismatchBanner(page)).toContainText(fill(gi.mismatch.seal, { seal: MOCK_SEAL }))
  await expect(page.locator('[data-slot=mismatch-seal]')).toHaveText(gi.mismatch.sealChip)
  await expect(page.locator('[data-slot=hold-at-lane]')).toBeVisible()

  await mismatchBanner(page).getByRole('button', { name: gi.mismatch.override, exact: true }).click()
  const form = page.locator('[data-slot=seal-override-form]')
  const confirmOverride = form.getByRole('button', { name: gi.mismatch.overrideConfirm, exact: true })
  // Lý do trống: nút chờ, báo thiếu lý do; bấm không làm gì.
  await expect(confirmOverride).toHaveAttribute('aria-disabled', 'true')
  await expect(form).toContainText(common.reasonField.missing)
  await confirmOverride.click({ force: true })
  await expect(form).toBeVisible()

  await fillReason(form, 'Seal thay ở cảng xếp hàng')
  await confirmOverride.click()
  await expect(form).toHaveCount(0)
  await expect(page.locator('[data-slot=seal-overridden]')).toHaveText(gi.mismatch.overridden)
  await expect(button(page, gi.check.continue)).not.toHaveAttribute('aria-disabled', 'true')
  await button(page, gi.check.continue).click()
  await expect(stepHeading(page)).toHaveText(position(3))

  await toConfirm(page)
  await expect(page.locator('[data-slot=seal-override-line]')).toHaveText(fill(gi.confirm.sealOverride, { reason: 'Seal thay ở cảng xếp hàng' }))
  await button(page, gi.confirm.submit).click()
  await expect(success(page)).toBeVisible({ timeout: G3_WITHIN_MS })
  expect(mock.confirms).toHaveLength(1)
  const body = mock.confirms[0].postDataJSON() as Record<string, unknown>
  expect(body.seal_no).toBe('VN 99999')
  expect(body.seal_override_reason).toBe('Seal thay ở cảng xếp hàng')
  await context.close()
})

test('sai seal đã gỡ cảnh báo rồi sửa ô seal: bỏ lý do đã lưu, dải cảnh báo hiện lại', async ({ browser }) => {
  const { context, page } = await openG2(browser)
  await lookUp(page, MOCK_CODE)
  await checkWith(page, { container: MOCK_CONTAINER, prefix: 'VN', digits: '99999' })
  await mismatchBanner(page).getByRole('button', { name: gi.mismatch.override, exact: true }).click()
  await fillReason(page.locator('[data-slot=seal-override-form]'), 'Có biên bản')
  await button(page, gi.mismatch.overrideConfirm).click()
  await expect(page.locator('[data-slot=seal-overridden]')).toBeVisible()

  await page.locator('#g2-seal-so').fill('99998')
  await expect(page.locator('[data-slot=seal-overridden]')).toHaveCount(0)
  await expect(mismatchBanner(page)).toContainText(fill(gi.mismatch.seal, { seal: MOCK_SEAL }))
  await expect(button(page, gi.check.continue)).toHaveAttribute('aria-disabled', 'true')
  await context.close()
})

test('"Cho xe chờ": gửi số container và seal; về bước 1, dải info, danh sách có xe; lỗi mạng có "Thử lại" (cùng khóa); 409 hiện câu máy chủ', async ({
  browser,
}) => {
  const NO_MISMATCH = { code: 'NO_MISMATCH', message: 'Số container và seal đã khớp hồ sơ. Không cần cho xe chờ.', fields: {} }
  const { context, page, mock } = await openG2(browser, {
    onHold: (route, call) => {
      if (call === 0) return route.fulfill({ status: 409, json: NO_MISMATCH })
      if (call === 1) return route.abort('internetdisconnected')
      mock.waiting = [attemptJson(801, 'SEAL_MISMATCH')]
      return route.fulfill({ json: { outcome: 'HELD_AT_LANE', kind: 'SEAL_MISMATCH', lane_attempt_id: 801, alert_id: 901 } })
    },
  })
  await expect(page.locator('[data-slot=waiting-empty]')).toHaveText(gi.waitingList.empty)
  await lookUp(page, MOCK_CODE)
  await checkWith(page, { container: MOCK_CONTAINER, prefix: 'VN', digits: '99999' })
  const hold = page.locator('[data-slot=hold-at-lane]')

  // 409: câu của máy chủ trong dải, ở lại bước 2.
  await hold.click()
  await expect(mismatchBanner(page)).toContainText(NO_MISMATCH.message)
  await expect(stepHeading(page)).toHaveText(position(2))

  // Lỗi mạng: "Thử lại" gửi lại cùng Idempotency-Key.
  await hold.click()
  await expect(mismatchBanner(page)).toContainText(gi.mismatch.holdNetworkError)
  await mismatchBanner(page).getByRole('button', { name: gi.mismatch.retry, exact: true }).click()

  await expect(stepHeading(page)).toHaveText(position(1))
  await expect(page.locator('[data-slot=held-at-lane]')).toHaveText(fill(gi.mismatch.held, { code: MOCK_CODE }))
  await expect(codeInput(page)).toHaveValue('')
  await expect(page.locator('[data-slot=waiting-row]')).toHaveCount(1)
  expect(mock.holds).toHaveLength(3)
  const keys = mock.holds.map((request) => request.headers()['idempotency-key'])
  expect(keys[2]).toBe(keys[1])
  expect(keys[1]).not.toBe(keys[0])
  expect(mock.holds[2].postDataJSON()).toEqual({ container_number: MOCK_CONTAINER, seal_no: 'VN 99999' })
  await context.close()
})

test('"Xe đang chờ": 2 dòng có chip, giờ; "Mở lượt" tra mã; "Bỏ khỏi danh sách" bỏ dòng; lỗi thì câu ở dòng', async ({ browser }) => {
  const CLOSED = { code: 'LANE_ATTEMPT_CLOSED', message: 'Lần thử này đã đóng.', fields: {} }
  const { context, page, mock } = await openG2(browser, {
    waiting: [attemptJson(801, 'SEAL_MISMATCH'), attemptJson(802, 'CONTAINER_MISMATCH', 'LX-990021')],
  })
  mock.onDismiss = (route, id) => {
    if (id === 802) return route.fulfill({ status: 409, json: CLOSED })
    mock.waiting = mock.waiting.filter((attempt) => attempt.id !== id)
    return route.fulfill({ json: { ...attemptJson(id, 'SEAL_MISMATCH'), status: 'DISMISSED', closed_at: new Date().toISOString() } })
  }
  const list = page.locator('[data-slot=waiting-list]')
  await expect(list.locator('[data-slot=waiting-heading]')).toHaveText(fill(gi.waitingList.heading, { count: 2 }))
  const rows = list.locator('[data-slot=waiting-row]')
  await expect(rows).toHaveCount(2)
  await expect(rows.locator('[data-slot=waiting-kind]')).toHaveText([gi.attemptKinds.SEAL_MISMATCH, gi.attemptKinds.CONTAINER_MISMATCH])
  await expect(rows.first().locator('[data-slot=waiting-time]')).toHaveText(fill(gi.waitingList.openedAt, { time: '10:38' }))

  // Bỏ dòng 802: máy chủ báo đã đóng, câu ở dòng.
  const second = list.locator('[data-slot=waiting-row][data-code="LX-990021"]')
  await second.getByRole('button', { name: gi.waitingList.dismiss, exact: true }).click()
  await expect(second.locator('[data-slot=waiting-error]')).toHaveText(CLOSED.message)

  // Bỏ dòng 801: dòng biến mất.
  const first = list.locator(`[data-slot=waiting-row][data-code="${MOCK_CODE}"]`)
  await first.getByRole('button', { name: gi.waitingList.dismiss, exact: true }).click()
  await expect(first).toHaveCount(0, { timeout: 1_000 })
  expect(mock.dismisses).toEqual([802, 801])

  // "Mở lượt": điền mã và tra luôn.
  mock.waiting = [attemptJson(803, 'SEAL_MISMATCH')]
  await expect(list.locator(`[data-slot=waiting-row][data-code="${MOCK_CODE}"]`)).toHaveCount(1, { timeout: 5_000 })
  await list.getByRole('button', { name: gi.waitingList.open, exact: true }).first().click()
  await expect(stepHeading(page)).toHaveText(position(2))
  await expect(page.locator('[data-slot=dossier-container]')).toHaveText('TCXU 075954 3')
  await context.close()
})

test('320, 360×800, 390×844, xoay ngang: không cuộn ngang khi có dải lệch và khi có danh sách "Xe đang chờ"', async ({ browser }) => {
  const { context, page } = await openG2(
    browser,
    { waiting: [attemptJson(801, 'PICKUP_NOT_DONE'), attemptJson(802, 'NO_FEASIBLE_SLOT', 'LX-990021')] },
    FIELD_SIZES[0],
  )
  await expect(page.locator('[data-slot=waiting-row]')).toHaveCount(2)
  for (const size of FIELD_SIZES) {
    await page.setViewportSize(size)
    expect(await horizontalOverflow(page), `cuộn ngang ở "Xe đang chờ", ${size.width}×${size.height}`).toBe(0)
  }
  await lookUp(page, MOCK_CODE)
  await checkWith(page, { container: MOCK_CONTAINER, prefix: 'VN', digits: '99999' })
  await mismatchBanner(page).getByRole('button', { name: gi.mismatch.override, exact: true }).click()
  for (const size of FIELD_SIZES) {
    await page.setViewportSize(size)
    expect(await horizontalOverflow(page), `cuộn ngang ở dải lệch, ${size.width}×${size.height}`).toBe(0)
  }
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Story 5.7 phần B: gate-in xe lấy hàng (API giả)
// ---------------------------------------------------------------------------------------

/** LX-990001 thành lượt nhập khẩu lấy hàng (đăng ký sau `mockGate`: route sau thắng route trước). */
async function mockPickupVisit(page: Page) {
  await mockVisit(page, MOCK_CODE, { transaction: { kind: 'IMPORT_PICKUP', seal_no: null } })
}

/** Bước 2 của lượt lấy hàng: không có ô số container và seal; nhập biển số, tài xế rồi "Tiếp tục". */
async function checkPickup(page: Page) {
  await expect(page.locator('[data-slot=dossier-container]')).toHaveText('TCXU 075954 3')
  await expect(page.locator('#g2-container')).toHaveCount(0)
  await expect(page.locator('#g2-seal')).toHaveCount(0)
  await expect(page.locator('[data-slot=dossier-seal]')).toHaveCount(0)
  await page.locator('#g2-bien-so').fill('51C-123.45')
  await page.locator('#g2-tai-xe').fill('Nguyễn Quang Minh')
  await button(page, gi.check.continue).click()
  await expect(stepHeading(page)).toHaveText(position(3))
}

const PICKUP_HELD = statusJson({ kind: 'IMPORT_PICKUP', stage: 'HELD', status: 'APPROVED' })

test('lấy hàng đủ điều kiện: Đối chiếu chỉ biển số, tài xế; body không có số container/seal; G3 "Lấy hàng tại" F7 – bay 10, lệnh lấy ra tới RTG-02, không chip nguồn', async ({
  browser,
}) => {
  const placed = statusJson({
    kind: 'IMPORT_PICKUP',
    stage: 'PLACED',
    status: 'GATED_IN',
    gated_in_at: '2026-12-05T02:00:00Z',
    order_code: 'L-1301',
    rtg_code: 'RTG-02',
    slot: { code: 'F7-10-03-2', block_code: 'F7', bay: 10, row: 3, tier: 2 },
    source: null,
  })
  const { context, page, mock } = await openG2(browser, { onConfirm: (route) => route.fulfill({ json: placed }), status: () => placed })
  await mockPickupVisit(page)
  // Không còn dải "lượt lấy hàng": sang thẳng bước Đối chiếu.
  await lookUp(page, MOCK_CODE)
  await expect(problemBanner(page)).toHaveCount(0)
  await checkPickup(page)
  await toConfirm(page)
  const summary = page.locator('[data-slot=summary]')
  await expect(summary.locator('[data-field=container] dd')).toHaveText('TCXU 075954 3')
  await expect(summary.locator('[data-field=seal]')).toHaveCount(0)
  await button(page, gi.confirm.submit).click()

  await expect(success(page)).toBeVisible({ timeout: G3_WITHIN_MS })
  await expect(success(page)).toContainText(fill(gi.result.title, { code: MOCK_CODE }))
  await expect(success(page)).toBeFocused()
  await expect(page.getByRole('heading', { name: gi.result.pickupBlockBayLabel, exact: true })).toBeVisible()
  await expect(page.getByText(gi.result.blockBayLabel, { exact: true })).toHaveCount(0)
  await expect(page.locator('[data-slot=block-bay]')).toHaveText(fill(gi.result.blockBay, { block: 'F7', bay: 10 }))
  await expect(page.locator('[data-slot=rtg-line]')).toHaveText(fill(gi.result.pickupRtg, { rtg: 'RTG-02' }))
  await expect(page.locator('[data-slot=source-chip]')).toHaveCount(0)
  await expect(page.locator('[data-slot=fallback-used]')).toHaveCount(0)

  expect(mock.confirms).toHaveLength(1)
  const body = mock.confirms[0].postDataJSON() as Record<string, unknown>
  expect(body).toEqual({ plate_no: '51C-123.45', driver_name: 'Nguyễn Quang Minh', photo_ids: [501] })
  expect(body).not.toHaveProperty('container_number')
  expect(body).not.toHaveProperty('seal_no')
  expect(body).not.toHaveProperty('seal_override_reason')
  await context.close()
})

test('lấy hàng chưa thông quan (HELD): dải "Bị giữ", không hỏi lặp, dữ liệu giữ; "Cho xe chờ" về tra mã; mở lại, xác nhận lại, "Mở container" mở G5', async ({
  browser,
}) => {
  const { context, page, mock } = await openG2(browser, {
    onConfirm: (route) => {
      mock.waiting = [attemptJson(811, 'HELD')]
      return route.fulfill({ json: PICKUP_HELD })
    },
    status: () => PICKUP_HELD,
  })
  await mockPickupVisit(page)
  await lookUp(page, MOCK_CODE)
  await checkPickup(page)
  await toConfirm(page)
  await button(page, gi.confirm.submit).click()

  const held = page.locator('[data-slot=pickup-held]')
  await expect(held).toHaveCount(1)
  await expect(held).toContainText(gi.held.title)
  await expect(held).toBeFocused()
  await expect(stepHeading(page)).toHaveText(position(4))
  // Dữ liệu nhập giữ nguyên; nút chính chờ, kèm lý do.
  const summary = page.locator('[data-slot=summary]')
  await expect(summary.locator('[data-field=plate] dd')).toHaveText('51C-123.45')
  await expect(summary.locator('[data-field=photos] dd')).toHaveText(fill(gi.confirm.photoCount, { count: 1 }))
  await expect(confirmButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(page.locator('[data-slot=step-blocked]')).toHaveText(gi.held.blocked)
  // Bấm nút chính đang chờ: không gửi gì. Pha `held` là pha cuối: không có GET trạng thái nào. Chờ một
  // khoảng có hạn để một request muộn (nếu có) kịp tới trước khi đếm.
  await confirmButton(page).click({ force: true })
  await page.waitForTimeout(2_500)
  expect(mock.statusGets).toBe(0)
  expect(mock.confirms).toHaveLength(1)

  // "Cho xe chờ": không gọi API hold, về bước 1, dải info, danh sách tải lại có xe "Bị giữ".
  await held.getByRole('button', { name: gi.held.wait, exact: true }).click()
  await expect(stepHeading(page)).toHaveText(position(1))
  await expect(page.locator('[data-slot=held-at-lane]')).toHaveText(fill(gi.mismatch.held, { code: MOCK_CODE }))
  await expect(codeInput(page)).toHaveValue('')
  await expect(codeInput(page)).toBeFocused()
  expect(mock.holds).toHaveLength(0)
  const row = page.locator(`[data-slot=waiting-row][data-code="${MOCK_CODE}"]`)
  await expect(row.locator('[data-slot=waiting-kind]')).toHaveText(gi.attemptKinds.HELD, { timeout: 1_000 })

  // Mở lại lượt rồi xác nhận lại: máy chủ đánh giá lại (vẫn HELD); "Mở container" mở G5 với số container.
  await row.getByRole('button', { name: gi.waitingList.open, exact: true }).click()
  await expect(stepHeading(page)).toHaveText(position(2))
  await checkPickup(page)
  await toConfirm(page)
  await button(page, gi.confirm.submit).click()
  await expect(held).toHaveCount(1)
  expect(mock.confirms).toHaveLength(2)
  await held.getByRole('button', { name: gi.held.openContainer, exact: true }).click()
  await expect(page).toHaveURL(new RegExp(`/tra-cuu-container/${MOCK_CONTAINER}$`))
  await context.close()
})

test('"Xe đang chờ": dòng RESOLVED hiện chip "Đã gate-in", "Lệnh lấy ra L-1302", không nút bỏ; dòng HELD còn mở giữ "Bị giữ" và nút bỏ', async ({
  browser,
}) => {
  const resolved: LaneAttemptOut = {
    ...attemptJson(821, 'HELD'),
    status: 'RESOLVED',
    closed_at: '2026-12-05T03:40:00Z',
    order_code: 'L-1302',
  }
  const { context, page } = await openG2(browser, { waiting: [resolved, attemptJson(822, 'HELD', 'LX-990022')] })
  const list = page.locator('[data-slot=waiting-list]')
  const rows = list.locator('[data-slot=waiting-row]')
  await expect(rows).toHaveCount(2)
  // Thứ tự theo API.
  await expect(rows.locator('[data-slot=waiting-code]')).toHaveText([MOCK_CODE, 'LX-990022'])

  const done = list.locator(`[data-slot=waiting-row][data-code="${MOCK_CODE}"]`)
  await expect(done).toHaveAttribute('data-status', 'RESOLVED')
  await expect(done.locator('[data-slot=waiting-kind]')).toHaveText(gi.waitingList.resolved)
  await expect(done.locator('[data-slot=waiting-order]')).toHaveText(fill(gi.waitingList.order, { order: 'L-1302' }))
  await expect(done.getByRole('button', { name: gi.waitingList.dismiss, exact: true })).toHaveCount(0)
  await expect(done.locator('[data-slot=waiting-dismiss]')).toHaveCount(0)
  // Dòng đã vào cổng không có "Mở lượt" (mở lại chỉ ra dải "đã gate-in").
  await expect(done.getByRole('button', { name: gi.waitingList.open, exact: true })).toHaveCount(0)

  const open = list.locator('[data-slot=waiting-row][data-code="LX-990022"]')
  await expect(open.locator('[data-slot=waiting-kind]')).toHaveText(gi.attemptKinds.HELD)
  await expect(open.locator('[data-slot=waiting-order]')).toHaveCount(0)
  await expect(open.getByRole('button', { name: gi.waitingList.dismiss, exact: true })).toHaveCount(1)
  await expect(open.getByRole('button', { name: gi.waitingList.open, exact: true })).toHaveCount(1)
  // Tiêu đề chỉ đếm xe còn chờ (dòng OPEN).
  await expect(list.locator('[data-slot=waiting-heading]')).toHaveText(fill(gi.waitingList.heading, { count: 1 }))
  await context.close()
})

test('lấy hàng: HELD tới qua hỏi lặp (xác nhận trả WAITING_OPTIMIZER) thì dải "Bị giữ" hiện và ngừng hỏi lặp', async ({ browser }) => {
  const waitingPickup = statusJson({ kind: 'IMPORT_PICKUP' })
  const { context, page, mock } = await openG2(browser, {
    onConfirm: (route) => route.fulfill({ json: waitingPickup }),
    status: () => (mock.statusGets >= 2 ? PICKUP_HELD : waitingPickup),
  })
  await mockPickupVisit(page)
  await lookUp(page, MOCK_CODE)
  await checkPickup(page)
  await toConfirm(page)
  await button(page, gi.confirm.submit).click()

  const held = page.locator('[data-slot=pickup-held]')
  await expect(held).toHaveCount(1, { timeout: 5_000 })
  await expect(held).toContainText(gi.held.title)
  await expect(stepHeading(page)).toHaveText(position(4))
  const gets = mock.statusGets
  expect(gets).toBeGreaterThanOrEqual(2)
  await page.waitForTimeout(2_500)
  expect(mock.statusGets).toBe(gets)
  await context.close()
})

test('lấy hàng bị đè (rtg_code null): G3 "Lệnh lấy ra L-1301 đã tạo, chờ đảo chuyển/gán RTG"', async ({ browser }) => {
  const buried = statusJson({
    kind: 'IMPORT_PICKUP',
    stage: 'PLACED',
    status: 'GATED_IN',
    gated_in_at: '2026-12-05T02:00:00Z',
    order_code: 'L-1301',
    rtg_code: null,
    slot: { code: 'F7-10-03-2', block_code: 'F7', bay: 10, row: 3, tier: 2 },
    source: null,
  })
  const { context, page } = await openG2(browser, { onConfirm: (route) => route.fulfill({ json: buried }), status: () => buried })
  await mockPickupVisit(page)
  await lookUp(page, MOCK_CODE)
  await checkPickup(page)
  await toConfirm(page)
  await button(page, gi.confirm.submit).click()

  await expect(success(page)).toBeVisible({ timeout: G3_WITHIN_MS })
  await expect(page.locator('[data-slot=rtg-line]')).toHaveText(fill(gi.result.pickupNoRtg, { order: 'L-1301' }))
  await expect(page.locator('[data-slot=source-chip]')).toHaveCount(0)
  await context.close()
})

test('lấy hàng: đang có dải "Bị giữ", về bước 1 tra lại lượt (không "Cho xe chờ") thì tới bước 4 không còn dải, nút xác nhận bấm được', async ({
  browser,
}) => {
  const { context, page } = await openG2(browser, { onConfirm: (route) => route.fulfill({ json: PICKUP_HELD }), status: () => PICKUP_HELD })
  await mockPickupVisit(page)
  await lookUp(page, MOCK_CODE)
  await checkPickup(page)
  await toConfirm(page)
  await button(page, gi.confirm.submit).click()
  const held = page.locator('[data-slot=pickup-held]')
  await expect(held).toHaveCount(1)
  await expect(confirmButton(page)).toHaveAttribute('aria-disabled', 'true')

  // Về "Mã lượt" từ step indicator, tra lại cùng mã: mở lại lượt, dữ liệu đã nhập và ảnh còn.
  await page
    .getByRole('list', { name: gi.stepsLabel })
    .getByRole('button', { name: doneStep(1), exact: true })
    .click()
  await lookUp(page, MOCK_CODE)
  await button(page, gi.check.continue).click()
  await expect(stepHeading(page)).toHaveText(position(3))
  await button(page, gi.photos.continue).click()
  await expect(stepHeading(page)).toHaveText(position(4))

  await expect(held).toHaveCount(0)
  await expect(confirmButton(page)).not.toHaveAttribute('aria-disabled')
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Story 5.11 phần B: "Hoàn tác" ở G3 (API giả; POST /api/truck-visits/{code}/undo giả; /api/meta thật với
// `gate_undo_seconds` cố định 5; giờ trôi bằng `page.clock`). Viết, chưa chạy (e2e dồn cuối đợt).
// ---------------------------------------------------------------------------------------

const UNDO_SECONDS = 5
const COOLDOWN_MS = 1_000
const UUID = /^[0-9a-f-]{36}$/
const UNDO_REFUSED = { code: 'UNDO_NOT_ALLOWED', message: 'Lệnh cổng đã bắt đầu, không hoàn tác được.', fields: {} }

const undoButton = (page: Page) => page.locator('[data-slot=gate-undo]')
const undoHint = (page: Page) => page.locator('[data-slot=gate-undo-hint]')
const undoError = (page: Page) => page.locator('[data-slot=gate-undo-error]')
const nextButton = (page: Page) => page.locator('[data-slot=gate-in-next]')
const undoAnnouncement = (page: Page) => page.locator('[data-slot=gate-undo-announcement]')

async function box(locator: Locator) {
  const value = await locator.boundingBox()
  expect(value, 'phần tử có khung').not.toBeNull()
  return value!
}

interface UndoMock {
  /** Các lần POST …/undo. */
  calls: Request[]
  /** Trả lời POST …/undo (theo thứ tự lần gọi, bắt đầu từ 0); mặc định 200 lượt APPROVED. */
  onUndo: (route: Route, call: number) => Promise<void>
}

/** Mở G2 với API giả và đồng hồ giả, đi hết 4 bước, dừng đồng hồ rồi bấm "Xác nhận gate-in": lần xác nhận
 *  đầu trả PLACED (G3 ngay), lần sau trả đang chờ. `before`: khung nút "Xác nhận gate-in". */
async function openG3(browser: Browser, onUndo?: UndoMock['onUndo'], viewport = PHONE) {
  // Máy tính (≥ 1024px): ô chọn file không có `capture`, nút "Chọn ảnh".
  const desktop = viewport.width >= 1024
  const opened = await openAs(browser, 'GATE', { viewport, camera: desktop ? 'computer' : 'available' })
  const { page } = opened
  await page.clock.install()
  const mock = await mockGate(page, {
    onConfirm: (route, call) => route.fulfill({ json: call === 0 ? PLACED_MIP : statusJson({}) }),
    status: () => statusJson({}),
  })
  const undo: UndoMock = { calls: [], onUndo: onUndo ?? ((route) => route.fulfill({ json: truckVisitJson() })) }
  // Đăng ký sau mockGate: route này thắng route /api/meta của mockGate.
  await page.route(
    (url) => url.pathname === '/api/meta',
    async (route) => {
      try {
        const response = await route.fetch()
        const json = (await response.json()) as Record<string, unknown>
        await route.fulfill({ response, json: { ...json, gate_undo_seconds: UNDO_SECONDS } })
      } catch {
        // Yêu cầu đã bị hủy.
      }
    },
  )
  await page.route(
    (url) => url.pathname === `/api/truck-visits/${MOCK_CODE}/undo`,
    (route) => {
      undo.calls.push(route.request())
      return undo.onUndo(route, undo.calls.length - 1)
    },
  )
  await page.goto('/vao-cong')
  await lookUp(page, MOCK_CODE)
  await check(page, { container: MOCK_CONTAINER, seal: MOCK_SEAL })
  if (desktop) {
    await chooseThrough(page, photosText.file.choose)
    await expect(photoImages(page)).toHaveCount(1)
    await button(page, gi.photos.continue).click()
    await expect(stepHeading(page)).toHaveText(position(4))
  } else {
    await toConfirm(page)
  }
  const before = await box(confirmButton(page))
  const now = await page.evaluate<number>('Date.now()')
  await page.clock.pauseAt(new Date(now + 1000))
  await confirmButton(page).click()
  await expect(success(page)).toBeVisible()
  return { ...opened, mock, undo, before }
}

test('hoàn tác: G3 vừa hiện thì "Hoàn tác" ở đúng chỗ nút chính, cùng kích thước, phụ đề "Hoàn tác xác nhận gate-in lượt LX-990001", khóa 1 giây đầu; 5 giây thì mất, "Lượt xe tiếp theo" quay lại và khóa 1 giây', async ({
  browser,
}) => {
  const { context, page, undo, before } = await openG3(browser)
  const hint = fill(gi.undo.hint, { code: MOCK_CODE })
  await expect(undoButton(page)).toHaveText(gi.undo.action)
  await expect(nextButton(page)).toHaveCount(0)
  await expect(undoHint(page)).toHaveText(hint)
  await expect(undoButton(page)).toHaveAccessibleDescription(hint)
  const shown = await box(undoButton(page))
  expect([shown.width, shown.height]).toEqual([before.width, before.height])
  // G3 vẫn như cũ: dải "Đã gate-in" nhận focus.
  await expect(success(page)).toBeFocused()

  // 1 giây đầu: chạm đúp "Xác nhận gate-in" không hoàn tác nhầm.
  await expect(undoButton(page)).toHaveAttribute('aria-disabled', 'true')
  await undoButton(page).click({ force: true })
  await page.clock.runFor(COOLDOWN_MS)
  await expect(undoButton(page)).not.toHaveAttribute('aria-disabled')

  await page.clock.runFor(UNDO_SECONDS * 1_000 - COOLDOWN_MS - 100)
  await expect(undoButton(page)).toBeVisible()
  await page.clock.runFor(200)
  await expect(undoButton(page)).toHaveCount(0)
  await expect(undoHint(page)).toHaveCount(0)
  await expect(nextButton(page)).toHaveText(gi.result.next)
  await expect(nextButton(page)).toHaveAttribute('aria-disabled', 'true')
  await page.clock.runFor(COOLDOWN_MS)
  await expect(nextButton(page)).not.toHaveAttribute('aria-disabled')
  expect(undo.calls).toHaveLength(0)
  await context.close()
})

test('hoàn tác đạt (200): "Đang hoàn tác…" aria-busy, một POST kèm Idempotency-Key; về G2 bước Xác nhận của lượt, ô đã nhập và ảnh còn nguyên, câu aria-live; "Xác nhận gate-in" lại thì chờ gợi ý ô như lần đầu', async ({
  browser,
}) => {
  let release = () => {}
  const answered = new Promise<void>((resolve) => {
    release = resolve
  })
  const { context, page, mock, undo } = await openG3(browser, async (route) => {
    await answered
    await route.fulfill({ json: truckVisitJson() })
  })
  await page.clock.runFor(COOLDOWN_MS)
  const shown = await box(undoButton(page))
  await undoButton(page).click()
  await expect(undoButton(page)).toHaveText(gi.undo.undoing)
  await expect(undoButton(page)).toHaveAttribute('aria-busy', 'true')
  const during = await box(undoButton(page))
  expect([during.width, during.height]).toEqual([shown.width, shown.height])
  // Chạm lần hai khi đang gửi: không gửi.
  await undoButton(page).click({ force: true })
  release()

  await expect(stepHeading(page)).toHaveText(position(4))
  await expect(stepHeading(page)).toBeFocused()
  await expect(success(page)).toHaveCount(0)
  await expect(undoAnnouncement(page)).toHaveText(fill(gi.undo.done, { code: MOCK_CODE }))
  expect(undo.calls).toHaveLength(1)
  expect(undo.calls[0].method()).toBe('POST')
  expect(undo.calls[0].headers()['idempotency-key']).toMatch(UUID)

  const summary = page.locator('[data-slot=summary]')
  await expect(summary).toContainText(MOCK_CODE)
  await expect(summary).toContainText('TCXU 075954 3')
  await expect(summary).toContainText('VN 88412')
  await expect(summary).toContainText(TRUCK_PLATE)
  await expect(summary).toContainText('Nguyễn Quang Minh')
  await expect(summary).toContainText(fill(gi.confirm.photoCount, { count: 1 }))
  await expect(confirmButton(page)).toHaveText(gi.confirm.submit)
  await expect(confirmButton(page)).not.toHaveAttribute('aria-disabled')

  // Xác nhận lại: lần gửi mới (key mới), cùng ảnh; chờ gợi ý ô như lần đầu.
  await confirmButton(page).click()
  await expect(confirmButton(page)).toContainText(gi.waiting.confirming)
  await expect.poll(() => mock.confirms.length).toBe(2)
  const [first, second] = mock.confirms
  expect(second.headers()['idempotency-key']).not.toBe(first.headers()['idempotency-key'])
  expect(second.postDataJSON()).toEqual(first.postDataJSON())
  await context.close()
})

test('bị từ chối (409 UNDO_NOT_ALLOWED): dải role=alert với câu máy chủ ngay trên khối G3, G3 vẫn "Đã gate-in", nút chính "Lượt xe tiếp theo" (khóa 1 giây); "Lượt xe tiếp theo" bỏ dải', async ({
  browser,
}) => {
  const { context, page, undo } = await openG3(browser, (route) => route.fulfill({ status: 409, json: UNDO_REFUSED }))
  await page.clock.runFor(COOLDOWN_MS)
  await undoButton(page).click()

  await expect(undoError(page)).toHaveAttribute('role', 'alert')
  await expect(undoError(page)).toContainText(fill(gi.undo.failed, { code: MOCK_CODE }))
  await expect(undoError(page)).toContainText(UNDO_REFUSED.message)
  await expect(undoError(page).getByRole('button', { name: gi.undo.retry, exact: true })).toHaveCount(0)
  await expect(success(page)).toContainText(fill(gi.result.title, { code: MOCK_CODE }))
  // Dải đứng ngay trên khối G3.
  expect((await box(undoError(page))).y).toBeLessThan((await box(success(page))).y)
  await expect(undoButton(page)).toHaveCount(0)
  await expect(nextButton(page)).toHaveAttribute('aria-disabled', 'true')
  await page.clock.runFor(COOLDOWN_MS)
  await expect(nextButton(page)).not.toHaveAttribute('aria-disabled')
  expect(undo.calls).toHaveLength(1)

  await nextButton(page).click()
  await expect(undoError(page)).toHaveCount(0)
  await expect(stepHeading(page)).toHaveText(position(1))
  await expect(codeInput(page)).toHaveValue('')
  await context.close()
})

test('bị từ chối (409) rồi bấm "Đóng": dải mất, G3 giữ nguyên', async ({ browser }) => {
  const { context, page } = await openG3(browser, (route) => route.fulfill({ status: 409, json: UNDO_REFUSED }))
  await page.clock.runFor(COOLDOWN_MS)
  await undoButton(page).click()
  await undoError(page).getByRole('button', { name: gi.undo.dismiss, exact: true }).click()
  await expect(undoError(page)).toHaveCount(0)
  await expect(success(page)).toBeVisible()
  await context.close()
})

test('lỗi mạng: dải kèm "Thử lại"; bấm lại "Hoàn tác" và "Thử lại" đều gửi cùng Idempotency-Key; được thì về G2', async ({
  browser,
}) => {
  const { context, page, undo } = await openG3(browser, (route, call) =>
    call < 2 ? route.abort('failed') : route.fulfill({ json: truckVisitJson() }),
  )
  await page.clock.runFor(COOLDOWN_MS)
  await undoButton(page).click()
  await expect(undoError(page)).toContainText(fill(gi.undo.failed, { code: MOCK_CODE }))
  await expect(undoButton(page)).toHaveText(gi.undo.action)
  // Bấm chính nút "Hoàn tác": gửi lại cùng key.
  await undoButton(page).click()
  await expect.poll(() => undo.calls.length).toBe(2)
  await expect(undoButton(page)).toHaveText(gi.undo.action)
  await undoError(page).getByRole('button', { name: gi.undo.retry, exact: true }).click()

  await expect(stepHeading(page)).toHaveText(position(4))
  await expect(undoError(page)).toHaveCount(0)
  expect(undo.calls).toHaveLength(3)
  const keys = undo.calls.map((request) => request.headers()['idempotency-key'])
  expect(keys[0]).toMatch(UUID)
  expect(new Set(keys).size).toBe(1)
  await context.close()
})

test('mất kết nối: nút "Hoàn tác" aria-disabled kèm dòng "Mất kết nối, chưa gửi được.", chạm không gửi', async ({ browser }) => {
  const { context, page, undo } = await openG3(browser)
  await page.clock.runFor(COOLDOWN_MS)
  await context.setOffline(true)
  await expect(undoButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(page.locator('[data-slot=gate-undo-offline]')).toHaveText(gi.undo.offline)
  await expect(undoButton(page)).toHaveAccessibleDescription(`${fill(gi.undo.hint, { code: MOCK_CODE })} ${gi.undo.offline}`)
  await undoButton(page).click({ force: true })
  await page.waitForTimeout(300)
  expect(undo.calls).toHaveLength(0)
  await context.setOffline(false)
  await context.close()
})

test('hết hạn khi trang ẩn: giờ đã quá hạn mà hẹn giờ chưa chạy, trang có focus lại thì "Hoàn tác" mất, "Lượt xe tiếp theo" quay lại', async ({
  browser,
}) => {
  const { context, page, undo } = await openG3(browser)
  const now = await page.evaluate<number>('Date.now()')
  // Đổi giờ mà không chạy hẹn giờ (như máy khóa màn hình).
  await page.clock.setSystemTime(new Date(now + 60_000))
  await expect(undoButton(page)).toBeVisible()
  await page.evaluate("window.dispatchEvent(new Event('focus'))")
  await expect(undoButton(page)).toHaveCount(0)
  await expect(nextButton(page)).toHaveText(gi.result.next)
  expect(undo.calls).toHaveLength(0)
  await context.close()
})

test('hết hạn mà hẹn giờ chưa chạy: bấm "Hoàn tác" không gửi, "Lượt xe tiếp theo" quay lại', async ({ browser }) => {
  const { context, page, undo } = await openG3(browser)
  await page.clock.runFor(COOLDOWN_MS)
  const now = await page.evaluate<number>('Date.now()')
  await page.clock.setSystemTime(new Date(now + 60_000))
  await undoButton(page).click()
  await expect(undoButton(page)).toHaveCount(0)
  await expect(nextButton(page)).toBeVisible()
  expect(undo.calls).toHaveLength(0)
  await context.close()
})

for (const viewport of FIELD_SIZES) {
  test(`hoàn tác ${viewport.width}×${viewport.height}: nút "Hoàn tác" không tràn, cùng kích thước nút chính, không cuộn ngang`, async ({
    browser,
  }) => {
    const { context, page, before } = await openG3(browser, undefined, viewport)
    await expect(undoButton(page)).toBeVisible()
    await undoButton(page).scrollIntoViewIfNeeded()
    await expect(undoButton(page)).toBeInViewport()
    const shown = await box(undoButton(page))
    expect([shown.width, shown.height]).toEqual([before.width, before.height])
    expect(await horizontalOverflow(page)).toBe(0)
    await context.close()
  })
}

test('hoàn tác máy tính 1440×900: "Hoàn tác" trong hàng nút của trang, cùng chiều cao nút chính, không cuộn ngang', async ({
  browser,
}) => {
  const { context, page, before } = await openG3(browser, undefined, DESKTOP)
  await expect(undoButton(page)).toHaveText(gi.undo.action)
  await expect(undoHint(page)).toHaveText(fill(gi.undo.hint, { code: MOCK_CODE }))
  expect((await box(undoButton(page))).height).toBe(before.height)
  expect(await horizontalOverflow(page)).toBe(0)
  await context.close()
})
