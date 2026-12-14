import { expect, test, type Locator, type Page } from '@playwright/test'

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
  // Trình duyệt của container có WebGL (phần mềm) nên trang ở chế độ `stage`: dựng sân khấu 3D chặn luồng
  // chính khoảng 5 giây sau khi tải, cú nhảy tới neo chỉ thấy được sau đó.
  await expect(page.locator('#dang-nhap')).toBeInViewport({ timeout: 15_000 })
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
  // Ép bản tĩnh như test hẹn giờ ảnh nền bên dưới: ở chế độ `stage` bước kiểm "chưa có src" có thể chỉ chạy
  // sau khi hẹn giờ 2,5 giây đã tới (WebGL phần mềm chặn luồng chính).
  await page.emulateMedia({ reducedMotion: 'reduce' })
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
  // Hẹn giờ ảnh nền không phụ thuộc chế độ, nên ép bản tĩnh: ở chế độ `stage`, WebGL phần mềm của
  // container chặn luồng chính vài giây khi dựng sân khấu, bước kiểm "chưa có src" chỉ chạy được sau
  // khi hẹn giờ 2,5 giây đã tới.
  await page.emulateMedia({ reducedMotion: 'reduce' })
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

test('story 9.2: bản tĩnh no-stage, ba thiết bị cảnh 1–3 là figure có nút bấm được, cảnh 3 quét xong ngay', async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'no-stage')
  await expect(page.locator('[data-flow-block]')).toHaveCount(0)

  const figures = page.locator('figure[data-device]')
  await expect(figures).toHaveCount(3)
  for (const figure of await figures.all()) {
    await expect(figure.locator('figcaption')).toHaveCount(1)
    await expect(figure.getByRole('status')).toHaveCount(1)
    await expect(figure.getByRole('group').getByRole('button').first()).toHaveAttribute('aria-pressed', 'true')
  }

  const laptop = page.locator('figure[data-device="1"]')
  const err = laptop.getByRole('button', { name: landing.scene1.device.scenarios.err })
  await err.click()
  await expect(err).toHaveAttribute('aria-pressed', 'true')
  await expect(laptop.getByRole('status')).toHaveText('Sai chữ số kiểm tra: TCXU 075954 8, chưa gửi được')

  const gate = page.locator('figure[data-device="2"]')
  await gate.getByRole('button', { name: landing.scene2.device.scenarios.after }).click()
  await expect(gate.getByRole('status')).toHaveText(landing.scene2.device.status.after)

  // Giảm chuyển động: quét tức thì tới lượt cuối; có nút "Quét lại".
  const sweep = page.locator('figure[data-device="3"]')
  await sweep.scrollIntoViewIfNeeded()
  await expect(sweep).toHaveAttribute('data-sweep-stage', '9')
  await expect(sweep.locator('[data-sweep-count]')).toHaveText('1')
  await expect(sweep.getByRole('button', { name: landing.scene3.device.replay })).toBeVisible()
  // Bấm một ô mặt cắt: lượt cuối, chọn ô đó.
  await sweep.locator('[data-cell="6-1"]').click()
  await expect(sweep).toHaveAttribute('data-sweep-stage', '9')
  await expect(sweep.locator('[data-sweep-slot]')).toHaveText('F5-31-6-1')
  await sweep.getByRole('button', { name: landing.scene3.device.types.dg }).click()
  await expect(sweep.locator('[data-sweep-count]')).toHaveText('0')
  await expect(sweep.locator('[data-sweep-unit]')).toHaveText(landing.scene3.device.units.dg)
})

// Footer landing và trang công khai "Chính sách dữ liệu cá nhân" (spec-footer-chinh-sach-du-lieu-ca-nhan).
// Hạn lưu và kênh hỗ trợ đọc từ GET /api/meta của chính máy chủ đang chạy.

const POLICY_PATH = '/chinh-sach-du-lieu'

interface PolicyMeta {
  gate_personal_data_retention_days: number
  gate_photo_unconfirmed_ttl_hours: number
  support_phone: string | null
  support_email: string | null
  support_contact_assumed: boolean
}

