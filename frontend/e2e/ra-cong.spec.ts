import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request, type Route } from '@playwright/test'

import type { GateOutResultOut, GateOutStatusOut, GatePhotoOut, GatePlateCheckOut, LaneAttemptOut } from '../src/client/types.gen.ts'
import { selectGateLane } from './gate-lane.ts'
import { reasonChoice } from './reason.ts'

// I/O Matrix story 5.8 phần B: G4 · Ra cổng (/ra-cong) của GATE trên điện thoại ở làn OUT. Mọi API của G4
// là API giả bằng page.route cho lượt `LX-990512` (GET/POST …/gate-out, POST …/gate-out/hold, danh sách/tải
// ảnh, file ảnh, "Xe đang chờ"); GET /api/me và /api/meta thật. Phiên GATE `e2e-vao-thang` chọn làn OUT-1
// qua API (e2e/gate-lane.ts; chỉ ghi session).
//
// - Lấy hàng đủ điều kiện: hồ sơ ("Gate-in 09:38 · làn IN 3", "Đủ điều kiện giao", lệnh "Xong"), ba chip
//   "Khớp", ảnh, xác nhận → "Đã gate-out · LX-990512 · 10:52", "Thời gian trong cảng: 1 giờ 14 phút".
// - Hạ hàng: bước Đối chiếu chỉ biển số; body không số container, seal.
// - Lệnh chưa xong: dải cảnh báo câu máy chủ, nút chính aria-disabled, "Cho xe chờ" gọi hold → về tra mã.
// - Ảnh không có biển số: chặn ở bước Ảnh, "Vẫn cho qua" kèm lý do; 409 PLATE_NOT_VERIFIED về bước Ảnh.
// - Bị giữ: dải chặn, "Mở container" mở G5.
// - Chưa gate-in (409): câu máy chủ, "Lượt xe tiếp theo", "Đổi làn".
// - Lệch biển số: chip lệch, "Tiếp tục" aria-disabled; 409 GATE_OUT_MISMATCH của máy chủ → lỗi tại ô.
// - "Xe đang chờ": dòng RESOLVED làn OUT "Đã gate-out"; dòng chờ lệnh có "Lệnh lấy ra L-…", "Mở lượt" mở
//   ở G4.
// - Làn IN mở /ra-cong: dải "Chọn làn OUT…" kèm "Đổi làn".
// - 320/390px: không cuộn ngang.
//
// Chạy nối tiếp; GATE đăng nhập một lần (`sessionOf`). Chữ giao diện đọc từ file dịch.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { screens: LabelMap; fieldMenu: { nav: string } }
  gateLane: { change: string }
  gatePhotos: { capture: string; captureMore: string; listLabel: string; plate: LabelMap }
  reasonField: { presets: Record<string, string[]> }
  gateIn: {
    steps: LabelMap & { position: string }
    check: { continue: string; match: string }
    photos: { continue: string }
    confirm: { photoCount: string; retry: string }
    code: { submit: string }
    lookup: { actions: LabelMap }
    mismatch: LabelMap
    held: LabelMap
    waitingList: LabelMap
    attemptKinds: LabelMap
    result: { next: string }
  }
  gateOut: {
    stepsLabel: string
    wrongLane: string
    profile: LabelMap
    check: LabelMap
    blocker: LabelMap
    confirm: LabelMap
    result: LabelMap
    dwell: LabelMap
    waitingList: LabelMap
  }
}
const gi = common.gateIn
const go = common.gateOut
const screens = common.shell.screens

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const PHONE = { width: 390, height: 844 }
const NARROW = { width: 320, height: 640 }
const GATE_USER = 'e2e-vao-thang'

/** Ảnh PNG 1×1 hợp lệ. */
const PNG = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64',
)

let savedCookies: Awaited<ReturnType<BrowserContext['storageState']>>['cookies'] | null = null

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

/** Phiên GATE đã chọn làn OUT-1 (đăng nhập một lần cho cả file). */
async function sessionOf(browser: Browser) {
  if (savedCookies) return savedCookies
  const context = await browser.newContext({ viewport: PHONE })
  const page = await context.newPage()
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(GATE_USER)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page).toHaveURL(/\/chon-lan$/)
  await selectGateLane(context, 'OUT-1')
  savedCookies = (await context.storageState()).cookies
  await context.close()
  return savedCookies
}

/** Camera giả mở được (Chromium headless không có camera). Chuỗi: tsconfig.node của e2e không có kiểu DOM. */
const CAMERA_SCRIPT = `HTMLInputElement.prototype.capture ??= ''
Object.defineProperty(navigator, 'mediaDevices', {
  configurable: true,
  value: { getUserMedia: async function () { return { getTracks: function () { return [] } } } },
})`

