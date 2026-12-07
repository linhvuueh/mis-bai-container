import type { MouseEvent } from 'react'

// Link trong trang của landing (`href="#…"`): bấm thường thì trang tự cuộn tới neo và chuyển focus
// (hàm `go`), không đổi hash, để router không chạy lại `beforeLoad` của `/` mỗi lần bấm. Bấm kèm
// phím bổ trợ (mở tab mới…) hay nút chuột khác thì để trình duyệt xử lý.
export function followInPageLink(event: MouseEvent<HTMLAnchorElement>, go: () => void) {
  if (event.defaultPrevented || event.button !== 0) return
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  event.preventDefault()
  go()
}
