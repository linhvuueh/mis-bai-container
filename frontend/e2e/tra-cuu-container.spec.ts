import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request, type Route } from '@playwright/test'

import { selectGateLane } from './gate-lane.ts'
import { fillReason, reasonChoice, reasonText } from './reason.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 3.4 phần B: G5 · Container của GATE (/tra-cuu-container, /tra-cuu-container/<số>),
// khối "Cập nhật cờ hải quan" và "Gỡ cảnh báo" dùng chung (src/features/containers/
// container-facts-actions.tsx). Phần D7 (Điều độ/Quản trị có nút, Quản lý không) ở e2e/container.spec.ts.
//
// - Mọi dữ liệu container và mọi lần đổi cờ / gỡ cảnh báo đi qua API giả (page.route): GET
//   /api/containers/{number}, POST /api/containers/{id}/customs-status, POST
//   /api/containers/{id}/alerts/{alert_id}/resolve. Không ghi gì vào CSDL dev (ngoài phiên đăng nhập).
//   API giả giữ trạng thái: đổi cờ / gỡ cảnh báo xong thì lần đọc sau trả "Bị giữ" và lý do theo dữ
//   kiện mới (như máy chủ tính), để kiểm màn đọc lại thay vì tự tính.
// - GATE ở điện thoại 390×844 (khung hiện trường) và máy tính 1280×800 (top bar).
//
// Các test chạy nối tiếp; mỗi vai trò đăng nhập một lần (`sessionOf`). Chữ giao diện đọc từ file
// dịch; câu của máy chủ ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  reasonField: { label: string; missing: string }
  shell: { screens: LabelMap; mainNav: string; fieldMenu: { nav: string; open: string } }
  x1: { forbidden: { heading: string } }
  yardBlock: { alertKinds: LabelMap }
  containers: {
    number: { checkDigit: string; ok: string; required: string }
    stages: LabelMap
    detail: { held: string; condition: { load: string; deliver: string } }
    lookup: LabelMap
  }
  containerFacts: {
    customs: LabelMap
    alert: LabelMap
    cancel: string
    retry: string
  }
}
const screens = common.shell.screens
const lookupText = common.containers.lookup
const facts = common.containerFacts

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const PHONE = { width: 390, height: 844 }
const DESKTOP = { width: 1280, height: 800 }

type RoleKey = 'GATE' | 'CUSTOMER'
const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  // Đăng nhập ở cỡ máy tính: GATE từ 1024px vào G6 (story 3.5 phần B).
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich' },
}
const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

/** Số hợp lệ (đúng chữ số kiểm tra), cùng số sai chữ số kiểm tra, và một số hợp lệ khác. */
const NUMBER = 'TCXU0759543'
const DISPLAY = 'TCXU 075954 3'
const WRONG_CHECK_DIGIT = 'TCXU0759544'
const OTHER = 'MINU8010875'
const OTHER_DISPLAY = 'MINU 801087 5'
const VISIT_ID = 812
const OTHER_VISIT_ID = 813
const ALERT_ID = 77
const HC_ALERT_ID = 79
const OTHER_ALERT_ID = 78
const LOOKUP_PATH = `/api/containers/${NUMBER}`
const OTHER_PATH = `/api/containers/${OTHER}`
const CUSTOMS_PATH = `/api/containers/${VISIT_ID}/customs-status`
const RESOLVE_PATH = `/api/containers/${VISIT_ID}/alerts/${ALERT_ID}/resolve`

/** Câu của máy chủ (mis/containers/rules, mis/gate/rules/facts.py). */
const NOT_CLEARED_REASON = 'Chưa đủ điều kiện qua khu vực giám sát.'
const ALERT_REASON = 'Container còn cảnh báo mở: Sai seal.'
const SEAL_DETAIL = 'Seal thực tế VN 88413 khác seal khai báo VN 88412.'
const HC_DETAIL = 'HC-4: chồng quá số tầng cho phép của block.'
const ALREADY_RESOLVED = 'Cảnh báo này đã được gỡ.'
const REASON_TOO_LONG = { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { reason: ['Lý do tối đa 500 ký tự.'] } }
const STATUS_INVALID = { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { status: ['Giá trị cờ hải quan không hợp lệ.'] } }

// ---------------------------------------------------------------------------------------
// API giả có trạng thái
// ---------------------------------------------------------------------------------------

interface FakeState {
  stage: string
  customs: 'CLEARED' | 'NOT_CLEARED'
  alerts: { id: number; kind: string; detail: string }[]
}

function heldReasons(state: FakeState) {
  const reasons: { code: string; message: string }[] = []
  if (state.customs === 'NOT_CLEARED') reasons.push({ code: 'NOT_CLEARED', message: NOT_CLEARED_REASON })
  reasons.push(...state.alerts.map(() => ({ code: 'OPEN_ALERT', message: ALERT_REASON })))
  return reasons
}

