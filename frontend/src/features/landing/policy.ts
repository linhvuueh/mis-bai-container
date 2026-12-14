// Chữ của trang "Chính sách dữ liệu cá nhân" và dòng "Hỗ trợ khách hàng" ở footer landing phụ thuộc
// GET /api/meta (AD-19: frontend không viết số cứng). Hàm thuần, không React, để test đơn vị. Kiểu
// meta viết dạng cấu trúc (khớp các trường của `MetaOut` trong src/client) để test đơn vị chạy được
// không cần alias `@/`.

export const POLICY_PATH = '/chinh-sach-du-lieu'

interface RetentionMeta {
  gate_personal_data_retention_days: number
  gate_photo_unconfirmed_ttl_hours: number
}
interface SupportMeta {
  support_phone: string | null
  support_email: string | null
  support_contact_assumed: boolean
}

/** Một câu cần dịch: khóa trong namespace `landing` và biến thay vào. */
export type Sentence =
  | { key: 'policy.retention.visit'; values: { days: number } }
  | { key: 'policy.retention.photo'; values: { hours: number } }
  | { key: 'policy.retention.visitNoNumber' | 'policy.retention.photoNoNumber'; values?: undefined }

function positiveWhole(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value > 0 ? value : null
}

/** Hai câu hạn lưu: dữ liệu cá nhân của lượt xe (N ngày kể từ lúc xe ra cổng) và ảnh chưa xác nhận
 *  (M giờ). Meta chưa có (đang tải, lỗi) hay số không hợp lệ: câu không có số. */
export function retentionSentences(meta: RetentionMeta | null | undefined): [Sentence, Sentence] {
  const days = positiveWhole(meta?.gate_personal_data_retention_days)
  const hours = positiveWhole(meta?.gate_photo_unconfirmed_ttl_hours)
  return [
    days === null
      ? { key: 'policy.retention.visitNoNumber' }
      : { key: 'policy.retention.visit', values: { days } },
    hours === null
      ? { key: 'policy.retention.photoNoNumber' }
      : { key: 'policy.retention.photo', values: { hours } },
  ]
}

export interface SupportContact {
  phone: string | null
  email: string | null
  /** Ghi "(giả định)" sau số và email. */
  assumed: boolean
}

function text(value: string | null | undefined): string | null {
  return value?.trim() || null
}

/** Kênh hỗ trợ khách hàng từ meta. Null khi meta chưa có hoặc cả số lẫn email đều trống: màn chỉ ghi
 *  "liên hệ bộ phận Điều độ của cảng". */
export function supportContact(meta: SupportMeta | null | undefined): SupportContact | null {
  const phone = text(meta?.support_phone)
  const email = text(meta?.support_email)
  if (!phone && !email) return null
  return { phone, email, assumed: meta?.support_contact_assumed !== false }
}

/** Số điện thoại cho link `tel:`: chỉ giữ chữ số và dấu `+` đầu. */
export function telHref(phone: string): string {
  const digits = phone.replace(/[^\d+]/g, '')
  return `tel:${digits.startsWith('+') ? `+${digits.slice(1).replace(/\+/g, '')}` : digits.replace(/\+/g, '')}`
}
