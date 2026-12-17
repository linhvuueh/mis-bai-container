import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Request, type Response } from '@playwright/test'

import type { OptimizerInfoOut } from '../src/client/types.gen.ts'
import { containerCheckDigit } from '../src/lib/container-number.ts'
import { selectGateLane } from './gate-lane.ts'
import { fillReason, reasonChoice, reasonText } from './reason.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 4.4 phần B: D5 · Hàng đợi (/hang-doi) của Điều độ/Quản trị và Quản lý.
//
// - Hàng đợi của CSDL dev và CI khác nhau, nên cột, lọc, luật cập nhật trực tiếp ("n lệnh mới" khi
//   đang thao tác, nhãn "Mới", câu aria-live), tạm dừng, trống và lỗi kiểm bằng GET
//   /api/work-orders/queue và GET /api/equipment giả (page.route). Vòng poll dùng page.clock để không
//   phải chờ thật.
// - Một test đi tới API thật (chỉ đọc), không giả: bảng khớp danh sách máy chủ trả cho Điều độ.
// - Ba nút điều chỉnh lệnh (story 4.8 phần B: "Sửa ô đích", "Chuyển RTG", "Hủy lệnh") kiểm bằng POST
//   …/retarget, …/reassign, …/cancel giả, cùng GET /api/blocks và …/target-slots(/check) giả. Không test
//   nào ghi vào CSDL.
//
// Các test chạy nối tiếp. Mỗi vai trò đăng nhập một lần (`sessionOf`), các test sau dùng lại phiên.
// Chữ giao diện đọc từ file dịch; nhãn và câu của máy chủ ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  chipFilter: { clear: string }
  freshness: { refresh: string; paused: string; pausedAt: string }
  loadError: { retry: string }
  reasonField: { label: string; missing: string }
  yardBlock: { transfer: { block: string } }
  shell: { mainNav: string; screens: LabelMap }
  x1: { forbidden: { heading: string } }
  containers: { detail: { held: string } }
  optimizer: { toggle: string; toggleLabel: string; panelLabel: string; reasons: LabelMap }
  queue: {
    error: string
    tableLabel: string
    empty: string
    emptyRtg: string
    emptyNoRtg: string
    total: string
    partial: string
    columns: LabelMap
    noRtg: string
    dash: string
    new: string
    loadTarget: string
    source: LabelMap
    filter: { label: string; all: string; none: string }
    pending: { new: string; update: string }
    announce: { added: string; removed: string; pendingNew: string; pendingUpdate: string }
    pause: string
    resume: string
    actions: {
      column: string
      retarget: string
      retargetLabel: string
      reassign: string
      reassignLabel: string
      cancel: string
      cancelLabel: string
      resume: string
      resumeLabel: string
      started: string
      gone: string
      pinned: string
      awaitingAck: string
      oldTarget: string
      close: string
      retry: string
      reload: string
      retargetPanel: Record<string, string>
      reassignPanel: Record<string, string>
      cancelPanel: Record<string, string>
      resumePanel: Record<string, string>
    }
  }
}
const q = common.queue
const qa = q.actions
const screens = common.shell.screens

type RoleKey = 'DISPATCHER_ADMIN' | 'MANAGER' | 'GATE' | 'CUSTOMER'

const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
  // Đăng nhập ở cỡ máy tính: GATE từ 1024px vào G6 (story 3.5 phần B).
  GATE: { username: 'e2e-vao-thang', home: '/import-co-hai-quan' },
  CUSTOMER: { username: 'e2e-khach-hang', home: '/giao-dich' },
}

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const QUEUE_PATH = '/api/work-orders/queue'
const EQUIPMENT_PATH = '/api/equipment'

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

// ---------------------------------------------------------------------------------------
// Dữ liệu giả, cùng dạng WorkOrderQueueOut
// ---------------------------------------------------------------------------------------

type Status = 'PLANNING' | 'PENDING_APPROVAL' | 'RELEASED' | 'IN_PROGRESS' | 'SUSPENDED'
type Source = 'MANUAL' | 'SUGGESTION' | 'FALLBACK'

const STATUS_LABELS: Record<Status, string> = {
  PLANNING: 'Lập kế hoạch',
  PENDING_APPROVAL: 'Chờ duyệt',
  RELEASED: 'Đã phát hành',
  IN_PROGRESS: 'Đang làm',
  SUSPENDED: 'Tạm dừng',
}

interface ItemJson {
  id: number
  code: string
  kind: string
  kind_label: string
  status: Status
  status_label: string
  container: { id: number; number: string; number_display: string }
  source: ReturnType<typeof slot> | null
  target: ReturnType<typeof slot> | null
  rtg_code: string | null
  rtg_pinned: boolean
  // Máy chủ quyết định nút "Chuyển RTG": được, được nhưng lệnh phải bắt đầu lại, không được.
  reassign: 'ALLOWED' | 'RESTART' | 'LOCKED'
  target_source: Source | null
  priority_reason: string
  issue: string | null
  held: boolean
  // Retro Epic 6 B4: lệnh tạm dừng vì sự cố "Khác", có nút "Tiếp tục lệnh".
  resumable: boolean
  created_at: string
  version: number
  target_change: { from: string; by: string; at: string } | null
  // Story 7.3 phần B: job, nguồn cuối cùng và lý do qua bộ tối ưu; null khi lệnh không qua bộ tối ưu.
  optimizer: OptimizerInfoOut | null
}

function slot(code: string) {
  const [block, bay, row, tier] = code.split('-')
  return { code, block_code: block, bay: Number(bay), row: Number(row), tier: Number(tier) }
}

/** Số container hợp lệ (đúng chữ số kiểm tra) từ sê-ri. */
function containerOf(id: number) {
  const prefix = `TCXU${String(75_950 + id).padStart(6, '0')}`
  const number = `${prefix}${containerCheckDigit(prefix)}`
  return { id: 900 + id, number, number_display: `${number.slice(0, 4)} ${number.slice(4, 10)} ${number.slice(10)}` }
}

function item(id: number, extra: Partial<ItemJson> = {}): ItemJson {
  const status = extra.status ?? 'RELEASED'
  return {
    id,
    code: `L-${String(900 + id).padStart(4, '0')}`,
    kind: 'TRANSFER',
    kind_label: 'Dời container',
    status,
    status_label: STATUS_LABELS[status],
    container: containerOf(id),
    source: slot('F5-31-2-1'),
    target: slot('F6-12-3-1'),
    rtg_code: 'RTG-07',
    rtg_pinned: false,
    reassign: 'ALLOWED',
    target_source: 'MANUAL',
    priority_reason: `Tạo lúc 10:${String(id).padStart(2, '0')}`,
    issue: null,
    held: false,
    resumable: false,
    created_at: '2026-11-29T03:00:00Z',
    version: 1,
    target_change: null,
    optimizer: null,
    ...extra,
  }
}

/** Ba lệnh mẫu, đúng thứ tự máy chủ: lệnh xếp tàu gần cut-off, lệnh tạm dừng chưa có RTG, lệnh dời. */
function sampleItems(): ItemJson[] {
  return [
    item(31, {
      kind: 'LOAD',
      kind_label: 'Xếp tàu',
      status: 'IN_PROGRESS',
      status_label: STATUS_LABELS.IN_PROGRESS,
      reassign: 'LOCKED',
      target_source: 'SUGGESTION',
      priority_reason: 'Cut-off còn 4 giờ 20 phút',
    }),
    item(32, {
      status: 'SUSPENDED',
      status_label: STATUS_LABELS.SUSPENDED,
      rtg_code: null,
      target: null,
      target_source: null,
      issue: 'Vi phạm HC-2: ô F6-12-3-1 đang được giữ cho lệnh L-0930.',
    }),
    item(33, { rtg_code: 'RTG-03', target_source: 'FALLBACK', status: 'PLANNING', status_label: STATUS_LABELS.PLANNING }),
  ]
}

const EQUIPMENT = {
  count: 3,
  items: [
    { id: 3, code: 'RTG-03', type: 'RTG', status: 'ACTIVE', blocks: ['F5'], version: 1 },
    { id: 15, code: 'QC15', type: 'STS', status: 'ACTIVE', blocks: [], version: 1 },
    { id: 7, code: 'RTG-07', type: 'RTG', status: 'MAINTENANCE', blocks: ['F6'], version: 1 },
  ],
}

type EquipmentJson = typeof EQUIPMENT

interface QueueJson {
  count: number
  items: ItemJson[]
}

/** Máy chủ giả: danh sách lệnh đổi được giữa các lần poll; `?rtg=` lọc như máy chủ thật. */
interface FakeServer {
  items: ItemJson[]
  /** Tổng số lệnh trả về (mặc định bằng số dòng sau lọc). */
  count?: number
  status?: number
  /** Danh sách thiết bị (mặc định EQUIPMENT). */
  equipment?: EquipmentJson
}

async function mockQueue(page: Page, server: FakeServer) {
  await page.route(
    (url) => url.pathname === EQUIPMENT_PATH,
    (route) => route.fulfill({ json: server.equipment ?? EQUIPMENT }),
  )
  await page.route(
    (url) => url.pathname === QUEUE_PATH,
    (route) => {
      if (server.status && server.status >= 400) {
        return route.fulfill({
          status: server.status,
          json: { code: 'SERVER_ERROR', message: 'Máy chủ gặp lỗi. Thử lại sau.', fields: {} },
        })
      }
      const rtg = new URL(route.request().url()).searchParams.get('rtg')
      const items = server.items.filter((row) =>
        !rtg ? true : rtg === 'none' ? row.rtg_code === null : row.rtg_code === rtg,
      )
      return route.fulfill({ json: { count: server.count ?? items.length, items } })
    },
  )
}

/** Ghi lại mọi request GET /api/work-orders/queue của trang. */
function recordQueueRequests(page: Page): Request[] {
  const requests: Request[] = []
  page.on('request', (request) => {
    if (isQueue(request)) requests.push(request)
  })
  return requests
}

