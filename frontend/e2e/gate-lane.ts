import { expect, type BrowserContext } from '@playwright/test'

import { LANE_PICKER_PATH } from '../src/features/gate-lane/rules.ts'

// Làn cổng của GATE trong e2e (story 5.1 phần B). GATE trên điện thoại (< 1024px) chưa chọn làn bị
// chuyển về /chon-lan; làn lưu trong session ở máy chủ (story 5.1 phần A), nên mỗi lần đăng nhập GATE là
// một session chưa có làn. Các spec gọi `selectGateLane` ngay sau khi đăng nhập GATE (ở mọi độ rộng),
// trước khi lưu cookie: phiên đã lưu mang sẵn làn, mở ở khung hẹp thì vào thẳng màn như trước.
//
// Chọn làn chỉ ghi session (một dòng `django_session`), không ghi bảng nghiệp vụ, không ghi nhật ký.
// `scripts/check.sh e2e` chạy `seed_lanes` trước Playwright nên 8 làn IN-1…IN-4, OUT-1…OUT-4 luôn có.

/** Trang chọn làn (hằng số của app, src/features/gate-lane/rules.ts). */
export { LANE_PICKER_PATH }

/** Làn e2e chọn sẵn và tên hiển thị máy chủ trả (dòng đầu header hiện trường của GATE). */
export const E2E_GATE_LANE = { code: 'IN-1', label: 'Làn IN 1' } as const

/** Chọn làn cho phiên của `context` qua POST /api/gate/lane (kèm CSRF), như bấm "Bắt đầu trực". */
export async function selectGateLane(context: BrowserContext, code: string = E2E_GATE_LANE.code): Promise<void> {
  const token = (await context.cookies()).find((cookie) => cookie.name === 'csrftoken')?.value
  expect(token, 'cookie csrftoken').toBeTruthy()
  const response = await context.request.post('/api/gate/lane', {
    data: { lane_code: code },
    headers: { 'X-CSRFToken': token! },
  })
  expect(response.status(), `chọn làn ${code}: ${await response.text()}`).toBe(200)
}
