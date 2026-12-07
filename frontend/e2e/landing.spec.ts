import { readFileSync } from 'node:fs'

import { expect, test, type Page } from '@playwright/test'

// I/O Matrix và Acceptance Criteria story 9.1: landing C1 (nav, footer, neo, `inert` theo cảnh,
// danh sách bước, bản tĩnh khi giảm chuyển động, hai lối vào C2, ảnh nền tải trễ, không cuộn ngang,
// không tải `three`) và link "Về trang giới thiệu" trên C2. Không đăng nhập, không ghi dữ liệu.
// Chữ mong đợi đọc từ file dịch, để test không chép chuỗi tiếng Việt.

const common = JSON.parse(
  readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8'),
) as {
  skipToContent: string
  backToLanding: string
  login: { entry: Record<'noi-bo' | 'khach-hang', { heading: string }> }
}
const landing = JSON.parse(
  readFileSync(new URL('../src/i18n/vi/landing.json', import.meta.url), 'utf8'),
) as {
  nav: { label: string; footerLabel: string; bai: string; quyTrinh: string; nhatKy: string; login: string }
  steps: { label: string }
  scene0: { title: string }
  scene7: { step: string; title: string; logLabel: string }
  entry: { customer: { action: string }; staff: { action: string } }
}

const SCENE_IDS = ['ix', 'quy-trinh', 'quy-trinh-2', 'quy-trinh-3', 'ha-bai', 'ha-bai-2', 'ha-bai-3', 'nhat-ky']

function scene(page: Page, index: number) {
  return page.locator(`section[data-scene="${index}"]`)
}

async function horizontalOverflow(page: Page) {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

test('khách mở /: nav, footer, neo và không tải three', async ({ page }) => {
  const requests: string[] = []
  page.on('request', (request) => requests.push(request.url()))
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')

  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.scene0.title)
  await expect(page.locator('main#noi-dung')).toBeVisible()

  const mainNav = page.getByRole('navigation', { name: landing.nav.label })
  await expect(mainNav.getByRole('link')).toHaveText([landing.nav.bai, landing.nav.quyTrinh, landing.nav.nhatKy])
  const footerNav = page.getByRole('navigation', { name: landing.nav.footerLabel })
  await expect(footerNav.getByRole('link')).toHaveText([landing.nav.bai, landing.nav.quyTrinh, landing.nav.nhatKy])

  for (const id of ['bai', 'quy-trinh', 'nhat-ky', 'dang-nhap', ...SCENE_IDS]) {
    await expect(page.locator(`#${id}`), id).toHaveCount(1)
  }
  // Không có bộ chọn vai trò hay nút chọn phương án nháp.
  await expect(page.getByRole('radiogroup')).toHaveCount(0)
  await expect(page.getByRole('combobox')).toHaveCount(0)

  // Nav dính khi cuộn.
  await page.mouse.wheel(0, 2000)
  await expect(page.getByRole('banner')).toBeInViewport()

  expect(requests.filter((url) => /three/i.test(url)), 'không tải three').toEqual([])
})

/** Thay IntersectionObserver bằng bản không bao giờ báo giao nhau: chỉ còn hai điều kiện tải ảnh nền
 *  (2,5 giây sau load, nút "Đăng nhập"). */
const NEVER_INTERSECTING = `
  window.IntersectionObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
    takeRecords() { return [] }
  }
`

async function expectLightTheme(page: Page) {
  await expect(page.locator('html')).not.toHaveClass(/(^|\s)dark(\s|$)/)
  await expect(page.locator('html')).toHaveCSS('color-scheme', 'light')
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute('content', '#e5e5e5')
}

test.describe('chế độ stage (WebGL phần mềm SwiftShader)', () => {
  test.use({ launchOptions: { args: ['--enable-unsafe-swiftshader', '--use-gl=swiftshader'] } })

  test('chỉ cảnh đang hiện hết inert; bấm bước Nhật ký tới cảnh 7 và focus tiêu đề', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/')
    await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage')

    await expect(scene(page, 0)).not.toHaveAttribute('inert')
    for (let index = 1; index < 8; index++) await expect(scene(page, index)).toHaveAttribute('inert', '')
    await expect(page.locator('[data-stage] img')).toBeAttached()
    await expect(page.locator('[data-stage]')).toHaveAttribute('aria-hidden', 'true')

    const steps = page.getByRole('navigation', { name: landing.steps.label })
    await steps.getByRole('button', { name: landing.scene7.step, exact: true }).click()
    await expect(scene(page, 7)).not.toHaveAttribute('inert')
    await expect(scene(page, 6)).toHaveAttribute('inert', '')
    await expect(page.getByRole('heading', { name: landing.scene7.title })).toBeFocused()

    // Cuộn tới cảnh 4: cảnh 3 và 5 inert.
    await page.locator('#ha-bai').evaluate((element) => element.scrollIntoView({ block: 'start' }))
    await expect(scene(page, 4)).not.toHaveAttribute('inert')
    await expect(scene(page, 3)).toHaveAttribute('inert', '')
    await expect(scene(page, 5)).toHaveAttribute('inert', '')
  })

  test('khoảng cách giữa cảnh 0 và cảnh 1 không làm mọi cảnh inert, danh sách bước vẫn hiện', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/')
    await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage')
    const steps = page.getByRole('navigation', { name: landing.steps.label })
    // Cuộn từng đoạn qua hết các cảnh: lúc nào cũng có đúng một cảnh hết inert.
    const sceneBottom = await page.locator('#nhat-ky').evaluate((element) => element.getBoundingClientRect().bottom)
    for (let y = 0; y < sceneBottom - 900; y += 300) {
      await page.evaluate(`window.scrollTo(0, ${y})`)
      await expect(page.locator('section[data-scene]:not([inert])'), `scrollY ${y}`).toHaveCount(1)
      await expect(steps).toBeVisible()
    }
  })

  test('bàn phím: Tab đầu tiên là "Bỏ qua tới nội dung", không vào nút của cảnh đang inert', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/')
    await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage')
    await page.keyboard.press('Tab')
    const skip = page.getByRole('link', { name: common.skipToContent })
    await expect(skip).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(page.locator('main#noi-dung')).toBeFocused()

    for (let press = 0; press < 12; press++) {
      await page.keyboard.press('Tab')
      const insideInert = await page.evaluate<boolean>("Boolean(document.activeElement?.closest('[inert]'))")
      expect(insideInert, 'focus không rơi vào cảnh inert').toBe(false)
      const onBody = await page.evaluate<boolean>('document.activeElement === document.body')
      expect(onBody, 'focus không rơi về body').toBe(false)
    }
  })

  test('mở thẳng /#nhat-ky: tới cảnh 7, cảnh 7 hết inert, focus tiêu đề', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/#nhat-ky')
    await expect(scene(page, 7)).not.toHaveAttribute('inert')
    await expect(page.getByRole('heading', { name: landing.scene7.title })).toBeFocused()
  })

  test('điện thoại: sân khấu không có ảnh, ảnh cảng không bị tải trước', async ({ page }) => {
    const requests: string[] = []
    page.on('request', (request) => requests.push(request.url()))
    await page.addInitScript(NEVER_INTERSECTING)
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/')
    await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage')
    await expect(page.locator('[data-stage] img')).toHaveCount(0)
    await page.waitForTimeout(1000)
    expect(requests.filter((url) => /cta-port/.test(url)), 'chưa tải ảnh cảng').toEqual([])
  })
})

