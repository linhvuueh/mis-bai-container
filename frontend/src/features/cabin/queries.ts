import { getMe as requestMe, type MeOut } from '@/client'
import { cabinHeaderTitle } from '@/features/cabin/shift-label'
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
}

/** Vùng tự cập nhật của màn R1. */
export function useCabinMe() {
  return usePolledQuery<MeOut>({
    queryKey: cabinKeys.me,
    queryFn: (request) => unwrap(requestMe(request)),
  })
}

/** Dòng đầu của header hiện trường. Lái RTG: "RTG-07 · F5–F6 · Ca ngày" theo ca hiện tại, chưa được
 *  gán thì "Lái RTG"; vai trò khác: tên vai trò. */
export function useCabinHeaderTitle(me: Me): string {
  const polled = usePolledQueryData<MeOut>(cabinKeys.me)
  if (me.role !== 'RTG_OPERATOR') return me.role_label
  const shift = polled !== undefined ? polled.shift : me.shift
  return cabinHeaderTitle(shift, me.role_label)
}