async function openGate(browser: Browser, viewport = PHONE) {
  const cookies = await sessionOf(browser)
  const context = await browser.newContext({ viewport, storageState: { cookies, origins: [] } })
  await context.addInitScript(CAMERA_SCRIPT)
  return { context, page: await context.newPage() }
}

// ---------------------------------------------------------------------------------------
// Màn, thao tác
// ---------------------------------------------------------------------------------------

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const stepHeading = (page: Page) => page.locator('[data-slot=step-heading]')
const position = (n: number) => fill(gi.steps.position, { n, total: 4, label: gi.steps[['code', 'check', 'photos', 'confirm'][n - 1]] })
const codeInput = (page: Page) => page.locator('#g4-ma-luot')
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
const blockerBanner = (page: Page) => page.locator('[data-slot=gate-out-blocker]')

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

/** Bước 1: gõ phần số của mã lượt rồi Enter. */
async function lookUp(page: Page, code: string, next = 2) {
  await expect(stepHeading(page)).toHaveText(position(1))
  await codeInput(page).fill(code.replace(/^LX-/, ''))
  await codeInput(page).press('Enter')
  await expect(stepHeading(page)).toHaveText(position(next))
}

/** Bước 3: chụp một ảnh rồi "Tiếp tục". */
async function takePhoto(page: Page) {
  await expect(stepHeading(page)).toHaveText(position(3))
  const chooser = page.waitForEvent('filechooser')
  await button(page, common.gatePhotos.capture).click()
  await (await chooser).setFiles({ name: 'anh.png', mimeType: 'image/png', buffer: PNG })
  await expect(page.getByRole('list', { name: common.gatePhotos.listLabel }).getByRole('img')).toHaveCount(1)
  await button(page, gi.photos.continue).click()
  await expect(stepHeading(page)).toHaveText(position(4))
}

// ---------------------------------------------------------------------------------------
// API giả của lượt LX-990512
// ---------------------------------------------------------------------------------------

const CODE = 'LX-990512'
const CONTAINER = 'MINU2045180'
const PLATE = '51C-123.45'
const SEAL = 'VN 88421'

function statusJson(extra: Partial<GateOutStatusOut> = {}): GateOutStatusOut {
  return {
    code: CODE,
    status: 'GATED_IN',
    kind: 'IMPORT_PICKUP',
    container_number: CONTAINER,
    container_number_display: 'MINU 204518 0',
    expected_seal: SEAL,
    plate_no_in: PLATE,
    // 09:38 giờ Việt Nam.
    gated_in_at: '2026-12-05T02:38:00Z',
    lane_in: 'IN-3',
    gated_out_at: null,
    lane_out: null,
    deliver_ok: true,
    deliver_reasons: [],
    order_code: 'L-1302',
    order_done: true,
    blocker: null,
    ...extra,
  }
}

const DROP_STATUS = statusJson({ kind: 'EXPORT_DROP', expected_seal: '', order_code: null, order_done: null })

/** Kết quả xác nhận: ra cổng 10:52 giờ Việt Nam (vào 09:38: 1 giờ 14 phút). */
function resultJson(extra: Partial<GateOutResultOut> = {}): GateOutResultOut {
  return {
    code: CODE,
    status: 'GATED_OUT',
    kind: 'IMPORT_PICKUP',
    gated_in_at: '2026-12-05T02:38:00Z',
    gated_out_at: '2026-12-05T03:52:00Z',
    lane_out: 'OUT-1',
    ...extra,
  }
}

function attemptJson(extra: Partial<LaneAttemptOut>): LaneAttemptOut {
  return {
    id: 901,
    kind: 'PICKUP_NOT_DONE',
    status: 'OPEN',
    lane: 'OUT-1',
    lane_direction: 'OUT',
    lane_label: 'Làn OUT 1',
    created_at: '2026-12-05T03:40:00Z',
    closed_at: null,
    truck_visit_code: CODE,
    container_number: CONTAINER,
    container_number_display: 'MINU 204518 0',
    order_code: 'L-1302',
    ...extra,
  }
}

interface GateOutMock {
  /** Trả lời GET …/gate-out. */
  onStatus: (route: Route) => Promise<void>
  statusGets: number
  confirms: Request[]
  onConfirm: (route: Route, call: number) => Promise<void>
  holds: Request[]
  onHold: (route: Route) => Promise<void>
  waiting: LaneAttemptOut[]
  waitingGets: number
  photos: GatePhotoOut[]
  nextPhotoId: number
  /** Kết quả so biển số trên ảnh (mặc định: khớp). */
  plate: () => GatePlateCheckOut
}

