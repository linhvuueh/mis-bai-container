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
  yes: string
  no: string
  /** Giá trị thiếu, null hoặc rỗng. */
  empty: string
}

export interface ChangeLine {
  key: string
  label: string
  before: string
  after: string
}

type Snapshot = Readonly<Record<string, unknown>> | null

/** Mỗi khóa của `before` ∪ `after` một dòng (khóa của `before` trước, rồi khóa chỉ có ở
 *  `after`), dạng "Nhãn: trước → sau". Khóa lạ hiện tên khóa. */
export function changeLines(before: Snapshot, after: Snapshot, labels: ChangeLabels): ChangeLine[] {
  const keys = [...new Set([...Object.keys(before ?? {}), ...Object.keys(after ?? {})])]
  return keys.map((key) => ({
    key,
    label: labelOf(labels.fields, key),
    before: formatValue(key, valueAt(before, key), labels),
    after: formatValue(key, valueAt(after, key), labels),
  }))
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
