import { useEffect } from 'react'

// Giữ màn hình sáng ở màn hiện trường (story 4.6 phần A; UX-DR32): Screen Wake Lock API. Cabin R1 bật khi
// Lái RTG đã có phân công trong ca.
//
// - Xin khóa (`navigator.wakeLock.request('screen')`) khi trang đang hiện. Trình duyệt tự nhả khóa khi tab
//   ẩn; hiện lại (`visibilitychange` → `visible`) thì xin lại.
// - Nhả khi unmount hoặc `enabled` thành false.
// - Trình duyệt không hỗ trợ (trang không an toàn, trình duyệt cũ) hoặc từ chối (pin yếu, chính sách):
//   bỏ qua lặng lẽ, không hiện gì.

export function useWakeLock(enabled: boolean): void {
  useEffect(() => {
    if (!enabled) return
    // Kiểu DOM coi `wakeLock` luôn có; thực tế thiếu ở trang HTTP và trình duyệt cũ.
    const api = (navigator as Partial<Navigator>).wakeLock
    if (!api || typeof api.request !== 'function') return

    let sentinel: WakeLockSentinel | null = null
    let requesting = false
    let stopped = false

    async function acquire() {
      if (stopped || requesting || document.visibilityState !== 'visible') return
      if (sentinel !== null && !sentinel.released) return
      requesting = true
      try {
        const lock = await api!.request('screen')
        if (stopped) {
          void lock.release().catch(() => {})
          return
        }
        sentinel = lock
      } catch {
        // Từ chối hoặc không hỗ trợ: bỏ qua.
      } finally {
        requesting = false
      }
    }

    function onVisibilityChange() {
      if (document.visibilityState === 'visible') void acquire()
    }

    void acquire()
    document.addEventListener('visibilitychange', onVisibilityChange)
    return () => {
      stopped = true
      document.removeEventListener('visibilitychange', onVisibilityChange)
      if (sentinel !== null && !sentinel.released) void sentinel.release().catch(() => {})
      sentinel = null
    }
  }, [enabled])
}
