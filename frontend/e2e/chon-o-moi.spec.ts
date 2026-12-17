import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request } from '@playwright/test'
import { fillReason, reasonText } from './reason.ts'

// I/O Matrix story 4.7 phần C: trang "Chọn ô mới" (/lenh/<mã>/chon-o), mở từ cột "Cần xử lý" của D1.
// Mọi API của trang đều giả (page.route): GET /api/work-orders/attention (lệnh L-000931 tạm dừng, cần
// chọn ô mới), GET /api/blocks, GET /api/work-orders/931/target-slots(/check) và POST
// /api/work-orders/931/retarget. Không test nào ghi vào CSDL. Sau khi lưu, trang về D1 (/bai): GET
// tổng quan đi tới API thật (chỉ đọc).
//
// Các test trong file chạy nối tiếp. Mỗi vai trò đăng nhập một lần (`sessionOf`). Chữ giao diện đọc từ
// file dịch.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  errors: { network: string }
  form: { required: string }
  login: { username: string; password: string; submit: string }
  reasonField: { label: string; missing: string }
  shell: { screens: LabelMap }
  x1: { forbidden: { heading: string } }
  yardBlock: { transfer: { typed: string; check: string; block: string; bay: string } }
  retarget: Record<string, string>
}
const rt = common.retarget

type RoleKey = 'DISPATCHER_ADMIN' | 'MANAGER'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
}

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

const ORDER_ID = 931
const ORDER_CODE = 'L-000931'
const PAGE_PATH = `/lenh/${ORDER_CODE}/chon-o`
const ATTENTION_PATH = '/api/work-orders/attention'
const BLOCK_LIST_PATH = '/api/blocks'
const SLOTS_PATH = `/api/work-orders/${ORDER_ID}/target-slots`
const CHECK_PATH = `/api/work-orders/${ORDER_ID}/target-slots/check`
const RETARGET_PATH = `/api/work-orders/${ORDER_ID}/retarget`
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const ROWS = 6
const TIERS = 4
const PAUSE_REASON = 'Ô đích đã có container.'

// ---------------------------------------------------------------------------------------
// Dữ liệu giả
// ---------------------------------------------------------------------------------------

