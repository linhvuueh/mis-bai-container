// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/frame.test.ts, tsconfig.node.json không
// có alias `@/`) import file này.
import type { Role } from '../../client/types.gen.ts'

// Luật khung theo vai trò và độ rộng (UX-DR8; EXPERIENCE.md, bảng nav theo vai trò; story 3.2 phần
// C), hàm thuần. Hook đọc độ rộng ở src/features/shell/use-frame.ts.
//
// - Khách hàng, Điều độ/Quản trị, Quản lý: top bar máy tính (UX-DR7) ở mọi độ rộng.
// - GATE và Lái RTG: từ `WIDE_MIN_WIDTH` (máy tính: GATE ở nhà điều hành; Lái RTG mở R1 trên máy tính,
//   R1 máy tính ngày 01/12/2026) top bar có nav-pill; hẹp hơn (điện thoại ở làn, trong cabin) header
//   hiện trường có nút "Cài đặt".

/** Khung của màn: top bar máy tính (UX-DR7) hoặc header hiện trường (GATE, Lái RTG trên điện thoại). */
export type Frame = 'top-bar' | 'field'

/** Độ rộng cửa sổ (px) từ đó GATE và Lái RTG dùng khung máy tính; cùng mốc `lg` của Tailwind. */
export const WIDE_MIN_WIDTH = 1024

/** Media query của mốc trên, cho `matchMedia`. */
export const WIDE_QUERY = `(min-width: ${WIDE_MIN_WIDTH}px)`

/** Khung của vai trò khi cửa sổ hẹp (< 1024px) và khi rộng (≥ 1024px). */
const ROLE_FRAMES = {
  CUSTOMER: { narrow: 'top-bar', wide: 'top-bar' },
  GATE: { narrow: 'field', wide: 'top-bar' },
  RTG_OPERATOR: { narrow: 'field', wide: 'top-bar' },
  DISPATCHER_ADMIN: { narrow: 'top-bar', wide: 'top-bar' },
  MANAGER: { narrow: 'top-bar', wide: 'top-bar' },
} as const satisfies Record<Role, { narrow: Frame; wide: Frame }>

/** Khung của vai trò ở độ rộng hiện tại (`wide`: cửa sổ ≥ 1024px). */
export function frameFor(role: Role, wide: boolean): Frame {
  return ROLE_FRAMES[role][wide ? 'wide' : 'narrow']
}
