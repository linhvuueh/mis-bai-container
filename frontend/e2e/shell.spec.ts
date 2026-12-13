import { readFileSync } from 'node:fs'

import {
  expect,
  test,
  type Browser,
  type BrowserContext,
  type Locator,
  type Page,
  type Request,
  type Route,
} from '@playwright/test'

import { frameFor, WIDE_MIN_WIDTH, type Frame } from '../src/features/shell/frame.ts'
import { E2E_GATE_LANE, LANE_PICKER_PATH } from './gate-lane.ts'
import { loginPath } from './login-path.ts'

// I/O Matrix story 1.4 phần B: khung giao diện, menu và màn đầu theo vai trò, theme Sáng/Tối,
// X1, nền tiếp cận, không cuộn ngang (dòng CSRF kiểm bằng pytest). Đăng xuất từ menu toàn
// màn nằm ở e2e/login.spec.ts; X1 khi chưa đăng nhập ở e2e/home.spec.ts. Cuối file là các
// dòng frontend của I/O Matrix story 1.5 (hết phiên, báo trước, gia hạn, quay lại đúng chỗ).
//
// Mỗi vai trò chỉ đăng nhập một lần (năm test đầu, mỗi vai trò một test), các test sau dùng
// lại phiên đó: máy chủ chặn khi có hơn 30 lần đăng nhập mỗi phút theo IP (mặc định của
// allauth), và mọi file
// e2e cùng chung một IP. Vì vậy các test trong file chạy nối tiếp, đúng thứ tự; test cuối
// đăng xuất (hủy phiên của Điều độ/Quản trị) nên phải đứng cuối.
test.describe.configure({ mode: 'serial' })

const common = JSON.parse(
  readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8'),
) as {
  app: { name: string; documentTitle: string }
  skipToContent: string
  form: { required: string }
  login: {
    username: string
    password: string
    submit: string
    sessionExpired: string
    entry: Record<'noi-bo' | 'khach-hang', { heading: string }>
  }
  shell: {
    demoEnvironment: string
    mainNav: string
    screens: Record<
      | Screen
      | WideScreen
      | 'nhat-ky'
      | 'container'
      | 'hang-doi'
      | 'luot-xe'
      | 'luot-xe-cong'
      | 'ke-hoach-tau'
      | 'da-xu-ly'
      | 'tra-cuu-container'
      | 'chon-lan',
      string
    >
    search: { label: string }
    groups: { 'bao-cao': string; 'quan-tri': string }
    emptyState: string
    theme: { group: string; light: string; dark: string }
    account: { logout: string }
    fieldMenu: { open: string; title: string; close: string; nav: string }
    sessionWarning: { title: string; message: string; extend: string }
  }
  x1: {
    forbidden: { heading: string; hint: string }
    notFound: { heading: string; hint: string }
    backTo: string
  }
  errors: { network: string }
  yardOverview: { map: { heading: string } }
  dashboard: { kpis: { heading: string } }
  gateTransactions: { tableLabel: string; empty: string; approval: { listLabel: string; empty: string } }
  gateLane: { submit: string }
  gateIn: { code: { label: string } }
}

type Screen = 'giao-dich' | 'vao-cong' | 'cho-duyet' | 'cabin' | 'bai' | 'bao-cao'
/** Màn đầu khi cửa sổ ≥ 1024px khác màn đầu hẹp: G6 của GATE (story 3.5 phần B). */
type WideScreen = 'import-co-hai-quan'
type RoleKey = 'CUSTOMER' | 'GATE' | 'RTG_OPERATOR' | 'DISPATCHER_ADMIN' | 'MANAGER'

// Bảng màn đầu của spec (src/features/shell/screens.ts là bản trong code). Nhãn vai trò do
// máy chủ soạn (mis/common/roles.py) nên ghi thẳng ở đây. `screen` là màn đầu khi cửa sổ hẹp
// (< 1024px); `wideScreen` (nếu có) là màn đầu khi rộng: GATE trên máy tính vào G6 · Import cờ hải
// quan, trên điện thoại (làn IN của e2e/gate-lane.ts) vào G2 · Vào cổng (story 3.5 phần B, 5.4 phần B).
const ROLES: Record<
  RoleKey,
  { username: string; screen: Screen; wideScreen?: WideScreen; label: string }
> = {
  CUSTOMER: { username: 'e2e-khach-hang', screen: 'giao-dich', label: 'Khách hàng' },
  GATE: { username: 'e2e-vao-thang', screen: 'vao-cong', wideScreen: 'import-co-hai-quan', label: 'Cổng' },
  RTG_OPERATOR: { username: 'e2e-rtg', screen: 'cabin', label: 'Lái RTG' },
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', screen: 'bai', label: 'Điều độ/Quản trị' },
  // Quản lý vào S1 · Dashboard vận hành (story 8.2); mục menu đầu vẫn là "Tổng quan bãi".
  MANAGER: { username: 'e2e-quan-ly', screen: 'bao-cao', label: 'Quản lý' },
}
const ROLE_KEYS = Object.keys(ROLES) as RoleKey[]
/** Khung của vai trò ở độ rộng cửa sổ: dùng đúng luật của app (src/features/shell/frame.ts; GATE từ
 *  1024px dùng top bar, story 3.2 phần C). */
function frameAt(role: RoleKey, width: number): Frame {
  return frameFor(role, width >= WIDE_MIN_WIDTH)
}
/** Vai trò xem được từng màn đầu (src/features/shell/screens.ts): D1 cho Điều độ/Quản trị và Quản
 *  lý (story 2.7), S1 (Dashboard vận hành, story 8.2) cho cả hai vai trò đó, G6 (màn đầu của GATE trên máy tính) chỉ GATE. */
const SCREEN_ROLES: Record<Screen | WideScreen, readonly RoleKey[]> = {
  'giao-dich': ['CUSTOMER'],
  'vao-cong': ['GATE'],
  'cho-duyet': ['GATE'],
  'import-co-hai-quan': ['GATE'],
  cabin: ['RTG_OPERATOR'],
  bai: ['DISPATCHER_ADMIN', 'MANAGER'],
  'bao-cao': ['DISPATCHER_ADMIN', 'MANAGER'],
}
const SCREEN_KEYS = Object.keys(SCREEN_ROLES) as (Screen | WideScreen)[]
/** Vai trò có mục "Kế hoạch tàu" (D3, story 6.2 phần B) ngay sau màn đầu "Tổng quan bãi"; Quản lý không có. */
const VESSEL_PLAN_ROLES: readonly RoleKey[] = ['DISPATCHER_ADMIN']
/** Vai trò có mục "Hàng đợi" (D5, story 4.4 phần B) sau màn đầu "Tổng quan bãi" (và "Kế hoạch tàu"). */
const QUEUE_ROLES: readonly RoleKey[] = ['DISPATCHER_ADMIN', 'MANAGER']
/** Vai trò có mục "Lượt xe" (D6, story 5.10 phần B) ngay sau "Hàng đợi". */
const TRUCK_VISIT_MONITOR_ROLES: readonly RoleKey[] = ['DISPATCHER_ADMIN', 'MANAGER']
/** Vai trò có mục "Container" (D7, story 2.9) sau "Hàng đợi", và ô tìm container ở top bar. */
const CONTAINER_ROLES: readonly RoleKey[] = ['DISPATCHER_ADMIN', 'MANAGER']
/** Vai trò có nhóm "Báo cáo" (S1 · Dashboard vận hành, story 8.2) sau "Container". */
const REPORT_ROLES: readonly RoleKey[] = ['DISPATCHER_ADMIN', 'MANAGER']
/** Vai trò có thêm mục "Nhật ký" (S3, story 1.6) sau màn đầu. */
const AUDIT_ROLES: readonly RoleKey[] = ['DISPATCHER_ADMIN', 'MANAGER']
/** Vai trò có thêm mục "Quản trị" sau "Nhật ký": Điều độ/Quản trị (D4 · Tàu/chuyến, D9 · Cấu hình
 *  bãi, D10 · Thiết bị, D11 · Tài khoản) và Quản lý (D4, D9, D10 chỉ xem, story 2.1–2.3). */
const ADMIN_ROLES: readonly RoleKey[] = ['DISPATCHER_ADMIN', 'MANAGER']

