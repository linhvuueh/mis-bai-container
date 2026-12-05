// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/imports.test.ts, tsconfig.node.json
// không có alias `@/`) import file này. types.gen.ts không import gì.
import type { ImportKindColumnOut, ImportOut, ImportRowOut } from '../../client/types.gen.ts'

// Luật ở máy khách của D8 · Import (hàm thuần, không gọi API): pha nào còn poll, kiểm file trước
// khi gửi, nội dung và lỗi của một dòng theo cột của mẫu, lọc và phân trang bảng xem trước.

/** Quyền của các nút import ở D4 (dòng `start_import` của ma trận quyền). */
export const START_IMPORT = 'start_import'

/** Mã loại import tàu/chuyến và danh sách dỡ/xếp (mis/operations/imports.py,
 *  mis/operations/vessel_list_imports.py), cho `?loai=` và đích "Xem …" của D8. */
export const VESSEL_VISITS_KIND = 'VESSEL_VISITS'
export const DISCHARGE_LIST_KIND = 'DISCHARGE_LIST'
export const LOAD_LIST_KIND = 'LOAD_LIST'

export type ImportPhase = ImportOut['phase']

/** Hai pha còn chạy ở worker: chỉ hai pha này được poll (AD-27). */
const ACTIVE_PHASES: ReadonlySet<ImportPhase> = new Set(['VALIDATING', 'COMMITTING'])

export function isActivePhase(phase: ImportPhase): boolean {
  return ACTIVE_PHASES.has(phase)
}

/** Đuôi file máy chủ nhận (mis/common/imports/reader.py). */
export const ACCEPTED_EXTENSIONS = ['.xlsx', '.csv'] as const
export const ACCEPT_ATTRIBUTE = ACCEPTED_EXTENSIONS.join(',')

export type FileProblem = 'extension' | 'size'

/** Lỗi của file trước khi gửi: đuôi không phải .xlsx/.csv, hoặc quá `maxBytes` (GET /api/meta
 *  `import_max_bytes`). Không có lỗi thì null. Số dòng chỉ máy chủ đếm được. */
export function fileProblem(file: { name: string; size: number }, maxBytes: number): FileProblem | null {
  const name = file.name.toLowerCase()
  if (!ACCEPTED_EXTENSIONS.some((extension) => name.endsWith(extension))) return 'extension'
  if (file.size > maxBytes) return 'size'
  return null
}

const BYTES_PER_KB = 1024
const BYTES_PER_MB = 1024 * 1024

/** Số MB của giới hạn (như câu của máy chủ: 5 * 1024 * 1024 byte là "5"). */
export function megabytes(bytes: number): number {
  return bytes / BYTES_PER_MB
}

/** Dung lượng file đã chọn theo đơn vị hợp nhất: B, KB hay MB. */
export function sizeParts(bytes: number): { unit: 'bytes' | 'kb' | 'mb'; value: number } {
  if (bytes < BYTES_PER_KB) return { unit: 'bytes', value: bytes }
  if (bytes < BYTES_PER_MB) return { unit: 'kb', value: bytes / BYTES_PER_KB }
  return { unit: 'mb', value: bytes / BYTES_PER_MB }
}

/** Giá trị một ô của dòng để hiện (chữ, số), hoặc null khi ô trống hay sai kiểu. */
export function cellText(value: unknown): string | null {
  if (value === null || value === undefined) return null
  if (typeof value === 'string') return value.trim() === '' ? null : value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return null
}

/** "Nội dung" của một dòng: giá trị hai cột đầu của mẫu, vd. ["MSC ANNA", "245N"]. */
export function rowContent(row: ImportRowOut, columns: readonly ImportKindColumnOut[]): string[] {
  return columns
    .slice(0, 2)
    .map((column) => cellText(row.values[column.field]))
    .filter((text): text is string => text !== null)
}

/** Tiêu đề cột của mẫu cho một trường (vd. `berth` → "Bến"); trường không có cột thì chính tên
 *  trường; lỗi không thuộc trường nào (`null`) thì null. */
export function columnHeader(field: string | null, columns: readonly ImportKindColumnOut[]): string | null {
  if (field === null) return null
  return columns.find((column) => column.field === field)?.header ?? field
}

/** Các trường lỗi của dòng theo tiêu đề cột, không trùng, theo thứ tự lỗi. */
export function errorHeaders(row: ImportRowOut, columns: readonly ImportKindColumnOut[]): string[] {
  const headers: string[] = []
  for (const error of row.errors) {
    const header = columnHeader(error.field, columns)
    if (header !== null && !headers.includes(header)) headers.push(header)
  }
  return headers
}

/** Mỗi lỗi một dòng: "Tiêu đề cột: câu" (lỗi không thuộc cột: chỉ câu). */
export function errorLines(row: ImportRowOut, columns: readonly ImportKindColumnOut[]): string[] {
  return row.errors.map((error) => {
    const header = columnHeader(error.field, columns)
    return header === null ? error.message : `${header}: ${error.message}`
  })
}

export function errorRows(rows: readonly ImportRowOut[]): ImportRowOut[] {
  return rows.filter((row) => row.status === 'ERROR')
}

export interface PreviewPage {
  rows: ImportRowOut[]
  /** Trang đang hiện (từ 1, đã kẹp trong khoảng có dòng). */
  page: number
  pageCount: number
  /** Vị trí dòng đầu của trang (từ 0). */
  offset: number
  /** Số dòng sau khi lọc. */
  count: number
}

/** Trang `page` (từ 1) của các dòng sau khi lọc, `pageSize` dòng một trang. Trang vượt quá thì
 *  kẹp về trang cuối có dòng. */
export function previewPage(
  rows: readonly ImportRowOut[],
  onlyErrors: boolean,
  page: number | undefined,
  pageSize: number,
): PreviewPage {
  const filtered = onlyErrors ? errorRows(rows) : [...rows]
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize))
  const current = Math.min(Math.max(1, page ?? 1), pageCount)
  const offset = (current - 1) * pageSize
  return {
    rows: filtered.slice(offset, offset + pageSize),
    page: current,
    pageCount,
    offset,
    count: filtered.length,
  }
}
