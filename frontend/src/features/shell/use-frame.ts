import type { Role } from '@/client'
import { frameFor, WIDE_QUERY, type Frame } from '@/features/shell/frame'
import { useMediaQuery } from '@/lib/media-query'

// Khung của màn theo vai trò và độ rộng cửa sổ (luật ở src/features/shell/frame.ts). AppShell (header
// và heartbeat phiên), màn đầu và G1 đọc khung qua `useFrame`; X1 gọi `useWide` rồi `frameFor` (vì
// `me` có thể null, hook phải gọi trước mọi nhánh). Cùng một nguồn độ rộng (`useMediaQuery`,
// src/lib/media-query.ts, dựng trên `useSyncExternalStore`) nên cùng một lần vẽ đều thấy cùng một
// khung. Đổi cỡ cửa sổ qua mốc 1024px thì khung đổi ngay; màn tự giữ cây phần tử ổn định để state của
// nó (vd. ô lý do đang gõ) còn nguyên (G1: FieldActions `inline`).

/** Cửa sổ rộng từ 1024px. */
export function useWide(): boolean {
  return useMediaQuery(WIDE_QUERY)
}

/** Cửa sổ rộng từ 1024px ngay lúc gọi, ngoài React (vd. `beforeLoad`, lúc chuyển tới màn đầu sau
 *  đăng nhập: src/features/shell/after-login.ts). */
export function isWideNow(): boolean {
  return window.matchMedia(WIDE_QUERY).matches
}

/** Khung của vai trò ở độ rộng cửa sổ hiện tại. */
export function useFrame(role: Role): Frame {
  return frameFor(role, useWide())
}
