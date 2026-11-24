// Làm nóng Vite trước khi chạy Playwright (scripts/check.sh, bước E2E 1/3).
//
// Vite dev biên dịch module lúc trình duyệt hỏi lần đầu. Ngay sau khi khởi động lại (hay sau
// khi bước `client` sinh lại src/client), 8 worker Playwright cùng tải hàng trăm module chưa
// biên dịch: chuyển trang sau đăng nhập vượt 5 giây và test fail ngẫu nhiên ở bước đăng nhập.
// Script này tải index.html, main.tsx và mọi file trong src/routes, rồi lần theo các import
// `/src/...` (mã đã biên dịch của Vite dùng đường dẫn tuyệt đối) tới khi hết, để mọi module
// được biên dịch sẵn. Chạy trong container frontend: node e2e/warm-vite.mjs
import { readdirSync } from 'node:fs'

const BASE = process.env.WARM_BASE_URL ?? 'http://localhost:5173'
const routes = readdirSync(new URL('../src/routes/', import.meta.url))
  .filter((name) => /\.(ts|tsx)$/.test(name))
  .map((name) => `/src/routes/${name}`)

const queue = ['/', '/src/main.tsx', ...routes]
const seen = new Set()
let failed = 0

// Import trong mã Vite trả về: from "/src/x.ts", import("/src/y.tsx?tsr-split=component")…
const IMPORT = /(?:from\s*|import\s*\(?\s*)["'](\/src\/[^"']+)["']/g

while (queue.length > 0) {
  const batch = queue.splice(0, 16).filter((path) => !seen.has(path))
  batch.forEach((path) => seen.add(path))
  await Promise.all(
    batch.map(async (path) => {
      try {
        const response = await fetch(`${BASE}${path}`)
        const text = await response.text()
        if (!response.ok) {
          failed += 1
          return
        }
        for (const match of text.matchAll(IMPORT)) {
          if (!seen.has(match[1])) queue.push(match[1])
        }
      } catch {
        failed += 1
      }
    }),
  )
}

console.log(`Đã làm nóng ${seen.size} module của Vite${failed ? `, ${failed} module lỗi` : ''}.`)
process.exit(failed > 0 ? 1 : 0)
