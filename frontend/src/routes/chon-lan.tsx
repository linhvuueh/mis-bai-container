import { createFileRoute } from '@tanstack/react-router'

import { LanePickerScreen } from '@/features/gate-lane/lane-picker-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { internalNextPath } from '@/lib/session'

// Chọn làn trực (/chon-lan; story 5.1 phần B): trang riêng của GATE (cấu hình ở
// src/features/shell/screens.ts, `PAGES.gateLane`); vai trò khác thấy X1 "không có quyền" và trang
// không gọi API. GATE trên điện thoại chưa có làn bị chuyển về đây (guard.ts, after-login.ts), kèm
// `next` là màn đang mở; chọn xong thì về `next` nếu vai trò xem được, không thì màn của chiều làn.

interface LanePickerSearch {
  /** Màn quay lại sau khi chọn làn; chỉ nhận đường dẫn nội bộ (`internalNextPath`). */
  next?: string
}

export const Route = createFileRoute('/chon-lan')({
  // Ghi rõ undefined: khóa bị bỏ đi thì router giữ lại giá trị thô của URL.
  validateSearch: (search: Record<string, unknown>): LanePickerSearch => ({
    next: internalNextPath(search.next) ?? undefined,
  }),
  beforeLoad: ({ location }) => guardScreen('gateLane', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { next } = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <LanePickerScreen me={me} next={next} />
  },
})
