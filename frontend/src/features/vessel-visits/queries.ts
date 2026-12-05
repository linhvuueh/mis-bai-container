import { listVesselVisits, type VesselVisitOut } from '@/client'
import { unwrap } from '@/lib/api'

// Khóa react-query và cách đọc tàu/chuyến (D4). Dữ liệu từ API của story 2.3A qua client sinh:
// GET /api/vessel-visits trả từng trang (`limit` tối đa 200, `offset`) theo ETA tăng, kèm
// `count`; không có API đọc một chuyến, nên trang sửa đọc danh sách rồi lọc theo id.

/** D4 nạp một lần tối đa 200 dòng (MAX_LIMIT của API), không phân trang. */
export const VESSEL_VISIT_LIST_LIMIT = 200

export const vesselVisitKeys = {
  all: ['vessel-visits'] as const,
  /** Bảng của D4. */
  list: ['vessel-visits', 'list'] as const,
  /** Trang sửa: danh sách đọc lại mỗi lần mở trang (khóa riêng, không đụng cache của D4). */
  edit: (id: number) => ['vessel-visits', 'edit', id] as const,
  /** Xem trước của khối "Hủy chuyến" (story 6.6 phần B): đọc lại mỗi lần mở khối. */
  cancelImpact: (id: number) => ['vessel-visits', 'cancel-impact', id] as const,
}

/** Chuyến mang id này, tìm qua từng trang của danh sách (quá 200 chuyến thì đọc trang sau);
 *  không có thì null. */
export async function findVesselVisit(id: number): Promise<VesselVisitOut | null> {
  let offset = 0
  for (;;) {
    const page = await unwrap(listVesselVisits({ query: { limit: VESSEL_VISIT_LIST_LIMIT, offset } }))
    const visit = page.items.find((item) => item.id === id)
    if (visit) return visit
    offset += page.items.length
    if (page.items.length === 0 || offset >= page.count) return null
  }
}
