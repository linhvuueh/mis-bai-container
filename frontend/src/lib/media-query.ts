import { useCallback, useSyncExternalStore } from 'react'

// Một media query của CSS đọc trong React (`matchMedia`), cập nhật khi cửa sổ đổi cỡ. Dùng khi màn
// phải đổi cấu trúc phần tử theo độ rộng, không chỉ đổi lớp CSS (vd. K3: bảng từ 640px, danh sách
// thẻ khi hẹp hơn). Khung của màn theo vai trò (mốc 1024px) cũng đọc qua đây:
// src/features/shell/use-frame.ts `useWide`.

/** Mốc `sm` của Tailwind (640px): từ đây K3 hiện bảng, hẹp hơn là danh sách thẻ. */
export const SM_QUERY = '(min-width: 640px)'

export function useMediaQuery(query: string): boolean {
  const subscribe = useCallback(
    (listener: () => void) => {
      const media = window.matchMedia(query)
      media.addEventListener('change', listener)
      return () => media.removeEventListener('change', listener)
    },
    [query],
  )
  return useSyncExternalStore(subscribe, () => window.matchMedia(query).matches)
}
