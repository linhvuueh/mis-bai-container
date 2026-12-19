import { expect, test, type Page } from '@playwright/test'

import { common, horizontalOverflow, landing, NEVER_INTERSECTING, scene } from './landing-shared.ts'

// Story 9.1: landing ở chế độ stage (WebGL phần mềm SwiftShader). Playwright chỉ cho đặt
// `launchOptions` ở cấp file (đổi launchOptions buộc tạo worker mới), nên các test này tách khỏi
// landing.spec.ts.

test.use({
  launchOptions: {
    args: ['--enable-unsafe-swiftshader', '--use-gl=swiftshader'],
  },
})

// WebGL phần mềm của container chậm: ở 1440×900 mỗi khung 3D mất khoảng 2 giây và chặn luồng chính, và
// vòng vẽ vẽ tiếp tới khi tiến độ làm mượt hội tụ (hàng chục khung sau mỗi lần cuộn); dựng sân khấu chặn
// luồng chính 4–5 giây. Bước chờ canvas hay chờ khung 3D dùng FRAME_WAIT; điều kiện kiểm giữ nguyên.
const STAGE_TEST_TIMEOUT = 180_000
const FRAME_WAIT = { timeout: 30_000 }
// Lần chờ đầu sau goto (trang tải ở Vite dev, kiểm WebGL): máy bận thì quá 5 giây mặc định mới render.
const LOAD_WAIT = { timeout: 30_000 }

// Cả file chạy nối tiếp trên một worker (`fullyParallel` của playwright.config.ts rải test ra mọi worker:
// vài trang WebGL phần mềm cùng lúc làm CPU bão hòa, trang không kịp render). `default` khác `serial`: một
// test fail không bỏ qua các test sau. Mọi test dùng chung thời hạn dài; điều kiện kiểm giữ nguyên.
test.describe.configure({ mode: 'default', timeout: STAGE_TEST_TIMEOUT })

test('chỉ cảnh đang hiện hết inert; bấm bước Nhật ký tới cảnh 7 và focus tiêu đề', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)

  await expect(scene(page, 0)).not.toHaveAttribute('inert')
  for (let index = 1; index < 8; index++) await expect(scene(page, index)).toHaveAttribute('inert', '')
  await expect(page.locator('[data-scene0-pin]')).toHaveAttribute('aria-hidden', 'true')
  await expect(page.locator('[data-ha-pin]')).toHaveAttribute('aria-hidden', 'true')

  // Danh sách bước ẩn khỏi màn hình (sr-only) cho tới khi nhận focus: dùng như người dùng bàn phím.
  const steps = page.getByRole('navigation', { name: landing.steps.label })
  await steps.getByRole('button', { name: landing.scene7.step, exact: true }).focus()
  await expect(steps).toBeInViewport()
  await page.keyboard.press('Enter')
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
  // Test này chỉ kiểm `inert` theo cuộn (landing.tsx, không phụ thuộc renderer), qua khoảng 70 vị trí cuộn:
  // chặn chunk renderer để pin hiện bản tĩnh, vì với WebGL phần mềm mỗi vị trí phải chờ vài khung 3D.
  await page.route(/landing-stage/, (route) => route.abort())
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  const steps = page.getByRole('navigation', { name: landing.steps.label })
  // Cuộn từng đoạn qua hết các cảnh: lúc nào cũng có đúng một cảnh hết inert.
  const sceneBottom = await page.locator('#nhat-ky').evaluate((element) => element.getBoundingClientRect().bottom)
  for (let y = 0; y < sceneBottom - 900; y += 300) {
    await page.evaluate(`window.scrollTo(0, ${y})`)
    await expect(page.locator('section[data-scene]:not([inert])'), `scrollY ${y}`).toHaveCount(1)
    await expect(steps).toBeAttached()
    await expect(page.locator('[data-step-counter]')).toBeVisible()
  }
})

