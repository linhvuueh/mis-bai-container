// Đường dẫn tương đối, chỉ nhập kiểu và hàm thuần: test đơn vị (tests/unit/gate-transactions.test.ts,
// tsconfig.node.json không có alias `@/`) import file này. types.gen.ts và container-number.ts không
// import gì.
import type { CargoKind, TransactionCreateIn, TransactionKind } from '../../client/types.gen.ts'
import { containerNumberProblem, normalizeContainerNumber } from '../../lib/container-number.ts'

// Luật ở máy khách của K2 · Đăng ký giao dịch (FR-04, FR-05; story 3.1 phần B), hàm thuần. Chép từ
// luật gốc ở máy chủ (mis/gate/rules/transaction.py, mis/containers/rules/visit.py): máy chủ vẫn
// kết luận (422 kèm `fields`, kiểm tự động chỉ có `message`); máy khách chỉ chặn sớm để lỗi hiện
// dưới đúng ô mà không phải gửi.
//
// - Trường theo loại (`fieldsFor`): hạ hàng xuất có loại hàng, booking, tờ khai, VGM, seal, chuyến
//   (DG thêm lớp IMDG, RF thêm nhiệt độ cài đặt); hạ rỗng có loại hàng (GP/RF), số chứng từ, hãng
//   tàu tùy chọn; lấy hàng chỉ có số chứng từ. Mọi loại có số container và ngày dự kiến.
// - Giá trị của mọi ô giữ trong một bảng theo tên trường của API: đổi loại thì ô chung giữ giá trị,
//   ô bị ẩn giữ giá trị nhưng không kiểm và không gửi.
// - VGM vượt `max_vgm_kg` (GET /api/meta) không phải lỗi của ô mà là cảnh báo (`vgmExcess`): màn
//   hiện `chip-warning` và khóa nút gửi.
// - Ngày dự kiến: từ hôm nay tới hôm nay + `transaction_max_days_ahead` ngày, theo giờ máy chủ, ngày
//   theo giờ Việt Nam (`dateRange`).

/** operation_id trong `me.permissions`: chỉ Khách hàng đăng ký được giao dịch. */
export const CREATE_GATE_TRANSACTION = 'create_gate_transaction'

/** Bốn loại giao dịch theo thứ tự của nhóm radio. */
export const KINDS = ['EXPORT_DROP', 'IMPORT_PICKUP', 'EMPTY_DROP', 'EMPTY_PICKUP'] as const satisfies readonly TransactionKind[]

/** Các ô của form theo thứ tự hiện (cũng là thứ tự trong lý do cạnh nút gửi). Tên là tên trường
 *  của API, nên lỗi theo trường của máy chủ (422 `fields`) dùng cùng tên. */
export const FORM_FIELDS = [
  'container_number',
  'cargo_kind',
  'imdg_class',
  'set_temperature_c',
  'booking_no',
  'declaration_no',
  'document_no',
  'vgm_kg',
  'seal_no',
  'vessel_visit_id',
  'line',
  'expected_date',
] as const
export type FormField = (typeof FORM_FIELDS)[number]

export function isFormField(key: string): key is FormField {
  return (FORM_FIELDS as readonly string[]).includes(key)
}

/** Loại hàng khai được theo loại giao dịch: hạ rỗng không có DG (`EMPTY_NOT_DG`); lấy hàng không
 *  khai (máy chủ chép từ lượt container). */
export const CARGO_KINDS: Record<TransactionKind, readonly CargoKind[]> = {
  EXPORT_DROP: ['GP', 'RF', 'DG'],
  EMPTY_DROP: ['GP', 'RF'],
  IMPORT_PICKUP: [],
  EMPTY_PICKUP: [],
}

/** Lớp IMDG dạng chuẩn (IMDG_CLASSES của mis/containers/rules/visit.py). */
export const IMDG_CLASSES = [
  '1.1',
  '1.2',
  '1.3',
  '1.4',
  '1.5',
  '1.6',
  '2.1',
  '2.2',
  '2.3',
  '3',
  '4.1',
  '4.2',
  '4.3',
  '5.1',
  '5.2',
  '6.1',
  '6.2',
  '7',
  '8',
  '9',
] as const

// Khớp mis/gate/rules/transaction.py và mis/containers/rules/visit.py.
export const DOCUMENT_MAX_LENGTH = 35
export const LINE_MAX_LENGTH = 60
export const SEAL_NO_MAX_LENGTH = 20
export const MIN_VGM_KG = 1
export const MAX_VGM_KG_INPUT = 99_999
export const MIN_TEMPERATURE_C = -40
export const MAX_TEMPERATURE_C = 30
const SEAL_NO_PATTERN = new RegExp(`^[A-Z0-9-]{1,${SEAL_NO_MAX_LENGTH}}$`)
/** VGM: chữ số liền ("24600") hoặc có dấu chấm ngăn hàng nghìn kiểu vi-VN ("24.600"). */
const VGM_PATTERN = /^(?:\d+|\d{1,3}(?:\.\d{3})+)$/
/** Nhiệt độ: dấu thập phân là chấm hoặc phẩy, như máy chủ nhận. */
const TEMPERATURE_PATTERN = /^[+-]?\d+(?:[.,]\d+)?$/
const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/
const ID_PATTERN = /^[1-9][0-9]{0,15}$/

