import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Locator, type Page, type Request } from '@playwright/test'

import type { OptimizerInfoOut, OptimizerJobOut } from '../src/client/types.gen.ts'
import { fillReason, reasonChoice, reasonText } from './reason.ts'

// I/O Matrix story 6.2 phần B: D3 · Kế hoạch tàu của Điều độ/Quản trị (danh sách /ke-hoach-tau, chi tiết
// /ke-hoach-tau/<mã KH>) và phần tô ô giữ chỗ ở D2 (`/bai/<mã>?ke-hoach=KH-…`). Mục "Kế hoạch chờ duyệt"
// của D1 nằm ở e2e/tong-quan-bai.spec.ts.
//
// - Mọi API kế hoạch, block và bay đều giả (page.route): kế hoạch thật cần import danh sách dỡ/xếp và job
//   VESSEL_BATCH, số liệu bãi của CSDL dev và CI khác nhau.
// - Quản lý không có mục "Kế hoạch tàu"; mở URL thì thấy X1 và không gọi API kế hoạch. Ở D2 với
//   `?ke-hoach=` (API trả 403) thì không tô, chỉ có một dòng chữ nhỏ.
//
// Story 6.3 phần B (cuối file): "Sửa dòng" ngay dưới dòng, dòng "thiếu lý do" ở thanh tóm tắt, "Yêu cầu
// tính lại", "Hủy kế hoạch". POST …/items/{id}/retarget, …/recompute, …/cancel, bộ chọn ô của dòng
// (…/target-slots, …/check) và GET /api/blocks đều giả; người không có quyền thì sửa GET /api/me thật
// (bỏ operation id) để thấy nút ẩn.
//
// Story 6.4 phần B (cuối file): "Duyệt N lệnh" / "Phát hành N lệnh còn lại" (POST …/approve giả, mặc định
// phát hành mọi dòng dỡ chờ duyệt có ô đích cho RTG-07, dòng không ô và lệnh xếp ở lại), cột "RTG", "Sửa
// dòng" ở kế hoạch đã duyệt.
//
// Story 6.6 phần C (cuối file, describe "Kế hoạch thay thế"): liên kết kế hoạch cũ/mới ở danh sách và chi
// tiết, ô đề xuất, "thay L-…", banner của kế hoạch cũ có kế hoạch thay thế mở, banner lỗi, câu quá hạn riêng;
// sửa dòng và tính lại bị khóa trước. Mục D1 "Kế hoạch thay thế không có kết quả" nằm ở
// e2e/tong-quan-bai.spec.ts.
//
// Chữ giao diện đọc từ file dịch; câu của máy chủ (nhãn trạng thái, loại lệnh, vấn đề) ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

type LabelMap = Record<string, string>

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { mainNav: string; screens: LabelMap }
  x1: { forbidden: { heading: string } }
  reasonField: { label: string; missing: string }
  queue: { source: LabelMap; actions: LabelMap }
  containers: { detail: { held: string } }
  yardBlock: {
    strip: { label: string }
    viewTable: string
    table: { label: string }
    plan: LabelMap
    transfer: { block: string }
  }
  audit: { actions: LabelMap }
  optimizer: { short: LabelMap; status: LabelMap; planJob: string; planLate: string; planFailed: string; noReason: string }
  vesselPlans: {
    tableLabel: string
    empty: string
    emptyFiltered: string
    showAll: string
    toVesselVisits: string
    partial: string
    showMore: string
    filter: LabelMap
    pause: string
    dash: string
    detail: LabelMap
    summary: LabelMap
    items: { tableLabel: string; empty: string; columns: LabelMap; proposed: string; refused: string; replaces: string }
    replacement: LabelMap & { failures: LabelMap }
    actions: {
      headerLabel: string
      column: string
      editRow: string
      editRowLabel: string
      retarget: LabelMap
      recompute: LabelMap
      cancel: LabelMap
      approve: LabelMap
    }
  }
}
const vp = common.vesselPlans
const yb = common.yardBlock
const screens = common.shell.screens

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }

type RoleKey = 'DISPATCHER_ADMIN' | 'MANAGER'
const SESSIONS: Record<RoleKey, { username: string; home: string }> = {
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', home: '/bai' },
  MANAGER: { username: 'e2e-quan-ly', home: '/bao-cao' },
}

const cookies = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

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

// ---------------------------------------------------------------------------------------
// API giả
// ---------------------------------------------------------------------------------------

const LIST_PATH = '/api/vessel-plans'
const PLAN_PATH = /^\/api\/vessel-plans\/[^/]+$/
const BLOCKS_PATH = '/api/yard/blocks/'
const NOT_FOUND = { code: 'NOT_FOUND', message: 'Không tìm thấy.', fields: {} }
const FORBIDDEN = { code: 'FORBIDDEN', message: 'Tài khoản không có quyền làm việc này.', fields: {} }

const STATUS_LABELS: LabelMap = {
  COMPUTING: 'Đang tạo gợi ý',
  PENDING_APPROVAL: 'Chờ duyệt',
  APPROVED: 'Đã duyệt',
  CANCELLED: 'Đã hủy',
  SUPERSEDED: 'Đã thay thế',
}

function rowJson(code: string, status: string, extra: Record<string, unknown> = {}) {
  return {
    code,
    vessel_visit_id: 7,
    visit_code: 'VAM CO / 1903N',
    status,
    status_label: STATUS_LABELS[status],
    order_count: 4,
    discharge_count: 3,
    load_count: 1,
    created_at: '2026-12-05T02:30:00Z',
    supersedes_code: null as string | null,
    ...extra,
  }
}

const ROWS = [
  rowJson('KH-000013', 'COMPUTING', { order_count: 2, discharge_count: 2, load_count: 0 }),
  rowJson('KH-000012', 'PENDING_APPROVAL'),
  rowJson('KH-000011', 'APPROVED', { visit_code: 'MSC ANNA / 245N' }),
]

function slot(code: string) {
  const [block, bay, row, tier] = code.split('-')
  return { block_code: block, bay: Number(bay), row: Number(row), tier: Number(tier), code }
}

interface ItemJson {
  id: number
  code: string
  kind: string
  kind_label: string
  container: { id: number; number: string; number_display: string }
  status: string
  status_label: string
  target: ReturnType<typeof slot> | null
  target_source: string | null
  issue: { reason_code: string; message: string } | null
  version: number
  rtg_code: string | null
  proposed_target: string | null
  replaces_code: string | null
  // Story 7.3 phần B: lý do qua bộ tối ưu; không có khóa hay null là dòng không qua bộ tối ưu.
  optimizer?: OptimizerInfoOut | null
}

function itemJson(id: number, extra: Partial<ItemJson> = {}): ItemJson {
  return {
    id,
    code: `L-${String(id).padStart(6, '0')}`,
    kind: 'DISCHARGE',
    kind_label: 'Dỡ tàu',
    container: { id: 500 + id, number: 'TCXU0759543', number_display: 'TCXU 075954 3' },
    status: 'PENDING_APPROVAL',
    status_label: 'Chờ duyệt',
    target: null,
    target_source: null,
    issue: null,
    version: 1,
    rtg_code: null,
    proposed_target: null,
    replaces_code: null,
    ...extra,
  }
}

/** Kế hoạch KH-000012 chờ duyệt: ô đích ở F5 (5 ô, bay 31, 33, 40) và F6 (1 ô); một dòng không còn ô;
 *  một lệnh xếp (không có ô đích). Trên bãi giả (`bayJson`, `blockJson`) chỉ một số ô đích còn đang giữ chỗ
 *  cho đúng lệnh của kế hoạch; các ô còn lại phải không được tô. */
const ITEMS = [
  itemJson(931, { target: slot('F6-2-1-1'), target_source: 'SUGGESTION' }),
  itemJson(932, {
    container: { id: 1432, number: 'MSCU1234565', number_display: 'MSCU 123456 5' },
    target: slot('F5-31-5-4'),
    target_source: 'FALLBACK',
  }),
  itemJson(933, {
    container: { id: 1433, number: 'MAEU1234564', number_display: 'MAEU 123456 4' },
    target: slot('F5-31-6-1'),
    target_source: 'MANUAL',
  }),
  itemJson(934, { target: slot('F5-33-1-4'), target_source: 'FALLBACK' }),
  itemJson(935, { issue: { reason_code: 'NO_FEASIBLE_SLOT', message: 'Không còn ô hợp lệ cho container' } }),
  itemJson(936, { kind: 'LOAD', kind_label: 'Xếp tàu' }),
  itemJson(937, { target: slot('F5-31-3-4'), target_source: 'FALLBACK' }),
  itemJson(938, { target: slot('F5-40-1-1'), target_source: 'SUGGESTION' }),
]

type PlanJson = ReturnType<typeof rowJson> & {
  job_deadline: string | null
  fallback_used: boolean
  summary: { order_count: number; edited_count: number; fallback_count: number; warning_count: number }
  items: ItemJson[]
  cancel_count: number
  approve_count: number
  replacement_code: string | null
  failure: { code: string; message: string } | null
  latest_replacement: { code: string; status: string; failure_code: string | null } | null
  gave_up: boolean
  open_replacement: boolean
  job?: OptimizerJobOut | null
}

function detailJson(extra: Partial<PlanJson> = {}): PlanJson {
  return {
    ...rowJson('KH-000012', 'PENDING_APPROVAL', { order_count: 8, discharge_count: 7, load_count: 1 }),
    job_deadline: null,
    fallback_used: false,
    summary: { order_count: 8, edited_count: 1, fallback_count: 3, warning_count: 1 },
    items: ITEMS,
    cancel_count: 8,
    // Mọi dòng còn chờ duyệt (kể cả dòng không ô và lệnh xếp): lần duyệt sẽ xét cả 8.
    approve_count: 8,
    replacement_code: null,
    failure: null,
    latest_replacement: null,
    gave_up: false,
    // Như máy chủ: kế hoạch có `supersedes_code` còn đang tính hay chờ duyệt (test đổi được qua `extra`).
    open_replacement: extra.supersedes_code != null && ['COMPUTING', 'PENDING_APPROVAL'].includes(extra.status ?? 'PENDING_APPROVAL'),
    ...extra,
  }
}