test('bàn phím: Tab đầu tiên là "Bỏ qua tới nội dung", không vào nút của cảnh đang inert', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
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
  await expect(scene(page, 7)).not.toHaveAttribute('inert', LOAD_WAIT)
  await expect(page.getByRole('heading', { name: landing.scene7.title })).toBeFocused()
})

/** Request của chunk renderer 3D dùng chung (story 9.4): bản build là `landing-stage-….js`, Vite dev
 *  là module `stage3d/landing-stage.tsx` và gói `three` đã tiền đóng gói. */
const THREE_CHUNK = /landing-stage|\/three(\.js|\/|\?|$)|deps\/three/

test('story 9.3: cảnh 0 có canvas 3D aria-hidden trong pin, chunk three được tải', async ({ page }) => {
  const requests: string[] = []
  page.on('request', (request) => requests.push(request.url()))
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)

  const pin = scene(page, 0).locator('[data-scene0-pin]')
  await expect(pin).toHaveAttribute('aria-hidden', 'true')
  const canvas = pin.locator('canvas')
  await expect(canvas).toHaveCount(1, FRAME_WAIT)
  await expect(canvas).toHaveAttribute('aria-hidden', 'true')
  expect(requests.some((url) => THREE_CHUNK.test(url)), 'đã tải chunk three').toBe(true)

  // Chữ của cảnh 0 vẫn đọc được ngoài vùng aria-hidden: h1, câu phụ, hai nút, thẻ Bãi tham chiếu.
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.scene0.title)
  await expect(scene(page, 0).getByRole('link')).toHaveCount(2)
  await expect(page.locator('#bai')).toHaveCount(1)
  await expect(pin.locator('#bai')).toHaveCount(0)

  // q = 0: khung bo ở nửa phải (clip trái = nửa rộng canvas).
  await expect
    .poll(() =>
      pin.locator('[data-scene0-stage]').evaluate((element) => parseFloat(element.style.getPropertyValue('--cl'))),
    )
    .toBeGreaterThan(600)
})

test('story 9.3: cuộn hết cảnh 0 thì khung tràn màn và thấy thẻ Bãi tham chiếu', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await expect(scene(page, 0).locator('canvas')).toHaveCount(1, FRAME_WAIT)
  // Đáy section cảnh 0 chạm đáy khung nhìn: q = 1.
  await page.evaluate(
    "(() => { const rect = document.querySelector('section[data-scene=\"0\"]').getBoundingClientRect(); window.scrollTo(0, rect.bottom + window.scrollY - window.innerHeight) })()",
  )
  await expect(page.locator('#bai')).toBeInViewport(FRAME_WAIT)
  await expect
    .poll(() =>
      scene(page, 0)
        .locator('[data-scene0-stage]')
        .evaluate((element) => parseFloat(element.style.getPropertyValue('--cl'))),
      FRAME_WAIT,
    )
    .toBeLessThan(1)
})

test('story 9.3: giảm chuyển động thì không tải chunk three', async ({ page }) => {
  const requests: string[] = []
  page.on('request', (request) => requests.push(request.url()))
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/', { waitUntil: 'load' })
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'no-stage', LOAD_WAIT)
  // Chờ mạng yên (mọi chunk lazy đã được hỏi nếu có), thay cho chờ một khoảng cố định.
  await page.waitForLoadState('networkidle')
  expect(requests.filter((url) => THREE_CHUNK.test(url)), 'không tải three').toEqual([])
  await expect(page.locator('canvas')).toHaveCount(0)
})

/** Cảnh 0 vẫn đọc được khi không có 3D: h1, hai nút hero, không canvas, không lỗi trang. */
async function expectScene0Readable(page: Page, pageErrors: Error[]) {
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.scene0.title)
  await expect(scene(page, 0).getByRole('link', { name: landing.scene0.primary })).toBeVisible()
  await expect(scene(page, 0).getByRole('link', { name: landing.scene0.secondary })).toBeVisible()
  await expect(scene(page, 0).locator('[data-scene0-pin]')).toHaveCount(1)
  await expect(scene(page, 0).locator('[data-scene0-pin] canvas')).toHaveCount(0)
  await expect(page.locator('canvas')).toHaveCount(0)
  await page.waitForLoadState('networkidle')
  expect(pageErrors, 'không có lỗi trang').toEqual([])
}