const isQueue = (request: Request) => new URL(request.url()).pathname === QUEUE_PATH
const isPoll = (request: Request) => request.headers()['x-mis-poll'] === '1'

// ---------------------------------------------------------------------------------------
// Tiện ích
// ---------------------------------------------------------------------------------------

function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const table = (page: Page) => page.getByRole('region', { name: q.tableLabel })
const rows = (page: Page) => table(page).locator('tbody tr')
const codes = (page: Page) => table(page).locator('[data-slot="order-code"]')
const announcement = (page: Page) => page.locator('[data-slot="queue-announcement"]')
const pendingButton = (page: Page) => page.locator('[data-slot="queue-pending"]')
const pauseButton = (page: Page) => page.getByRole('button', { name: q.pause, exact: true })
const resumeButton = (page: Page) => page.getByRole('button', { name: q.resume, exact: true })
const rtgChip = (page: Page) => page.getByRole('button', { name: q.filter.label, exact: true })

const codesOf = (items: readonly ItemJson[]) => items.map((row) => row.code)

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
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

async function openAs(browser: Browser, role: RoleKey, viewport = DESKTOP) {
  const saved = await sessionOf(browser, role)
  const context = await browser.newContext({ viewport, storageState: { cookies: saved, origins: [] } })
  return { context, page: await context.newPage() }
}

/** Dừng đồng hồ của trang (đã `page.clock.install()`, bảng đã có dữ liệu) rồi bấm "Làm mới" và chờ
 *  phản hồi: từ đây giờ chỉ trôi bằng `runFor`, lần poll kế tiếp chạy trong 3 giây (như
 *  e2e/tong-quan-bai.spec.ts). Con trỏ rời khỏi bảng sau khi bấm. */
async function pauseAfterRefresh(page: Page) {
  const now = await page.evaluate<number>('Date.now()')
  await page.clock.pauseAt(new Date(now + 1000))
  const refreshed = page.waitForResponse((response) => isQueue(response.request()) && !isPoll(response.request()))
  await page.getByRole('button', { name: common.freshness.refresh, exact: true }).click()
  await settle(page, await refreshed)
  await page.mouse.move(0, 0)
  await page.evaluate('0')
}

/** Chạy đồng hồ tới khi lần poll kế tiếp xong. */
async function nextPoll(page: Page) {
  const polled = page.waitForResponse((response) => isQueue(response.request()) && isPoll(response.request()))
  await page.clock.runFor(3_001)
  await settle(page, await polled)
}

/** Đồng hồ đứng yên thì react-query (báo kết quả bằng `setTimeout(…, 0)`) cũng đứng: phản hồi về
 *  sau `runFor` thì màn không vẽ lại. Chờ trình duyệt nhận hết thân phản hồi rồi nhích đồng hồ hai
 *  lần (như `nextPoll` của e2e/cabin.spec.ts và `tickUntil` của e2e/tai-khoan.spec.ts). */
async function settle(page: Page, response: Response) {
  await response.finished()
  for (let round = 0; round < 2; round += 1) {
    await page.evaluate('0')
    await page.clock.runFor(25)
  }
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// ---------------------------------------------------------------------------------------
// Cột và thứ tự
// ---------------------------------------------------------------------------------------

test('mở màn: 3 lệnh đúng thứ tự máy chủ, đủ 8 cột; "Chưa có RTG", "—", chip trạng thái, chip nguồn, dòng sự cố', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordQueueRequests(page)
  await mockQueue(page, { items: sampleItems() })
  await page.goto('/hang-doi')
  await expect(heading(page)).toHaveText(screens['hang-doi'])
  await expect(page).toHaveTitle(new RegExp(`^${screens['hang-doi']}`))
  // Mục "Hàng đợi" sau "Tổng quan bãi" và "Kế hoạch tàu" (D3, story 6.2 phần B), đang chọn.
  const navLinks = mainNav(page).getByRole('link')
  await expect(navLinks.nth(2)).toHaveText(screens['hang-doi'])
  await expect(navLinks.nth(2)).toHaveAttribute('aria-current', 'page')

  await expect(codes(page)).toHaveText(codesOf(sampleItems()))
  expect(new URL(requests[0].url()).searchParams.get('limit')).toBe('200')
  expect(new URL(requests[0].url()).searchParams.has('rtg')).toBe(false)
  expect(isPoll(requests[0])).toBe(false)
  await expect(table(page).locator('thead th')).toHaveText([
    q.columns.code,
    q.columns.kind,
    q.columns.container,
    q.columns.route,
    q.columns.rtg,
    q.columns.status,
    q.columns.source,
    q.columns.reason,
    // Điều độ/Quản trị có thêm cột "Thao tác" (story 4.8 phần B).
    qa.column,
  ])

  const [load, suspended, planning] = [rows(page).nth(0), rows(page).nth(1), rows(page).nth(2)]
  const first = sampleItems()[0]
  await expect(load.locator('td')).toHaveText([
    first.code,
    'Xếp tàu',
    first.container.number_display,
    'F5-31-2-1 → F6-12-3-1',
    'RTG-07',
    STATUS_LABELS.IN_PROGRESS,
    q.source.SUGGESTION,
    'Cut-off còn 4 giờ 20 phút',
    new RegExp(`^${qa.retarget}${qa.reassign}${qa.cancel}`),
  ])
  await expect(load.locator('[data-slot="chip"]').first()).toHaveAttribute('data-variant', 'in-progress')

  // Chưa có RTG, chưa có ô đích: "Chưa có RTG", "F5-31-2-1 → —", nguồn "—", dòng sự cố màu cảnh báo.
  await expect(suspended.locator('td').nth(4)).toHaveText(q.noRtg)
  await expect(suspended.locator('[data-slot="order-route"]')).toHaveText(`F5-31-2-1 → ${q.dash}`)
  await expect(suspended.locator('td').nth(6)).toHaveText(q.dash)
  await expect(suspended.locator('[data-slot="chip"][data-variant="paused"]')).toHaveText(STATUS_LABELS.SUSPENDED)
  await expect(suspended.locator('[data-slot="order-issue"]')).toHaveText(
    'Vi phạm HC-2: ô F6-12-3-1 đang được giữ cho lệnh L-0930.',
  )
  await expect(load.locator('[data-slot="order-issue"]')).toHaveCount(0)
  // Không `held`: không chip "Bị giữ" (kể cả dòng tạm dừng có câu sự cố).
  await expect(table(page).locator('[data-slot="order-held"]')).toHaveCount(0)

  // Lập kế hoạch: chip pending (viền đứt); nguồn Dự phòng.
  await expect(planning.locator('[data-slot="chip"][data-variant="pending"]')).toHaveText(STATUS_LABELS.PLANNING)
  await expect(planning.locator('td').nth(6)).toHaveText(q.source.FALLBACK)
  await expect(rows(page).nth(0).locator('td').nth(0)).not.toContainText(q.new)

  // Tổng số; lần tải đầu không đọc câu nào, không có dòng "Mới".
  await expect(page.locator('[data-slot="queue-count"]')).toHaveText(fill(q.total, { count: 3 }))
  await expect(announcement(page)).toHaveText('')
  await expect(table(page).locator('tr[data-new]')).toHaveCount(0)
  await context.close()
})

test('story 6.5 phần B: lệnh xếp tàu bị giữ (`held`) có chip "Bị giữ" ngay trước câu lý do; câu giữ nguyên', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const heldLoad = item(34, {
    kind: 'LOAD',
    kind_label: 'Xếp tàu',
    status: 'PENDING_APPROVAL',
    status_label: STATUS_LABELS.PENDING_APPROVAL,
    rtg_code: null,
    target: null,
    target_source: null,
    priority_reason: 'Cut-off còn 4 giờ 20 phút',
    issue: 'Chưa thông quan.',
    held: true,
  })
  await mockQueue(page, { items: [heldLoad, ...sampleItems()] })
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveText(codesOf([heldLoad, ...sampleItems()]))

  const held = rows(page).nth(0)
  const chip = held.locator('[data-slot="order-held"]')
  await expect(chip).toHaveText(common.containers.detail.held)
  await expect(chip).toHaveAttribute('data-variant', 'blocked')
  await expect(held.locator('[data-slot="order-issue"]')).toHaveText('Chưa thông quan.')
  // Lệnh xếp không có ô đích: "Từ → Đến" ghi "Làn xe · STS" như thẻ cabin.
  await expect(held.locator('[data-slot="order-route"]')).toHaveText(`F5-31-2-1 → ${q.loadTarget}`)
  // Chip đứng ngay trước câu lý do, trong cột "Lý do", dưới dòng ưu tiên.
  const reason = held.locator('td').nth(7)
  await expect(reason.locator('[data-slot="priority-reason"] + [data-slot="order-held"] + [data-slot="order-issue"]')).toHaveCount(1)
  // Dòng khác không có chip.
  await expect(table(page).locator('[data-slot="order-held"]')).toHaveCount(1)
  await context.close()
})

test('story 7.3 phần B: lệnh có đề xuất MIP bị loại mở "Chi tiết tối ưu" thấy job, nguồn cuối cùng, HC-1 và câu; lệnh gán tay không có nút', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const hc1 = 'Vi phạm HC-1: ô F2-5-1-1 đã có container.'
  const rejected = item(35, {
    kind: 'YARD_IN',
    kind_label: 'Hạ bãi',
    source: null,
    target: slot('F1-1-1-1'),
    target_source: 'FALLBACK',
    optimizer: {
      job_code: 'J-000123',
      job_status: 'SUCCEEDED',
      final_source: 'FALLBACK',
      reason_kind: 'MIP_REJECTED',
      hc_violations: [{ code: 'HC-1', message: hc1 }],
      fail_reason: null,
    },
  })
  const manual = item(36)
  await mockQueue(page, { items: [rejected, manual] })
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveText(codesOf([rejected, manual]))

  const toggle = rows(page).nth(0).getByRole('button', { name: fill(common.optimizer.toggleLabel, { code: rejected.code }), exact: true })
  await expect(toggle).toHaveText(common.optimizer.toggle)
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  // Lệnh gán tay không qua bộ tối ưu: không có nút.
  await expect(table(page).locator('[data-slot="optimizer-toggle"]')).toHaveCount(1)

  // Bàn phím: focus nút rồi Enter mở vùng ngay dưới hàng.
  await toggle.focus()
  await page.keyboard.press('Enter')
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  const panel = page.getByRole('region', { name: fill(common.optimizer.panelLabel, { code: rejected.code }), exact: true })
  await expect(panel).toBeVisible()
  await expect(toggle).toHaveAttribute('aria-controls', (await panel.getAttribute('id')) ?? '')
  await expect(panel.locator('[data-slot="optimizer-job"]')).toHaveText('J-000123')
  await expect(panel.locator('[data-slot="optimizer-final-source"]')).toHaveText(q.source.FALLBACK)
  await expect(panel.locator('[data-slot="optimizer-reason"]')).toHaveText(common.optimizer.reasons.MIP_REJECTED)
  await expect(panel.locator('[data-slot="optimizer-violations"] li')).toHaveText([`HC-1 — ${hc1}`])

  // Bấm lại thì đóng.
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await expect(panel).toHaveCount(0)
  await context.close()
})

