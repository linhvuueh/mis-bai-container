import type { CargoKind, GetYardOverviewData } from '@/client'

// Luật URL của D1 · Tổng quan bãi (một chỗ duy nhất): search params ↔ query của
// GET /api/yard/overview. Hàm thuần, không gọi API. Trang block `/bai/<mã>` dùng cùng search
// params, để link quay về D1 giữ nguyên bộ lọc và cách xem.
//
// Tên tham số viết kebab tiếng Việt như S3 (`loai-tac-nhan`, `tu`, `den`): `chuyen` (id chuyến),
// `pod`, `loai-hang`, `xem`. Mỗi bộ lọc là danh sách (chọn nhiều), gửi nguyên sang API
// (`vessel_visit_id`, `pod`, `kind`; trong cùng loại là OR, giữa các loại là AND). Router ghi
// danh sách dạng JSON (`?loai-hang=["RF","DG"]`) và đọc được cả dạng lặp (`?pod=A&pod=B`).

export interface YardSearch {
  /** Id chuyến tàu. */
  chuyen?: number[]
  /** Cảng đích. */
  pod?: string[]
  /** Loại hàng: GP, RF, DG. */
  'loai-hang'?: CargoKind[]
  /** Cách xem: `bang` là bảng; không có là sơ đồ heatmap. */
  xem?: 'bang'
}

export type YardFilterKey = 'chuyen' | 'pod' | 'loai-hang'

export type YardOverviewQuery = NonNullable<GetYardOverviewData['query']>

export const CARGO_KINDS: readonly CargoKind[] = ['GP', 'RF', 'DG']

/** Cận của máy chủ (mis/reporting/schemas.py `YardOverviewQuery`): tối đa 50 giá trị mỗi loại
 *  lọc, POD tối đa 20 ký tự, id chuyến từ 1 tới 2^53 − 1. */
const MAX_VALUES = 50
const MAX_POD_LENGTH = 20
const POSITIVE_INT_PATTERN = /^[1-9]\d*$/

/** `validateSearch` của `/bai` và `/bai/$code`: giá trị sai bị bỏ (id không phải số nguyên
 *  dương, loại hàng lạ, POD rỗng hay quá dài), trùng thì giữ một. Mọi khóa đều được ghi rõ, kể
 *  cả undefined, như `validateAuditSearch`. */
export function validateYardSearch(search: Record<string, unknown>): YardSearch {
  return {
    chuyen: asList(search.chuyen, asPositiveInt),
    pod: asList(search.pod, asPod),
    'loai-hang': asList(search['loai-hang'], asKind),
    xem: search.xem === 'bang' ? 'bang' : undefined,
  }
}

/** Query của GET /api/yard/overview cho search đã kiểm. */
export function toOverviewQuery(search: YardSearch): YardOverviewQuery {
  return {
    vessel_visit_id: search.chuyen,
    pod: search.pod,
    kind: search['loai-hang'],
  }
}

/** Có bộ lọc nào không (cách xem không tính). */
export function hasFilters(search: YardSearch): boolean {
  return Boolean(search.chuyen?.length || search.pod?.length || search['loai-hang']?.length)
}

/** Search sau khi thêm một giá trị vào bộ lọc `key`. */
export function withValue<K extends YardFilterKey>(search: YardSearch, key: K, value: ValueOf<K>): YardSearch {
  const current = (search[key] ?? []) as ValueOf<K>[]
  if (current.includes(value)) return search
  return { ...search, [key]: [...current, value] }
}

/** Search sau khi bỏ một giá trị khỏi bộ lọc `key` (hết giá trị thì bỏ hẳn tham số). */
export function withoutValue<K extends YardFilterKey>(search: YardSearch, key: K, value: ValueOf<K>): YardSearch {
  const rest = ((search[key] ?? []) as ValueOf<K>[]).filter((item) => item !== value)
  return { ...search, [key]: rest.length > 0 ? rest : undefined }
}

/** Search không còn bộ lọc nào, giữ cách xem. */
export function withoutFilters(search: YardSearch): YardSearch {
  return { ...search, chuyen: undefined, pod: undefined, 'loai-hang': undefined }
}

type ValueOf<K extends YardFilterKey> = NonNullable<YardSearch[K]>[number]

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

/** POD như máy chủ chuẩn hóa: bỏ khoảng trắng hai đầu, viết hoa. Router đọc `?pod=123` thành số
 *  nên số được đổi lại thành chuỗi. */
function asPod(value: unknown): string | undefined {
  const text = typeof value === 'number' ? String(value) : value
  if (typeof text !== 'string') return undefined
  const pod = text.trim().toUpperCase()
  return pod && pod.length <= MAX_POD_LENGTH ? pod : undefined
}

function asKind(value: unknown): CargoKind | undefined {
  return CARGO_KINDS.find((kind) => kind === value)
}
