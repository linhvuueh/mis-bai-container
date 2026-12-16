import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page, type Route } from '@playwright/test'

import type { LaneOut } from '../src/client/types.gen.ts'

// I/O Matrix story 5.1 phần B: trang chọn làn (/chon-lan) của GATE trên điện thoại, chuyển hướng khi chưa
// có làn, top bar ghi tên làn, "Làn cổng" và "Đổi làn" trong menu toàn màn.
//
// - Mọi test dùng API giả (page.route, theo mẫu `mockCabin` của e2e/cabin.spec.ts): GET /api/me thật nhưng
//   thay `lane` bằng làn giả, GET /api/gate/lanes và POST /api/gate/lane giả. POST thật không bao giờ tới
//   máy chủ, nên phiên thật không có làn và không ghi gì (chọn làn cũng chỉ ghi session).
// - GATE đăng nhập thật một lần ở cỡ máy tính (vào G6, không đòi làn); các màn khác (G1, G5) đọc API thật.
//   Thêm một lần đăng nhập GATE qua form ở điện thoại (`pathAfterLogin` đưa về trang chọn làn, giữ `next`)
//   và một lần của Điều độ/Quản trị (X1 ở /chon-lan; S3 với nhật ký làn giả qua page.route).
// - Kích thước: 320, 360×800, 390×844 và xoay ngang 844×390: không cuộn ngang, ô làn cao ≥ 48px.
//
// Các test chạy nối tiếp. Chữ giao diện đọc từ file dịch; tên làn ("Làn IN 3") do máy chủ soạn nên ghi
// thẳng ở đây.
test.describe.configure({ mode: 'serial' })

const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  form: { required: string }
  login: { username: string; password: string; submit: string }
  shell: { mainNav: string; screens: Record<string, string>; fieldMenu: { open: string; title: string } }
  x1: { forbidden: { heading: string } }
  loadError: { retry: string }
  audit: {
    tableLabel: string
    actions: Record<string, string>
    objectTypes: Record<string, string>
    fields: Record<string, string>
    laneFields: Record<string, string>
  }
  gateLane: {
    groups: Record<'IN' | 'OUT', string>
    directions: Record<'IN' | 'OUT', string>
    submit: string
    submitting: string
    pickFirst: string
    empty: string
    loadError: string
    saveError: string
    retry: string
    menuTitle: string
    menuNone: string
    change: string
  }
}
const gl = common.gateLane
const screens = common.shell.screens

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1280, height: 800 }
const PHONE = { width: 390, height: 844 }
const FIELD_SIZES = [{ width: 320, height: 640 }, { width: 360, height: 800 }, PHONE, { width: 844, height: 390 }]
/** Nhãn vai trò của máy chủ (mis/common/roles.py). */
const ROLE_LABEL = 'Cổng'

const GATE_USER = 'e2e-vao-thang'
const DISPATCHER_USER = 'e2e-dieu-do'

type Cookies = Awaited<ReturnType<BrowserContext['storageState']>>['cookies']
let saved: Cookies | null = null
let dispatcherSaved: Cookies | null = null

function laneOf(code: string): LaneOut {
  const [direction, number] = code.split('-') as ['IN' | 'OUT', string]
  return { code, direction, label: `Làn ${direction} ${number}` }
}

const LANES = ['IN-1', 'IN-2', 'IN-3', 'IN-4', 'OUT-1', 'OUT-2', 'OUT-3', 'OUT-4'].map(laneOf)

interface LaneMock {
  /** Làn của GET /api/me (giả). POST thành công đổi giá trị này. */
  lane: LaneOut | null
  items: LaneOut[]
  /** Số lần GET /api/gate/lanes sắp tới trả 500. */
  failReads: number
  /** Thân các POST /api/gate/lane đã nhận. */
  posts: { lane_code: string }[]
  /** Trả lời POST thay cho mặc định (200 với làn đã chọn). */
  onSelect?: (route: Route, code: string) => Promise<void>
}

