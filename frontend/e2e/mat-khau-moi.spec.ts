import { readFileSync } from 'node:fs'

import { expect, test, type Page } from '@playwright/test'

// I/O Matrix story 1.3: bước "Đặt mật khẩu mới" ở lần đăng nhập đầu, với tài khoản
// e2e-doi-mat-khau (mang cờ phải đổi mật khẩu). manage.py reset_e2e_accounts tạo lại tài
// khoản này trước mỗi lần chạy (scripts/check.sh e2e). Test cuối lưu mật khẩu mới và tắt
// cờ, nên các test trong file chạy nối tiếp, đúng thứ tự. Chữ giao diện đọc từ file dịch;
// câu lỗi do máy chủ soạn (mis/identity/rules/passwords.py) ghi thẳng ở đây.
test.describe.configure({ mode: 'serial' })

const common = JSON.parse(
  readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8'),
) as {
  app: { documentTitle: string }
  form: { required: string }
  login: { username: string; password: string; submit: string }
  initialPassword: {
    pageTitle: string
    heading: string
    newPassword: string
    confirm: string
    rules: string
    tooShort: string
    mismatch: string
    summary: string
    submit: string
    logout: string
  }
  shell: {
    screens: { 'bao-cao': string; 'bao-cao-kpi': string }
    account: { logout: string }
  }
  x1: { notFound: { heading: string }; backTo: string }
}

const USERNAME = 'e2e-doi-mat-khau'
const TEMPORARY_PASSWORD = process.env.MIS_E2E_PASSWORD ?? ''
const NEW_PASSWORD = `Mat-khau-moi-${TEMPORARY_PASSWORD}`
const SAME_AS_TEMPORARY = 'Mật khẩu mới phải khác mật khẩu tạm.'
const CSRF_FAILED_MESSAGE = 'Phiên không hợp lệ. Tải lại trang rồi thử lại.'
const STEP_URL = /\/dang-nhap\/mat-khau-moi$/
// Vai trò Quản lý: màn đầu S1 (/bao-cao, story 8.2), top bar có menu tài khoản.
const HOME_URL = /\/bao-cao$/

/** Thay biến `{{tên}}` trong chuỗi dịch. */
function fill(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key]))
}

function label(page: Page, text: string) {
  return page.getByLabel(`${text} ${common.form.required}`, { exact: true })
}

const newPasswordInput = (page: Page) => label(page, common.initialPassword.newPassword)
const confirmInput = (page: Page) => label(page, common.initialPassword.confirm)
const submitButton = (page: Page) =>
  page.getByRole('button', { name: common.initialPassword.submit, exact: true })

async function minPasswordLength(page: Page): Promise<number> {
  const meta = (await (await page.request.get('/api/meta')).json()) as {
    password_min_length: number
  }
  return meta.password_min_length
}

/** Đăng nhập từ C2; `next`: màn quay lại sau khi xong (story 1.5). */
async function login(page: Page, password: string, next?: string) {
  await page.goto(next ? `/dang-nhap?next=${encodeURIComponent(next)}` : '/dang-nhap')
  await label(page, common.login.username).fill(USERNAME)
  await label(page, common.login.password).fill(password)
  const response = page.waitForResponse((r) => r.url().endsWith('/auth/login'))
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  expect((await response).status()).toBe(200)
}