test('hơn 200 lệnh: "Đang hiện 3/250 lệnh"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockQueue(page, { items: sampleItems(), count: 250 })
  await page.goto('/hang-doi')
  await expect(page.locator('[data-slot="queue-count"]')).toHaveText(fill(q.partial, { shown: 3, count: 250 }))
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Lọc RTG trong URL
// ---------------------------------------------------------------------------------------

test('lọc: chọn RTG-07 thì URL ?rtg=RTG-07, chỉ lệnh RTG-07; không có "Mới", không đọc câu nào', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = recordQueueRequests(page)
  await mockQueue(page, { items: sampleItems() })
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)

  await rtgChip(page).click()
  // Lựa chọn: "Tất cả", RTG theo thứ tự máy chủ (không có STS), "Chưa có RTG".
  const options = page.getByRole('dialog', { name: q.filter.label }).getByRole('button')
  await expect(options).toHaveText([q.filter.all, 'RTG-03', 'RTG-07', q.filter.none])
  await options.filter({ hasText: 'RTG-07' }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('rtg')).toBe('RTG-07')
  await expect(codes(page)).toHaveText([sampleItems()[0].code])
  expect(requests.some((request) => new URL(request.url()).searchParams.get('rtg') === 'RTG-07')).toBe(true)
  await expect(page.getByRole('button', { name: fill(common.chipFilter.clear, { label: q.filter.label, value: 'RTG-07' }) })).toBeFocused()
  await expect(table(page).locator('tr[data-new]')).toHaveCount(0)
  await expect(table(page).locator('[data-slot="new-chip"]')).toHaveCount(0)
  await expect(announcement(page)).toHaveText('')

  // Bỏ lọc: về "Tất cả", cũng không tính là lệnh mới.
  await page.getByRole('button', { name: fill(common.chipFilter.clear, { label: q.filter.label, value: 'RTG-07' }) }).click()
  await expect.poll(() => new URL(page.url()).searchParams.has('rtg')).toBe(false)
  await expect(codes(page)).toHaveCount(3)
  await expect(table(page).locator('tr[data-new]')).toHaveCount(0)
  await expect(announcement(page)).toHaveText('')

  // ?rtg=none: chỉ lệnh chưa có RTG; chip ghi "Chưa có RTG".
  await page.goto('/hang-doi?rtg=none')
  await expect(codes(page)).toHaveText([sampleItems()[1].code])
  await expect(page.getByRole('button', { name: fill(common.chipFilter.clear, { label: q.filter.label, value: q.filter.none }) })).toBeVisible()

  // Giá trị lạ thì bỏ: gọi API không kèm `rtg`.
  const before = requests.length
  await page.goto('/hang-doi?rtg=RTG%2007!')
  await expect(codes(page)).toHaveCount(3)
  expect(requests.length).toBeGreaterThan(before)
  expect(requests.slice(before).every((request) => !new URL(request.url()).searchParams.has('rtg'))).toBe(true)
  await expect(rtgChip(page)).toBeVisible()
  await context.close()
})

test('trống: "Chưa có lệnh nào trong hàng đợi."; có lọc: "Không có lệnh cho RTG-03."', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server: FakeServer = { items: [] }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(page.getByRole('status').filter({ hasText: q.empty })).toBeVisible()
  await expect(table(page)).toHaveCount(0)

  // Có lệnh, nhưng không lệnh nào khớp lọc.
  server.items = sampleItems().filter((row) => row.rtg_code === 'RTG-07')
  await page.goto('/hang-doi?rtg=RTG-03')
  await expect(page.getByRole('status').filter({ hasText: fill(q.emptyRtg, { rtg: 'RTG-03' }) })).toBeVisible()
  await page.goto('/hang-doi?rtg=none')
  await expect(page.getByRole('status').filter({ hasText: q.emptyNoRtg })).toBeVisible()
  await context.close()
})

test('lỗi tải: 500 thì LoadError kèm "Thử lại"; thử lại được thì hiện bảng', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server: FakeServer = { items: sampleItems(), status: 500 }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  const alert = page.getByRole('alert').filter({ hasText: q.error })
  await expect(alert).toBeVisible()
  await expect(alert).toContainText('Máy chủ gặp lỗi. Thử lại sau.')
  await expect(table(page)).toHaveCount(0)

  server.status = undefined
  await alert.getByRole('button', { name: common.loadError.retry, exact: true }).click()
  await expect(codes(page)).toHaveText(codesOf(sampleItems()))
  await expect(page.getByRole('alert').filter({ hasText: q.error })).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Cập nhật trực tiếp
// ---------------------------------------------------------------------------------------

test('không thao tác: lần poll có thêm 2 lệnh thì bảng cập nhật, 2 dòng "Mới" nổi nền, đọc "2 lệnh mới."', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)

  const added = [item(40), item(41)]
  server.items = [added[0], ...sampleItems(), added[1]]
  await nextPoll(page)
  await expect(codes(page)).toHaveText(codesOf(server.items))
  await expect(table(page).locator('tr[data-new]')).toHaveCount(2)
  await expect(rows(page).nth(0).locator('[data-slot="new-chip"]')).toHaveText(q.new)
  await expect(rows(page).nth(4).locator('[data-slot="new-chip"]')).toHaveText(q.new)
  await expect(rows(page).nth(1).locator('[data-slot="new-chip"]')).toHaveCount(0)
  // Nền nổi: ô của dòng mới chạy hoạt ảnh row-arrive 2 giây.
  await expect(rows(page).nth(0).locator('td').first()).toHaveCSS('animation-name', 'row-arrive')
  await expect(rows(page).nth(0).locator('td').first()).toHaveCSS('animation-duration', '2s')
  await expect(announcement(page)).toHaveText(fill(q.announce.added, { count: 2 }) + '.')
  await expect(pendingButton(page)).toHaveCount(0)

  // Lần áp kế tiếp có thay đổi: một lệnh rời hàng đợi; nhãn "Mới" của lần trước mất.
  server.items = server.items.filter((row) => row.id !== 33)
  await nextPoll(page)
  await expect(codes(page)).toHaveCount(4)
  await expect(table(page).locator('[data-slot="new-chip"]')).toHaveCount(0)
  await expect(announcement(page)).toHaveText(fill(q.announce.removed, { count: 1 }) + '.')

  // Lần về giống hệt: im lặng, giữ nguyên câu cũ (không đọc lại).
  await nextPoll(page)
  await expect(announcement(page)).toHaveText(fill(q.announce.removed, { count: 1 }) + '.')
  await context.close()
})

test('giảm chuyển động: dòng mới giữ nền mist 2 giây rồi tắt, không nhạt dần', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.clock.install()
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)
  server.items = [...sampleItems(), item(40)]
  await nextPoll(page)
  await expect(rows(page).nth(3).locator('td').first()).toHaveCSS('animation-name', 'row-arrive-static')
  await expect(rows(page).nth(3).locator('[data-slot="new-chip"]')).toHaveText(q.new)
  await context.close()
})

test('đang focus trong bảng: thứ tự giữ nguyên, nút "2 lệnh mới"; bấm thì áp; rời bảng thì áp', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)

  // Focus vào vùng bảng (bàn phím), có thêm 2 lệnh: bảng giữ 3 dòng cũ, nút chờ trên bảng.
  await table(page).focus()
  server.items = [item(40), ...sampleItems(), item(41)]
  await nextPoll(page)
  await expect(codes(page)).toHaveText(codesOf(sampleItems()))
  await expect(pendingButton(page)).toHaveText(fill(q.pending.new, { count: 2 }))
  // Lần đầu có thay đổi chờ: đọc một câu.
  await expect(announcement(page)).toHaveText(fill(q.announce.pendingNew, { count: 2 }) + '.')
  await expect(table(page)).toBeFocused()

  // Bấm nút: áp, 2 dòng "Mới", focus về bảng (nút biến mất), đọc "2 lệnh mới.".
  await pendingButton(page).click()
  await expect(codes(page)).toHaveText(codesOf(server.items))
  await expect(table(page).locator('[data-slot="new-chip"]')).toHaveCount(2)
  await expect(pendingButton(page)).toHaveCount(0)
  await expect(table(page)).toBeFocused()
  await expect(announcement(page)).toHaveText(fill(q.announce.added, { count: 2 }) + '.')

  // Con trỏ và focus vẫn trong vùng (vừa bấm nút). Chỉ đổi nội dung dòng (trạng thái): áp ngay tại chỗ,
  // không có nút chờ, nhãn "Mới" giữ nguyên.
  server.items = server.items.map((row) =>
    row.id === 33 ? { ...row, status: 'IN_PROGRESS' as const, status_label: STATUS_LABELS.IN_PROGRESS } : row,
  )
  await nextPoll(page)
  await expect(rows(page).nth(3).locator('[data-slot="chip"]').first()).toHaveAttribute('data-variant', 'in-progress')
  await expect(pendingButton(page)).toHaveCount(0)
  await expect(table(page).locator('[data-slot="new-chip"]')).toHaveCount(2)

  // Một lệnh rời hàng đợi: chờ ở nút "Cập nhật bảng", đọc "Có thay đổi đang chờ.".
  const remaining = server.items.filter((row) => row.id !== 31)
  server.items = remaining
  await nextPoll(page)
  await expect(pendingButton(page)).toHaveText(q.pending.update)
  await expect(codes(page)).toHaveCount(5)
  await expect(announcement(page)).toHaveText(q.announce.pendingUpdate + '.')

  // Con trỏ rời vùng nhưng focus còn trong bảng: vẫn chờ. Focus rời bảng: áp; nhãn "Mới" của lần trước
  // mất (có lệnh rời hàng đợi), đọc "1 lệnh rời hàng đợi.".
  await page.mouse.move(0, 0)
  await expect(pendingButton(page)).toHaveText(q.pending.update)
  await pauseButton(page).focus()
  await expect(pendingButton(page)).toHaveCount(0)
  await expect(codes(page)).toHaveText(codesOf(remaining))
  await expect(table(page).locator('[data-slot="new-chip"]')).toHaveCount(0)
  await expect(announcement(page)).toHaveText(fill(q.announce.removed, { count: 1 }) + '.')
  await context.close()
})