async function mockLanes(page: Page, init: Partial<LaneMock> = {}): Promise<LaneMock> {
  const mock: LaneMock = { lane: null, items: LANES, failReads: 0, posts: [], ...init }
  await page.route(
    (url) => url.pathname === '/api/me',
    async (route) => {
      // Trang hủy yêu cầu giữa chừng (đổi trang, đóng context) thì bỏ qua lỗi trả lời.
      try {
        const response = await route.fetch()
        const json = (await response.json()) as Record<string, unknown>
        await route.fulfill({ response, json: { ...json, lane: mock.lane } })
      } catch {
        // Yêu cầu đã bị hủy.
      }
    },
  )
  await page.route(
    (url) => url.pathname === '/api/gate/lanes',
    async (route) => {
      if (mock.failReads > 0) {
        mock.failReads -= 1
        return route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
      }
      return route.fulfill({ json: { items: mock.items } })
    },
  )
  await page.route(
    (url) => url.pathname === '/api/gate/lane',
    async (route) => {
      const body = route.request().postDataJSON() as { lane_code: string }
      mock.posts.push(body)
      if (mock.onSelect) return mock.onSelect(route, body.lane_code)
      const lane = mock.items.find((item) => item.code === body.lane_code) ?? null
      mock.lane = lane
      return route.fulfill({ json: lane })
    },
  )
  return mock
}

/** Điền form C2 (trang đang mở ở C2) và bấm "Đăng nhập". */
async function submitLogin(page: Page, username: string) {
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
}

async function sessionOf(browser: Browser) {
  if (saved) return saved
  const context = await browser.newContext({ viewport: DESKTOP })
  const page = await context.newPage()
  await page.goto('/dang-nhap')
  await submitLogin(page, GATE_USER)
  // Máy tính: vào G6, không đòi làn.
  await expect(page).toHaveURL(/\/import-co-hai-quan$/)
  saved = (await context.storageState()).cookies
  await context.close()
  return saved
}

/** Trang mới của Điều độ/Quản trị ở cỡ máy tính (đăng nhập thật một lần). */
async function openDispatcher(browser: Browser) {
  if (!dispatcherSaved) {
    const login = await browser.newContext({ viewport: DESKTOP })
    const loginPage = await login.newPage()
    await loginPage.goto('/dang-nhap')
    await submitLogin(loginPage, DISPATCHER_USER)
    await expect(loginPage).toHaveURL(/\/bai$/)
    dispatcherSaved = (await login.storageState()).cookies
    await login.close()
  }
  const context = await browser.newContext({ viewport: DESKTOP, storageState: { cookies: dispatcherSaved, origins: [] } })
  return { context, page: await context.newPage() }
}

async function openGate(browser: Browser, viewport = PHONE, init: Partial<LaneMock> = {}) {
  const cookies = await sessionOf(browser)
  const context = await browser.newContext({ viewport, storageState: { cookies, origins: [] } })
  const page = await context.newPage()
  const mock = await mockLanes(page, init)
  return { context, page, mock }
}

const heading = (page: Page) => page.getByRole('heading', { level: 1 })
const headerTitle = (page: Page) => page.getByRole('banner').locator('[data-slot=field-header-title]')
const group = (page: Page, direction: 'IN' | 'OUT') => page.getByRole('group', { name: gl.groups[direction] })
const radio = (page: Page, label: string) => page.getByRole('radio', { name: label, exact: true })
const submit = (page: Page) => page.getByRole('button', { name: gl.submit, exact: true })

