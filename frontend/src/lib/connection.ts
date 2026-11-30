import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'

import { dismissReconnected, INITIAL_CONNECTION, nextConnection, type ConnectionState } from '@/lib/connection-state'

// Trạng thái kết nối của màn hiện trường (story 4.6 phần A; UX-DR32, AD-27, NFR-03): cabin R1 dùng để
// hiện "Mất kết nối, đang thử lại", khóa bộ gửi hành động (`useAction(…, { locked })`) và báo "Đã kết
// nối lại".
//
// - Mất kết nối (`lost`) khi trình duyệt báo offline (`navigator.onLine`, sự kiện `online`/`offline`)
//   hoặc dữ liệu tự cập nhật đã cũ (`stale` của `usePolledQuery`: poll lỗi mạng/5xx quá 15 giây), vì
//   `navigator.onLine` chỉ biết có mạng chứ không biết tới được máy chủ.
// - `reconnected` bật khi `lost` chuyển true → false, tắt khi mất kết nối lần nữa hoặc khi màn gọi
//   `dismissReconnected()` (chạm, phím kế tiếp). Lần mở màn đầu khi đang có mạng không bật gì.
// - Sự kiện `online` gọi `onReconnect` (màn đọc lại dữ liệu ngay, không chờ nhịp poll).
//
// Lõi thuần `nextConnection` nằm ở src/lib/connection-state.ts (test đơn vị import file đó, không kéo
// theo React và kiểu DOM), re-export ở đây.

export { dismissReconnected, INITIAL_CONNECTION, nextConnection }
export type { ConnectionInput, ConnectionState } from '@/lib/connection-state'

function subscribeOnline(listener: () => void) {
  window.addEventListener('online', listener)
  window.addEventListener('offline', listener)
  return () => {
    window.removeEventListener('online', listener)
    window.removeEventListener('offline', listener)
  }
}

function onlineSnapshot(): boolean {
  return navigator.onLine
}

export interface UseConnectionOptions {
  stale: boolean
  /** Gọi khi trình duyệt báo có mạng trở lại (sự kiện `online`). */
  onReconnect?: () => void
}

export interface Connection extends ConnectionState {
  online: boolean
  dismissReconnected: () => void
}

export function useConnection({ stale, onReconnect }: UseConnectionOptions): Connection {
  const online = useSyncExternalStore(subscribeOnline, onlineSnapshot, () => true)
  const [state, setState] = useState<ConnectionState>(INITIAL_CONNECTION)

  // Điều chỉnh state ngay lúc render khi đầu vào đổi (không qua effect), để dải và khóa nút đổi cùng
  // một lần vẽ với `online`/`stale`.
  const next = nextConnection(state, { online, stale })
  if (next !== state) setState(next)

  const reconnect = useRef(onReconnect)
  useEffect(() => {
    reconnect.current = onReconnect
  })
  useEffect(() => {
    const listener = () => reconnect.current?.()
    window.addEventListener('online', listener)
    return () => window.removeEventListener('online', listener)
  }, [])

  const dismiss = useCallback(() => setState(dismissReconnected), [])
  return { online, ...next, dismissReconnected: dismiss }
}
