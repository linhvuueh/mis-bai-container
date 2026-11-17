import type { FullConfig } from '@playwright/test'

const TIMEOUT_MS = 120_000

// Chờ Vite (frontend) và API qua proxy (django) sẵn sàng, để chạy được ngay sau `up`.
export default async function globalSetup(config: FullConfig) {
  const baseURL = config.projects[0]?.use.baseURL ?? 'http://localhost:5173'
  const urls = [baseURL, new URL('/api/meta', baseURL).toString()]
  const deadline = Date.now() + TIMEOUT_MS

  for (const url of urls) {
    while (!(await isOk(url))) {
      if (Date.now() > deadline) {
        throw new Error(`Không gọi được ${url} sau ${TIMEOUT_MS / 1000} giây. Stack local đã chạy chưa?`)
      }
      await new Promise((resolve) => setTimeout(resolve, 1000))
    }
  }
}

async function isOk(url: string): Promise<boolean> {
  try {
    return (await fetch(url, { signal: AbortSignal.timeout(5000) })).ok
  } catch {
    return false
  }
}