async function mockList(page: Page, respond: (url: URL) => { status?: number; json: unknown }) {
  const requests: URL[] = []
  await page.route(
    (url) => url.pathname === LIST_PATH,
    (route) => {
      const url = new URL(route.request().url())
      requests.push(url)
      const answer = respond(url)
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  return requests
}

/** GET /api/vessel-plans/{code} giả; trả danh sách request đã gọi (để kiểm header poll). */
async function mockPlan(page: Page, respond: (code: string) => { status?: number; json: unknown }) {
  const requests: Request[] = []
  await page.route(
    (url) => PLAN_PATH.test(url.pathname),
    (route) => {
      requests.push(route.request())
      const code = decodeURIComponent(new URL(route.request().url()).pathname.split('/').pop() ?? '')
      const answer = respond(code)
      return route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  return requests
}

const isPoll = (request: Request) => request.headers()['x-mis-poll'] === '1'

// Bãi giả cho D2 (cùng hình bãi mẫu của e2e/block-bay.spec.ts: 6 row × 75 bay × 4 tier).
const YARD_ROWS = 6
const YARD_BAYS = 75
const TIER_LIMIT = 4

function summaryJson(code: string) {
  return {
    code,
    side: code[0],
    direction: 'EXPORT',
    special_zone: 'NONE',
    rows: YARD_ROWS,
    bays: YARD_BAYS,
    tier_limit: TIER_LIMIT,
    capacity: YARD_ROWS * YARD_BAYS * TIER_LIMIT,
    occupied: 0,
    fill_percent: 0,
  }
}

/** Block trống; F5: bay 31 có 3 ô giữ chỗ, bay 33 có 1 (ô đích của KH-000012), bay 40 có ô đích của kế
 *  hoạch nhưng không còn ô giữ chỗ nào (không tô); F6: bay 2 có 1. */
function blockJson(code: string) {
  const reserved: Record<number, number> = code === 'F5' ? { 31: 3, 33: 1 } : code === 'F6' ? { 2: 1 } : {}
  const bays = Array.from({ length: YARD_BAYS }, (_, index) => ({
    bay: index + 1,
    capacity: YARD_ROWS * TIER_LIMIT,
    occupied: 0,
    reserved: reserved[index + 1] ?? 0,
    fill_percent: 0,
  }))
  return { block: summaryJson(code), bays, generated_at: new Date().toISOString() }
}

function reservedCell(code: string, order: number) {
  return {
    slot: slot(code),
    kind: 'RESERVED',
    container: null,
    holder_order_id: order,
    holder_order_code: `L-${String(order).padStart(6, '0')}`,
    buried: false,
    active_order: null,
    position: null,
  }
}

function occupiedCell(code: string) {
  return {
    slot: slot(code),
    kind: 'OCCUPIED',
    container: {
      id: 1901,
      number: 'TCXU0759543',
      number_display: 'TCXU 075954 3',
      serial: '075954',
      kind: 'GP',
      direction: 'IMPORT',
      customs_status: 'CLEARED',
      load_eligible: false,
      deliver_eligible: true,
      held: false,
      held_reasons: [],
      open_alerts: [],
      imdg_class: null,
      set_temperature_c: null,
      pod: null,
      vessel_visit: null,
      vgm_kg: null,
    },
    holder_order_id: null,
    holder_order_code: null,
    buried: false,
    active_order: null,
    position: { cause: 'ORDER', occurred_at: '2026-12-05T03:00:00Z', suggestion_source: null },
  }
}

/** Mặt cắt bay 31 của F5:
 *  - R5T4 giữ chỗ cho L-000932 (ô đích của kế hoạch): tô;
 *  - R6T1 là ô đích của L-000933 nhưng đã có container: không tô;
 *  - R3T4 là ô đích của L-000937 nhưng đang giữ cho lệnh khác (L-000802): không tô;
 *  - R1T1 giữ chỗ cho lệnh lẻ L-000801 (không phải ô đích): không tô. */
function bayJson(code: string, bay: number) {
  const cells =
    code === 'F5' && bay === 31
      ? [
          reservedCell('F5-31-1-1', 801),
          reservedCell('F5-31-3-4', 802),
          reservedCell('F5-31-5-4', 932),
          occupiedCell('F5-31-6-1'),
        ]
      : []
  return {
    bay,
    block: summaryJson(code),
    cells,
    rows: YARD_ROWS,
    tiers: TIER_LIMIT,
    tier_limit: TIER_LIMIT,
    generated_at: new Date().toISOString(),
  }
}

async function mockYard(page: Page) {
  await page.route(
    (url) => url.pathname.startsWith(BLOCKS_PATH),
    (route) => {
      const [code, , bay] = new URL(route.request().url()).pathname.slice(BLOCKS_PATH.length).split('/')
      return route.fulfill({ json: bay === undefined ? blockJson(code) : bayJson(code, Number(bay)) })
    },
  )
}

// ---------------------------------------------------------------------------------------
// Tiện ích trang
// ---------------------------------------------------------------------------------------

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const mainNav = (page: Page) => page.getByRole('navigation', { name: common.shell.mainNav })
const listTable = (page: Page) => page.getByRole('region', { name: vp.tableLabel })
const itemsTable = (page: Page) => page.getByRole('region', { name: vp.items.tableLabel })
const itemRow = (page: Page, code: string) => itemsTable(page).locator(`tbody tr[data-order="${code}"]`)
const filterGroup = (page: Page) => page.getByRole('group', { name: vp.filter.label })
const stripList = (page: Page, code = 'F5') => page.getByRole('list', { name: fill(yb.strip.label, { code, bays: YARD_BAYS }) })

// ---------------------------------------------------------------------------------------
// Danh sách
// ---------------------------------------------------------------------------------------

test('story 7.3 phần B: đầu trang có dòng job tối ưu kèm "Kết quả về muộn"; dòng LATE có dòng phụ "Kết quả về muộn" cạnh chip nguồn', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const late: OptimizerInfoOut = {
    job_code: 'J-000777',
    job_status: 'EXPIRED',
    final_source: 'FALLBACK',
    reason_kind: 'LATE',
    hc_violations: [],
    fail_reason: null,
  }
  const items = [
    itemJson(941, { target: slot('F5-31-5-4'), target_source: 'FALLBACK', optimizer: late }),
    itemJson(942, { kind: 'LOAD', kind_label: 'Xếp tàu' }),
  ]
  await mockPlan(page, () => ({
    json: detailJson({
      items,
      fallback_used: true,
      job: { code: 'J-000777', status: 'EXPIRED', late: true, fail_reason: null, finished_at: '2026-12-05T02:32:00Z' },
    }),
  }))
  await page.goto('/ke-hoach-tau/KH-000012')

  const jobLine = page.locator('[data-slot="plan-job"]')
  await expect(jobLine.locator('[data-slot="plan-job-code"]')).toHaveText('J-000777')
  await expect(jobLine.locator('[data-slot="plan-job-status"]')).toHaveText(common.optimizer.status.EXPIRED)
  await expect(jobLine.locator('[data-slot="plan-job-late"]')).toHaveText(common.optimizer.planLate)
  await expect(jobLine).toContainText(common.optimizer.planJob)

  const note = itemRow(page, 'L-000941').locator('[data-slot="item-optimizer"]')
  await expect(note).toHaveText(common.optimizer.short.LATE)
  await expect(note).toHaveAttribute('data-reason', 'LATE')
  await expect(itemRow(page, 'L-000941').locator('[data-slot="item-source"]')).toHaveText(common.queue.source.FALLBACK)
  // Dòng không qua bộ tối ưu: không có dòng phụ. Banner dự phòng của 6.2 giữ nguyên.
  await expect(itemRow(page, 'L-000942').locator('[data-slot="item-optimizer"]')).toHaveCount(0)
  await expect(page.locator('[data-slot="plan-fallback"]')).toBeVisible()
  await context.close()
})

test('story 7.3 phần B: dòng có đề xuất MIP bị loại hiện "Bị loại: HC-1"; mở bằng bàn phím thấy câu đầy đủ', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const hc1 = 'Vi phạm HC-1: ô F7-5-1-1 đã có container.'
  const items = [
    itemJson(951, {
      target: slot('F5-31-5-4'),
      target_source: 'FALLBACK',
      optimizer: {
        job_code: 'J-000778',
        job_status: 'SUCCEEDED',
        final_source: 'FALLBACK',
        reason_kind: 'MIP_REJECTED',
        hc_violations: [{ code: 'HC-1', message: hc1 }],
        fail_reason: null,
      },
    }),
  ]
  await mockPlan(page, () => ({
    json: detailJson({
      items,
      job: { code: 'J-000778', status: 'SUCCEEDED', late: false, fail_reason: null, finished_at: '2026-12-05T02:31:00Z' },
    }),
  }))
  await page.goto('/ke-hoach-tau/KH-000012')

  await expect(page.locator('[data-slot="plan-job-late"]')).toHaveCount(0)
  const note = itemRow(page, 'L-000951').locator('[data-slot="item-optimizer"]')
  const summary = note.locator('summary')
  await expect(summary).toHaveText(fill(common.optimizer.short.rejected, { codes: 'HC-1' }))
  await expect(note.locator('[data-slot="item-optimizer-violations"]')).toBeHidden()
  await summary.focus()
  await page.keyboard.press('Enter')
  await expect(note.locator('[data-slot="item-optimizer-violations"] li')).toHaveText([`HC-1 — ${hc1}`])
  await context.close()
})

test('story 7.3 phần B: job FAILED kèm lý do hiện "Bộ tối ưu báo lỗi: …"; lý do trống thì chữ thay thế', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let job: OptimizerJobOut = {
    code: 'J-000779',
    status: 'FAILED',
    late: false,
    fail_reason: 'không giải được',
    finished_at: '2026-12-05T02:31:00Z',
  }
  await mockPlan(page, () => ({ json: detailJson({ fallback_used: true, job }) }))
  await page.goto('/ke-hoach-tau/KH-000012')

  const failed = page.locator('[data-slot="plan-job-failed"]')
  await expect(failed).toHaveText(fill(common.optimizer.planFailed, { reason: 'không giải được' }))

  job = { ...job, fail_reason: '   ' }
  await page.reload()
  await expect(failed).toHaveText(fill(common.optimizer.planFailed, { reason: common.optimizer.noReason }))
  await context.close()
})

test('Điều độ: mục "Kế hoạch tàu" ngay sau "Tổng quan bãi"; bảng mã, chuyến, trạng thái, số lệnh; lọc "Chờ duyệt" vào URL và gọi status=PENDING_APPROVAL; link mã giữ lọc', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockList(page, (url) => {
    const status = url.searchParams.get('status')
    const items = status ? ROWS.filter((row) => row.status === status) : ROWS
    return { json: { items, count: items.length } }
  })
  await mockPlan(page, () => ({ json: detailJson() }))
  await page.goto('/bai')
  const links = mainNav(page).getByRole('link')
  await expect(links.nth(0)).toHaveText(screens.bai)
  await expect(links.nth(1)).toHaveText(screens['ke-hoach-tau'])
  await expect(links.nth(2)).toHaveText(screens['hang-doi'])
  await links.nth(1).click()

  await expect(page).toHaveURL(/\/ke-hoach-tau$/)
  await expect(heading(page)).toHaveText(screens['ke-hoach-tau'])
  await expect(links.nth(1)).toHaveAttribute('aria-current', 'page')
  await expect(listTable(page).locator('tbody tr')).toHaveCount(3)
  expect(requests[0].searchParams.get('status')).toBeNull()
  expect(requests[0].searchParams.get('limit')).toBe('50')

  const computing = listTable(page).locator('tbody tr').nth(0)
  await expect(computing.locator('[data-slot=plan-code]')).toHaveText('KH-000013')
  await expect(computing.locator('[data-slot=plan-visit]')).toHaveText('VAM CO / 1903N')
  await expect(computing.locator('[data-slot=plan-status] [data-slot=chip]')).toHaveText('Đang tạo gợi ý')
  await expect(computing.locator('[data-slot=plan-status] [data-variant]')).toHaveAttribute('data-variant', 'in-progress')
  await expect(computing.locator('[data-slot=plan-orders]')).toHaveText('2')
  const pending = listTable(page).locator('tbody tr').nth(1)
  await expect(pending.locator('[data-slot=plan-status] [data-variant]')).toHaveAttribute('data-variant', 'pending')
  await expect(pending.locator('[data-slot=plan-kinds]')).toHaveText('3 / 1')
  await expect(page.getByRole('button', { name: vp.pause, exact: true })).toBeVisible()

  await filterGroup(page).getByRole('button', { name: vp.filter['cho-duyet'], exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau\?trang-thai=cho-duyet$/)
  await expect(listTable(page).locator('tbody tr')).toHaveCount(1)
  expect(requests.at(-1)?.searchParams.get('status')).toBe('PENDING_APPROVAL')
  await expect(filterGroup(page).getByRole('button', { name: vp.filter['cho-duyet'], exact: true })).toHaveAttribute('aria-pressed', 'true')

  await listTable(page).getByRole('link', { name: 'KH-000012', exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau\/KH-000012\?trang-thai=cho-duyet$/)
  await expect(heading(page)).toHaveText('KH-000012')
  // Link về danh sách giữ bộ lọc.
  await page.getByRole('main').getByRole('link', { name: screens['ke-hoach-tau'], exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau\?trang-thai=cho-duyet$/)
  await context.close()
})

test('danh sách trống: câu hướng dẫn kèm link tới Tàu/chuyến; giá trị lọc lạ trong URL coi như "Tất cả"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockList(page, () => ({ json: { items: [], count: 0 } }))
  await page.goto('/ke-hoach-tau?trang-thai=PENDING_APPROVAL')
  const empty = page.locator('[data-slot=plans-empty]')
  await expect(empty).toContainText(vp.empty)
  await expect(empty.getByRole('link', { name: vp.toVesselVisits, exact: true })).toHaveAttribute('href', '/quan-tri/tau-chuyen')
  await expect(filterGroup(page).getByRole('button', { name: vp.filter.all, exact: true })).toHaveAttribute('aria-pressed', 'true')
  expect(requests[0].searchParams.get('status')).toBeNull()
  await context.close()
})

test('"Xem thêm": nạp thêm 50 (limit=100) và dòng "Đang hiện n/tổng"; đổi lọc thì về 50; lọc không có kết quả thì câu riêng và "Xem tất cả kế hoạch"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const total = 120
  const requests = await mockList(page, (url) => {
    const status = url.searchParams.get('status')
    if (status === 'CANCELLED') return { json: { items: [], count: 0 } }
    const limit = Number(url.searchParams.get('limit'))
    const count = status ? 60 : total
    const items = Array.from({ length: Math.min(limit, count) }, (_, index) =>
      rowJson(`KH-${String(1000 - index).padStart(6, '0')}`, status ?? 'PENDING_APPROVAL'),
    )
    return { json: { items, count } }
  })
  await page.goto('/ke-hoach-tau')
  await expect(listTable(page).locator('tbody tr')).toHaveCount(50)
  await expect(page.locator('[data-slot=plans-partial]')).toHaveText(fill(vp.partial, { shown: 50, count: 120 }))
  await page.getByRole('button', { name: vp.showMore, exact: true }).click()
  await expect(listTable(page).locator('tbody tr')).toHaveCount(100)
  expect(requests.at(-1)?.searchParams.get('limit')).toBe('100')
  await expect(page.locator('[data-slot=plans-partial]')).toHaveText(fill(vp.partial, { shown: 100, count: 120 }))

  await filterGroup(page).getByRole('button', { name: vp.filter['cho-duyet'], exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau\?trang-thai=cho-duyet$/)
  await expect(listTable(page).locator('tbody tr')).toHaveCount(50)
  expect(requests.at(-1)?.searchParams.get('limit')).toBe('50')
  expect(requests.at(-1)?.searchParams.get('status')).toBe('PENDING_APPROVAL')

  await filterGroup(page).getByRole('button', { name: vp.filter['da-huy'], exact: true }).click()
  const empty = page.locator('[data-slot=plans-empty]')
  await expect(empty).toContainText(vp.emptyFiltered)
  await empty.getByRole('button', { name: vp.showAll, exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau$/)
  await expect(listTable(page).locator('tbody tr')).toHaveCount(50)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Chi tiết
// ---------------------------------------------------------------------------------------

test('kế hoạch COMPUTING: chip "Đang tạo gợi ý vị trí…" kèm "Tối đa 120 giây"; màn tự cập nhật (poll có x-mis-poll) và khi sang Chờ duyệt thì bảng có ô đích', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  let status: 'COMPUTING' | 'PENDING_APPROVAL' = 'COMPUTING'
  const requests = await mockPlan(page, () =>
    status === 'COMPUTING'
      ? {
          json: detailJson({
            status: 'COMPUTING',
            status_label: STATUS_LABELS.COMPUTING,
            // Hạn job còn ở tương lai: dòng "Tối đa 120 giây".
            job_deadline: '2099-01-01T00:00:00Z',
            summary: { order_count: 8, edited_count: 0, fallback_count: 0, warning_count: 0 },
            items: ITEMS.map((item) => ({ ...item, status: 'PLANNING', status_label: 'Đang lập', target: null, target_source: null, issue: null })),
          }),
        }
      : { json: detailJson() },
  )
  await page.goto('/ke-hoach-tau/KH-000012')
  const computing = page.locator('[data-slot=plan-computing]')
  await expect(computing).toContainText(vp.detail.computing)
  await expect(computing).toContainText(fill(vp.detail.computingLimit, { n: 120 }))
  await expect(computing.locator('[data-variant]').first()).toHaveAttribute('data-variant', 'in-progress')
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-target]')).toHaveText('—')
  // Chưa có ô đích: không có "Xem trên sơ đồ bãi".
  await expect(page.locator('[data-slot=plan-map-link]')).toHaveCount(0)
  expect(isPoll(requests[0])).toBe(false)

  status = 'PENDING_APPROVAL'
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-target]')).toHaveText('F5-31-5-4', { timeout: 10_000 })
  await expect(computing).toHaveCount(0)
  await expect(page.locator('[data-slot=plan-status]')).toHaveText(STATUS_LABELS.PENDING_APPROVAL)
  expect(requests.slice(1).some(isPoll)).toBe(true)
  await context.close()
})

test('kế hoạch COMPUTING đã quá hạn job: dòng "Tối đa 120 giây" đổi thành "Đã quá hạn tính…"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockPlan(page, () => ({
    json: detailJson({ status: 'COMPUTING', status_label: STATUS_LABELS.COMPUTING, job_deadline: '2020-01-01T00:00:00Z' }),
  }))
  await page.goto('/ke-hoach-tau/KH-000012')
  await expect(page.locator('[data-slot=plan-computing-limit]')).toHaveText(vp.detail.computingOverdue)
  await context.close()
})

