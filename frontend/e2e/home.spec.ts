import { readFileSync } from 'node:fs'

import { expect, test } from '@playwright/test'

// I/O Matrix story 1.1, dòng "Trang khởi đầu".
// Chữ mong đợi đọc từ chính file dịch, để test không chép chuỗi tiếng Việt.
const common = JSON.parse(
  readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8'),
) as {
  home: { heading: string; error: string; reload: string }
  notFound: { heading: string }
}

const ISO_WITH_OFFSET = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$/

// Tính độc lập trong test (không import src/lib/format.ts), cùng tùy chọn với app.
const expectedFormatter = new Intl.DateTimeFormat('vi-VN', {
  timeZone: 'Asia/Ho_Chi_Minh',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
})

test('hiện giờ máy chủ theo giờ Việt Nam', async ({ page }) => {
  await page.goto('/')

  await expect(page.locator('html')).toHaveAttribute('lang', 'vi')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.home.heading)

  const time = page.locator('main time')
  await expect(time).toBeVisible()

  const dateTime = await time.getAttribute('datetime')
  expect(dateTime).toMatch(ISO_WITH_OFFSET)
  await expect(time).toHaveText(expectedFormatter.format(new Date(dateTime!)))
})

test('giờ hiển thị lấy từ máy chủ, không từ đồng hồ trình duyệt', async ({ page }) => {
  const serverNow = '2026-01-01T00:00:00Z'
  await page.route('**/api/meta', (route) =>
    route.fulfill({
      json: {
        server_now: serverNow,
        session_idle_timeout_seconds: 1800,
        session_expiry_warning_seconds: 120,
      },
    }),
  )
  await page.goto('/')

  const time = page.locator('main time')
  await expect(time).toHaveAttribute('datetime', serverNow)
  await expect(time).toHaveText(expectedFormatter.format(new Date(serverNow)))
})

test('máy chủ không phản hồi thì hiện dòng lỗi tiếng Việt, không trắng trang', async ({
  page,
}) => {
  await page.route('**/api/meta', (route) => route.abort())
  await page.goto('/')

  const alert = page.getByRole('alert')
  await expect(alert).toBeVisible()
  await expect(alert).toHaveText(common.home.error)

  await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.home.heading)
  await expect(page.locator('main time')).toHaveCount(0)

  // Máy chủ trả lời lại: bấm tải lại thì giờ hiện ra và dòng lỗi biến mất.
  await page.unroute('**/api/meta')
  await page.getByRole('button', { name: common.home.reload }).click()
  await expect(page.locator('main time')).toBeVisible()
  await expect(alert).toHaveCount(0)
})

test('đường dẫn không có hiện màn "không có trang" tiếng Việt', async ({ page }) => {
  await page.goto('/khong-co-trang')

  await expect(page.locator('html')).toHaveAttribute('lang', 'vi')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.notFound.heading)
})
