// Chữ của một bản ghi nhật ký (S3): nhãn hành động, loại đối tượng, dòng "trước → sau".
// Hàm thuần; nhãn lấy từ file dịch (nhóm `audit.*`) và được truyền vào.

/** Bảng mã → nhãn, ví dụ `audit.actions` của file dịch. */
export type LabelMap = Readonly<Record<string, string>>

/** Nhãn của mã nếu có; chưa có nhãn thì hiện mã gốc. `Object.hasOwn` để mã trùng tên thuộc
 *  tính sẵn có của object (`constructor`...) không ra nhãn lạ. */
export function labelOf(labels: LabelMap, code: string): string {
  return Object.hasOwn(labels, code) ? labels[code] : code
}

export interface ChangeLabels {
  /** Nhãn khóa của `before`/`after`, ví dụ `role` → "Vai trò". */
  fields: LabelMap
  /** Nhãn vai trò, cho giá trị của khóa `role`. */
  roles: LabelMap
  /** Nhãn tên trường cá nhân, cho giá trị của khóa `changed_personal_fields`. */
  personalFields: LabelMap
  yes: string
  no: string
  /** Giá trị thiếu, null hoặc rỗng. */
  empty: string
}

export interface ChangeLine {
  key: string
  label: string
  /** null: dòng chỉ có một giá trị, dạng "Nhãn: giá trị" (danh sách trường đã đổi). */
  before: string | null
  after: string
}

type Snapshot = Readonly<Record<string, unknown>> | null

/** Khóa của nhật ký tài khoản (story 1.7) liệt kê tên các trường cá nhân đã đổi (họ tên,
 *  người liên hệ, số điện thoại); không có giá trị trước/sau, vì nhật ký không ghi dữ liệu
 *  cá nhân. */
export const PERSONAL_FIELDS_KEY = 'changed_personal_fields'

/** Mỗi khóa của `before` ∪ `after` một dòng (khóa của `before` trước, rồi khóa chỉ có ở
 *  `after`), dạng "Nhãn: trước → sau". Khóa lạ hiện tên khóa. Riêng danh sách trường cá
 *  nhân đã đổi là "Nhãn: tên trường, tên trường" (nhãn tiếng Việt, nối bằng dấu phẩy). */
export function changeLines(before: Snapshot, after: Snapshot, labels: ChangeLabels): ChangeLine[] {
  const keys = [...new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})])]
  return keys.map((key) => {
    const label = labelOf(labels.fields, key)
    if (key === PERSONAL_FIELDS_KEY) {
      const value = valueAt(after, key) ?? valueAt(before, key)
      if (Array.isArray(value)) return { key, label, before: null, after: fieldList(value, labels) }
    }
    return {
      key,
      label,
      before: formatValue(key, valueAt(before, key), labels),
      after: formatValue(key, valueAt(after, key), labels),
    }
  })
}

/** Tên trường theo nhãn tiếng Việt (tên lạ giữ nguyên), nối bằng dấu phẩy; rỗng là "—". */
function fieldList(names: readonly unknown[], labels: ChangeLabels): string {
  if (names.length === 0) return labels.empty
  return names.map((name) => (typeof name === 'string' ? labelOf(labels.personalFields, name) : String(name))).join(', ')
}

function valueAt(snapshot: Snapshot, key: string): unknown {
  return snapshot && Object.hasOwn(snapshot, key) ? snapshot[key] : undefined
}

/** Boolean là Có/Không; thiếu, null hoặc chuỗi rỗng là "—"; vai trò theo nhãn vai trò;
 *  chuỗi và số giữ nguyên; giá trị khác (object, mảng) là JSON gọn. */
function formatValue(key: string, value: unknown, labels: ChangeLabels): string {
  if (value === undefined || value === null || value === '') return labels.empty
  if (typeof value === 'boolean') return value ? labels.yes : labels.no
  if (typeof value === 'string') return key === 'role' ? labelOf(labels.roles, value) : value
  if (typeof value === 'number') return String(value)
  return JSON.stringify(value)
}