test('bàn phím: Enter trên nút "n lệnh mới" thì áp, focus về bảng; bảng thành trống thì focus về câu trống, không kẹt', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)

  await table(page).focus()
  server.items = [...sampleItems(), item(40)]
  await nextPoll(page)
  await pendingButton(page).focus()
  await page.keyboard.press('Enter')
  await expect(codes(page)).toHaveText(codesOf(server.items))
  await expect(table(page)).toBeFocused()

  // Hàng đợi hết lệnh khi focus đang ở bảng: chờ ở nút; áp thì bảng thành câu trống, focus sang câu đó.
  server.items = []
  await nextPoll(page)
  await pendingButton(page).focus()
  await page.keyboard.press('Enter')
  const empty = page.getByRole('status').filter({ hasText: q.empty })
  await expect(empty).toBeVisible()
  await expect(empty).toBeFocused()

  // Focus rời vùng: bảng không còn bị giữ, lần poll sau áp ngay.
  await pauseButton(page).focus()
  server.items = [item(41)]
  await nextPoll(page)
  await expect(codes(page)).toHaveText([item(41).code])
  await expect(pendingButton(page)).toHaveCount(0)
  await context.close()
})

test('con trỏ trong bảng: giữ thứ tự, rời bảng thì áp', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)

  await rows(page).nth(1).hover()
  server.items = [item(40), ...sampleItems()]
  await nextPoll(page)
  await expect(codes(page)).toHaveText(codesOf(sampleItems()))
  await expect(pendingButton(page)).toHaveText(fill(q.pending.new, { count: 1 }))
  await expect(announcement(page)).toHaveText(fill(q.announce.pendingNew, { count: 1 }) + '.')

  await page.mouse.move(0, 0)
  await expect(codes(page)).toHaveText(codesOf(server.items))
  await expect(announcement(page)).toHaveText(fill(q.announce.added, { count: 1 }) + '.')
  await context.close()
})

test('tạm dừng: không còn request poll, "Đã tạm dừng cập nhật lúc HH:MM", không có "Làm mới"; "Tiếp tục" tải ngay', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const requests = recordQueueRequests(page)
  const server: FakeServer = { items: sampleItems() }
  await mockQueue(page, server)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(3)
  await pauseAfterRefresh(page)

  await expect(pauseButton(page)).toHaveAttribute('aria-pressed', 'false')
  await pauseButton(page).click()
  await page.mouse.move(0, 0)
  await expect(resumeButton(page)).toHaveAttribute('aria-pressed', 'true')
  // Giờ (giờ cảng) của dữ liệu đang hiện.
  await expect(page.locator('[data-slot="freshness-paused"]')).toHaveText(
    new RegExp(`^${fill(common.freshness.pausedAt, { time: '\\d{2}:\\d{2}' })}$`),
  )
  await expect(page.getByRole('button', { name: common.freshness.refresh, exact: true })).toHaveCount(0)

  const before = requests.length
  server.items = [item(40), ...sampleItems()]
  await page.clock.runFor(30_000)
  // Chờ việc đang dở (request, render) xong hẳn rồi mới kiểm: không request nào, bảng y nguyên.
  await page.evaluate('0')
  await page.waitForTimeout(500)
  expect(requests.length).toBe(before)
  await expect(codes(page)).toHaveText(codesOf(sampleItems()))

  // Tiếp tục: tải ngay (thao tác người dùng, không gắn header poll), bảng cập nhật.
  const resumed = page.waitForResponse((response) => isQueue(response.request()) && !isPoll(response.request()))
  await resumeButton(page).click()
  await settle(page, await resumed)
  await page.mouse.move(0, 0)
  await expect(pauseButton(page)).toHaveAttribute('aria-pressed', 'false')
  await expect(codes(page)).toHaveText(codesOf(server.items))
  await expect(page.locator('[data-slot="freshness-paused"]')).toHaveCount(0)
  await expect(page.getByRole('button', { name: common.freshness.refresh, exact: true })).toBeVisible()
  // Poll chạy lại theo nhịp.
  await nextPoll(page)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Bố cục
// ---------------------------------------------------------------------------------------

test('9 cột (kể cả "Thao tác") không cuộn ngang ngoài vùng bảng ở 1024px và 1440px (chữ dài)', async ({ browser }) => {
  for (const width of [1024, 1440]) {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN', { width, height: 800 })
    const long = item(50, {
      kind_label: 'Dời container giữa hai block xa nhau',
      status: 'SUSPENDED',
      status_label: 'Tạm dừng · chờ Điều độ chọn ô mới',
      priority_reason: 'Đảo chuyển cho lệnh L-0931',
      issue: 'Container đang bị đè. Vi phạm HC-5: block F5 không phải khu reefer. Chờ lệnh L-0930.',
    })
    await mockQueue(page, { items: [...sampleItems(), long, ...Array.from({ length: 8 }, (_, index) => item(60 + index))] })
    await page.goto('/hang-doi')
    await expect(codes(page)).toHaveCount(12)
    expect(await horizontalOverflow(page), `${width}px`).toBeLessThanOrEqual(0)
    const region = await table(page).evaluate((element) => element.scrollWidth - element.clientWidth)
    expect(region, `${width}px: vùng bảng không cuộn ngang`).toBeLessThanOrEqual(0)
    await context.close()
  }
})

// ---------------------------------------------------------------------------------------
// Vai trò
// ---------------------------------------------------------------------------------------

test('Quản lý xem được D5 (chỉ đọc), mục "Hàng đợi" ngay sau "Tổng quan bãi"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  await mockQueue(page, { items: sampleItems() })
  await page.goto('/bai')
  await mainNav(page).getByRole('link', { name: screens['hang-doi'], exact: true }).click()
  await expect(page).toHaveURL(/\/hang-doi$/)
  await expect(heading(page)).toHaveText(screens['hang-doi'])
  await expect(codes(page)).toHaveText(codesOf(sampleItems()))
  // Nút trong vùng nội dung: chip lọc RTG, "Làm mới", "Tạm dừng cập nhật". Không có nút ghi.
  await expect(page.getByRole('main').getByRole('button')).toHaveText([q.filter.label, common.freshness.refresh, q.pause])
  // Không có cột "Thao tác" (story 4.8 phần B): 8 cột như trước.
  await expect(table(page).locator('thead th')).toHaveCount(8)
  await expect(table(page).locator('thead th').filter({ hasText: qa.column })).toHaveCount(0)
  await context.close()
})

test('GATE và Khách hàng mở /hang-doi thì X1 "không có quyền", không có mục menu, không gọi API hàng đợi', async ({
  browser,
}) => {
  for (const role of ['GATE', 'CUSTOMER'] as const) {
    const { context, page } = await openAs(browser, role)
    const requests = recordQueueRequests(page)
    await page.goto('/hang-doi')
    await expect(heading(page), role).toHaveText(common.x1.forbidden.heading)
    await expect(mainNav(page).getByRole('link', { name: screens['hang-doi'], exact: true }), role).toHaveCount(0)
    expect(requests, role).toHaveLength(0)
    // API chặn Khách hàng (GATE đọc được API hàng đợi, màn của GATE ở epic sau).
    if (role === 'CUSTOMER') expect((await page.request.get(QUEUE_PATH)).status()).toBe(403)
    await context.close()
  }
})

// ---------------------------------------------------------------------------------------
// Điều chỉnh lệnh: Sửa ô đích, Chuyển RTG, Hủy lệnh (story 4.8 phần B)
// ---------------------------------------------------------------------------------------

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const BLOCK_LIST_PATH = '/api/blocks'
const ROWS = 6
const TIERS = 4

/** Ba lệnh cho các test điều chỉnh: L-0931 Đang làm (không chuyển RTG được), L-0933 và L-0934 Đã phát hành (RTG-07). */
function actionItems(): ItemJson[] {
  return [
    item(31, { status: 'IN_PROGRESS', status_label: STATUS_LABELS.IN_PROGRESS, reassign: 'LOCKED' }),
    item(33),
    item(34, { source: slot('F5-40-1-1'), target: slot('F5-42-1-1') }),
  ]
}

/** Thiết bị cho "Chuyển RTG": RTG-03 và RTG-09 hoạt động, RTG-07 (RTG hiện tại) hoạt động, RTG-08 bảo
 *  trì, một STS. */