test('kế hoạch COMPUTING mà MIS đã dừng: chip và câu nhờ hủy, không nói "đang áp dụng luật dự phòng"; vẫn có "Hủy kế hoạch"', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockPlan(page, () => ({
    json: detailJson({
      status: 'COMPUTING',
      status_label: STATUS_LABELS.COMPUTING,
      job_deadline: '2020-01-01T00:00:00Z',
      gave_up: true,
      approve_count: 0,
    }),
  }))
  await page.goto('/ke-hoach-tau/KH-000012')
  const computing = page.locator('[data-slot=plan-computing]')
  await expect(computing).toContainText(vp.detail.gaveUpChip)
  await expect(page.locator('[data-slot=plan-computing-limit]')).toHaveText(vp.detail.gaveUp)
  await expect(page.getByRole('button', { name: vp.actions.cancel.open })).toBeVisible()
  await context.close()
})

test('kế hoạch dùng dự phòng: banner info đúng câu, thanh tóm tắt, chip nguồn, dòng NO_FEASIBLE_SLOT, "Xem trên sơ đồ bãi" mở block nhiều ô đích nhất', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockPlan(page, () => ({ json: detailJson({ fallback_used: true }) }))
  await page.goto('/ke-hoach-tau/KH-000012')

  await expect(heading(page)).toHaveText('KH-000012')
  await expect(page.locator('[data-slot=plan-visit]')).toContainText('VAM CO / 1903N')
  const banner = page.locator('[data-slot=plan-fallback]')
  await expect(banner).toHaveAttribute('data-variant', 'info')
  await expect(banner).toHaveText('Bộ tối ưu không trả kết quả trong 120 giây. Kế hoạch dùng luật dự phòng.')

  const summary = page.getByRole('region', { name: vp.summary.label })
  await expect(summary.locator('[data-slot=summary-orders] [data-slot=summary-value]')).toHaveText('8')
  await expect(summary.locator('[data-slot=summary-edited] [data-slot=summary-value]')).toHaveText('1')
  await expect(summary.locator('[data-slot=summary-fallback] [data-slot=summary-value]')).toHaveText('3')
  await expect(summary.locator('[data-slot=summary-warnings] [data-slot=summary-value]')).toHaveText('1')
  // Có dòng sửa tay, không bản nháp nào thiếu lý do: "đủ lý do".
  await expect(summary.locator('[data-slot=summary-reasons]')).toHaveText(vp.summary.reasonsComplete)
  await expect(summary.locator('dt')).toHaveText([vp.summary.orders, vp.summary.edited, vp.summary.fallback, vp.summary.warnings])

  // Thứ tự máy chủ trả.
  await expect(itemsTable(page).locator('tbody tr [data-slot=item-code]')).toHaveText(ITEMS.map((item) => item.code))
  await expect(itemRow(page, 'L-000931').locator('[data-slot=item-source]')).toHaveText(common.queue.source.SUGGESTION)
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-source]')).toHaveText(common.queue.source.FALLBACK)
  await expect(itemRow(page, 'L-000933').locator('[data-slot=item-source]')).toHaveText(common.queue.source.MANUAL)
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-container]')).toHaveText('MSCU 123456 5')
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-target]')).toHaveText('F5-31-5-4')
  await expect(itemRow(page, 'L-000932').locator('[data-slot=item-status]')).toHaveText('Chờ duyệt')

  const noSlot = itemRow(page, 'L-000935')
  await expect(noSlot.locator('[data-slot=item-target]')).toHaveText('—')
  await expect(noSlot.locator('[data-slot=item-source]')).toHaveCount(0)
  await expect(noSlot.locator('[data-slot=item-issue]')).toHaveText('Không còn ô hợp lệ cho container')
  await expect(noSlot.locator('[data-slot=item-issue]')).toHaveAttribute('data-reason', 'NO_FEASIBLE_SLOT')
  await expect(itemRow(page, 'L-000936')).toContainText('Xếp tàu')

  // Nút duyệt (story 6.4) là nút chính, nêu approve_count; chưa có dòng nào có RTG: không có cột "RTG".
  const approveMain = page.locator('[data-slot=plan-approve] [data-slot=button]')
  await expect(approveMain).toHaveText(fill(vp.actions.approve.submit, { count: 8 }))
  await expect(approveMain).toHaveAttribute('data-variant', 'primary')
  await expect(itemsTable(page).getByRole('columnheader', { name: vp.items.columns.rtg, exact: true })).toHaveCount(0)

  // F5 có 5 ô đích, F6 có 1.
  await expect(page.getByRole('link', { name: vp.detail.viewOnMap, exact: true })).toHaveAttribute('href', '/bai/F5?ke-hoach=KH-000012')
  await context.close()
})

test('story 6.5 phần B: dòng xếp tàu bị giữ (HELD) có chip "Bị giữ" và câu lý do cạnh chip; mã khác giữ câu trong chip', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const heldMessage = 'Container chưa vào bãi.'
  const items = ITEMS.map((item) =>
    item.id === 936 ? { ...item, issue: { reason_code: 'HELD', message: heldMessage } } : item,
  )
  await mockPlan(page, () => ({ json: detailJson({ items }) }))
  await page.goto('/ke-hoach-tau/KH-000012')
  await expect(heading(page)).toHaveText('KH-000012')

  const held = itemRow(page, 'L-000936')
  await expect(held).toContainText('Xếp tàu')
  const chip = held.locator('[data-slot=item-issue]')
  await expect(chip).toHaveText(common.containers.detail.held)
  await expect(chip).toHaveAttribute('data-held', 'true')
  await expect(chip).toHaveAttribute('data-reason', 'HELD')
  await expect(chip).toHaveAttribute('data-variant', 'blocked')
  await expect(held.locator('[data-slot=item-issue-detail]')).toHaveText(heldMessage)

  // Mã khác (NO_FEASIBLE_SLOT): câu nằm trong chip như cũ, không có câu cạnh chip.
  const noSlot = itemRow(page, 'L-000935')
  await expect(noSlot.locator('[data-slot=item-issue]')).toHaveText('Không còn ô hợp lệ cho container')
  await expect(noSlot.locator('[data-slot=item-issue-detail]')).toHaveCount(0)
  await context.close()
})

test('kế hoạch đã hủy: không poll, không có "Xem trên sơ đồ bãi" dù dòng còn ô đích', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockPlan(page, () => ({
    json: detailJson({ status: 'CANCELLED', status_label: STATUS_LABELS.CANCELLED }),
  }))
  await page.goto('/ke-hoach-tau/KH-000012')
  await expect(page.locator('[data-slot=plan-status]')).toHaveText(STATUS_LABELS.CANCELLED)
  await expect(page.locator('[data-slot=plan-map-link]')).toHaveCount(0)
  await page.waitForTimeout(4_000)
  expect(requests.length).toBeGreaterThanOrEqual(1)
  expect(requests.filter(isPoll)).toEqual([])
  await context.close()
})

test('mã viết thường trong URL được chuẩn hóa: h1 và API dùng KH-…', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const requests = await mockPlan(page, () => ({ json: detailJson() }))
  await page.goto('/ke-hoach-tau/kh-000012')
  await expect(heading(page)).toHaveText('KH-000012')
  // h1 lấy mã từ URL (có trước khi đọc xong): chờ yêu cầu đọc kế hoạch.
  await expect.poll(() => requests.length).toBeGreaterThan(0)
  expect(new URL(requests[0].url()).pathname).toBe('/api/vessel-plans/KH-000012')
  await context.close()
})

test('mã không có: "Không tìm thấy kế hoạch này." kèm link về danh sách', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockPlan(page, () => ({ status: 404, json: NOT_FOUND }))
  await mockList(page, () => ({ json: { items: ROWS, count: ROWS.length } }))
  await page.goto('/ke-hoach-tau/KH-999999')
  await expect(page.getByText(vp.detail.notFound, { exact: true })).toBeVisible()
  await page.getByRole('link', { name: vp.detail.backToList, exact: true }).click()
  await expect(page).toHaveURL(/\/ke-hoach-tau$/)
  await expect(heading(page)).toHaveText(screens['ke-hoach-tau'])
  await context.close()
})

// ---------------------------------------------------------------------------------------
// D2 · tô ô giữ chỗ của kế hoạch
// ---------------------------------------------------------------------------------------

test('D2 với ?ke-hoach=: chỉ tô bay có ô đích còn giữ chỗ (dải và bảng), chú thích kèm link block khác; mặt cắt chỉ tô ô đích đang giữ cho lệnh của kế hoạch; đọc kế hoạch đúng một lần', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page)
  const planRequests = await mockPlan(page, () => ({ json: detailJson() }))

  await page.goto('/bai/F5?ke-hoach=kh-000012')
  const note = page.locator('[data-slot=plan-map-note]')
  await expect(note).toContainText(fill(yb.plan.legend, { code: 'KH-000012' }))
  // Bay 31 và 33 có ô đích còn giữ chỗ; bay 40 có ô đích nhưng không còn ô giữ chỗ nào.
  await expect(stripList(page).locator('[data-plan="true"]')).toHaveCount(2)
  await expect(stripList(page).locator('[data-bay="31"]')).toHaveAttribute('data-plan', 'true')
  await expect(stripList(page).locator('[data-bay="33"]')).toHaveAttribute('data-plan', 'true')
  await expect(stripList(page).locator('[data-bay="40"]')).not.toHaveAttribute('data-plan', 'true')
  await expect(stripList(page).locator('[data-bay="32"]')).not.toHaveAttribute('data-plan', 'true')
  await expect(stripList(page).locator('[data-bay="31"]')).toHaveAccessibleName(/kế hoạch KH-000012$/)
  // Kế hoạch còn ô ở F6: link giữ `ke-hoach`.
  await expect(note.locator('[data-slot=plan-other-block]')).toHaveCount(1)
  await expect(note.locator('[data-slot=plan-other-block]')).toHaveAttribute('href', /^\/bai\/F6\?.*ke-hoach=KH-000012/)

  // Dạng bảng: hàng của bay 31 và 33 được tô, bay 40 thì không.
  await page.getByRole('button', { name: yb.viewTable, exact: true }).click()
  const bayTable = page.getByRole('region', { name: fill(yb.table.label, { code: 'F5', bays: YARD_BAYS }) })
  await expect(bayTable.locator('tbody tr[data-plan="true"]')).toHaveCount(2)
  await expect(bayTable.locator('tbody tr[data-bay="31"]')).toHaveAttribute('data-plan', 'true')
  await expect(bayTable.locator('tbody tr[data-bay="40"]')).not.toHaveAttribute('data-plan', 'true')
  await expect(bayTable.locator('tbody tr[data-bay="31"] [data-slot=bay-plan-mark]')).toHaveText(
    fill(yb.plan.tableMark, { code: 'KH-000012' }),
  )

  // Sang mặt cắt bay 31: URL giữ `ke-hoach`. Chỉ R5T4 (giữ cho L-000932) được tô; R6T1 (ô đích đã có
  // container), R3T4 (ô đích đang giữ cho lệnh khác), R1T1 (ô giữ chỗ của lệnh lẻ) thì không.
  await bayTable.getByRole('link', { name: 'Bay 31', exact: true }).click()
  await expect(page).toHaveURL(/\/bai\/F5\/31\?.*ke-hoach=KH-000012/)
  const grid = page.getByRole('grid')
  await expect(grid.locator('[data-cell="5-4"]')).toHaveAttribute('data-plan', 'true')
  await expect(grid.locator('[data-plan="true"]')).toHaveCount(1)
  await expect(grid.locator('[data-cell="6-1"]')).toHaveAttribute('data-state', 'occupied')
  await expect(grid.locator('[data-cell="3-4"]')).toHaveAttribute('data-state', 'reserved')
  await expect(grid.locator('[data-cell="5-4"]')).toHaveAccessibleName(/kế hoạch KH-000012$/)
  await expect(page.locator('[data-slot=plan-map-note]')).toContainText(fill(yb.plan.legend, { code: 'KH-000012' }))

  // Không poll kế hoạch; block → bay dùng lại bản đã đọc: đúng một request cho lần mở trang này.
  await page.waitForTimeout(3_500)
  expect(planRequests).toHaveLength(1)
  expect(isPoll(planRequests[0])).toBe(false)
  await context.close()
})