function slotJson(code: string) {
  const [block_code, bay, row, tier] = code.split('-')
  return { code, block_code, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

const OLD_TARGET = 'F6-12-3-1'
const SOURCE = 'F5-31-2-1'

/** Mục "Cần xử lý" của lệnh (cùng dạng AttentionItemOut). */
function attentionItem(action: 'CHOOSE_SLOT' | 'OPEN_MAP' = 'CHOOSE_SLOT', version = 3) {
  return {
    action,
    kind: 'SUSPENDED',
    cascade_count: 1,
    reason: PAUSE_REASON,
    order: {
      id: ORDER_ID,
      code: ORDER_CODE,
      kind: 'TRANSFER',
      kind_label: 'Dời container',
      container: { id: 77, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
      rtg_code: 'RTG-07',
      source: slotJson(SOURCE),
      target: slotJson(OLD_TARGET),
      status: 'SUSPENDED',
      status_label: 'Tạm dừng',
      version,
      target_version: 1,
    },
  }
}

function blockOut(code: string) {
  return {
    code,
    direction: 'EXPORT',
    special_zone: 'NONE',
    rows: ROWS,
    bays: 75,
    tiers: TIERS,
    tier_limit: TIERS,
    reefer_plugs: 0,
    layout_version: 1,
    is_code_locked: true,
  }
}

const BLOCK_LIST = { count: 2, items: [blockOut('F5'), blockOut('F6')] }

const hc = (code: string, text: string) => ({ code, message: `Vi phạm ${code}: ${text}` })

/** Một bay (cùng dạng TransferSlotsOut): tier 1 trống đạt, tier trên HC-2; R1T1 có container (HC-1);
 *  ô trong `held` vừa bị giữ (HC-1). Ô đích cũ của lệnh (F6-12-3-1) coi như trống, đạt. */
function slotsJson(block: string, bay: number, held: readonly string[] = []) {
  const slots = []
  for (let row = 1; row <= ROWS; row += 1) {
    for (let tier = 1; tier <= TIERS; tier += 1) {
      const code = `${block}-${bay}-${row}-${tier}`
      let state = 'EMPTY'
      const violations = []
      if (row === 1 && tier === 1) {
        state = 'OCCUPIED'
        violations.push(hc('HC-1', `ô ${code} đã có container.`))
      } else if (held.includes(code)) {
        state = 'RESERVED'
        violations.push(hc('HC-1', `ô ${code} đang giữ chỗ cho lệnh khác.`))
      } else if (tier > 1) {
        violations.push(hc('HC-2', `ô dưới ${block}-${bay}-${row}-${tier - 1} đang trống, ô ${code} sẽ lơ lửng.`))
      }
      slots.push({ slot: slotJson(code), state, eligible: violations.length === 0, violations, rests_on: null })
    }
  }
  return {
    container: { id: 77, number: 'TCXU0759543', number_display: 'TCXU 075954 3', slot: slotJson(SOURCE) },
    block_code: block,
    bay,
    rows: ROWS,
    tiers: TIERS,
    tier_limit: TIERS,
    slots,
  }
}

/** Lệnh sau khi lưu (cùng dạng WorkOrderOut). */
function workOrderJson(target: string, status = 'RELEASED') {
  return {
    id: ORDER_ID,
    code: ORDER_CODE,
    kind: 'TRANSFER',
    status,
    container: { id: 77, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
    target: slotJson(target),
    target_source: 'MANUAL',
    rtg_code: 'RTG-07',
    version: 5,
  }
}

type Answer = { status?: number; json?: unknown }

function conflict(code: string, message: string, extra: Record<string, unknown> = {}): Answer {
  return { status: 409, json: { code, message, fields: {}, ...extra } }
}

interface Mock {
  /** Cảnh báo của mọi ô ở một block (máy chủ: lệnh đã bắt đầu giữ RTG không phụ trách block đó). */
  warning?: (block: string) => string | null
  /** Danh sách "Cần xử lý" theo lần đọc (1, 2, …). */
  attention?: (attempt: number) => Answer
  /** Trả lời POST …/retarget theo lần gửi; 'abort': lỗi mạng. */
  retarget?: (request: Request, attempt: number) => Answer | 'abort'
  /** Ô vừa bị giữ (đánh giá lại sau 409). */
  held?: () => readonly string[]
  /** Lỗi thay cho đánh giá một bay / kết quả "Kiểm" (null: trả như thường). */
  slotsError?: () => Answer | null
  checkError?: () => Answer | null
}

/** Giả mọi API của trang. Trả danh sách request để kiểm query, header, body. */
async function mockPage(page: Page, { attention, retarget, held = () => [], slotsError, checkError, warning = () => null }: Mock = {}) {
  const requests = { attention: [] as Request[], slots: [] as URL[], checks: [] as URL[], retargets: [] as Request[] }
  await page.route(
    (url) => url.pathname === ATTENTION_PATH,
    (route) => {
      requests.attention.push(route.request())
      const answer = attention ? attention(requests.attention.length) : { json: { count: 1, items: [attentionItem()] } }
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  await page.route(
    (url) => url.pathname === BLOCK_LIST_PATH,
    (route) => route.fulfill({ json: BLOCK_LIST }),
  )
  await page.route(
    (url) => url.pathname === SLOTS_PATH,
    (route) => {
      const url = new URL(route.request().url())
      requests.slots.push(url)
      const failure = slotsError?.()
      if (failure) return route.fulfill({ status: failure.status ?? 200, json: failure.json })
      const block = url.searchParams.get('block') ?? ''
      const bay = slotsJson(block, Number(url.searchParams.get('bay')), held())
      return route.fulfill({ json: { ...bay, slots: bay.slots.map((item) => ({ ...item, warning: warning(block) })) } })
    },
  )
  await page.route(
    (url) => url.pathname === CHECK_PATH,
    (route) => {
      const url = new URL(route.request().url())
      requests.checks.push(url)
      const failure = checkError?.()
      if (failure) return route.fulfill({ status: failure.status ?? 200, json: failure.json })
      const slot = (url.searchParams.get('slot') ?? '').trim().toUpperCase()
      const match = /^([A-Z]\d{1,2})-(\d+)-(\d+)-(\d+)$/.exec(slot)
      const item = match ? slotsJson(match[1], Number(match[2]), held()).slots.find((entry) => entry.slot.code === slot) : undefined
      if (!item) {
        return route.fulfill({
          status: 422,
          json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { slot: ['Mã ô sai dạng.'] } },
        })
      }
      return route.fulfill({ json: { ...item, warning: warning(item.slot.block_code) } })
    },
  )
  await page.route(
    (url) => url.pathname === RETARGET_PATH,
    (route) => {
      requests.retargets.push(route.request())
      const body = route.request().postDataJSON() as { target: string }
      const answer = retarget ? retarget(route.request(), requests.retargets.length) : { json: workOrderJson(body.target) }
      if (answer === 'abort') return route.abort('failed')
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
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

async function openAs(browser: Browser, role: RoleKey) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport: DESKTOP, storageState: { cookies: saved, origins: [] } })
  return { context, page: await context.newPage() }
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const form = (page: Page) => page.locator('[data-slot="retarget-picker"]')
const grid = (page: Page) => form(page).getByRole('grid')
const pickCell = (page: Page, row: number, tier: number) => grid(page).locator(`[data-cell="${row}-${tier}"]`)
const reasonInput = (page: Page) => reasonText(form(page))
const submitButton = (page: Page) => form(page).getByRole('button', { name: rt.submit, exact: true })
const targetLine = (page: Page) => form(page).locator('[data-slot="transfer-target"]')
const formError = (page: Page) => form(page).locator('[data-slot="retarget-error"]')
const toasts = (page: Page) => page.locator('[data-slot="toast"]')
const goneBanner = (page: Page) => page.locator('[data-slot="retarget-gone"]')

/** Mở trang, chờ lưới của bay mở sẵn. */
async function openPage(page: Page) {
  await page.goto(PAGE_PATH)
  await expect(pickCell(page, 2, 1)).toBeVisible()
}

/** Chọn ô R{row}T1 của bay đang xem và gõ lý do. */
async function pickWithReason(page: Page, row: number, reason = 'Ô đích cũ đã có container') {
  await pickCell(page, row, 1).click()
  await fillReason(form(page), reason)
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// I/O Matrix
// ---------------------------------------------------------------------------------------

test('chọn ô: đầu trang nêu lệnh và lý do tạm dừng; bộ chọn mở ở bay của ô đích cũ; chọn ô đạt + lý do thì POST một lần kèm Idempotency-Key, về /bai kèm toast', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockPage(page)
  await openPage(page)

  await expect(heading(page)).toHaveText(common.shell.screens['chon-o'])
  const order = page.locator('[data-slot="retarget-order"]')
  await expect(order.getByRole('heading', { level: 2 })).toHaveText(`${ORDER_CODE} · Dời container`)
  await expect(order.locator('[data-slot="retarget-container"]')).toHaveText('TCXU 075954 3')
  await expect(order.locator('[data-slot="retarget-route"]')).toHaveText(`${SOURCE} → ${OLD_TARGET}`)
  await expect(order.locator('[data-slot="retarget-reason"]')).toHaveText(PAUSE_REASON)

  // Mở sẵn ở F6 bay 12 (ô đích cũ), đọc ô của chính lệnh.
  expect(requests.slots[0].searchParams.get('block')).toBe('F6')
  expect(requests.slots[0].searchParams.get('bay')).toBe('12')
  await expect(form(page).getByRole('combobox', { name: common.yardBlock.transfer.block })).toHaveValue('F6')

  // Chưa chọn ô: "Chọn ô này" aria-disabled kèm "Chọn một ô đạt.".
  await expect(submitButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(submitButton(page)).toHaveAccessibleDescription(rt.needTarget)
  // Ô không đạt (HC-1) không chọn được (aria-disabled: Playwright không tự bấm, bấm ép).
  await pickCell(page, 1, 1).click({ force: true })
  await expect(pickCell(page, 1, 1)).toHaveAttribute('aria-selected', 'false')
  await expect(form(page).locator('[data-slot="slot-reason"]')).toContainText('HC-1')

  await pickWithReason(page, 2, '  Ô đích cũ đã có container  ')
  await expect(pickCell(page, 2, 1)).toHaveAttribute('aria-selected', 'true')
  await expect(targetLine(page)).toHaveText(fill(rt.target, { slot: 'F6-12-2-1' }))
  await expect(submitButton(page)).not.toHaveAttribute('aria-disabled', 'true')

  await submitButton(page).click()
  await expect(page).toHaveURL(/\/bai$/)
  await expect(toasts(page)).toHaveText(fill(rt.done, { slot: 'F6-12-2-1', code: ORDER_CODE }))
  expect(requests.retargets).toHaveLength(1)
  const request = requests.retargets[0]
  expect(request.headers()['idempotency-key']).toMatch(UUID)
  expect(request.postDataJSON()).toEqual({ target: 'F6-12-2-1', version: 3, reason: 'Ô đích cũ đã có container' })
  await context.close()
})

test('chọn ô khi lệnh còn lý do tạm dừng khác: toast thêm "Lệnh vẫn tạm dừng."; gõ mã ô ở bay khác thì lưới chuyển sang bay đó', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockPage(page, {
    retarget: (request) => ({ json: workOrderJson((request.postDataJSON() as { target: string }).target, 'SUSPENDED') }),
  })
  await openPage(page)
  await form(page).getByRole('textbox', { name: common.yardBlock.transfer.typed }).fill('f5-31-4-1')
  await form(page).getByRole('button', { name: common.yardBlock.transfer.check, exact: true }).click()
  await expect(form(page).getByRole('combobox', { name: common.yardBlock.transfer.block })).toHaveValue('F5')
  await expect(targetLine(page)).toHaveText(fill(rt.target, { slot: 'F5-31-4-1' }))
  await expect(pickCell(page, 4, 1)).toHaveAttribute('aria-selected', 'true')
  expect(requests.checks[0].searchParams.get('slot')).toBe('f5-31-4-1')

  await fillReason(form(page), 'Chuyển sang block F5')
  await submitButton(page).click()
  await expect(page).toHaveURL(/\/bai$/)
  await expect(toasts(page)).toHaveText(`${fill(rt.done, { slot: 'F5-31-4-1', code: ORDER_CODE })} ${rt.stillPaused}`)
  await context.close()
})

test('ô ở block RTG của lệnh không phụ trách: cảnh báo theo ô đang chọn (xem bay khác vẫn còn), vẫn lưu được; chọn ô block cũ thì hết', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const sentence =
    'Lệnh đã bắt đầu nên vẫn do RTG-07 làm, nhưng RTG-07 không phụ trách block F5. ' +
    'Lưu ô xong, bấm "Chuyển RTG" ở Hàng đợi để giao lệnh cho RTG khác.'
  const requests = await mockPage(page, { warning: (block) => (block === 'F5' ? sentence : null) })
  await openPage(page)
  const warning = form(page).locator('[data-slot="target-warning"]')
  const blockSelect = form(page).getByRole('combobox', { name: common.yardBlock.transfer.block })

  await pickCell(page, 2, 1).click()
  await expect(warning).toHaveCount(0)

  // Mở F5: chưa chọn ô nào ở đó thì chưa cảnh báo.
  await blockSelect.selectOption('F5')
  await expect(pickCell(page, 3, 1)).toBeVisible()
  await expect(warning).toHaveCount(0)
  await pickCell(page, 3, 1).click()
  await expect(warning).toHaveText(sentence)

  // Quay lại xem F6, ô đang chọn vẫn ở F5: cảnh báo còn. Chọn ô F6 thì hết.
  await blockSelect.selectOption('F6')
  await expect(targetLine(page)).toHaveText(fill(rt.target, { slot: 'F5-12-3-1' }))
  await expect(warning).toHaveText(sentence)
  await pickCell(page, 2, 1).click()
  await expect(warning).toHaveCount(0)

  // Ô gõ tay cũng cảnh báo; lưu vẫn được.
  await form(page).getByRole('textbox', { name: common.yardBlock.transfer.typed }).fill('F5-12-4-1')
  await form(page).getByRole('button', { name: common.yardBlock.transfer.check, exact: true }).click()
  await expect(warning).toHaveText(sentence)
  await fillReason(form(page), 'Block cũ hết chỗ')
  await submitButton(page).click()
  await expect(page).toHaveURL(/\/bai$/)
  expect(requests.retargets[0].postDataJSON()).toMatchObject({ target: 'F5-12-4-1' })
  await context.close()
})

test('thiếu lý do: có ô mà lý do trống (hay chỉ khoảng trắng) thì "Chọn ô này" aria-disabled kèm "Cần lý do để lưu"; bấm không gửi', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockPage(page)
  await openPage(page)
  await pickWithReason(page, 3, '   ')
  await expect(submitButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(submitButton(page)).toHaveAccessibleDescription(common.reasonField.missing)
  await submitButton(page).click({ force: true })
  await page.waitForTimeout(300)
  expect(requests.retargets).toHaveLength(0)
  await expect(page).toHaveURL(new RegExp(`${PAGE_PATH}$`))
  await context.close()
})

test('409 SLOT_TAKEN: câu của máy chủ, bỏ ô đã chọn, đọc lại ô (ô vừa bị giữ thành không đạt)', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const state = { held: [] as string[] }
  const message = 'Ô F6-12-2-1 vừa được gán cho lệnh khác. Chọn ô khác.'
  const requests = await mockPage(page, {
    held: () => state.held,
    retarget: () => {
      state.held = ['F6-12-2-1']
      return conflict('SLOT_TAKEN', message)
    },
  })
  await openPage(page)
  await pickWithReason(page, 2)
  const before = requests.slots.length
  await submitButton(page).click()
  await expect(formError(page)).toHaveText(message)
  await expect(targetLine(page)).toHaveText(rt.noTarget)
  await expect(pickCell(page, 2, 1)).toHaveAttribute('aria-disabled', 'true')
  expect(requests.slots.length).toBeGreaterThan(before)
  await expect(page).toHaveURL(new RegExp(`${PAGE_PATH}$`))
  await context.close()
})

test('409 HC_VIOLATION: mỗi vi phạm một dòng (mã và câu); bỏ ô đã chọn', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const violations = [
    { code: 'HC-5', message: 'Vi phạm HC-5: block F6 không phải khu reefer.' },
    { code: 'HC-7', message: 'nhóm hàng nguy hiểm không được xếp cạnh nhau.' },
  ]
  await mockPage(page, { retarget: () => conflict('HC_VIOLATION', 'Ô vi phạm ràng buộc cứng.', { hc_violations: violations }) })
  await openPage(page)
  await pickWithReason(page, 2)
  await submitButton(page).click()
  await expect(formError(page).locator('p')).toHaveText([violations[0].message, `HC-7: ${violations[1].message}`])
  await expect(targetLine(page)).toHaveText(rt.noTarget)
  await context.close()
})

test('lệnh đã xử lý: 409 INVALID_TRANSITION lúc lưu, hay lệnh không còn trong "Cần xử lý" với "Chọn ô mới", thì banner-info "Lệnh … không còn cần chọn ô mới." kèm link về', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockPage(page, { retarget: () => conflict('INVALID_TRANSITION', 'Lệnh không còn tạm dừng.') })
  await openPage(page)
  await pickWithReason(page, 2)
  await submitButton(page).click()
  await expect(goneBanner(page).locator('[data-slot="banner"][data-variant="info"]')).toHaveText(fill(rt.gone, { code: ORDER_CODE }))
  await expect(form(page)).toHaveCount(0)
  await goneBanner(page).getByRole('link', { name: rt.backToYard, exact: true }).click()
  await expect(page).toHaveURL(/\/bai$/)
  await context.close()

  // Mục của lệnh không còn (hay đổi sang hành động khác): banner ngay, không đọc ô.
  for (const items of [[], [attentionItem('OPEN_MAP')]]) {
    const other = await openAs(browser, 'DISPATCHER_ADMIN')
    const requests = await mockPage(other.page, { attention: () => ({ json: { count: items.length, items } }) })
    await other.page.goto(PAGE_PATH)
    await expect(goneBanner(other.page)).toContainText(fill(rt.gone, { code: ORDER_CODE }))
    expect(requests.slots).toHaveLength(0)
    await other.context.close()
  }
})

test('409 STALE_VERSION: câu của máy chủ kèm "Tải lại"; tải lại thì đọc lại lệnh, bỏ ô đã chọn, đọc lại ô; lần gửi sau mang version mới', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const message = 'Lệnh vừa được người khác sửa. Tải lại rồi thử lại.'
  const requests = await mockPage(page, {
    attention: (attempt) => ({ json: { count: 1, items: [attentionItem('CHOOSE_SLOT', attempt === 1 ? 3 : 4)] } }),
    retarget: (request, attempt) =>
      attempt === 1 ? conflict('STALE_VERSION', message) : { json: workOrderJson((request.postDataJSON() as { target: string }).target) },
  })
  await openPage(page)
  await pickWithReason(page, 2)
  await submitButton(page).click()
  await expect(formError(page)).toContainText(message)
  const before = requests.slots.length
  await formError(page).getByRole('button', { name: rt.reload, exact: true }).click()
  await expect(formError(page)).toHaveCount(0)
  expect(requests.attention.length).toBe(2)
  // Ô đã chọn được đánh giá theo lệnh cũ: bỏ, đọc lại ô theo lệnh mới. Lý do giữ nguyên.
  await expect(targetLine(page)).toHaveText(rt.noTarget)
  await expect.poll(() => requests.slots.length).toBeGreaterThan(before)

  await pickCell(page, 2, 1).click()
  await submitButton(page).click()
  await expect(page).toHaveURL(/\/bai$/)
  expect((requests.retargets[1].postDataJSON() as { version: number }).version).toBe(4)
  await context.close()
})

test('422 REASON_REQUIRED: câu hiện dưới ô lý do; lỗi mạng: "Thử lại" gửi lại cùng Idempotency-Key, cùng body', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const reasonMessage = 'Cần nhập lý do.'
  const requests = await mockPage(page, {
    retarget: (request, attempt) => {
      if (attempt === 1) return { status: 422, json: { code: 'REASON_REQUIRED', message: reasonMessage, fields: {} } }
      if (attempt === 2) return 'abort'
      return { json: workOrderJson((request.postDataJSON() as { target: string }).target) }
    },
  })
  await openPage(page)
  await pickWithReason(page, 2)
  await submitButton(page).click()
  await expect(reasonInput(page)).toHaveAccessibleDescription(new RegExp(reasonMessage))
  await expect(page).toHaveURL(new RegExp(`${PAGE_PATH}$`))

  await submitButton(page).click()
  await expect(formError(page)).toContainText(common.errors.network)
  await formError(page).getByRole('button', { name: rt.retry, exact: true }).click()
  await expect(page).toHaveURL(/\/bai$/)
  expect(requests.retargets).toHaveLength(3)
  expect(requests.retargets[2].headers()['idempotency-key']).toBe(requests.retargets[1].headers()['idempotency-key'])
  expect(requests.retargets[2].postDataJSON()).toEqual(requests.retargets[1].postDataJSON())
  expect(requests.retargets[1].headers()['idempotency-key']).not.toBe(requests.retargets[0].headers()['idempotency-key'])
  await context.close()
})

