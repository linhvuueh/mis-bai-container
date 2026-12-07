import { readFileSync } from 'node:fs'

import { expect, test } from '@playwright/test'

// I/O Matrix story 9.1, dòng "Khách mở /": trang gốc chưa đăng nhập hiện landing, không chuyển
// tới C2 (chi tiết landing ở e2e/landing.spec.ts); X1 "không tìm thấy" khi chưa đăng nhập (story
// 1.4; bản đã đăng nhập ở e2e/shell.spec.ts). Chữ mong đợi đọc từ chính file dịch, để test không
// chép chuỗi tiếng Việt.
const common = JSON.parse(
  readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8'),
) as {
  x1: { notFound: { heading: string; hint: string }; toLogin: string }
}
const landing = JSON.parse(
  readFileSync(new URL('../src/i18n/vi/landing.json', import.meta.url), 'utf8'),
) as { scene0: { title: string } }

test('trang gốc chưa đăng nhập hiện landing', async ({ page }) => {
  await page.goto('/')

  await expect(page).toHaveURL(/\/$/)
  await expect(page.locator('html')).toHaveAttribute('lang', 'vi')
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(landing.scene0.title)
})

test('đường dẫn không có hiện X1 "không tìm thấy", chưa đăng nhập thì link về C2', async ({
  page,
}) => {
  await page.goto('/khong-co-trang')

  await expect(page.locator('html')).toHaveAttribute('lang', 'vi')
  const heading = page.getByRole('heading', { level: 1 })
  await expect(heading).toHaveText(common.x1.notFound.heading)
  await expect(heading).toBeFocused()
  await expect(page.getByText(common.x1.notFound.hint, { exact: true })).toBeVisible()
  await expect(page.getByText('404')).toHaveCount(0)

  await page.getByRole('link', { name: common.x1.toLogin }).click()
  await expect(page).toHaveURL(/\/dang-nhap$/)
})
