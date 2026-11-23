import { queryOptions } from '@tanstack/react-query'

import { getMeta, type MetaOut } from '@/client'
import { unwrap } from '@/lib/api'
import { recordServerTime } from '@/lib/server-clock'

// Cấu hình runtime GET /api/meta (AD-19, AD-27): ngưỡng do backend đặt, frontend không
// viết số cứng. Đọc một lần rồi giữ trong cache của react-query.
//
// Ghi `Date.now()` ngay trước khi gửi và ngay sau khi nhận, cùng `server_now`, để đo độ lệch
// đồng hồ máy khách một lần (src/lib/server-clock.ts): mọi "bây giờ" trên màn dùng giờ máy chủ
// đã hiệu chỉnh.

export type Meta = MetaOut

export const metaQuery = queryOptions({
  queryKey: ['meta'],
  queryFn: async (): Promise<Meta> => {
    const sentAt = Date.now()
    const meta = await unwrap(getMeta())
    recordServerTime(meta.server_now, sentAt, Date.now())
    return meta
  },
  staleTime: Infinity,
})
