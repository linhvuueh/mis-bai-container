import type { Role } from '@/client'
import { INITIAL_PASSWORD_PATH, type Me } from '@/lib/me'
import { internalNextPath } from '@/lib/session'

// Nguồn sự thật duy nhất cho các màn theo vai trò (UX-DR8, story 1.4): đường dẫn, h1, khung
// và mục menu. Đây là cấu hình giao diện, không phải bản chép ma trận quyền: màn đầu chưa
// gọi API nào nên chưa có operation_id để tra `permissions`. Epic dựng màn thật thì thêm
// màn vào SCREENS (kèm vai trò được xem, khớp ma trận quyền của API màn đó gọi) và ẩn/hiện
// hành động theo `permissions`.

// Khung của màn (top bar hay header hiện trường) theo vai trò và độ rộng: src/features/shell/frame.ts
// (luật) và use-frame.ts (hook).

/** Nhóm nhiều màn dưới một mục menu, có subnav riêng (UX-DR7, UX-DR8). */
export const NAV_GROUPS = {
  // Trang Quản trị: subnav dọc 240px (src/features/admin/admin-frame.tsx).
  'quan-tri': { path: '/quan-tri', labelKey: 'shell.groups.quan-tri' },
} as const satisfies Record<string, { path: string; labelKey: `shell.groups.${string}` }>

export type NavGroup = keyof typeof NAV_GROUPS

interface Screen {
  /** Khóa i18n của h1 (cũng là nhãn mục menu, mục subnav và `document.title`). */
  titleKey: `shell.screens.${string}`
  /** Vai trò được mở màn; vai trò khác thấy X1 "không có quyền". */
  roles: readonly Role[]
  /** Màn máy tính: `page` tối đa 1240px (cổng khách hàng), `full` rộng hết khung. */
  width?: 'page' | 'full'
  /** Màn thuộc nhóm: không có mục menu riêng mà là một mục trong subnav của nhóm. */
  group?: NavGroup
  /** Các đường dẫn con (trang tạo, trang sửa) thuộc màn này: cùng vai trò, cùng mục đang
   *  chọn, dùng được làm `next` sau đăng nhập. */
  nested?: true
}

