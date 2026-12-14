import { readFileSync } from 'node:fs'

import type { Page } from '@playwright/test'

// Dùng chung cho landing.spec.ts và landing-stage.spec.ts (story 9.1).
// I/O Matrix và Acceptance Criteria story 9.1: landing C1 (nav, footer, neo, `inert` theo cảnh,
// danh sách bước, bản tĩnh khi giảm chuyển động, hai lối vào C2, ảnh nền tải trễ, không cuộn ngang,
// không tải `three`) và link "Về trang giới thiệu" trên C2. Không đăng nhập, không ghi dữ liệu.
// Chữ mong đợi đọc từ file dịch, để test không chép chuỗi tiếng Việt.

export const common = JSON.parse(readFileSync(new URL('../src/i18n/vi/common.json', import.meta.url), 'utf8')) as {
  app: { name: string; documentTitle: string }
  skipToContent: string
  backToLanding: string
  form: { required: string }
  login: {
    entry: Record<'noi-bo' | 'khach-hang', { heading: string }>
    username: string
    password: string
    submit: string
  }
}
export const landing = JSON.parse(readFileSync(new URL('../src/i18n/vi/landing.json', import.meta.url), 'utf8')) as {
  nav: {
    label: string
    footerLabel: string
    bai: string
    quyTrinh: string
    nhatKy: string
    login: string
  }
  steps: { label: string }
  scene0: { title: string; primary: string; secondary: string }
  flow: { count: string; stepsLabel: string }
  scene1: {
    title: string
    step: string
    device: {
      scenariosLabel: string
      scenarios: Record<'ok' | 'err', string>
      status: Record<'ok' | 'err', string>
    }
  }
  scene2: {
    step: string
    device: {
      scenariosLabel: string
      scenarios: Record<'ok' | 'seal' | 'after', string>
      status: Record<'ok' | 'seal' | 'after', string>
    }
  }
  scene3: {
    title: string
    step: string
    device: { typesLabel: string; types: Record<'gp' | 'rf' | 'dg', string>; replay: string; units: Record<string, string> }
  }
  scene4: { body: string; cabin: { completed: string } }
  scene5: { body: string }
  scene6: { body: string; plan: { approved: string } }
  scene7: { step: string; title: string; body: string; logLabel: string }
  entry: { customer: { action: string }; staff: { action: string } }
  footer: { policy: string; supportLabel: string; supportFallback: string; assumed: string; copyright: string }
  policy: {
    pageTitle: string
    title: string
    retention: { visit: string; visitNoNumber: string; photo: string; photoNoNumber: string }
    requests: { phone: string; email: string }
  }
}

export const SCENE_IDS = ['ix', 'quy-trinh', 'quy-trinh-2', 'quy-trinh-3', 'ha-bai', 'ha-bai-2', 'ha-bai-3', 'nhat-ky']

export function scene(page: Page, index: number) {
  return page.locator(`section[data-scene="${index}"]`)
}

export async function horizontalOverflow(page: Page) {
  return page.evaluate<number>('document.documentElement.scrollWidth - document.documentElement.clientWidth')
}

/** Thay IntersectionObserver bằng bản không bao giờ báo giao nhau: chỉ còn hai điều kiện tải ảnh nền
 *  (2,5 giây sau load, nút "Truy cập hệ thống"). */
export const NEVER_INTERSECTING = `
  window.IntersectionObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
    takeRecords() { return [] }
  }
`