async function mockGateOut(page: Page, init: Partial<GateOutMock> = {}): Promise<GateOutMock> {
  const mock: GateOutMock = {
    onStatus: (route) => route.fulfill({ json: statusJson() }),
    statusGets: 0,
    confirms: [],
    onConfirm: (route) => route.fulfill({ json: resultJson() }),
    holds: [],
    onHold: (route) => route.fulfill({ json: { code: CODE, kind: 'PICKUP_NOT_DONE', lane: 'OUT-1' } }),
    waiting: [],
    waitingGets: 0,
    photos: [],
    nextPhotoId: 701,
    plate: () => ({ status: 'MATCH', message: null }),
    ...init,
  }
  await page.route(
    (url) => url.pathname === '/api/gate/lane-attempts/waiting',
    (route) => {
      mock.waitingGets += 1
      return route.fulfill({ json: { items: mock.waiting } })
    },
  )
  await page.route(
    (url) => url.pathname === `/api/gate/truck-visits/${CODE}/gate-out/hold`,
    (route) => {
      mock.holds.push(route.request())
      return mock.onHold(route)
    },
  )
  await page.route(
    (url) => url.pathname === `/api/gate/truck-visits/${CODE}/gate-out`,
    (route) => {
      const request = route.request()
      if (request.method() === 'GET') {
        mock.statusGets += 1
        return mock.onStatus(route)
      }
      mock.confirms.push(request)
      return mock.onConfirm(route, mock.confirms.length - 1)
    },
  )
  await page.route(
    (url) => url.pathname === `/api/gate/truck-visits/${CODE}/photos`,
    (route) => {
      if (route.request().method() === 'GET') return route.fulfill({ json: { items: mock.photos } })
      const photo: GatePhotoOut = {
        id: mock.nextPhotoId,
        truck_visit_code: CODE,
        captured_at: new Date().toISOString(),
        confirmed: false,
        width: 1,
        height: 1,
        size_bytes: PNG.length,
        source: 'CAMERA',
      }
      mock.nextPhotoId += 1
      mock.photos.push(photo)
      return route.fulfill({ status: 201, json: photo })
    },
  )
  await page.route(
    (url) => url.pathname === `/api/gate/truck-visits/${CODE}/plate-check`,
    (route) => route.fulfill({ json: mock.plate() }),
  )
  await page.route(
    (url) => /^\/api\/gate\/photos\/\d+\/file$/.test(url.pathname),
    (route) => route.fulfill({ contentType: 'image/png', body: PNG }),
  )
  return mock
}

async function openG4(browser: Browser, init: Partial<GateOutMock> = {}, viewport = PHONE) {
  const opened = await openGate(browser, viewport)
  const mock = await mockGateOut(opened.page, init)
  await opened.page.goto('/ra-cong')
  await expect(heading(opened.page)).toHaveText(screens['ra-cong'])
  return { ...opened, mock }
}

// ---------------------------------------------------------------------------------------
// Test
// ---------------------------------------------------------------------------------------

test('lấy hàng đủ điều kiện: hồ sơ, ba chip "Khớp", ảnh, xác nhận → "Đã gate-out · LX-990512 · 10:52" và thời gian trong cảng', async ({
  browser,
}) => {
  const { context, page, mock } = await openG4(browser)
  // Làn OUT: mục đầu của header là "Ra cổng", không có "Vào cổng".
  const nav = page.getByRole('navigation', { name: common.shell.fieldMenu.nav })
  await expect(nav.getByRole('link').first()).toContainText(screens['ra-cong'])
  await expect(nav.getByRole('link', { name: screens['vao-cong'], exact: true })).toHaveCount(0)

  await lookUp(page, CODE)
  const profile = page.locator('[data-slot=profile]')
  await expect(profile.locator('[data-slot=profile-container]')).toHaveText('MINU 204518 0')
  await expect(profile.locator('[data-slot=profile-plate]')).toHaveText(PLATE)
  await expect(profile.locator('[data-slot=profile-gated-in]')).toHaveText('Gate-in 09:38 · làn IN 3')
  await expect(profile.locator('[data-slot=deliver-chip]')).toHaveText(go.profile.deliverOk)
  await expect(profile.locator('[data-slot=profile-order]')).toHaveText(fill(go.profile.orderDone, { order: 'L-1302' }))
  await expect(blockerBanner(page)).toHaveCount(0)

  await page.locator('#g4-bien-so').fill('51c 12345')
  await page.locator('#g4-container').fill(CONTAINER)
  await page.locator('#g4-seal').fill('VN')
  await page.locator('#g4-seal-so').fill('88421')
  await expect(page.locator('#g4-seal-so')).toHaveAttribute('inputmode', 'numeric')
  await expect(page.locator('[data-slot=match-plate]')).toHaveText(gi.check.match)
  await expect(page.locator('[data-slot=match-container]')).toHaveText(gi.check.match)
  await expect(page.locator('[data-slot=match-seal]')).toHaveText(gi.check.match)
  await button(page, gi.check.continue).click()

  await takePhoto(page)
  const summary = page.locator('[data-slot=summary]')
  await expect(summary).toContainText(CODE)
  await expect(summary).toContainText('MINU 204518 0')
  await expect(summary).toContainText(SEAL)
  await expect(summary).toContainText(fill(gi.confirm.photoCount, { count: 1 }))

  await button(page, go.confirm.submit).click()
  const success = page.locator('[data-slot=gate-out-success]')
  await expect(success).toContainText(fill(go.result.title, { code: CODE, time: '10:52' }))
  await expect(success.locator('[data-slot=dwell]')).toHaveText(
    fill(go.result.dwell, { duration: fill(go.dwell.hours, { h: 1, m: 14 }) }),
  )
  await expect(success).toBeFocused()

  expect(mock.confirms).toHaveLength(1)
  const request = mock.confirms[0]
  expect(request.headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/)
  expect(request.postDataJSON()).toEqual({ plate_no: '51C 12345', photo_ids: [701], container_number: CONTAINER, seal_no: SEAL })

  // "Lượt xe tiếp theo": về bước 1, ô mã lượt trống và nhận focus.
  await button(page, gi.result.next).click()
  await expect(stepHeading(page)).toHaveText(position(1))
  await expect(codeInput(page)).toHaveValue('')
  await expect(codeInput(page)).toBeFocused()
  await context.close()
})