/** Các màn đã có, theo thứ tự mục menu (mục của nhóm đứng ở vị trí màn đầu tiên của nhóm). */
export const SCREENS = {
  // K1 · Giao dịch (story 3.1 phần B): cùng vai trò với dòng `create_gate_transaction` của ma trận
  // quyền (API `list_gate_transactions` còn cho GATE, Điều độ/Quản trị, Quản lý, nhưng màn của họ ở
  // story 3.2 và sau). K2 /giao-dich/dang-ky là trang con (`nested`): mục "Giao dịch" vẫn đang chọn.
  '/giao-dich': { titleKey: 'shell.screens.giao-dich', roles: ['CUSTOMER'], width: 'page', nested: true },
  // K3 · Lượt xe (story 3.3), mục thứ hai của Khách hàng ("Giao dịch · Lượt xe"): danh sách /luot-xe
  // (đọc `list_gate_transactions`) và một lượt /luot-xe/<mã LX> (trang con, `nested`; đọc
  // `get_truck_visit`). Hai API còn cho GATE, Điều độ/Quản trị, Quản lý, nhưng màn của họ (D6) ở
  // epic sau.
  '/luot-xe': { titleKey: 'shell.screens.luot-xe', roles: ['CUSTOMER'], width: 'page', nested: true },
  // G1 · Chờ duyệt (story 3.2 phần B), màn đầu của GATE ở mọi độ rộng cho tới Epic 5: cùng vai trò
  // với các dòng `approve_gate_transaction`, `reject_gate_transaction` của ma trận quyền. Hồ sơ
  // /cho-duyet/<id> là trang con (`nested`). Mục "Chờ duyệt (n)" ở menu toàn màn hiện trường
  // (src/features/shell/field-header.tsx) và ở nav-pill của top bar khi GATE dùng máy tính (story 3.2
  // phần C, src/features/shell/top-bar.tsx). `width` chỉ dùng ở khung máy tính.
  '/cho-duyet': { titleKey: 'shell.screens.cho-duyet', roles: ['GATE'], width: 'page', nested: true },
  // Đã xử lý (story 3.2 phần D), ngay sau "Chờ duyệt": GATE xem lại giao dịch đã duyệt hoặc từ chối,
  // mới xử lý trước, lọc "Của tôi / Tất cả" (`?loc=cua-toi`). Chỉ đọc `list_gate_transactions` (API còn
  // cho Khách hàng, Điều độ/Quản trị, Quản lý, nhưng màn này chỉ của GATE; S3 Nhật ký không mở cho
  // GATE). Không phải màn đầu: GATE vẫn vào /cho-duyet.
  '/da-xu-ly': { titleKey: 'shell.screens.da-xu-ly', roles: ['GATE'], width: 'page' },
  // G5 · Container (story 3.4 phần B), ngay sau "Đã xử lý": GATE tra một số container (ô số dùng
  // chung), kết quả /tra-cuu-container/<số> là trang con (`nested`; đọc `get_container`). Cờ hải quan
  // và gỡ cảnh báo theo `me.permissions` (`set_customs_status`, `resolve_container_alert`). API
  // `get_container` còn cho Điều độ/Quản trị và Quản lý, nhưng màn của họ là D7 (/container).
  '/tra-cuu-container': { titleKey: 'shell.screens.tra-cuu-container', roles: ['GATE'], width: 'page', nested: true },
  '/cabin': { titleKey: 'shell.screens.cabin', roles: ['RTG_OPERATOR'] },
  // D1 · Tổng quan bãi (story 2.7): tập vai trò của dòng `get_yard_overview` trong ma trận quyền,
  // trừ GATE và Lái RTG (màn của họ ở Epic 4, 5). Quản lý chỉ xem (màn chỉ đọc). D2 (story 2.8):
  // trang block /bai/<mã> và mặt cắt /bai/<mã>/<bay> là trang con (`nested`).
  '/bai': {
    titleKey: 'shell.screens.bai',
    roles: ['DISPATCHER_ADMIN', 'MANAGER'],
    width: 'full',
    nested: true,
  },
  // D7 · Container (story 2.9): danh sách /container và trang một số /container/<số> (`nested`).
  // Chỉ Điều độ/Quản trị và Quản lý (API `list_containers`, `get_container` còn cho GATE, nhưng
  // màn của GATE là G5 /tra-cuu-container). Ô tìm ở top bar chỉ hiện với vai trò xem được màn này.
  '/container': {
    titleKey: 'shell.screens.container',
    roles: ['DISPATCHER_ADMIN', 'MANAGER'],
    width: 'full',
    nested: true,
  },
  '/bao-cao': { titleKey: 'shell.screens.bao-cao', roles: ['MANAGER'], width: 'full' },
  // S3 · Nhật ký (story 1.6): cùng tập vai trò với dòng `list_audit_entries` của ma trận quyền.
  '/nhat-ky': { titleKey: 'shell.screens.nhat-ky', roles: ['DISPATCHER_ADMIN', 'MANAGER'], width: 'full' },
  // D4 · Tàu/chuyến (story 2.3), mục đầu của Quản trị (trước "Cấu hình bãi" theo thứ tự UX), nơi
  // /quan-tri chuyển tới. Màn chỉ cho Điều độ/Quản trị và Quản lý (API `list_vessel_visits` còn
  // cho Khách hàng, GATE, nhưng màn của họ ở Epic 3). Quản lý chỉ xem; nút "Thêm chuyến", link
  // "Sửa" và trang con theo `me.permissions` (`create_vessel_visit`, `update_vessel_visit`).
  '/quan-tri/tau-chuyen': {
    titleKey: 'shell.screens.tau-chuyen',
    roles: ['DISPATCHER_ADMIN', 'MANAGER'],
    width: 'full',
    group: 'quan-tri',
    nested: true,
  },
  // D8 · Import (story 2.10 phần C), ngay sau "Tàu/chuyến" (thứ tự UX: D4, D8, D9, D10, D11): chỉ
  // Điều độ/Quản trị, cùng tập vai trò với các dòng `start_import`, `get_import`, `commit_import`
  // của ma trận quyền. Lần import, loại, bộ lọc và trang nằm trong search params.
  '/quan-tri/import': {
    titleKey: 'shell.screens.import',
    roles: ['DISPATCHER_ADMIN'],
    width: 'full',
    group: 'quan-tri',
    nested: true,
  },
  // D9 · Cấu hình bãi (story 2.1), sau "Tàu/chuyến", trước "Thiết bị" và "Tài khoản": cùng tập
  // vai trò với dòng `list_blocks` của ma trận quyền. Quản lý chỉ xem; nút nạp, link "Sửa" và
  // trang sửa theo `me.permissions` (`load_default_blocks`, `update_block_layout`).
  '/quan-tri/cau-hinh-bai': {
    titleKey: 'shell.screens.cau-hinh-bai',
    roles: ['DISPATCHER_ADMIN', 'MANAGER'],
    width: 'full',
    group: 'quan-tri',
    nested: true,
  },
  // D10 · Thiết bị (story 2.2), sau "Cấu hình bãi", trước "Tài khoản": cùng tập vai trò với dòng
  // `list_equipment` của ma trận quyền. Quản lý chỉ xem; nút thao tác và trang con theo
  // `me.permissions` (`create_equipment`, `update_equipment`, `set_equipment_status`,
  // `assign_rtg_blocks`).
  '/quan-tri/thiet-bi': {
    titleKey: 'shell.screens.thiet-bi',
    roles: ['DISPATCHER_ADMIN', 'MANAGER'],
    width: 'full',
    group: 'quan-tri',
    nested: true,
  },
  // D11 · Tài khoản (story 1.7), trong Quản trị: cùng tập vai trò với các dòng
  // `list_accounts`, `get_account`, `create_account`, `update_account` của ma trận quyền.
  '/quan-tri/tai-khoan': {
    titleKey: 'shell.screens.tai-khoan',
    roles: ['DISPATCHER_ADMIN'],
    width: 'full',
    group: 'quan-tri',
    nested: true,
  },
} as const satisfies Record<string, Screen>