/** Nhãn các mục menu của vai trò ở độ rộng cửa sổ `width`, theo thứ tự. */
function navLabels(role: RoleKey, width: number): string[] {
  // Mục đầu: màn đầu của vai trò, trừ Quản lý (màn đầu S1 nằm trong nhóm "Báo cáo", mục đầu vẫn là D1).
  const labels = [common.shell.screens[role === 'MANAGER' ? 'bai' : ROLES[role].screen]]
  // Khách hàng: "Giao dịch · Lượt xe" (K3, story 3.3).
  if (role === 'CUSTOMER') labels.push(common.shell.screens['luot-xe'])
  // GATE: "Chờ duyệt · Đã xử lý · Container" (story 3.2 phần D, G5 story 3.4 phần B); trên điện thoại
  // "Vào cổng" (G2, story 5.4 phần B; chỉ khung hẹp) đứng đầu, trên máy tính "Import cờ hải quan" (G6,
  // story 3.5 phần B).
  if (role === 'GATE') {
    labels.splice(
      0,
      labels.length,
      common.shell.screens[width >= WIDE_MIN_WIDTH ? 'import-co-hai-quan' : 'vao-cong'],
      common.shell.screens['cho-duyet'],
      common.shell.screens['da-xu-ly'],
      common.shell.screens['tra-cuu-container'],
    )
  }
  if (VESSEL_PLAN_ROLES.includes(role)) labels.push(common.shell.screens['ke-hoach-tau'])
  if (QUEUE_ROLES.includes(role)) labels.push(common.shell.screens['hang-doi'])
  if (TRUCK_VISIT_MONITOR_ROLES.includes(role)) labels.push(common.shell.screens['luot-xe-cong'])
  if (CONTAINER_ROLES.includes(role)) labels.push(common.shell.screens.container)
  // Nhóm "Báo cáo" (S1, story 8.2) đứng sau "Container" (thứ tự SCREENS).
  if (REPORT_ROLES.includes(role)) labels.push(common.shell.groups['bao-cao'])
  if (AUDIT_ROLES.includes(role)) labels.push(common.shell.screens['nhat-ky'])
  if (ADMIN_ROLES.includes(role)) labels.push(common.shell.groups['quan-tri'])
  return labels
}
const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const PHONE = { width: 390, height: 844 }
/** Vai trò dùng top bar ở máy tính (gồm GATE và Lái RTG từ 1024px) và vai trò dùng header hiện trường ở điện
 *  thoại. */
const DESKTOP_ROLES = ROLE_KEYS.filter((role) => frameAt(role, DESKTOP.width) === 'top-bar')
const FIELD_ROLES = ROLE_KEYS.filter((role) => frameAt(role, PHONE.width) === 'field')
const THEME_COLOR = { light: '#e5e5e5', dark: '#121212' }
const DARK_CLASS = /(^|\s)dark(\s|$)/

/** Phiên đã đăng nhập của từng vai trò (chỉ cookie), do test đăng nhập của vai trò đó ghi lại. */
const sessions = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

/** Dòng đầu header hiện trường của Lái RTG (story 4.1 phần B): "Lái RTG" khi chưa được gán ca này,
 *  hoặc "RTG · block · ca" khi e2e/phan-cong-ca.spec.ts (chạy song song, cùng tài khoản e2e-rtg) vừa
 *  gán một RTG `E2E-…` vào ca hiện tại, hay luồng thật của e2e/cabin.spec.ts vừa gán RTG thật của block
 *  có container e2e. */
const RTG_HEADER_ASSIGNED = /^[A-Z0-9-]+( · .+)? · Ca (ngày|đêm)$/

/** Thay biến `{{tên}}` trong chuỗi dịch. */
function fill(template: string, values: Record<string, string>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => values[key] ?? '')
}

/** Màn đầu của vai trò ở độ rộng cửa sổ `width`. */
function homeScreen(role: RoleKey, width: number): Screen | WideScreen {
  const { screen, wideScreen } = ROLES[role]
  return width >= WIDE_MIN_WIDTH && wideScreen ? wideScreen : screen
}

function homePath(role: RoleKey, width: number): string {
  return `/${homeScreen(role, width)}`
}

function homeUrl(role: RoleKey, width: number): RegExp {
  return new RegExp(`${homePath(role, width)}$`)
}

/** Độ rộng cửa sổ mặc định của `openAs`: điện thoại cho vai trò dùng header hiện trường ở đó (GATE,
 *  Lái RTG), máy tính cho các vai trò còn lại. */
function defaultViewport(role: RoleKey) {
  return frameAt(role, PHONE.width) === 'field' ? PHONE : DESKTOP
}

function title(page: string): string {
  return fill(common.app.documentTitle, { page })
}

/** Trang mới đã đăng nhập bằng vai trò `role`. */
async function openAs(
  browser: Browser,
  role: RoleKey,
  viewport = defaultViewport(role),
): Promise<{ context: BrowserContext; page: Page }> {
  const cookies = sessions.get(role)
  expect(cookies, `chưa có phiên của ${role} (test đăng nhập đầu tiên fail?)`).toBeDefined()
  const context = await browser.newContext({ viewport, storageState: { cookies: cookies!, origins: [] } })
  return { context, page: await context.newPage() }
}

function heading(page: Page) {
  return page.getByRole('heading', { level: 1 })
}

/** Vùng role="status" của màn, trừ vùng toast dùng chung (src/components/ui/toast.tsx), vốn
 *  luôn có trong DOM để trình đọc màn hình đọc được toast mới. */
function pageStatus(page: Page) {
  return page.getByRole('status').and(page.locator(':not([data-slot="toast-region"])'))
}

/** Đưa điểm bắt đầu Tab về đầu trang như khi vừa Tab từ thanh địa chỉ vào: Tab qua phần tử
 *  cuối thì focus ra khỏi trang (body), Tab tiếp theo bắt đầu từ đầu trang.
 *  D1 (story 2.7) có 24 nút block, 3 chip lọc và vài nút khác nên cần nhiều lượt Tab hơn. */
async function tabOutOfPage(page: Page) {
  for (let presses = 0; presses < 60; presses += 1) {
    await page.keyboard.press('Tab')
    if (await page.evaluate<boolean>('document.activeElement === document.body')) return
  }
  throw new Error('Tab 60 lần vẫn chưa ra khỏi trang')
}

/** Theo dõi request API không phải poll (không có `X-MIS-Poll: 1`) của trang; gọi trước `goto`. Máy
 *  chủ gia hạn phiên và gửi lại cookie phiên ở các request đó (lần tải đầu của D1: sơ đồ bãi, khối
 *  cần xử lý, làn và cảnh báo), nên test giả "mất cookie" phải chờ chúng xong rồi mới xóa cookie,
 *  không thì cookie quay lại và C2 đưa thẳng về /bai. Chỉ chờ dòng độ mới đầu tiên thì chưa đủ: khối
 *  cần xử lý có thể hiện dòng của nó trước khi GET /api/yard/overview trả về. */
function trackSessionWrites(page: Page) {
  const pending = new Set<Request>()
  page.on('request', (request) => {
    const api = new URL(request.url()).pathname.startsWith('/api/')
    if (api && request.headers()['x-mis-poll'] !== '1') pending.add(request)
  })
  const done = (request: Request) => pending.delete(request)
  page.on('requestfinished', done)
  page.on('requestfailed', done)
  return {
    /** D1 đã hiện sơ đồ bãi (các khối khác bắt đầu tải cùng lúc) và không còn request nào ở trên chưa xong. */
    async settled() {
      // Dòng độ mới của sơ đồ bãi (không phải của khối cần xử lý). Không tìm theo role: lúc dialog cảnh
      // báo đang mở, getByRole không thấy vùng "Sơ đồ bãi".
      await expect(page.locator('[data-slot="freshness"]:not([data-slot="attention-panel"] *)')).toBeVisible()
      await expect.poll(() => pending.size).toBe(0)
    },
  }
}

