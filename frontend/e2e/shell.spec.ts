import { readFileSync } from 'node:fs'

import { expect, test, type Browser, type BrowserContext, type Page } from '@playwright/test'

// I/O Matrix story 1.4 phần B: khung giao diện, menu và màn đầu theo vai trò, theme Sáng/Tối,
// X1, nền tiếp cận, không cuộn ngang (dòng CSRF kiểm bằng pytest). Đăng xuất từ menu toàn
// màn nằm ở e2e/login.spec.ts; X1 khi chưa đăng nhập ở e2e/home.spec.ts.
//
// Mỗi vai trò chỉ đăng nhập một lần (test đầu tiên), các test sau dùng lại phiên đó: máy
// chủ chặn khi có hơn 30 lần đăng nhập mỗi phút theo IP (mặc định của allauth), và mọi file
// e2e cùng chung một IP. Vì vậy các test trong file chạy nối tiếp, đúng thứ tự; test cuối
// đăng xuất (hủy phiên của Điều độ/Quản trị) nên phải đứng cuối.
test.describe.configure({ mode: 'serial' })

const common = JSON.parse(
  readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8'),
) as {
  app: { name: string; documentTitle: string }
  skipToContent: string
  form: { required: string }
  login: { username: string; password: string; submit: string; entry: Record<'noi-bo', { heading: string }> }
  shell: {
    demoEnvironment: string
    mainNav: string
    screens: Record<Screen, string>
    emptyState: string
    theme: { group: string; light: string; dark: string }
    account: { logout: string }
    fieldMenu: { open: string; title: string; close: string }
  }
  x1: {
    forbidden: { heading: string; hint: string }
    notFound: { heading: string; hint: string }
    backTo: string
  }
}

type Screen = 'giao-dich' | 'cong' | 'cabin' | 'bai' | 'bao-cao'
type RoleKey = 'CUSTOMER' | 'GATE' | 'RTG_OPERATOR' | 'DISPATCHER_ADMIN' | 'MANAGER'

// Bảng màn đầu của spec (src/features/shell/screens.ts là bản trong code). Nhãn vai trò do
// máy chủ soạn (mis/common/roles.py) nên ghi thẳng ở đây.
const ROLES: Record<
  RoleKey,
  { username: string; screen: Screen; frame: 'top-bar' | 'field'; label: string }
> = {
  CUSTOMER: { username: 'e2e-khach-hang', screen: 'giao-dich', frame: 'top-bar', label: 'Khách hàng' },
  GATE: { username: 'e2e-vao-thang', screen: 'cong', frame: 'field', label: 'Cổng' },
  RTG_OPERATOR: { username: 'e2e-rtg', screen: 'cabin', frame: 'field', label: 'Lái RTG' },
  DISPATCHER_ADMIN: { username: 'e2e-dieu-do', screen: 'bai', frame: 'top-bar', label: 'Điều độ/Quản trị' },
  MANAGER: { username: 'e2e-quan-ly', screen: 'bao-cao', frame: 'top-bar', label: 'Quản lý' },
}
const ROLE_KEYS = Object.keys(ROLES) as RoleKey[]
const DESKTOP_ROLES = ROLE_KEYS.filter((role) => ROLES[role].frame === 'top-bar')
const FIELD_ROLES = ROLE_KEYS.filter((role) => ROLES[role].frame === 'field')

const PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DESKTOP = { width: 1440, height: 900 }
const PHONE = { width: 390, height: 844 }
const THEME_COLOR = { light: '#e5e5e5', dark: '#121212' }
const DARK_CLASS = /(^|\s)dark(\s|$)/

/** Phiên đã đăng nhập của từng vai trò (chỉ cookie), do test đầu tiên ghi lại. */
const sessions = new Map<RoleKey, Awaited<ReturnType<BrowserContext['storageState']>>['cookies']>()

/** Thay biến `{{tên}}` trong chuỗi dịch. */
function fill(template: string, values: Record<string, string>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => values[key] ?? '')
}

function homePath(role: RoleKey): string {
  return `/${ROLES[role].screen}`
}

function homeUrl(role: RoleKey): RegExp {
  return new RegExp(`${homePath(role)}$`)
}

function title(page: string): string {
  return fill(common.app.documentTitle, { page })
}