const FLEET: EquipmentJson = {
  count: 5,
  items: [
    { id: 3, code: 'RTG-03', type: 'RTG', status: 'ACTIVE', blocks: ['F5'], version: 1 },
    { id: 15, code: 'QC15', type: 'STS', status: 'ACTIVE', blocks: [], version: 1 },
    { id: 7, code: 'RTG-07', type: 'RTG', status: 'ACTIVE', blocks: ['F6'], version: 1 },
    { id: 8, code: 'RTG-08', type: 'RTG', status: 'MAINTENANCE', blocks: ['F8'], version: 1 },
    { id: 9, code: 'RTG-09', type: 'RTG', status: 'ACTIVE', blocks: ['F5', 'F6'], version: 1 },
  ],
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

/** Một bay (cùng dạng TransferSlotsOut): tier 1 trống đạt, tier trên HC-2; R1T1 có container (HC-1); ô
 *  trong `held` vừa bị giữ (HC-1). */
function slotsJson(row: ItemJson, block: string, bay: number, held: readonly string[]) {
  const slots = []
  for (let r = 1; r <= ROWS; r += 1) {
    for (let tier = 1; tier <= TIERS; tier += 1) {
      const code = `${block}-${bay}-${r}-${tier}`
      let state = 'EMPTY'
      const violations = []
      if (r === 1 && tier === 1) {
        state = 'OCCUPIED'
        violations.push({ code: 'HC-1', message: `Vi phạm HC-1: ô ${code} đã có container.` })
      } else if (held.includes(code)) {
        state = 'RESERVED'
        violations.push({ code: 'HC-1', message: `Vi phạm HC-1: ô ${code} đang giữ chỗ cho lệnh khác.` })
      } else if (tier > 1) {
        violations.push({ code: 'HC-2', message: `Vi phạm HC-2: ô ${code} sẽ lơ lửng.` })
      }
      slots.push({ slot: slot(code), state, eligible: violations.length === 0, violations, rests_on: null })
    }
  }
  return {
    container: { ...row.container, slot: row.source },
    block_code: block,
    bay,
    rows: ROWS,
    tiers: TIERS,
    tier_limit: TIERS,
    slots,
  }
}

/** Lệnh sau khi lưu (cùng dạng WorkOrderOut). */
function workOrderJson(row: ItemJson, status: string = row.status) {
  return {
    id: row.id,
    code: row.code,
    kind: row.kind,
    status,
    container: row.container,
    target: row.target,
    target_source: row.target_source,
    rtg_code: row.rtg_code,
    version: row.version,
    target_change: row.target_change,
  }
}

type Answer = { status?: number; json?: unknown }
type ActionName = 'retarget' | 'reassign' | 'cancel' | 'resume'

function conflict(code: string, message: string, extra: Record<string, unknown> = {}): Answer {
  return { status: 409, json: { code, message, fields: {}, ...extra } }
}

interface ActionMock {
  /** Trả lời POST theo lần gửi (1, 2, …); không có (undefined) thì làm như máy chủ thật trên `server.items`;
   *  'abort': lỗi mạng. Trả Promise thì POST treo tới khi Promise xong (kiểm trạng thái đang gửi). */
  answer?: Partial<
    Record<ActionName, (request: Request, attempt: number) => Answer | 'abort' | undefined | Promise<Answer | 'abort' | undefined>>
  >
  /** Ô vừa bị giữ (đánh giá lại sau 409). */
  held?: () => readonly string[]
}

/** Giả GET /api/blocks, …/target-slots(/check) và các POST điều chỉnh. Mặc định POST đổi `server.items` như
 *  máy chủ thật (đọc lại hàng đợi thấy thay đổi) và trả WorkOrderOut. */
async function mockActions(page: Page, server: FakeServer, { answer = {}, held = () => [] }: ActionMock = {}) {
  const requests = {
    slots: [] as URL[],
    retarget: [] as Request[],
    reassign: [] as Request[],
    cancel: [] as Request[],
    resume: [] as Request[],
  }
  const rowById = (id: number) => server.items.find((row) => row.id === id)
  await page.route(
    (url) => url.pathname === BLOCK_LIST_PATH,
    (route) => route.fulfill({ json: { count: 2, items: [blockOut('F5'), blockOut('F6')] } }),
  )
  await page.route(
    (url) => /^\/api\/work-orders\/\d+\/target-slots(\/check)?$/.test(url.pathname),
    (route) => {
      const url = new URL(route.request().url())
      const row = rowById(Number(url.pathname.split('/')[3]))!
      if (url.pathname.endsWith('/check')) {
        const code = (url.searchParams.get('slot') ?? '').trim().toUpperCase()
        const [block, bay] = code.split('-')
        const found = slotsJson(row, block, Number(bay), held()).slots.find((entry) => entry.slot.code === code)
        return found
          ? route.fulfill({ json: found })
          : route.fulfill({ status: 422, json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { slot: ['Mã ô sai dạng.'] } } })
      }
      requests.slots.push(url)
      return route.fulfill({
        json: slotsJson(row, url.searchParams.get('block') ?? '', Number(url.searchParams.get('bay')), held()),
      })
    },
  )
  await page.route(
    (url) => /^\/api\/work-orders\/\d+\/(retarget|reassign|cancel|resume)$/.test(url.pathname),
    async (route) => {
      const [, , , id, name] = new URL(route.request().url()).pathname.split('/') as [string, string, string, string, ActionName]
      requests[name].push(route.request())
      const given = await answer[name]?.(route.request(), requests[name].length)
      if (given === 'abort') return route.abort('failed')
      if (given) return route.fulfill({ status: given.status ?? 200, json: given.json })
      const row = rowById(Number(id))!
      const body = route.request().postDataJSON() as { target?: string; rtg_id?: number }
      if (name === 'cancel') {
        server.items = server.items.filter((entry) => entry !== row)
        return route.fulfill({ json: workOrderJson({ ...row, version: row.version + 1 }, 'CANCELLED') })
      }
      if (name === 'resume') {
        const resumed: ItemJson = {
          ...row,
          status: 'RELEASED',
          status_label: STATUS_LABELS.RELEASED,
          issue: null,
          resumable: false,
          version: row.version + 1,
        }
        server.items = server.items.map((entry) => (entry === row ? resumed : entry))
        return route.fulfill({ json: workOrderJson(resumed) })
      }
      const changed: ItemJson =
        name === 'retarget'
          ? { ...row, target: slot(body.target!), target_source: 'MANUAL', version: row.version + 1 }
          : {
              ...row,
              rtg_code: (server.equipment ?? EQUIPMENT).items.find((entry) => entry.id === body.rtg_id)!.code,
              rtg_pinned: true,
              // Lệnh đã bắt đầu thì về lại Đã phát hành (hay vẫn Tạm dừng) ở RTG mới.
              ...(row.reassign === 'RESTART' && row.status === 'IN_PROGRESS'
                ? { status: 'RELEASED' as const, status_label: STATUS_LABELS.RELEASED }
                : {}),
              reassign: 'ALLOWED',
              target_change: null,
              version: row.version + 1,
            }
      server.items = server.items.map((entry) => (entry === row ? changed : entry))
      return route.fulfill({ json: workOrderJson(changed) })
    },
  )
  return requests
}

const panel = (page: Page) => page.locator('[data-slot="queue-action-panel"]')
const rowOf = (page: Page, code: string) =>
  rows(page).filter({ has: page.locator('[data-slot="order-code"]', { hasText: code }) })
const opener = (page: Page, label: string, code: string) =>
  table(page).getByRole('button', { name: fill(label, { code }), exact: true })
const panelButton = (page: Page, name: string) => panel(page).getByRole('button', { name, exact: true })
const reasonSelect = (page: Page) => reasonChoice(panel(page))
const reasonInput = (page: Page) => reasonText(panel(page))
const panelError = (page: Page) => panel(page).locator('[data-slot="queue-action-error"]')
const pickCell = (page: Page, row: number, tier: number) => panel(page).getByRole('grid').locator(`[data-cell="${row}-${tier}"]`)
const toasts = (page: Page) => page.locator('[data-slot="toast"]')

/** Mở D5 của Điều độ với ba lệnh của `actionItems()`. */
async function openActions(browser: Browser, mock: ActionMock = {}, extra: Partial<FakeServer> = {}) {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server: FakeServer = { items: actionItems(), ...extra }
  await mockQueue(page, server)
  const requests = await mockActions(page, server, mock)
  await page.goto('/hang-doi')
  await expect(codes(page)).toHaveCount(server.items.length)
  return { context, page, server, requests }
}

test('Sửa ô đích: khối dưới hàng mở ở bay của ô đích; chọn ô đạt + lý do thì POST một lần kèm Idempotency-Key; khối đóng, toast, hàng hiện ô mới, focus về nút', async ({
  browser,
}) => {
  const { context, page, requests } = await openActions(browser)
  const button = opener(page, qa.retargetLabel, 'L-0933')
  await expect(button).toHaveText(qa.retarget)
  await expect(button).toHaveAttribute('aria-expanded', 'false')
  await button.click()

  await expect(panel(page)).toHaveCount(1)
  await expect(panel(page)).toHaveAttribute('data-action', 'retarget')
  await expect(button).toHaveAttribute('aria-expanded', 'true')
  await expect(button).toHaveAttribute('aria-controls', (await panel(page).getAttribute('id'))!)
  // Khối nằm ngay dưới hàng của nó.
  await expect(rowOf(page, 'L-0933').locator('xpath=following-sibling::tr[1]')).toHaveAttribute('data-slot', 'expanded-row')
  await expect(panel(page).getByRole('heading', { level: 2 })).toHaveText(fill(qa.retargetPanel.heading, { code: 'L-0933' }))
  // Mở sẵn ở F6 bay 12 (ô đích), focus vào control đầu (select block).
  const blockSelect = panel(page).getByRole('combobox', { name: common.yardBlock.transfer.block })
  await expect(blockSelect).toHaveValue('F6')
  await expect(blockSelect).toBeFocused()
  expect(requests.slots[0].pathname).toBe('/api/work-orders/33/target-slots')
  expect(requests.slots[0].searchParams.get('bay')).toBe('12')

  const save = panelButton(page, qa.retargetPanel.submit)
  await expect(save).toHaveAttribute('aria-disabled', 'true')
  await expect(save).toHaveAccessibleDescription(qa.retargetPanel.needTarget)
  await pickCell(page, 2, 1).click()
  await expect(pickCell(page, 2, 1)).toHaveAttribute('aria-selected', 'true')
  await expect(save).toHaveAccessibleDescription(common.reasonField.missing)
  await fillReason(panel(page), '  Ô cũ nằm dưới lối xe  ')
  await expect(save).not.toHaveAttribute('aria-disabled', 'true')
  await save.click()

  await expect(toasts(page)).toHaveText(fill(qa.retargetPanel.done, { code: 'L-0933', slot: 'F6-12-2-1' }))
  await expect(page.locator('[data-slot="toast-region"]')).toHaveAttribute('role', 'status')
  await expect(panel(page)).toHaveCount(0)
  expect(requests.retarget).toHaveLength(1)
  expect(requests.retarget[0].headers()['idempotency-key']).toMatch(UUID)
  expect(requests.retarget[0].postDataJSON()).toEqual({ target: 'F6-12-2-1', version: 1, reason: 'Ô cũ nằm dưới lối xe' })
  // Đọc lại và áp ngay dù focus còn trong bảng.
  await expect(rowOf(page, 'L-0933').locator('[data-slot="order-route"]')).toHaveText('F5-31-2-1 → F6-12-2-1')
  await expect(pendingButton(page)).toHaveCount(0)
  await expect(button).toBeFocused()
  await expect(button).toHaveAttribute('aria-expanded', 'false')
  await context.close()
})