async function horizontalOverflow(page: Page): Promise<number> {
  // Biểu thức dạng chuỗi: tsconfig.node của e2e không có kiểu DOM.
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

// Mỗi vai trò một test (chạy nối tiếp, cùng ghi phiên cho các test sau): cả năm lượt đăng nhập
// trong một test sát hạn 30 giây khi máy tải nặng (27 giây ở lượt e2e ngày 23/11/2026).
for (const role of ROLE_KEYS) {
  test(`đăng nhập ${role} vào đúng màn đầu: h1, trạng thái trống, focus, tiêu đề`, async ({ browser }) => {
    const { username, screen } = ROLES[role]
    const viewport = defaultViewport(role)
    const context = await browser.newContext({ viewport })
    const page = await context.newPage()

    await page.goto(loginPath(role))
    await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
    await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: common.login.submit, exact: true }).click()

    if (role === 'GATE' && viewport.width < WIDE_MIN_WIDTH) {
      // GATE trên điện thoại vừa đăng nhập: trang chọn làn trước (story 5.1 phần B). Chọn làn e2e
      // (e2e/gate-lane.ts) thì vào màn đầu; phiên lưu lại mang sẵn làn cho các test sau.
      await expect(page, role).toHaveURL(new RegExp(`${LANE_PICKER_PATH}$`))
      await expect(heading(page)).toHaveText(common.shell.screens['chon-lan'])
      await expect(heading(page)).toBeFocused()
      await page.getByRole('radio', { name: E2E_GATE_LANE.label, exact: true }).check()
      await page.getByRole('button', { name: common.gateLane.submit, exact: true }).click()
    }

    await expect(page, role).toHaveURL(homeUrl(role, viewport.width))
    await expect(heading(page)).toHaveText(common.shell.screens[screen])
    await expect(heading(page)).toBeFocused()
    await expect(page).toHaveTitle(title(common.shell.screens[screen]))
    if (screen === 'bai') {
      // D1 đã có màn thật (story 2.7): vùng sơ đồ bãi thay cho trạng thái trống.
      await expect(page.getByRole('region', { name: common.yardOverview.map.heading, exact: true })).toBeVisible()
      await expect(page.getByText(common.shell.emptyState)).toHaveCount(0)
    } else if (screen === 'bao-cao') {
      // S1 đã có màn thật (story 8.2): thẻ KPI hôm nay, không còn câu khung trống.
      await expect(page.getByRole('heading', { name: common.dashboard.kpis.heading, exact: true })).toBeVisible()
      await expect(page.getByText(common.shell.emptyState)).toHaveCount(0)
    } else if (screen === 'giao-dich') {
      // K1 đã có màn thật (story 3.1 phần B): bảng giao dịch, hoặc câu trống của K1; không còn câu
      // khung trống.
      const k1 = page
        .getByRole('region', { name: common.gateTransactions.tableLabel, exact: true })
        .or(page.getByText(common.gateTransactions.empty, { exact: true }))
      await expect(k1).toBeVisible()
      await expect(page.getByText(common.shell.emptyState)).toHaveCount(0)
    } else if (screen === 'vao-cong') {
      // G2 (story 5.4 phần B): bước 1 "Mã lượt", ô mã lượt sau tiền tố LX-.
      await expect(page.locator('[data-slot=step-heading]')).toBeVisible()
      await expect(page.getByRole('textbox', { name: common.gateIn.code.label })).toBeVisible()
      await expect(page.getByText(common.shell.emptyState)).toHaveCount(0)
    } else if (screen === 'cho-duyet') {
      // G1 đã có màn thật (story 3.2 phần B): danh sách thẻ chờ duyệt, hoặc câu trống của G1.
      const g1 = page
        .getByRole('list', { name: common.gateTransactions.approval.listLabel, exact: true })
        .or(page.getByText(common.gateTransactions.approval.empty, { exact: true }))
      await expect(g1).toBeVisible()
      await expect(page.getByText(common.shell.emptyState)).toHaveCount(0)
    } else if (screen === 'cabin') {
      // R1 đã có màn thật (story 4.1 phần B, 4.5 phần B): một trạng thái của cabin, hoặc thẻ lệnh
      // (thường là "chưa gán"; e2e/phan-cong-ca.spec.ts và e2e/cabin.spec.ts chạy song song có thể vừa
      // gán e2e-rtg), không còn câu khung trống.
      await expect(page.getByRole('main').locator('[data-cabin-state]')).toBeVisible()
      await expect(page.getByText(common.shell.emptyState)).toHaveCount(0)
    } else {
      await expect(page.getByRole('main').getByText(common.shell.emptyState, { exact: true })).toBeVisible()
    }

    // Đã đăng nhập mà mở / hay C2 thì vào màn đầu của vai trò.
    await page.goto('/')
    await expect(page, `${role} mở /`).toHaveURL(homeUrl(role, viewport.width))
    await page.goto('/dang-nhap')
    await expect(page, `${role} mở /dang-nhap`).toHaveURL(homeUrl(role, viewport.width))
    // Màn đầu theo độ rộng lúc chuyển (story 3.5 phần B): cùng phiên, cửa sổ máy tính thì GATE vào G6.
    if (ROLES[role].wideScreen) {
      await page.setViewportSize(DESKTOP)
      await page.goto('/')
      await expect(page, `${role} mở / ở ${DESKTOP.width}px`).toHaveURL(homeUrl(role, DESKTOP.width))
      const wideHome = common.shell.screens[homeScreen(role, DESKTOP.width)]
      await expect(heading(page)).toHaveText(wideHome)
      await expect(heading(page)).toBeFocused()
      await expect(page).toHaveTitle(title(wideHome))
      await page.goto('/dang-nhap')
      await expect(page, `${role} mở /dang-nhap ở ${DESKTOP.width}px`).toHaveURL(homeUrl(role, DESKTOP.width))
    }

    sessions.set(role, (await context.storageState()).cookies)
    await context.close()
  })
}

test('top bar ở 1440 px: tên sản phẩm, nhãn demo, nav-pill, Sáng/Tối, menu tài khoản', async ({
  browser,
}) => {
  for (const role of DESKTOP_ROLES) {
    const { username, label } = ROLES[role]
    const screen = homeScreen(role, DESKTOP.width)
    const { context, page } = await openAs(browser, role, DESKTOP)
    await page.goto(homePath(role, DESKTOP.width))
    await expect(heading(page)).toHaveText(common.shell.screens[screen])

    const banner = page.getByRole('banner')
    await expect(banner).toContainText(common.app.name)
    await expect(banner).toContainText(common.shell.demoEnvironment)
    // Dính trên cùng, nền đặc canvas, viền dưới 1px line.
    await expect(banner).toHaveCSS('position', 'sticky')
    await expect(banner).toHaveCSS('background-color', 'rgb(229, 229, 229)')
    await expect(banner).toHaveCSS('border-bottom-width', '1px')
    await expect(banner).toHaveCSS('border-bottom-color', 'rgb(220, 220, 215)')

    // Menu chỉ có màn đã có mà vai trò được xem: màn đầu, thêm "Nhật ký" (story 1.6) và "Quản
    // trị" (story 1.7, Quản lý từ story 2.1) với Điều độ/Quản trị và Quản lý. Mục đang chọn
    // nền mint, chữ 600, aria-current="page"; các mục khác không.
    const nav = page.getByRole('navigation', { name: common.shell.mainNav })
    const items = nav.getByRole('link')
    // GATE: "Import cờ hải quan" (màn đầu, đang chọn) đứng đầu; mục "Chờ duyệt" kèm số giao dịch chờ
    // duyệt khi đã có số (CSDL dev, không biết trước).
    await expect(items, role).toHaveText(
      navLabels(role, DESKTOP.width).map((text) =>
        text === common.shell.screens['cho-duyet'] ? new RegExp(`^${text}( \\(\\d+\\))?$`) : text,
      ),
    )
    // Mục đang chọn là mục của màn đầu: mục đầu tiên, trừ Quản lý (màn đầu S1 nằm trong nhóm "Báo cáo").
    const labels = navLabels(role, DESKTOP.width)
    const currentIndex = role === 'MANAGER' ? labels.indexOf(common.shell.groups['bao-cao']) : 0
    const current = items.nth(currentIndex)
    await expect(current).toHaveAttribute('aria-current', 'page')
    await expect(current).toHaveCSS('background-color', 'rgb(209, 255, 202)')
    await expect(current).toHaveCSS('font-weight', '600')
    for (let index = 0; index < labels.length; index += 1) {
      if (index !== currentIndex) await expect(items.nth(index)).not.toHaveAttribute('aria-current', 'page')
    }
    // Ô tìm container (story 2.9) chỉ với vai trò mở được D7; không có dòng độ mới ở top bar.
    await expect(banner.getByRole('searchbox', { name: common.shell.search.label })).toHaveCount(
      CONTAINER_ROLES.includes(role) ? 1 : 0,
    )

    const themeGroup = banner.getByRole('group', { name: common.shell.theme.group })
    await expect(themeGroup.getByRole('button', { name: common.shell.theme.light })).toHaveAttribute('aria-pressed', 'true')
    await expect(themeGroup.getByRole('button', { name: common.shell.theme.dark })).toHaveAttribute('aria-pressed', 'false')

    // Nút tài khoản mở menu có "Đăng xuất"; Esc đóng và trả focus về nút.
    const account = banner.getByRole('button', { name: new RegExp(username) })
    // Tên đọc được gồm cả vai trò (chữ ẩn sau tên).
    await expect(account).toHaveAccessibleName(new RegExp(`^${username}\\s*,\\s*${label}$`))
    await expect(account).toHaveAttribute('aria-haspopup', 'menu')
    await expect(account).toHaveAttribute('aria-expanded', 'false')
    await account.click()
    await expect(account).toHaveAttribute('aria-expanded', 'true')
    const menu = page.getByRole('menu')
    await expect(menu).toBeVisible()
    await expect(menu.getByRole('menuitem', { name: common.shell.account.logout })).toBeVisible()
    if (role === 'RTG_OPERATOR') {
      // Lái RTG trên máy tính (R1 máy tính): cùng top bar như Điều độ, nav-pill một mục "Cabin RTG"
      // (đã kiểm ở trên); menu tài khoản có dòng tài khoản và dòng vai trò "Lái RTG"; không còn dòng đầu
      // của header hiện trường.
      await expect(menu).toContainText(username)
      await expect(menu).toContainText(label)
      await expect(page.locator('[data-slot=field-header-title]')).toHaveCount(0)
    }
    await page.keyboard.press('Escape')
    await expect(menu).toHaveCount(0)
    await expect(account).toBeFocused()
    await expect(account).toHaveAttribute('aria-expanded', 'false')

    // Khung máy tính không có nút "Menu" của hiện trường.
    await expect(page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })).toHaveCount(0)
    await context.close()
  }
})