test('hạ hàng: bước Đối chiếu chỉ biển số; body không có số container, seal', async ({ browser }) => {
  const { context, page, mock } = await openG4(browser, {
    onStatus: (route) => route.fulfill({ json: DROP_STATUS }),
    onConfirm: (route) => route.fulfill({ json: resultJson({ kind: 'EXPORT_DROP' }) }),
  })
  await lookUp(page, CODE)
  await expect(page.locator('#g4-container')).toHaveCount(0)
  await expect(page.locator('#g4-seal')).toHaveCount(0)
  await expect(page.locator('[data-slot=deliver-chip]')).toHaveCount(0)
  await expect(page.locator('[data-slot=profile-order]')).toHaveCount(0)
  await page.locator('#g4-bien-so').fill(PLATE)
  await expect(page.locator('[data-slot=match-plate]')).toHaveText(gi.check.match)
  await button(page, gi.check.continue).click()
  await takePhoto(page)
  await button(page, go.confirm.submit).click()
  await expect(page.locator('[data-slot=gate-out-success]')).toBeVisible()
  expect(mock.confirms[0].postDataJSON()).toEqual({ plate_no: PLATE, photo_ids: [701] })
  await context.close()
})

test('ảnh không có biển số: chưa "Tiếp tục" được; cho qua kèm lý do thì lý do hiện ở Xác nhận và gửi kèm; máy chủ từ chối thì về bước Ảnh', async ({
  browser,
}) => {
  const message = 'Không thấy biển số xe trong ảnh. Chụp lại đầu xe, rõ biển số, hoặc chọn lý do để cho qua.'
  const { context, page, mock } = await openG4(browser, {
    onStatus: (route) => route.fulfill({ json: DROP_STATUS }),
    plate: () => ({ status: 'NOT_FOUND', message }),
    onConfirm: (route, call) =>
      call === 0
        ? route.fulfill({ status: 409, json: { code: 'PLATE_NOT_VERIFIED', message, fields: {} } })
        : route.fulfill({ json: resultJson({ kind: 'EXPORT_DROP' }) }),
  })
  const reason = common.reasonField.presets.plateOverride[1]
  await lookUp(page, CODE)
  await page.locator('#g4-bien-so').fill(PLATE)
  await button(page, gi.check.continue).click()
  await expect(stepHeading(page)).toHaveText(position(3))
  const chooser = page.waitForEvent('filechooser')
  await button(page, common.gatePhotos.capture).click()
  await (await chooser).setFiles({ name: 'anh.png', mimeType: 'image/png', buffer: PNG })
  const refused = page.locator('[data-slot=plate-refused]')
  await expect(refused).toContainText(message)
  const next = button(page, gi.photos.continue)
  await expect(next).toHaveAttribute('aria-disabled', 'true')

  await refused.getByRole('button', { name: common.gatePhotos.plate.allow, exact: true }).click()
  const form = page.getByRole('form', { name: common.gatePhotos.plate.formLabel })
  await reasonChoice(form).selectOption({ label: reason })
  await form.getByRole('button', { name: common.gatePhotos.plate.confirm, exact: true }).click()
  await next.click()
  const line = page.locator('[data-slot=plate-override-line]')
  await expect(line).toHaveText(fill(common.gatePhotos.plate.allowed, { reason }))
  await button(page, go.confirm.submit).click()
  await expect(stepHeading(page)).toHaveText(position(3))
  await next.click()
  await button(page, go.confirm.submit).click()
  await expect(page.locator('[data-slot=gate-out-success]')).toBeVisible()
  expect(mock.confirms.map((request) => request.postDataJSON())).toEqual(
    Array(2).fill({ plate_no: PLATE, photo_ids: [701], plate_override_reason: reason }),
  )
  // Hai lần gửi là hai yêu cầu khác nhau.
  const keys = mock.confirms.map((request) => request.headers()['idempotency-key'])
  expect(keys[0]).not.toBe(keys[1])
  await context.close()
})

