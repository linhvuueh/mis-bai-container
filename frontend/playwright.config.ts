import { defineConfig, devices } from '@playwright/test'

// Test e2e chạy trong image mcr.microsoft.com/playwright:v1.65.1-noble (dịch vụ `e2e`
// của docker-compose.local.yml), dùng chung mạng với `frontend` nên gọi Vite qua
// http://localhost:5173 (giữ Host `localhost`). Cần stack local đang chạy.

// Mã của lần chạy, đặt một lần ở tiến trình chính; worker thừa hưởng biến môi trường
// (e2e/login-failure-window.ts dùng để phân biệt lần chạy này với lần trước).
process.env.MIS_E2E_RUN_ID ??= `${process.pid}-${Date.now()}`

export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  fullyParallel: true,
  // Ở máy local (thường đang chạy việc khác), mặc định 8 worker x khoảng 3 nhân mỗi trình
  // duyệt làm CPU bão hòa: các bước chờ 5 giây sau đăng nhập không kịp, test fail ngẫu nhiên.
  // Local chạy 3 worker; CI giữ mặc định của Playwright. Đổi bằng biến E2E_WORKERS nếu cần.
  workers: process.env.CI ? undefined : Number(process.env.E2E_WORKERS ?? 3),
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: 'list',
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://localhost:5173',
    // Trình duyệt để múi UTC, khác giờ Việt Nam: test nào kiểm giờ hiển thị sẽ bắt được
    // chỗ quên đổi sang Asia/Ho_Chi_Minh (e2e/nhat-ky.spec.ts kiểm giờ của nhật ký). Ngày lịch
    // (`formatCalendarDate`) được kiểm thêm ở múi khác UTC (timezoneId của context).
    timezoneId: 'UTC',
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
})