test('header hiện trường: tên vai trò, nút "Menu"; dialog có Sáng/Tối, Đăng xuất; Esc và "Đóng" trả focus', async ({
  browser,
}) => {
  for (const role of FIELD_ROLES) {
    const { screen, label } = ROLES[role]
    // GATE và Lái RTG: header hiện trường chỉ dưới 1024px (máy tính: top bar, test ở trên).
    for (const viewport of [PHONE, DESKTOP].filter((size) => frameAt(role, size.width) === 'field')) {
      const { context, page } = await openAs(browser, role, viewport)
      await page.goto(homePath(role, viewport.width))
      await expect(heading(page)).toHaveText(common.shell.screens[screen])

      // Header hiện trường: không có nav-pill của top bar (mục điều hướng của GATE nằm cạnh tên vai
      // trò, kiểm ở e2e/cho-duyet.spec.ts).
      const banner = page.getByRole('banner')
      if (role === 'RTG_OPERATOR') {
        // Lái RTG (story 4.1 phần B): dòng đầu là "Lái RTG" khi chưa được gán ca này, hoặc RTG · block
        // · ca khi e2e/phan-cong-ca.spec.ts (song song) vừa gán.
        const headerTitle = banner.locator('[data-slot=field-header-title]')
        await expect(headerTitle).toHaveText(new RegExp(`^${label}$|${RTG_HEADER_ASSIGNED.source}`))
      } else {
        // GATE (story 5.1 phần B): dòng đầu là tên làn đang chọn (phiên đã chọn làn e2e).
        const titleText = role === 'GATE' ? E2E_GATE_LANE.label : label
        await expect(banner.locator('[data-slot=field-header-title]')).toHaveText(titleText)
      }
      await expect(page.getByRole('navigation', { name: common.shell.mainNav })).toHaveCount(0)

      const menuButton = banner.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })
      await menuButton.click()
      const dialog = page.getByRole('dialog', { name: common.shell.fieldMenu.title })
      await expect(dialog).toBeVisible()
      await expect(dialog).toHaveAttribute('aria-modal', 'true')
      const themeGroup = dialog.getByRole('group', { name: common.shell.theme.group })
      await expect(themeGroup.getByRole('button', { name: common.shell.theme.light })).toHaveAttribute('aria-pressed', 'true')
      await expect(themeGroup.getByRole('button', { name: common.shell.theme.dark })).toHaveAttribute('aria-pressed', 'false')
      await expect(dialog.getByRole('button', { name: common.shell.account.logout, exact: true })).toBeVisible()

      await page.keyboard.press('Escape')
      await expect(dialog).toHaveCount(0)
      await expect(menuButton).toBeFocused()

      await menuButton.click()
      await dialog.getByRole('button', { name: common.shell.fieldMenu.close, exact: true }).click()
      await expect(dialog).toHaveCount(0)
      await expect(menuButton).toBeFocused()
      await context.close()
    }
  }
})

test('X1: sai vai trò thì "không có quyền" trong khung của vai trò; link về màn đầu', async ({
  browser,
}) => {
  // GATE mở /bai: X1 không có quyền trong khung của GATE, link về màn đầu theo độ rộng (story 3.5
  // phần B): /vao-cong trên điện thoại (làn IN, story 5.4 phần B), /import-co-hai-quan trên máy tính.
  for (const viewport of [PHONE, DESKTOP]) {
    const home = homeScreen('GATE', viewport.width)
    const gate = await openAs(browser, 'GATE', viewport)
    await gate.page.goto('/bai')
    await expect(gate.page).toHaveURL(/\/bai$/)
    await expect(heading(gate.page)).toHaveText(common.x1.forbidden.heading)
    await expect(heading(gate.page)).toBeFocused()
    await expect(gate.page).toHaveTitle(title(common.x1.forbidden.heading))
    await expect(gate.page.getByText(common.x1.forbidden.hint, { exact: true })).toBeVisible()
    await expect(gate.page.getByText('403')).toHaveCount(0)
    await expect(gate.page.getByText(common.shell.emptyState)).toHaveCount(0)
    // Đổi màn: focus vào h1 mới, tiêu đề đổi theo.
    await gate.page.getByRole('link', { name: fill(common.x1.backTo, { page: common.shell.screens[home] }) }).click()
    await expect(gate.page, `${viewport.width}px`).toHaveURL(homeUrl('GATE', viewport.width))
    await expect(heading(gate.page)).toHaveText(common.shell.screens[home])
    await expect(heading(gate.page)).toBeFocused()
    await expect(gate.page).toHaveTitle(title(common.shell.screens[home]))
    await gate.context.close()
  }
})

// Mỗi màn đầu chỉ cho đúng các vai trò của nó: mọi vai trò mở mọi màn đầu mà vai trò không xem
// được. Một test mỗi vai trò, để mỗi test dưới hạn 30 giây khi cả bộ e2e chạy song song.
for (const role of ROLE_KEYS) {
  test(`X1: ${role} mở màn đầu của vai trò khác thì "không có quyền"`, async ({ browser }) => {
    const { context, page } = await openAs(browser, role)
    for (const screen of SCREEN_KEYS.filter((key) => !SCREEN_ROLES[key].includes(role))) {
      await page.goto(`/${screen}`)
      await expect(heading(page), `${role} mở /${screen}`).toHaveText(common.x1.forbidden.heading)
    }
    await context.close()
  })
}

test('X1: đường dẫn không có thì "không tìm thấy", link về màn đầu; chưa đăng nhập thì về C2', async ({
  browser,
}) => {

  // Đã đăng nhập, đường dẫn không có: X1 không tìm thấy trong top bar, link về màn đầu.
  const dispatcher = await openAs(browser, 'DISPATCHER_ADMIN')
  await dispatcher.page.goto('/khong-co')
  await expect(heading(dispatcher.page)).toHaveText(common.x1.notFound.heading)
  await expect(dispatcher.page.getByText(common.x1.notFound.hint, { exact: true })).toBeVisible()
  await expect(dispatcher.page.getByText('404')).toHaveCount(0)
  await expect(dispatcher.page.getByRole('navigation', { name: common.shell.mainNav })).toBeVisible()
  await dispatcher.page.getByRole('link', { name: fill(common.x1.backTo, { page: common.shell.screens.bai }) }).click()
  await expect(dispatcher.page).toHaveURL(homeUrl('DISPATCHER_ADMIN', DESKTOP.width))
  await dispatcher.context.close()

  // Chưa đăng nhập mở màn đầu: về C2.
  const anonymous = await browser.newContext()
  const anonymousPage = await anonymous.newPage()
  await anonymousPage.goto('/bai')
  await expect(anonymousPage).toHaveURL(/\/dang-nhap$/)
  await anonymous.close()
})

