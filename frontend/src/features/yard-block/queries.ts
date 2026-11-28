import { getYardBay, getYardBlock, type YardBayOut, type YardBlockOut } from '@/client'
import { unwrap } from '@/lib/api'
import { toApiError } from '@/lib/errors'
import { usePolledQuery, type PolledQuery } from '@/lib/polled-query'

// Dữ liệu của D2 qua client sinh, poll 3 giây qua `usePolledQuery` (src/lib/polled-query.ts):
// cấp 2 đọc GET /api/yard/blocks/{code} (dải bay), cấp 3 đọc GET /api/yard/blocks/{code}/bays/{bay}
// (mặt cắt). Bộ lọc của D1 không đổi số liệu ở đây nên không nằm trong khóa.

export const yardBlockKeys = {
  // Tiền tố của mọi dải bay và mọi mặt cắt (đọc lại sau khi import tồn bãi).
  allBlocks: ['yard-block'] as const,
  allBays: ['yard-bay'] as const,
  block: (code: string) => ['yard-block', code] as const,
  bay: (code: string, bay: number) => ['yard-bay', code, bay] as const,
  // Bộ chọn ô "Dời container" (GET /api/work-orders/transfer-slots): đánh giá một bay cho một
  // container. Không poll: tải khi mở hay đổi block/bay, tải lại sau xung đột (409).
  transferSlots: (containerId: number, block: string, bay: number) => ['transfer-slots', containerId, block, bay] as const,
  /** Tiền tố mọi bay đã đánh giá cho một container (tải lại sau 409). */
  transferSlotsOf: (containerId: number) => ['transfer-slots', containerId] as const,
}

export function useYardBlock(code: string): PolledQuery<YardBlockOut> {
  return usePolledQuery({
    queryKey: yardBlockKeys.block(code),
    queryFn: (request) => unwrap(getYardBlock({ path: { code }, ...request })),
  })
}

export function useYardBay(code: string, bay: number): PolledQuery<YardBayOut> {
  return usePolledQuery({
    queryKey: yardBlockKeys.bay(code, bay),
    queryFn: (request) => unwrap(getYardBay({ path: { code, bay }, ...request })),
  })
}

/** Lần tải đầu trả 404 (block không có trong bãi, bay ngoài 1..bays): màn hiện X1 "không tìm
 *  thấy". */
export function isNotFound(error: unknown): boolean {
  return Boolean(error) && toApiError(error).status === 404
}