test('Sửa ô đích: ô vừa bị giữ (409 SLOT_TAKEN) thì dòng lỗi trong khối, bỏ ô đã chọn, đọc lại ô; khối giữ mở, giữ lý do', async ({
  browser,
}) => {
  let held: string[] = []
  const message = 'Ô F6-12-2-1 vừa được gán cho lệnh khác. Chọn ô khác.'
  const { context, page, requests } = await openActions(browser, {
    held: () => held,
    answer: {
      retarget: () => {
        held = ['F6-12-2-1']
        return conflict('SLOT_TAKEN', message)
      },
    },
  })
  await opener(page, qa.retargetLabel, 'L-0933').click()
  await pickCell(page, 2, 1).click()
  await fillReason(panel(page), 'Ô cũ nằm dưới lối xe')
  const before = requests.slots.length
  await panelButton(page, qa.retargetPanel.submit).click()

  await expect(panelError(page)).toHaveAttribute('role', 'alert')
  await expect(panelError(page)).toContainText(message)
  await expect(panel(page).locator('[data-slot="transfer-target"]')).toHaveText(qa.retargetPanel.noTarget)
  await expect.poll(() => requests.slots.length).toBeGreaterThan(before)
  await expect(pickCell(page, 2, 1)).toHaveAttribute('aria-disabled', 'true')
  await expect(reasonInput(page)).toHaveValue('Ô cũ nằm dưới lối xe')
  await expect(panel(page)).toHaveCount(1)
  await expect(toasts(page)).toHaveCount(0)
  await context.close()
})

test('Chuyển RTG: chỉ RTG khác đang hoạt động, ghi "RTG-09 · F5, F6"; chọn RTG-09 + lý do thì POST rtg_id của RTG-09; toast, cột RTG "RTG-09 · gán tay"', async ({
  browser,
}) => {
  const { context, page, requests } = await openActions(browser, {}, { equipment: FLEET })
  const button = opener(page, qa.reassignLabel, 'L-0933')
  await button.click()
  await expect(panel(page)).toHaveAttribute('data-action', 'reassign')
  const radios = panel(page).getByRole('radio')
  // Bỏ RTG-07 (RTG hiện tại), RTG-08 (bảo trì) và STS; thứ tự máy chủ.
  await expect(radios).toHaveCount(2)
  await expect(panel(page).locator('fieldset label')).toHaveText(['RTG-03 · F5', 'RTG-09 · F5, F6'])
  await expect(radios.first()).toBeFocused()

  const save = panelButton(page, qa.reassignPanel.submit)
  await expect(save).toHaveAttribute('aria-disabled', 'true')
  await expect(save).toHaveAccessibleDescription(qa.reassignPanel.needRtg)
  await panel(page).getByRole('radio', { name: 'RTG-09 · F5, F6' }).check()
  await fillReason(panel(page), 'RTG-07 đang dồn việc')
  await save.click({ force: true })

  await expect(toasts(page)).toHaveText(fill(qa.reassignPanel.done, { code: 'L-0933', rtg: 'RTG-09' }))
  await expect(panel(page)).toHaveCount(0)
  expect(requests.reassign).toHaveLength(1)
  expect(requests.reassign[0].headers()['idempotency-key']).toMatch(UUID)
  expect(requests.reassign[0].postDataJSON()).toEqual({ rtg_id: 9, version: 1, reason: 'RTG-07 đang dồn việc' })
  await expect(rowOf(page, 'L-0933').locator('td').nth(4)).toHaveText(`RTG-09 · ${qa.pinned}`)
  await expect(button).toBeFocused()
  await context.close()
})

test('Chuyển RTG: không có RTG nào khác đang hoạt động thì một câu, không có nút lưu', async ({ browser }) => {
  const only = { count: 1, items: [{ id: 7, code: 'RTG-07', type: 'RTG', status: 'ACTIVE', blocks: ['F6'], version: 1 }] }
  const { context, page } = await openActions(browser, {}, { equipment: only })
  await opener(page, qa.reassignLabel, 'L-0933').click()
  await expect(panel(page).locator('[data-slot="reassign-none"]')).toHaveText(qa.reassignPanel.none)
  await expect(panelButton(page, qa.reassignPanel.submit)).toHaveCount(0)
  await expect(panel(page).getByRole('radio')).toHaveCount(0)
  await expect(panelButton(page, qa.close)).toBeFocused()
  await context.close()
})

test('lệnh Đang làm: "Chuyển RTG" aria-disabled kèm câu, bấm không mở khối; hai nút kia dùng được; máy chủ vẫn 409 thì câu máy chủ', async ({
  browser,
}) => {
  const message = 'Lệnh L-0933 đang làm, không chuyển RTG được.'
  const { context, page } = await openActions(
    browser,
    { answer: { reassign: () => conflict('INVALID_TRANSITION', message) } },
    { equipment: FLEET },
  )
  const reassign = opener(page, qa.reassignLabel, 'L-0931')
  await expect(reassign).toHaveAttribute('aria-disabled', 'true')
  await expect(reassign).toHaveAccessibleDescription(qa.started)
  await expect(rowOf(page, 'L-0931').locator('[data-slot="action-lock"]')).toHaveText(qa.started)
  await reassign.click({ force: true })
  await expect(panel(page)).toHaveCount(0)
  await expect(reassign).toHaveAttribute('aria-expanded', 'false')
  await expect(opener(page, qa.retargetLabel, 'L-0931')).not.toHaveAttribute('aria-disabled', 'true')
  await expect(opener(page, qa.cancelLabel, 'L-0931')).not.toHaveAttribute('aria-disabled', 'true')
  // Lệnh khác không có câu khóa, khối của nó không nhắc hỏi lái RTG cũ.
  await expect(rowOf(page, 'L-0933').locator('[data-slot="action-lock"]')).toHaveCount(0)

  // Hàng đợi chưa kịp biết lệnh đã bắt đầu: máy chủ trả 409, khối hiện câu của máy chủ, vẫn mở.
  await opener(page, qa.reassignLabel, 'L-0933').click()
  await panel(page).getByRole('radio', { name: 'RTG-03 · F5' }).check()
  await expect(panel(page).locator('[data-slot="reassign-restart"]')).toHaveCount(0)
  await fillReason(panel(page), 'Dồn việc')
  await panelButton(page, qa.reassignPanel.submit).click()
  await expect(panelError(page)).toContainText(message)
  await expect(panel(page)).toHaveCount(1)
  await context.close()
})

test('lệnh hạ bãi Đang làm, ô đích ở block RTG-07 không phụ trách: "Chuyển RTG" mở được, khối nhắc hỏi lái RTG-07; chuyển xong lệnh về Đã phát hành ở RTG-09', async ({
  browser,
}) => {
  const { context, page, requests } = await openActions(browser, {}, {
    equipment: FLEET,
    items: [
      item(36, {
        kind: 'YARD_IN',
        kind_label: 'Hạ bãi',
        status: 'IN_PROGRESS',
        status_label: STATUS_LABELS.IN_PROGRESS,
        source: null,
        target: slot('F5-42-1-1'),
        reassign: 'RESTART',
      }),
    ],
  })
  const button = opener(page, qa.reassignLabel, 'L-0936')
  await expect(button).not.toHaveAttribute('aria-disabled', 'true')
  await expect(rowOf(page, 'L-0936').locator('[data-slot="action-lock"]')).toHaveCount(0)
  await button.click()
  const reminder = panel(page).locator('[data-slot="reassign-restart"]')
  await expect(reminder).toContainText(fill(qa.reassignPanel.restartTitle, { rtg: 'RTG-07' }))
  await expect(reminder).toContainText(qa.reassignPanel.restart)

  await panel(page).getByRole('radio', { name: 'RTG-09 · F5, F6' }).check()
  await fillReason(panel(page), 'Ô đích sang block F5')
  await panelButton(page, qa.reassignPanel.submit).click()
  await expect(toasts(page)).toHaveText(fill(qa.reassignPanel.done, { code: 'L-0936', rtg: 'RTG-09' }))
  expect(requests.reassign[0].postDataJSON()).toEqual({ rtg_id: 9, version: 1, reason: 'Ô đích sang block F5' })
  await expect(rowOf(page, 'L-0936')).toContainText(STATUS_LABELS.RELEASED)
  await expect(rowOf(page, 'L-0936').locator('td').nth(4)).toHaveText(`RTG-09 · ${qa.pinned}`)
  await context.close()
})