test('theme: bấm "Tối" đổi ngay, tải lại vẫn tối trước khi app chạy, C2 vẫn sáng', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const html = page.locator('html')
  const themeColor = page.locator('meta[name="theme-color"]')
  await page.goto('/bai')
  await expect(heading(page)).toBeVisible()
  await expect(html).not.toHaveClass(DARK_CLASS)
  await expect(html).toHaveCSS('color-scheme', 'light')
  await expect(themeColor).toHaveAttribute('content', THEME_COLOR.light)

  const darkButton = page.getByRole('button', { name: common.shell.theme.dark })
  await darkButton.click()
  await expect(darkButton).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('button', { name: common.shell.theme.light })).toHaveAttribute('aria-pressed', 'false')
  await expect(html).toHaveClass(DARK_CLASS)
  await expect(html).toHaveCSS('color-scheme', 'dark')
  await expect(themeColor).toHaveAttribute('content', THEME_COLOR.dark)
  await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(18, 18, 18)')
  expect(await page.evaluate<string | null>("localStorage.getItem('mis-theme')")).toBe('dark')

  // Tải lại mà chặn module của app: chỉ còn script inline trong index.html, vẫn tối.
  await page.route('**/src/main.tsx*', (route) => route.abort())
  await page.reload()
  await expect(html).toHaveClass(DARK_CLASS)
  await expect(html).toHaveCSS('color-scheme', 'dark')
  await expect(themeColor).toHaveAttribute('content', THEME_COLOR.dark)
  await page.unroute('**/src/main.tsx*')
  await page.reload()
  await expect(page.getByRole('button', { name: common.shell.theme.dark })).toHaveAttribute('aria-pressed', 'true')
  await context.close()

  // Chưa đăng nhập, đã chọn tối: C2 vẫn sáng (cả trước khi app chạy), màn khác theo lựa chọn.
  const anonymous = await browser.newContext()
  await anonymous.addInitScript("window.localStorage.setItem('mis-theme', 'dark')")
  const anonymousPage = await anonymous.newPage()
  await anonymousPage.goto('/dang-nhap')
  await expect(heading(anonymousPage)).toHaveText(common.login.entry['noi-bo'].heading, { timeout: 15_000 })
  await expect(anonymousPage.locator('html')).not.toHaveClass(DARK_CLASS)
  await expect(anonymousPage.locator('html')).toHaveCSS('color-scheme', 'light')
  await expect(anonymousPage.locator('meta[name="theme-color"]')).toHaveAttribute('content', THEME_COLOR.light)
  await anonymousPage.goto('/khong-co')
  await expect(heading(anonymousPage)).toHaveText(common.x1.notFound.heading)
  await expect(anonymousPage.locator('html')).toHaveClass(DARK_CLASS)
  await anonymous.close()
})

test('theme: localStorage bị chặn thì dùng sáng, đổi theme vẫn được, không lỗi trang', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await context.addInitScript(`
    Object.defineProperty(window, 'localStorage', {
      configurable: true,
      get() { throw new DOMException('Bị chặn', 'SecurityError') },
    })
  `)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))

  await page.goto('/bai')
  await expect(heading(page)).toHaveText(common.shell.screens.bai)
  expect(await page.evaluate<boolean>("(() => { try { localStorage; return false } catch { return true } })()")).toBe(true)
  await expect(page.locator('html')).not.toHaveClass(DARK_CLASS)
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute('content', THEME_COLOR.light)

  await page.getByRole('button', { name: common.shell.theme.dark }).click()
  await expect(page.locator('html')).toHaveClass(DARK_CLASS)
  // Không lưu được: tải lại thì về sáng.
  await page.reload()
  await expect(heading(page)).toBeVisible()
  await expect(page.locator('html')).not.toHaveClass(DARK_CLASS)
  expect(errors).toEqual([])
  await context.close()
})

test('tiếp cận: "Bỏ qua tới nội dung", focus h1, document.title, thứ tự Tab theo thứ tự đọc', async ({
  browser,
}) => {
  const dispatcher = await openAs(browser, 'DISPATCHER_ADMIN')
  const page = dispatcher.page
  await page.goto('/bai')
  await expect(heading(page)).toBeFocused()
  await expect(page).toHaveTitle(title(common.shell.screens.bai))

  // Từ đầu trang: Tab đầu tiên tới link bỏ qua (hiện khi có focus), Enter đưa focus về h1.
  await tabOutOfPage(page)
  await page.keyboard.press('Tab')
  const skip = page.getByRole('link', { name: common.skipToContent })
  await expect(skip).toBeFocused()
  expect((await skip.boundingBox())?.width ?? 0).toBeGreaterThan(40)
  await page.keyboard.press('Enter')
  await expect(heading(page)).toBeFocused()
  await expect(page).toHaveURL(/\/bai$/)

  // Thứ tự Tab của top bar: link bỏ qua, các mục menu, ô tìm container, Sáng, Tối, tài khoản.
  await tabOutOfPage(page)
  const navLinks = page.getByRole('navigation', { name: common.shell.mainNav }).getByRole('link')
  const order = [
    skip,
    ...navLabels('DISPATCHER_ADMIN', DESKTOP.width).map((_, index) => navLinks.nth(index)),
    page.getByRole('searchbox', { name: common.shell.search.label }),
    page.getByRole('button', { name: common.shell.theme.light }),
    page.getByRole('button', { name: common.shell.theme.dark }),
    page.getByRole('banner').getByRole('button', { name: new RegExp(ROLES.DISPATCHER_ADMIN.username) }),
  ]
  for (const target of order) {
    await page.keyboard.press('Tab')
    await expect(target).toBeFocused()
  }
  await dispatcher.context.close()

  // Hiện trường: link bỏ qua rồi nút "Menu".
  const gate = await openAs(browser, 'GATE')
  await gate.page.goto('/cho-duyet')
  await expect(heading(gate.page)).toBeFocused()
  await tabOutOfPage(gate.page)
  await gate.page.keyboard.press('Tab')
  await expect(gate.page.getByRole('link', { name: common.skipToContent })).toBeFocused()
  // Các mục trên header (theo làn, story 5.8 phần B) rồi nút "Cài đặt".
  const fieldNav = gate.page.getByRole('banner').getByRole('navigation', { name: common.shell.fieldMenu.nav })
  const fieldLinks = fieldNav.getByRole('link')
  for (let index = 0; index < (await fieldLinks.count()); index += 1) {
    await gate.page.keyboard.press('Tab')
    await expect(fieldLinks.nth(index)).toBeFocused()
  }
  await gate.page.keyboard.press('Tab')
  await expect(gate.page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })).toBeFocused()
  await gate.context.close()
})

test('không cuộn ngang ở 320, 390, 1024, 1280, 1440 px (màn đầu, X1, menu mở)', async ({ browser }) => {
  // 5 vai trò × 5 độ rộng, mỗi lượt hai lần tải trang đầy đủ (màn đầu, X1): khoảng 50 lần tải
  // trang Vite dev (~0,7 giây mỗi lần) vượt mức 30 giây mặc định của một test.
  test.setTimeout(120_000)
  for (const role of ROLE_KEYS) {
    const { context, page } = await openAs(browser, role)
    for (const width of [320, 390, 1024, 1280, 1440]) {
      await page.setViewportSize({ width, height: 800 })
      await page.goto(homePath(role, width))
      await expect(heading(page)).toHaveText(common.shell.screens[homeScreen(role, width)])
      expect(await horizontalOverflow(page), `cuộn ngang ở ${role}, ${width}px`).toBe(0)

      if (frameAt(role, width) === 'top-bar') {
        await page.getByRole('banner').getByRole('button', { name: new RegExp(ROLES[role].username) }).click()
        await expect(page.getByRole('menu')).toBeVisible()
        expect(await horizontalOverflow(page), `cuộn ngang khi mở menu tài khoản, ${role}, ${width}px`).toBe(0)
        await page.keyboard.press('Escape')
      } else {
        await page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true }).click()
        await expect(page.getByRole('dialog')).toBeVisible()
        expect(await horizontalOverflow(page), `cuộn ngang khi mở menu, ${role}, ${width}px`).toBe(0)
        await page.keyboard.press('Escape')
      }

      await page.goto('/khong-co')
      await expect(heading(page)).toHaveText(common.x1.notFound.heading)
      expect(await horizontalOverflow(page), `cuộn ngang ở X1, ${role}, ${width}px`).toBe(0)
    }
    await context.close()
  }
})