test('sai vai trò: Quản lý mở /lenh/…/chon-o thì X1 "không có quyền", không gọi API của trang', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  const requests = await mockPage(page)
  await page.goto(PAGE_PATH)
  await expect(heading(page)).toHaveText(common.x1.forbidden.heading)
  expect(requests.attention).toHaveLength(0)
  expect(requests.slots).toHaveLength(0)
  await context.close()
})

test('đọc ô hay "Kiểm" trả 409 INVALID_TRANSITION: banner-info "không còn cần chọn ô mới", khối chọn ô biến mất, focus sang banner', async ({
  browser,
}) => {
  const gone = conflict('INVALID_TRANSITION', 'Lệnh không còn tạm dừng.')
  // Đọc ô của bay mở sẵn.
  const first = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockPage(first.page, { slotsError: () => gone })
  await first.page.goto(PAGE_PATH)
  await expect(goneBanner(first.page)).toContainText(fill(rt.gone, { code: ORDER_CODE }))
  await expect(form(first.page)).toHaveCount(0)
  await first.context.close()

  // "Kiểm" mã ô gõ tay.
  const state = { failing: false }
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockPage(page, { checkError: () => (state.failing ? gone : null) })
  await openPage(page)
  state.failing = true
  await form(page).getByRole('textbox', { name: common.yardBlock.transfer.typed }).fill('F6-12-4-1')
  await form(page).getByRole('button', { name: common.yardBlock.transfer.check, exact: true }).click()
  const banner = goneBanner(page).locator('[data-slot="banner"]')
  await expect(banner).toHaveText(fill(rt.gone, { code: ORDER_CODE }))
  await expect(form(page)).toHaveCount(0)
  await expect(banner).toBeFocused()
  await context.close()
})

