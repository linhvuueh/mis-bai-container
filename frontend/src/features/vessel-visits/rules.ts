import type { VesselVisitCreateIn, VesselVisitOut, VesselVisitUpdateIn } from '@/client'
import { fromAppDateTimeInput, toAppDateTimeInput } from '@/lib/format'

// Luật phía máy khách của tàu/chuyến (D4, story 2.3), hàm thuần. Chép từ luật gốc ở máy chủ
// (mis/catalog/rules/vessel_visit.py): máy chủ vẫn kết luận (kể cả trùng tên tàu + số chuyến:
// 422 ở `voyage_no`); máy khách chỉ chặn sớm để lỗi hiện dưới đúng ô mà không phải gửi.
//
// - Làm sạch như máy chủ (sau khi chuẩn hóa Unicode NFC): tên tàu gộp khoảng trắng, viết hoa;
//   số chuyến gộp khoảng trắng, viết hoa khi toàn ký tự ASCII; hãng tàu bỏ khoảng trắng
//   đầu/cuối.
// - Đủ trường, đúng định dạng; số chuyến có ít nhất một chữ hay số.
// - Thứ tự: ETA ≤ ETB ≤ ETD, cut-off trước ETB `[GIẢ ĐỊNH]`; lỗi gắn vào trường đứng sau.
//
// Ô ngày giờ là `datetime-local`, luôn hiểu theo giờ Việt Nam (src/lib/format.ts). Tên trường
// là tên của API (lỗi theo trường của máy chủ dùng cùng tên).

/** operation_id trong `me.permissions` (ma trận quyền ở máy chủ): Quản lý không có hai quyền
 *  này nên không thấy nút "Thêm chuyến", "Sửa" và không mở được trang con. */
export const CREATE_VESSEL_VISIT = 'create_vessel_visit'
export const UPDATE_VESSEL_VISIT = 'update_vessel_visit'

/** Các ô của form theo thứ tự hiện (cũng là thứ tự link trong dòng tổng lỗi). */
export const VISIT_FIELDS = ['vessel_name', 'voyage_no', 'line', 'berth', 'eta', 'etb', 'etd', 'cutoff'] as const
export type VisitField = (typeof VISIT_FIELDS)[number]

export const MOMENT_FIELDS = ['eta', 'etb', 'etd', 'cutoff'] as const satisfies readonly VisitField[]
export type MomentField = (typeof MOMENT_FIELDS)[number]
type TextField = 'vessel_name' | 'voyage_no' | 'line'

export function isVisitField(key: string): key is VisitField {
  return (VISIT_FIELDS as readonly string[]).includes(key)
}

export function isMomentField(field: VisitField): field is MomentField {
  return (MOMENT_FIELDS as readonly string[]).includes(field)
}

// Khớp mis/catalog/rules/vessel_visit.py (và độ dài cột của model).
export const VESSEL_NAME_MAX_LENGTH = 60
export const VOYAGE_NO_MAX_LENGTH = 20
export const LINE_MAX_LENGTH = 60
const VOYAGE_NO_PATTERN = new RegExp(`^(?=.*[A-Z0-9])[A-Z0-9/-]{1,${VOYAGE_NO_MAX_LENGTH}}$`)
/** Bến của cảng: bến 1 (QC15-QC17, phía F) và bến 2 (QC18-QC21, phía H). */
export const BERTHS = [1, 2] as const

/** Giá trị đang nhập: chữ trong ô; bến là "1"/"2" (rỗng khi chưa chọn); ngày giờ là giá trị ô
 *  `datetime-local` theo giờ Việt Nam ("2026-11-15T14:00"). */
export type VisitFormValues = Record<VisitField, string>

export const EMPTY_VALUES: VisitFormValues = {
  vessel_name: '',
  voyage_no: '',
  line: '',
  berth: '',
  eta: '',
  etb: '',
  etd: '',
  cutoff: '',
}

/** Giá trị form của một chuyến đã lưu (giờ đổi sang giờ Việt Nam, bỏ giây). */
export function valuesOf(visit: VesselVisitOut): VisitFormValues {
  return {
    vessel_name: visit.vessel_name,
    voyage_no: visit.voyage_no,
    line: visit.line,
    berth: String(visit.berth),
    eta: toAppDateTimeInput(visit.eta),
    etb: toAppDateTimeInput(visit.etb),
    etd: toAppDateTimeInput(visit.etd),
    cutoff: toAppDateTimeInput(visit.cutoff),
  }
}

/** Mã chuyến cho người đọc, như `object_code` của nhật ký: "MSC ANNA / 245N". */
export function visitCode(visit: Pick<VesselVisitOut, 'vessel_name' | 'voyage_no'>): string {
  return `${visit.vessel_name} / ${visit.voyage_no}`
}

// ---------------------------------------------------------------------------------------
// Làm sạch (như máy chủ lưu).
// ---------------------------------------------------------------------------------------