test('story 9.3: tạo renderer lỗi (WebGL2 trả null) thì hiện bản tĩnh, trang vẫn dùng được', async ({ page }) => {
  // Chỉ lệnh gọi của renderer (có tùy chọn powerPreference) bị trả null; lần kiểm chế độ
  // `getContext('webgl2')` không tùy chọn vẫn thấy WebGL, nên landing vẫn ở chế độ stage.
  await page.addInitScript(`
    const original = HTMLCanvasElement.prototype.getContext
    HTMLCanvasElement.prototype.getContext = function (type, options) {
      if (type === 'webgl2' && options && options.powerPreference === 'high-performance') return null
      return original.call(this, type, options)
    }
  `)
  const pageErrors: Error[] = []
  page.on('pageerror', (error) => pageErrors.push(error))
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await expectScene0Readable(page, pageErrors)
})

test('story 9.3: tải chunk renderer lỗi thì hiện bản tĩnh, trang vẫn dùng được', async ({ page }) => {
  await page.route(/landing-stage/, (route) => route.abort())
  const pageErrors: Error[] = []
  page.on('pageerror', (error) => pageErrors.push(error))
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await expectScene0Readable(page, pageErrors)
})

/** Inset clip hiện tại của khung cảnh 0 (biến CSS trên [data-scene0-stage]). */
function clipVar(page: Page, name: '--ct' | '--cl') {
  return scene(page, 0)
    .locator('[data-scene0-stage]')
    .evaluate((element, variable) => parseFloat(element.style.getPropertyValue(variable)), name)
}

test('story 9.3: điện thoại 390×844, khung bắt đầu dưới hàng nút hero rồi nở tràn', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await expect(scene(page, 0).locator('canvas')).toHaveCount(1, FRAME_WAIT)
  // q = 0: mép trên khung (tọa độ canvas) = đáy hàng nút + 20 − nav 64px, tối đa 72% khung nhìn − nav.
  const actionsBottom = await page.locator('[data-hero-actions]').evaluate((element) => element.getBoundingClientRect().bottom)
  const expectedTop = Math.min(actionsBottom + 20, 844 * 0.72) - 64
  await expect.poll(() => clipVar(page, '--ct')).toBeGreaterThan(expectedTop - 2)
  await expect.poll(() => clipVar(page, '--ct')).toBeLessThan(expectedTop + 2)
  await expect.poll(() => clipVar(page, '--cl')).toBe(16)

  // Cuối section: tràn màn.
  await page.evaluate(
    "(() => { const rect = document.querySelector('section[data-scene=\"0\"]').getBoundingClientRect(); window.scrollTo(0, rect.bottom + window.scrollY - window.innerHeight) })()",
  )
  await expect.poll(() => clipVar(page, '--ct'), FRAME_WAIT).toBe(0)
  await expect.poll(() => clipVar(page, '--cl'), FRAME_WAIT).toBeLessThan(0.5)
})

test('story 9.3: nút hero "Truy cập hệ thống" tới Vào hệ thống và gắn ảnh nền', async ({ page }) => {
  await page.addInitScript(NEVER_INTERSECTING)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await scene(page, 0).getByRole('link', { name: landing.scene0.primary }).click()
  await expect(page.locator('#dang-nhap')).toBeInViewport()
  await expect(page.locator('#dang-nhap img[data-entry-background]')).toHaveAttribute('src', /cta-port/, { timeout: 1000 })
})

test('story 9.3: nút hero phụ tới cảnh 1, cảnh 1 hết inert và focus tiêu đề', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await scene(page, 0).getByRole('link', { name: landing.scene0.secondary }).click()
  await expect(scene(page, 1)).not.toHaveAttribute('inert')
  await expect(page.getByRole('heading', { name: landing.scene1.title })).toBeFocused()
})