// ---------------------------------------------------------------------------------------
// Story 1.5: hết phiên, báo trước, gia hạn, quay lại đúng chỗ (các dòng frontend của I/O
// Matrix; phần đo thời gian thật kiểm bằng pytest, mis/common/tests/test_session.py). Không
// chờ 30 phút thật: GET /api/session được giả bằng page.route (hạn gần, hoặc 401
// SESSION_EXPIRED), giờ trình duyệt được tua bằng page.clock. Gia hạn đi tới máy chủ thật.
// ---------------------------------------------------------------------------------------

const SESSION_API = '**/api/session'
const EXTEND_API = '**/api/session/extend'
/** Hạn giả: còn 60 giây, dưới ngưỡng báo trước (120 giây). */
const NEAR_EXPIRY_SECONDS = 60
const SESSION_EXPIRED_BODY = {
  code: 'SESSION_EXPIRED',
  message: 'Phiên làm việc đã hết hạn. Đăng nhập lại để tiếp tục.',
  fields: {},
}

interface Meta {
  session_idle_timeout_seconds: number
  session_expiry_warning_seconds: number
  session_heartbeat_interval_seconds: number
}

async function readMeta(page: Page): Promise<Meta> {
  return (await (await page.request.get('/api/meta')).json()) as Meta
}

/** Câu cảnh báo theo ngưỡng của máy chủ (GET /api/meta). */
async function warningMessage(page: Page): Promise<string> {
  const minutes = Math.round((await readMeta(page)).session_expiry_warning_seconds / 60)
  return fill(common.shell.sessionWarning.message, { minutes: String(minutes) })
}

/** Hạn phiên giả còn `seconds` giây (cùng dạng GET /api/session). */
function sessionBody(seconds: number) {
  const now = Date.now()
  return { expires_at: new Date(now + seconds * 1000).toISOString(), server_now: new Date(now).toISOString() }
}

/** GET /api/session trả hạn gần cho tới khi `state.extended`, sau đó đi tới máy chủ thật. */
async function mockNearExpiry(target: Page | BrowserContext, state: { extended: boolean }) {
  await target.route(SESSION_API, (route) =>
    state.extended ? route.continue() : route.fulfill({ json: sessionBody(NEAR_EXPIRY_SECONDS) }),
  )
}

/** Mở màn và chờ bộ theo dõi phiên bật (lần hỏi GET /api/session đầu tiên), rồi dừng đồng hồ
 *  của trang (đã `page.clock.install()`): từ đó chỉ `runFor`/`fastForward` làm giờ trôi. */
async function openTracked(page: Page, path: string) {
  const tracked = page.waitForRequest((request) => request.url().endsWith('/api/session'))
  await page.goto(path)
  await tracked
  const now = await page.evaluate<number>('Date.now()')
  await page.clock.pauseAt(new Date(now + 1000))
}

function warningDialog(page: Page) {
  return page.getByRole('dialog', { name: common.shell.sessionWarning.title })
}

function extendButton(scope: Page | Locator) {
  return scope.getByRole('button', { name: common.shell.sessionWarning.extend, exact: true })
}

test('sắp hết phiên trên máy tính: dialog, thông điệp role="alert", "Gia hạn" gửi extend rồi đóng; lỗi mạng hiện trong dialog', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const message = await warningMessage(page)
  const state = { extended: false }
  await mockNearExpiry(page, state)
  const sessionRequest = page.waitForRequest((request) => request.url().endsWith('/api/session'))
  await page.goto('/bai')
  // Bộ theo dõi hỏi hạn phiên bằng request poll (không gia hạn phiên).
  expect((await sessionRequest).headers()['x-mis-poll']).toBe('1')

  const dialog = warningDialog(page)
  await expect(dialog).toBeVisible()
  await expect(dialog).toHaveAttribute('aria-modal', 'true')
  await expect(dialog.getByRole('alert')).toHaveText(message)
  await expect(extendButton(dialog)).toBeFocused()
  await expect(dialog.getByRole('button', { name: common.shell.account.logout, exact: true })).toBeVisible()
  // Bấm ra ngoài không đóng dialog.
  await page.mouse.click(5, 5)
  await expect(dialog).toBeVisible()

  // Gia hạn lỗi mạng: dialog vẫn mở, lỗi hiện trong dialog.
  await page.route(EXTEND_API, (route) => route.abort())
  await extendButton(dialog).click()
  await expect(dialog.getByRole('alert').filter({ hasText: common.errors.network })).toBeVisible()
  await expect(dialog).toBeVisible()

  // Gia hạn được: request extend tới máy chủ, dialog đóng, focus về chỗ cũ (h1 có focus từ
  // lúc mở màn, trước khi dialog hiện).
  await page.unroute(EXTEND_API)
  state.extended = true
  const extend = page.waitForResponse((response) => response.url().endsWith('/api/session/extend'))
  await extendButton(dialog).click()
  expect((await extend).status()).toBe(200)
  await expect(dialog).toHaveCount(0)
  await expect(heading(page)).toHaveText(common.shell.screens.bai)
  await expect(heading(page)).toBeFocused()

  // Esc cũng là gia hạn: gửi extend (200) rồi đóng.
  state.extended = false
  await page.reload()
  await expect(dialog).toBeVisible()
  state.extended = true
  const escExtend = page.waitForResponse((response) => response.url().endsWith('/api/session/extend'))
  await page.keyboard.press('Escape')
  expect((await escExtend).status()).toBe(200)
  await expect(dialog).toHaveCount(0)
  await context.close()
})

test('sắp hết phiên ở hiện trường: banner-warning role="alert" trong header, không dialog; "Gia hạn" đóng banner; lỗi mạng hiện dưới banner', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  const message = await warningMessage(page)
  const state = { extended: false }
  await mockNearExpiry(page, state)
  await page.goto('/cho-duyet')

  // Không tương tác: banner vẫn hiện.
  const header = page.getByRole('banner')
  const banner = header.getByRole('alert')
  await expect(banner).toContainText(common.shell.sessionWarning.title)
  await expect(banner).toContainText(message)
  await expect(banner).toHaveCSS('background-color', 'rgb(122, 73, 6)')
  await expect(banner).toHaveCSS('color', 'rgb(255, 255, 255)')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(await horizontalOverflow(page)).toBe(0)

  await page.route(EXTEND_API, (route) => route.abort())
  await extendButton(header).click()
  await expect(header.getByRole('alert').filter({ hasText: common.errors.network })).toBeVisible()

  await page.unroute(EXTEND_API)
  state.extended = true
  await extendButton(header).click()
  await expect(header.getByRole('alert')).toHaveCount(0)
  await expect(extendButton(header)).toHaveCount(0)
  await context.close()
})

test('menu toàn màn hiện trường đang mở thì tự đóng khi cảnh báo bật, banner hiện, focus về nút "Menu"', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  const phase = { near: false }
  const body = () => sessionBody(phase.near ? NEAR_EXPIRY_SECONDS : 600)
  await page.route(SESSION_API, (route) => route.fulfill({ json: body() }))
  // Bấm "Menu" là một tương tác (heartbeat): gia hạn giả trả cùng hạn với GET /api/session.
  await page.route(EXTEND_API, (route) => route.fulfill({ json: body() }))
  await page.goto('/cho-duyet')
  await expect(heading(page)).toHaveText(common.shell.screens['cho-duyet'])

  const header = page.getByRole('banner')
  const menuButton = header.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })
  await menuButton.click()
  const menu = page.getByRole('dialog', { name: common.shell.fieldMenu.title })
  await expect(menu).toBeVisible()

  // Tab hiện lại thì bộ theo dõi hỏi lại hạn phiên ngay; lần này còn dưới ngưỡng báo trước.
  phase.near = true
  await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")

  await expect(menu).toHaveCount(0)
  await expect(header.getByRole('alert')).toContainText(common.shell.sessionWarning.title)
  await expect(menuButton).toBeFocused()
  await context.close()
})