test.beforeAll(() => {
  expect(TEMPORARY_PASSWORD, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
})

/** C2 luôn sáng dù đã chọn tối: không có class `dark`, color-scheme sáng, theme-color sáng. */
async function expectLightTheme(page: Page) {
  await expect(page.locator('html')).not.toHaveClass(/(^|\s)dark(\s|$)/)
  await expect(page.locator('html')).toHaveCSS('color-scheme', 'light')
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute('content', '#e5e5e5')
}

test('đăng nhập khi có cờ: sang bước đặt mật khẩu mới, luật hiện sẵn dưới ô, luôn sáng', async ({
  page,
}) => {
  // Thiết bị đã chọn theme tối: bước này (thuộc C2) vẫn sáng.
  await page.context().addInitScript("window.localStorage.setItem('mis-theme', 'dark')")
  await login(page, TEMPORARY_PASSWORD)

  await expect(page).toHaveURL(STEP_URL)
  const heading = page.getByRole('heading', { level: 1 })
  await expect(heading).toHaveText(common.initialPassword.heading)
  await expect(heading).toBeFocused()
  await expect(page).toHaveTitle(
    fill(common.app.documentTitle, { page: common.initialPassword.pageTitle }),
  )

  // Luật hiện trước khi gõ, số ký tự lấy từ /api/meta, và được đọc kèm ô "Mật khẩu mới".
  const rules = fill(common.initialPassword.rules, { min: await minPasswordLength(page) })
  await expect(page.getByText(rules, { exact: true })).toBeVisible()
  await expect(newPasswordInput(page)).toHaveValue('')
  await expect(newPasswordInput(page)).toHaveAccessibleDescription(rules)
  await expect(confirmInput(page)).toHaveValue('')
  await expect(submitButton(page)).toBeVisible()

  // Sáng cả sau khi chuyển trong app từ màn đăng nhập lẫn khi tải lại (script inline).
  await expectLightTheme(page)
  await page.reload()
  await expect(heading).toHaveText(common.initialPassword.heading)
  await expectLightTheme(page)
})

test('không khớp, quá ngắn, trùng mật khẩu tạm: lỗi dưới ô, giữ giá trị, focus dòng tổng', async ({
  page,
}) => {
  await login(page, TEMPORARY_PASSWORD)
  await expect(page).toHaveURL(STEP_URL)
  const summary = page.getByRole('alert')

  // Không khớp: kiểm sớm ở trình duyệt, lỗi dưới ô "Nhập lại".
  await newPasswordInput(page).fill(NEW_PASSWORD)
  await confirmInput(page).fill(`${NEW_PASSWORD}x`)
  await submitButton(page).click()

  await expect(summary).toBeFocused()
  await expect(summary).toHaveText(`${common.initialPassword.summary} ${common.initialPassword.confirm}.`)
  await expect(confirmInput(page)).toHaveAttribute('aria-invalid', 'true')
  await expect(confirmInput(page)).toHaveAccessibleDescription(common.initialPassword.mismatch)
  await expect(newPasswordInput(page)).not.toHaveAttribute('aria-invalid', 'true')
  await expect(newPasswordInput(page)).toHaveValue(NEW_PASSWORD)
  await expect(confirmInput(page)).toHaveValue(`${NEW_PASSWORD}x`)
  await expect(page).toHaveURL(STEP_URL)

  // Link trong dòng tổng đưa focus tới ô lỗi.
  await summary.getByRole('link', { name: common.initialPassword.confirm }).click()
  await expect(confirmInput(page)).toBeFocused()

  // Quá ngắn và không khớp cùng lúc: cả hai ô có lỗi, dòng tổng có hai link.
  await newPasswordInput(page).fill('ngan')
  await confirmInput(page).fill('khac')
  await submitButton(page).click()
  const tooShort = fill(common.initialPassword.tooShort, { min: await minPasswordLength(page) })
  await expect(summary).toBeFocused()
  await expect(summary.getByRole('link')).toHaveText([
    common.initialPassword.newPassword,
    common.initialPassword.confirm,
  ])
  await expect(newPasswordInput(page)).toHaveAccessibleDescription(
    new RegExp(`^${tooShort.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`),
  )

  // Trùng mật khẩu tạm: chỉ máy chủ kiểm được (422), lỗi dưới ô "Mật khẩu mới".
  await newPasswordInput(page).fill(TEMPORARY_PASSWORD)
  await confirmInput(page).fill(TEMPORARY_PASSWORD)
  const response = page.waitForResponse((r) => r.url().endsWith('/api/password/initial'))
  await submitButton(page).click()
  expect((await response).status()).toBe(422)
  await expect(summary).toBeFocused()
  await expect(summary.getByRole('link')).toHaveText([common.initialPassword.newPassword])
  await expect(page.getByText(SAME_AS_TEMPORARY, { exact: true })).toBeVisible()
  await expect(newPasswordInput(page)).toHaveValue(TEMPORARY_PASSWORD)
  await expect(page).toHaveURL(STEP_URL)

  // Token CSRF sai: 403 CSRF_FAILED (không phải PERMISSION_DENIED "cờ đã tắt"), dòng tổng
  // hiện câu của máy chủ, vẫn ở bước này và chưa lưu gì.
  await page.route('**/api/password/initial', (route, request) =>
    route.continue({ headers: { ...request.headers(), 'x-csrftoken': 'sai' } }),
  )
  expect(await submitValid(page)).toBe(403)
  await expect(summary).toBeFocused()
  await expect(summary).toHaveText(CSRF_FAILED_MESSAGE)
  await expect(page).toHaveURL(STEP_URL)
  await page.unroute('**/api/password/initial')
})

test('rời trang khi còn cờ: tải lại, vào thẳng màn đầu, đăng nhập lại đều về bước này', async ({
  page,
}) => {
  await login(page, TEMPORARY_PASSWORD)
  await expect(page).toHaveURL(STEP_URL)

  await page.reload()
  await expect(page).toHaveURL(STEP_URL)
  await page.goto('/bao-cao')
  await expect(page).toHaveURL(STEP_URL)
  await page.goto('/')
  await expect(page).toHaveURL(STEP_URL)
  await page.goto('/dang-nhap')
  await expect(page).toHaveURL(STEP_URL)

  // Đường dẫn không có khi còn cờ: X1 khung trần (không menu, không tài khoản), link về
  // bước này.
  await page.goto('/khong-co')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.x1.notFound.heading)
  await expect(page.getByRole('navigation')).toHaveCount(0)
  await expect(page.locator('[aria-haspopup="menu"]')).toHaveCount(0)
  await page
    .getByRole('link', { name: fill(common.x1.backTo, { page: common.initialPassword.pageTitle }) })
    .click()
  await expect(page).toHaveURL(STEP_URL)

  // Máy chủ chặn API ngoài danh sách cho phép; /api/me vẫn đọc được.
  const apis = await page.evaluate(async () => {
    const blocked = await fetch('/api/khong-co')
    const me = await fetch('/api/me')
    return {
      blocked: { status: blocked.status, body: (await blocked.json()) as { code: string } },
      me: { status: me.status, body: (await me.json()) as { must_change_password: boolean } },
    }
  })
  expect(apis.blocked.status).toBe(403)
  expect(apis.blocked.body.code).toBe('PASSWORD_CHANGE_REQUIRED')
  expect(apis.me.status).toBe(200)
  expect(apis.me.body.must_change_password).toBe(true)

  // Đăng xuất ở bước này (không bị kẹt), đăng nhập lại vẫn về bước này.
  await page.getByRole('button', { name: common.initialPassword.logout, exact: true }).click()
  await expect(page).toHaveURL(/\/dang-nhap$/)
  await login(page, TEMPORARY_PASSWORD)
  await expect(page).toHaveURL(STEP_URL)
})