test('story 9.3: bật giảm chuyển động khi đang xem thì gỡ renderer', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(scene(page, 0).locator('canvas')).toHaveCount(1, FRAME_WAIT)
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'no-stage', FRAME_WAIT)
  await expect(page.locator('canvas')).toHaveCount(0)
  await expect(page.locator('[data-scene0-pin]')).toHaveCount(0)
})

test('điện thoại: sân khấu không có ảnh, ảnh cảng không bị tải trước', async ({ page }) => {
  // Chỉ đếm lần tải ảnh thật: ở Vite dev, `import ảnh from '….jpg'` sinh request module
  // `cta-port.jpg?import` (chỉ trả đường dẫn), không phải tải ảnh.
  const requests: string[] = []
  page.on('request', (request) => {
    if (request.resourceType() === 'image') requests.push(request.url())
  })
  await page.addInitScript(NEVER_INTERSECTING)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await expect(page.locator('[data-scene0-pin] img, [data-ha-pin] img')).toHaveCount(0)
  await page.waitForTimeout(1000)
  // Ảnh cảng chỉ được tải bởi ảnh nền khối Vào hệ thống, sau khi ảnh nền đã gắn `src` theo luật (ở đây là
  // hẹn giờ 2,5 giây sau load: WebGL phần mềm chặn luồng chính vài giây khi dựng sân khấu, nên hẹn giờ có
  // thể tới trước bước này). Không có ảnh cảng nào khác trong trang.
  await expect(page.locator('img[src*="cta-port"]:not([data-entry-background])')).toHaveCount(0)
  const background = await page.locator('#dang-nhap img[data-entry-background]').getAttribute('src')
  expect(
    requests.filter((url) => /cta-port/.test(url)),
    'chỉ ảnh nền đã gắn src mới tải ảnh cảng',
  ).toHaveLength(background === null ? 0 : 1)
})

/** Cuộn tới tiến độ Q (0..1) của khối cảnh 4–7: Q = (scrollY − mốc dính) / (cao khối − cao pin),
 *  mốc dính = đỉnh khối − top của pin (nav dính). */
async function scrollHaTo(page: Page, Q: number) {
  // Biểu thức chuỗi: tsconfig của e2e không có lib DOM.
  await page.evaluate(`(() => {
    const block = document.querySelector('[data-ha-block]')
    const pin = document.querySelector('[data-ha-pin]')
    const nav = parseFloat(getComputedStyle(pin).top) || 0
    const top = block.getBoundingClientRect().top + window.scrollY
    window.scrollTo(0, top - nav + ${Q} * (block.offsetHeight - pin.offsetHeight))
  })()`)
}

test('story 9.4: cuộn qua cảnh 4–7 chỉ có một canvas, nằm trong pin 4–7; thẻ đúng theo phần tư', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await expect(page.locator('[data-scene0-pin] canvas')).toHaveCount(1, FRAME_WAIT)

  // Giữa mỗi phần tư: đúng một canvas trong trang, nằm trong pin 4–7; thẻ của cảnh đó hiện, section
  // của cảnh đó hết inert.
  for (const [index, Q] of [
    [4, 0.125],
    [5, 0.375],
    [6, 0.625],
    [7, 0.875],
  ] as const) {
    await scrollHaTo(page, Q)
    await expect(page.locator('canvas'), `cảnh ${index}`).toHaveCount(1, FRAME_WAIT)
    await expect(page.locator('[data-ha-pin] canvas'), `cảnh ${index}`).toHaveCount(1, FRAME_WAIT)
    await expect(page.locator('[data-ha-pin] canvas')).toHaveAttribute('aria-hidden', 'true')
    // Thẻ đổi theo Q đã làm mượt của renderer: cần vài khung 3D.
    await expect(page.locator(`[data-ha-card="${index}"][data-on]`)).toHaveCount(1, FRAME_WAIT)
    await expect(page.locator('[data-ha-card][data-on]')).toHaveCount(1, FRAME_WAIT)
    await expect(scene(page, index)).not.toHaveAttribute('inert', FRAME_WAIT)
    // Thẻ nằm trong section của chính cảnh đó (inert đúng theo section).
    await expect(scene(page, index).locator(`[data-ha-card="${index}"]`)).toHaveCount(1)
  }

  // Cuộn về đầu trang: canvas về pin cảnh 0, pin 4–7 không còn canvas.
  await page.evaluate('window.scrollTo(0, 0)')
  await expect(page.locator('canvas')).toHaveCount(1, FRAME_WAIT)
  await expect(page.locator('[data-scene0-pin] canvas')).toHaveCount(1, FRAME_WAIT)
  await expect(page.locator('[data-ha-pin] canvas')).toHaveCount(0, FRAME_WAIT)
})

