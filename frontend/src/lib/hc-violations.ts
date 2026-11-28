// Đọc `hc_violations` của body lỗi API Ninja (mis/common/errors.py `error_body`), hàm thuần: 409
// `HC_VIOLATION` mang danh sách vi phạm ràng buộc cứng `{code, message}` theo đúng thứ tự nhân HC
// trả; body lỗi khác không có khóa này. File không import gì (test đơn vị tests/unit/hc-violations.test.ts
// import thẳng bằng đường dẫn tương đối); src/lib/errors.ts gắn kết quả vào `ApiError`.

/** Một vi phạm ràng buộc cứng: mã (`HC-1`…`HC-8`) và câu tiếng Việt của máy chủ. */
export interface HcViolation {
  code: string
  message: string
}

/** Các vi phạm trong body; body không có khóa, hay mục sai dạng (thiếu mã hoặc câu), thì bỏ qua. */
export function readHcViolations(body: unknown): HcViolation[] {
  if (typeof body !== 'object' || body === null || !('hc_violations' in body)) return []
  const items: unknown = body.hc_violations
  if (!Array.isArray(items)) return []
  const violations: HcViolation[] = []
  for (const item of items as unknown[]) {
    if (typeof item !== 'object' || item === null) continue
    const { code, message } = item as { code?: unknown; message?: unknown }
    if (typeof code === 'string' && typeof message === 'string') violations.push({ code, message })
  }
  return violations
}
