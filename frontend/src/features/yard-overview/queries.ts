import { getYardOverview, type YardOverviewOut } from '@/client'
import { toOverviewQuery, type YardSearch } from '@/features/yard-overview/search'
import { unwrap } from '@/lib/api'
import { usePolledQuery, type PolledQuery } from '@/lib/polled-query'

// Dữ liệu của D1 và trang block: GET /api/yard/overview qua client sinh, poll qua
// `usePolledQuery` (src/lib/polled-query.ts). Khóa gồm bộ lọc, nên D1 và trang block cùng bộ lọc
// dùng chung một mục cache.

export const yardOverviewKeys = {
  all: ['yard-overview'] as const,
  overview: (search: YardSearch) => ['yard-overview', toOverviewQuery(search)] as const,
}

export function useYardOverview(search: YardSearch): PolledQuery<YardOverviewOut> {
  const query = toOverviewQuery(search)
  return usePolledQuery({
    queryKey: yardOverviewKeys.overview(search),
    queryFn: (request) => unwrap(getYardOverview({ query, ...request })),
  })
}