test('story 9.4: neo #ha-bai, #ha-bai-2, #ha-bai-3, #nhat-ky theo thứ tự DOM 4→7', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  const ids = await page
    .locator('[data-ha-block] section[data-scene]')
    .evaluateAll((sections) => sections.map((section) => section.id))
  expect(ids).toEqual(['ha-bai', 'ha-bai-2', 'ha-bai-3', 'nhat-ky'])
})

test('story 9.4: giảm chuyển động có 5 ảnh khung cuối, không canvas, không tải three', async ({ page }) => {
  const requests: string[] = []
  page.on('request', (request) => requests.push(request.url()))
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/', { waitUntil: 'load' })
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'no-stage', LOAD_WAIT)
  const frames = page.locator('img[data-final-frame]')
  await expect(frames).toHaveCount(5)
  expect(await frames.evaluateAll((images) => images.map((image) => image.getAttribute('data-final-frame')))).toEqual([
    '0',
    '4',
    '5',
    '6',
    '7',
  ])
  await expect(frames.first()).toHaveAttribute('width', '1440')
  await expect(frames.first()).toHaveAttribute('height', '900')
  await page.waitForLoadState('networkidle')
  expect(requests.filter((url) => THREE_CHUNK.test(url)), 'không tải three').toEqual([])
  await expect(page.locator('canvas')).toHaveCount(0)
})

test('story 9.4: tải chunk renderer lỗi thì thẻ cảnh 4–7 vẫn đổi và pin 4–7 hiện ảnh khung cuối', async ({ page }) => {
  await page.route(/landing-stage/, (route) => route.abort())
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await scrollHaTo(page, 0.625)
  await expect(page.locator('[data-ha-card="6"][data-on]')).toHaveCount(1)
  await expect(page.locator('[data-ha-pin] img')).toHaveAttribute('src', /final-6/)
  await expect(page.locator('canvas')).toHaveCount(0)
})

test('story 9.4: mất context WebGL khi đang ở cảnh 4–7 thì gỡ canvas, pin 4–7 hiện ảnh khung cuối', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await scrollHaTo(page, 0.375)
  await expect(page.locator('[data-ha-pin] canvas')).toHaveCount(1)
  // Biểu thức chuỗi: tsconfig của e2e không có lib DOM.
  await page.evaluate(
    "document.querySelector('[data-ha-pin] canvas').getContext('webgl2').getExtension('WEBGL_lose_context').loseContext()",
  )
  await expect(page.locator('canvas')).toHaveCount(0)
  await expect(page.locator('[data-ha-pin] img')).toHaveCount(1)
})

test('story 9.4: điện thoại 390×844, cảnh 7 vẫn đọc được đủ 10 dòng nhật ký và thân thẻ cảnh 4–7', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await scrollHaTo(page, 0.875)
  await expect(page.getByRole('list', { name: landing.scene7.logLabel }).getByRole('listitem')).toHaveCount(10)
  for (const [index, body] of [
    [4, landing.scene4.body],
    [5, landing.scene5.body],
    [6, landing.scene6.body],
    [7, landing.scene7.body],
  ] as const) {
    await expect(page.locator(`[data-ha-card="${index}"]`).getByText(body, { exact: true })).toBeAttached()
  }
})

