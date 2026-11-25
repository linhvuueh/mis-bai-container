import type { ListContainersData, Stage, VisitOrdering } from '@/client'
import { isContainerSearch, normalizeContainerNumber } from '@/lib/container-number'

// Luật URL của D7 · Container, chế độ danh sách (một chỗ duy nhất): search params ↔ query của
// GET /api/containers. Hàm thuần, không gọi API. Tên tham số viết kebab tiếng Việt như D1
// (src/features/yard-overview/search.ts): `so` (đoạn số container) → `q`, `giai-doan` (nhiều) →
// `stage`, `chuyen` (nhiều) → `vessel_visit_id`, `bi-giu` (`co`/`khong`) → `held`, `sap-xep` →
// `ordering`, `trang` (từ 1, 50 dòng một trang) → `offset`. Giá trị sai bị bỏ, như các màn khác.

export interface ContainerSearch {
  /** Đoạn số container đã chuẩn hóa (liền, chữ hoa), 1-11 chữ cái không dấu hoặc chữ số. */
  so?: string
  'giai-doan'?: Stage[]
  /** Id chuyến tàu. */
  chuyen?: number[]
  'bi-giu'?: HeldFilter
  'sap-xep'?: VisitOrdering
  /** Trang đang xem, từ 2 (trang 1 là không có tham số). */
  trang?: number
}

export type HeldFilter = 'co' | 'khong'

export type ContainerListQuery = NonNullable<ListContainersData['query']>

export const STAGES: readonly Stage[] = ['EXPECTED', 'IN_YARD', 'ON_TRUCK', 'DEPARTED', 'VOID']
export const ORDERINGS: readonly VisitOrdering[] = ['-created_at', 'created_at', 'number', '-number']
/** Thứ tự mặc định của máy chủ (tạo lượt mới nhất trước). */
export const DEFAULT_ORDERING: VisitOrdering = '-created_at'
const HELD_FILTERS: readonly HeldFilter[] = ['co', 'khong']

/** Số dòng một trang. */
export const PAGE_SIZE = 50
/** Cận của máy chủ (mis/reporting/schemas.py `ContainerListQuery`): tối đa 50 giá trị mỗi loại lọc. */
const MAX_VALUES = 50
const POSITIVE_INT_PATTERN = /^[1-9]\d*$/
/** Trang lớn nhất còn cho `offset` là số nguyên an toàn của JavaScript. */
const MAX_PAGE = Math.floor(Number.MAX_SAFE_INTEGER / PAGE_SIZE)

/** `validateSearch` của `/container`: giá trị sai bị bỏ, trùng thì giữ một. Mọi khóa đều được
 *  ghi rõ, kể cả undefined, như `validateYardSearch`. */
export function validateContainerSearch(search: Record<string, unknown>): ContainerSearch {
  const page = asPositiveInt(search.trang)
  return {
    so: asFragment(search.so),
    'giai-doan': asList(search['giai-doan'], asStage),
    chuyen: asList(search.chuyen, asPositiveInt),
    'bi-giu': HELD_FILTERS.find((value) => value === search['bi-giu']),
    'sap-xep': ORDERINGS.find((value) => value === search['sap-xep']),
    trang: page !== undefined && page > 1 && page <= MAX_PAGE ? page : undefined,
  }
}

/** Query của GET /api/containers cho search đã kiểm. */
export function toContainerQuery(search: ContainerSearch): ContainerListQuery {
  return {
    q: search.so,
    stage: search['giai-doan'],
    vessel_visit_id: search.chuyen,
    held: search['bi-giu'] === undefined ? undefined : search['bi-giu'] === 'co',
    ordering: search['sap-xep'],
    limit: PAGE_SIZE,
    offset: pageOffset(search.trang),
  }
}

/** Vị trí dòng đầu của trang (từ 0). */
export function pageOffset(page: number | undefined): number {
  return ((page ?? 1) - 1) * PAGE_SIZE
}

/** Có bộ lọc nào không (thứ tự và trang không tính). */
export function hasFilters(search: ContainerSearch): boolean {
  return Boolean(search.so || search['giai-doan']?.length || search.chuyen?.length || search['bi-giu'])
}

/** Search không còn bộ lọc nào, giữ thứ tự, về trang đầu. */
export function withoutFilters(search: ContainerSearch): ContainerSearch {
  return { ...search, so: undefined, 'giai-doan': undefined, chuyen: undefined, 'bi-giu': undefined, trang: undefined }
}

/** Search sau khi đổi lọc hay thứ tự: luôn về trang đầu. */
export function withChange(search: ContainerSearch, patch: Partial<ContainerSearch>): ContainerSearch {
  return { ...search, ...patch, trang: undefined }
}

export type ListFilterKey = 'giai-doan' | 'chuyen'
type ValueOf<K extends ListFilterKey> = NonNullable<ContainerSearch[K]>[number]

/** Search sau khi thêm một giá trị vào bộ lọc nhiều giá trị `key`. */
export function withValue<K extends ListFilterKey>(search: ContainerSearch, key: K, value: ValueOf<K>): ContainerSearch {
  const current = (search[key] ?? []) as ValueOf<K>[]
  if (current.includes(value)) return search
  return withChange(search, { [key]: [...current, value] })
}

/** Search sau khi bỏ một giá trị khỏi bộ lọc `key` (hết giá trị thì bỏ hẳn tham số). */
export function withoutValue<K extends ListFilterKey>(search: ContainerSearch, key: K, value: ValueOf<K>): ContainerSearch {
  const rest = ((search[key] ?? []) as ValueOf<K>[]).filter((item) => item !== value)
  return withChange(search, { [key]: rest.length > 0 ? rest : undefined })
}

/** Danh sách từ một giá trị hay một mảng; bỏ giá trị sai, bỏ trùng, tối đa MAX_VALUES. Rỗng thì
 *  undefined. */
function asList<T>(value: unknown, parse: (item: unknown) => T | undefined): T[] | undefined {
  const items = Array.isArray(value) ? value : value === undefined ? [] : [value]
  const result: T[] = []
  for (const item of items) {
    const parsed = parse(item)
    if (parsed !== undefined && !result.includes(parsed)) result.push(parsed)
    if (result.length >= MAX_VALUES) break
  }
  return result.length > 0 ? result : undefined
}

function asPositiveInt(value: unknown): number | undefined {
  if (typeof value === 'number') return Number.isSafeInteger(value) && value > 0 ? value : undefined
  if (typeof value === 'string' && POSITIVE_INT_PATTERN.test(value)) {
    const parsed = Number(value)
    return Number.isSafeInteger(parsed) ? parsed : undefined
  }
  return undefined
}

function asStage(value: unknown): Stage | undefined {
  return STAGES.find((stage) => stage === value)
}

/** Đoạn số container như máy chủ chuẩn hóa (bỏ khoảng trắng, viết hoa). Router đọc giá trị dạng
 *  JSON (`?so=759` gõ tay thành số 759) nên số được đổi lại thành chuỗi; chuỗi do router ghi thì
 *  luôn đọc lại đúng chuỗi. */
function asFragment(value: unknown): string | undefined {
  const text = typeof value === 'number' ? String(value) : value
  if (typeof text !== 'string' || !isContainerSearch(text)) return undefined
  return normalizeContainerNumber(text)
}
