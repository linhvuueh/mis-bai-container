import type { BlockDirection, SpecialZone } from '@/client'

// Thứ tự lựa chọn và nhãn của hai thuộc tính loại khu (D9, S3). Nhãn tiếng Việt nằm ở file dịch:
// `blocks.directions.<giá trị>` (Xuất, Nhập, Rỗng) và `blocks.zones.<giá trị>` (Không, Reefer,
// DG); S3 dùng cùng hai nhóm đó cho giá trị trước/sau của nhật ký block.

/** Hướng hàng, theo thứ tự của ô chọn. */
export const DIRECTIONS = ['EXPORT', 'IMPORT', 'EMPTY'] as const satisfies readonly BlockDirection[]

/** Khu đặc biệt, theo thứ tự của ô chọn. */
export const SPECIAL_ZONES = ['NONE', 'REEFER', 'DG'] as const satisfies readonly SpecialZone[]

export function isDirection(value: string): value is BlockDirection {
  return (DIRECTIONS as readonly string[]).includes(value)
}

export function isSpecialZone(value: string): value is SpecialZone {
  return (SPECIAL_ZONES as readonly string[]).includes(value)
}