test('lệnh lấy ra chưa xong: dải cảnh báo câu máy chủ, "Tiếp tục" aria-disabled; "Cho xe chờ" gọi hold → về tra mã, dải info', async ({
  browser,
}) => {
  const message = 'Lệnh lấy ra L-1302 chưa xong. Container chưa được đặt lên xe.'
  const { context, page, mock } = await openG4(browser, {
    onStatus: (route) =>
      route.fulfill({ json: statusJson({ order_done: false, blocker: { code: 'PICKUP_NOT_DONE', message } }) }),
  })
  await lookUp(page, CODE)
  const banner = blockerBanner(page)
  await expect(banner).toHaveAttribute('data-variant', 'warning')
  await expect(banner).toContainText(message)
  await expect(page.locator('[data-slot=profile-order]')).toHaveText(fill(go.profile.orderNotDone, { order: 'L-1302' }))
  const next = button(page, gi.check.continue)
  await expect(next).toHaveAttribute('aria-disabled', 'true')
  await expect(next).toHaveAccessibleDescription(go.blocker.pickupBlocked)
  await expect(banner.getByRole('button', { name: gi.lookup.actions.next, exact: true })).toBeVisible()

  const waitingBefore = mock.waitingGets
  await banner.getByRole('button', { name: gi.held.wait, exact: true }).click()
  await expect(stepHeading(page)).toHaveText(position(1))
  await expect(page.locator('[data-slot=held-at-lane]')).toHaveText(fill(gi.mismatch.held, { code: CODE }))
  expect(mock.holds).toHaveLength(1)
  expect(mock.holds[0].headers()['idempotency-key']).toMatch(/^[0-9a-f-]{36}$/)
  await expect.poll(() => mock.waitingGets).toBeGreaterThan(waitingBefore)
  expect(mock.confirms).toHaveLength(0)
  await context.close()
})

test('"Cho xe chờ" khi không còn gì chặn (409 NO_MISMATCH): dải info câu máy chủ, đọc lại hồ sơ', async ({ browser }) => {
  const message = 'Lệnh lấy ra L-1302 chưa xong. Container chưa được đặt lên xe.'
  const NO_MISMATCH = { code: 'NO_MISMATCH', message: 'Không có gì chặn gate-out. Xác nhận gate-out.', fields: {} }
  // Lần GET đầu (tra mã) còn điều chặn; lần đọc lại sau 409 NO_MISMATCH thì lệnh đã xong.
  let statusCalls = 0
  const { context, page } = await openG4(browser, {
    onStatus: (route) => {
      statusCalls += 1
      return route.fulfill({
        json: statusCalls === 1 ? statusJson({ order_done: false, blocker: { code: 'PICKUP_NOT_DONE', message } }) : statusJson(),
      })
    },
    onHold: (route) => route.fulfill({ status: 409, json: NO_MISMATCH }),
  })
  await lookUp(page, CODE)
  await blockerBanner(page).getByRole('button', { name: gi.held.wait, exact: true }).click()
  await expect(page.locator('[data-slot=gate-out-notice]')).toHaveText(NO_MISMATCH.message)
  await expect(blockerBanner(page)).toHaveCount(0)
  await expect(page.locator('[data-slot=profile-order]')).toHaveText(fill(go.profile.orderDone, { order: 'L-1302' }))
  // Không còn điều chặn: "Tiếp tục" chỉ còn chờ các ô đối chiếu (chưa nhập), không còn lý do của dải chặn.
  await expect(page.locator('[data-slot=step-blocked]')).toHaveText(go.check.blocked)
  expect(statusCalls).toBe(2)
  await context.close()
})

