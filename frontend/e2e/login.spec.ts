import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Page } from '@playwright/test'

import { WIDE_MIN_WIDTH } from '../src/features/shell/frame.ts'
import { LANE_PICKER_PATH, selectGateLane } from './gate-lane.ts'
import {
  LOGIN_FAILURE_WAIT_TIMEOUT_MS,
  recordRunEnd,
  waitForLoginFailureWindow,
} from './login-failure-window.ts'

// I/O Matrix story 1.2: đăng nhập, sai thông tin, khóa tạm, đăng xuất, tiêu đề theo lối
// vào, không cuộn ngang. Chữ giao diện đọc từ file dịch; câu lỗi do máy chủ soạn
// (mis/identity/adapters.py) nên ghi thẳng ở đây. Bước đặt mật khẩu mới (story 1.3) nằm ở
// e2e/mat-khau-moi.spec.ts; khung và màn đầu theo vai trò (story 1.4) ở e2e/shell.spec.ts.
const common = JSON.parse(
  readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8'),
) as {
  form: { required: string; showPassword: string }
  login: {
    username: string
    password: string
    usernameRequired: string
    passwordRequired: string
    submit: string
    switchEntry: string
    entry: Record<'noi-bo' | 'khach-hang', { heading: string; group: string }>
  }
  shell: {
    screens: { 'cho-duyet': string; 'chon-lan': string; 'vao-cong': string }
    fieldMenu: { open: string }
    account: { logout: string }
  }
  x1: { notFound: { heading: string }; toLogin: string }
  errors: { network: string }
}

// Tài khoản e2e không mang cờ phải đổi mật khẩu, tạo lại trước mỗi lần chạy bằng
// manage.py reset_e2e_accounts với mật khẩu MIS_E2E_PASSWORD (.envs/.local/.django).
// Không dùng tài khoản gốc: nó mang cờ, đăng nhập là sang bước đặt mật khẩu mới.
// Vai trò GATE: màn đầu dưới 1024px là /vao-cong (G2 · Vào cổng: làn e2e là IN-1, story 5.4 phần B) sau
// khi chọn làn (vừa đăng nhập thì /chon-lan trước, story 5.1 phần B), từ 1024px là /import-co-hai-quan
// (G6, story 3.5 phần B). Dưới 1024px header hiện trường có nút "Menu" (menu toàn màn); từ 1024px là top
// bar (story 3.2 phần C), nên test đăng xuất từ menu toàn màn chạy ở cỡ điện thoại (PHONE).
const DIRECT_USERNAME = 'e2e-vao-thang'
const PHONE = { width: 390, height: 844 }
const DIRECT_HOME = /\/vao-cong$/
const DIRECT_LANE_PICKER = new RegExp(`${LANE_PICKER_PATH}$`)
const DIRECT_WIDE_HOME = /\/import-co-hai-quan$/
const E2E_PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const DIRECT_ROLE_LABEL = 'Cổng'
// Tài khoản gốc do compose/local/django/start tạo từ cùng file env.
const ROOT_USERNAME = process.env.MIS_ROOT_USERNAME ?? ''
const ROOT_PASSWORD = process.env.MIS_ROOT_PASSWORD ?? ''

const MISMATCH = 'Tên đăng nhập hoặc mật khẩu không đúng.'
// Sai lối vào (mis/identity/adapters.py): mật khẩu đúng nhưng tài khoản không thuộc lối đang dùng.
const WRONG_ENTRY_STAFF = 'Đây là tài khoản nhân viên cảng. Dùng Đăng nhập nội bộ.'
const WRONG_ENTRY_CUSTOMER = 'Đây là tài khoản doanh nghiệp vận tải. Dùng Đăng nhập cổng khách hàng.'
const CUSTOMER_USERNAME = 'e2e-khach-hang'
const CUSTOMER_HOME = /\/giao-dich$/
const LOCKED = /^Tài khoản tạm khóa\. Thử lại sau (\d+) phút hoặc liên hệ Điều độ\/Quản trị\.$/
const LOGIN_FAILED_LIMIT = 5
const SESSION_URL = '/api/_allauth/browser/v1/auth/session'
const ME_URL = '/api/me'

// Tên ngẫu nhiên: lần sai không cộng vào bộ đếm của tài khoản e2e.
function randomUsername(): string {
  return `e2e-${randomUUID().slice(0, 8)}`
}

