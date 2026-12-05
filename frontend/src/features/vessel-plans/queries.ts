import { useQuery, type QueryClient, type UseQueryResult } from '@tanstack/react-query'

import { getVesselPlan, type PlanStatus, type VesselPlanDetailOut } from '@/client'
import { unwrap } from '@/lib/api'

// Khóa react-query của D3 · Kế hoạch tàu (story 6.2 phần B). Danh sách đọc GET /api/vessel-plans (lọc
// `status`, `limit`), chi tiết đọc GET /api/vessel-plans/{code}; cả hai poll qua `usePolledQuery`. D2
// (`?ke-hoach=`) đọc chi tiết một lần, không poll, dưới khóa riêng `map` (không dùng chung cache với
// trang chi tiết đang poll).

export const vesselPlanKeys = {
  list: (status: PlanStatus | undefined, limit: number) => ['vessel-plans', 'list', status ?? null, limit] as const,
  detail: (code: string) => ['vessel-plans', 'detail', code] as const,
  map: (code: string) => ['vessel-plans', 'map', code] as const,
}

/** Kế hoạch để tô ô giữ chỗ ở D2: đọc một lần (không poll, không tải lại khi quay lại tab, khi chuyển
 *  block → bay hay quay về block trong cùng phiên trang); lỗi (403 với Quản lý, 404) không thử lại.
 *  `code` undefined thì không gọi. "Xem trên sơ đồ bãi" của D3 bỏ cache này trước khi mở D2
 *  (`forgetPlanForMap`), nên mỗi lần bấm đọc bản mới. */
export function usePlanForMap(code: string | undefined): UseQueryResult<VesselPlanDetailOut> {
  return useQuery({
    queryKey: vesselPlanKeys.map(code ?? ''),
    queryFn: () => unwrap(getVesselPlan({ path: { code: code ?? '' } })),
    enabled: code !== undefined,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
}

/** Bỏ bản kế hoạch D2 đã đọc, để lần mở D2 kế tiếp đọc lại (gọi khi bấm "Xem trên sơ đồ bãi"). */
export function forgetPlanForMap(queryClient: QueryClient, code: string) {
  queryClient.removeQueries({ queryKey: vesselPlanKeys.map(code), exact: true })
}