/* ---------- story 9.2: cảnh 1–3, thiết bị mô phỏng ---------- */

/** Cuộn tới tiến độ F (0..1) của khối cảnh 1–3: F = (scrollY − mốc dính) / (cao khối − cao pin),
 *  mốc dính = đỉnh khối − top của pin (nav dính). */
async function scrollFlowTo(page: Page, F: number) {
  // Biểu thức chuỗi: tsconfig của e2e không có lib DOM.
  await page.evaluate(`(() => {
    const block = document.querySelector('[data-flow-block]')
    const pin = document.querySelector('[data-flow-pin]')
    const nav = parseFloat(getComputedStyle(pin).top) || 0
    const top = block.getBoundingClientRect().top + window.scrollY
    window.scrollTo(0, top - nav + ${F} * (block.offsetHeight - pin.offsetHeight))
  })()`)
}

const device = (page: Page, index: 1 | 2 | 3) => page.locator(`figure[data-device="${index}"]`)

test('story 9.2: cảnh 1, bấm "Sai chữ số kiểm tra" thì status đọc lỗi và aria-pressed đổi', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await scrollFlowTo(page, 0.17)
  await expect(scene(page, 1)).not.toHaveAttribute('inert')
  const laptop = device(page, 1)
  await expect(laptop).toHaveAttribute('data-on', 'true')
  await expect(laptop.locator('figcaption')).toHaveCount(1)
  await expect(laptop.locator('[aria-hidden="true"]').first()).toBeAttached()

  const group = laptop.getByRole('group', { name: landing.scene1.device.scenariosLabel })
  const ok = group.getByRole('button', { name: landing.scene1.device.scenarios.ok })
  const err = group.getByRole('button', { name: landing.scene1.device.scenarios.err })
  await expect(ok).toHaveAttribute('aria-pressed', 'true')
  await err.click()
  await expect(err).toHaveAttribute('aria-pressed', 'true')
  await expect(ok).toHaveAttribute('aria-pressed', 'false')
  await expect(laptop.getByRole('status')).toHaveText('Sai chữ số kiểm tra: TCXU 075954 8, chưa gửi được')
})

test('story 9.2: cảnh 2, ba tình huống ở GATE', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await scrollFlowTo(page, 0.5)
  await expect(scene(page, 2)).not.toHaveAttribute('inert')
  const gate = device(page, 2)
  await expect(gate).toHaveAttribute('data-on', 'true')
  const group = gate.getByRole('group', { name: landing.scene2.device.scenariosLabel })
  for (const key of ['seal', 'after', 'ok'] as const) {
    const button = group.getByRole('button', { name: landing.scene2.device.scenarios[key] })
    await button.click()
    await expect(button).toHaveAttribute('aria-pressed', 'true')
    await expect(gate.getByRole('status')).toHaveText(landing.scene2.device.status[key])
    await expect(gate.locator('[data-gate-state]')).toHaveAttribute('data-gate-state', key)
  }
  await group.getByRole('button', { name: landing.scene2.device.scenarios.after }).click()
  await expect(gate.getByRole('status')).toContainText('F5 – bay 31')
})