test('bị giữ: dải chặn câu máy chủ; "Mở container" mở G5', async ({ browser }) => {
  const message = 'Bị giữ · Container còn cảnh báo mở: Sai seal. Chưa gate-out được.'
  const { context, page } = await openG4(browser, {
    onStatus: (route) =>
      route.fulfill({
        json: statusJson({
          deliver_ok: false,
          deliver_reasons: ['Container còn cảnh báo mở: Sai seal.'],
          blocker: { code: 'CONTAINER_HELD', message },
        }),
      }),
  })
  await lookUp(page, CODE)
  const banner = blockerBanner(page)
  await expect(banner).toHaveAttribute('data-variant', 'blocked')
  await expect(banner).toContainText(message)
  await expect(page.locator('[data-slot=deliver-chip]')).toHaveText(go.profile.held)
  await expect(page.locator('[data-slot=deliver-reasons]')).toHaveText('Container còn cảnh báo mở: Sai seal.')
  await expect(button(page, gi.check.continue)).toHaveAttribute('aria-disabled', 'true')
  await banner.getByRole('button', { name: gi.held.openContainer, exact: true }).click()
  await expect(page).toHaveURL(new RegExp(`/tra-cuu-container/${CONTAINER}$`))
  await context.close()
})

test('409 CONTAINER_HELD lúc xác nhận: dải chặn câu máy chủ, nút xác nhận aria-disabled', async ({ browser }) => {
  const HELD = { code: 'CONTAINER_HELD', message: 'Bị giữ · Container còn cảnh báo mở: Sai seal. Chưa gate-out được.', fields: {} }
  const { context, page, mock } = await openG4(browser, {
    onStatus: (route) => route.fulfill({ json: DROP_STATUS }),
    onConfirm: (route) => route.fulfill({ status: 409, json: HELD }),
  })
  await lookUp(page, CODE)
  await page.locator('#g4-bien-so').fill(PLATE)
  await button(page, gi.check.continue).click()
  await takePhoto(page)
  await button(page, go.confirm.submit).click()
  await expect(blockerBanner(page)).toContainText(HELD.message)
  await expect(page.locator('[data-slot=confirm-error]')).toHaveCount(0)
  await expect(button(page, go.confirm.submit)).toHaveAttribute('aria-disabled', 'true')
  await button(page, go.confirm.submit).click({ force: true })
  expect(mock.confirms).toHaveLength(1)
  await context.close()
})

/** Hạ hàng: tra mã, biển số, một ảnh, tới bước Xác nhận. */
async function dropToConfirm(page: Page) {
  await lookUp(page, CODE)
  await page.locator('#g4-bien-so').fill(PLATE)
  await button(page, gi.check.continue).click()
  await takePhoto(page)
}

test('tải lại trang ở bước Xác nhận: cùng bước, tóm tắt và số ảnh giữ nguyên, tra lại lượt một lần, chưa gửi', async ({ browser }) => {
  const { context, page, mock } = await openG4(browser, { onStatus: (route) => route.fulfill({ json: DROP_STATUS }) })
  await dropToConfirm(page)
  const summary = page.locator('[data-slot=summary]')
  await expect(summary).toContainText(CODE)
  const statusBefore = mock.statusGets

  await page.reload()
  await expect(stepHeading(page)).toHaveText(position(4))
  await expect(summary).toContainText(CODE)
  await expect(summary).toContainText('MINU 204518 0')
  await expect(summary).toContainText(PLATE)
  await expect(summary).toContainText(fill(gi.confirm.photoCount, { count: 1 }))
  await expect.poll(() => mock.statusGets).toBe(statusBefore + 1)
  expect(mock.confirms).toHaveLength(0)
  await context.close()
})

test('lỗi mạng khi xác nhận: dải "Chưa gửi được…" kèm "Thử lại" gửi lại cùng Idempotency-Key; xong thì thành công', async ({ browser }) => {
  const { context, page, mock } = await openG4(browser, {
    onStatus: (route) => route.fulfill({ json: DROP_STATUS }),
    onConfirm: (route, call) =>
      call === 0 ? route.abort('internetdisconnected') : route.fulfill({ json: resultJson({ kind: 'EXPORT_DROP' }) }),
  })
  await dropToConfirm(page)
  await button(page, go.confirm.submit).click()

  const error = page.locator('[data-slot=confirm-error]')
  await expect(error).toContainText(go.confirm.networkError)
  await expect(error).toBeFocused()
  await error.getByRole('button', { name: gi.confirm.retry, exact: true }).click()

  await expect(page.locator('[data-slot=gate-out-success]')).toBeVisible()
  expect(mock.confirms).toHaveLength(2)
  const keys = mock.confirms.map((request) => request.headers()['idempotency-key'])
  expect(keys[0]).toMatch(/^[0-9a-f-]{36}$/)
  expect(keys[1]).toBe(keys[0])
  await context.close()
})