function usernameInput(page: Page) {
  return page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true })
}

function passwordInput(page: Page) {
  return page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true })
}

function submitButton(page: Page) {
  return page.getByRole('button', { name: common.login.submit, exact: true })
}

/** Điền form, bấm Đăng nhập và chờ máy chủ trả lời. */
async function submitLogin(page: Page, username: string, password: string) {
  await usernameInput(page).fill(username)
  await passwordInput(page).fill(password)
  const response = page.waitForResponse((r) => r.url().endsWith('/auth/login'))
  await submitButton(page).click()
  return response
}

/** Link "Chuyển sang <tiêu đề lối kia>" trong thông báo lỗi sai lối. */
function switchEntryLink(page: Page, to: 'noi-bo' | 'khach-hang') {
  const name = common.login.switchEntry.replace('{{heading}}', common.login.entry[to].heading)
  return page.getByRole('alert').getByRole('link', { name, exact: true })
}

/** Màn đầu của GATE ở độ rộng hiện tại của trang. */
function directHome(page: Page): RegExp {
  return (page.viewportSize()?.width ?? 0) >= WIDE_MIN_WIDTH ? DIRECT_WIDE_HOME : DIRECT_HOME
}

/** Đăng nhập tài khoản e2e-vao-thang từ C2 và chờ tới màn đầu của GATE (theo độ rộng của trang). Dưới
 *  1024px: trang chọn làn trước; chọn làn qua API (e2e/gate-lane.ts) rồi mở lại trang gốc. */
async function loginDirect(page: Page) {
  await page.goto('/dang-nhap')
  await submitLogin(page, DIRECT_USERNAME, E2E_PASSWORD)
  if ((page.viewportSize()?.width ?? 0) < WIDE_MIN_WIDTH) {
    await expect(page).toHaveURL(DIRECT_LANE_PICKER)
    await selectGateLane(page.context())
    await page.goto('/')
  }
  await expect(page).toHaveURL(directHome(page))
}

function fieldMenuButton(page: Page) {
  return page.getByRole('button', { name: common.shell.fieldMenu.open, exact: true })
}

/** Đăng xuất từ menu toàn màn của header hiện trường. */
async function logoutFromFieldMenu(page: Page) {
  await fieldMenuButton(page).click()
  await page
    .getByRole('dialog')
    .getByRole('button', { name: common.shell.account.logout, exact: true })
    .click()
}

test.beforeAll(async () => {
  test.setTimeout(LOGIN_FAILURE_WAIT_TIMEOUT_MS)
  await waitForLoginFailureWindow()
})

test.afterAll(() => {
  recordRunEnd()
})

test('đăng nhập tài khoản không có cờ, đăng xuất từ menu toàn màn, Back không hiện lại màn cũ', async ({
  page,
}) => {
  expect(E2E_PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')

  await page.setViewportSize(PHONE)
  await page.goto('/dang-nhap')
  await submitLogin(page, DIRECT_USERNAME, E2E_PASSWORD)

  // Chưa chọn làn: trang chọn làn trước (story 5.1 phần B); header còn ghi tên vai trò. Chọn làn qua API
  // rồi đi tiếp như trước.
  await expect(page).toHaveURL(DIRECT_LANE_PICKER)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.shell.screens['chon-lan'])
  await expect(page.getByRole('banner').getByText(DIRECT_ROLE_LABEL, { exact: true })).toBeVisible()
  await selectGateLane(page.context())

  const cookies = await page.context().cookies()
  expect(cookies.find((c) => c.name === 'sessionid')?.httpOnly).toBe(true)
  expect(cookies.find((c) => c.name === 'csrftoken')?.httpOnly).toBe(false)

  // Đã đăng nhập mà mở C2 thì chuyển sang màn đầu.
  await page.goto('/dang-nhap')
  await expect(page).toHaveURL(DIRECT_HOME)

  // Thêm một mục lịch sử mới, của G1 (màn khác màn đầu /vao-cong, URL có query để trình duyệt thêm mục và
  // tải lại cả trang): Back sau đăng xuất quay về đúng một trang đã đăng nhập.
  await page.goto('/cho-duyet?lan=2')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.shell.screens['cho-duyet'])

  // Tài khoản e2e chưa có tên nên menu hiện tên đăng nhập.
  await fieldMenuButton(page).click()
  await expect(page.getByRole('dialog')).toContainText(DIRECT_USERNAME)
  await page.keyboard.press('Escape')
  await logoutFromFieldMenu(page)
  await expect(page).toHaveURL(/\/dang-nhap$/)

  await page.goBack()
  await expect(page).toHaveURL(/\/dang-nhap$/)
  await expect(page.getByText(DIRECT_USERNAME)).toHaveCount(0)
  await expect(fieldMenuButton(page)).toHaveCount(0)

  await page.goto('/cho-duyet')
  await expect(page).toHaveURL(/\/dang-nhap$/)

  // Phiên đã hủy ở máy chủ: allauth báo chưa đăng nhập, API Ninja trả 401 dạng chung.
  const session = await page.evaluate(async (url) => {
    const response = await fetch(url)
    const body = (await response.json()) as { meta: { is_authenticated: boolean } }
    return { status: response.status, body }
  }, SESSION_URL)
  expect(session.status).toBe(401)
  expect(session.body.meta.is_authenticated).toBe(false)

  const me = await page.evaluate(async (url) => {
    const response = await fetch(url)
    return { status: response.status, body: (await response.json()) as { code: string } }
  }, ME_URL)
  expect(me.status).toBe(401)
  expect(me.body.code).toBe('NOT_AUTHENTICATED')
})