// Khoảng trắng theo `str.split()`/`str.strip()` của Python (máy chủ làm sạch bằng hai hàm đó).
const WHITESPACE = '\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000'
const WHITESPACE_RUN = new RegExp(`[${WHITESPACE}]+`)
const EDGE_WHITESPACE = new RegExp(`^[${WHITESPACE}]+|[${WHITESPACE}]+$`, 'g')
/** Ký tự không in được theo `str.isprintable()` của Python: nhóm Other và Separator của Unicode,
 *  trừ dấu cách ASCII. */
const NOT_PRINTABLE = /(?! )[\p{C}\p{Z}]/u

/** Bỏ khoảng trắng đầu/cuối, gộp mọi chuỗi khoảng trắng giữa thành một dấu cách. */
function collapse(raw: string): string {
  return raw
    .split(WHITESPACE_RUN)
    .filter((part) => part !== '')
    .join(' ')
}

function isAscii(text: string): boolean {
  return Array.from(text).every((character) => character.charCodeAt(0) < 128)
}

/** Tên tàu như máy chủ lưu: chuẩn hóa NFC, gộp khoảng trắng, viết hoa. */
export function cleanVesselName(raw: string): string {
  return collapse(raw.normalize('NFC')).toUpperCase()
}

/** Số chuyến như máy chủ lưu: chuẩn hóa NFC, gộp khoảng trắng, viết hoa. Chỉ viết hoa khi chuỗi
 *  toàn ký tự ASCII: viết hoa ký tự lạ có thể ra chữ ASCII ("ß" thành "SS"), làm một số chuyến
 *  sai lọt qua kiểm định dạng. */
export function cleanVoyageNo(raw: string): string {
  const collapsed = collapse(raw.normalize('NFC'))
  return isAscii(collapsed) ? collapsed.toUpperCase() : collapsed
}

/** Hãng tàu như máy chủ lưu: chuẩn hóa NFC, bỏ khoảng trắng đầu/cuối, giữ nguyên chữ. */
export function cleanLine(raw: string): string {
  return raw.normalize('NFC').replace(EDGE_WHITESPACE, '')
}

const CLEANERS: Record<TextField, (raw: string) => string> = {
  vessel_name: cleanVesselName,
  voyage_no: cleanVoyageNo,
  line: cleanLine,
}

// ---------------------------------------------------------------------------------------
// Kiểm.
// ---------------------------------------------------------------------------------------

export type FieldProblem =
  | { kind: 'required' }
  | { kind: 'tooLong'; max: number }
  | { kind: 'invalidCharacter' }
  | { kind: 'voyageNoInvalid' }
  | { kind: 'momentInvalid' }
  | { kind: 'etbBeforeEta' }
  | { kind: 'etdBeforeEtb' }
  | { kind: 'cutoffNotBeforeEtb' }

/** Độ dài theo ký tự (code point), giống len() của Python ở máy chủ. */
function characterCount(value: string): number {
  return [...value].length
}

function checkText(value: string, max: number): FieldProblem | null {
  if (value === '') return { kind: 'required' }
  if (NOT_PRINTABLE.test(value)) return { kind: 'invalidCharacter' }
  if (characterCount(value) > max) return { kind: 'tooLong', max }
  return null
}

/** Lỗi định dạng của một ô (giá trị chữ đã làm sạch như máy chủ); null là hợp lệ. */
function checkFormat(field: VisitField, values: VisitFormValues): FieldProblem | null {
  switch (field) {
    case 'vessel_name':
      return checkText(cleanVesselName(values.vessel_name), VESSEL_NAME_MAX_LENGTH)
    case 'line':
      return checkText(cleanLine(values.line), LINE_MAX_LENGTH)
    case 'voyage_no': {
      const voyageNo = cleanVoyageNo(values.voyage_no)
      if (voyageNo === '') return { kind: 'required' }
      return VOYAGE_NO_PATTERN.test(voyageNo) ? null : { kind: 'voyageNoInvalid' }
    }
    case 'berth':
      return BERTHS.some((berth) => String(berth) === values.berth) ? null : { kind: 'required' }
    case 'eta':
    case 'etb':
    case 'etd':
    case 'cutoff':
      if (values[field].trim() === '') return { kind: 'required' }
      return fromAppDateTimeInput(values[field]) === null ? { kind: 'momentInvalid' } : null
  }
}

/** Ô đã đổi so với chuyến đã lưu: chữ so sau khi làm sạch (chỉ khác hoa thường hay khoảng trắng
 *  là không đổi); ngày giờ so giá trị ô (đã bỏ giây). */
export function isChanged(field: VisitField, values: VisitFormValues, visit: VesselVisitOut): boolean {
  switch (field) {
    case 'vessel_name':
    case 'voyage_no':
    case 'line':
      return CLEANERS[field](values[field]) !== visit[field]
    case 'berth':
      return values.berth !== String(visit.berth)
    case 'eta':
    case 'etb':
    case 'etd':
    case 'cutoff':
      return values[field] !== toAppDateTimeInput(visit[field])
  }
}

/** Thời điểm (ms) của một ô ngày giờ: trang sửa mà ô không đổi thì lấy giờ đã lưu (giữ cả giây);
 *  không thì giờ trong ô; rỗng hay sai định dạng là null. */