/** Giá trị đang nhập: loại giao dịch và chữ trong từng ô (radio, ô chọn: giá trị đang chọn; ô ngày:
 *  "YYYY-MM-DD"; rỗng là chưa nhập). */
export interface FormValues extends Record<FormField, string> {
  kind: TransactionKind
}

export const EMPTY_VALUES: FormValues = {
  kind: 'EXPORT_DROP',
  container_number: '',
  cargo_kind: '',
  imdg_class: '',
  set_temperature_c: '',
  booking_no: '',
  declaration_no: '',
  document_no: '',
  vgm_kg: '',
  seal_no: '',
  vessel_visit_id: '',
  line: '',
  expected_date: '',
}

export function isKind(value: unknown): value is TransactionKind {
  return typeof value === 'string' && (KINDS as readonly string[]).includes(value)
}

/** Loại hàng đang có hiệu lực: giá trị đã chọn nếu loại giao dịch này khai được loại đó, không thì
 *  rỗng (vd. chọn DG ở hạ hàng xuất rồi đổi sang hạ rỗng: chưa chọn; đổi lại thì DG còn đó). */
export function effectiveCargo(values: FormValues): CargoKind | '' {
  const allowed = CARGO_KINDS[values.kind]
  return (allowed as readonly string[]).includes(values.cargo_kind) ? (values.cargo_kind as CargoKind) : ''
}

/** Các ô đang hiện theo loại giao dịch và loại hàng, theo thứ tự hiện. */
export function fieldsFor(values: FormValues): FormField[] {
  const cargo = effectiveCargo(values)
  switch (values.kind) {
    case 'EXPORT_DROP':
      return [
        'container_number',
        'cargo_kind',
        ...(cargo === 'DG' ? (['imdg_class'] as const) : []),
        ...(cargo === 'RF' ? (['set_temperature_c'] as const) : []),
        'booking_no',
        'declaration_no',
        'vgm_kg',
        'seal_no',
        'vessel_visit_id',
        'expected_date',
      ]
    case 'EMPTY_DROP':
      return ['container_number', 'cargo_kind', 'document_no', 'line', 'expected_date']
    case 'IMPORT_PICKUP':
    case 'EMPTY_PICKUP':
      return ['container_number', 'document_no', 'expected_date']
  }
}

/** Ô bắt buộc (mọi ô đang hiện trừ hãng tàu của hạ rỗng). */
export function isRequired(field: FormField): boolean {
  return field !== 'line'
}

// ---------------------------------------------------------------------------------------
// Làm sạch (như máy chủ lưu).
// ---------------------------------------------------------------------------------------

// Khoảng trắng theo `str.strip()` của Python (máy chủ làm sạch bằng hàm đó).
const WHITESPACE = '\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000'
const EDGE_WHITESPACE = new RegExp(`^[${WHITESPACE}]+|[${WHITESPACE}]+$`, 'g')
/** Ký tự không in được theo `str.isprintable()` của Python: nhóm Other và Separator của Unicode,
 *  trừ dấu cách ASCII. */
const NOT_PRINTABLE = /(?! )[\p{C}\p{Z}]/u

function strip(raw: string): string {
  return raw.replace(EDGE_WHITESPACE, '')
}

/** Chứng từ (booking, tờ khai, số chứng từ) như máy chủ lưu: chuẩn hóa NFC, bỏ khoảng trắng
 *  đầu/cuối, giữ nguyên chữ. Hãng tàu làm sạch cùng cách. */
export function cleanDocument(raw: string): string {
  return strip(raw.normalize('NFC'))
}

/** Số seal như máy chủ lưu: bỏ khoảng trắng đầu/cuối, viết hoa khi chuỗi toàn ASCII. */
export function cleanSeal(raw: string): string {
  const text = strip(raw)
  return isAscii(text) ? text.toUpperCase() : text
}

function isAscii(text: string): boolean {
  return Array.from(text).every((character) => character.charCodeAt(0) < 128)
}

/** Độ dài theo ký tự (code point), giống len() của Python ở máy chủ. */
function characterCount(value: string): number {
  return [...value].length
}

/** VGM (kg) từ chữ đã nhập; sai dạng thì null. */
export function parseVgm(raw: string): number | null {
  const text = strip(raw)
  if (!VGM_PATTERN.test(text)) return null
  return Number(text.replaceAll('.', ''))
}