test('Hủy lệnh: câu xác nhận đúng mã, container, ô; [Giữ lệnh] đóng không gửi; [Hủy lệnh] POST, toast, hàng rời bảng', async ({
  browser,
}) => {
  const { context, page, requests } = await openActions(browser)
  const number = containerOf(33).number_display
  const button = opener(page, qa.cancelLabel, 'L-0933')
  await button.click()
  await expect(panel(page)).toHaveAttribute('data-action', 'cancel')
  await expect(panel(page).getByRole('heading', { level: 2 })).toHaveText(
    fill(qa.cancelPanel.question, { code: 'L-0933', number, slot: 'F5-31-2-1' }),
  )
  await expect(reasonSelect(page)).toBeFocused()
  // Nút xác nhận là nút ngoại lệ (kiểu nguy hiểm).
  await expect(panelButton(page, qa.cancelPanel.submit)).toHaveAttribute('data-variant', 'exception')

  // [Giữ lệnh]: đóng, không gửi, focus về nút đã mở khối.
  await panelButton(page, qa.cancelPanel.keep).click()
  await expect(panel(page)).toHaveCount(0)
  await expect(button).toBeFocused()
  expect(requests.cancel).toHaveLength(0)

  // Esc cũng đóng.
  await button.click()
  await expect(reasonSelect(page)).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(panel(page)).toHaveCount(0)
  await expect(button).toBeFocused()

  await button.click()
  await fillReason(panel(page), 'Chủ hàng đổi kế hoạch')
  await panelButton(page, qa.cancelPanel.submit).click()
  await expect(toasts(page)).toHaveText(fill(qa.cancelPanel.done, { code: 'L-0933' }))
  expect(requests.cancel).toHaveLength(1)
  expect(requests.cancel[0].headers()['idempotency-key']).toMatch(UUID)
  expect(requests.cancel[0].postDataJSON()).toEqual({ version: 1, reason: 'Chủ hàng đổi kế hoạch' })
  await expect(codes(page)).toHaveText(['L-0931', 'L-0934'])
  await expect(panel(page)).toHaveCount(0)
  // Nút của hàng đã rời: focus về bảng.
  await expect(table(page)).toBeFocused()
  await context.close()
})

test('Tiếp tục lệnh: chỉ có ở lệnh tạm dừng vì sự cố "Khác"; gửi lý do thì lệnh chạy tiếp, nút biến mất, focus về bảng', async ({
  browser,
}) => {
  const { context, page, requests } = await openActions(browser, {}, {
    items: [
      item(33),
      item(36, {
        kind: 'LOAD',
        kind_label: 'Xếp tàu',
        target: null,
        target_source: null,
        status: 'SUSPENDED',
        status_label: STATUS_LABELS.SUSPENDED,
        issue: 'Sự cố khác: Kẹt khóa gù.',
        resumable: true,
      }),
    ],
  })
  await expect(opener(page, qa.resumeLabel, 'L-0933')).toHaveCount(0)
  await opener(page, qa.resumeLabel, 'L-0936').click()
  await expect(panel(page)).toHaveAttribute('data-action', 'resume')
  await expect(panel(page).getByRole('heading', { level: 2 })).toHaveText(fill(qa.resumePanel.heading, { code: 'L-0936' }))
  await fillReason(panel(page), 'Đã dọn vật cản')
  await panelButton(page, qa.resumePanel.submit).click()

  await expect(toasts(page)).toHaveText(fill(qa.resumePanel.done, { code: 'L-0936' }))
  expect(requests.resume).toHaveLength(1)
  expect(requests.resume[0].headers()['idempotency-key']).toMatch(UUID)
  expect(requests.resume[0].postDataJSON()).toEqual({ version: 1, reason: 'Đã dọn vật cản' })
  await expect(rowOf(page, 'L-0936')).toContainText(STATUS_LABELS.RELEASED)
  await expect(opener(page, qa.resumeLabel, 'L-0936')).toHaveCount(0)
  await expect(panel(page)).toHaveCount(0)
  await expect(table(page)).toBeFocused()
  await context.close()
})

test('Hủy lệnh: lệnh không có ô nguồn thì câu bỏ vế "giữ nguyên ở …"', async ({ browser }) => {
  const { context, page } = await openActions(browser, {}, {
    items: [item(35, { source: null, target: slot('F6-12-3-1') })],
  })
  await opener(page, qa.cancelLabel, 'L-0935').click()
  await expect(panel(page).getByRole('heading', { level: 2 })).toHaveText(
    fill(qa.cancelPanel.questionNoSource, { code: 'L-0935', number: containerOf(35).number_display }),
  )
  await context.close()
})

test('thiếu lý do: nút lưu aria-disabled kèm "Cần lý do để lưu", không gửi; máy chủ 422 thì câu dưới ô lý do', async ({
  browser,
}) => {
  const message = 'Cần nhập lý do.'
  const { context, page, requests } = await openActions(browser, {
    answer: { cancel: () => ({ status: 422, json: { code: 'REASON_REQUIRED', message, fields: {} } }) },
  })
  await opener(page, qa.cancelLabel, 'L-0933').click()
  const save = panelButton(page, qa.cancelPanel.submit)
  await expect(save).toHaveAttribute('aria-disabled', 'true')
  await expect(save).toHaveAccessibleDescription(common.reasonField.missing)
  await fillReason(panel(page), '   ')
  await save.click({ force: true })
  expect(requests.cancel).toHaveLength(0)

  await fillReason(panel(page), 'Chủ hàng đổi kế hoạch')
  await save.click()
  await expect(reasonInput(page)).toHaveAccessibleDescription(new RegExp(message))
  await expect(panelError(page)).toHaveCount(0)
  await expect(reasonInput(page)).toHaveValue('Chủ hàng đổi kế hoạch')
  await expect(panel(page)).toHaveCount(1)
  await context.close()
})

test('lệnh cũ (409 STALE_VERSION): câu máy chủ + "Tải lại", lý do giữ; tải lại thì lần gửi sau mang version mới', async ({
  browser,
}) => {
  const message = 'Lệnh vừa được người khác sửa. Tải lại để xem bản mới.'
  // Máy chủ giả do `openActions` tạo; câu trả lời của POST đọc qua đây.
  const holder: { server?: FakeServer } = {}
  const { context, page, requests, server } = await openActions(
    browser,
    {
      answer: {
        reassign: (_, attempt) => {
          if (attempt > 1) return undefined
          // Người khác vừa sửa lệnh: máy chủ đã ở version 2.
          holder.server!.items = holder.server!.items.map((row) => (row.id === 33 ? { ...row, version: 2 } : row))
          return conflict('STALE_VERSION', message)
        },
      },
    },
    { equipment: FLEET },
  )
  holder.server = server
  await opener(page, qa.reassignLabel, 'L-0933').click()
  await panel(page).getByRole('radio', { name: 'RTG-03 · F5' }).check()
  await fillReason(panel(page), 'Dồn việc')
  await panelButton(page, qa.reassignPanel.submit).click()
  await expect(panelError(page)).toContainText(message)
  await expect(reasonInput(page)).toHaveValue('Dồn việc')

  const reloaded = page.waitForResponse((response) => isQueue(response.request()) && !isPoll(response.request()))
  await panelError(page).getByRole('button', { name: qa.reload, exact: true }).click()
  await reloaded
  await expect(panelError(page)).toHaveCount(0)
  await expect(reasonInput(page)).toHaveValue('Dồn việc')
  await expect(panel(page).getByRole('radio', { name: 'RTG-03 · F5' })).toBeChecked()
  await panelButton(page, qa.reassignPanel.submit).click()
  await expect(toasts(page)).toHaveText(fill(qa.reassignPanel.done, { code: 'L-0933', rtg: 'RTG-03' }))
  expect(requests.reassign.map((request) => (request.postDataJSON() as { version: number }).version)).toEqual([1, 2])
  await context.close()
})

test('lỗi mạng: "Thử lại" gửi lại cùng Idempotency-Key', async ({ browser }) => {
  const { context, page, requests } = await openActions(browser, {
    answer: { cancel: (_, attempt) => (attempt === 1 ? 'abort' : undefined) },
  })
  await opener(page, qa.cancelLabel, 'L-0933').click()
  await fillReason(panel(page), 'Chủ hàng đổi kế hoạch')
  await panelButton(page, qa.cancelPanel.submit).click()
  await expect(panelError(page)).toBeVisible()
  await panelError(page).getByRole('button', { name: qa.retry, exact: true }).click()
  await expect(toasts(page)).toHaveText(fill(qa.cancelPanel.done, { code: 'L-0933' }))
  expect(requests.cancel).toHaveLength(2)
  expect(requests.cancel[1].headers()['idempotency-key']).toBe(requests.cancel[0].headers()['idempotency-key'])
  await context.close()
})

test('một khối: khối hàng A mở, bấm nút hàng B thì khối A đóng, khối B mở; bấm lại thì đóng', async ({ browser }) => {
  const { context, page } = await openActions(browser)
  const first = opener(page, qa.cancelLabel, 'L-0933')
  const second = opener(page, qa.retargetLabel, 'L-0934')
  await first.click()
  await expect(panel(page)).toHaveAttribute('data-action', 'cancel')
  await second.click()
  await expect(panel(page)).toHaveCount(1)
  await expect(panel(page)).toHaveAttribute('data-action', 'retarget')
  await expect(table(page).locator('tr[data-slot="expanded-row"]')).toHaveCount(1)
  await expect(rowOf(page, 'L-0934').locator('xpath=following-sibling::tr[1]')).toHaveAttribute('data-slot', 'expanded-row')
  await expect(first).toHaveAttribute('aria-expanded', 'false')
  await expect(second).toHaveAttribute('aria-expanded', 'true')
  await second.click()
  await expect(panel(page)).toHaveCount(0)
  await context.close()
})

test('lệnh rời hàng đợi khi khối đang mở: khối đóng, câu "Lệnh … không còn trong hàng đợi."', async ({ browser }) => {
  const { context, page, server } = await openActions(browser)
  await opener(page, qa.cancelLabel, 'L-0933').click()
  await expect(panel(page)).toHaveCount(1)
  server.items = server.items.filter((row) => row.id !== 33)
  // Vòng poll thật (3 giây).
  await expect(panel(page)).toHaveCount(0, { timeout: 10_000 })
  await expect(page.locator('[data-slot="queue-action-gone"]')).toHaveText(fill(qa.gone, { code: 'L-0933' }))
  await expect(page.locator('[data-slot="queue-action-gone"]')).toHaveAttribute('role', 'status')
  await context.close()
})

