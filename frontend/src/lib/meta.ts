import { queryOptions } from '@tanstack/react-query'

import { getMeta, type MetaOut } from '@/client'
import { unwrap } from '@/lib/api'

// Cấu hình runtime GET /api/meta (AD-19, AD-27): ngưỡng do backend đặt, frontend không
// viết số cứng. Đọc một lần rồi giữ trong cache của react-query.

export type Meta = MetaOut

export const metaQuery = queryOptions({
  queryKey: ['meta'],
  queryFn: () => unwrap(getMeta()),
  staleTime: Infinity,
})
