import { expect, test, type Page } from '@playwright/test'

import { common, horizontalOverflow, landing, NEVER_INTERSECTING, SCENE_IDS } from './landing-shared.ts'

// Story 9.1: landing C1 và link "Về trang giới thiệu" trên C2. Các test chế độ stage (cần WebGL
// SwiftShader qua launchOptions, chỉ đặt được ở cấp file) nằm ở landing-stage.spec.ts.

test('khách mở /: nav, footer, neo; bản tĩnh không tải three', async ({ page }) => {
  // Từ story 9.3 chế độ `stage` tải chunk three (landing-stage.spec.ts); test này ép bản tĩnh để
  // phần "không tải three" không phụ thuộc trình duyệt có WebGL hay không.
  const requests: string[] = []
  page.on('request', (request) => requests.push(request.url()))
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')

  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.scene0.title)
  await expect(page.locator('main#noi-dung')).toBeVisible()

  const mainNav = page.getByRole('navigation', { name: landing.nav.label })
  await expect(mainNav.getByRole('link')).toHaveText([landing.nav.bai, landing.nav.quyTrinh, landing.nav.nhatKy])
  const footerNav = page.getByRole('navigation', {
    name: landing.nav.footerLabel,
  })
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

  expect(
    requests.filter((url) => /three/i.test(url)),
    'không tải three',
  ).toEqual([])
})

async function expectLightTheme(page: Page) {
  await expect(page.locator('html')).not.toHaveClass(/(^|\s)dark(\s|$)/)
  await expect(page.locator('html')).toHaveCSS('color-scheme', 'light')
  await expect(page.locator('meta[name="theme-color"]')).toHaveAttribute('content', '#e5e5e5')
}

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
  await expect(page.locator('[data-scene0-pin], [data-ha-pin], canvas')).toHaveCount(0)
  // Story 9.4: bản tĩnh có ảnh khung cuối của cảnh 0, 4, 5, 6, 7 (trang trí, alt rỗng, tải lười).
  const frames = page.locator('img[data-final-frame]')
  await expect(frames).toHaveCount(5)
  for (const frame of await frames.all()) {
    await expect(frame).toHaveAttribute('alt', '')
    await expect(frame).toHaveAttribute('loading', 'lazy')
  }
  await expect(page.getByRole('navigation', { name: landing.steps.label })).toHaveCount(0)
  await expect(page.getByRole('list', { name: landing.scene7.logLabel }).getByRole('listitem')).toHaveCount(10)
  // Story 9.4: widget bản tĩnh ở trạng thái cuối cảnh.
  await expect(page.locator('[data-ha-card="4"]').getByText(landing.scene4.cabin.completed, { exact: true })).toBeVisible()
  await expect(page.locator('[data-ha-card="5"]').getByText('42 / 42', { exact: true })).toBeVisible()
  await expect(page.locator('[data-ha-card="6"]').getByText(landing.scene6.plan.approved, { exact: true })).toBeVisible()
})

test('nút Truy cập hệ thống ở nav cuộn tới Vào hệ thống và gắn ảnh nền trong 1 giây', async ({ page }) => {
  await page.addInitScript(NEVER_INTERSECTING)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  const background = page.locator('#dang-nhap img[data-entry-background]')
  await expect(background).not.toHaveAttribute('src')

  await page.getByRole('banner').getByRole('link', { name: landing.nav.login }).click()
  await expect(background).toHaveAttribute('src', /cta-port/, {
    timeout: 1000,
  })
  await expect(page.locator('#dang-nhap')).toBeInViewport()
})

test('không cuộn, ảnh nền gắn khoảng 2,5 giây sau khi trang tải xong', async ({ page }) => {
  await page.addInitScript(NEVER_INTERSECTING)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  const background = page.locator('#dang-nhap img[data-entry-background]')
  await page.waitForTimeout(1000)
  await expect(background).not.toHaveAttribute('src')
  await expect(background).toHaveAttribute('src', /cta-port/, {
    timeout: 3000,
  })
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