test('422 PHOTO_REQUIRED: về bước Ảnh với câu máy chủ; chụp thêm ảnh thì dải lỗi bỏ', async ({ browser }) => {
  const PHOTO_REQUIRED = {
    code: 'PHOTO_REQUIRED',
    message: 'Cần ít nhất một ảnh mới chụp ở làn OUT của chính lượt này (ảnh gate-in không tính).',
    fields: {},
  }
  const { context, page, mock } = await openG4(browser, {
    onStatus: (route) => route.fulfill({ json: DROP_STATUS }),
    onConfirm: (route) => route.fulfill({ status: 422, json: PHOTO_REQUIRED }),
  })
  await dropToConfirm(page)
  await button(page, go.confirm.submit).click()
  await expect(stepHeading(page)).toHaveText(position(3))
  const error = page.locator('[data-slot=confirm-error]')
  await expect(error).toContainText(PHOTO_REQUIRED.message)

  const chooser = page.waitForEvent('filechooser')
  await button(page, common.gatePhotos.captureMore).click()
  await (await chooser).setFiles({ name: 'anh-2.png', mimeType: 'image/png', buffer: PNG })
  await expect(page.getByRole('list', { name: common.gatePhotos.listLabel }).getByRole('img')).toHaveCount(2)
  await expect(error).toHaveCount(0)
  expect(mock.confirms).toHaveLength(1)
  await context.close()
})

test('chưa gate-in (409 TRUCK_VISIT_NOT_OPEN): câu máy chủ, "Lượt xe tiếp theo" và "Đổi làn"', async ({ browser }) => {
  const NOT_OPEN = { code: 'TRUCK_VISIT_NOT_OPEN', message: `${CODE} chưa gate-in. Xe cần vào làn IN trước.`, fields: {} }
  const { context, page } = await openG4(browser, {
    onStatus: (route) => route.fulfill({ status: 409, json: NOT_OPEN }),
  })
  await lookUp(page, CODE, 1)
  const banner = page.locator('[data-slot=visit-problem]')
  await expect(banner).toContainText(NOT_OPEN.message)
  await expect(button(page, gi.code.submit)).toHaveAttribute('aria-disabled', 'true')
  await expect(banner.getByRole('button', { name: gi.lookup.actions.next, exact: true })).toBeVisible()
  await banner.getByRole('button', { name: common.gateLane.change, exact: true }).click()
  await expect(page).toHaveURL(/\/chon-lan$/)
  await context.close()
})

test('lượt đã gate-out (200 GATED_OUT): "… đã gate-out lúc 10:52."', async ({ browser }) => {
  const { context, page } = await openG4(browser, {
    onStatus: (route) => route.fulfill({ json: statusJson({ status: 'GATED_OUT', gated_out_at: '2026-12-05T03:52:00Z', lane_out: 'OUT-1' }) }),
  })
  await lookUp(page, CODE, 1)
  await expect(page.locator('[data-slot=visit-problem]')).toContainText(`${CODE} đã gate-out lúc 10:52.`)
  await context.close()
})

test('lệch biển số: chip lệch, "Tiếp tục" aria-disabled; 409 GATE_OUT_MISMATCH của máy chủ → lỗi tại ô ở bước Đối chiếu', async ({
  browser,
}) => {
  const MISMATCH = {
    code: 'GATE_OUT_MISMATCH',
    message: 'Biển số không khớp lượt xe. Kiểm tra lại.',
    fields: { plate_no: ['Khác biển số lúc gate-in.'] },
  }
  const { context, page, mock } = await openG4(browser, {
    onStatus: (route) => route.fulfill({ json: DROP_STATUS }),
    onConfirm: (route) => route.fulfill({ status: 409, json: MISMATCH }),
  })
  await lookUp(page, CODE)
  await page.locator('#g4-bien-so').fill('51C-999.99')
  await expect(page.locator('[data-slot=mismatch-plate]')).toHaveText(go.check.plateMismatch)
  const next = button(page, gi.check.continue)
  await expect(next).toHaveAttribute('aria-disabled', 'true')
  await expect(next).toHaveAccessibleDescription(go.check.mismatchBlockedDrop)
  await next.click({ force: true })
  await expect(stepHeading(page)).toHaveText(position(2))

  // Máy chủ vẫn báo lệch (vd. hồ sơ vừa đổi): về Đối chiếu, câu của trường dưới ô.
  await page.locator('#g4-bien-so').fill(PLATE)
  await next.click()
  await takePhoto(page)
  await button(page, go.confirm.submit).click()
  await expect(stepHeading(page)).toHaveText(position(2))
  await expect(page.locator('[data-slot=confirm-error]')).toContainText(MISMATCH.message)
  await expect(page.getByText(MISMATCH.fields.plate_no[0], { exact: true })).toBeVisible()
  await expect(page.locator('#g4-bien-so')).toHaveValue(PLATE)
  expect(mock.confirms).toHaveLength(1)
  await context.close()
})