test('gia hạn ở một tab thì cảnh báo ở tab kia cùng đóng', async ({ browser }) => {
  const { context, page: first } = await openAs(browser, 'DISPATCHER_ADMIN')
  const state = { extended: false }
  await mockNearExpiry(context, state)
  await context.route(EXTEND_API, (route) => {
    state.extended = true
    return route.continue()
  })
  const second = await context.newPage()
  await first.goto('/bai')
  await second.goto('/bai')
  await expect(warningDialog(first)).toBeVisible()
  await expect(warningDialog(second)).toBeVisible()

  await extendButton(warningDialog(first)).click()

  await expect(warningDialog(first)).toHaveCount(0)
  await expect(warningDialog(second)).toHaveCount(0)
  await context.close()
})

test('heartbeat ở hiện trường: tương tác gửi extend tối đa 1 lần mỗi khoảng heartbeat, không cảnh báo; máy tính không gửi, trừ Lái RTG', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'GATE')
  const interval = (await readMeta(page)).session_heartbeat_interval_seconds * 1000
  await page.clock.install()
  let heartbeats = 0
  await page.route(EXTEND_API, (route) => {
    heartbeats += 1
    return route.continue()
  })
  await openTracked(page, '/cho-duyet')
  await expect(heading(page)).toHaveText(common.shell.screens['cho-duyet'])
  expect(heartbeats).toBe(0)

  // Một loạt chạm và phím: một heartbeat.
  const firstExtend = page.waitForResponse((response) => response.url().endsWith('/api/session/extend'))
  // Chạm vào lề của <main> (góc trên trái), không trúng thẻ G1 nào (thẻ là link mở hồ sơ).
  const main = page.getByRole('main')
  const corner = { position: { x: 4, y: 4 } }
  await main.click(corner)
  await main.click(corner)
  await page.keyboard.press('Shift')
  await expect.poll(() => heartbeats).toBe(1)
  // Chờ lần gia hạn đầu xong rồi mới tua đồng hồ: heartbeat đến hạn khi lần trước còn đang gửi
  // thì dùng chung request đó (src/lib/session.ts `extend`), máy bận sẽ đếm thiếu một lần.
  await firstExtend
  await main.click(corner)

  // Còn trong khoảng chờ: tương tác tiếp không gửi thêm.
  await page.clock.runFor(interval / 2)
  await main.click(corner)
  await page.keyboard.press('Shift')
  await page.clock.runFor(interval / 2 - 5000)
  expect(heartbeats).toBe(1)

  // Hết khoảng chờ: các tương tác vừa rồi được gửi đúng một lần.
  await page.clock.runFor(10_000)
  await expect.poll(() => heartbeats).toBe(2)

  // Không tương tác nữa thì không gửi; không có cảnh báo.
  await page.clock.runFor(interval * 3)
  expect(heartbeats).toBe(2)
  await expect(page.getByRole('banner').getByRole('alert')).toHaveCount(0)
  await context.close()

  // Máy tính (Điều độ/Quản trị): tương tác không gửi heartbeat.
  const desktop = await openAs(browser, 'DISPATCHER_ADMIN')
  await desktop.page.clock.install()
  let desktopExtends = 0
  await desktop.page.route(EXTEND_API, (route) => {
    desktopExtends += 1
    return route.continue()
  })
  await openTracked(desktop.page, '/bai')
  await expect(heading(desktop.page)).toHaveText(common.shell.screens.bai)
  await desktop.page.getByRole('main').click()
  await desktop.page.keyboard.press('Shift')
  await desktop.page.clock.runFor(interval * 2)
  expect(desktopExtends).toBe(0)
  await desktop.context.close()

  // GATE trên máy tính (≥ 1024px, top bar; story 3.2 phần C): cũng không gửi heartbeat.
  const gateDesktop = await openAs(browser, 'GATE', { width: 1280, height: 800 })
  await gateDesktop.page.clock.install()
  let gateExtends = 0
  await gateDesktop.page.route(EXTEND_API, (route) => {
    gateExtends += 1
    return route.continue()
  })
  await openTracked(gateDesktop.page, homePath('GATE', 1280))
  await expect(heading(gateDesktop.page)).toHaveText(common.shell.screens[homeScreen('GATE', 1280)])
  await expect(gateDesktop.page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })).toHaveCount(0)
  // Chạm vào góc của <main> (G6, màn đầu trên máy tính), không trúng control nào.
  await gateDesktop.page.getByRole('main').click({ position: { x: 4, y: 4 } })
  await gateDesktop.page.keyboard.press('Shift')
  await gateDesktop.page.clock.runFor(interval * 2)
  expect(gateExtends).toBe(0)
  await gateDesktop.context.close()

  // Lái RTG trên máy tính (≥ 1024px, top bar; R1 máy tính): vẫn gửi heartbeat theo tương tác (ca dài).
  const rtgDesktop = await openAs(browser, 'RTG_OPERATOR', DESKTOP)
  await rtgDesktop.page.clock.install()
  let rtgExtends = 0
  await rtgDesktop.page.route(EXTEND_API, (route) => {
    rtgExtends += 1
    return route.continue()
  })
  await openTracked(rtgDesktop.page, '/cabin')
  await expect(heading(rtgDesktop.page)).toHaveText(common.shell.screens.cabin)
  await expect(rtgDesktop.page.getByRole('navigation', { name: common.shell.mainNav })).toBeVisible()
  // Chạm vào góc của <main>, không trúng control nào.
  await rtgDesktop.page.getByRole('main').click({ position: { x: 4, y: 4 } })
  await rtgDesktop.page.keyboard.press('Shift')
  await expect.poll(() => rtgExtends).toBe(1)
  await rtgDesktop.context.close()
})

test('next: ngoài, C2 hoặc màn vai trò không xem được thì bỏ, về màn đầu; next nội bộ hợp lệ thì về đúng màn', async ({
  browser,
}) => {
  // Đã đăng nhập mở C2 thì đi theo cùng luật với lúc vừa đăng nhập xong (pathAfterLogin).
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  for (const next of [
    'https://x.com',
    '//x.com',
    '/\\x.com',
    '/bai//x.com',
    'javascript:alert(1)',
    'bai',
    '/dang-nhap',
    '/cho-duyet',
    '/khong-co',
  ]) {
    await page.goto(`/dang-nhap?next=${encodeURIComponent(next)}`)
    await expect(page, `next=${next}`).toHaveURL(/\/bai$/)
  }
  await page.goto(`/dang-nhap?next=${encodeURIComponent('/bai?lan=3')}`)
  await expect(page).toHaveURL(/\/bai\?lan=3$/)
  await context.close()
})

test('C2 có het-phien=1: thông điệp role="status" theo số phút của máy chủ; đổi lối vào vẫn giữ; không có thì không hiện', async ({
  browser,
}) => {
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  const minutes = Math.round((await readMeta(page)).session_idle_timeout_seconds / 60)
  const expected = fill(common.login.sessionExpired, { minutes: String(minutes) })

  await page.goto(`/dang-nhap?next=${encodeURIComponent('/bai')}&het-phien=1`)
  const status = pageStatus(page)
  await expect(status).toHaveText(expected)
  await expect(status).toHaveCSS('background-color', 'rgb(62, 66, 71)')
  await expect(heading(page)).toBeFocused()

  await page.getByRole('link', { name: common.login.entry['khach-hang'].heading }).click()
  await expect(heading(page)).toHaveText(common.login.entry['khach-hang'].heading)
  await expect(pageStatus(page)).toHaveText(expected)
  expect(new URL(page.url()).searchParams.get('next')).toBe('/bai')

  await page.goto('/dang-nhap')
  await expect(heading(page)).toHaveText(common.login.entry['noi-bo'].heading, { timeout: 15_000 })
  await expect(pageStatus(page)).toHaveCount(0)
  await context.close()
})

/** Câu hết phiên ở C2 theo thời hạn của máy chủ. */
async function expiredMessage(page: Page): Promise<string> {
  const minutes = Math.round((await readMeta(page)).session_idle_timeout_seconds / 60)
  return fill(common.login.sessionExpired, { minutes: String(minutes) })
}

test('route guard: GET /api/me trả 401 SESSION_EXPIRED thì về C2 kèm next (giữ query) và thông điệp', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const message = await expiredMessage(page)
  await page.route('**/api/me', (route) => route.fulfill({ status: 401, json: SESSION_EXPIRED_BODY }))

  await page.goto('/bai?lan=7')

  await expect(page).toHaveURL(/\/dang-nhap\?next=%2Fbai%3Flan%3D7&het-phien=1$/)
  await expect(pageStatus(page)).toHaveText(message)
  await context.close()
})

const NOT_AUTHENTICATED_BODY = {
  code: 'NOT_AUTHENTICATED',
  message: 'Bạn chưa đăng nhập. Đăng nhập để tiếp tục.',
  fields: {},
}

