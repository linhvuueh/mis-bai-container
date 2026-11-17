import { defineConfig, devices } from '@playwright/test'

// Test e2e chạy trong image mcr.microsoft.com/playwright:v1.65.1-noble (dịch vụ `e2e`
// của docker-compose.local.yml), dùng chung mạng với `frontend` nên gọi Vite qua
// http://localhost:5173 (giữ Host `localhost`). Cần stack local đang chạy.
export default defineConfig({
  testDir: './e2e',
  globalSetup: './e2e/global-setup.ts',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: 'list',
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://localhost:5173',
    // Trình duyệt để múi UTC: giờ hiển thị đúng Asia/Ho_Chi_Minh chứng tỏ app tự đổi múi.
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