async function horizontalOverflow(page: Page): Promise<number> {
  // Biểu thức dạng chuỗi: tsconfig.node của e2e không có kiểu DOM.
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

test('lần đầu ở 390×844: vào /chon-lan, hai nhóm 4 làn; chọn "Làn OUT 2" gửi {lane_code: "OUT-2"}, "Đang lưu…", vào /ra-cong (G4), top bar "Làn OUT 2"', async ({
  browser,
}) => {
  const { context, page, mock } = await openGate(browser)
  let release = () => {}
  const held = new Promise<void>((resolve) => {
    release = resolve
  })
  mock.onSelect = async (route, code) => {
    await held
    mock.lane = laneOf(code)
    await route.fulfill({ json: mock.lane })
  }

  await page.goto('/')
  await expect(page).toHaveURL(/\/chon-lan$/)
  await expect(heading(page)).toHaveText(screens['chon-lan'])
  await expect(headerTitle(page)).toHaveText(ROLE_LABEL)
  await expect(group(page, 'IN').getByRole('radio')).toHaveCount(4)
  await expect(group(page, 'OUT').getByRole('radio')).toHaveCount(4)
  await expect(group(page, 'IN').locator('label')).toHaveText(['Làn IN 1', 'Làn IN 2', 'Làn IN 3', 'Làn IN 4'])
  await expect(group(page, 'OUT').locator('label')).toHaveText(['Làn OUT 1', 'Làn OUT 2', 'Làn OUT 3', 'Làn OUT 4'])
  for (const box of await page.locator('fieldset label').all()) {
    expect((await box.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(48)
  }
  await expect(page.getByRole('radio', { checked: true })).toHaveCount(0)

  await radio(page, 'Làn OUT 2').check()
  await expect(radio(page, 'Làn OUT 2')).toBeChecked()
  await radio(page, 'Làn IN 1').check()
  await radio(page, 'Làn OUT 2').check()
  // Một lựa chọn chung cho cả hai nhóm.
  await expect(page.getByRole('radio', { checked: true })).toHaveCount(1)

  const before = await submit(page).boundingBox()
  await submit(page).click()
  const pending = page.getByRole('button', { name: gl.submitting, exact: true })
  await expect(pending).toHaveAttribute('aria-busy', 'true')
  const during = await pending.boundingBox()
  expect(during?.height).toBe(before?.height)
  expect(during?.width).toBe(before?.width)
  release()

  // Làn OUT mở G4 · Ra cổng (story 5.8 phần B).
  await expect(page).toHaveURL(/\/ra-cong$/)
  await expect(heading(page)).toHaveText(screens['ra-cong'])
  expect(mock.posts).toEqual([{ lane_code: 'OUT-2' }])
  await expect(headerTitle(page)).toHaveText('Làn OUT 2')
  await context.close()
})

test('chưa chọn làn: "Bắt đầu trực" aria-disabled kèm "Chọn một làn trước.", bấm không gửi', async ({ browser }) => {
  const { context, page, mock } = await openGate(browser)
  await page.goto('/chon-lan')
  await expect(heading(page)).toHaveText(screens['chon-lan'])
  await expect(submit(page)).toHaveAttribute('aria-disabled', 'true')
  await expect(submit(page)).toHaveAccessibleDescription(gl.pickFirst)
  await expect(page.getByText(gl.pickFirst, { exact: true })).toBeVisible()
  // aria-disabled: Playwright coi là chưa bật, phải force mới bấm được (như cabin.spec).
  await submit(page).click({ force: true })
  await expect(page).toHaveURL(/\/chon-lan$/)
  expect(mock.posts).toEqual([])

  // Chọn rồi thì nút mở, dòng lý do biến mất.
  await radio(page, 'Làn IN 2').check()
  await expect(submit(page)).not.toHaveAttribute('aria-disabled', 'true')
  await expect(page.getByText(gl.pickFirst, { exact: true })).toHaveCount(0)
  await context.close()
})

test('link sâu khi chưa có làn: /tra-cuu-container → /chon-lan?next=/tra-cuu-container; chọn xong vào /tra-cuu-container', async ({
  browser,
}) => {
  const { context, page, mock } = await openGate(browser)
  await page.goto('/tra-cuu-container')
  await expect(page).toHaveURL(/\/chon-lan\?/)
  expect(new URL(page.url()).searchParams.get('next')).toBe('/tra-cuu-container')
  await radio(page, 'Làn IN 3').check()
  await submit(page).click()
  await expect(page).toHaveURL(/\/tra-cuu-container$/)
  await expect(heading(page)).toHaveText(screens['tra-cuu-container'])
  expect(mock.posts).toEqual([{ lane_code: 'IN-3' }])

  // Màn đầu của một chiều làn (/vao-cong của làn IN, story 5.4 phần B; /ra-cong của làn OUT, story 5.8
  // phần B) cũng giữ next: hai chiều có màn đầu khác nhau. Link sâu tới G1 rồi chọn làn IN thì vẫn về G1
  // (không bị đưa sang /vao-cong); next đúng là màn đầu của chiều vừa chọn thì như không có next.
  mock.lane = null
  await page.goto('/cho-duyet')
  await expect(page).toHaveURL(/\/chon-lan\?/)
  expect(new URL(page.url()).searchParams.get('next')).toBe('/cho-duyet')
  await radio(page, 'Làn IN 2').check()
  await submit(page).click()
  await expect(page).toHaveURL(/\/cho-duyet$/)
  await expect(heading(page)).toHaveText(screens['cho-duyet'])

  mock.lane = null
  await page.goto('/vao-cong')
  await expect(page).toHaveURL(/\/chon-lan\?/)
  expect(new URL(page.url()).searchParams.get('next')).toBe('/vao-cong')
  await radio(page, 'Làn IN 2').check()
  await submit(page).click()
  await expect(page).toHaveURL(/\/vao-cong$/)
  await expect(heading(page)).toHaveText(screens['vao-cong'])
  expect(mock.posts).toEqual([{ lane_code: 'IN-3' }, { lane_code: 'IN-2' }, { lane_code: 'IN-2' }])
  await context.close()
})

test('đăng nhập qua form ở 390×844 từ /dang-nhap?next=/tra-cuu-container: vào /chon-lan giữ next; chọn làn xong vào /tra-cuu-container', async ({
  browser,
}) => {
  // Phiên mới (không dùng phiên đã lưu): đi qua `pathAfterLogin`, không qua route guard của màn.
  const context = await browser.newContext({ viewport: PHONE })
  const page = await context.newPage()
  const mock = await mockLanes(page)
  await page.goto(`/dang-nhap?next=${encodeURIComponent('/tra-cuu-container')}`)
  await submitLogin(page, GATE_USER)

  await expect(page).toHaveURL(/\/chon-lan\?/)
  expect(new URL(page.url()).searchParams.get('next')).toBe('/tra-cuu-container')
  await expect(heading(page)).toHaveText(screens['chon-lan'])
  await radio(page, 'Làn OUT 3').check()
  await submit(page).click()
  await expect(page).toHaveURL(/\/tra-cuu-container$/)
  await expect(heading(page)).toHaveText(screens['tra-cuu-container'])
  expect(mock.posts).toEqual([{ lane_code: 'OUT-3' }])
  await context.close()
})

test('vai trò khác: Điều độ/Quản trị mở /chon-lan thấy X1 "không có quyền", không gọi GET /api/gate/lanes', async ({
  browser,
}) => {
  const { context, page } = await openDispatcher(browser)
  const seen: string[] = []
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === '/api/gate/lanes') seen.push(request.url())
  })
  await page.goto('/chon-lan')
  await expect(heading(page)).toHaveText(common.x1.forbidden.heading)
  await expect(page).toHaveURL(/\/chon-lan$/)
  expect(seen).toEqual([])
  await context.close()
})