for (const [label, answer] of [
  ['không tới được máy chủ', (route: Route) => route.abort()],
  ['máy chủ báo chưa đăng nhập', (route: Route) => route.fulfill({ status: 401, json: NOT_AUTHENTICATED_BODY })],
] as const) {
  test(`tới hạn mà ${label}: bộ theo dõi tự kết luận hết phiên, về C2 kèm next và thông điệp`, async ({ browser }) => {
    const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
    const message = await expiredMessage(page)
    await page.clock.install()
    const server = { failing: false }
    await page.route(SESSION_API, (route) =>
      server.failing ? answer(route) : route.fulfill({ json: sessionBody(NEAR_EXPIRY_SECONDS) }),
    )
    const sessionWrites = trackSessionWrites(page)
    await page.goto('/bai')
    await expect(warningDialog(page)).toBeVisible()
    await sessionWrites.settled()

    // Phiên ở máy chủ coi như đã hết (mất cookie), lần hỏi sau lúc hết hạn thì lỗi.
    server.failing = true
    await context.clearCookies()
    await page.clock.fastForward((NEAR_EXPIRY_SECONDS + 5) * 1000)

    await expect(page).toHaveURL(/\/dang-nhap\?next=%2Fbai&het-phien=1$/)
    // Chờ C2 hiện: URL đổi trước khi D1 rời màn, mà D1 cũng có vùng role="status".
    // C2 nạp lười (Vite dev): máy bận thì lâu hơn 5 giây.
    await expect(heading(page)).toHaveText(common.login.entry['noi-bo'].heading, { timeout: 15_000 })
    await expect(pageStatus(page)).toHaveText(message)
    await context.close()
  })
}

test('tới hạn mà máy chủ lỗi 5xx: giữ cảnh báo và hỏi lại; máy chủ trả lời lại thì cảnh báo đóng', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const server = { mode: 'near' as 'near' | 'error' | 'real', errors: 0 }
  await page.route(SESSION_API, (route) => {
    if (server.mode === 'real') return route.continue()
    if (server.mode === 'near') return route.fulfill({ json: sessionBody(NEAR_EXPIRY_SECONDS) })
    server.errors += 1
    return route.fulfill({ status: 503, json: { detail: 'Service Unavailable' } })
  })
  await page.goto('/bai')
  const dialog = warningDialog(page)
  await expect(dialog).toBeVisible()

  server.mode = 'error'
  await page.clock.fastForward((NEAR_EXPIRY_SECONDS + 5) * 1000)
  await expect.poll(() => server.errors).toBe(1)
  await expect(page).toHaveURL(/\/bai$/)
  await expect(dialog).toBeVisible()

  // Máy chủ trả lời lại (phiên thật còn 30 phút): lần hỏi lại kế tiếp đóng cảnh báo.
  server.mode = 'real'
  await expect(async () => {
    await page.clock.fastForward(31_000)
    await expect(dialog).toHaveCount(0, { timeout: 1000 })
  }).toPass()
  await expect(page).toHaveURL(/\/bai$/)
  await context.close()
})

test('lệch đồng hồ: server_now lệch giờ trình duyệt 5 giờ, cảnh báo bật đúng lúc expires_at − server_now − ngưỡng', async ({
  browser,
}) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  const warningMs = (await readMeta(page)).session_expiry_warning_seconds * 1000
  await page.clock.install()
  // Máy chủ chậm hơn trình duyệt 5 giờ; phiên còn ngưỡng báo trước + 30 giây.
  const serverStart = Date.now() - 5 * 3_600_000
  const expiresAt = new Date(serverStart + warningMs + 30_000).toISOString()
  const server = { elapsed: 0 }
  await page.route(SESSION_API, (route) =>
    route.fulfill({ json: { expires_at: expiresAt, server_now: new Date(serverStart + server.elapsed).toISOString() } }),
  )
  const tracked = page.waitForRequest((request) => request.url().endsWith('/api/session'))
  await page.goto('/bai')
  await tracked
  await expect(heading(page)).toHaveText(common.shell.screens.bai)

  // So thẳng expires_at với giờ trình duyệt thì phiên đã quá hạn 5 giờ. Đúng ra còn 30 giây
  // mới tới lúc báo trước.
  await page.clock.fastForward(25_000)
  await expect(warningDialog(page)).toHaveCount(0)

  // Đồng hồ máy chủ trôi cùng nhịp: tới lúc báo trước, bộ theo dõi hỏi lại và bật cảnh báo.
  server.elapsed = 35_000
  await page.clock.fastForward(10_000)
  await expect(warningDialog(page)).toBeVisible()
  await context.close()
})

// Lượt đăng nhập thêm duy nhất của story 1.5 (ca "đăng nhập lại về đúng màn").
test('hết phiên ở /bai: về C2 kèm next và thông điệp, đăng nhập lại thì về /bai', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.clock.install()
  const server = { ended: false }
  await page.route(SESSION_API, (route) =>
    server.ended
      ? route.fulfill({ status: 401, json: SESSION_EXPIRED_BODY })
      : route.fulfill({ json: sessionBody(NEAR_EXPIRY_SECONDS) }),
  )
  const sessionWrites = trackSessionWrites(page)
  await page.goto('/bai')
  await expect(warningDialog(page)).toBeVisible()
  await sessionWrites.settled()

  // Không gia hạn; máy chủ kết thúc phiên lúc hết hạn (giả: mất cookie phiên, GET /api/session
  // trả 401 SESSION_EXPIRED). Tua qua lúc hết hạn: bộ theo dõi hỏi máy chủ lần cuối.
  server.ended = true
  await context.clearCookies()
  await page.clock.fastForward((NEAR_EXPIRY_SECONDS + 5) * 1000)

  await expect(page).toHaveURL(/\/dang-nhap\?next=%2Fbai&het-phien=1$/)
  // Chờ C2 hiện: URL đổi trước khi D1 rời màn, mà D1 cũng có vùng role="status".
  // C2 nạp lười (Vite dev): máy bận thì lâu hơn 5 giây.
  await expect(heading(page)).toHaveText(common.login.entry['noi-bo'].heading, { timeout: 15_000 })
  const minutes = Math.round((await readMeta(page)).session_idle_timeout_seconds / 60)
  await expect(pageStatus(page)).toHaveText(fill(common.login.sessionExpired, { minutes: String(minutes) }))
  await expect(warningDialog(page)).toHaveCount(0)

  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(ROLES.DISPATCHER_ADMIN.username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()

  await expect(page).toHaveURL(/\/bai$/)
  await expect(heading(page)).toHaveText(common.shell.screens.bai)
  await context.close()
})

// Phải đứng cuối: hủy phiên của Điều độ/Quản trị mà các test trên dùng lại.
test('đăng xuất từ menu tài khoản: về C2 (sáng), Back không hiện màn cũ', async ({ browser }) => {
  const { context, page } = await openAs(browser, 'DISPATCHER_ADMIN')
  await page.goto('/bai')
  await expect(heading(page)).toHaveText(common.shell.screens.bai)
  await page.getByRole('button', { name: common.shell.theme.dark }).click()
  await expect(page.locator('html')).toHaveClass(DARK_CLASS)
  // Thêm một mục lịch sử để Back quay về đúng một trang đã đăng nhập.
  await page.goto('/bai?lan=2')
  await expect(heading(page)).toHaveText(common.shell.screens.bai)

  await page.getByRole('banner').getByRole('button', { name: new RegExp(ROLES.DISPATCHER_ADMIN.username) }).click()
  await page.getByRole('menuitem', { name: common.shell.account.logout }).click()
  await expect(page).toHaveURL(/\/dang-nhap$/)
  await expect(heading(page)).toHaveText(common.login.entry['noi-bo'].heading, { timeout: 15_000 })
  // Đã chọn tối nhưng C2 luôn sáng.
  await expect(page.locator('html')).not.toHaveClass(DARK_CLASS)
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute('content', THEME_COLOR.light)

  await page.goBack()
  await expect(page).toHaveURL(/\/dang-nhap$/)
  await expect(page.getByRole('navigation', { name: common.shell.mainNav })).toHaveCount(0)
  await expect(page.getByText(ROLES.DISPATCHER_ADMIN.username)).toHaveCount(0)
  await page.goto('/bai')
  await expect(page).toHaveURL(/\/dang-nhap$/)
  await context.close()
})