test('"Xe đang chờ" làn OUT: dòng RESOLVED "Đã gate-out" không nút; dòng chờ lệnh có "Lệnh lấy ra L-1302", "Mở lượt" mở ở G4', async ({
  browser,
}) => {
  const { context, page, mock } = await openG4(browser, {
    waiting: [
      attemptJson({ id: 902, status: 'RESOLVED', truck_visit_code: 'LX-990777', closed_at: '2026-12-05T03:50:00Z' }),
      attemptJson({ id: 901 }),
    ],
  })
  const rows = page.locator('[data-slot=waiting-row]')
  const resolved = rows.filter({ has: page.locator('[data-slot=waiting-code]', { hasText: 'LX-990777' }) })
  await expect(resolved.locator('[data-slot=waiting-kind]')).toHaveText(go.waitingList.resolved)
  await expect(resolved.getByRole('button')).toHaveCount(0)

  const open = rows.filter({ has: page.locator('[data-slot=waiting-code]', { hasText: CODE }) })
  await expect(open.locator('[data-slot=waiting-kind]')).toHaveText(gi.attemptKinds.PICKUP_NOT_DONE)
  await expect(open.locator('[data-slot=waiting-order]')).toHaveText(fill(gi.waitingList.order, { order: 'L-1302' }))
  await expect(page.locator('[data-slot=waiting-heading]')).toHaveText(fill(gi.waitingList.heading, { count: 1 }))

  await open.getByRole('button', { name: gi.waitingList.open, exact: true }).click()
  await expect(stepHeading(page)).toHaveText(position(2))
  await expect(codeInput(page)).toHaveCount(0)
  expect(mock.statusGets).toBe(1)
  await context.close()
})

test('làn IN mở /ra-cong: chỉ dải "Chọn làn OUT…" kèm "Đổi làn", không có trình 4 bước', async ({ browser }) => {
  const { context, page } = await openGate(browser)
  await page.route(
    (url) => url.pathname === '/api/me',
    async (route) => {
      // Trang hủy yêu cầu giữa chừng (đổi trang, đóng context) thì bỏ qua lỗi trả lời.
      try {
        const response = await route.fetch()
        const json = (await response.json()) as Record<string, unknown>
        await route.fulfill({ response, json: { ...json, lane: { code: 'IN-1', direction: 'IN', label: 'Làn IN 1' } } })
      } catch {
        // Yêu cầu đã bị hủy.
      }
    },
  )
  await page.goto('/ra-cong')
  await expect(heading(page)).toHaveText(screens['ra-cong'])
  const banner = page.locator('[data-slot=wrong-lane]')
  await expect(banner).toContainText(go.wrongLane)
  await expect(page.locator('[data-slot=step-indicator]')).toHaveCount(0)
  await expect(codeInput(page)).toHaveCount(0)
  const nav = page.getByRole('navigation', { name: common.shell.fieldMenu.nav })
  await expect(nav.getByRole('link', { name: screens['ra-cong'], exact: true })).toHaveCount(0)
  await banner.getByRole('button', { name: common.gateLane.change, exact: true }).click()
  await expect(page).toHaveURL(/\/chon-lan$/)
  await context.close()
})

test('320 và 390px: không cuộn ngang ở bước Mã lượt, bước Đối chiếu có dải chặn, và dải thành công', async ({ browser }) => {
  const message = 'Bị giữ · Container còn cảnh báo mở: Sai seal. Chưa gate-out được.'
  for (const viewport of [NARROW, PHONE]) {
    const { context, page } = await openG4(
      browser,
      {
        onStatus: (route) => route.fulfill({ json: statusJson({ deliver_ok: false, blocker: { code: 'CONTAINER_HELD', message } }) }),
        waiting: [attemptJson({ id: 901 })],
      },
      viewport,
    )
    await expect(page.locator('[data-slot=waiting-row]')).toHaveCount(1)
    expect(await horizontalOverflow(page), `${viewport.width}px bước Mã lượt`).toBeLessThanOrEqual(0)
    await lookUp(page, CODE)
    await expect(blockerBanner(page)).toBeVisible()
    expect(await horizontalOverflow(page), `${viewport.width}px bước Đối chiếu`).toBeLessThanOrEqual(0)
    await context.close()

    const drop = await openG4(
      browser,
      {
        onStatus: (route) => route.fulfill({ json: DROP_STATUS }),
        onConfirm: (route) => route.fulfill({ json: resultJson({ kind: 'EXPORT_DROP' }) }),
      },
      viewport,
    )
    await lookUp(drop.page, CODE)
    await drop.page.locator('#g4-bien-so').fill(PLATE)
    await button(drop.page, gi.check.continue).click()
    await takePhoto(drop.page)
    await button(drop.page, go.confirm.submit).click()
    await expect(drop.page.locator('[data-slot=gate-out-success]')).toBeVisible()
    expect(await horizontalOverflow(drop.page), `${viewport.width}px thành công`).toBeLessThanOrEqual(0)
    await drop.context.close()
  }
})
