import {
  getYardOverview,
  listAttention,
  listLaneAndAlertAttention,
  type AttentionListOut,
  type LaneAndAlertAttentionOut,
  type YardOverviewOut,
} from '@/client'
import { attentionKeys, laneAlertKeys } from '@/features/yard-overview/attention'
import { toOverviewQuery, type YardSearch } from '@/features/yard-overview/search'
import { unwrap } from '@/lib/api'
import { usePolledQuery, type PolledQuery } from '@/lib/polled-query'

// Dữ liệu của D1 và trang block: GET /api/yard/overview qua client sinh, poll qua
// `usePolledQuery` (src/lib/polled-query.ts). Khóa gồm bộ lọc, nên D1 và trang block cùng bộ lọc
// dùng chung một mục cache. Cột "Cần xử lý" (story 4.7 phần C) đọc GET /api/work-orders/attention,
// poll riêng, tạm dừng được (`paused`). Hai nhóm "Ở làn cổng" và "Cảnh báo mở" (story 5.5 phần B) đọc
// GET /api/attention/lane-and-alerts, poll riêng, cùng nút tạm dừng.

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

export function useAttention(paused: boolean): PolledQuery<AttentionListOut> {
  return usePolledQuery({
    queryKey: attentionKeys.list,
    queryFn: (request) => unwrap(listAttention(request)),
    paused,
  })
}

export function useLaneAndAlertAttention(paused: boolean): PolledQuery<LaneAndAlertAttentionOut> {
  return usePolledQuery({
    queryKey: laneAlertKeys.list,
    queryFn: (request) => unwrap(listLaneAndAlertAttention(request)),
    paused,
  })
}
