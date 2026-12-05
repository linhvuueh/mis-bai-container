import { useQuery, type QueryClient, type UseQueryResult } from '@tanstack/react-query'

import { getVesselPlan, type PlanStatus, type VesselPlanDetailOut } from '@/client'
import { queueKeys } from '@/features/work-orders/queue'
import { yardBlockKeys } from '@/features/yard-block/queries'
import { attentionKeys, laneAlertKeys } from '@/features/yard-overview/attention'
import { yardOverviewKeys } from '@/features/yard-overview/queries'
import { unwrap } from '@/lib/api'
import { readPolledQueryData } from '@/lib/polled-query'

// Khóa react-query của D3 · Kế hoạch tàu (story 6.2 phần B). Danh sách đọc GET /api/vessel-plans (lọc
// `status`, `limit`), chi tiết đọc GET /api/vessel-plans/{code}; cả hai poll qua `usePolledQuery`. D2
// (`?ke-hoach=`) đọc chi tiết một lần, không poll, dưới khóa riêng `map` (không dùng chung cache với
// trang chi tiết đang poll).

export const vesselPlanKeys = {
  /** Tiền tố mọi khóa kế hoạch tàu (danh sách, chi tiết, bản D2). */
  all: ['vessel-plans'] as const,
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

/** Làm mới sau mỗi lần ghi trên kế hoạch (sửa dòng, tính lại, hủy; story 6.3 phần B), như các thao tác
 *  của D5:
 *  - D3: mọi khóa kế hoạch (chi tiết đang poll đọc lại ngay, danh sách đánh dấu cũ);
 *  - D2: bỏ bản kế hoạch đã đọc để tô (`forgetPlanForMap`), đọc lại dải bay và mặt cắt (ô giữ chỗ đổi);
 *  - D1: "Cần xử lý" (lệnh và `plan_items` của lane-and-alerts: kế hoạch hết chờ duyệt thì rời nhóm
 *    "Kế hoạch chờ duyệt"), tổng quan bãi; D5: hàng đợi (lệnh bị hủy). */
export function refreshAfterPlanWrite(queryClient: QueryClient, code: string): Promise<unknown> {
  forgetPlanForMap(queryClient, code)
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: vesselPlanKeys.all }),
    queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBlocks }),
    queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBays }),
    queryClient.invalidateQueries({ queryKey: laneAlertKeys.list }),
    queryClient.invalidateQueries({ queryKey: attentionKeys.all }),
    queryClient.invalidateQueries({ queryKey: yardOverviewKeys.all }),
    queryClient.invalidateQueries({ queryKey: queueKeys.all }),
  ])
}

/** Đọc lại chi tiết kế hoạch ngay ("Tải lại" sau 409) và trả bản vừa đọc; null khi đọc lỗi. */
export async function reloadPlanData(queryClient: QueryClient, code: string): Promise<VesselPlanDetailOut | null> {
  const key = vesselPlanKeys.detail(code)
  const started = Date.now()
  await queryClient.refetchQueries({ queryKey: key, exact: true })
  const state = queryClient.getQueryState(key)
  if (state === undefined || state.status !== 'success' || state.dataUpdatedAt < started) return null
  return readPolledQueryData<VesselPlanDetailOut>(queryClient, key) ?? null
}

/** Như `reloadPlanData`; false khi đọc lỗi. */
export async function reloadPlan(queryClient: QueryClient, code: string): Promise<boolean> {
  return (await reloadPlanData(queryClient, code)) !== null
}