function visitJson(state: FakeState, extra: Record<string, unknown> = {}) {
  const reasons = heldReasons(state)
  return {
    id: VISIT_ID,
    number: NUMBER,
    number_display: DISPLAY,
    stage: state.stage,
    kind: 'GP',
    direction: 'EXPORT',
    vessel_visit: { id: 7, label: 'MIS ANNA / 245N' },
    pod: 'SGSIN',
    customs_status: state.customs,
    load_eligible: reasons.length === 0,
    deliver_eligible: false,
    held: reasons.length > 0,
    held_reasons: reasons,
    open_alerts: state.alerts,
    slot: { block_code: 'F5', bay: 32, row: 1, tier: 1, code: 'F5-32-1-1' },
    created_at: '2026-11-25T05:00:00Z',
    exit_via: null,
    vgm_kg: 21800,
    imdg_class: null,
    set_temperature_c: null,
    events: [],
    ...extra,
  }
}

function factsJson(state: FakeState) {
  const reasons = heldReasons(state)
  return {
    container_id: VISIT_ID,
    number: NUMBER,
    number_display: DISPLAY,
    customs_status: state.customs,
    held: reasons.length > 0,
    held_reasons: reasons,
    open_alerts: state.alerts,
  }
}

/** Câu trả lời soạn sẵn cho một POST: `apply` đổi trạng thái giả trước khi trả (vd. người khác vừa gỡ). */
type Answer = { status?: number; json?: unknown; apply?: (state: FakeState) => void } | 'abort'

interface Fake {
  state: FakeState
  /** Mọi POST đổi cờ / gỡ cảnh báo, theo thứ tự. */
  posts: Request[]
  /** Mọi GET tra cứu (kể cả poll). */
  lookups: Request[]
  /** Thứ tự mọi yêu cầu container: `GET` hoặc `POST`. */
  order: ('GET' | 'POST')[]
  /** Câu trả lời kế tiếp cho POST (dùng một lần); không có thì làm như máy chủ. */
  nextPost: Answer[]
}

/** API container giả. `visits` dựng danh sách lượt từ trạng thái (mặc định: một lượt). Số `OTHER`
 *  luôn có một lượt trong bãi, cờ đủ, một cảnh báo Sai seal. */
async function mockFacts(
  page: Page,
  initial: Partial<FakeState> = {},
  { visits, lookupStatus }: { visits?: (state: FakeState) => unknown[]; lookupStatus?: number } = {},
): Promise<Fake> {
  const fake: Fake = {
    state: {
      stage: 'IN_YARD',
      customs: 'NOT_CLEARED',
      alerts: [{ id: ALERT_ID, kind: 'SEAL_MISMATCH', detail: SEAL_DETAIL }],
      ...initial,
    },
    posts: [],
    lookups: [],
    order: [],
    nextPost: [],
  }
  const other: FakeState = { stage: 'IN_YARD', customs: 'CLEARED', alerts: [{ id: OTHER_ALERT_ID, kind: 'SEAL_MISMATCH', detail: SEAL_DETAIL }] }
  await page.route(
    (url) => url.pathname.startsWith('/api/containers/'),
    async (route: Route) => {
      const request = route.request()
      const path = new URL(request.url()).pathname
      if (request.method() === 'GET') {
        fake.lookups.push(request)
        fake.order.push('GET')
        if (lookupStatus) {
          return route.fulfill({ status: lookupStatus, json: { code: 'NOT_FOUND', message: 'Không tìm thấy.', fields: {} } })
        }
        if (path === OTHER_PATH) {
          const visit = visitJson(other, { id: OTHER_VISIT_ID, number: OTHER, number_display: OTHER_DISPLAY })
          return route.fulfill({ json: { number: OTHER, number_display: OTHER_DISPLAY, visits: [visit] } })
        }
        if (path !== LOOKUP_PATH) return route.fulfill({ status: 404, json: { code: 'NOT_FOUND', message: 'Không tìm thấy.', fields: {} } })
        const list = visits ? visits(fake.state) : [visitJson(fake.state)]
        return route.fulfill({ json: { number: NUMBER, number_display: DISPLAY, visits: list } })
      }
      fake.posts.push(request)
      fake.order.push('POST')
      const scripted = fake.nextPost.shift()
      if (scripted === 'abort') return route.abort('failed')
      if (scripted) {
        scripted.apply?.(fake.state)
        return route.fulfill({ status: scripted.status ?? 200, json: scripted.json })
      }
      if (path === CUSTOMS_PATH) {
        fake.state.customs = (request.postDataJSON() as { status: FakeState['customs'] }).status
        return route.fulfill({ json: factsJson(fake.state) })
      }
      if (path === RESOLVE_PATH) {
        fake.state.alerts = fake.state.alerts.filter((alert) => alert.id !== ALERT_ID)
        return route.fulfill({ json: factsJson(fake.state) })
      }
      return route.fulfill({ status: 404, json: { code: 'NOT_FOUND', message: 'Không tìm thấy.', fields: {} } })
    },
  )
  return fake
}