test('tài khoản gốc tạo lúc khởi động đăng nhập được, sang bước đặt mật khẩu mới', async ({
  page,
}) => {
  // CSDL local được dùng lại qua nhiều lần chạy, mật khẩu gốc có thể đã đổi; CI luôn
  // có CSDL mới. Không bấm lưu, để mật khẩu gốc giữ nguyên.
  test.skip(!process.env.CI, 'Chỉ chạy trên CI (CSDL mới, tài khoản gốc còn mật khẩu tạm).')
  expect(ROOT_USERNAME, 'e2e cần MIS_ROOT_USERNAME (env_file .envs/.local/.django)').not.toBe('')
  expect(ROOT_PASSWORD, 'e2e cần MIS_ROOT_PASSWORD (env_file .envs/.local/.django)').not.toBe('')

  await page.goto('/dang-nhap')
  await submitLogin(page, ROOT_USERNAME, ROOT_PASSWORD)

  await expect(page).toHaveURL(/\/dang-nhap\/mat-khau-moi$/)
})

test('sai thông tin: một câu chung, giữ tên đăng nhập, xóa mật khẩu', async ({ page }) => {
  const username = randomUsername()
  await page.goto('/dang-nhap')

  await submitLogin(page, username, 'Mat-khau-sai-1')

  const alert = page.getByRole('alert')
  await expect(alert).toHaveText(MISMATCH)
  await expect(alert).toBeFocused()
  await expect(usernameInput(page)).toHaveValue(username)
  await expect(passwordInput(page)).toHaveValue('')
  await expect(page).toHaveURL(/\/dang-nhap$/)
})

test('khóa tạm ở lần thứ 6 sau 5 lần sai, nêu số phút', async ({ page }) => {
  const username = randomUsername()
  await page.goto('/dang-nhap')

  for (let attempt = 1; attempt <= LOGIN_FAILED_LIMIT; attempt += 1) {
    await submitLogin(page, username, `Mat-khau-sai-${attempt}`)
    await expect(page.getByRole('alert')).toHaveText(MISMATCH)
  }
  await submitLogin(page, username, 'Mat-khau-sai-6')

  const alert = page.getByRole('alert')
  await expect(alert).toHaveText(LOCKED)
  const minutes = Number(LOCKED.exec((await alert.textContent()) ?? '')?.[1])
  expect(minutes).toBeGreaterThanOrEqual(1)
  await expect(submitButton(page)).toHaveAttribute('aria-disabled', 'true')

  // Đổi sang tên đăng nhập khác thì nút mở lại.
  await usernameInput(page).fill(randomUsername())
  await expect(submitButton(page)).not.toHaveAttribute('aria-disabled', 'true')
})

