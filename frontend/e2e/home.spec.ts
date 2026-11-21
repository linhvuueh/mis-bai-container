import { readFileSync } from 'node:fs'

import { expect, test } from '@playwright/test'

// I/O Matrix story 1.2, dòng "/": trang gốc chuyển tới C2 (chưa có landing, Epic 9).
// Chữ mong đợi đọc từ chính file dịch, để test không chép chuỗi tiếng Việt.
const common = JSON.parse(
  readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8'),
) as {
  login: { entry: Record<'noi-bo', { heading: string }> }
  notFound: { heading: string }
}

test('trang gốc chuyển tới màn đăng nhập nội bộ', async ({ page }) => {
  await page.goto('/')

  await expect(page).toHaveURL(/\/dang-nhap$/)
  await expect(page.locator('html')).toHaveAttribute('lang', 'vi')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(
    common.login.entry['noi-bo'].heading,
  )
  // "Về trang chủ" ẩn cho tới khi có landing.
  await expect(page.getByRole('link', { name: 'Về trang chủ' })).toHaveCount(0)
})

test('đường dẫn không có hiện màn "không có trang" tiếng Việt', async ({ page }) => {
  await page.goto('/khong-co-trang')

  await expect(page.locator('html')).toHaveAttribute('lang', 'vi')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(common.notFound.heading)
})