export type ScreenPath = keyof typeof SCREENS

/** Màn đầu của từng vai trò (K1, màn đầu GATE, R1, D1, S1), ở mọi độ rộng. */
export const ROLE_SHELLS = {
  CUSTOMER: { home: '/giao-dich' },
  GATE: { home: '/cho-duyet' },
  RTG_OPERATOR: { home: '/cabin' },
  DISPATCHER_ADMIN: { home: '/bai' },
  // Quản lý vào D1 cho tới khi có S1 (Epic 8); /bao-cao vẫn là một mục menu.
  MANAGER: { home: '/bai' },
} as const satisfies Record<Role, { home: ScreenPath }>

export type HomePath = (typeof ROLE_SHELLS)[Role]['home']

export function homePathFor(role: Role): HomePath {
  return ROLE_SHELLS[role].home
}

/** Nơi đến sau đăng nhập, dùng được cho cả `navigate()` lẫn `redirect()`. Về `next`: router
 *  đi theo `href` (giữ cả query), `to` là màn của nó (kiểu của router đòi có `to`). */
export type LoginDestination =
  | { to: typeof INITIAL_PASSWORD_PATH; search: { next?: string }; replace: true }
  | { to: ScreenPath; href?: string; replace: true }

/** `next` (story 1.5, quay lại đúng chỗ sau khi hết phiên) dùng được cho vai trò này: đường
 *  dẫn nội bộ (`internalNextPath`) của một màn đã có (kể cả trang con của màn `nested`) mà
 *  vai trò xem được. Đường dẫn của nhóm (`/quan-tri`) là màn đầu tiên của nhóm mà vai trò
 *  xem được. Không thì null. */