/** Nhiệt độ cài đặt (°C) từ chữ đã nhập (dấu trừ Unicode, dấu phẩy thập phân đều nhận); sai dạng,
 *  ngoài -40..30 hoặc quá một chữ số thập phân (không tính số 0 thừa ở cuối) thì null. */
export function parseTemperature(raw: string): number | null {
  const text = strip(raw).replace('−', '-')
  if (!TEMPERATURE_PATTERN.test(text)) return null
  const [, decimals = ''] = text.split(/[.,]/)
  if (decimals.replace(/0+$/, '').length > 1) return null
  const value = Number(text.replace(',', '.'))
  if (!Number.isFinite(value) || value < MIN_TEMPERATURE_C || value > MAX_TEMPERATURE_C) return null
  return Math.round(value * 10) / 10
}

// ---------------------------------------------------------------------------------------
// Ngày dự kiến.
// ---------------------------------------------------------------------------------------

/** Giờ Việt Nam cố định UTC+7 (không có giờ mùa hè). */
const VIETNAM_OFFSET_MS = 7 * 3_600_000
const DAY_MS = 86_400_000

export interface DateRange {
  /** Hôm nay theo giờ Việt Nam của máy chủ, "YYYY-MM-DD". */
  min: string
  /** Hôm nay + `maxDaysAhead` ngày, "YYYY-MM-DD". */
  max: string
  maxDaysAhead: number
}

/** Khoảng ngày dự kiến hợp lệ theo giờ máy chủ `now` (ms) và `transaction_max_days_ahead`. */
export function dateRange(now: number, maxDaysAhead: number): DateRange {
  const today = Math.floor((now + VIETNAM_OFFSET_MS) / DAY_MS) * DAY_MS
  return {
    min: new Date(today).toISOString().slice(0, 10),
    max: new Date(today + maxDaysAhead * DAY_MS).toISOString().slice(0, 10),
    maxDaysAhead,
  }
}

/** Ngày theo giờ Việt Nam ("YYYY-MM-DD") của một thời điểm ISO-8601, vd. cut-off của chuyến. */
export function vietnamDate(moment: string): string {
  return new Date(Date.parse(moment) + VIETNAM_OFFSET_MS).toISOString().slice(0, 10)
}

/** "YYYY-MM-DD" → "dd/mm/yyyy" (như máy chủ viết trong câu lỗi). */
export function displayDate(value: string): string {
  const [year, month, day] = value.split('-')
  return `${day}/${month}/${year}`
}

// ---------------------------------------------------------------------------------------
// Kiểm.
// ---------------------------------------------------------------------------------------

export type FieldProblem =
  | { kind: 'required' }
  | { kind: 'containerNumber'; problem: 'required' | 'format' | 'checkDigit' }
  | { kind: 'imdgRequired' }
  | { kind: 'imdgInvalid' }
  | { kind: 'temperatureRequired' }
  | { kind: 'temperatureInvalid' }
  | { kind: 'vgmInvalid' }
  | { kind: 'sealInvalid' }
  | { kind: 'tooLong'; max: number }
  | { kind: 'invalidCharacter' }
  | { kind: 'datePast' }
  | { kind: 'dateTooFar'; days: number; last: string }
  | { kind: 'dateAfterCutoff'; cutoff: string }

export interface CheckContext {
  dates: DateRange
  /** Ngày cut-off (giờ Việt Nam, "YYYY-MM-DD") của chuyến đang chọn; null khi chưa chọn chuyến. */
  cutoffDate?: string | null
}

function checkText(value: string, max: number, required: boolean): FieldProblem | null {
  if (value === '') return required ? { kind: 'required' } : null
  if (NOT_PRINTABLE.test(value)) return { kind: 'invalidCharacter' }
  if (characterCount(value) > max) return { kind: 'tooLong', max }
  return null
}