test('story 9.2: cảnh 3 quét theo cuộn, cuối khối đếm 1 ô F5-31-2-3; Reefer đếm 0', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  const sweep = device(page, 3)

  // Đầu cảnh 3 (F = 0,7): lượt quét 1, đếm số ô còn trống.
  await scrollFlowTo(page, 0.7)
  await expect(scene(page, 3)).not.toHaveAttribute('inert')
  await expect(sweep).toHaveAttribute('data-sweep-stage', '1')
  await expect(sweep.locator('[data-sweep-count]')).toHaveText('318')

  // Cuối khối: lượt cuối, 1 ô MIP chọn, F5-31-2-3.
  await scrollFlowTo(page, 0.99)
  await expect(sweep).toHaveAttribute('data-sweep-stage', '9')
  await expect(sweep.locator('[data-sweep-count]')).toHaveText('1')
  await expect(sweep.locator('[data-sweep-slot]')).toHaveText('F5-31-2-3')
  await expect(sweep.getByRole('status')).toContainText("Hàng khô 20': 1 ô MIP chọn, F5-31-2-3")

  const types = sweep.getByRole('group', { name: landing.scene3.device.typesLabel })
  await types.getByRole('button', { name: landing.scene3.device.types.rf }).click()
  await expect(types.getByRole('button', { name: landing.scene3.device.types.rf })).toHaveAttribute('aria-pressed', 'true')
  await expect(sweep.locator('[data-sweep-count]')).toHaveText('0')
  await expect(sweep.locator('[data-sweep-unit]')).toHaveText(landing.scene3.device.units.rf)
  // Máy tính: không có nút "Quét lại".
  await expect(sweep.getByRole('button', { name: landing.scene3.device.replay })).toHaveCount(0)
})

test('story 9.2: nút bước cuộn tới cảnh đó, section đó hết inert, dòng đếm theo', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  // F = 0,1 (vẫn cảnh 1): đã qua hẳn cảnh 0. Ở F = 0,02 còn một dải cảnh 0 trong khung nhìn, renderer vẽ
  // cảnh 0 tới khi q làm mượt hội tụ (khoảng 30 giây với WebGL phần mềm) và cú bấm phải chờ theo.
  await scrollFlowTo(page, 0.1)
  await expect(scene(page, 1)).not.toHaveAttribute('inert')
  const steps = page.locator('[data-flow-pin]').getByRole('group', { name: landing.flow.stepsLabel })
  const third = steps.getByRole('button', { name: landing.scene3.step, exact: true })
  await third.click()
  // Cuộn mượt: chờ tới nơi (WebGL phần mềm làm khung hình chậm).
  await expect(scene(page, 3)).not.toHaveAttribute('inert', { timeout: 15_000 })
  await expect(scene(page, 1)).toHaveAttribute('inert', '')
  await expect(third).toHaveAttribute('aria-pressed', 'true')
  await expect(page.locator('[data-flow-count]')).toHaveText(landing.flow.count.replace('{{n}}', '3'))
  await expect(page.locator('[data-flow-pin]')).not.toHaveAttribute('aria-hidden')

  const second = steps.getByRole('button', { name: landing.scene2.step, exact: true })
  await second.click()
  await expect(scene(page, 2)).not.toHaveAttribute('inert', { timeout: 15_000 })
  await expect(device(page, 2)).toHaveAttribute('data-on', 'true')
  await expect(page.locator('figure[data-device][data-on]')).toHaveCount(1)
})

test('story 9.2: điện thoại 390×844, thiết bị dưới chữ, cảnh 3 tự quét và có "Quét lại"', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.locator('[data-stage-mode]')).toHaveAttribute('data-stage-mode', 'stage', LOAD_WAIT)
  await expect(page.locator('[data-flow-pin]')).toHaveCount(0)
  for (const index of [1, 2, 3] as const) {
    await expect(scene(page, index).locator(`figure[data-device="${index}"] figcaption`)).toHaveCount(1)
  }
  const sweep = device(page, 3)
  await sweep.locator('svg[data-sweep-strip]').scrollIntoViewIfNeeded()
  const replay = sweep.getByRole('button', { name: landing.scene3.device.replay })
  await expect(replay).toBeVisible()
  // 9 lượt × 600ms.
  await expect(sweep.locator('[data-sweep-count]')).toHaveText('1', { timeout: 10_000 })
  await expect(sweep.locator('[data-sweep-slot]')).toHaveText('F5-31-2-3')
  await replay.click()
  await expect(sweep).toHaveAttribute('data-sweep-stage', /^[0-8]$/)
  await expect(sweep.locator('[data-sweep-count]')).toHaveText('1', { timeout: 10_000 })
  expect(await horizontalOverflow(page)).toBeLessThanOrEqual(0)
})