test('nhân viên cảng ở lối khách hàng: không có phiên, câu chỉ lối nội bộ; chuyển lối giữ tên đăng nhập rồi vào được', async ({
  page,
}) => {
  expect(E2E_PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
  const heading = page.getByRole('heading', { level: 1 })
  await page.goto('/dang-nhap?loi-vao=khach-hang')

  const response = await submitLogin(page, DIRECT_USERNAME, E2E_PASSWORD)
  expect(response.status()).toBe(400)

  const alert = page.getByRole('alert')
  await expect(alert).toContainText(WRONG_ENTRY_STAFF)
  await expect(alert).toBeFocused()
  await expect(usernameInput(page)).toHaveValue(DIRECT_USERNAME)
  await expect(passwordInput(page)).toHaveValue('')
  await expect(page).toHaveURL(/\/dang-nhap\?loi-vao=khach-hang$/)
  // Không tạo phiên.
  const session = await page.evaluate(async (url) => (await fetch(url)).status, SESSION_URL)
  expect(session).toBe(401)

  await switchEntryLink(page, 'noi-bo').click()
  await expect(heading).toHaveText(common.login.entry['noi-bo'].heading)
  await expect(page).toHaveURL(/\/dang-nhap\?loi-vao=noi-bo$/)
  await expect(usernameInput(page)).toHaveValue(DIRECT_USERNAME)
  await expect(page.getByRole('alert')).toHaveCount(0)

  await passwordInput(page).fill(E2E_PASSWORD)
  await submitButton(page).click()
  await expect(page).toHaveURL(directHome(page))
})

test('khách hàng ở lối nội bộ: câu chỉ lối khách hàng; chuyển lối giữ next rồi vào được', async ({ page }) => {
  expect(E2E_PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
  const heading = page.getByRole('heading', { level: 1 })
  await page.goto(`/dang-nhap?next=${encodeURIComponent('/giao-dich')}`)

  const response = await submitLogin(page, CUSTOMER_USERNAME, E2E_PASSWORD)
  expect(response.status()).toBe(400)

  await expect(page.getByRole('alert')).toContainText(WRONG_ENTRY_CUSTOMER)
  await expect(usernameInput(page)).toHaveValue(CUSTOMER_USERNAME)
  await expect(passwordInput(page)).toHaveValue('')
  const session = await page.evaluate(async (url) => (await fetch(url)).status, SESSION_URL)
  expect(session).toBe(401)

  await switchEntryLink(page, 'khach-hang').click()
  await expect(heading).toHaveText(common.login.entry['khach-hang'].heading)
  const url = new URL(page.url())
  expect(url.searchParams.get('loi-vao')).toBe('khach-hang')
  expect(url.searchParams.get('next')).toBe('/giao-dich')
  await expect(usernameInput(page)).toHaveValue(CUSTOMER_USERNAME)
  await expect(page.getByRole('alert')).toHaveCount(0)

  await passwordInput(page).fill(E2E_PASSWORD)
  await submitButton(page).click()
  await expect(page).toHaveURL(CUSTOMER_HOME)

  // Máy này vừa đăng nhập ở lối khách hàng: đăng xuất về C2 lối khách hàng, không về lối nội bộ.
  await page.getByRole('banner').getByRole('button', { name: new RegExp(CUSTOMER_USERNAME) }).click()
  await page.getByRole('menuitem', { name: common.shell.account.logout }).click()
  await expect(page).toHaveURL(/\/dang-nhap\?loi-vao=khach-hang$/)
  await expect(heading).toHaveText(common.login.entry['khach-hang'].heading)
})

test('tiêu đề theo lối vào, focus ở tiêu đề, tab đúng thứ tự', async ({ page }) => {
  const heading = page.getByRole('heading', { level: 1 })

  await page.goto('/dang-nhap?loi-vao=khach-hang')
  await expect(heading).toHaveText(common.login.entry['khach-hang'].heading)
  await expect(heading).toBeFocused()
  await expect(page).toHaveTitle('Đăng nhập · Điều phối bãi container')

  await page.getByRole('link', { name: common.login.entry['noi-bo'].heading }).click()
  await expect(heading).toHaveText(common.login.entry['noi-bo'].heading)
  await expect(page.getByText(common.login.entry['khach-hang'].group)).toBeVisible()

  await page.goto('/dang-nhap')
  await expect(heading).toHaveText(common.login.entry['noi-bo'].heading)
  await page.goto('/dang-nhap?loi-vao=khong-ro')
  await expect(heading).toHaveText(common.login.entry['noi-bo'].heading)

  // Thứ tự Tab khớp thứ tự đọc: tên đăng nhập, mật khẩu, Hiện, Đăng nhập, lối kia.
  await expect(heading).toBeFocused()
  const order = [
    usernameInput(page),
    passwordInput(page),
    page.getByRole('button', { name: common.form.showPassword }),
    submitButton(page),
    page.getByRole('link', { name: common.login.entry['khach-hang'].heading }),
  ]
  for (const target of order) {
    await page.keyboard.press('Tab')
    await expect(target).toBeFocused()
  }
})

test('trang khôi phục từ bfcache sau khi đăng xuất ở tab khác thì về C2', async ({
  context,
  page,
}) => {
  await page.setViewportSize(PHONE)
  await loginDirect(page)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.shell.screens['vao-cong'])

  const other = await context.newPage()
  await other.setViewportSize(PHONE)
  await other.goto('/cho-duyet')
  await logoutFromFieldMenu(other)
  await expect(other).toHaveURL(/\/dang-nhap$/)

  // Playwright chạy Chromium với --disable-back-forward-cache, nên phát sự kiện bằng tay.
  await page.evaluate(
    "window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))",
  )
  await expect(page).toHaveURL(/\/dang-nhap$/)
  await expect(fieldMenuButton(page)).toHaveCount(0)
})

test('đã đăng nhập ở tab khác thì gửi form C2 vào thẳng màn đầu', async ({
  context,
  page,
}) => {
  await page.goto('/dang-nhap')
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()

  await loginDirect(await context.newPage())

  // allauth trả 409 (đã đăng nhập); src/lib/auth.ts dùng luôn phiên đó. Cỡ máy tính mặc định: G6.
  await submitLogin(page, DIRECT_USERNAME, E2E_PASSWORD)
  await expect(page).toHaveURL(directHome(page))
})

test('máy chủ không trả lời: trang gốc vẫn hiện landing, X1 bản chưa đăng nhập, gửi form báo lỗi mạng', async ({
  page,
}) => {
  // Chặn mọi API, cả GET /api/me trong beforeLoad của / và /dang-nhap.
  await page.route('**/api/**', (route) => route.abort())
  // Story 9.1: getMe lỗi thì / hiện landing, không báo lỗi.
  await page.goto('/')
  await expect(page).toHaveURL(/\/$/)
  await expect(page.locator('#dang-nhap')).toBeAttached()
  await expect(page.getByRole('alert')).toHaveCount(0)
  await page.goto('/khong-co')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.x1.notFound.heading)
  await expect(page.getByRole('link', { name: common.x1.toLogin })).toBeVisible()

  await page.goto('/dang-nhap')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    common.login.entry['noi-bo'].heading,
  )

  await usernameInput(page).fill(randomUsername())
  await passwordInput(page).fill('Mat-khau-1')
  await submitButton(page).click()

  await expect(page.getByRole('alert')).toHaveText(common.errors.network)
})