test('S3 (nhật ký giả): "Tạo làn cổng · Làn cổng IN-3", dòng "Chiều: — → Làn vào"', async ({ browser }) => {
  const { context, page } = await openDispatcher(browser)
  const created = {
    id: 9101,
    occurred_at: '2026-12-04T01:00:00Z',
    actor_kind: 'SYSTEM',
    actor_id: null,
    actor_label: 'Hệ thống',
    on_behalf_of: null,
    action: 'LANE_CREATE',
    object_type: 'Lane',
    object_id: 3,
    object_code: 'IN-3',
    before: null,
    after: { code: 'IN-3', direction: 'IN' },
    reason: '',
    correlation_id: '6a2e1c4b-5d7f-4a80-9b12-c3d4e5f60718',
  }
  await page.route('**/api/audit-entries*', (route) => route.fulfill({ json: { items: [created], next_cursor: null } }))
  await page.goto('/nhat-ky')

  const cells = page.getByRole('region', { name: common.audit.tableLabel }).locator('tbody tr').first().locator('td')
  await expect(cells.nth(2)).toHaveText(common.audit.actions.LANE_CREATE)
  await expect(cells.nth(3)).toContainText(`${common.audit.objectTypes.Lane} IN-3`)
  await expect(cells.nth(4).getByRole('listitem')).toHaveText([
    `${common.audit.fields.code}: — → IN-3`,
    `${common.audit.laneFields.direction}: — → ${gl.directions.IN}`,
  ])
  await context.close()
})