/** Trang mới đã đăng nhập bằng vai trò `role`. */
async function openAs(
  browser: Browser,
  role: RoleKey,
  viewport = ROLES[role].frame === 'field' ? PHONE : DESKTOP,
): Promise<{ context: BrowserContext; page: Page }> {
  const cookies = sessions.get(role)
  expect(cookies, `chưa có phiên của ${role} (test đăng nhập đầu tiên fail?)`).toBeDefined()
  const context = await browser.newContext({ viewport, storageState: { cookies: cookies!, origins: [] } })
  return { context, page: await context.newPage() }
}

function heading(page: Page) {
  return page.getByRole('heading', { level: 1 })
}

/** Đưa điểm bắt đầu Tab về đầu trang như khi vừa Tab từ thanh địa chỉ vào: Tab qua phần tử
 *  cuối thì focus ra khỏi trang (body), Tab tiếp theo bắt đầu từ đầu trang. */
async function tabOutOfPage(page: Page) {
  for (let presses = 0; presses < 20; presses += 1) {
    await page.keyboard.press('Tab')
    if (await page.evaluate<boolean>('document.activeElement === document.body')) return
  }
  throw new Error('Tab 20 lần vẫn chưa ra khỏi trang')
}

async function horizontalOverflow(page: Page): Promise<number> {
  // Biểu thức dạng chuỗi: tsconfig.node của e2e không có kiểu DOM.
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

test.beforeAll(() => {
  expect(PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

test('đăng nhập từng vai trò vào đúng màn đầu: h1, trạng thái trống, focus, tiêu đề', async ({
  browser,
}) => {
  for (const role of ROLE_KEYS) {
    const { username, screen } = ROLES[role]
    const context = await browser.newContext({ viewport: ROLES[role].frame === 'field' ? PHONE : DESKTOP })
    const page = await context.newPage()

    await page.goto('/dang-nhap')
    await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill(username)
    await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(PASSWORD)
    await page.getByRole('button', { name: common.login.submit, exact: true }).click()

    await expect(page, role).toHaveURL(homeUrl(role))
    await expect(heading(page)).toHaveText(common.shell.screens[screen])
    await expect(heading(page)).toBeFocused()
    await expect(page).toHaveTitle(title(common.shell.screens[screen]))
    await expect(page.getByRole('main').getByText(common.shell.emptyState, { exact: true })).toBeVisible()

    // Đã đăng nhập mà mở / hay C2 thì vào màn đầu của vai trò.
    await page.goto('/')
    await expect(page, `${role} mở /`).toHaveURL(homeUrl(role))
    await page.goto('/dang-nhap')
    await expect(page, `${role} mở /dang-nhap`).toHaveURL(homeUrl(role))

    sessions.set(role, (await context.storageState()).cookies)
    await context.close()
  }
})

test('top bar ở 1440 px: tên sản phẩm, nhãn demo, nav-pill, Sáng/Tối, menu tài khoản', async ({
  browser,
}) => {
  for (const role of DESKTOP_ROLES) {
    const { username, screen, label } = ROLES[role]
    const { context, page } = await openAs(browser, role)
    await page.goto(homePath(role))
    await expect(heading(page)).toHaveText(common.shell.screens[screen])

    const banner = page.getByRole('banner')
    await expect(banner).toContainText(common.app.name)
    await expect(banner).toContainText(common.shell.demoEnvironment)
    // Dính trên cùng, nền đặc canvas, viền dưới 1px line.
    await expect(banner).toHaveCSS('position', 'sticky')
    await expect(banner).toHaveCSS('background-color', 'rgb(229, 229, 229)')
    await expect(banner).toHaveCSS('border-bottom-width', '1px')
    await expect(banner).toHaveCSS('border-bottom-color', 'rgb(220, 220, 215)')

    // Menu chỉ có màn đã có mà vai trò được xem (hiện mỗi vai trò một màn); mục đang chọn
    // nền mint, chữ 600, aria-current="page".
    const nav = page.getByRole('navigation', { name: common.shell.mainNav })
    const items = nav.getByRole('link')
    await expect(items, role).toHaveText([common.shell.screens[screen]])
    await expect(items.first()).toHaveAttribute('aria-current', 'page')
    await expect(items.first()).toHaveCSS('background-color', 'rgb(209, 255, 202)')
    await expect(items.first()).toHaveCSS('font-weight', '600')
    // Không có ô tìm kiếm, không có dòng độ mới ở bản này.
    await expect(page.getByRole('searchbox')).toHaveCount(0)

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
    for (const viewport of [PHONE, DESKTOP]) {
      const { context, page } = await openAs(browser, role, viewport)
      await page.goto(homePath(role))
      await expect(heading(page)).toHaveText(common.shell.screens[screen])

      // Header hiện trường ở mọi độ rộng: không có top bar (nav-pill).
      const banner = page.getByRole('banner')
      await expect(banner.getByText(label, { exact: true })).toBeVisible()
      await expect(page.getByRole('navigation')).toHaveCount(0)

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

test('X1: sai vai trò thì "không có quyền", đường dẫn không có thì "không tìm thấy"; link về màn đầu', async ({
  browser,
}) => {
  // GATE mở /bai: X1 không có quyền trong khung của GATE, link về /cong.
  const gate = await openAs(browser, 'GATE')
  await gate.page.goto('/bai')
  await expect(gate.page).toHaveURL(/\/bai$/)
  await expect(heading(gate.page)).toHaveText(common.x1.forbidden.heading)
  await expect(heading(gate.page)).toBeFocused()
  await expect(gate.page).toHaveTitle(title(common.x1.forbidden.heading))
  await expect(gate.page.getByText(common.x1.forbidden.hint, { exact: true })).toBeVisible()
  await expect(gate.page.getByText('403')).toHaveCount(0)
  await expect(gate.page.getByText(common.shell.emptyState)).toHaveCount(0)
  // Đổi màn: focus vào h1 mới, tiêu đề đổi theo.
  await gate.page.getByRole('link', { name: fill(common.x1.backTo, { page: common.shell.screens.cong }) }).click()
  await expect(gate.page).toHaveURL(homeUrl('GATE'))
  await expect(heading(gate.page)).toHaveText(common.shell.screens.cong)
  await expect(heading(gate.page)).toBeFocused()
  await expect(gate.page).toHaveTitle(title(common.shell.screens.cong))
  await gate.context.close()

  // Mỗi màn đầu chỉ cho đúng vai trò của nó: mọi vai trò mở màn đầu của mọi vai trò khác
  // (20 cặp).
  for (const role of ROLE_KEYS) {
    const { context, page } = await openAs(browser, role)
    for (const other of ROLE_KEYS.filter((key) => key !== role)) {
      await page.goto(homePath(other))
      await expect(heading(page), `${role} mở ${homePath(other)}`).toHaveText(common.x1.forbidden.heading)
    }
    await context.close()
  }

  // Đã đăng nhập, đường dẫn không có: X1 không tìm thấy trong top bar, link về màn đầu.
  const dispatcher = await openAs(browser, 'DISPATCHER_ADMIN')
  await dispatcher.page.goto('/khong-co')
  await expect(heading(dispatcher.page)).toHaveText(common.x1.notFound.heading)
  await expect(dispatcher.page.getByText(common.x1.notFound.hint, { exact: true })).toBeVisible()
  await expect(dispatcher.page.getByText('404')).toHaveCount(0)
  await expect(dispatcher.page.getByRole('navigation', { name: common.shell.mainNav })).toBeVisible()
  await dispatcher.page.getByRole('link', { name: fill(common.x1.backTo, { page: common.shell.screens.bai }) }).click()
  await expect(dispatcher.page).toHaveURL(homeUrl('DISPATCHER_ADMIN'))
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
  await expect(heading(anonymousPage)).toHaveText(common.login.entry['noi-bo'].heading)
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

  // Thứ tự Tab của top bar: link bỏ qua, mục menu, Sáng, Tối, tài khoản.
  await tabOutOfPage(page)
  const order = [
    skip,
    page.getByRole('navigation', { name: common.shell.mainNav }).getByRole('link'),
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
  await gate.page.goto('/cong')
  await expect(heading(gate.page)).toBeFocused()
  await tabOutOfPage(gate.page)
  await gate.page.keyboard.press('Tab')
  await expect(gate.page.getByRole('link', { name: common.skipToContent })).toBeFocused()
  await gate.page.keyboard.press('Tab')
  await expect(gate.page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })).toBeFocused()
  await gate.context.close()
})

test('không cuộn ngang ở 320, 390, 1024, 1280, 1440 px (màn đầu, X1, menu mở)', async ({ browser }) => {
  for (const role of ROLE_KEYS) {
    const { context, page } = await openAs(browser, role)
    for (const width of [320, 390, 1024, 1280, 1440]) {
      await page.setViewportSize({ width, height: 800 })
      await page.goto(homePath(role))
      await expect(heading(page)).toHaveText(common.shell.screens[ROLES[role].screen])
      expect(await horizontalOverflow(page), `cuộn ngang ở ${role}, ${width}px`).toBe(0)

      if (ROLES[role].frame === 'top-bar') {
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
  await expect(heading(page)).toHaveText(common.login.entry['noi-bo'].heading)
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
