import { randomUUID } from 'node:crypto'
import { readFileSync } from 'node:fs'

import { expect, test, type Page } from '@playwright/test'

import {
  LOGIN_FAILURE_WAIT_TIMEOUT_MS,
  recordRunEnd,
  waitForLoginFailureWindow,
} from './login-failure-window.ts'

// I/O Matrix story 1.2: đăng nhập, sai thông tin, khóa tạm, đăng xuất, tiêu đề theo lối
// vào, không cuộn ngang. Chữ giao diện đọc từ file dịch; câu lỗi do máy chủ soạn
// (mis/identity/adapters.py) nên ghi thẳng ở đây.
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
    entry: Record<'noi-bo' | 'khach-hang', { heading: string; group: string }>
  }
  welcome: { logout: string }
  errors: { network: string }
}

// Tài khoản gốc do container django tạo từ cùng file .envs/.local/.django.
const ROOT_USERNAME = process.env.MIS_ROOT_USERNAME ?? ''
const ROOT_PASSWORD = process.env.MIS_ROOT_PASSWORD ?? ''
const ROOT_ROLE_LABEL = 'Điều độ/Quản trị'

const MISMATCH = 'Tên đăng nhập hoặc mật khẩu không đúng.'
const LOCKED = /^Tài khoản tạm khóa\. Thử lại sau (\d+) phút hoặc liên hệ Điều độ\/Quản trị\.$/
const LOGIN_FAILED_LIMIT = 5
const SESSION_URL = '/api/_allauth/browser/v1/auth/session'

// Tên ngẫu nhiên: lần sai không cộng vào bộ đếm của tài khoản gốc.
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

/** Đăng nhập tài khoản gốc từ C2 và chờ tới trang chào. */
async function loginAsRoot(page: Page) {
  await page.goto('/dang-nhap')
  await submitLogin(page, ROOT_USERNAME, ROOT_PASSWORD)
  await expect(page).toHaveURL(/\/trang-chao$/)
}

test.beforeAll(async () => {
  test.setTimeout(LOGIN_FAILURE_WAIT_TIMEOUT_MS)
  await waitForLoginFailureWindow()
})

test.afterAll(() => {
  recordRunEnd()
})

test('đăng nhập tài khoản gốc, đăng xuất, Back không hiện lại tên', async ({ page }) => {
  expect(ROOT_USERNAME, 'e2e cần MIS_ROOT_USERNAME (env_file .envs/.local/.django)').not.toBe('')
  expect(ROOT_PASSWORD, 'e2e cần MIS_ROOT_PASSWORD (env_file .envs/.local/.django)').not.toBe('')

  await page.goto('/dang-nhap')
  await submitLogin(page, ROOT_USERNAME, ROOT_PASSWORD)

  await expect(page).toHaveURL(/\/trang-chao$/)
  // Tài khoản gốc chưa có tên nên hiện tên đăng nhập.
  await expect(page.getByRole('heading', { level: 1 })).toContainText(ROOT_USERNAME)
  await expect(page.getByText(ROOT_ROLE_LABEL, { exact: true })).toBeVisible()

  const cookies = await page.context().cookies()
  expect(cookies.find((c) => c.name === 'sessionid')?.httpOnly).toBe(true)
  expect(cookies.find((c) => c.name === 'csrftoken')?.httpOnly).toBe(false)

  // Đã đăng nhập mà mở C2 thì chuyển sang trang chào.
  await page.goto('/dang-nhap')
  await expect(page).toHaveURL(/\/trang-chao$/)

  // Thêm một mục lịch sử mới của trang chào (URL khác thì trình duyệt mới thêm mục, tải
  // lại cả trang): Back sau đăng xuất quay về đúng một trang đã hiện tên.
  await page.goto('/trang-chao?lan=2')
  await expect(page.getByRole('heading', { level: 1 })).toContainText(ROOT_USERNAME)

  await page.getByRole('button', { name: common.welcome.logout }).click()
  await expect(page).toHaveURL(/\/dang-nhap$/)

  await page.goBack()
  await expect(page).toHaveURL(/\/dang-nhap$/)
  await expect(page.getByText(ROOT_USERNAME)).toHaveCount(0)

  await page.goto('/trang-chao')
  await expect(page).toHaveURL(/\/dang-nhap$/)

  // Phiên đã hủy ở máy chủ.
  const session = await page.evaluate(async (url) => {
    const response = await fetch(url)
    const body = (await response.json()) as { meta: { is_authenticated: boolean } }
    return { status: response.status, body }
  }, SESSION_URL)
  expect(session.status).toBe(401)
  expect(session.body.meta.is_authenticated).toBe(false)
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
  await loginAsRoot(page)
  await expect(page.getByRole('heading', { level: 1 })).toContainText(ROOT_USERNAME)

  const other = await context.newPage()
  await other.goto('/trang-chao')
  await other.getByRole('button', { name: common.welcome.logout }).click()
  await expect(other).toHaveURL(/\/dang-nhap$/)

  // Playwright chạy Chromium với --disable-back-forward-cache, nên phát sự kiện bằng tay.
  await page.evaluate(
    "window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))",
  )
  await expect(page).toHaveURL(/\/dang-nhap$/)
  await expect(page.getByText(ROOT_USERNAME)).toHaveCount(0)
})

test('đã đăng nhập ở tab khác thì gửi form C2 vào thẳng trang chào', async ({
  context,
  page,
}) => {
  await page.goto('/dang-nhap')
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()

  await loginAsRoot(await context.newPage())

  // allauth trả 409 (đã đăng nhập); src/lib/auth.ts dùng luôn phiên đó.
  await submitLogin(page, ROOT_USERNAME, ROOT_PASSWORD)
  await expect(page).toHaveURL(/\/trang-chao$/)
})

test('máy chủ không trả lời: C2 vẫn hiện, gửi form báo lỗi mạng', async ({ page }) => {
  await page.route('**/api/_allauth/**', (route) => route.abort())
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
