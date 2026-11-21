import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

// login.spec.ts có vài lần đăng nhập sai, cùng một IP (container frontend). Máy chủ chặn
// khi có 10 lần sai mỗi phút theo IP (NFR-15), nên chạy lại ngay sau một lần chạy sẽ bị
// chặn oan. afterAll ghi giờ kết thúc; beforeAll của lần chạy sau chờ cho đủ một phút.
// File nằm trong node_modules (named volume) nên còn qua `dc run --rm e2e`.
const MARKER = new URL('../node_modules/.cache/mis-e2e/last-run.json', import.meta.url)
const IP_WINDOW_MS = 61_000
// Mỗi worker chạy beforeAll/afterAll riêng: bỏ qua mốc do chính lần chạy này ghi.
// playwright.config.ts đặt biến này một lần ở tiến trình chính; worker thừa hưởng.
const RUN_ID = process.env.MIS_E2E_RUN_ID ?? ''

export const LOGIN_FAILURE_WAIT_TIMEOUT_MS = IP_WINDOW_MS + 30_000

export function recordRunEnd(): void {
  mkdirSync(dirname(fileURLToPath(MARKER)), { recursive: true })
  writeFileSync(MARKER, JSON.stringify({ runId: RUN_ID, endedAt: Date.now() }))
}

export async function waitForLoginFailureWindow(): Promise<void> {
  let marker: { runId?: string; endedAt?: number }
  try {
    marker = JSON.parse(readFileSync(MARKER, 'utf8')) as typeof marker
  } catch {
    return
  }
  if (marker.runId === RUN_ID || typeof marker.endedAt !== 'number') return
  // Mốc ghi sai giờ (ở tương lai) cũng chỉ chờ tối đa một cửa sổ.
  const waitMs = Math.min(marker.endedAt + IP_WINDOW_MS - Date.now(), IP_WINDOW_MS)
  if (!Number.isFinite(waitMs) || waitMs <= 0) return
  console.log(
    `Chờ ${Math.ceil(waitMs / 1000)} giây cho các lần đăng nhập sai của lần chạy trước hết hạn (10 lần mỗi phút theo IP).`,
  )
  await new Promise((resolve) => setTimeout(resolve, waitMs))
}