function momentOf(field: MomentField, values: VisitFormValues, visit: VesselVisitOut | null): number | null {
  if (visit && !isChanged(field, values, visit)) return Date.parse(visit[field])
  const iso = fromAppDateTimeInput(values[field])
  return iso === null ? null : Date.parse(iso)
}

/** Lỗi thứ tự của lịch (như `check_schedule` của máy chủ): ETB trước ETA thì lỗi ở `etb`, ETD
 *  trước ETB thì ở `etd`, cut-off từ ETB trở đi thì ở `cutoff`. Thời điểm rỗng hay sai định dạng
 *  thì bỏ qua các cặp có nó. */
function checkSchedule(values: VisitFormValues, visit: VesselVisitOut | null): Partial<Record<MomentField, FieldProblem>> {
  const eta = momentOf('eta', values, visit)
  const etb = momentOf('etb', values, visit)
  const etd = momentOf('etd', values, visit)
  const cutoff = momentOf('cutoff', values, visit)
  const problems: Partial<Record<MomentField, FieldProblem>> = {}
  if (eta !== null && etb !== null && etb < eta) problems.etb = { kind: 'etbBeforeEta' }
  if (etb !== null && etd !== null && etd < etb) problems.etd = { kind: 'etdBeforeEtb' }
  if (cutoff !== null && etb !== null && cutoff >= etb) problems.cutoff = { kind: 'cutoffNotBeforeEtb' }
  return problems
}

/** Lỗi của các ô `fields`. Thêm (`visit` null): kiểm mọi ô. Sửa: định dạng chỉ kiểm ô đã đổi (máy
 *  chủ chỉ kiểm trường được gửi); thứ tự kiểm trên bản sau khi sửa, nên đổi ETA sang sau ETB đã
 *  lưu thì lỗi ở ô ETB. */
export function checkValues(
  values: VisitFormValues,
  fields: readonly VisitField[],
  visit: VesselVisitOut | null,
): Partial<Record<VisitField, FieldProblem>> {
  const problems: Partial<Record<VisitField, FieldProblem>> = {}
  for (const field of fields) {
    if (visit && !isChanged(field, values, visit)) continue
    const problem = checkFormat(field, values)
    if (problem) problems[field] = problem
  }
  const schedule = checkSchedule(values, visit)
  for (const field of MOMENT_FIELDS) {
    const problem = schedule[field]
    if (problem && fields.includes(field) && !problems[field]) problems[field] = problem
  }
  return problems
}

// ---------------------------------------------------------------------------------------
// Thân request.
// ---------------------------------------------------------------------------------------

function momentPayload(value: string): string {
  const iso = fromAppDateTimeInput(value)
  if (iso === null) throw new Error('Ngày giờ chưa hợp lệ.')
  return iso
}

/** Thân POST /api/vessel-visits: chữ đã làm sạch, bến là số, ngày giờ ISO-8601 kèm `+07:00`.
 *  Chỉ gọi khi `checkValues` rỗng. */
export function createPayload(values: VisitFormValues): VesselVisitCreateIn {
  return {
    vessel_name: cleanVesselName(values.vessel_name),
    voyage_no: cleanVoyageNo(values.voyage_no),
    line: cleanLine(values.line),
    berth: Number(values.berth),
    eta: momentPayload(values.eta),
    etb: momentPayload(values.etb),
    etd: momentPayload(values.etd),
    cutoff: momentPayload(values.cutoff),
  }
}

/** Thân PATCH /api/vessel-visits/{id}: `version` đọc được lần trước, kèm các trường đã đổi
 *  (`isChanged`). Chỉ gọi khi `checkValues` rỗng. */
export function updatePayload(visit: VesselVisitOut, values: VisitFormValues): VesselVisitUpdateIn {
  const body: VesselVisitUpdateIn = { version: visit.version }
  for (const field of VISIT_FIELDS) {
    if (!isChanged(field, values, visit)) continue
    switch (field) {
      case 'vessel_name':
      case 'voyage_no':
      case 'line':
        body[field] = CLEANERS[field](values[field])
        break
      case 'berth':
        body.berth = Number(values.berth)
        break
      default:
        body[field] = momentPayload(values[field])
    }
  }
  return body
}

// ---------------------------------------------------------------------------------------
// Đường dẫn, đếm ngược.
// ---------------------------------------------------------------------------------------

/** id của chuyến trên đường dẫn trang sửa: số nguyên dương viết thường (không dấu, không số 0
 *  đầu), trong khoảng an toàn của số JS. Không thì null. */
export function parseVisitId(value: string): number | null {
  if (!/^[1-9][0-9]{0,15}$/.test(value)) return null
  const id = Number(value)
  return Number.isSafeInteger(id) ? id : null
}

/** Cut-off còn ≤ `warningHours` giờ (theo giờ máy chủ `now`) mà chưa qua: D4 hiện
 *  `chip-warning`. Chưa tới ngưỡng hay đã qua thì chữ thường. */
export function isCutoffNear(cutoff: string, now: number, warningHours: number): boolean {
  const remaining = Date.parse(cutoff) - now
  return remaining > 0 && remaining <= warningHours * 3_600_000
}