test('Sửa ô đích: 409 HC_VIOLATION hiện từng dòng HC, 409 ORDER_BLOCKED hiện câu máy chủ (đều bỏ ô đã chọn, đọc lại ô); 422 tại target hiện câu của trường, bỏ ô đã chọn', async ({
  browser,
}) => {
  const hcLines = ['Vi phạm HC-5: block F6 không phải khu reefer.', 'Vi phạm HC-7: vượt tải trọng chồng tầng.']
  const blocked = 'Ô F6-12-2-1 tựa lên ô giữ chỗ của lệnh L-0930 đang tạm dừng.'
  const fieldMessage = 'Ô F6-12-2-1 nằm ngoài block.'
  const { context, page, requests } = await openActions(browser, {
    answer: {
      retarget: (_, attempt) => {
        if (attempt === 1) {
          return conflict('HC_VIOLATION', 'Ô vi phạm ràng buộc cứng.', {
            hc_violations: [
              { code: 'HC-5', message: hcLines[0] },
              { code: 'HC-7', message: hcLines[1] },
            ],
          })
        }
        if (attempt === 2) return conflict('ORDER_BLOCKED', blocked)
        return {
          status: 422,
          json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { target: [fieldMessage] } },
        }
      },
    },
  })
  await opener(page, qa.retargetLabel, 'L-0933').click()
  await fillReason(panel(page), 'Ô cũ nằm dưới lối xe')
  const targetLine = panel(page).locator('[data-slot="transfer-target"]')
  const save = panelButton(page, qa.retargetPanel.submit)

  // HC_VIOLATION: một dòng cho mỗi vi phạm (không phải câu chung), bỏ ô đã chọn, đọc lại ô.
  await pickCell(page, 2, 1).click()
  let before = requests.slots.length
  await save.click()
  await expect(panelError(page).locator('p')).toHaveText(hcLines)
  await expect(panelError(page)).not.toContainText('Ô vi phạm ràng buộc cứng.')
  await expect(targetLine).toHaveText(qa.retargetPanel.noTarget)
  await expect.poll(() => requests.slots.length).toBeGreaterThan(before)

  // ORDER_BLOCKED: câu của máy chủ, bỏ ô đã chọn, đọc lại ô.
  await pickCell(page, 2, 1).click()
  before = requests.slots.length
  await save.click()
  await expect(panelError(page).locator('p')).toHaveText([blocked])
  await expect(targetLine).toHaveText(qa.retargetPanel.noTarget)
  await expect.poll(() => requests.slots.length).toBeGreaterThan(before)

  // 422 tại target: câu của trường, bỏ ô đã chọn.
  await pickCell(page, 2, 1).click()
  await save.click()
  await expect(panelError(page)).toContainText(fieldMessage)
  await expect(targetLine).toHaveText(qa.retargetPanel.noTarget)
  await expect(reasonInput(page)).toHaveValue('Ô cũ nằm dưới lối xe')
  expect(requests.retarget).toHaveLength(3)
  await expect(panel(page)).toHaveCount(1)
  await context.close()
})

test('đang gửi: nút của mọi hàng aria-disabled, bấm không đổi khối; "Giữ lệnh" và Esc không đóng; phản hồi về thì toast, hết khóa', async ({
  browser,
}) => {
  let release: () => void = () => {}
  const gate = new Promise<void>((resolve) => {
    release = resolve
  })
  const { context, page } = await openActions(browser, {
    answer: {
      cancel: async () => {
        await gate
        return undefined
      },
    },
  })
  await opener(page, qa.cancelLabel, 'L-0933').click()
  await fillReason(panel(page), 'Chủ hàng đổi kế hoạch')
  const submit = panelButton(page, qa.cancelPanel.submit)
  await submit.click()
  // Đang gửi: nút giữ chỗ, đổi chữ thành "Đang hủy…" và `aria-busy`.
  await expect(panelButton(page, qa.cancelPanel.submitting)).toHaveAttribute('aria-busy', 'true')

  const other = opener(page, qa.retargetLabel, 'L-0934')
  await expect(other).toHaveAttribute('aria-disabled', 'true')
  await expect(opener(page, qa.cancelLabel, 'L-0931')).toHaveAttribute('aria-disabled', 'true')
  await other.click({ force: true })
  await expect(panel(page)).toHaveCount(1)
  await expect(panel(page)).toHaveAttribute('data-action', 'cancel')

  const keep = panelButton(page, qa.cancelPanel.keep)
  await expect(keep).toHaveAttribute('aria-disabled', 'true')
  await keep.click({ force: true })
  await expect(panel(page)).toHaveCount(1)
  await keep.focus()
  await page.keyboard.press('Escape')
  await expect(panel(page)).toHaveCount(1)

  release()
  await expect(toasts(page)).toHaveText(fill(qa.cancelPanel.done, { code: 'L-0933' }))
  await expect(panel(page)).toHaveCount(0)
  await expect(other).not.toHaveAttribute('aria-disabled', 'true')
  await context.close()
})

test('đổi lọc RTG khi khối đang mở: khối đóng, không có câu "không còn trong hàng đợi"', async ({ browser }) => {
  const { context, page } = await openActions(browser, {}, { items: [item(33), item(34, { rtg_code: 'RTG-03' })] })
  await opener(page, qa.cancelLabel, 'L-0933').click()
  await expect(panel(page)).toHaveCount(1)
  await rtgChip(page).click()
  await page.getByRole('dialog', { name: q.filter.label }).getByRole('button').filter({ hasText: 'RTG-03' }).click()
  await expect.poll(() => new URL(page.url()).searchParams.get('rtg')).toBe('RTG-03')
  await expect(codes(page)).toHaveText(['L-0934'])
  await expect(panel(page)).toHaveCount(0)
  await expect(page.locator('[data-slot="queue-action-gone"]')).toHaveCount(0)
  await context.close()
})

test('lệnh cũ khi danh sách mới (đổi thứ tự, version mới) đang chờ: "Tải lại" áp danh sách chờ, lần gửi sau mang version mới', async ({
  browser,
}) => {
  const message = 'Lệnh vừa được người khác sửa. Tải lại để xem bản mới.'
  const { context, page, server, requests } = await openActions(
    browser,
    { answer: { reassign: (_, attempt) => (attempt === 1 ? conflict('STALE_VERSION', message) : undefined) } },
    { equipment: FLEET },
  )
  await opener(page, qa.reassignLabel, 'L-0933').click()
  await panel(page).getByRole('radio', { name: 'RTG-03 · F5' }).check()
  await fillReason(panel(page), 'Dồn việc')

  // Người khác sửa L-0933 (version 2) và thứ tự đổi: khối đang mở nên danh sách mới chờ ở nút.
  const [running, stale, last] = server.items
  server.items = [last, { ...stale, version: 2 }, running]
  await expect(pendingButton(page)).toHaveText(q.pending.update, { timeout: 10_000 })
  await expect(codes(page)).toHaveText(['L-0931', 'L-0933', 'L-0934'])

  await panelButton(page, qa.reassignPanel.submit).click()
  await expect(panelError(page)).toContainText(message)
  // Lần đọc lại về đúng bản đang chờ: vẫn áp.
  await panelError(page).getByRole('button', { name: qa.reload, exact: true }).click()
  await expect(panelError(page)).toHaveCount(0)
  await expect(pendingButton(page)).toHaveCount(0)
  await expect(codes(page)).toHaveText(['L-0934', 'L-0933', 'L-0931'])
  await expect(reasonInput(page)).toHaveValue('Dồn việc')
  await panelButton(page, qa.reassignPanel.submit).click()
  await expect(toasts(page)).toHaveText(fill(qa.reassignPanel.done, { code: 'L-0933', rtg: 'RTG-03' }))
  expect(requests.reassign.map((request) => (request.postDataJSON() as { version: number }).version)).toEqual([1, 2])
  await context.close()
})

test('chờ lái xem: hàng có target_change thì chip "Chờ lái xem ô mới" + "Ô cũ F5-31-2-3 · Misu"', async ({ browser }) => {
  const { context, page } = await openActions(browser, {}, {
    items: [
      item(33, { target_change: { from: 'F5-31-2-3', by: 'Misu', at: '2026-12-03T03:00:00Z' } }),
      item(34),
    ],
  })
  const row = rowOf(page, 'L-0933')
  await expect(row.locator('[data-slot="awaiting-ack"]')).toHaveText(qa.awaitingAck)
  await expect(row.locator('[data-slot="awaiting-ack"]')).toHaveAttribute('data-variant', 'warning')
  await expect(row.locator('[data-slot="old-target"]')).toHaveText(`${qa.oldTarget} F5-31-2-3 · Misu`)
  await expect(rowOf(page, 'L-0934').locator('[data-slot="awaiting-ack"]')).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// API thật
// ---------------------------------------------------------------------------------------

test('API thật (chỉ đọc): bảng của Điều độ khớp danh sách máy chủ trả, đúng thứ tự', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  // Danh sách mới nhất trang nhận được (lần tải đầu hay lần poll sau đó).
  const received: QueueJson[] = []
  page.on('response', (response) => {
    if (isQueue(response.request()) && response.status() === 200) {
      void response.json().then((body: QueueJson) => received.push(body))
    }
  })
  await page.goto('/hang-doi')
  await expect.poll(() => received.length).toBeGreaterThan(0)
  const body = received[0]
  expect(body.items.length).toBeLessThanOrEqual(200)
  expect(body.count).toBeGreaterThanOrEqual(body.items.length)
  if (body.count === 0) {
    await expect(page.getByRole('status').filter({ hasText: q.empty })).toBeVisible()
  } else {
    // Không thao tác trong bảng: bảng theo kịp lần đọc mới nhất.
    await page.mouse.move(0, 0)
    await expect(async () => {
      expect(await codes(page).allTextContents()).toEqual(codesOf(received.at(-1)!.items))
    }).toPass({ timeout: 10_000 })
  }
  await context.close()
})