test('D2 với ?ke-hoach=: kế hoạch đang tạo gợi ý, đã hủy, đã được thay thế không tô gì, chỉ một câu theo trạng thái; chờ duyệt mà chưa có ô đích thì "chưa có ô giữ chỗ"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page)
  const cases = [
    { code: 'KH-000021', status: 'COMPUTING', key: 'computing' },
    { code: 'KH-000022', status: 'CANCELLED', key: 'cancelled' },
    { code: 'KH-000023', status: 'SUPERSEDED', key: 'superseded' },
  ] as const
  await mockPlan(page, (code) => {
    const entry = cases.find((item) => item.code === code)
    if (entry) return { json: detailJson({ code, status: entry.status, status_label: entry.status }) }
    // KH-000024: chờ duyệt, mọi dòng chưa có ô đích.
    return { json: detailJson({ code, items: ITEMS.map((item) => ({ ...item, target: null, target_source: null })) }) }
  })
  for (const entry of cases) {
    await page.goto(`/bai/F5?ke-hoach=${entry.code}`)
    const line = page.locator('[data-slot=plan-map-status]')
    await expect(line, entry.status).toHaveText(fill(yb.plan[entry.key], { code: entry.code }))
    await expect(line).toHaveAttribute('data-status', entry.status)
    await expect(stripList(page).locator('[data-bay]')).toHaveCount(YARD_BAYS)
    await expect(page.locator('[data-plan="true"]'), entry.status).toHaveCount(0)
    await expect(page.locator('[data-slot=plan-map-note]')).toHaveCount(0)
  }
  // Mặt cắt cũng không tô ô của kế hoạch đã hủy, dù ô đích còn trong dữ liệu.
  await page.goto('/bai/F5/31?ke-hoach=KH-000022')
  await expect(page.locator('[data-slot=plan-map-status]')).toHaveText(fill(yb.plan.cancelled, { code: 'KH-000022' }))
  await expect(page.getByRole('grid').locator('[data-cell="5-4"]')).toHaveAttribute('data-state', 'reserved')
  await expect(page.locator('[data-plan="true"]')).toHaveCount(0)

  await page.goto('/bai/F5?ke-hoach=KH-000024')
  await expect(page.locator('[data-slot=plan-map-status]')).toHaveText(fill(yb.plan.noTargets, { code: 'KH-000024' }))
  await expect(page.locator('[data-plan="true"]')).toHaveCount(0)
  await context.close()
})

test('D2 với ?ke-hoach=: kế hoạch không có (404) và lỗi máy chủ (500) có câu riêng, không tô, sơ đồ vẫn hiện', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page)
  await mockPlan(page, (code) =>
    code === 'KH-999999'
      ? { status: 404, json: NOT_FOUND }
      : { status: 500, json: { code: 'SERVER_ERROR', message: 'Máy chủ gặp lỗi. Thử lại sau.', fields: {} } },
  )
  await page.goto('/bai/F5?ke-hoach=KH-999999')
  await expect(page.locator('[data-slot=plan-map-error]')).toHaveText(fill(yb.plan.notFound, { code: 'KH-999999' }))
  await expect(stripList(page).locator('[data-bay]')).toHaveCount(YARD_BAYS)
  await expect(page.locator('[data-plan="true"]')).toHaveCount(0)

  await page.goto('/bai/F5?ke-hoach=KH-000012')
  await expect(page.locator('[data-slot=plan-map-error]')).toHaveText(fill(yb.plan.error, { code: 'KH-000012' }))
  await expect(page.locator('[data-plan="true"]')).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Quản lý
// ---------------------------------------------------------------------------------------

test('Quản lý: không có mục "Kế hoạch tàu"; /ke-hoach-tau và chi tiết là X1, không gọi API kế hoạch; D2 ?ke-hoach= (403) không tô, có câu "không có quyền"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'MANAGER')
  const calls: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.pathname === LIST_PATH || PLAN_PATH.test(url.pathname)) calls.push(url.pathname)
  })
  await page.goto('/bai')
  await expect(heading(page)).toHaveText(screens.bai)
  await expect(mainNav(page).locator('a[href^="/ke-hoach-tau"]')).toHaveCount(0)
  for (const path of ['/ke-hoach-tau', '/ke-hoach-tau/KH-000012']) {
    await page.goto(path)
    await expect(heading(page), path).toHaveText(common.x1.forbidden.heading)
  }
  expect(calls).toEqual([])

  await mockYard(page)
  const planRequests = await mockPlan(page, () => ({ status: 403, json: FORBIDDEN }))
  await page.goto('/bai/F5?ke-hoach=KH-000012')
  await expect(stripList(page).locator('[data-bay]')).toHaveCount(YARD_BAYS)
  await expect(page.locator('[data-slot=plan-map-error]')).toHaveText(fill(yb.plan.forbidden, { code: 'KH-000012' }))
  await expect(page.locator('[data-plan="true"]')).toHaveCount(0)
  await expect(page.locator('[data-slot=plan-map-note]')).toHaveCount(0)
  expect(planRequests).toHaveLength(1)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Story 6.3 phần B: sửa dòng, tính lại, hủy kế hoạch
// ---------------------------------------------------------------------------------------

const qa = vp.actions
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const BLOCK_LIST_PATH = '/api/blocks'
const ITEM_SLOTS_PATH = /^\/api\/vessel-plans\/([^/]+)\/items\/(\d+)\/target-slots(\/check)?$/
const ACTION_PATH = /^\/api\/vessel-plans\/([^/]+)\/(recompute|cancel|approve|items\/(\d+)\/retarget)$/
const PICK_TIERS = 4

type Answer = { status?: number; json?: unknown }
type PlanActionName = 'retarget' | 'recompute' | 'cancel' | 'approve'

function conflict(code: string, message: string): Answer {
  return { status: 409, json: { code, message, fields: {} } }
}

function blockOut(code: string) {
  return {
    code,
    direction: 'EXPORT',
    special_zone: 'NONE',
    rows: YARD_ROWS,
    bays: YARD_BAYS,
    tiers: PICK_TIERS,
    tier_limit: PICK_TIERS,
    reefer_plugs: 0,
    layout_version: 1,
    is_code_locked: true,
  }
}

/** Một bay (cùng dạng PlanItemSlotsOut: container còn trên tàu, không có ô nguồn): tier 1 trống đạt, tier
 *  trên HC-2; R1T1 có container (HC-1); ô trong `held` vừa bị giữ (HC-1). */