for (const width of [320, 1440]) {
  test(`bước đặt mật khẩu mới không cuộn ngang ở ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await login(page, TEMPORARY_PASSWORD)
    await expect(page).toHaveURL(STEP_URL)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.initialPassword.heading)

    // Cả khi dòng tổng lỗi đang hiện.
    await submitButton(page).click()
    await expect(page.getByRole('alert')).toBeFocused()

    // Biểu thức dạng chuỗi: tsconfig.node của e2e không có kiểu DOM.
    const overflow = await page.evaluate<number>(
      'document.documentElement.scrollWidth - document.documentElement.clientWidth',
    )
    expect(overflow, `cuộn ngang ${overflow}px`).toBe(0)
  })
}

/** Điền hai ô hợp lệ, bấm lưu, trả mã HTTP của POST /api/password/initial. */
async function submitValid(page: Page): Promise<number> {
  await newPasswordInput(page).fill(NEW_PASSWORD)
  await confirmInput(page).fill(NEW_PASSWORD)
  const response = page.waitForResponse((r) => r.url().endsWith('/api/password/initial'))
  await submitButton(page).click()
  return (await response).status()
}

test('lưu mật khẩu hợp lệ: vào màn `next` mang từ C2; tab và phiên cũ tự thoát khỏi bước này', async ({
  browser,
  context,
  page,
}) => {
  // Đăng nhập kèm `next` (story 1.5): vẫn qua bước này trước, lưu xong mới về `next`. Query phải là khóa
  // màn đích giữ lại (S2 giữ `khu`; S1 bỏ khóa lạ từ story 8.2).
  await login(page, TEMPORARY_PASSWORD, '/bao-cao/kpi?khu=H')
  await expect(page).toHaveURL(/\/dang-nhap\/mat-khau-moi\?next=%2Fbao-cao%2Fkpi%3Fkhu%3DH$/)
  // Cùng phiên, tab thứ hai đang mở bước này.
  const sameSession = await context.newPage()
  await sameSession.goto('/dang-nhap/mat-khau-moi')
  await expect(sameSession).toHaveURL(STEP_URL)
  // Phiên khác của cùng tài khoản (trình duyệt khác), cũng đang ở bước này.
  const otherContext = await browser.newContext()
  const otherSession = await otherContext.newPage()
  await login(otherSession, TEMPORARY_PASSWORD)
  await expect(otherSession).toHaveURL(STEP_URL)

  expect(await submitValid(page)).toBe(204)
  await expect(page).toHaveURL(/\/bao-cao\/kpi\?khu=H$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.shell.screens['bao-cao-kpi'])

  // Tab cùng phiên: cờ đã tắt, máy chủ trả 403 PERMISSION_DENIED, trang sang màn đầu.
  expect(await submitValid(sameSession)).toBe(403)
  await expect(sameSession).toHaveURL(HOME_URL)

  // Phiên khác đã bị hủy khi lưu: máy chủ trả 401, trang về C2.
  expect(await submitValid(otherSession)).toBe(401)
  await expect(otherSession).toHaveURL(/\/dang-nhap$/)
  await otherContext.close()

  // Bước này không mở lại được khi cờ đã tắt.
  await page.goto('/dang-nhap/mat-khau-moi')
  await expect(page).toHaveURL(HOME_URL)

  // Đăng xuất từ menu tài khoản; đăng nhập lại bằng mật khẩu mới thì vào thẳng màn đầu.
  await page.getByRole('banner').getByRole('button', { name: new RegExp(USERNAME) }).click()
  await page.getByRole('menuitem', { name: common.shell.account.logout }).click()
  await expect(page).toHaveURL(/\/dang-nhap$/)
  await login(page, NEW_PASSWORD)
  await expect(page).toHaveURL(HOME_URL)
})
