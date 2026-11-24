import { useRouterState } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'

import { useDocumentTitle } from '@/lib/document-title'

/** Đổi màn (UX-DR39): focus vào h1 (tabindex −1) và `document.title` = "<h1> · Điều phối bãi
 *  container". Trả ref gắn vào h1; link "Bỏ qua tới nội dung" cũng đưa focus về đây. Đổi
 *  đường dẫn mà vẫn cùng component và cùng h1 (vd. từ một đường dẫn không có sang một
 *  đường dẫn không có khác) cũng tính là đổi màn. Focus không cuộn trang: vị trí cuộn do router
 *  quyết (lên đầu khi vào màn mới, khôi phục khi Back, `scrollRestoration` ở src/main.tsx). */
export function useScreenHeading(heading: string) {
  const headingRef = useRef<HTMLHeadingElement>(null)
  const pathname = useRouterState({
    select: (state) => (state.resolvedLocation ?? state.location).pathname,
  })
  useDocumentTitle(heading)

  useEffect(() => {
    headingRef.current?.focus({ preventScroll: true })
  }, [heading, pathname])

  return headingRef
}
