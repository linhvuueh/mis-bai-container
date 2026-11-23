import type { EquipmentCreateIn, EquipmentOut, EquipmentStatus, EquipmentType, EquipmentUpdateIn } from '@/client'
import { BLOCK_CODES } from '@/features/blocks/rules'

// Luật phía máy khách của thiết bị (D10, story 2.2), hàm thuần. Chép từ luật gốc ở máy chủ
// (mis/catalog/rules/equipment.py): máy chủ vẫn kết luận (kể cả mã trùng: 422 ở `code`); máy
// khách chỉ chặn sớm để lỗi hiện dưới ô mã mà không phải gửi.
//
// Tên trường là tên của API (lỗi theo trường của máy chủ dùng cùng tên).

/** operation_id trong `me.permissions` (ma trận quyền ở máy chủ): Quản lý không có bốn quyền
 *  này nên không thấy nút thao tác và không mở được trang con. */
export const CREATE_EQUIPMENT = 'create_equipment'
export const UPDATE_EQUIPMENT = 'update_equipment'
export const SET_EQUIPMENT_STATUS = 'set_equipment_status'
export const ASSIGN_RTG_BLOCKS = 'assign_rtg_blocks'

/** Loại, theo thứ tự của ô chọn (cũng là thứ tự máy chủ trả: STS trước RTG). Nhãn tiếng Việt
 *  ở file dịch: `equipment.types.<giá trị>`; S3 dùng cùng nhóm đó. */
export const EQUIPMENT_TYPES = ['STS', 'RTG'] as const satisfies readonly EquipmentType[]

export function isEquipmentType(value: string): value is EquipmentType {
  return (EQUIPMENT_TYPES as readonly string[]).includes(value)
}

// ---------------------------------------------------------------------------------------
// Mã thiết bị: bỏ khoảng trắng đầu/cuối, viết hoa, rồi chữ hoa không dấu, số, `-`, 2-20 ký tự.
// ---------------------------------------------------------------------------------------

export const CODE_MIN_LENGTH = 2
export const CODE_MAX_LENGTH = 20
const CODE_PATTERN = new RegExp(`^[A-Z0-9-]{${CODE_MIN_LENGTH},${CODE_MAX_LENGTH}}$`)

function isAscii(text: string): boolean {
  return Array.from(text).every((character) => character.charCodeAt(0) < 128)
}

/** Mã như máy chủ sẽ lưu (`clean_code`): bỏ khoảng trắng đầu/cuối, viết hoa. Chỉ viết hoa khi
 *  chuỗi toàn ký tự ASCII: viết hoa ký tự lạ có thể ra chữ ASCII ("ß" thành "SS"), làm một mã
 *  sai lọt qua kiểm định dạng. */
export function cleanCode(raw: string): string {
  const stripped = raw.trim()
  return isAscii(stripped) ? stripped.toUpperCase() : stripped
}

export type CodeProblem = 'required' | 'invalid'

/** Lỗi của một mã đã qua `cleanCode` (`check_code`); null là hợp lệ. */
export function checkCode(code: string): CodeProblem | null {
  if (code === '') return 'required'
  return CODE_PATTERN.test(code) ? null : 'invalid'
}

/** `value` đúng là một mã thiết bị như máy chủ lưu (chữ hoa, đúng định dạng): tham số đường dẫn
 *  của trang sửa và trang gán block. */
export function isEquipmentCode(value: string): boolean {
  return CODE_PATTERN.test(value)
}

// ---------------------------------------------------------------------------------------
// Form thêm, sửa.
// ---------------------------------------------------------------------------------------

export type EquipmentField = 'code' | 'type'

/** Giá trị đang nhập: mã là chuỗi trong ô; loại là giá trị enum, rỗng khi chưa chọn. */
export interface EquipmentFormValues {
  code: string
  type: EquipmentType | ''
}

export const EMPTY_VALUES: EquipmentFormValues = { code: '', type: '' }

export type FieldProblem = CodeProblem

/** Lỗi theo ô. Sửa: chỉ ô mã (loại chỉ đọc). */
export function checkValues(
  values: EquipmentFormValues,
  fields: readonly EquipmentField[],
): Partial<Record<EquipmentField, FieldProblem>> {
  const problems: Partial<Record<EquipmentField, FieldProblem>> = {}
  if (fields.includes('code')) {
    const problem = checkCode(cleanCode(values.code))
    if (problem) problems.code = problem
  }
  if (fields.includes('type') && !isEquipmentType(values.type)) problems.type = 'required'
  return problems
}

/** Thân POST /api/equipment. Chỉ gọi khi `checkValues` rỗng. */
export function createPayload(values: EquipmentFormValues): EquipmentCreateIn {
  if (!isEquipmentType(values.type)) throw new Error('Chưa chọn loại thiết bị.')
  return { code: cleanCode(values.code), type: values.type }
}

/** Thân PATCH /api/equipment/{code}: `version` đọc được lần trước, kèm mã mới khi mã đổi (so
 *  sau `cleanCode`, nên chỉ khác hoa thường hay khoảng trắng là không đổi). */
export function updatePayload(equipment: EquipmentOut, values: EquipmentFormValues): EquipmentUpdateIn {
  const code = cleanCode(values.code)
  return code === equipment.code ? { version: equipment.version } : { version: equipment.version, code }
}

// ---------------------------------------------------------------------------------------
// Block phụ trách.
// ---------------------------------------------------------------------------------------

/** Các mã block theo vị trí F1…F12 rồi H1…H12 (thứ tự máy chủ trả và lưu), bỏ mã trùng. */
export function sortedBlocks(codes: Iterable<string>): string[] {
  const chosen = new Set(codes)
  const known = BLOCK_CODES.filter((code) => chosen.has(code))
  // Mã ngoài 24 mã (không có trong bãi): giữ ở cuối để máy chủ trả 422 thay vì mất lặng lẽ.
  const unknown = [...chosen].filter((code) => !BLOCK_CODES.includes(code))
  return [...known, ...unknown]
}

/** Block đang do RTG khác phụ trách: mã block → mã RTG, bỏ qua RTG `except`. */
export function blockOwners(items: readonly EquipmentOut[], except: string): Map<string, string> {
  const owners = new Map<string, string>()
  for (const item of items) {
    if (item.type !== 'RTG' || item.code === except) continue
    for (const block of item.blocks) owners.set(block, item.code)
  }
  return owners
}

/** Trạng thái đích khi bấm nút đổi trạng thái của một dòng. */
export function nextStatus(status: EquipmentStatus): EquipmentStatus {
  return status === 'ACTIVE' ? 'MAINTENANCE' : 'ACTIVE'
}
