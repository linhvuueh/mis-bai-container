import type { Role } from '@/client'
import { INITIAL_PASSWORD_PATH, type Me } from '@/lib/me'

// Nguồn sự thật duy nhất cho màn đầu theo vai trò (UX-DR8, story 1.4): đường dẫn, h1, khung
// và mục menu. Đây là cấu hình giao diện, không phải bản chép ma trận quyền: các màn này
// chưa gọi API nào nên chưa có operation_id để tra `permissions`. Epic dựng màn thật thì
// thêm màn vào SCREENS (kèm vai trò được xem) và ẩn/hiện hành động theo `permissions`.

/** Khung của vai trò: top bar máy tính (UX-DR7) hoặc header hiện trường (GATE, Lái RTG). */
export type Frame = 'top-bar' | 'field'

interface Screen {
  /** Khóa i18n của h1 (cũng là nhãn mục menu và `document.title`). */
  titleKey: `shell.screens.${string}`
  /** Vai trò được mở màn; vai trò khác thấy X1 "không có quyền". */
  roles: readonly Role[]
  /** Màn máy tính: `page` tối đa 1240px (cổng khách hàng), `full` rộng hết khung. */
  width?: 'page' | 'full'
}

/** Các màn đã có, theo thứ tự mục menu. */
export const SCREENS = {
  '/giao-dich': { titleKey: 'shell.screens.giao-dich', roles: ['CUSTOMER'], width: 'page' },
  '/cong': { titleKey: 'shell.screens.cong', roles: ['GATE'] },
  '/cabin': { titleKey: 'shell.screens.cabin', roles: ['RTG_OPERATOR'] },
  '/bai': { titleKey: 'shell.screens.bai', roles: ['DISPATCHER_ADMIN'], width: 'full' },
  '/bao-cao': { titleKey: 'shell.screens.bao-cao', roles: ['MANAGER'], width: 'full' },
} as const satisfies Record<string, Screen>

export type ScreenPath = keyof typeof SCREENS

/** Màn đầu và khung của từng vai trò (K1, màn đầu GATE, R1, D1, S1). */
export const ROLE_SHELLS = {
  CUSTOMER: { home: '/giao-dich', frame: 'top-bar' },
  GATE: { home: '/cong', frame: 'field' },
  RTG_OPERATOR: { home: '/cabin', frame: 'field' },
  DISPATCHER_ADMIN: { home: '/bai', frame: 'top-bar' },
  MANAGER: { home: '/bao-cao', frame: 'top-bar' },
} as const satisfies Record<Role, { home: ScreenPath; frame: Frame }>

export type HomePath = (typeof ROLE_SHELLS)[Role]['home']

export function homePathFor(role: Role): HomePath {
  return ROLE_SHELLS[role].home
}

/** Màn sau đăng nhập: còn cờ thì bước "Đặt mật khẩu mới", không thì màn đầu của vai trò. */
export function pathAfterLogin(me: Me): typeof INITIAL_PASSWORD_PATH | HomePath {
  return me.must_change_password ? INITIAL_PASSWORD_PATH : homePathFor(me.role)
}

export function frameFor(role: Role): Frame {
  return ROLE_SHELLS[role].frame
}

/** Độ rộng vùng nội dung của màn (mặc định `full`). */
export function screenWidth(path: ScreenPath): 'page' | 'full' {
  const screen: Screen = SCREENS[path]
  return screen.width ?? 'full'
}

export function canView(path: ScreenPath, role: Role): boolean {
  return (SCREENS[path].roles as readonly Role[]).includes(role)
}

/** Mục menu của vai trò: chỉ các màn đã có mà vai trò được xem (không có mục xám). */
export function navItemsFor(role: Role): ScreenPath[] {
  return (Object.keys(SCREENS) as ScreenPath[]).filter((path) => canView(path, role))
}