// ---------------------------------------------------------------------------------------
// Phiên, tiện ích
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function sessionOf(browser: Browser, role: RoleKey) {
  const saved = cookies.get(role)
  if (saved) return saved
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await page.goto(loginPath(role))
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(SESSIONS[role].username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page, role).toHaveURL(new RegExp(`${SESSIONS[role].home}$`), { timeout: 15_000 })
  // Phiên GATE mang sẵn làn (e2e/gate-lane.ts): mở ở khung hẹp thì không bị chuyển về /chon-lan.
  if (role === 'GATE') await selectGateLane(context)
  const state = (await context.storageState()).cookies
  cookies.set(role, state)
  await context.close()
  return state
}

async function openAs(browser: Browser, role: RoleKey, viewport = PHONE) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport, storageState: { cookies: saved, origins: [] } })
  return { context, page: await context.newPage() }
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const numberInput = (page: Page) => page.getByLabel(lookupText.numberLabel, { exact: true })
const numberStatus = (page: Page) => page.locator('[data-slot="container-number-status"]')
const submitLookup = (page: Page) => page.getByRole('button', { name: lookupText.submit, exact: true })
const result = (page: Page) => page.locator('[data-slot="open-visit"]')
const resultNumber = (page: Page) => result(page).locator('[data-slot="container-number"]')
const customsSection = (page: Page) => result(page).locator('[data-slot="customs"]')
const conditionSection = (page: Page) => result(page).locator('[data-slot="condition"]')
const alertRows = (page: Page) => result(page).locator('[data-slot="alert"]')
const openCustoms = (page: Page) => page.getByRole('button', { name: facts.customs.open, exact: true })
const customsForm = (page: Page) => page.getByRole('form', { name: facts.customs.open })
const alertForms = (page: Page) => page.locator('[data-slot="alert-form"]')
const reasonSelect = (page: Page) => reasonChoice(page)
const reasonInput = (page: Page) => reasonText(page)
const saveButton = (page: Page) => page.getByRole('button', { name: facts.customs.save, exact: true })
const blockedNote = (page: Page) => page.locator('[data-slot="facts-blocked"]')
const notice = (page: Page) => page.locator('[data-slot="facts-notice"]')
const blockError = (page: Page) => page.locator('[data-slot="facts-error"]')
const menuNav = (page: Page) => page.getByRole('banner').getByRole('navigation', { name: common.shell.fieldMenu.nav })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
/** Radio của nhóm cờ: giá trị hiện tại mang thêm "(hiện tại)" trong tên. */
const radio = (page: Page, value: 'CLEARED' | 'NOT_CLEARED', current = false) =>
  customsForm(page).getByRole('radio', {
    name: current ? `${facts.customs[value]} ${facts.customs.current}` : facts.customs[value],
    exact: true,
  })

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

/** Cỡ chữ nhỏ nhất (px) của các phần tử có chữ đang hiện trong <main> (bỏ chữ chỉ cho trình đọc màn
 *  hình). */
async function smallestText(page: Page): Promise<{ size: number; text: string }> {
  return page.evaluate<{ size: number; text: string }>(`(() => {
    let smallest = { size: Infinity, text: '' }
    for (const element of document.querySelectorAll('main *')) {
      if (element.closest('.sr-only')) continue
      const own = [...element.childNodes].filter((node) => node.nodeType === 3 && node.textContent.trim() !== '')
      if (own.length === 0) continue
      const box = element.getBoundingClientRect()
      if (box.width === 0 || box.height === 0) continue
      const size = parseFloat(getComputedStyle(element).fontSize)
      if (size < smallest.size) smallest = { size, text: own.map((node) => node.textContent.trim()).join(' ') }
    }
    return smallest
  })()`)
}

/** Chiều cao nhỏ nhất (px) của nút, link và ô nhập đang hiện trong <main>. */
async function smallestTarget(page: Page): Promise<{ height: number; text: string }> {
  return page.evaluate<{ height: number; text: string }>(`(() => {
    let smallest = { height: Infinity, text: '' }
    for (const element of document.querySelectorAll('main button, main a, main input:not([type=radio]), main label:has(input[type=radio])')) {
      const box = element.getBoundingClientRect()
      if (box.width === 0 || box.height === 0) continue
      if (box.height < smallest.height) smallest = { height: box.height, text: element.textContent.trim() }
    }
    return smallest
  })()`)
}