test('"Đổi làn" từ menu toàn màn: dòng "Làn cổng · Làn IN 3", mở /chon-lan với Làn IN 3 chọn sẵn', async ({ browser }) => {
  const { context, page } = await openGate(browser, PHONE, { lane: laneOf('IN-3') })
  await page.goto('/cho-duyet')
  await expect(heading(page)).toHaveText(screens['cho-duyet'])
  await expect(headerTitle(page)).toHaveText('Làn IN 3')

  await page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true }).click()
  const dialog = page.getByRole('dialog', { name: common.shell.fieldMenu.title })
  await expect(dialog.getByText(`${gl.menuTitle} · Làn IN 3`, { exact: true })).toBeVisible()
  const change = dialog.getByRole('button', { name: gl.change, exact: true })
  expect((await change.boundingBox())?.height ?? 0).toBeGreaterThanOrEqual(48)
  await change.click()

  await expect(dialog).toHaveCount(0)
  await expect(page).toHaveURL(/\/chon-lan$/)
  await expect(radio(page, 'Làn IN 3')).toBeChecked()
  await expect(submit(page)).not.toHaveAttribute('aria-disabled', 'true')
  await context.close()
})

test('lỗi 422 ở lane_code: câu của máy chủ dưới nhóm, nối aria-describedby, ở lại trang', async ({ browser }) => {
  const message = 'Chọn một làn trong danh sách.'
  const { context, page, mock } = await openGate(browser, PHONE, {
    onSelect: (route) =>
      route.fulfill({
        status: 422,
        json: { code: 'VALIDATION_ERROR', message: 'Dữ liệu không hợp lệ.', fields: { lane_code: [message] } },
      }),
  })
  await page.goto('/chon-lan')
  await radio(page, 'Làn IN 2').check()
  await submit(page).click()

  await expect(group(page, 'IN').getByText(message, { exact: true })).toBeVisible()
  await expect(radio(page, 'Làn IN 2')).toHaveAttribute('aria-invalid', 'true')
  await expect(radio(page, 'Làn IN 2')).toHaveAccessibleDescription(message)
  await expect(page).toHaveURL(/\/chon-lan$/)
  expect(mock.posts).toHaveLength(1)
  await context.close()
})

test('lỗi mạng khi gửi: alert kèm "Thử lại"; thử lại thành công thì làn IN vào /vao-cong', async ({ browser }) => {
  const { context, page, mock } = await openGate(browser)
  let failures = 1
  mock.onSelect = async (route, code) => {
    if (failures > 0) {
      failures -= 1
      return route.abort('internetdisconnected')
    }
    mock.lane = laneOf(code)
    return route.fulfill({ json: mock.lane })
  }
  await page.goto('/chon-lan')
  await radio(page, 'Làn IN 1').check()
  await submit(page).click()

  const alert = page.locator('[data-slot=lane-error]')
  await expect(alert).toHaveAttribute('role', 'alert')
  await expect(alert).toContainText(gl.saveError)
  await alert.getByRole('button', { name: gl.retry, exact: true }).click()

  await expect(page).toHaveURL(/\/vao-cong$/)
  expect(mock.posts).toEqual([{ lane_code: 'IN-1' }, { lane_code: 'IN-1' }])
  await expect(heading(page)).toHaveText(screens['vao-cong'])
  await expect(headerTitle(page)).toHaveText('Làn IN 1')
  await context.close()
})

test('danh sách rỗng: "Chưa có làn nào. Liên hệ Quản trị để tạo làn.", không có nút; lỗi tải có "Thử lại"', async ({
  browser,
}) => {
  const { context, page, mock } = await openGate(browser, PHONE, { items: [] })
  await page.goto('/chon-lan')
  await expect(page.getByText(gl.empty, { exact: true })).toBeVisible()
  await expect(submit(page)).toHaveCount(0)

  mock.items = LANES
  mock.failReads = 1
  await page.reload()
  const alert = page.getByRole('alert').filter({ hasText: gl.loadError })
  await expect(alert).toBeVisible()
  await alert.getByRole('button', { name: common.loadError.retry, exact: true }).click()
  await expect(group(page, 'IN').getByRole('radio')).toHaveCount(4)
  await context.close()
})