export function nextScreenFor(next: unknown, role: Role): { to: ScreenPath; href: string } | null {
  const href = internalNextPath(next)
  if (!href) return null
  const pathname = href.split(/[?#]/, 1)[0]
  const group = groupOfPath(pathname)
  if (group) {
    const first = groupScreensFor(group, role)[0]
    return first ? { to: first, href: first } : null
  }
  const screen = screenForPath(pathname)
  return screen && canView(screen, role) ? { to: screen, href } : null
}

function isScreenPath(path: string): path is ScreenPath {
  return Object.hasOwn(SCREENS, path)
}

/** Màn chứa đường dẫn: chính nó, hoặc màn `nested` mà đường dẫn nằm dưới. */
export function screenForPath(pathname: string): ScreenPath | null {
  if (isScreenPath(pathname)) return pathname
  const screens = Object.keys(SCREENS) as ScreenPath[]
  return (
    screens.find((path) => {
      const screen: Screen = SCREENS[path]
      return screen.nested === true && isUnder(pathname, path)
    }) ?? null
  )
}

/** `pathname` là `prefix` hoặc nằm dưới nó (theo đoạn, `/quan-tri-x` không nằm dưới `/quan-tri`). */
export function isUnder(pathname: string, prefix: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`)
}

/** Nhóm có đường dẫn đúng bằng `pathname` (trang chuyển hướng của nhóm). */
function groupOfPath(pathname: string): NavGroup | null {
  const groups = Object.keys(NAV_GROUPS) as NavGroup[]
  return groups.find((group) => NAV_GROUPS[group].path === pathname) ?? null
}

/** Các màn của nhóm mà vai trò xem được, theo thứ tự (mục subnav; màn đầu tiên là nơi đường
 *  dẫn của nhóm chuyển tới). Rỗng thì vai trò không có mục menu của nhóm. */
export function groupScreensFor(group: NavGroup, role: Role): ScreenPath[] {
  return (Object.keys(SCREENS) as ScreenPath[]).filter((path) => {
    const screen: Screen = SCREENS[path]
    return screen.group === group && canView(path, role)
  })
}

/** Màn sau đăng nhập: còn cờ thì bước "Đặt mật khẩu mới" (mang theo `next` để lưu xong thì
 *  về đó); không thì `next` nếu vai trò xem được (`nextScreenFor`), còn lại là màn đầu của
 *  vai trò. */
export function pathAfterLogin(me: Me, next?: unknown): LoginDestination {
  if (me.must_change_password) {
    return { to: INITIAL_PASSWORD_PATH, search: { next: internalNextPath(next) ?? undefined }, replace: true }
  }
  const screen = nextScreenFor(next, me.role)
  return screen ? { ...screen, replace: true } : { to: homePathFor(me.role), replace: true }
}

/** Độ rộng vùng nội dung của màn (mặc định `full`). */
export function screenWidth(path: ScreenPath): 'page' | 'full' {
  const screen: Screen = SCREENS[path]
  return screen.width ?? 'full'
}

export function canView(path: ScreenPath, role: Role): boolean {
  return (SCREENS[path].roles as readonly Role[]).includes(role)
}

export interface NavItem {
  /** Khóa React: đường dẫn màn, hoặc tên nhóm. */
  key: string
  /** Nơi link tới: màn, hoặc màn đầu tiên của nhóm mà vai trò xem được. */
  to: ScreenPath
  labelKey: (typeof SCREENS)[ScreenPath]['titleKey'] | (typeof NAV_GROUPS)[NavGroup]['labelKey']
  /** Mục đang chọn với mọi đường dẫn dưới tiền tố này (nhóm, màn `nested`). */
  prefix?: string
}

/** Mục menu của vai trò: chỉ các màn đã có mà vai trò được xem (không có mục xám). Các màn
 *  của một nhóm gộp thành một mục nhãn riêng, đặt ở vị trí màn đầu tiên của nhóm; nhóm không
 *  có màn nào vai trò xem được thì không có mục. */
export function navItemsFor(role: Role): NavItem[] {
  const items: NavItem[] = []
  for (const path of Object.keys(SCREENS) as ScreenPath[]) {
    if (!canView(path, role)) continue
    const screen: Screen = SCREENS[path]
    if (screen.group) {
      const group = NAV_GROUPS[screen.group]
      if (!items.some((item) => item.key === screen.group)) {
        items.push({ key: screen.group, to: path, labelKey: group.labelKey, prefix: group.path })
      }
      continue
    }
    items.push({ key: path, to: path, labelKey: SCREENS[path].titleKey, prefix: screen.nested ? path : undefined })
  }
  return items
}
