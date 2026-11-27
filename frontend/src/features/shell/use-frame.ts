import { useSyncExternalStore } from 'react'

import type { Role } from '@/client'
import { frameFor, WIDE_QUERY, type Frame } from '@/features/shell/frame'

// Khung của màn theo vai trò và độ rộng cửa sổ (luật ở src/features/shell/frame.ts). AppShell (header
// và heartbeat phiên), màn đầu và G1 đọc khung qua `useFrame`; X1 gọi `useWide` rồi `frameFor` (vì
// `me` có thể null, hook phải gọi trước mọi nhánh). Cùng một nguồn độ rộng (`useSyncExternalStore`) nên
// cùng một lần vẽ đều thấy cùng một khung. Đổi cỡ cửa sổ qua mốc 1024px thì khung đổi ngay; màn tự giữ
// cây phần tử ổn định để state của nó (vd. ô lý do đang gõ) còn nguyên (G1: FieldActions `inline`).

const wideMedia = window.matchMedia(WIDE_QUERY)

function subscribe(listener: () => void) {
  wideMedia.addEventListener('change', listener)
  return () => wideMedia.removeEventListener('change', listener)
}

function isWide(): boolean {
  return wideMedia.matches
}

/** Cửa sổ rộng từ 1024px. */
export function useWide(): boolean {
  return useSyncExternalStore(subscribe, isWide)
}

/** Khung của vai trò ở độ rộng cửa sổ hiện tại. */
export function useFrame(role: Role): Frame {
  return frameFor(role, useWide())
}