function itemSlotsJson(row: ItemJson, block: string, bay: number, held: readonly string[]) {
  const slots = []
  for (let r = 1; r <= YARD_ROWS; r += 1) {
    for (let tier = 1; tier <= PICK_TIERS; tier += 1) {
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
  return { container: row.container, block_code: block, bay, rows: YARD_ROWS, tiers: PICK_TIERS, tier_limit: PICK_TIERS, slots }
}

interface PlanServer {
  plan: PlanJson
}

interface PlanActionMock {
  /** Trả lời POST theo lần gửi; không có thì làm như máy chủ thật trên `server.plan`. */
  answer?: Partial<Record<PlanActionName, (request: Request, attempt: number) => Answer | undefined>>
  /** Ô vừa bị giữ (đánh giá lại sau 409). */
  held?: () => readonly string[]
  /** Giữ POST lại (chưa trả lời) tới khi promise xong; câu trả lời tính sau khi thả. */
  hold?: Partial<Record<PlanActionName, Promise<void>>>
}

/** Dòng "duyệt sẽ xét" của kế hoạch giả: lệnh chưa phát hành (Đang lập, Chờ duyệt), như `approve_count` của
 *  máy chủ. */
function unreleasedCount(items: readonly ItemJson[]): number {
  return items.filter((item) => item.status === 'PENDING_APPROVAL' || item.status === 'PLANNING').length
}

/** Dòng duyệt giả phát hành được: dòng dỡ chờ duyệt có ô đích, không mang vi phạm HC (máy chủ kiểm lại HC và
 *  giữ dòng đó lại). */
function releasable(item: ItemJson): boolean {
  return (
    item.status === 'PENDING_APPROVAL' &&
    item.kind === 'DISCHARGE' &&
    item.target !== null &&
    !(item.issue?.reason_code.startsWith('HC_') ?? false)
  )
}

/** Tạo một promise thả được bằng tay (giữ POST trong `PlanActionMock.hold`). */
function gate(): { promise: Promise<void>; release: () => void } {
  let release = () => {}
  const promise = new Promise<void>((resolve) => {
    release = resolve
  })
  return { promise, release }
}

/** Giả GET chi tiết (đọc `server.plan`), GET /api/blocks, bộ chọn ô của dòng và bốn POST. Mặc định POST đổi
 *  `server.plan` như máy chủ thật (đọc lại chi tiết thấy thay đổi). Duyệt: dòng dỡ chờ duyệt có ô đích được
 *  phát hành cho RTG-07; dòng không ô, dòng mang vi phạm HC và lệnh xếp (container chưa vào bãi) ở lại; kế
 *  hoạch sang Đã duyệt khi có lệnh phát hành; không còn dòng nào chưa phát hành thì 409. */
async function mockPlanActions(page: Page, server: PlanServer, { answer = {}, held = () => [], hold = {} }: PlanActionMock = {}) {
  const requests = {
    detail: await mockPlan(page, () => ({ json: server.plan })),
    slots: [] as URL[],
    retarget: [] as Request[],
    recompute: [] as Request[],
    cancel: [] as Request[],
    approve: [] as Request[],
  }
  const rowById = (id: number) => server.plan.items.find((row) => row.id === id)!
  await page.route(
    (url) => url.pathname === BLOCK_LIST_PATH,
    (route) => route.fulfill({ json: { count: 2, items: [blockOut('F5'), blockOut('F6')] } }),
  )
  await page.route(
    (url) => ITEM_SLOTS_PATH.test(url.pathname),
    (route) => {
      const url = new URL(route.request().url())
      const [, , id, check] = ITEM_SLOTS_PATH.exec(url.pathname)!
      const row = rowById(Number(id))
      if (check) {
        const code = (url.searchParams.get('slot') ?? '').trim().toUpperCase()
        const [block, bay] = code.split('-')
        const found = itemSlotsJson(row, block, Number(bay), held()).slots.find((entry) => entry.slot.code === code)
        return found
          ? route.fulfill({ json: found })
          : route.fulfill({ status: 422, json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { slot: ['Mã ô sai dạng.'] } } })
      }
      requests.slots.push(url)
      return route.fulfill({
        json: itemSlotsJson(row, url.searchParams.get('block') ?? '', Number(url.searchParams.get('bay')), held()),
      })
    },
  )
  await page.route(
    (url) => ACTION_PATH.test(url.pathname),
    async (route) => {
      const [, , action, id] = ACTION_PATH.exec(new URL(route.request().url()).pathname)!
      const name: PlanActionName = action === 'recompute' || action === 'cancel' || action === 'approve' ? action : 'retarget'
      requests[name].push(route.request())
      const attempt = requests[name].length
      await hold[name]
      const given = answer[name]?.(route.request(), attempt)
      if (given) return route.fulfill({ status: given.status ?? 200, json: given.json })
      const plan = server.plan
      if (name === 'retarget') {
        const row = rowById(Number(id))
        const body = route.request().postDataJSON() as { target: string }
        const changed = { ...row, target: slot(body.target), target_source: 'MANUAL', issue: null, version: row.version + 1 }
        const edited = row.target_source === 'MANUAL' ? 0 : 1
        server.plan = {
          ...plan,
          items: plan.items.map((entry) => (entry === row ? changed : entry)),
          summary: { ...plan.summary, edited_count: plan.summary.edited_count + edited },
        }
        return route.fulfill({ json: changed })
      }
      if (name === 'approve') {
        if (unreleasedCount(plan.items) === 0) return route.fulfill(conflict('INVALID_TRANSITION', 'Không còn lệnh nào chờ phát hành.'))
        let released = 0
        const items = plan.items.map((entry) => {
          if (!releasable(entry)) return entry
          released += 1
          return { ...entry, status: 'RELEASED', status_label: 'Đã phát hành', rtg_code: 'RTG-07', issue: null, version: entry.version + 1 }
        })
        const kept = unreleasedCount(items)
        const status = released > 0 ? 'APPROVED' : plan.status
        // Đã duyệt thì không còn hủy được (cancel_count 0); vẫn chờ duyệt thì giữ nguyên.
        const cancelCount = status === 'APPROVED' ? 0 : plan.cancel_count
        server.plan = { ...plan, status, status_label: STATUS_LABELS[status], items, approve_count: kept, cancel_count: cancelCount }
        return route.fulfill({ json: { plan: server.plan, released_count: released, kept_count: kept } })
      }
      server.plan =
        name === 'recompute'
          ? { ...plan, status: 'COMPUTING', status_label: STATUS_LABELS.COMPUTING, job_deadline: '2099-01-01T00:00:00Z', approve_count: 0 }
          : {
              ...plan,
              status: 'CANCELLED',
              status_label: STATUS_LABELS.CANCELLED,
              cancel_count: 0,
              approve_count: 0,
              items: plan.items.map((entry) => ({ ...entry, status: 'CANCELLED', status_label: 'Đã hủy' })),
            }
      return route.fulfill({ json: server.plan })
    },
  )
  return requests
}

/** Mở D3 của KH-000012 (Điều độ) với kế hoạch `plan` (mặc định chờ duyệt, ITEMS). */
async function openPlanActions(browser: Browser, mock: PlanActionMock = {}, plan: PlanJson = detailJson()) {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const server: PlanServer = { plan }
  const requests = await mockPlanActions(page, server, mock)
  await page.goto('/ke-hoach-tau/KH-000012')
  await expect(itemsTable(page).locator('tbody tr[data-order]')).toHaveCount(plan.items.length)
  return { context, page, server, requests }
}

const editButton = (page: Page, code: string) =>
  itemsTable(page).getByRole('button', { name: fill(qa.editRowLabel, { code }), exact: true })
const editPanel = (page: Page, code: string) =>
  itemRow(page, code).locator('xpath=following-sibling::tr[1]').locator('[data-slot=plan-action-panel]')
const panelButton = (panel: Locator, name: string) => panel.getByRole('button', { name, exact: true })
const reasonSelect = (panel: Locator) => reasonChoice(panel)
const reasonInput = (panel: Locator) => reasonText(panel)
const pickCell = (panel: Locator, row: number, tier: number) => panel.getByRole('grid').locator(`[data-cell="${row}-${tier}"]`)
const panelError = (panel: Locator) => panel.locator('[data-slot="queue-action-error"]')
const toasts = (page: Page) => page.locator('[data-slot="toast"]')
const summaryReasons = (page: Page) => page.getByRole('region', { name: vp.summary.label }).locator('[data-slot=summary-reasons]')
const actionsGroup = (page: Page) => page.getByRole('group', { name: qa.headerLabel })
const recomputeButton = (page: Page) => actionsGroup(page).getByRole('button', { name: qa.recompute.submit, exact: true })
const cancelOpener = (page: Page) => page.locator('[data-slot=plan-cancel-open]')
const cancelPanel = (page: Page) => page.locator('[data-slot=plan-action-panel][data-action=cancel]')

test('Sửa dòng: panel ngay dưới dòng, mở ở bay của ô đích; chọn ô đạt + lý do thì POST một lần đúng body kèm Idempotency-Key; panel đóng, toast, dòng thành "Thủ công"', async ({
  browser,
}) => {
  const { context, page, requests } = await openPlanActions(browser)
  // Cột "Thao tác": nút chỉ ở dòng dỡ chờ duyệt (không ở lệnh xếp).
  await expect(itemsTable(page).getByRole('columnheader', { name: qa.column, exact: true })).toBeVisible()
  await expect(itemRow(page, 'L-000936').locator('[data-slot=item-edit]')).toHaveCount(0)
  const button = editButton(page, 'L-000931')
  await expect(button).toHaveText(qa.editRow)
  await expect(button).toHaveAttribute('aria-expanded', 'false')
  await button.click()

  const panel = editPanel(page, 'L-000931')
  await expect(panel).toHaveCount(1)
  await expect(button).toHaveAttribute('aria-expanded', 'true')
  await expect(button).toHaveAttribute('aria-controls', (await panel.getAttribute('id'))!)
  await expect(panel.getByRole('heading', { level: 2 })).toHaveText(fill(qa.retarget.heading, { code: 'L-000931' }))
  await expect(panel.locator('[data-slot=plan-edit-intro]')).toHaveText(
    fill(qa.retarget.intro, { number: 'TCXU 075954 3', slot: 'F6-2-1-1' }),
  )
  // Mở sẵn ở F6 bay 2 (ô đích của dòng), focus vào control đầu (select block).
  const blockSelect = panel.getByRole('combobox', { name: common.yardBlock.transfer.block })
  await expect(blockSelect).toHaveValue('F6')
  await expect(blockSelect).toBeFocused()
  expect(requests.slots[0].pathname).toBe('/api/vessel-plans/KH-000012/items/931/target-slots')
  expect(requests.slots[0].searchParams.get('bay')).toBe('2')
  // Ô không đạt có lý do, không chọn được.
  await expect(pickCell(panel, 1, 2)).toHaveAttribute('aria-disabled', 'true')

  const save = panelButton(panel, qa.retarget.submit)
  await expect(save).toHaveAttribute('aria-disabled', 'true')
  await expect(save).toHaveAccessibleDescription(qa.retarget.needTarget)
  await pickCell(panel, 2, 1).click()
  await expect(pickCell(panel, 2, 1)).toHaveAttribute('aria-selected', 'true')
  await fillReason(panel, '  Ô gợi ý nằm dưới lối xe  ')
  await expect(save).not.toHaveAttribute('aria-disabled', 'true')
  const detailBefore = requests.detail.length
  await save.click()

  await expect(toasts(page)).toHaveText(fill(qa.retarget.done, { slot: 'F6-2-2-1', code: 'L-000931' }))
  // Đọc lại chi tiết ngay sau khi lưu, không chờ lần poll 3 giây.
  await expect.poll(() => requests.detail.length, { timeout: 1_500 }).toBeGreaterThan(detailBefore)
  await expect(panel).toHaveCount(0)
  expect(requests.retarget).toHaveLength(1)
  expect(new URL(requests.retarget[0].url()).pathname).toBe('/api/vessel-plans/KH-000012/items/931/retarget')
  expect(requests.retarget[0].headers()['idempotency-key']).toMatch(UUID)
  expect(requests.retarget[0].postDataJSON()).toEqual({ target: 'F6-2-2-1', version: 1, reason: 'Ô gợi ý nằm dưới lối xe' })
  // Làm mới chi tiết: ô mới, chip "Thủ công", "Đã sửa tay" 2, "đủ lý do".
  await expect(itemRow(page, 'L-000931').locator('[data-slot=item-target]')).toHaveText('F6-2-2-1')
  await expect(itemRow(page, 'L-000931').locator('[data-slot=item-source]')).toHaveText(common.queue.source.MANUAL)
  await expect(page.locator('[data-slot=summary-edited] [data-slot=summary-value]')).toHaveText('2')
  await expect(summaryReasons(page)).toHaveText(vp.summary.reasonsComplete)
  await expect(button).toBeFocused()
  await context.close()
})

test('thiếu lý do: nút lưu aria-disabled kèm "Cần lý do để lưu", tóm tắt "Còn 1 dòng sửa thiếu lý do"; mở nhiều dòng cùng lúc; dòng chưa có ô mở ở block của dòng khác; còn bản nháp thì không tính lại được; "Bỏ sửa" đóng', async ({
  browser,
}) => {
  const { context, page, requests } = await openPlanActions(browser)
  await editButton(page, 'L-000932').click()
  const first = editPanel(page, 'L-000932')
  await pickCell(first, 2, 1).click()
  const save = panelButton(first, qa.retarget.submit)
  await expect(save).toHaveAttribute('aria-disabled', 'true')
  await expect(save).toHaveAccessibleDescription(common.reasonField.missing)
  await expect(summaryReasons(page)).toHaveText(fill(vp.summary.missingReason, { count: 1 }))
  await expect(summaryReasons(page)).toHaveAttribute('data-state', 'missing')

  // Dòng không còn ô (NO_FEASIBLE_SLOT): bộ chọn mở ở ô đích của dòng khác đầu tiên (F6 bay 2).
  await editButton(page, 'L-000935').click()
  const second = editPanel(page, 'L-000935')
  await expect(first).toHaveCount(1)
  await expect(second.locator('[data-slot=plan-edit-intro]')).toHaveText(fill(qa.retarget.introNoTarget, { number: 'TCXU 075954 3' }))
  await expect(second.getByRole('combobox', { name: common.yardBlock.transfer.block })).toHaveValue('F6')
  await expect.poll(() => requests.slots.some((url) => url.pathname.endsWith('/items/935/target-slots') && url.searchParams.get('bay') === '2')).toBe(true)
  // Chưa chọn ô ở dòng thứ hai: vẫn 1 dòng thiếu lý do.
  await expect(summaryReasons(page)).toHaveText(fill(vp.summary.missingReason, { count: 1 }))

  // Còn bản nháp: "Yêu cầu tính lại" aria-disabled kèm câu, bấm không gửi.
  await expect(recomputeButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(recomputeButton(page)).toHaveAccessibleDescription(qa.recompute.drafts)
  await recomputeButton(page).click({ force: true })
  expect(requests.recompute).toHaveLength(0)

  // Gõ lý do thì hết dòng thiếu lý do; "Bỏ sửa" đóng từng panel, focus về nút của dòng.
  await fillReason(first, 'Ô gợi ý sát lối đi')
  await expect(summaryReasons(page)).toHaveText(vp.summary.reasonsComplete)
  await panelButton(second, qa.retarget.close).click()
  await expect(second).toHaveCount(0)
  await expect(editButton(page, 'L-000935')).toBeFocused()
  await reasonInput(first).press('Escape')
  await expect(first).toHaveCount(0)
  await expect(recomputeButton(page)).not.toHaveAttribute('aria-disabled', 'true')
  expect(requests.retarget).toHaveLength(0)
  await context.close()
})

test('Sửa dòng: ô vừa bị giữ (409 SLOT_TAKEN) thì câu của máy chủ, bỏ ô đã chọn, đánh giá lại bay; panel giữ mở, giữ lý do', async ({
  browser,
}) => {
  let held: string[] = []
  const message = 'Ô F6-2-2-1 vừa được gán cho lệnh khác. Chọn ô khác.'
  const { context, page, requests } = await openPlanActions(browser, {
    held: () => held,
    answer: {
      retarget: () => {
        held = ['F6-2-2-1']
        return conflict('SLOT_TAKEN', message)
      },
    },
  })
  await editButton(page, 'L-000931').click()
  const panel = editPanel(page, 'L-000931')
  await pickCell(panel, 2, 1).click()
  await fillReason(panel, 'Ô gợi ý nằm dưới lối xe')
  const before = requests.slots.length
  await panelButton(panel, qa.retarget.submit).click()

  await expect(panelError(panel)).toHaveAttribute('role', 'alert')
  await expect(panelError(panel)).toContainText(message)
  await expect(panel.locator('[data-slot="transfer-target"]')).toHaveText(qa.retarget.noTarget)
  await expect.poll(() => requests.slots.length).toBeGreaterThan(before)
  await expect(pickCell(panel, 2, 1)).toHaveAttribute('aria-disabled', 'true')
  await expect(reasonInput(panel)).toHaveValue('Ô gợi ý nằm dưới lối xe')
  await expect(toasts(page)).toHaveCount(0)
  await context.close()
})

test('Sửa dòng: dòng đã đổi (409 STALE_VERSION) thì câu kèm "Tải lại"; tải lại đọc lại chi tiết, bỏ ô đã chọn', async ({ browser }) => {
  const message = 'Lệnh L-000931 vừa được người khác cập nhật. Tải lại để xem dữ liệu mới.'
  const { context, page, requests } = await openPlanActions(browser, {
    answer: { retarget: (_request, attempt) => (attempt === 1 ? conflict('STALE_VERSION', message) : undefined) },
  })
  await editButton(page, 'L-000931').click()
  const panel = editPanel(page, 'L-000931')
  await pickCell(panel, 2, 1).click()
  await fillReason(panel, 'Ô gợi ý nằm dưới lối xe')
  await panelButton(panel, qa.retarget.submit).click()
  await expect(panelError(panel)).toContainText(message)
  const before = requests.detail.length
  await panelError(panel).getByRole('button', { name: common.queue.actions.reload, exact: true }).click()
  await expect.poll(() => requests.detail.length).toBeGreaterThan(before)
  await expect(panelError(panel)).toHaveCount(0)
  await expect(panel.locator('[data-slot="transfer-target"]')).toHaveText(qa.retarget.noTarget)
  await expect(reasonInput(panel)).toHaveValue('Ô gợi ý nằm dưới lối xe')
  await context.close()
})

test('"Yêu cầu tính lại": một lần bấm gửi POST body rỗng kèm Idempotency-Key, không hỏi xác nhận; toast; màn sang "Đang tạo gợi ý vị trí…"', async ({
  browser,
}) => {
  const { context, page, requests } = await openPlanActions(browser)
  await expect(recomputeButton(page)).not.toHaveAttribute('aria-disabled', 'true')
  await recomputeButton(page).click()
  await expect(toasts(page)).toHaveText(fill(qa.recompute.done, { code: 'KH-000012' }))
  expect(requests.recompute).toHaveLength(1)
  expect(new URL(requests.recompute[0].url()).pathname).toBe('/api/vessel-plans/KH-000012/recompute')
  expect(requests.recompute[0].headers()['idempotency-key']).toMatch(UUID)
  expect(requests.recompute[0].postDataJSON()).toEqual({})
  await expect(page.locator('[data-slot=plan-computing]')).toContainText(vp.detail.computing)
  // Kế hoạch đang tạo gợi ý: không còn "Yêu cầu tính lại", không còn "Sửa dòng"; vẫn hủy được.
  await expect(page.locator('[data-slot=plan-recompute]')).toHaveCount(0)
  await expect(itemsTable(page).locator('[data-slot=item-edit]')).toHaveCount(0)
  await expect(cancelOpener(page)).toBeVisible()
  await context.close()
})

test('"Yêu cầu tính lại": mọi dòng dỡ đã sửa tay thì aria-disabled kèm câu, bấm không gửi; 409 thì câu của máy chủ kèm "Tải lại"', async ({
  browser,
}) => {
  const manual = detailJson({
    items: ITEMS.map((item) => (item.kind === 'DISCHARGE' ? { ...item, target_source: 'MANUAL' } : item)),
  })
  const first = await openPlanActions(browser, {}, manual)
  await expect(recomputeButton(first.page)).toHaveAttribute('aria-disabled', 'true')
  await expect(recomputeButton(first.page)).toHaveAccessibleDescription(qa.recompute.manualOnly)
  await recomputeButton(first.page).click({ force: true })
  expect(first.requests.recompute).toHaveLength(0)
  await first.context.close()

  const message = 'Kế hoạch KH-000012 không còn chờ duyệt.'
  const { context, page } = await openPlanActions(browser, { answer: { recompute: () => conflict('INVALID_TRANSITION', message) } })
  await recomputeButton(page).click()
  const alert = page.locator('[data-slot=plan-recompute] [data-slot="queue-action-error"]')
  await expect(alert).toContainText(message)
  await expect(alert.getByRole('button', { name: common.queue.actions.reload, exact: true })).toBeVisible()
  await expect(toasts(page)).toHaveCount(0)
  await context.close()
})

test('"Hủy kế hoạch": panel trong luồng nêu số lệnh bị hủy, focus ô lý do; thiếu lý do thì aria-disabled; gửi lý do kèm Idempotency-Key; toast, chip "Đã hủy", hết nút', async ({
  browser,
}) => {
  const { context, page, requests } = await openPlanActions(browser, {}, detailJson({ cancel_count: 3 }))
  await expect(cancelOpener(page)).toHaveText(qa.cancel.open)
  await cancelOpener(page).click()
  const panel = cancelPanel(page)
  await expect(panel.getByRole('heading', { level: 2 })).toHaveText(fill(qa.cancel.question, { code: 'KH-000012', count: 3 }))
  await expect(panel.getByRole('heading', { level: 2 })).toHaveText('Hủy kế hoạch KH-000012? 3 lệnh sẽ bị hủy và các ô giữ chỗ được nhả.')
  await expect(reasonSelect(panel)).toBeFocused()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  const submit = panelButton(panel, qa.cancel.submit)
  await expect(submit).toHaveAttribute('aria-disabled', 'true')
  await expect(submit).toHaveAccessibleDescription(qa.cancel.needReason)
  await submit.click({ force: true })
  expect(requests.cancel).toHaveLength(0)

  // "Giữ kế hoạch" đóng, không gửi; mở lại.
  await panelButton(panel, qa.cancel.keep).click()
  await expect(panel).toHaveCount(0)
  await expect(cancelOpener(page)).toBeFocused()
  await cancelOpener(page).click()

  await fillReason(cancelPanel(page), 'Hãng tàu gửi lại danh sách dỡ mới')
  await panelButton(cancelPanel(page), qa.cancel.submit).click()
  await expect(toasts(page)).toHaveText(fill(qa.cancel.done, { code: 'KH-000012' }))
  expect(requests.cancel).toHaveLength(1)
  expect(new URL(requests.cancel[0].url()).pathname).toBe('/api/vessel-plans/KH-000012/cancel')
  expect(requests.cancel[0].headers()['idempotency-key']).toMatch(UUID)
  expect(requests.cancel[0].postDataJSON()).toEqual({ reason: 'Hãng tàu gửi lại danh sách dỡ mới' })
  await expect(cancelPanel(page)).toHaveCount(0)
  await expect(page.locator('[data-slot=plan-status]')).toHaveText(STATUS_LABELS.CANCELLED)
  await expect(actionsGroup(page)).toHaveCount(0)
  await expect(itemsTable(page).locator('[data-slot=item-edit]')).toHaveCount(0)
  await context.close()
})

test('kế hoạch đã duyệt hết, đã hủy, đã được thay thế: không có nút thao tác nào (kể cả nút duyệt), không có "Sửa dòng"', async ({
  browser,
}) => {
  for (const status of ['APPROVED', 'CANCELLED', 'SUPERSEDED'] as const) {
    // Đã duyệt hết: mọi lệnh đã phát hành (hay ở trạng thái không còn chờ duyệt), approve_count 0.
    const items = ITEMS.map((item) => ({
      ...item,
      status: status === 'APPROVED' ? 'RELEASED' : 'CANCELLED',
      status_label: status === 'APPROVED' ? 'Đã phát hành' : 'Đã hủy',
    }))
    const { context, page } = await openPlanActions(
      browser,
      {},
      detailJson({ status, status_label: status, cancel_count: 0, approve_count: 0, items }),
    )
    await expect(page.locator('[data-slot=plan-status]'), status).toHaveAttribute('data-status', status)
    await expect(actionsGroup(page), status).toHaveCount(0)
    await expect(itemsTable(page).locator('[data-slot=item-edit]'), status).toHaveCount(0)
    await expect(itemsTable(page).getByRole('columnheader', { name: qa.column, exact: true }), status).toHaveCount(0)
    // Cột "RTG" có ở kế hoạch đã duyệt (dòng chưa có RTG hiện "—"). Kế hoạch đã hủy/đã thay ở đây không dòng
    // nào có RTG nên không có cột (dòng đã phát hành giữ RTG thì vẫn có cột, xem test đơn vị showRtgColumn).
    await expect(itemsTable(page).getByRole('columnheader', { name: vp.items.columns.rtg, exact: true }), status).toHaveCount(
      status === 'APPROVED' ? 1 : 0,
    )
    await context.close()
  }
})

test('không có operation id trong me.permissions thì nút tương ứng không hiện', async ({ browser }) => {
  const cases = [
    { drop: ['retarget_vessel_plan_item'], edit: 0, recompute: 1, cancel: 1, approve: 1 },
    { drop: ['recompute_vessel_plan', 'cancel_vessel_plan'], edit: 1, recompute: 0, cancel: 0, approve: 1 },
    // Story 6.4: không có approve_vessel_plan thì không có nút duyệt; các nút khác vẫn có.
    { drop: ['approve_vessel_plan'], edit: 1, recompute: 1, cancel: 1, approve: 0 },
  ]
  for (const entry of cases) {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    await page.route(
      (url) => url.pathname === '/api/me',
      async (route) => {
        // Trang hủy yêu cầu giữa chừng (đổi trang, đóng context) thì bỏ qua lỗi trả lời.
        try {
          const response = await route.fetch()
          const me = (await response.json()) as { permissions: string[] }
          await route.fulfill({ response, json: { ...me, permissions: me.permissions.filter((id) => !entry.drop.includes(id)) } })
        } catch {
          // Yêu cầu đã bị hủy.
        }
      },
    )
    await mockPlanActions(page, { plan: detailJson() })
    await page.goto('/ke-hoach-tau/KH-000012')
    await expect(itemsTable(page).locator('tbody tr[data-order]')).toHaveCount(ITEMS.length)
    const label = entry.drop.join(', ')
    const editable = ITEMS.filter((item) => item.kind === 'DISCHARGE' && item.status === 'PENDING_APPROVAL').length
    await expect(itemsTable(page).locator('[data-slot=item-edit]'), label).toHaveCount(entry.edit === 0 ? 0 : editable)
    await expect(page.locator('[data-slot=plan-recompute]'), label).toHaveCount(entry.recompute)
    await expect(cancelOpener(page), label).toHaveCount(entry.cancel)
    await expect(page.locator('[data-slot=plan-approve]'), label).toHaveCount(entry.approve)
    await context.close()
  }
})

test('D2 đã đọc kế hoạch, sang D3 hủy kế hoạch, quay lại D2: kế hoạch được đọc lại (câu "đã hủy", không tô)', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await mockYard(page)
  await mockList(page, () => ({ json: { items: ROWS, count: ROWS.length } }))
  const server: PlanServer = { plan: detailJson() }
  const requests = await mockPlanActions(page, server)
  await page.goto('/bai/F5?ke-hoach=KH-000012')
  await expect(page.locator('[data-slot=plan-map-note]')).toContainText(fill(yb.plan.legend, { code: 'KH-000012' }))
  await expect(stripList(page).locator('[data-plan="true"]')).toHaveCount(2)

  // Sang D3 trong cùng phiên trang (không tải lại trang, cache D2 còn).
  await mainNav(page).getByRole('link', { name: screens['ke-hoach-tau'], exact: true }).click()
  await listTable(page).getByRole('link', { name: 'KH-000012', exact: true }).click()
  await expect(heading(page)).toHaveText('KH-000012')
  await cancelOpener(page).click()
  await fillReason(cancelPanel(page), 'Hãng tàu gửi lại danh sách dỡ mới')
  await panelButton(cancelPanel(page), qa.cancel.submit).click()
  await expect(toasts(page)).toHaveText(fill(qa.cancel.done, { code: 'KH-000012' }))
  await expect(page.locator('[data-slot=plan-status]')).toHaveText(STATUS_LABELS.CANCELLED)

  const before = requests.detail.length
  await page.goBack()
  await page.goBack()
  await expect(page).toHaveURL(/\/bai\/F5\?.*ke-hoach=KH-000012/)
  await expect.poll(() => requests.detail.length).toBeGreaterThan(before)
  await expect(page.locator('[data-slot=plan-map-status]')).toHaveText(fill(yb.plan.cancelled, { code: 'KH-000012' }))
  await expect(page.locator('[data-plan="true"]')).toHaveCount(0)
  await context.close()
})

test('dòng đang sửa bị hủy ở nơi khác: lần poll sau panel tự đóng, hết "Còn 1 dòng sửa thiếu lý do", toast nói lý do', async ({ browser }) => {
  const { context, page, server } = await openPlanActions(browser)
  await editButton(page, 'L-000931').click()
  const panel = editPanel(page, 'L-000931')
  await pickCell(panel, 2, 1).click()
  await expect(summaryReasons(page)).toHaveText(fill(vp.summary.missingReason, { count: 1 }))

  server.plan = {
    ...server.plan,
    items: server.plan.items.map((item) => (item.id === 931 ? { ...item, status: 'CANCELLED', status_label: 'Đã hủy' } : item)),
  }
  await expect.poll(() => panel.count(), { timeout: 10_000 }).toBe(0)
  await expect.poll(() => page.locator('[data-slot=summary-reasons][data-state=missing]').count()).toBe(0)
  await expect(toasts(page)).toHaveText(fill(qa.retarget.dropped, { code: 'L-000931' }))
  await expect(itemRow(page, 'L-000931').locator('[data-slot=item-edit]')).toHaveCount(0)
  await context.close()
})

test('không dòng nào có ô đích: "Sửa dòng" mở bộ chọn ở block đầu tiên của bãi (F5), bay 1', async ({ browser }) => {
  const plan = detailJson({ items: ITEMS.map((item) => ({ ...item, target: null, target_source: null })) })
  const { context, page, requests } = await openPlanActions(browser, {}, plan)
  await editButton(page, 'L-000931').click()
  const panel = editPanel(page, 'L-000931')
  await expect(panel.getByRole('combobox', { name: common.yardBlock.transfer.block })).toHaveValue('F5')
  await expect.poll(() => requests.slots.length).toBeGreaterThan(0)
  expect(requests.slots[0].pathname).toBe('/api/vessel-plans/KH-000012/items/931/target-slots')
  expect(requests.slots[0].searchParams.get('block')).toBe('F5')
  expect(requests.slots[0].searchParams.get('bay')).toBe('1')
  await context.close()
})

test('Sửa dòng: máy chủ trả 404 thì câu "Dòng này không còn trong kế hoạch."', async ({ browser }) => {
  const { context, page } = await openPlanActions(browser, {
    answer: { retarget: () => ({ status: 404, json: NOT_FOUND }) },
  })
  await editButton(page, 'L-000931').click()
  const panel = editPanel(page, 'L-000931')
  await pickCell(panel, 2, 1).click()
  await fillReason(panel, 'Ô gợi ý nằm dưới lối xe')
  await panelButton(panel, qa.retarget.submit).click()
  await expect(panelError(panel)).toContainText(qa.retarget.gone)
  await expect(toasts(page)).toHaveCount(0)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Story 6.4 phần B: duyệt kế hoạch, cột RTG, sửa dòng sau khi duyệt
// ---------------------------------------------------------------------------------------

const approveBox = (page: Page) => actionsGroup(page).locator('[data-slot=plan-approve]')
const approveButton = (page: Page) => approveBox(page).locator('[data-slot=button]')
const rtgHeader = (page: Page) => itemsTable(page).getByRole('columnheader', { name: vp.items.columns.rtg, exact: true })

/** Kế hoạch chờ duyệt ba dòng dỡ đều có ô đích (approve_count 3). */
function threeRowPlan(extra: Partial<PlanJson> = {}): PlanJson {
  const items = [ITEMS[0], ITEMS[1], ITEMS[3]]
  return detailJson({
    order_count: 3,
    discharge_count: 3,
    load_count: 0,
    summary: { order_count: 3, edited_count: 0, fallback_count: 2, warning_count: 0 },
    items,
    cancel_count: 3,
    approve_count: 3,
    ...extra,
  })
}

test('"Duyệt 3 lệnh": nút chính đầu vùng thao tác; một lần bấm gửi POST …/approve không body kèm Idempotency-Key, không hỏi xác nhận; toast; sau làm mới cột "RTG" hiện mã, chip "Đã duyệt", hết nút duyệt', async ({
  browser,
}) => {
  const { context, page, requests } = await openPlanActions(browser, {}, threeRowPlan())
  await expect(approveButton(page)).toHaveText(fill(qa.approve.submit, { count: 3 }))
  await expect(approveButton(page)).toHaveAttribute('data-variant', 'primary')
  await expect(approveButton(page)).not.toHaveAttribute('aria-disabled', 'true')
  // Nút duyệt đứng trước các nút khác của vùng thao tác.
  await expect(actionsGroup(page).locator('[data-slot=button]').first()).toHaveText(fill(qa.approve.submit, { count: 3 }))
  await expect(rtgHeader(page)).toHaveCount(0)

  await approveButton(page).click()
  await expect(toasts(page)).toHaveText(fill(qa.approve.done, { code: 'KH-000012', released: 3 }))
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(requests.approve).toHaveLength(1)
  expect(new URL(requests.approve[0].url()).pathname).toBe('/api/vessel-plans/KH-000012/approve')
  expect(requests.approve[0].method()).toBe('POST')
  expect(requests.approve[0].headers()['idempotency-key']).toMatch(UUID)
  expect(requests.approve[0].postData()).toBeNull()

  await expect(page.locator('[data-slot=plan-status]')).toHaveText(STATUS_LABELS.APPROVED)
  await expect(rtgHeader(page)).toBeVisible()
  for (const code of ['L-000931', 'L-000932', 'L-000934']) {
    await expect(itemRow(page, code).locator('[data-slot=item-rtg]'), code).toHaveText('RTG-07')
    await expect(itemRow(page, code).locator('[data-slot=item-status]'), code).toHaveText('Đã phát hành')
  }
  // Duyệt hết: không còn nút duyệt, không còn "Sửa dòng"; focus về vùng thông tin kế hoạch.
  await expect(approveBox(page)).toHaveCount(0)
  await expect(itemsTable(page).locator('[data-slot=item-edit]')).toHaveCount(0)
  await expect(page.locator('[data-slot=plan-header]')).toBeFocused()
  await context.close()
})

test('nút duyệt bị chặn: panel "Sửa dòng" mở chưa chọn ô thì "Lưu hoặc bỏ…"; đã chọn ô mà thiếu lý do thì "Còn 1 dòng sửa thiếu lý do" cạnh nút; bấm không gửi', async ({
  browser,
}) => {
  const { context, page, requests } = await openPlanActions(browser)
  await editButton(page, 'L-000932').click()
  const panel = editPanel(page, 'L-000932')
  await expect(approveButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(approveButton(page)).toHaveAccessibleDescription(qa.approve.drafts)

  await pickCell(panel, 2, 1).click()
  await expect(approveButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(approveButton(page)).toHaveAccessibleDescription(fill(qa.approve.missingReason, { count: 1 }))
  await expect(approveBox(page).locator('[data-slot=plan-approve-block]')).toHaveText(fill(qa.approve.missingReason, { count: 1 }))
  await approveButton(page).click({ force: true })
  expect(requests.approve).toHaveLength(0)

  // Đóng panel thì bấm được.
  await panelButton(panel, qa.retarget.close).click()
  await expect(approveButton(page)).not.toHaveAttribute('aria-disabled', 'true')
  await expect(approveBox(page).locator('[data-slot=plan-approve-block]')).toHaveCount(0)
  await context.close()
})

test('duyệt mà có dòng ở lại: toast nêu số phát hành và số ở lại; còn dòng thì nút đổi thành "Phát hành 1 lệnh còn lại"', async ({
  browser,
}) => {
  // Dòng thứ ba không còn ô: ở lại (released 2, kept 1).
  const plan = threeRowPlan({
    items: [ITEMS[0], ITEMS[1], ITEMS[4]],
  })
  const { context, page } = await openPlanActions(browser, {}, plan)
  await approveButton(page).click()
  await expect(toasts(page)).toHaveText(fill(qa.approve.donePartial, { code: 'KH-000012', released: 2, kept: 1 }))
  await expect(page.locator('[data-slot=plan-status]')).toHaveText(STATUS_LABELS.APPROVED)
  await expect(approveButton(page)).toHaveText(fill(qa.approve.reapprove, { count: 1 }))
  await expect(approveButton(page)).toHaveAttribute('data-variant', 'secondary')
  await expect(itemRow(page, 'L-000935').locator('[data-slot=item-rtg]')).toHaveText(vp.dash)
  await context.close()
})

test('duyệt mà không phát hành được lệnh nào: toast "Chưa phát hành được lệnh nào…", kế hoạch vẫn chờ duyệt, vẫn tính lại và hủy được', async ({
  browser,
}) => {
  const plan = threeRowPlan({ items: [ITEMS[4]], approve_count: 1 })
  const { context, page } = await openPlanActions(browser, {}, plan)
  await approveButton(page).click()
  await expect(toasts(page)).toHaveText(qa.approve.none)
  await expect(page.locator('[data-slot=plan-status]')).toHaveText(STATUS_LABELS.PENDING_APPROVAL)
  await expect(approveButton(page)).toHaveText(fill(qa.approve.submit, { count: 1 }))
  // Kế hoạch vẫn chờ duyệt: "Yêu cầu tính lại" và "Hủy kế hoạch" vẫn còn.
  await expect(recomputeButton(page)).toBeVisible()
  await expect(cancelOpener(page)).toBeVisible()
  await context.close()
})

test('duyệt mà một dòng vi phạm HC: dòng đó ở lại, toast nêu số ở lại, dòng vẫn hiện câu vấn đề', async ({ browser }) => {
  const hcMessage = 'Ô F5-31-5-4 đã có container.'
  const plan = threeRowPlan({
    approve_count: 2,
    items: [ITEMS[0], { ...ITEMS[1], issue: { reason_code: 'HC_1', message: hcMessage } }],
  })
  const { context, page } = await openPlanActions(browser, {}, plan)
  await approveButton(page).click()
  await expect(toasts(page)).toHaveText(fill(qa.approve.donePartial, { code: 'KH-000012', released: 1, kept: 1 }))
  await expect(itemRow(page, 'L-000931').locator('[data-slot=item-rtg]')).toHaveText('RTG-07')
  const kept = itemRow(page, 'L-000932')
  await expect(kept.locator('[data-slot=item-status]')).toHaveText('Chờ duyệt')
  await expect(kept.locator('[data-slot=item-issue]')).toHaveText(hcMessage)
  await expect(kept.locator('[data-slot=item-rtg]')).toHaveText(vp.dash)
  await expect(approveButton(page)).toHaveText(fill(qa.approve.reapprove, { count: 1 }))
  await context.close()
})

test('kế hoạch đã duyệt còn 2 dòng: nút "Phát hành 2 lệnh còn lại" và "Sửa dòng" ở đúng hai dòng đó; cột RTG; bấm thì toast "Đã phát hành thêm…" nêu dòng ở lại', async ({
  browser,
}) => {
  const released = (item: ItemJson): ItemJson => ({ ...item, status: 'RELEASED', status_label: 'Đã phát hành', rtg_code: 'RTG-07' })
  // L-000934 đã được Điều độ sửa (hết vi phạm); L-000935 vẫn chưa có ô.
  const plan = threeRowPlan({
    status: 'APPROVED',
    status_label: STATUS_LABELS.APPROVED,
    cancel_count: 0,
    approve_count: 2,
    items: [released(ITEMS[0]), released(ITEMS[1]), { ...ITEMS[3], issue: null }, ITEMS[4]],
  })
  const { context, page, requests } = await openPlanActions(browser, {}, plan)
  await expect(approveButton(page)).toHaveText(fill(qa.approve.reapprove, { count: 2 }))
  await expect(approveButton(page)).toHaveAttribute('data-variant', 'secondary')
  // Kế hoạch đã duyệt: không còn "Yêu cầu tính lại", "Hủy kế hoạch".
  await expect(page.locator('[data-slot=plan-recompute]')).toHaveCount(0)
  await expect(cancelOpener(page)).toHaveCount(0)
  await expect(itemsTable(page).locator('[data-slot=item-edit]')).toHaveCount(2)
  await expect(editButton(page, 'L-000934')).toBeVisible()
  await expect(editButton(page, 'L-000935')).toBeVisible()
  await expect(rtgHeader(page)).toBeVisible()
  await expect(itemRow(page, 'L-000931').locator('[data-slot=item-rtg]')).toHaveText('RTG-07')
  await expect(itemRow(page, 'L-000934').locator('[data-slot=item-rtg]')).toHaveText(vp.dash)

  await approveButton(page).click()
  await expect(toasts(page)).toHaveText(fill(qa.approve.reapprovePartial, { code: 'KH-000012', released: 1, kept: 1 }))
  expect(requests.approve).toHaveLength(1)
  await expect(itemRow(page, 'L-000934').locator('[data-slot=item-rtg]')).toHaveText('RTG-07')
  await expect(approveButton(page)).toHaveText(fill(qa.approve.reapprove, { count: 1 }))
  await expect(itemsTable(page).locator('[data-slot=item-edit]')).toHaveCount(1)
  await context.close()
})

test('duyệt bị 409: câu của máy chủ trong alert cạnh nút, kèm "Tải lại"; không toast; poll làm kế hoạch hết dòng thì alert vẫn còn; "Tải lại" thì alert và nút mất, focus về vùng thông tin', async ({
  browser,
}) => {
  const message = 'Không còn lệnh nào chờ phát hành.'
  const { context, page, server, requests } = await openPlanActions(browser, {
    answer: { approve: () => conflict('INVALID_TRANSITION', message) },
  })
  await approveButton(page).click()
  const alert = approveBox(page).locator('[data-slot="queue-action-error"]')
  await expect(alert).toHaveAttribute('role', 'alert')
  await expect(alert).toContainText(message)
  await expect(toasts(page)).toHaveCount(0)
  expect(requests.approve).toHaveLength(1)

  // Người khác đã phát hành hết: chi tiết đọc lại có approve_count 0. Alert vẫn hiện qua lần poll.
  server.plan = { ...server.plan, approve_count: 0 }
  const before = requests.detail.length
  await expect.poll(() => requests.detail.length, { timeout: 10_000 }).toBeGreaterThan(before)
  await expect(alert).toContainText(message)

  await alert.getByRole('button', { name: common.queue.actions.reload, exact: true }).click()
  await expect(alert).toHaveCount(0)
  await expect(approveBox(page)).toHaveCount(0)
  await expect(page.locator('[data-slot=plan-header]')).toBeFocused()
  await context.close()
})

test('đang gửi duyệt: các thao tác khác aria-disabled, bấm không gửi; poll làm kế hoạch hết dòng trong lúc chờ thì nút vẫn giữ tới khi có phản hồi, toast vẫn hiện', async ({
  browser,
}) => {
  const held = gate()
  const approved: PlanJson = threeRowPlan({
    status: 'APPROVED',
    status_label: STATUS_LABELS.APPROVED,
    cancel_count: 0,
    approve_count: 0,
    items: [ITEMS[0], ITEMS[1], ITEMS[3]].map((item) => ({
      ...item,
      status: 'RELEASED',
      status_label: 'Đã phát hành',
      rtg_code: 'RTG-07',
    })),
  })
  const { context, page, server, requests } = await openPlanActions(
    browser,
    {
      hold: { approve: held.promise },
      answer: { approve: () => ({ json: { plan: approved, released_count: 3, kept_count: 0 } }) },
    },
    threeRowPlan(),
  )
  await approveButton(page).click()
  await expect(approveButton(page)).toHaveText(qa.approve.submitting)
  await expect.poll(() => requests.approve.length).toBe(1)

  // Khóa ghi: tính lại, hủy, "Sửa dòng" đều aria-disabled; bấm không gửi, không mở gì.
  await expect(recomputeButton(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(cancelOpener(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(editButton(page, 'L-000931')).toHaveAttribute('aria-disabled', 'true')
  await recomputeButton(page).click({ force: true })
  await cancelOpener(page).click({ force: true })
  await editButton(page, 'L-000931').click({ force: true })
  expect(requests.recompute).toHaveLength(0)
  expect(requests.cancel).toHaveLength(0)
  await expect(cancelPanel(page)).toHaveCount(0)
  await expect(editPanel(page, 'L-000931')).toHaveCount(0)

  // Trong lúc chờ, poll đọc kế hoạch đã duyệt hết (approve_count 0): nút vẫn giữ, chữ "Đang duyệt…".
  server.plan = approved
  await expect(page.locator('[data-slot=plan-status]')).toHaveText(STATUS_LABELS.APPROVED, { timeout: 10_000 })
  await expect(approveButton(page)).toHaveText(qa.approve.submitting)

  held.release()
  await expect(toasts(page)).toHaveText(fill(qa.approve.done, { code: 'KH-000012', released: 3 }))
  await expect(approveBox(page)).toHaveCount(0)
  expect(requests.approve).toHaveLength(1)
  await context.close()
})

// ---------------------------------------------------------------------------------------
// Story 6.6 phần C: kế hoạch thay thế
// ---------------------------------------------------------------------------------------

test.describe('Kế hoạch thay thế', () => {
  const rp = vp.replacement
  const NO_RESULT = 'Bộ tối ưu không trả kết quả; kế hoạch cũ giữ nguyên.'

  /** Câu dịch có thẻ `<link>` (Trans): chữ người đọc thấy, bỏ thẻ. */
  const plain = (template: string, values: Record<string, string | number>) => fill(template, values).replace(/<\/?link>/g, '')

  /** Kế hoạch thay thế KH-000014 của KH-000012: hai dòng dỡ chưa có ô đích, có ô đề xuất và lệnh cũ được
   *  thay (L-000931, L-000932). */
  function replacementJson(extra: Partial<PlanJson> = {}): PlanJson {
    const items = [
      itemJson(951, { proposed_target: 'F7-1-1-1', replaces_code: 'L-000931', target_source: 'SUGGESTION' }),
      itemJson(952, {
        container: { id: 1452, number: 'MSCU1234565', number_display: 'MSCU 123456 5' },
        proposed_target: 'F7-1-1-2',
        replaces_code: 'L-000932',
        target_source: 'SUGGESTION',
      }),
    ]
    return detailJson({
      ...rowJson('KH-000014', 'PENDING_APPROVAL', { order_count: 2, discharge_count: 2, load_count: 0, supersedes_code: 'KH-000012' }),
      summary: { order_count: 2, edited_count: 0, fallback_count: 0, warning_count: 0 },
      items,
      cancel_count: 2,
      approve_count: 2,
      ...extra,
    })
  }

  test('danh sách: kế hoạch thay thế có dòng phụ "Thay thế KH-…" dưới mã; kế hoạch thường không có', async ({ browser }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const rows = [rowJson('KH-000014', 'PENDING_APPROVAL', { supersedes_code: 'KH-000012' }), ...ROWS]
    await mockList(page, () => ({ json: { items: rows, count: rows.length } }))
    await page.goto('/ke-hoach-tau')

    const first = listTable(page).locator('tbody tr').nth(0)
    await expect(first.locator('[data-slot=plan-code]')).toHaveText('KH-000014')
    await expect(first.locator('[data-slot=plan-supersedes]')).toHaveText(fill(rp.listSupersedes, { code: 'KH-000012' }))
    await expect(listTable(page).locator('[data-slot=plan-supersedes]')).toHaveCount(1)
    await context.close()
  })

  test('chi tiết kế hoạch thay thế chờ duyệt: link kế hoạch cũ, ô đề xuất, "thay L-…", banner ghi chú; không "Sửa dòng"/"Yêu cầu tính lại"; có "Duyệt 2 lệnh" và "Hủy kế hoạch"', async ({
    browser,
  }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    await mockPlan(page, () => ({ json: replacementJson() }))
    await page.goto('/ke-hoach-tau/KH-000014')

    await expect(heading(page)).toHaveText('KH-000014')
    await expect(page.locator('[data-slot=plan-replacement-of]')).toHaveText(plain(rp.supersedes, { code: 'KH-000012' }))
    const back = page.locator('[data-slot=plan-header] [data-slot=plan-supersedes-link]')
    await expect(back).toHaveText('KH-000012')
    await expect(back).toHaveAttribute('href', '/ke-hoach-tau/KH-000012')

    const note = page.locator('[data-slot=plan-replacement-note]')
    await expect(note).toHaveAttribute('data-variant', 'info')
    await expect(note).toHaveText(fill(rp.note, { code: 'KH-000012' }))
    await expect(page.locator('[data-slot=plan-replacement-open]')).toHaveCount(0)
    await expect(page.locator('[data-slot=plan-fallback]')).toHaveCount(0)

    const first = itemRow(page, 'L-000951')
    await expect(first.locator('[data-slot=item-proposed]')).toHaveText('F7-1-1-1')
    await expect(first.locator('[data-slot=item-proposed-label]')).toHaveText(vp.items.proposed)
    await expect(first.locator('[data-slot=item-target]')).toHaveCount(0)
    await expect(first.locator('[data-slot=item-replaces]')).toHaveText(fill(vp.items.replaces, { code: 'L-000931' }))
    await expect(itemRow(page, 'L-000952').locator('[data-slot=item-proposed]')).toHaveText('F7-1-1-2')

    await expect(itemsTable(page).locator('[data-slot=item-edit]')).toHaveCount(0)
    await expect(itemsTable(page).getByRole('columnheader', { name: qa.column, exact: true })).toHaveCount(0)
    await expect(recomputeButton(page)).toHaveCount(0)
    await expect(approveButton(page)).toHaveText(fill(qa.approve.submit, { count: 2 }))
    await expect(cancelOpener(page)).toBeVisible()
    // Ô đề xuất chưa giữ chỗ: không có "Xem trên sơ đồ bãi".
    await expect(page.locator('[data-slot=plan-map-link]')).toHaveCount(0)
    // Hủy chính kế hoạch thay thế: câu riêng (ô đề xuất chưa giữ chỗ, kế hoạch cũ giữ nguyên).
    await cancelOpener(page).click()
    await expect(cancelPanel(page)).toContainText(
      fill(qa.cancel.questionReplacement, { code: 'KH-000014', count: 2, old: 'KH-000012' }),
    )
    await context.close()
  })

  test('kế hoạch thay thế đã duyệt: đầu trang vẫn ghi "Kế hoạch thay thế cho …"; ô đích như thường; dòng bị từ chối hiện ô đề xuất kèm chip vấn đề', async ({
    browser,
  }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const approved = replacementJson({
      status: 'APPROVED',
      status_label: STATUS_LABELS.APPROVED,
      approve_count: 1,
      cancel_count: 0,
      items: [
        itemJson(951, {
          target: slot('F7-1-1-1'),
          target_source: 'SUGGESTION',
          status: 'RELEASED',
          status_label: 'Đã phát hành',
          rtg_code: 'RTG-07',
          replaces_code: 'L-000931',
        }),
        itemJson(952, {
          proposed_target: 'F7-1-1-2',
          replaces_code: 'L-000932',
          issue: { reason_code: 'HC_2', message: 'Ô phía dưới trống.' },
        }),
      ],
    })
    await mockPlan(page, () => ({ json: approved }))
    await page.goto('/ke-hoach-tau/KH-000014')

    await expect(page.locator('[data-slot=plan-replacement-of]')).toHaveText(plain(rp.supersedes, { code: 'KH-000012' }))
    await expect(page.locator('[data-slot=plan-replacement-note]')).toHaveCount(0)
    await expect(itemRow(page, 'L-000951').locator('[data-slot=item-target]')).toHaveText('F7-1-1-1')
    const refused = itemRow(page, 'L-000952')
    await expect(refused.locator('[data-slot=item-proposed]')).toHaveText('F7-1-1-2')
    await expect(refused.locator('[data-slot=item-refused-label]')).toHaveText(vp.items.refused)
    await expect(refused.locator('[data-slot=item-proposed-label]')).toHaveCount(0)
    await expect(refused.locator('[data-slot=item-issue]')).toHaveText('Ô phía dưới trống.')
    // Thao tác như kế hoạch đã duyệt thường: dòng còn chờ duyệt sửa được.
    await expect(refused.locator('[data-slot=item-edit]')).toHaveCount(1)
    await context.close()
  })

  test('kế hoạch cũ có kế hoạch thay thế mở: banner link kế hoạch thay thế; không "Sửa dòng"/"Yêu cầu tính lại"/duyệt; câu hỏi hủy thêm vế kế hoạch thay thế', async ({
    browser,
  }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const open = (status: string) => ({ code: 'KH-000014', status, failure_code: null })
    let old = detailJson({ replacement_code: 'KH-000014', approve_count: 0, latest_replacement: open('COMPUTING') })
    const requests = await mockPlan(page, () => ({ json: old }))
    await page.goto('/ke-hoach-tau/KH-000012')

    const banner = page.locator('[data-slot=plan-replacement-open]')
    await expect(banner).toHaveAttribute('data-variant', 'info')
    // Kế hoạch thay thế còn đang tạo gợi ý.
    await expect(banner).toHaveText(plain(rp.openComputing, { code: 'KH-000014' }))
    const link = banner.locator('[data-slot=plan-replacement-link]')
    await expect(link).toHaveText('KH-000014')
    await expect(link).toHaveAttribute('href', '/ke-hoach-tau/KH-000014')
    // Poll đọc kế hoạch cũ: kế hoạch thay thế mới nhất đã chờ duyệt, câu đổi.
    old = { ...old, latest_replacement: open('PENDING_APPROVAL') }
    await expect(banner).toHaveText(plain(rp.open, { code: 'KH-000014' }), { timeout: 10_000 })
    // Banner đọc từ chi tiết kế hoạch cũ, không đọc chi tiết kế hoạch thay thế.
    expect(requests.every((request) => new URL(request.url()).pathname.endsWith('/KH-000012'))).toBe(true)

    await expect(page.locator('[data-slot=plan-replacement-of]')).toHaveCount(0)
    await expect(itemsTable(page).locator('[data-slot=item-edit]')).toHaveCount(0)
    await expect(recomputeButton(page)).toHaveCount(0)
    await expect(approveBox(page)).toHaveCount(0)

    await cancelOpener(page).click()
    await expect(cancelPanel(page)).toContainText(
      `${fill(qa.cancel.question, { code: 'KH-000012', count: 8 })} ${fill(qa.cancel.replacementToo, { code: 'KH-000014' })}`,
    )
    await context.close()
  })

  test('kế hoạch thay thế không có kết quả: banner cảnh báo kèm nhãn lỗi, câu của máy chủ, link kế hoạch cũ; không banner dự phòng; không thao tác', async ({
    browser,
  }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const failed = replacementJson({
      status: 'CANCELLED',
      status_label: STATUS_LABELS.CANCELLED,
      failure: { code: 'NO_RESULT', message: NO_RESULT },
      items: [],
      order_count: 0,
      cancel_count: 0,
      approve_count: 0,
    })
    await mockPlan(page, () => ({ json: failed }))
    await page.goto('/ke-hoach-tau/KH-000014')

    const banner = page.locator('[data-slot=plan-replacement-failure]')
    await expect(banner).toHaveAttribute('data-variant', 'warning')
    await expect(banner).toContainText(rp.failures.NO_RESULT)
    await expect(banner.locator('[data-slot=plan-replacement-failure-message]')).toHaveText(NO_RESULT)
    await expect(banner).toContainText(plain(rp.failureBack, { code: 'KH-000012' }))
    await expect(banner.locator('[data-slot=plan-replacement-back]')).toHaveAttribute('href', '/ke-hoach-tau/KH-000012')
    await expect(page.locator('[data-slot=plan-fallback]')).toHaveCount(0)
    await expect(actionsGroup(page)).toHaveCount(0)
    await context.close()
  })

  test('kế hoạch thay thế đang tạo gợi ý đã quá hạn: câu riêng, không nhắc "đang áp dụng luật dự phòng"', async ({ browser }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    await mockPlan(page, () => ({
      json: replacementJson({
        status: 'COMPUTING',
        status_label: STATUS_LABELS.COMPUTING,
        job_deadline: '2020-01-01T00:00:00Z',
        approve_count: 0,
      }),
    }))
    await page.goto('/ke-hoach-tau/KH-000014')

    const limit = page.locator('[data-slot=plan-computing-limit]')
    await expect(limit).toHaveText(fill(vp.detail.replacementComputingOverdue, { code: 'KH-000012' }))
    await expect(limit).not.toHaveText(vp.detail.computingOverdue)
    await expect(page.locator('[data-slot=plan-fallback]')).toHaveCount(0)
    await expect(recomputeButton(page)).toHaveCount(0)
    await context.close()
  })

  test('kế hoạch cũ đã duyệt có kế hoạch thay thế mở: không "Sửa dòng", không "Phát hành N lệnh còn lại"', async ({ browser }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const old = detailJson({
      status: 'APPROVED',
      status_label: STATUS_LABELS.APPROVED,
      replacement_code: 'KH-000014',
      approve_count: 0,
      cancel_count: 0,
      latest_replacement: { code: 'KH-000014', status: 'PENDING_APPROVAL', failure_code: null },
    })
    await mockPlan(page, () => ({ json: old }))
    await page.goto('/ke-hoach-tau/KH-000012')

    await expect(page.locator('[data-slot=plan-replacement-open]')).toHaveText(plain(rp.open, { code: 'KH-000014' }))
    await expect(itemsTable(page).locator('[data-slot=item-edit]')).toHaveCount(0)
    await expect(approveBox(page)).toHaveCount(0)
    await expect(page.getByRole('button', { name: fill(qa.approve.reapprove, { count: 8 }) })).toHaveCount(0)
    await context.close()
  })

  test('kế hoạch đã bị thay: dòng "Đã được thay bằng KH-…" link tới kế hoạch thay thế, giữ bộ lọc', async ({ browser }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const superseded = detailJson({
      status: 'SUPERSEDED',
      status_label: STATUS_LABELS.SUPERSEDED,
      approve_count: 0,
      cancel_count: 0,
      latest_replacement: { code: 'KH-000014', status: 'APPROVED', failure_code: null },
    })
    await mockPlan(page, () => ({ json: superseded }))
    await page.goto('/ke-hoach-tau/KH-000012?trang-thai=da-thay')

    const line = page.locator('[data-slot=plan-superseded-by]')
    await expect(line).toHaveText(plain(rp.supersededBy, { code: 'KH-000014' }))
    await expect(line.locator('[data-slot=plan-superseded-by-link]')).toHaveAttribute('href', '/ke-hoach-tau/KH-000014?trang-thai=da-thay')
    await expect(page.locator('[data-slot=plan-replacement-open]')).toHaveCount(0)
    // Kế hoạch đã bị thay: ô đề xuất hay ô đích cũ đều không còn nghĩa, gạch ngang.
    await expect(itemsTable(page).locator('[data-slot=item-proposed]')).toHaveCount(0)
    await context.close()
  })

  test('kế hoạch cũ mà kế hoạch thay thế mới nhất không có kết quả: banner cảnh báo kèm nhãn lỗi và link kế hoạch thay thế', async ({
    browser,
  }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const old = detailJson({ latest_replacement: { code: 'KH-000014', status: 'CANCELLED', failure_code: 'EXPIRED' } })
    await mockPlan(page, () => ({ json: old }))
    await page.goto('/ke-hoach-tau/KH-000012')

    const banner = page.locator('[data-slot=plan-latest-replacement-failed]')
    await expect(banner).toHaveAttribute('data-variant', 'warning')
    await expect(banner).toHaveText(plain(rp.latestFailed, { code: 'KH-000014', label: rp.failures.EXPIRED }))
    await expect(banner.locator('[data-slot=plan-latest-replacement-link]')).toHaveAttribute('href', '/ke-hoach-tau/KH-000014')
    // Kế hoạch cũ không còn bị khóa: thao tác như thường.
    await expect(page.locator('[data-slot=plan-replacement-open]')).toHaveCount(0)
    await expect(recomputeButton(page)).toBeVisible()
    await context.close()
  })

  test('duyệt kế hoạch thay thế (giả): một lần bấm "Duyệt 2 lệnh" gửi POST, toast duyệt', async ({ browser }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const server: PlanServer = { plan: replacementJson() }
    const approved = replacementJson({
      status: 'APPROVED',
      status_label: STATUS_LABELS.APPROVED,
      approve_count: 0,
      cancel_count: 0,
      items: server.plan.items.map((item, index) => ({
        ...item,
        status: 'RELEASED',
        status_label: 'Đã phát hành',
        target: slot(index === 0 ? 'F7-1-1-1' : 'F7-1-1-2'),
        proposed_target: null,
        rtg_code: 'RTG-07',
      })),
    })
    const requests = await mockPlanActions(page, server, {
      answer: {
        approve: () => {
          server.plan = approved
          return { json: { plan: approved, released_count: 2, kept_count: 0 } }
        },
      },
    })
    await page.goto('/ke-hoach-tau/KH-000014')

    await expect(approveButton(page)).toHaveText(fill(qa.approve.submit, { count: 2 }))
    await approveButton(page).click()
    await expect(toasts(page)).toHaveText(fill(qa.approve.done, { code: 'KH-000014', released: 2 }))
    expect(requests.approve).toHaveLength(1)
    await expect(page.locator('[data-slot=plan-status]')).toHaveText(STATUS_LABELS.APPROVED)
    await expect(itemRow(page, 'L-000951').locator('[data-slot=item-target]')).toHaveText('F7-1-1-1')
    await expect(page.locator('[data-slot=plan-replacement-note]')).toHaveCount(0)
    await context.close()
  })

  test('kế hoạch thay thế đã hủy: dòng còn ô đề xuất hiện gạch ngang, không có "đề xuất"', async ({ browser }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const cancelled = replacementJson({
      status: 'CANCELLED',
      status_label: STATUS_LABELS.CANCELLED,
      approve_count: 0,
      cancel_count: 0,
      items: replacementJson().items.map((item) => ({ ...item, status: 'CANCELLED', status_label: 'Đã hủy' })),
    })
    await mockPlan(page, () => ({ json: cancelled }))
    await page.goto('/ke-hoach-tau/KH-000014')

    const first = itemRow(page, 'L-000951')
    await expect(first.locator('[data-slot=item-target]')).toHaveText(vp.dash)
    await expect(itemsTable(page).locator('[data-slot=item-proposed]')).toHaveCount(0)
    await expect(page.locator('[data-slot=plan-replacement-note]')).toHaveCount(0)
    await context.close()
  })
})
