import { getMe as requestMe, listCabinOrders, type CabinOrdersOut, type MeOut } from '@/client'
import { cabinHeaderTitle } from '@/features/cabin/shift-label'
import { gateHeaderTitle } from '@/features/gate-lane/rules'
import { unwrap } from '@/lib/api'
import type { Me } from '@/lib/me'
import { usePolledQuery, usePolledQueryData } from '@/lib/polled-query'

// Ca hiện tại của Lái RTG cho cabin R1 (story 4.1 phần B): GET /api/me (`shift`), tự cập nhật mỗi 3
// giây qua `usePolledQuery` (≤ 5 giây sau khi Điều độ gán, bỏ gán hay RTG đổi trạng thái). Chỉ màn R1
// poll (`useCabinMe`); header hiện trường đọc cùng dữ liệu đó (`useCabinHeaderTitle`), không gọi API
// lần nữa. Chưa có dữ liệu poll (vừa vào màn, hoặc ở trang khác) thì header dùng `me` của route guard
// (đọc lúc vào màn).

export const cabinKeys = {
  all: ['cabin'] as const,
  /** GET /api/me của cabin (khóa riêng: route guard gọi `getMe` ngoài react-query). */
  me: ['cabin', 'me'] as const,
  /** GET /api/cabin/orders: lệnh hiện tại và tối đa 3 lệnh kế tiếp của RTG trong ca (story 4.5 phần B). */
  orders: ['cabin', 'orders'] as const,
}

/** Vùng tự cập nhật của màn R1. */
export function useCabinMe() {
  return usePolledQuery<MeOut>({
    queryKey: cabinKeys.me,
    queryFn: (request) => unwrap(requestMe(request)),
  })
}

/** Hàng đợi lệnh của R1 (story 4.5 phần B): tự cập nhật mỗi 3 giây, cùng nhịp với `useCabinMe`. Sau
 *  "Bắt đầu"/"Hoàn thành" màn đặt ngay dữ liệu theo kết quả (`updatePolledQueryData`) rồi đọc lại.
 *  `enabled` false (ca này chưa được gán RTG) thì không đọc. */
export function useCabinOrders(enabled = true) {
  return usePolledQuery<CabinOrdersOut>({
    queryKey: cabinKeys.orders,
    queryFn: (request) => unwrap(listCabinOrders(request)),
    enabled,
  })
}

/** Dòng đầu của header hiện trường. Lái RTG: "RTG-07 · F5–F6 · Ca ngày" theo ca hiện tại, chưa được
 *  gán thì "Lái RTG"; GATE: tên làn đang chọn ("Làn IN 3", story 5.1 phần B; đọc `me` của route guard,
 *  mỗi lần vào màn hỏi lại máy chủ), chưa có làn thì tên vai trò ("Cổng"); vai trò khác: tên vai trò. */
export function useCabinHeaderTitle(me: Me): string {
  const polled = usePolledQueryData<MeOut>(cabinKeys.me)
  if (me.role === 'GATE') return gateHeaderTitle(me.lane, me.role_label)
  if (me.role !== 'RTG_OPERATOR') return me.role_label
  const shift = polled !== undefined ? polled.shift : me.shift
  return cabinHeaderTitle(shift, me.role_label)
}