test('GATE ở 1280×800 chưa có làn: vào G6, mở G1 không bị đòi làn', async ({ browser }) => {
  const { context, page, mock } = await openGate(browser, DESKTOP)
  await page.goto('/')
  await expect(page).toHaveURL(/\/import-co-hai-quan$/)
  await page.goto('/cho-duyet')
  await expect(page).toHaveURL(/\/cho-duyet$/)
  await expect(heading(page)).toHaveText(screens['cho-duyet'])
  // Top bar máy tính: không có dòng đầu của header hiện trường.
  await expect(headerTitle(page)).toHaveCount(0)
  expect(mock.posts).toEqual([])
  await context.close()
})

test('GATE ở 1280×800: "Chọn làn trực" ở top bar, chọn làn OUT → Ra cổng; menu có "Ra cổng", nút làn ghi "Làn OUT 2 · Đổi làn"; đổi sang làn IN → Vào cổng; chưa có làn mở /vao-cong thì thấy dải chọn làn', async ({
  browser,
}) => {
  const { context, page } = await openGate(browser, DESKTOP)
  // Làn chỉ là giả ở trình duyệt, máy chủ thật trả 409 cho danh sách xe đang chờ.
  await page.route('**/api/gate/lane-attempts/waiting', (route) => route.fulfill({ json: { items: [] } }))
  const laneLink = page.locator('[data-slot=top-bar-lane]')
  const nav = page.getByRole('navigation', { name: common.shell.mainNav })
  await page.goto('/vao-cong')
  await expect(page.locator('[data-slot=wrong-lane]')).toBeVisible()
  await expect(nav.getByRole('link', { name: screens['vao-cong'], exact: true })).toHaveCount(0)
  await expect(laneLink).toHaveText(screens['chon-lan'])

  await laneLink.click()
  await expect(page).toHaveURL(/\/chon-lan$/)
  await radio(page, 'Làn OUT 2').check()
  await submit(page).click()
  await expect(page).toHaveURL(/\/ra-cong$/)
  await expect(page.locator('[data-slot=step-heading]')).toBeVisible()
  await expect(nav.getByRole('link').first()).toHaveText(screens['ra-cong'])
  await expect(nav.getByRole('link', { name: screens['import-co-hai-quan'], exact: true })).toBeVisible()
  await expect(laneLink).toHaveText(`Làn OUT 2 · ${gl.change}`)

  await laneLink.click()
  await radio(page, 'Làn IN 3').check()
  await submit(page).click()
  await expect(page).toHaveURL(/\/vao-cong$/)
  await expect(nav.getByRole('link').first()).toHaveText(screens['vao-cong'])
  await expect(nav.getByRole('link', { name: screens['ra-cong'], exact: true })).toHaveCount(0)
  for (const width of [1024, 1280]) {
    await page.setViewportSize({ width, height: 800 })
    expect(await horizontalOverflow(page), `cuộn ngang ở ${width}px`).toBe(0)
  }
  await context.close()
})

test('320, 360×800, 390×844, xoay ngang: không cuộn ngang ở trang chọn làn và khi menu mở có "Làn cổng · Làn IN 3" cùng "Đổi làn"', async ({
  browser,
}) => {
  const { context, page } = await openGate(browser, FIELD_SIZES[0], { lane: laneOf('IN-3') })
  for (const viewport of FIELD_SIZES) {
    const size = `${viewport.width}×${viewport.height}`
    await page.setViewportSize(viewport)
    await page.goto('/chon-lan')
    await expect(radio(page, 'Làn IN 3')).toBeChecked()
    expect(await horizontalOverflow(page), `cuộn ngang ở ${size}`).toBe(0)
    for (const box of await page.locator('fieldset label').all()) {
      expect((await box.boundingBox())?.height ?? 0, size).toBeGreaterThanOrEqual(48)
    }

    await page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true }).click()
    const dialog = page.getByRole('dialog', { name: common.shell.fieldMenu.title })
    await expect(dialog.getByText(`${gl.menuTitle} · Làn IN 3`, { exact: true })).toBeVisible()
    await expect(dialog.getByRole('button', { name: gl.change, exact: true })).toBeVisible()
    expect(await horizontalOverflow(page), `cuộn ngang khi menu mở ở ${size}`).toBe(0)
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
  }
  await context.close()
})