function fillVars(template: string, values: Record<string, string | number>): string {
  return template.replace(/\{\{(\w+)\}\}/g, (_, key: string) => String(values[key] ?? ''))
}

async function readPolicyMeta(page: Page): Promise<PolicyMeta> {
  const response = await page.request.get('/api/meta')
  expect(response.ok()).toBe(true)
  return (await response.json()) as PolicyMeta
}

/** Dòng "Hỗ trợ khách hàng" mong đợi theo meta: số, email kèm "(giả định)", hoặc câu liên hệ Điều độ. */
function expectedSupport(meta: PolicyMeta): RegExp {
  const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const label = `${escape(landing.footer.supportLabel)}: `
  const values = [meta.support_phone, meta.support_email]
    .map((value) => value?.trim().replace(/\s+/g, ' ') ?? '')
    .filter((value) => value !== '')
  if (values.length === 0) return new RegExp(`${label}${escape(landing.footer.supportFallback)}`)
  const suffix = meta.support_contact_assumed ? ` ${escape(landing.footer.assumed)}` : ''
  return new RegExp(`${label}${values.map((value) => `${escape(value)}${suffix}`).join(' · ')}`)
}

/** Link `tel:` và `mailto:` của dòng hỗ trợ khớp meta. */
async function expectSupportLinks(line: Locator, meta: PolicyMeta) {
  const phone = meta.support_phone?.trim()
  const email = meta.support_email?.trim()
  if (phone) await expect(line.getByRole('link', { name: phone })).toHaveAttribute('href', /^tel:\+?\d+$/)
  if (email) await expect(line.getByRole('link', { name: email })).toHaveAttribute('href', `mailto:${email}`)
  if (!phone && !email) await expect(line.getByRole('link')).toHaveCount(0)
}

for (const viewport of [
  { width: 390, height: 844 },
  { width: 1440, height: 900 },
]) {
  test(`footer ${viewport.width}px: link chính sách, hỗ trợ khách hàng, bản quyền; bấm link tới trang chính sách`, async ({
    page,
  }) => {
    const meta = await readPolicyMeta(page)
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.setViewportSize(viewport)
    await page.goto('/')
    await page.evaluate('window.scrollTo(0, document.documentElement.scrollHeight)')

    const footer = page.getByRole('contentinfo')
    const policyLink = footer.getByRole('link', { name: landing.footer.policy, exact: true })
    await expect(policyLink).toBeVisible()
    await expect(policyLink).toHaveAttribute('href', POLICY_PATH)
    await expect(footer.locator('[data-support-line]')).toBeVisible()
    await expect(footer.locator('[data-support-line]')).toHaveText(expectedSupport(meta))
    await expectSupportLinks(footer.locator('[data-support-line]'), meta)
    await expect(footer.getByText(fillVars(landing.footer.copyright, { name: common.app.name }))).toBeVisible()
    expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0)

    // Focus nhìn thấy: vòng 2px (mint trên nền mực).
    await policyLink.focus()
    await expect(policyLink).toHaveCSS('outline-style', 'solid')
    await expect(policyLink).toHaveCSS('outline-width', '2px')

    await policyLink.click()
    await expect(page).toHaveURL(new RegExp(`${POLICY_PATH}$`))
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.policy.title)
  })
}

