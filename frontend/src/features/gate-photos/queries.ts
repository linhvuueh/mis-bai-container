import { queryOptions } from '@tanstack/react-query'

import {
  checkGatePlate,
  deleteGatePhoto,
  listGatePhotos,
  uploadGatePhoto,
  type GatePhotoListOut,
  type GatePhotoOut,
  type PhotoSource,
} from '@/client'
import { plateCheckKey } from '@/features/gate-photos/rules'
import type { ActionOptions } from '@/lib/actions'
import { unwrap } from '@/lib/api'

// Khóa react-query và lời gọi API ảnh gate (story 5.3 phần A) cho bước Ảnh:
// - GET /api/gate/truck-visits/{code}/photos: mọi ảnh của lượt, cũ nhất trước (không ghi nhật ký).
// - POST cùng đường (multipart `file`, `source`, header Idempotency-Key): gửi qua `useAction`.
// - POST /api/gate/truck-visits/{code}/plate-check: so biển số trên ảnh với biển số đã nhập (chỉ đọc).
// - DELETE /api/gate/photos/{id}: xóa ảnh nháp khi chụp lại; lỗi thì bỏ qua (ảnh nháp tự dọn sau 24 giờ).

export const gatePhotoKeys = {
  all: ['gate-photos'] as const,
  /** Ảnh của một lượt xe. */
  list: (code: string) => ['gate-photos', 'list', code] as const,
  /** Kết quả so biển số của một bộ ảnh. */
  plate: (code: string, plateNo: string, ids: readonly number[]) => ['gate-photos', 'plate', plateCheckKey(code, plateNo, ids)] as const,
}

/** Chờ kết quả so biển số chừng này; quá thì coi như không kiểm được, không giữ xe ở bước Ảnh. */
const PLATE_CHECK_TIMEOUT_MS = 10_000

/** So biển số trên ảnh với biển số đã nhập. File ảnh không đổi nên kết quả của một bộ ảnh giữ mãi. Mất mạng
 *  thì báo lỗi ngay (`networkMode`), không treo ở "đang đọc". */
export function gatePlateQuery(code: string, plateNo: string, ids: readonly number[]) {
  return queryOptions({
    queryKey: gatePhotoKeys.plate(code, plateNo, ids),
    queryFn: async () => {
      // Như `useAction`: hẹn giờ bằng setTimeout, điện thoại cũ chưa có AbortSignal.any.
      const controller = new AbortController()
      const timer = setTimeout(() => controller.abort(), PLATE_CHECK_TIMEOUT_MS)
      try {
        const body = { plate_no: plateNo, photo_ids: [...ids] }
        return await unwrap(checkGatePlate({ path: { code }, body, signal: controller.signal }))
      } finally {
        clearTimeout(timer)
      }
    },
    networkMode: 'always',
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
}

/** Ảnh của lượt xe. Đọc một lần mỗi lần bước Ảnh hiện: không tự tải lại khi quay lại tab. */
export function gatePhotosQuery(code: string) {
  return queryOptions({
    queryKey: gatePhotoKeys.list(code),
    queryFn: () => unwrap(listGatePhotos({ path: { code } })),
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
}

/** Thêm ảnh vừa tải lên vào danh sách đã nạp (lần hiện sau của bước Ảnh thấy ngay, không lọc mất nó). */
export function withPhoto(list: GatePhotoListOut | undefined, photo: GatePhotoOut): GatePhotoListOut | undefined {
  if (!list || list.items.some((item) => item.id === photo.id)) return list
  return { ...list, items: [...list.items, photo] }
}

/** Bỏ ảnh đã xóa khỏi danh sách đã nạp. */
export function withoutPhoto(list: GatePhotoListOut | undefined, id: number): GatePhotoListOut | undefined {
  if (!list) return list
  return { ...list, items: list.items.filter((item) => item.id !== id) }
}

/** Một lần tải ảnh lên. `replaces`: id ảnh được chụp lại (null khi thêm ảnh); chỉ dùng ở máy khách. */
export interface UploadVars {
  code: string
  file: File
  source: PhotoSource
  replaces: number | null
}

/** Lời gọi tải lên cho `useAction` (key của lần bấm đi trong `options`). */
export function uploadPhoto(vars: UploadVars, options: ActionOptions) {
  return uploadGatePhoto({ path: { code: vars.code }, body: { file: vars.file, source: vars.source }, ...options })
}

/** Xóa ảnh nháp; ném ApiError khi lỗi. */
export function removePhoto(id: number) {
  return unwrap(deleteGatePhoto({ path: { photo_id: id } }))
}
