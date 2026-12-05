// Không import gì: test đơn vị (tests/unit/format-change.test.ts, tsconfig.node.json không có alias
// `@/`) import file này.

// Chữ của một bản ghi nhật ký (S3): nhãn hành động, loại đối tượng, dòng "trước → sau".
// Hàm thuần; nhãn lấy từ file dịch (nhóm `audit.*`) và cách định dạng ngày giờ, số (src/lib/format.ts)
// được truyền vào.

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
  /** Nhãn giá trị (mã enum) theo khóa, ví dụ `role` → nhãn vai trò, `direction` → nhãn hướng
   *  hàng (Xuất, Nhập, Rỗng), `special_zone` → nhãn khu đặc biệt, `type` → loại thiết bị,
   *  `status` → trạng thái thiết bị (Hoạt động, Bảo trì). Khóa không có ở đây giữ nguyên giá
   *  trị. */
  values: Readonly<Record<string, LabelMap>>
  /** Nhãn tên trường cá nhân, cho giá trị của khóa `changed_personal_fields`. */
  personalFields: LabelMap
  yes: string
  no: string
  /** Giá trị thiếu, null hoặc rỗng. */
  empty: string
  /** Nhãn khóa và nhãn giá trị riêng của một loại đối tượng (`object_type`), đè lên `fields`,
   *  `values` chung. Ví dụ làn cổng (`Lane`, story 5.1 phần B): khóa `direction` là "Chiều" với giá
   *  trị "Làn vào"/"Làn ra", còn block giữ "Hướng hàng". */
  byObjectType: Readonly<Record<string, ObjectTypeLabels>>
  /** Thời điểm ISO-8601 theo giờ Việt Nam (`formatDateTime` của src/lib/format.ts). */
  formatDateTime: (value: string) => string
  /** Số nguyên vi-VN, dấu chấm ngăn hàng nghìn (`formatInteger` của src/lib/format.ts). */
  formatInteger: (value: number) => string
}

export interface ObjectTypeLabels {
  fields?: LabelMap
  values?: Readonly<Record<string, LabelMap>>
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

/** Khóa mang thời điểm ISO-8601 (máy chủ ghi theo UTC): lịch của chuyến tàu (story 2.3) và thời điểm
 *  hủy chuyến (story 6.6). Hiện theo giờ Việt Nam như cột "Lúc nào", ví dụ "14:00:00 15/11/2026". */
export const DATE_TIME_KEYS: ReadonlySet<string> = new Set(['eta', 'etb', 'etd', 'cutoff', 'cancelled_at'])

/** Mỗi khóa của `before` ∪ `after` một dòng (khóa của `before` trước, rồi khóa chỉ có ở
 *  `after`), dạng "Nhãn: trước → sau". Khóa lạ hiện tên khóa. Riêng danh sách trường cá
 *  nhân đã đổi là "Nhãn: tên trường, tên trường" (nhãn tiếng Việt, nối bằng dấu phẩy). Nhãn theo
 *  loại đối tượng `objectType` (`byObjectType`) đè lên nhãn chung. */
export function changeLines(
  before: Snapshot,
  after: Snapshot,
  common: ChangeLabels,
  objectType: string,
): ChangeLine[] {
  const labels = labelsFor(common, objectType)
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

/** Nhãn chung, đè bằng nhãn riêng của loại đối tượng nếu có. */
function labelsFor(common: ChangeLabels, objectType: string): ChangeLabels {
  if (!Object.hasOwn(common.byObjectType, objectType)) return common
  const own = common.byObjectType[objectType]
  return {
    ...common,
    fields: { ...common.fields, ...own.fields },
    values: { ...common.values, ...own.values },
  }
}

/** Tên trường theo nhãn tiếng Việt (tên lạ giữ nguyên), nối bằng dấu phẩy; rỗng là "—". */
function fieldList(names: readonly unknown[], labels: ChangeLabels): string {
  if (names.length === 0) return labels.empty
  return names.map((name) => (typeof name === 'string' ? labelOf(labels.personalFields, name) : String(name))).join(', ')
}

function valueAt(snapshot: Snapshot, key: string): unknown {
  return snapshot && Object.hasOwn(snapshot, key) ? snapshot[key] : undefined
}

/** Boolean là Có/Không; thiếu, null hoặc chuỗi rỗng là "—"; thời điểm của khóa ngày giờ
 *  (`DATE_TIME_KEYS`) theo giờ Việt Nam; mã enum của khóa có nhãn giá trị (vai trò, hướng hàng,
 *  khu đặc biệt, loại và trạng thái thiết bị) theo nhãn tiếng Việt; chuỗi giữ nguyên; số nguyên
 *  có dấu chấm ngăn hàng nghìn (1.800), số khác giữ nguyên; danh sách chuỗi (block phụ trách của
 *  RTG) nối bằng dấu phẩy như cột của D10 ("F5, F6"), danh sách rỗng là "—"; giá trị khác
 *  (object, mảng lẫn kiểu) là JSON gọn. */
function formatValue(key: string, value: unknown, labels: ChangeLabels): string {
  if (value === undefined || value === null || value === '') return labels.empty
  if (typeof value === 'boolean') return value ? labels.yes : labels.no
  // Thời điểm không đọc được (bản ghi lạ) thì giữ nguyên chuỗi.
  if (typeof value === 'string' && DATE_TIME_KEYS.has(key) && Number.isFinite(Date.parse(value))) {
    return labels.formatDateTime(value)
  }
  if (typeof value === 'string') return stringValue(key, value, labels)
  // Số nguyên theo vi-VN như trên màn (1.800), cùng cách hiện với D9.
  if (typeof value === 'number') return Number.isInteger(value) ? labels.formatInteger(value) : String(value)
  if (Array.isArray(value) && value.every((item) => typeof item === 'string')) {
    return value.length === 0 ? labels.empty : value.map((item: string) => stringValue(key, item, labels)).join(', ')
  }
  return JSON.stringify(value)
}

/** Chuỗi theo nhãn giá trị của khóa nếu có, không thì giữ nguyên. */
function stringValue(key: string, value: string, labels: ChangeLabels): string {
  return Object.hasOwn(labels.values, key) ? labelOf(labels.values[key], value) : value
}