test('mở thẳng /#dang-nhap: tới khối Vào hệ thống và gắn ảnh nền ngay', async ({ page }) => {
  await page.addInitScript(NEVER_INTERSECTING)
  await page.goto('/#dang-nhap')
  await expect(page.locator('#dang-nhap')).toBeInViewport()
  await expect(page.locator('#dang-nhap img[data-entry-background]')).toHaveAttribute('src', /cta-port/, {
    timeout: 1000,
  })
})

test('landing luôn sáng dù thiết bị đã chọn theme tối', async ({ page }) => {
  await page.context().addInitScript("window.localStorage.setItem('mis-theme', 'dark')")
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.scene0.title)
  await expectLightTheme(page)
})

test('giảm chuyển động: bản tĩnh no-stage, không cảnh nào inert, không sân khấu, đủ 10 dòng nhật ký', async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/')

  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'no-stage')
  await expect(page.locator('.no-stage')).toHaveCount(1)
  await expect(page.locator('main [inert]')).toHaveCount(0)
  await expect(page.locator('[data-stage]')).toHaveCount(0)
  await expect(page.getByRole('navigation', { name: landing.steps.label })).toHaveCount(0)
  await expect(page.getByRole('list', { name: landing.scene7.logLabel }).getByRole('listitem')).toHaveCount(10)
})

test('nút Đăng nhập ở nav cuộn tới Vào hệ thống và gắn ảnh nền trong 1 giây', async ({ page }) => {
  await page.addInitScript(NEVER_INTERSECTING)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  const background = page.locator('#dang-nhap img[data-entry-background]')
  await expect(background).not.toHaveAttribute('src')

  await page.getByRole('banner').getByRole('link', { name: landing.nav.login }).click()
  await expect(background).toHaveAttribute('src', /cta-port/, { timeout: 1000 })
  await expect(page.locator('#dang-nhap')).toBeInViewport()
})

test('không cuộn, ảnh nền gắn khoảng 2,5 giây sau khi trang tải xong', async ({ page }) => {
  await page.addInitScript(NEVER_INTERSECTING)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  const background = page.locator('#dang-nhap img[data-entry-background]')
  await page.waitForTimeout(1000)
  await expect(background).not.toHaveAttribute('src')
  await expect(background).toHaveAttribute('src', /cta-port/, { timeout: 3000 })
})

for (const entry of ['khach-hang', 'noi-bo'] as const) {
  test(`lối vào ${entry}: tới C2 với loi-vao=${entry}, tiêu đề theo lối`, async ({ page }) => {
    await page.goto('/')
    const action = entry === 'khach-hang' ? landing.entry.customer.action : landing.entry.staff.action
    await page.locator('#dang-nhap').getByRole('link', { name: action }).click()
    await expect(page).toHaveURL(new RegExp(`/dang-nhap\\?loi-vao=${entry}$`))
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.login.entry[entry].heading)
  })
}

test('C2 có link "Về trang giới thiệu" về /', async ({ page }) => {
  await page.goto('/dang-nhap')
  const back = page.getByRole('banner').getByRole('link', { name: common.backToLanding })
  await expect(back).toHaveAttribute('href', '/')
  await back.click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.scene0.title)
})

for (const viewport of [
  { width: 390, height: 844 },
  { width: 1366, height: 768 },
  { width: 1440, height: 820 },
]) {
  test(`không cuộn ngang ở ${viewport.width}×${viewport.height}`, async ({ page }) => {
    await page.setViewportSize(viewport)
    await page.goto('/')
    await page.evaluate('window.scrollTo(0, document.documentElement.scrollHeight)')
    expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0)
    const pill = page.getByRole('navigation', { name: landing.nav.label })
    if (viewport.width < 900) await expect(pill).toBeHidden()
    else await expect(pill).toBeVisible()
  })
}