test('gửi form trống: lỗi dưới từng ô, focus về ô tên đăng nhập', async ({ page }) => {
  await page.goto('/dang-nhap')

  await submitButton(page).click()

  await expect(page.getByText(common.login.usernameRequired)).toBeVisible()
  await expect(page.getByText(common.login.passwordRequired)).toBeVisible()
  await expect(usernameInput(page)).toBeFocused()
  await expect(usernameInput(page)).toHaveAttribute('aria-invalid', 'true')

  // Điền ô nào thì lỗi của ô đó biến mất ngay.
  await usernameInput(page).fill('miko.gate')
  await expect(page.getByText(common.login.usernameRequired)).toHaveCount(0)
  await expect(page.getByText(common.login.passwordRequired)).toBeVisible()
})

for (const width of [320, 390, 1366, 1440]) {
  test(`không cuộn ngang ở ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })

    for (const entry of ['noi-bo', 'khach-hang'] as const) {
      await page.goto(`/dang-nhap?loi-vao=${entry}`)
      await expect(page.getByRole('heading', { level: 1 })).toHaveText(
        common.login.entry[entry].heading,
      )
      // Biểu thức dạng chuỗi: tsconfig.node của e2e không có kiểu DOM.
      const overflow = await page.evaluate<number>(
        'document.documentElement.scrollWidth - document.documentElement.clientWidth',
      )
      expect(overflow, `cuộn ngang ${overflow}px ở lối ${entry}`).toBe(0)
    }

    // Ảnh cảng chỉ hiện từ 900px; điện thoại một cột, không ảnh.
    const image = page.locator('main figure img')
    if (width >= 900) await expect(image).toBeVisible()
    else await expect(image).toBeHidden()
  })
}
