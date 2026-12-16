// Đường dẫn tương đối: test đơn vị (tests/unit/gate-photos.test.ts) import file này.

// Nháp của bước Ảnh (story 5.3 phần B; epic 5 context: "Nháp sessionStorage chỉ giữ id ảnh"): tải lại
// trang hay rời bước rồi quay lại trong cùng tab thì ảnh đã chụp còn đó. Theo mẫu nháp K2
// (src/features/gate-transactions/draft.ts): khóa theo tên đăng nhập + route, mọi lần đọc, ghi bọc
// try/catch, storage đọc qua `globalThis`. Route là tham số để G2 (story 5.4) và G4 (story 5.8) dùng
// chung; khóa có đuôi `:anh:<mã lượt>` để không đè nháp riêng của màn ở cùng route, và để ảnh của lượt
// này không sang lượt khác mở sau trên cùng route.
//
// Nháp chỉ chứa `{"photoIds": [...]}` (id số nguyên dương), không chứa blob, data URL hay tên file:
// ảnh nằm trên máy chủ, đọc lại qua GET /api/gate/photos/{id}/file.

/** Khóa nháp ảnh của một người dùng trên một route, cho một lượt xe. */
export function photoDraftKey(username: string, route: string, visitCode: string): string {
  return `mis-nhap:${username}:${route}:anh:${visitCode}`
}

/** Chuỗi JSON lưu vào storage: chỉ có `photoIds`. */
export function serializePhotoDraft(ids: readonly number[]): string {
  return JSON.stringify({ photoIds: [...ids] })
}

function isPhotoId(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

/** Id ảnh đọc từ nháp (chuỗi JSON). Nháp hỏng hoặc sai dạng thì coi như chưa có ảnh ([]); id không phải
 *  số nguyên dương thì bỏ, id lặp chỉ giữ lần đầu. */
export function parsePhotoDraft(raw: string | null): number[] {
  if (raw === null) return []
  let data: unknown
  try {
    data = JSON.parse(raw)
  } catch {
    return []
  }
  if (typeof data !== 'object' || data === null) return []
  const ids = (data as Record<string, unknown>).photoIds
  if (!Array.isArray(ids)) return []
  return [...new Set(ids.filter(isPhotoId))]
}

/** Phần của Web Storage mà nháp dùng (như nháp K2). */
interface DraftStorage {
  getItem: (key: string) => string | null
  setItem: (key: string, value: string) => void
  removeItem: (key: string) => void
}

function storage(): DraftStorage {
  return (globalThis as unknown as { sessionStorage: DraftStorage }).sessionStorage
}

/** Id ảnh trong nháp; không có, hỏng hoặc storage bị chặn thì []. */
export function readPhotoDraft(username: string, route: string, visitCode: string): number[] {
  try {
    return parsePhotoDraft(storage().getItem(photoDraftKey(username, route, visitCode)))
  } catch {
    return []
  }
}

export function writePhotoDraft(username: string, route: string, visitCode: string, ids: readonly number[]) {
  try {
    storage().setItem(photoDraftKey(username, route, visitCode), serializePhotoDraft(ids))
  } catch {
    // Bị chặn hoặc đầy: nháp chỉ mất khi tải lại trang.
  }
}

export function clearPhotoDraft(username: string, route: string, visitCode: string) {
  try {
    storage().removeItem(photoDraftKey(username, route, visitCode))
    storage().removeItem(plateOverrideKey(username, route, visitCode))
  } catch {
    // Bị chặn: không có nháp nào để xóa.
  }
}

/** Lý do cho qua khi ảnh chưa khớp biển số, kèm bộ ảnh và biển số lúc chọn (`plateCheckKey`). */
export interface PlateOverride {
  key: string
  reason: string
}

/** Khóa nháp của lý do cho qua, cạnh nháp ảnh của lượt (xóa cùng lúc). */
export function plateOverrideKey(username: string, route: string, visitCode: string): string {
  return `${photoDraftKey(username, route, visitCode)}:cho-qua`
}

export function parsePlateOverride(raw: string | null): PlateOverride | null {
  if (raw === null) return null
  try {
    const data = JSON.parse(raw) as Partial<Record<keyof PlateOverride, unknown>> | null
    if (typeof data?.key !== 'string' || typeof data.reason !== 'string' || data.reason.trim() === '') return null
    return { key: data.key, reason: data.reason }
  } catch {
    return null
  }
}

export function readPlateOverride(username: string, route: string, visitCode: string): PlateOverride | null {
  try {
    return parsePlateOverride(storage().getItem(plateOverrideKey(username, route, visitCode)))
  } catch {
    return null
  }
}

export function writePlateOverride(username: string, route: string, visitCode: string, value: PlateOverride | null) {
  try {
    const key = plateOverrideKey(username, route, visitCode)
    if (value === null) storage().removeItem(key)
    else storage().setItem(key, JSON.stringify(value))
  } catch {
    // Bị chặn hoặc đầy: lý do chỉ mất khi tải lại trang.
  }
}