/** Lỗi của một ô đang hiện; null là hợp lệ. Thứ tự và câu như `check_new_transaction` của máy chủ. */
function checkField(field: FormField, values: FormValues, context: CheckContext): FieldProblem | null {
  const raw = values[field]
  switch (field) {
    case 'container_number': {
      const problem = containerNumberProblem(raw)
      return problem === null ? null : { kind: 'containerNumber', problem }
    }
    case 'cargo_kind':
      return effectiveCargo(values) === '' ? { kind: 'required' } : null
    case 'imdg_class':
      if (raw === '') return { kind: 'imdgRequired' }
      return (IMDG_CLASSES as readonly string[]).includes(raw) ? null : { kind: 'imdgInvalid' }
    case 'set_temperature_c':
      if (strip(raw) === '') return { kind: 'temperatureRequired' }
      return parseTemperature(raw) === null ? { kind: 'temperatureInvalid' } : null
    case 'booking_no':
    case 'declaration_no':
    case 'document_no':
      return checkText(cleanDocument(raw), DOCUMENT_MAX_LENGTH, true)
    case 'line':
      return checkText(cleanDocument(raw), LINE_MAX_LENGTH, false)
    case 'vgm_kg': {
      if (strip(raw) === '') return { kind: 'required' }
      const vgm = parseVgm(raw)
      return vgm === null || vgm < MIN_VGM_KG || vgm > MAX_VGM_KG_INPUT ? { kind: 'vgmInvalid' } : null
    }
    case 'seal_no': {
      const seal = cleanSeal(raw)
      if (seal === '') return { kind: 'required' }
      return SEAL_NO_PATTERN.test(seal) ? null : { kind: 'sealInvalid' }
    }
    case 'vessel_visit_id':
      return ID_PATTERN.test(raw) ? null : { kind: 'required' }
    case 'expected_date': {
      if (!DATE_PATTERN.test(raw)) return { kind: 'required' }
      const { min, max, maxDaysAhead } = context.dates
      if (raw < min) return { kind: 'datePast' }
      if (raw > max) return { kind: 'dateTooFar', days: maxDaysAhead, last: displayDate(max) }
      // Hạ hàng xuất: không sau ngày cut-off của chuyến (`expected_after_cutoff` của máy chủ).
      const { cutoffDate } = context
      if (values.kind === 'EXPORT_DROP' && cutoffDate && raw > cutoffDate) {
        return { kind: 'dateAfterCutoff', cutoff: displayDate(cutoffDate) }
      }
      return null
    }
  }
}

/** Lỗi của các ô `fields` trong số các ô đang hiện (ô bị ẩn theo loại không kiểm). */
export function checkValues(
  values: FormValues,
  fields: readonly FormField[],
  context: CheckContext,
): Partial<Record<FormField, FieldProblem>> {
  const visible = fieldsFor(values)
  const problems: Partial<Record<FormField, FieldProblem>> = {}
  for (const field of fields) {
    if (!visible.includes(field)) continue
    const problem = checkField(field, values, context)
    if (problem) problems[field] = problem
  }
  return problems
}

export interface VgmExcess {
  excess: number
  vgm: number
  limit: number
}

/** VGM đã khai (hợp lệ, ô đang hiện) vượt `maxVgmKg` thì bao nhiêu; không vượt thì null. */
export function vgmExcess(values: FormValues, maxVgmKg: number): VgmExcess | null {
  if (!fieldsFor(values).includes('vgm_kg')) return null
  const vgm = parseVgm(values.vgm_kg)
  if (vgm === null || vgm < MIN_VGM_KG || vgm > MAX_VGM_KG_INPUT || vgm <= maxVgmKg) return null
  return { excess: vgm - maxVgmKg, vgm, limit: maxVgmKg }
}

const integerFormatter = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 0 })

/** Các số của câu VGM vượt theo vi-VN (dấu chấm ngăn hàng nghìn), như máy chủ viết: "1.240". */
export function vgmExcessParams(excess: VgmExcess): { excess: string; vgm: string; limit: string } {
  return {
    excess: integerFormatter.format(excess.excess),
    vgm: integerFormatter.format(excess.vgm),
    limit: integerFormatter.format(excess.limit),
  }
}

// ---------------------------------------------------------------------------------------
// Thân request.
// ---------------------------------------------------------------------------------------

/** Thân POST /api/gate-transactions: chỉ các ô đang hiện của loại đã chọn, đã làm sạch như máy chủ;
 *  hãng tàu trống thì không gửi. Chỉ gọi khi `checkValues` của mọi ô đang hiện rỗng. */
export function createPayload(values: FormValues): TransactionCreateIn {
  const body: TransactionCreateIn = { kind: values.kind }
  for (const field of fieldsFor(values)) {
    const raw = values[field]
    switch (field) {
      case 'container_number':
        body.container_number = normalizeContainerNumber(raw)
        break
      case 'cargo_kind': {
        const cargo = effectiveCargo(values)
        if (cargo !== '') body.cargo_kind = cargo
        break
      }
      case 'imdg_class':
      case 'expected_date':
        body[field] = raw
        break
      case 'set_temperature_c':
        body.set_temperature_c = parseTemperature(raw)
        break
      case 'booking_no':
      case 'declaration_no':
      case 'document_no':
        body[field] = cleanDocument(raw)
        break
      case 'line': {
        const line = cleanDocument(raw)
        if (line !== '') body.line = line
        break
      }
      case 'vgm_kg':
        body.vgm_kg = parseVgm(raw)
        break
      case 'seal_no':
        body.seal_no = cleanSeal(raw)
        break
      case 'vessel_visit_id':
        body.vessel_visit_id = Number(raw)
        break
    }
  }
  return body
}