test('trang chính sách mở khi chưa đăng nhập: một h1, các mục h2, hạn lưu theo meta, link về trang chủ', async ({
  page,
}) => {
  const meta = await readPolicyMeta(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(POLICY_PATH)

  await expect(page).toHaveURL(new RegExp(`${POLICY_PATH}$`))
  await expect(page).toHaveTitle(fillVars(common.app.documentTitle, { page: landing.policy.pageTitle }))
  await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.policy.title)
  await expect(page.getByRole('heading', { level: 2 })).toHaveCount(6)

  const main = page.getByRole('main')
  await expect(
    main.getByText(fillVars(landing.policy.retention.visit, { days: meta.gate_personal_data_retention_days })),
  ).toBeVisible()
  await expect(
    main.getByText(fillVars(landing.policy.retention.photo, { hours: meta.gate_photo_unconfirmed_ttl_hours })),
  ).toBeVisible()
  // Kênh hỗ trợ ở mục 5: mỗi giá trị một dòng "Điện thoại: …" / "Email: …", kèm "(giả định)" khi cờ bật.
  const channels = main.locator('[data-support-channels]')
  const suffix = meta.support_contact_assumed ? ` ${landing.footer.assumed}` : ''
  if (meta.support_phone) await expect(channels).toContainText(`${landing.policy.requests.phone}: ${meta.support_phone.trim()}${suffix}`)
  if (meta.support_email) await expect(channels).toContainText(`${landing.policy.requests.email}: ${meta.support_email.trim()}${suffix}`)
  if (!meta.support_phone && !meta.support_email) await expect(channels).toContainText(landing.footer.supportFallback)
  await expectSupportLinks(channels, meta)

  const back = page.getByRole('banner').getByRole('link', { name: common.backToLanding })
  await expect(back).toHaveAttribute('href', '/')
  await back.click()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.scene0.title)
})

test('trang chính sách khi GET /api/meta lỗi: vẫn hiện, câu hạn lưu không có số', async ({ page }) => {
  await page.route('**/api/meta', (route) => route.abort())
  await page.goto(POLICY_PATH)

  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.policy.title)
  const main = page.getByRole('main')
  await expect(main.getByText(landing.policy.retention.visitNoNumber)).toBeVisible()
  await expect(main.getByText(landing.policy.retention.photoNoNumber)).toBeVisible()
  await expect(main.locator('[data-support-channels]')).toContainText(landing.footer.supportFallback)
  await expect(main.locator('[data-support-channels]').getByRole('link')).toHaveCount(0)
})

test('footer trên trang chính sách: nav về landing kèm neo, bấm Nhật ký tới cảnh nhật ký', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto(POLICY_PATH)

  const footerNav = page.getByRole('contentinfo').getByRole('navigation', { name: landing.nav.footerLabel })
  await expect(footerNav.getByRole('link')).toHaveText([landing.nav.bai, landing.nav.quyTrinh, landing.nav.nhatKy])
  for (const [name, href] of [
    [landing.nav.bai, '/#bai'],
    [landing.nav.quyTrinh, '/#quy-trinh'],
    [landing.nav.nhatKy, '/#nhat-ky'],
  ]) {
    await expect(footerNav.getByRole('link', { name, exact: true })).toHaveAttribute('href', href)
  }

  await footerNav.getByRole('link', { name: landing.nav.nhatKy, exact: true }).click()
  await expect(page).toHaveURL(/\/#nhat-ky$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.scene0.title)
  await expect(page.locator('#nhat-ky')).toBeInViewport()
})

test('trang chính sách luôn sáng dù thiết bị đã chọn theme tối', async ({ page }) => {
  await page.context().addInitScript("window.localStorage.setItem('mis-theme', 'dark')")
  await page.goto(POLICY_PATH)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.policy.title)
  await expectLightTheme(page)
})

test('trang chính sách ở 390px không cuộn ngang', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(POLICY_PATH)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.policy.title)
  await page.evaluate('window.scrollTo(0, document.documentElement.scrollHeight)')
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0)
})

test('đã đăng nhập vẫn mở được trang chính sách, không bị chuyển tới màn đầu', async ({ page }) => {
  const password = process.env.MIS_E2E_PASSWORD ?? ''
  expect(password, 'e2e cần MIS_E2E_PASSWORD (env_file .envs/.local/.django)').not.toBe('')
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/dang-nhap')
  await page.getByLabel(`${common.login.username} ${common.form.required}`, { exact: true }).fill('e2e-dieu-do')
  await page.getByLabel(`${common.login.password} ${common.form.required}`, { exact: true }).fill(password)
  await page.getByRole('button', { name: common.login.submit, exact: true }).click()
  await expect(page).not.toHaveURL(/\/dang-nhap/)

  await page.goto(POLICY_PATH)
  await expect(page).toHaveURL(new RegExp(`${POLICY_PATH}$`))
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.policy.title)
})