/** Tra một số bằng ô ở đầu trang. */
async function lookUp(page: Page, number: string) {
  await numberInput(page).fill(number)
  await submitLookup(page).click()
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Điện thoại 390×844
// ---------------------------------------------------------------------------------------

test('tra cứu: header có "Container" sau "Đã xử lý"; số sai chữ số kiểm tra hay ô trống báo dưới ô, không gọi API; số đúng mở trang con với cờ, điều kiện, lý do, cảnh báo', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  const fake = await mockFacts(page)
  await page.goto('/cho-duyet')

  // Header điện thoại: "Vào cổng" (làn IN, story 5.4 phần B), "Chờ duyệt (n)", "Đã xử lý", "Container" (≥ 48px).
  const links = menuNav(page).getByRole('link')
  await expect(links).toHaveText([screens['vao-cong'], /^Chờ duyệt/, screens['da-xu-ly'], screens['tra-cuu-container']])
  const item = links.nth(3)
  expect((await item.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(48)
  await item.click()
  await expect(page).toHaveURL(/\/tra-cuu-container$/)
  await expect(heading(page)).toHaveText(screens['tra-cuu-container'])
  await expect(item).toHaveAttribute('aria-current', 'page')

  // Sai chữ số kiểm tra: câu dưới ô, không điều hướng, không gọi API.
  await lookUp(page, WRONG_CHECK_DIGIT)
  await expect(numberStatus(page)).toHaveText(common.containers.number.checkDigit)
  await expect(page).toHaveURL(/\/tra-cuu-container$/)
  // Ô trống: câu "Nhập số container." dưới ô.
  await numberInput(page).fill('')
  await submitLookup(page).click()
  await expect(numberInput(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(numberStatus(page)).toHaveText(common.containers.number.required)
  expect(fake.lookups).toHaveLength(0)

  // Số đúng (gõ thường, có khoảng trắng): trang con, ô trống lại ở đầu trang.
  await lookUp(page, 'tcxu 0759543')
  await expect(page).toHaveURL(new RegExp(`/tra-cuu-container/${NUMBER}$`))
  await expect(heading(page)).toHaveText(screens['tra-cuu-container'])
  await expect(item).toHaveAttribute('aria-current', 'page')
  await expect(numberInput(page)).toHaveValue('')

  await expect(resultNumber(page)).toHaveText(DISPLAY)
  await expect(resultNumber(page)).toHaveCSS('font-size', '28px')
  await expect(result(page).locator('[data-field="stage"]')).toHaveText(common.containers.stages.IN_YARD)
  await expect(customsSection(page).locator('[data-slot="chip"][data-variant="blocked"]')).toHaveText(facts.customs.NOT_CLEARED)
  await expect(conditionSection(page)).toContainText(common.containers.detail.condition.load)
  await expect(conditionSection(page).locator('[data-slot="chip"][data-variant="blocked"]')).toHaveText(common.containers.detail.held)
  await expect(conditionSection(page).locator('li')).toHaveText([NOT_CLEARED_REASON, ALERT_REASON])
  await expect(alertRows(page)).toHaveCount(1)
  await expect(alertRows(page).locator('[data-slot="chip"][data-variant="warning"]')).toHaveText(
    common.yardBlock.alertKinds.SEAL_MISMATCH,
  )
  await expect(alertRows(page)).toContainText(SEAL_DETAIL)
  await expect(page.locator('[data-slot="freshness"]')).toBeVisible()
  await expect(openCustoms(page)).toBeVisible()
  await expect(alertRows(page).getByRole('button', { name: facts.alert.open, exact: true })).toBeVisible()
  await context.close()
})

test('đổi cờ: mở khối (không modal), "Đủ" chọn sẵn, cờ hiện tại ghi "(hiện tại)", ô lý do nhận focus, "Lưu" aria-disabled + "Cần lý do để lưu"; lưu thì đọc lại xong mới hiện dải, chip "Bị giữ" và lý do biến mất không tải lại trang', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  // Chỉ vướng cờ hải quan (không cảnh báo): đổi cờ xong thì hết "Bị giữ".
  const fake = await mockFacts(page, { alerts: [] })
  await page.goto(`/tra-cuu-container/${NUMBER}`)
  await expect(conditionSection(page).locator('[data-slot="chip"][data-variant="blocked"]')).toHaveText(common.containers.detail.held)
  // Dấu trên trang: còn nguyên sau khi lưu nghĩa là không tải lại trang.
  await page.evaluate('window.g5Marker = true')

  await openCustoms(page).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(customsForm(page)).toBeVisible()
  await expect(radio(page, 'CLEARED')).toBeChecked()
  await expect(radio(page, 'NOT_CLEARED', true)).not.toBeChecked()
  await expect(reasonSelect(page)).toBeFocused()
  await expect(saveButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(blockedNote(page)).toHaveText(common.reasonField.missing)
  // Bấm "Lưu" khi chưa có lý do: không gửi.
  await saveButton(page).click({ force: true })
  expect(fake.posts).toHaveLength(0)

  await fillReason(page, 'Hải quan đã thông quan tờ khai 305712345610')
  await expect(saveButton(page)).not.toHaveAttribute('aria-disabled', 'true')
  await saveButton(page).click()

  await expect(notice(page)).toHaveText(fill(facts.customs.done, { status: facts.customs.CLEARED }))
  // Ngay lúc dải hiện (không chờ thêm): đã có một lần đọc lại sau POST, và chip đã đổi theo lần đọc đó.
  const postAt = fake.order.indexOf('POST')
  expect(fake.order.slice(postAt + 1)).toContain('GET')
  expect(await customsSection(page).locator('[data-slot="chip"][data-variant="success"]').count()).toBe(1)
  expect(await conditionSection(page).locator('[data-slot="chip"][data-variant="blocked"]').count()).toBe(0)

  await expect(notice(page)).toHaveAttribute('data-variant', 'success')
  await expect(customsForm(page)).toHaveCount(0)
  await expect(customsSection(page).locator('[data-slot="chip"][data-variant="success"]')).toHaveText(facts.customs.CLEARED)
  await expect(conditionSection(page).locator('[data-slot="chip"][data-variant="success"]')).toHaveText(lookupText.eligible)
  await expect(conditionSection(page).locator('li')).toHaveCount(0)
  expect(await page.evaluate<boolean>('window.g5Marker === true')).toBe(true)

  // Một lần gửi: đúng body, có Idempotency-Key.
  expect(fake.posts).toHaveLength(1)
  expect(fake.posts[0].postDataJSON()).toEqual({ status: 'CLEARED', reason: 'Hải quan đã thông quan tờ khai 305712345610' })
  expect(fake.posts[0].headers()['idempotency-key']).toBeTruthy()

  // Mở lại: dải cũ biến mất; cờ hiện tại giờ là "Đủ (hiện tại)", "Chưa đủ" chọn sẵn. "Hủy" đóng khối,
  // focus về nút mở, không gửi.
  await openCustoms(page).click()
  await expect(notice(page)).toHaveCount(0)
  await expect(radio(page, 'NOT_CLEARED')).toBeChecked()
  await expect(radio(page, 'CLEARED', true)).not.toBeChecked()
  await page.getByRole('button', { name: facts.cancel, exact: true }).click()
  await expect(customsForm(page)).toHaveCount(0)
  await expect(openCustoms(page)).toBeFocused()
  expect(fake.posts).toHaveLength(1)
  await context.close()
})

test('đổi cờ: chọn đúng cờ hiện tại (kể cả khi poll vừa đổi cờ lúc khối đang mở) thì "Lưu" bị chặn kèm câu, không gửi', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  const fake = await mockFacts(page, { alerts: [] })
  await page.goto(`/tra-cuu-container/${NUMBER}`)
  await openCustoms(page).click()
  await fillReason(page, 'Đã thông quan')

  // Tự chọn cờ hiện tại.
  await radio(page, 'NOT_CLEARED', true).check()
  const unchanged = fill(facts.customs.unchanged, { status: facts.customs.NOT_CLEARED })
  await expect(saveButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(blockedNote(page)).toHaveText(unchanged)
  await saveButton(page).click({ force: true })
  expect(fake.posts).toHaveLength(0)

  // Chọn "Đủ" (lưu được), rồi máy chủ đổi cờ sang "Đủ" trong lúc khối mở: poll đưa cờ mới về, lựa chọn
  // giờ trùng cờ hiện tại nên lại bị chặn.
  await radio(page, 'CLEARED').check()
  await expect(saveButton(page)).not.toHaveAttribute('aria-disabled', 'true')
  fake.state.customs = 'CLEARED'
  await expect(radio(page, 'CLEARED', true)).toBeChecked()
  await expect(saveButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(blockedNote(page)).toHaveText(fill(facts.customs.unchanged, { status: facts.customs.CLEARED }))
  await reasonInput(page).press('Enter')
  expect(fake.posts).toHaveLength(0)
  await context.close()
})

test('đổi cờ: 422 lý do dưới ô lý do; 422 theo trường khác hiện câu của trường trong khối; lỗi mạng: "Thử lại" gửi cùng key, sửa lý do rồi lưu thì body mới, key mới', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  const fake = await mockFacts(page, { alerts: [] })
  await page.goto(`/tra-cuu-container/${NUMBER}`)
  await openCustoms(page).click()
  await fillReason(page, 'Lý do')

  // 422 theo trường `reason`: câu dưới ô, ô mang aria-invalid, khối còn mở.
  fake.nextPost.push({ status: 422, json: REASON_TOO_LONG })
  await saveButton(page).click()
  await expect(reasonInput(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(customsForm(page)).toContainText('Lý do tối đa 500 ký tự.')
  await expect(blockError(page)).toHaveCount(0)

  // 422 theo trường khác: câu của trường trong khối (không chỉ câu chung).
  await fillReason(page, 'Lý do mới')
  await expect(reasonInput(page)).not.toHaveAttribute('aria-invalid', 'true')
  fake.nextPost.push({ status: 422, json: STATUS_INVALID })
  await saveButton(page).click()
  await expect(blockError(page)).toHaveText('Giá trị cờ hải quan không hợp lệ.')
  await expect(blockError(page).getByRole('button', { name: facts.retry })).toHaveCount(0)

  // Lỗi mạng hai lần: khối lỗi kèm "Thử lại"; thử lại gửi cùng key, cùng body.
  await radio(page, 'CLEARED').check()
  fake.nextPost.push('abort', 'abort')
  await saveButton(page).click()
  await expect(blockError(page).getByRole('button', { name: facts.retry, exact: true })).toBeVisible()
  await blockError(page).getByRole('button', { name: facts.retry, exact: true }).click()
  await expect.poll(() => fake.posts.length).toBe(4)
  await expect(blockError(page).getByRole('button', { name: facts.retry, exact: true })).toBeVisible()
  const [, , failed, retried] = fake.posts
  expect(retried.headers()['idempotency-key']).toBe(failed.headers()['idempotency-key'])
  expect(retried.postDataJSON()).toEqual(failed.postDataJSON())

  // Sửa lý do sau lỗi mạng: lần lưu sau là yêu cầu mới (body mới, key mới), thành công.
  await fillReason(page, 'Hải quan đã thông quan')
  await expect(blockError(page)).toHaveCount(0)
  await saveButton(page).click()
  await expect(notice(page)).toHaveText(fill(facts.customs.done, { status: facts.customs.CLEARED }))
  expect(fake.posts).toHaveLength(5)
  const fresh = fake.posts[4]
  expect(fresh.postDataJSON()).toEqual({ status: 'CLEARED', reason: 'Hải quan đã thông quan' })
  expect(fresh.headers()['idempotency-key']).not.toBe(failed.headers()['idempotency-key'])
  await context.close()
})

test('mỗi lúc một khối: mở gỡ cảnh báo thì khối đổi cờ đóng (chỉ một ô lý do); cảnh báo HC_VIOLATION không có nút gỡ mà có gợi ý dời container', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  await mockFacts(page, {
    alerts: [
      { id: ALERT_ID, kind: 'SEAL_MISMATCH', detail: SEAL_DETAIL },
      { id: HC_ALERT_ID, kind: 'HC_VIOLATION', detail: HC_DETAIL },
    ],
  })
  await page.goto(`/tra-cuu-container/${NUMBER}`)
  await expect(alertRows(page)).toHaveCount(2)

  // HC_VIOLATION: không nút, có gợi ý.
  const hcRow = alertRows(page).nth(1)
  await expect(hcRow.getByRole('button')).toHaveCount(0)
  await expect(hcRow.locator('[data-slot="alert-hint"]')).toHaveText(facts.alert.hcHint)

  // Mở đổi cờ rồi mở gỡ cảnh báo: chỉ còn khối gỡ, một ô lý do, ô đó nhận focus.
  await openCustoms(page).click()
  await expect(customsForm(page)).toBeVisible()
  await alertRows(page).first().getByRole('button', { name: facts.alert.open, exact: true }).click()
  await expect(customsForm(page)).toHaveCount(0)
  await expect(alertForms(page)).toHaveCount(1)
  await expect(reasonSelect(page)).toHaveCount(1)
  await expect(reasonSelect(page)).toBeFocused()
  // Ngược lại: mở đổi cờ thì khối gỡ đóng.
  await openCustoms(page).click()
  await expect(alertForms(page)).toHaveCount(0)
  await expect(reasonSelect(page)).toHaveCount(1)
  await context.close()
})

test('gỡ cảnh báo: ô lý do mở ngay dưới dòng; người khác vừa gỡ (409) thì dải banner-info câu của máy chủ, khối đóng, cảnh báo biến mất ngay; gỡ được thì dải "Đã gỡ cảnh báo: …"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  // Cờ đã đủ, hai cảnh báo Sai seal (cái thứ hai: người khác gỡ trước).
  const fake = await mockFacts(page, {
    customs: 'CLEARED',
    alerts: [
      { id: ALERT_ID, kind: 'SEAL_MISMATCH', detail: SEAL_DETAIL },
      { id: OTHER_ALERT_ID, kind: 'SEAL_MISMATCH', detail: 'Seal thứ hai lệch.' },
    ],
  })
  await page.goto(`/tra-cuu-container/${NUMBER}`)
  const kind = common.yardBlock.alertKinds.SEAL_MISMATCH

  // Dòng thứ hai: 409 "đã được gỡ" (API giả bỏ cảnh báo đó, như người khác vừa gỡ).
  const second = alertRows(page).nth(1)
  await second.getByRole('button', { name: facts.alert.open, exact: true }).click()
  await fillReason(page, 'Đã kiểm lại seal tại cổng')
  fake.nextPost.push({
    status: 409,
    json: { code: 'INVALID_TRANSITION', message: ALREADY_RESOLVED, fields: {} },
    apply: (state) => {
      state.alerts = state.alerts.filter((alert) => alert.id !== OTHER_ALERT_ID)
    },
  })
  const lookupsBefore = fake.lookups.length
  await second.getByRole('button', { name: facts.alert.submit, exact: true }).click()
  await expect(notice(page)).toHaveText(ALREADY_RESOLVED)
  await expect(notice(page)).toHaveAttribute('data-variant', 'info')
  await expect(alertForms(page)).toHaveCount(0)
  // Đọc lại ngay (không chờ poll 3 giây).
  await expect(alertRows(page)).toHaveCount(1, { timeout: 2000 })
  expect(fake.lookups.length).toBeGreaterThan(lookupsBefore)

  // Dòng còn lại: ô lý do ngay dưới dòng, "Gỡ" chờ lý do; mở khối thì dải cũ biến mất.
  const row = alertRows(page).first()
  await row.getByRole('button', { name: facts.alert.open, exact: true }).click()
  await expect(notice(page)).toHaveCount(0)
  const form = row.getByRole('form', { name: fill(facts.alert.formLabel, { kind }) })
  await expect(form).toBeVisible()
  await expect(reasonSelect(page)).toBeFocused()
  const submit = form.getByRole('button', { name: facts.alert.submit, exact: true })
  await expect(submit).toHaveAttribute('aria-disabled', 'true')
  await expect(form.locator('[data-slot="facts-blocked"]')).toHaveText(common.reasonField.missing)

  await fillReason(page, 'Đã kiểm lại seal')
  await submit.click({ force: true })
  await expect(notice(page)).toHaveText(fill(facts.alert.done, { kind }))
  await expect(notice(page)).toHaveAttribute('data-variant', 'success')
  await expect(notice(page)).toBeFocused()
  await expect(alertRows(page)).toHaveCount(0)
  await expect(result(page).locator('[data-slot="alerts"]')).toContainText(lookupText.noAlerts)
  await expect(conditionSection(page).locator('[data-slot="chip"][data-variant="success"]')).toHaveText(lookupText.eligible)
  expect(fake.posts).toHaveLength(2)
  expect(new URL(fake.posts[1].url()).pathname).toBe(RESOLVE_PATH)
  expect(fake.posts[1].postDataJSON()).toEqual({ reason: 'Đã kiểm lại seal' })
  await context.close()
})

test('tra số khác từ trang kết quả: URL và kết quả đổi sang số mới, dải và khối đang mở của số trước biến mất', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  await mockFacts(page, { alerts: [] })
  await page.goto(`/tra-cuu-container/${NUMBER}`)

  // Số trước: đổi cờ xong, dải đang hiện.
  await openCustoms(page).click()
  await fillReason(page, 'Đã thông quan')
  await saveButton(page).click()
  await expect(notice(page)).toBeVisible()

  await lookUp(page, 'minu 8010875')
  await expect(page).toHaveURL(new RegExp(`/tra-cuu-container/${OTHER}$`))
  await expect(resultNumber(page)).toHaveText(OTHER_DISPLAY)
  await expect(result(page)).toHaveAttribute('data-visit-id', String(OTHER_VISIT_ID))
  await expect(notice(page)).toHaveCount(0)

  // Số mới: mở khối gỡ cảnh báo rồi tra lại số trước: khối không theo sang.
  await alertRows(page).first().getByRole('button', { name: facts.alert.open, exact: true }).click()
  await expect(alertForms(page)).toHaveCount(1)
  await lookUp(page, NUMBER)
  await expect(page).toHaveURL(new RegExp(`/tra-cuu-container/${NUMBER}$`))
  await expect(resultNumber(page)).toHaveText(DISPLAY)
  await expect(alertForms(page)).toHaveCount(0)
  await expect(customsForm(page)).toHaveCount(0)
  await expect(reasonSelect(page)).toHaveCount(0)
  await context.close()
})

test('không có lượt mở: mọi lượt đã rời hoặc đã hủy thì "Container này không có lượt đang mở.", không nút; 404 thì "Không tìm thấy container …", ô số vẫn ở đầu trang', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  await mockFacts(page, {}, {
    visits: (state) => [
      visitJson(state, { stage: 'DEPARTED', exit_via: 'GATE', slot: null }),
      visitJson(state, { id: VISIT_ID - 1, stage: 'VOID', slot: null }),
    ],
  })
  await page.goto(`/tra-cuu-container/${NUMBER}`)
  await expect(page.locator('[data-slot="lookup-notice"]')).toHaveText(lookupText.noOpenVisit)
  await expect(result(page)).toHaveCount(0)
  await expect(openCustoms(page)).toHaveCount(0)
  await expect(page.getByRole('button', { name: facts.alert.open })).toHaveCount(0)
  await expect(numberInput(page)).toBeVisible()
  await context.close()

  const second = await openAs(browser, 'GATE')
  await mockFacts(second.page, {}, { lookupStatus: 404 })
  await second.page.goto(`/tra-cuu-container/${NUMBER}`)
  await expect(second.page.locator('[data-slot="lookup-notice"]')).toHaveText(fill(lookupText.notFound, { number: DISPLAY }))
  await expect(numberInput(second.page)).toBeVisible()
  await second.context.close()
})

test('điện thoại 390×844: chữ ≥ 15px, vùng chạm ≥ 48px, không cuộn ngang, cả khi khối đổi cờ và gỡ cảnh báo đang mở; nút của khối là nút hiện trường', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  await mockFacts(page)
  await page.goto(`/tra-cuu-container/${NUMBER}`)
  await expect(result(page)).toBeVisible()
  for (const stateLabel of ['đóng', 'đổi cờ', 'gỡ cảnh báo']) {
    if (stateLabel === 'đổi cờ') await openCustoms(page).click()
    if (stateLabel === 'gỡ cảnh báo') await alertRows(page).first().getByRole('button', { name: facts.alert.open, exact: true }).click()
    const text = await smallestText(page)
    expect(text.size, `${stateLabel}: "${text.text}"`).toBeGreaterThanOrEqual(15)
    const target = await smallestTarget(page)
    expect(target.height, `${stateLabel}: "${target.text}"`).toBeGreaterThanOrEqual(48)
    expect(await horizontalOverflow(page), stateLabel).toBe(0)
  }
  // Khối đang mở: nút chính hiện trường 56px rộng hết khung, "Hủy" là nút ngoại lệ 48px.
  const submit = page.getByRole('button', { name: facts.alert.submit, exact: true })
  await expect(submit).toHaveAttribute('data-size', 'field-primary')
  await expect(page.getByRole('button', { name: facts.cancel, exact: true })).toHaveAttribute('data-variant', 'exception')
  expect((await submit.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(56)

  // Header: tên vai trò và nút "Cài đặt" cùng dòng đầu, các mục điều hướng từ dòng thứ hai. Từ story 5.4
  // phần B có bốn mục ("Vào cổng" đứng đầu): ở 390px nhóm mục được xuống tối đa một dòng nữa (flex-wrap),
  // không cuộn ngang.
  const banner = page.getByRole('banner')
  const gear = (await banner.getByRole('button', { name: common.shell.fieldMenu.open, exact: true }).boundingBox())!
  const firstLink = (await menuNav(page).getByRole('link').first().boundingBox())!
  const lastLink = (await menuNav(page).getByRole('link').last().boundingBox())!
  expect(firstLink.y).toBeGreaterThan(gear.y + gear.height - 1)
  expect(lastLink.y).toBeGreaterThanOrEqual(firstLink.y - 1)
  expect(lastLink.y).toBeLessThanOrEqual(firstLink.y + firstLink.height + 8)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Máy tính 1280×800, vai trò khác
// ---------------------------------------------------------------------------------------

test('máy tính 1280×800: nav-pill "Container" sau "Đã xử lý" đang chọn; số mono 22px, nút cỡ app 44px; đổi cờ hiện dải và chip đổi', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE', DESKTOP)
  await mockFacts(page, { alerts: [] })
  await page.goto('/tra-cuu-container')
  const pills = mainNav(page).getByRole('link')
  // Phiên đang trực làn IN: "Vào cổng" (G2) đứng đầu, rồi "Import cờ hải quan" (G6, story 3.5 phần B).
  await expect(pills).toHaveText([
    screens['vao-cong'],
    screens['import-co-hai-quan'],
    /^Chờ duyệt/,
    screens['da-xu-ly'],
    screens['tra-cuu-container'],
  ])
  await expect(pills.nth(4)).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('searchbox')).toHaveCount(0)
  // Nút "Tra cứu" thẳng hàng với ô nhập.
  const input = (await numberInput(page).boundingBox())!
  const lookupButton = (await submitLookup(page).boundingBox())!
  expect(lookupButton.y).toBeCloseTo(input.y, 0)

  await lookUp(page, NUMBER)
  await expect(resultNumber(page)).toHaveCSS('font-size', '22px')
  await expect(pills.nth(4)).toHaveAttribute('aria-current', 'page')
  await openCustoms(page).click()
  // Máy tính: không có nút hiện trường 56px hay thanh đáy cố định.
  await expect(page.locator('[data-slot="field-action-bar"]')).toHaveCount(0)
  await expect(saveButton(page)).toHaveAttribute('data-size', 'default')
  expect((await saveButton(page).boundingBox())?.height ?? 0).toBeCloseTo(44, 0)
  await fillReason(page, 'Đã thông quan')
  await reasonInput(page).press('Enter')
  await expect(notice(page)).toHaveText(fill(facts.customs.done, { status: facts.customs.CLEARED }))
  await expect(customsSection(page).locator('[data-slot="chip"][data-variant="success"]')).toHaveText(facts.customs.CLEARED)
  expect(await horizontalOverflow(page)).toBe(0)
  await context.close()
})

test('vai trò khác: Khách hàng mở /tra-cuu-container và /tra-cuu-container/<số> thì X1 không có quyền, không gọi API container, không có mục menu', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'CUSTOMER', DESKTOP)
  const calls: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.pathname.startsWith('/api/containers')) calls.push(url.pathname)
  })
  for (const path of ['/tra-cuu-container', `/tra-cuu-container/${NUMBER}`]) {
    await page.goto(path)
    await expect(heading(page)).toHaveText(common.x1.forbidden.heading)
    await expect(page.getByRole('link', { name: screens['tra-cuu-container'], exact: true })).toHaveCount(0)
  }
  expect(calls).toEqual([])
  await context.close()
})
