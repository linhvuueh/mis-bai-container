import type { TruckVisitStatus } from '@/client'

// Khóa react-query của D6 · Lượt xe (story 5.10 phần B). Danh sách đọc GET /api/truck-visits/monitor
// (lọc `status`, `limit`), chi tiết đọc GET /api/truck-visits/{code}/monitor; cả hai poll qua
// `usePolledQuery`. Khóa riêng với K3 (`truckVisitKeys`): cùng mã lượt nhưng khác API và khác hình dữ liệu.

export const truckVisitMonitorKeys = {
  list: (status: TruckVisitStatus | undefined, limit: number) => ['truck-visit-monitor', 'list', status ?? null, limit] as const,
  detail: (code: string) => ['truck-visit-monitor', 'detail', code] as const,
}