test('sau lỗi mạng: sửa lý do, hay chọn ô khác, thì "Chọn ô này" gửi yêu cầu mới (Idempotency-Key mới, lý do / ô mới)', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockPage(page, { retarget: () => 'abort' })
  await openPage(page)
  await pickWithReason(page, 2, 'Lý do đầu')
  await submitButton(page).click()
  await expect(formError(page)).toContainText(common.errors.network)

  // Sửa lý do: câu lỗi cũ mất, lần gửi sau là key mới, lý do mới.
  await fillReason(form(page), 'Lý do sửa')
  await expect(formError(page)).toHaveCount(0)
  await submitButton(page).click()
  await expect(formError(page)).toContainText(common.errors.network)
  expect(requests.retargets).toHaveLength(2)
  expect(requests.retargets[1].headers()['idempotency-key']).not.toBe(requests.retargets[0].headers()['idempotency-key'])
  expect(requests.retargets[1].postDataJSON()).toEqual({ target: 'F6-12-2-1', version: 3, reason: 'Lý do sửa' })

  // Chọn ô khác: key mới, ô mới.
  await pickCell(page, 4, 1).click()
  await expect(formError(page)).toHaveCount(0)
  await submitButton(page).click()
  await expect(formError(page)).toContainText(common.errors.network)
  expect(requests.retargets).toHaveLength(3)
  expect(requests.retargets[2].headers()['idempotency-key']).not.toBe(requests.retargets[1].headers()['idempotency-key'])
  expect(requests.retargets[2].postDataJSON()).toEqual({ target: 'F6-12-4-1', version: 3, reason: 'Lý do sửa' })
  await context.close()
})

test('409 ORDER_BLOCKED: câu của máy chủ, bỏ ô đã chọn, đọc lại ô; 422 tại target: câu trong alert, bỏ ô đã chọn', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const blocked = 'Ô phía dưới đang giữ chỗ cho lệnh L-000007 đang tạm dừng.'
  const outside = 'Ô F6-12-2-1 nằm ngoài bãi.'
  const requests = await mockPage(page, {
    retarget: (_request, attempt) =>
      attempt === 1
        ? conflict('ORDER_BLOCKED', blocked)
        : { status: 422, json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { target: [outside] } } },
  })
  await openPage(page)
  await pickWithReason(page, 2)
  const before = requests.slots.length
  await submitButton(page).click()
  await expect(formError(page)).toHaveText(blocked)
  await expect(targetLine(page)).toHaveText(rt.noTarget)
  await expect.poll(() => requests.slots.length).toBeGreaterThan(before)

  await pickCell(page, 2, 1).click()
  await submitButton(page).click()
  await expect(formError(page)).toHaveText(outside)
  await expect(targetLine(page)).toHaveText(rt.noTarget)
  await expect(page).toHaveURL(new RegExp(`${PAGE_PATH}$`))
  await context.close()
})
