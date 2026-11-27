import { listGateTransactions } from '@/client'
import { gateTransactionKeys } from '@/features/gate-transactions/queries'
import { unwrap } from '@/lib/api'
import { usePolledQuery } from '@/lib/polled-query'

/** Số giao dịch chờ duyệt cho mục "Chờ duyệt (n)" của GATE, ở menu toàn màn hiện trường
 *  (field-header.tsx) và ở nav-pill của top bar trên máy tính (top-bar.tsx): `count` của GET
 *  /api/gate-transactions?status=PENDING&limit=1, tự cập nhật (≤ 5 giây sau khi một GATE khác duyệt).
 *  Chưa có số (đang tải, lần tải đầu lỗi) hoặc số đã cũ (poll lỗi liên tục quá ngưỡng `stale` của
 *  `usePolledQuery`) thì undefined: mục chỉ ghi "Chờ duyệt", không giữ một số đã đứng yên. */
export function usePendingCount(enabled: boolean): number | undefined {
  const query = usePolledQuery({
    queryKey: gateTransactionKeys.pendingCount,
    queryFn: async (request) =>
      (await unwrap(listGateTransactions({ query: { status: ['PENDING'], limit: 1 }, ...request }))).count,
    enabled,
  })
  return enabled && !query.stale ? query.data : undefined
}
