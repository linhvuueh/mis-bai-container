// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/screens.test.ts, tsconfig.node.json không
// có alias `@/`) import file này. Giữ file thuần: màn sau đăng nhập (`pathAfterLogin`, cần
// src/lib/session.ts) ở src/features/shell/after-login.ts.
import type { LaneOut, Role } from '../../client/types.gen.ts'
import { GATE_LANE_HOMES, LANE_PICKER_PATH, laneAllowsScreen } from '../gate-lane/rules.ts'

// Nguồn sự thật duy nhất cho các màn theo vai trò (UX-DR8, story 1.4): đường dẫn, h1, khung
// và mục menu. Đây là cấu hình giao diện, không phải bản chép ma trận quyền: màn đầu chưa
// gọi API nào nên chưa có operation_id để tra `permissions`. Epic dựng màn thật thì thêm
// màn vào SCREENS (kèm vai trò được xem, khớp ma trận quyền của API màn đó gọi) và ẩn/hiện
// hành động theo `permissions`.

// Khung của màn (top bar hay header hiện trường) theo vai trò và độ rộng: src/features/shell/frame.ts
// (luật) và use-frame.ts (hook). Mục menu (`navItemsFor`) và màn đầu (`homePathFor`) cũng theo độ
// rộng: `wide` là cửa sổ ≥ 1024px (`WIDE_QUERY` của frame.ts).
//
// Làn cổng (story 5.1 phần B): GATE trên điện thoại phải chọn làn trước (`/chon-lan`, `PAGES.gateLane`);
// màn đầu khi đã có làn theo chiều làn (`GATE_LANE_HOMES` của src/features/gate-lane/rules.ts). Chuyển
// hướng khi chưa có làn: src/features/shell/guard.ts và after-login.ts.

/** Nhóm nhiều màn dưới một mục menu, có subnav riêng (UX-DR7, UX-DR8). */
export const NAV_GROUPS = {
  // Trang Quản trị: subnav dọc 240px (src/features/admin/admin-frame.tsx).
  // Báo cáo: S1 · Dashboard vận hành (story 8.2) và S2 · Báo cáo KPI (story 8.3 phần A), subnav dọc
  // (src/features/shell/group-subnav.tsx, src/features/kpi-report/report-subnav.tsx).
  'bao-cao': { path: '/bao-cao', labelKey: 'shell.groups.bao-cao' },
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
  /** Mục menu chỉ hiện khi cửa sổ rộng (≥ 1024px, top bar). Màn vẫn mở được ở mọi độ rộng (link,
   *  URL gõ tay, `next` sau đăng nhập), trong khung của độ rộng đó. */
  wideOnly?: true
  /** Mục menu chỉ hiện khi làn đang chọn làm được màn (`laneAllowsScreen`), ở mọi độ rộng: G2 của GATE
   *  chỉ ở làn IN, G4 chỉ ở làn OUT. Màn vẫn mở được bằng URL (khi đó chỉ hiện dải "Chọn làn IN…"). */
  laneBound?: true
}

/** Các màn đã có, theo thứ tự mục menu (mục của nhóm đứng ở vị trí màn đầu tiên của nhóm); riêng mục
 *  chứa màn đầu của vai trò được `navItemsFor` đưa lên đầu (vd. nhóm "Báo cáo" của Quản lý). */
export const SCREENS = {
  // K1 · Giao dịch (story 3.1 phần B): cùng vai trò với dòng `create_gate_transaction` của ma trận
  // quyền (API `list_gate_transactions` còn cho GATE, Điều độ/Quản trị, Quản lý, nhưng màn của họ ở
  // story 3.2 và sau). K2 /giao-dich/dang-ky là trang con (`nested`): mục "Giao dịch" vẫn đang chọn.
  '/giao-dich': { titleKey: 'shell.screens.giao-dich', roles: ['CUSTOMER'], width: 'page', nested: true },
  // K3 · Lượt xe (story 3.3), mục thứ hai của Khách hàng ("Giao dịch · Lượt xe"): danh sách /luot-xe
  // (đọc `list_gate_transactions`) và một lượt /luot-xe/<mã LX> (trang con, `nested`; đọc
  // `get_truck_visit`). Hai API còn cho GATE, Điều độ/Quản trị, Quản lý, nhưng màn của Điều độ/Quản trị
  // và Quản lý là D6 (/luot-xe-cong); GATE chưa có màn lượt xe.
  '/luot-xe': { titleKey: 'shell.screens.luot-xe', roles: ['CUSTOMER'], width: 'page', nested: true },
  // G2 · Vào cổng (story 5.4 phần B), màn đầu của GATE khi đang trực làn IN
  // (`GATE_LANE_HOMES.IN`): gate-in xe hạ hàng 4 bước, G3 là trạng thái cuối của chính màn này. Cùng vai
  // trò với dòng `confirm_gate_in` của ma trận quyền (`get_gate_in_status` còn cho Điều độ/Quản trị, nhưng
  // họ không có màn này). Mục menu đứng đầu ở cả header hiện trường và top bar khi đang trực
  // làn IN, không có ở làn OUT hay khi chưa chọn làn (`laneBound`; máy chủ trả 409 GATE_LANE_REQUIRED).
  '/vao-cong': { titleKey: 'shell.screens.vao-cong', roles: ['GATE'], width: 'page', laneBound: true },
  // G4 · Ra cổng (story 5.8 phần B), màn đầu của GATE khi đang trực làn OUT
  // (`GATE_LANE_HOMES.OUT`): gate-out 4 bước, dải "Đã gate-out" là trạng thái cuối của chính màn này. Cùng
  // vai trò với các dòng `get_gate_out_status`, `confirm_gate_out`, `hold_at_gate_out` của ma trận quyền.
  // Mục menu đứng đầu ở cả header hiện trường và top bar khi đang trực làn OUT (G2 bị ẩn), không có ở làn IN
  // hay khi chưa chọn làn (`laneBound`, như G2).
  '/ra-cong': { titleKey: 'shell.screens.ra-cong', roles: ['GATE'], width: 'page', laneBound: true },
  // G6 · Import cờ hải quan (story 3.5 phần B), màn đầu của GATE từ 1024px khi chưa chọn làn
  // (`ROLE_HOMES`), mục menu đứng sau mục của làn: cùng luồng với D8, khóa vào loại `CUSTOMS_STATUS`. API
  // import (`list_import_kinds`, `start_import`, `get_import`, `commit_import`, …) còn cho Điều độ/Quản trị
  // (màn của họ là D8); máy chủ chỉ cho GATE loại cờ hải quan. Mục menu chỉ có trên top bar
  // (`wideOnly`), không có ở header hiện trường; GATE mở URL này trên điện thoại vẫn xem được.
  '/import-co-hai-quan': { titleKey: 'shell.screens.import-co-hai-quan', roles: ['GATE'], width: 'page', wideOnly: true },
  // G1 · Chờ duyệt (story 3.2 phần B): cùng vai trò với các dòng `approve_gate_transaction`,
  // `reject_gate_transaction` của ma trận quyền. Hồ sơ /cho-duyet/<id> là trang con (`nested`). Mục "Chờ
  // duyệt (n)" ở header hiện trường (src/features/shell/field-header.tsx) và ở nav-pill của top bar khi GATE
  // dùng máy tính (story 3.2 phần C, src/features/shell/top-bar.tsx). `width` chỉ dùng ở khung máy tính.
  '/cho-duyet': { titleKey: 'shell.screens.cho-duyet', roles: ['GATE'], width: 'page', nested: true },
  // Đã xử lý (story 3.2 phần D), ngay sau "Chờ duyệt": GATE xem lại giao dịch đã duyệt hoặc từ chối,
  // mới xử lý trước, lọc "Của tôi / Tất cả" (`?loc=cua-toi`). Chỉ đọc `list_gate_transactions` (API còn
  // cho Khách hàng, Điều độ/Quản trị, Quản lý, nhưng màn này chỉ của GATE; S3 Nhật ký không mở cho
  // GATE). Không phải màn đầu.
  '/da-xu-ly': { titleKey: 'shell.screens.da-xu-ly', roles: ['GATE'], width: 'page' },
  // G5 · Container (story 3.4 phần B), ngay sau "Đã xử lý": GATE tra một số container (ô số dùng
  // chung), kết quả /tra-cuu-container/<số> là trang con (`nested`; đọc `get_container`). Cờ hải quan
  // và gỡ cảnh báo theo `me.permissions` (`set_customs_status`, `resolve_container_alert`). API
  // `get_container` còn cho Điều độ/Quản trị và Quản lý, nhưng màn của họ là D7 (/container).
  '/tra-cuu-container': { titleKey: 'shell.screens.tra-cuu-container', roles: ['GATE'], width: 'page', nested: true },
  // R1 · Cabin RTG. `width: 'page'` chỉ dùng ở khung máy tính (≥ 1024px, top bar; R1 máy tính).
  '/cabin': { titleKey: 'shell.screens.cabin', roles: ['RTG_OPERATOR'], width: 'page' },
  // D1 · Tổng quan bãi (story 2.7): tập vai trò của dòng `get_yard_overview` trong ma trận quyền,
  // trừ GATE và Lái RTG (màn của họ ở Epic 4, 5). Quản lý chỉ xem (màn chỉ đọc). D2 (story 2.8):
  // trang block /bai/<mã> và mặt cắt /bai/<mã>/<bay> là trang con (`nested`).
  '/bai': {
    titleKey: 'shell.screens.bai',
    roles: ['DISPATCHER_ADMIN', 'MANAGER'],
    width: 'full',
    nested: true,
  },
  // D3 · Kế hoạch tàu (story 6.2 phần B), ngay sau "Tổng quan bãi" (thứ tự UX: Tổng quan bãi · Kế hoạch
  // tàu · Hàng đợi · Lượt xe · …): danh sách /ke-hoach-tau (đọc `list_vessel_plans`, lọc `?trang-thai=`)
  // và chi tiết /ke-hoach-tau/<mã KH> (trang con, `nested`; đọc `get_vessel_plan`). Chỉ Điều độ/Quản trị,
  // cùng vai trò với hai dòng đó của ma trận quyền; Quản lý không có mục này (EXPERIENCE.md "bỏ Kế hoạch
  // tàu"), mở URL thì thấy X1.
  '/ke-hoach-tau': {
    titleKey: 'shell.screens.ke-hoach-tau',
    roles: ['DISPATCHER_ADMIN'],
    width: 'full',
    nested: true,
  },
  // D5 · Hàng đợi (story 4.4 phần B), sau "Tổng quan bãi" (và "Kế hoạch tàu" của Điều độ/Quản trị):
  // Điều độ/Quản trị và Quản lý (Quản lý chỉ xem). API `list_work_order_queue` còn cho GATE và Lái RTG,
  // nhưng màn của Lái RTG là cabin R1 và GATE chưa có màn hàng đợi. Lọc RTG nằm trong URL (`?rtg=`).
  // Không phải màn đầu.
  '/hang-doi': { titleKey: 'shell.screens.hang-doi', roles: ['DISPATCHER_ADMIN', 'MANAGER'], width: 'full' },
  // D6 · Lượt xe (story 5.10 phần B), ngay sau "Hàng đợi" (thứ tự UX: Tổng quan bãi · Hàng đợi · Lượt
  // xe · …): danh sách /luot-xe-cong (đọc `list_truck_visits_monitor`, lọc `?trang-thai=`) và chi tiết
  // /luot-xe-cong/<mã LX> (trang con, `nested`; đọc `get_truck_visit_monitor`). Cùng vai trò với hai dòng
  // đó của ma trận quyền; Quản lý chỉ xem, máy chủ che biển số và ẩn tài xế, ảnh. Tách khỏi /luot-xe của
  // Khách hàng (K3) để quyền và màn không chồng nhau; cùng nhãn "Lượt xe" vì mỗi vai trò chỉ thấy một mục.
  '/luot-xe-cong': {
    titleKey: 'shell.screens.luot-xe-cong',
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
  // S1 · Dashboard vận hành (story 8.2), mục đầu của nhóm "Báo cáo": cùng vai trò với dòng
  // `get_reports_dashboard` của ma trận quyền (Điều độ/Quản trị, Quản lý). Màn đầu của Quản lý
  // (`ROLE_HOMES`).
  '/bao-cao': {
    titleKey: 'shell.screens.bao-cao',
    roles: ['DISPATCHER_ADMIN', 'MANAGER'],
    width: 'full',
    group: 'bao-cao',
  },
  // S2 · Báo cáo KPI (story 8.3 phần A), mục thứ hai của nhóm "Báo cáo": cùng vai trò với hai dòng
  // `get_reports_kpi`, `list_report_events` của ma trận quyền (Điều độ/Quản trị, Quản lý; chỉ đọc). Bộ lọc
  // và trang nhật ký nằm trong search params (src/features/kpi-report/search.ts).
  '/bao-cao/kpi': {
    titleKey: 'shell.screens.bao-cao-kpi',
    roles: ['DISPATCHER_ADMIN', 'MANAGER'],
    width: 'full',
    group: 'bao-cao',
  },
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
  // Điều độ/Quản trị, dùng mọi loại import. Các dòng `start_import`, `get_import`, `commit_import`
  // của ma trận quyền còn cho GATE (story 3.5 phần A, máy chủ chỉ cho loại cờ hải quan), nhưng màn của
  // GATE là G6 /import-co-hai-quan. Lần import, loại, bộ lọc và trang nằm trong search params.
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
  // D10 · Thiết bị (story 2.2), sau "Cấu hình bãi", trước "Tài khoản": dòng `list_equipment` của
  // ma trận quyền, trừ Lái RTG (từ story 4.1 API cho Lái RTG đọc RTG của mình, nhưng màn của Lái
  // RTG là cabin R1, không phải D10). Quản lý chỉ xem; nút thao tác và trang con theo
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
  // D12 · API key (story 7.1 phần B), mục cuối của Quản trị: cấp và thu hồi key cho hệ thống của nhóm
  // (bộ tối ưu MIP, AI dự báo, Unity 3D). Cùng vai trò với các dòng `list_api_keys`, `issue_api_key`,
  // `revoke_api_key` của ma trận quyền (chỉ Điều độ/Quản trị); vai trò khác mở URL thì thấy X1.
  '/quan-tri/api-key': {
    titleKey: 'shell.screens.api-key',
    roles: ['DISPATCHER_ADMIN'],
    width: 'full',
    group: 'quan-tri',
  },
} as const satisfies Record<string, Screen>

export type ScreenPath = keyof typeof SCREENS

/** Trang riêng không có mục menu và không nằm dưới một màn có sẵn (đường dẫn có tham số, nên không
 *  phải `ScreenPath`): h1, vai trò được mở, độ rộng. Route gọi `guardScreen` với tên trang (guard.ts). */
export const PAGES = {
  // Chọn ô mới (story 4.7 phần C): /lenh/<mã>/chon-o, mở từ nút "Chọn ô mới" của cột "Cần xử lý" (D1).
  // Cùng vai trò với dòng `retarget_work_order` của ma trận quyền (Điều độ/Quản trị); Quản lý và vai trò
  // khác thấy X1.
  retarget: { titleKey: 'shell.screens.chon-o', roles: ['DISPATCHER_ADMIN'], width: 'full' },
  // Chọn làn trực (story 5.1 phần B): /chon-lan, chỉ GATE (cùng vai trò với dòng `list_gate_lanes`,
  // `select_gate_lane` của ma trận quyền); vai trò khác thấy X1. GATE trên điện thoại chưa có làn bị
  // chuyển về đây (guard.ts), mở lại từ nút "Đổi làn" của menu toàn màn; trên máy tính mở từ nút làn ở top
  // bar. Không có mục menu.
  gateLane: { titleKey: 'shell.screens.chon-lan', roles: ['GATE'], width: 'page' },
} as const satisfies Record<string, Screen>

export type PageName = keyof typeof PAGES

/** Vai trò mở được màn (`ScreenPath`) hay trang riêng (`PageName`). */
export function canOpen(target: ScreenPath | PageName, role: Role): boolean {
  const roles: readonly Role[] = isPageName(target) ? PAGES[target].roles : SCREENS[target].roles
  return roles.includes(role)
}

function isPageName(target: string): target is PageName {
  return Object.hasOwn(PAGES, target)
}

/** Màn đầu của từng vai trò (K1, màn đầu GATE, R1, D1, S1) khi cửa sổ hẹp (< 1024px) và khi rộng
 *  (≥ 1024px). Chỉ GATE khác nhau: đang trực làn thì `homePathFor` đi theo làn (`GATE_LANE_HOMES`) ở mọi
 *  độ rộng; chưa có làn thì điện thoại vào `/chon-lan`, máy tính vào G6 · Import cờ hải quan (story 3.5
 *  phần B), không đọc ô `narrow` của GATE ở đây. */
export const ROLE_HOMES = {
  CUSTOMER: { narrow: '/giao-dich', wide: '/giao-dich' },
  // `narrow` của GATE chỉ để đủ kiểu, không được đọc (`homePathFor` dùng `GATE_LANE_HOMES` theo làn); ghi
  // bằng màn đầu của làn IN (`GATE_LANE_HOMES.IN`) cho khớp.
  GATE: { narrow: '/vao-cong', wide: '/import-co-hai-quan' },
  RTG_OPERATOR: { narrow: '/cabin', wide: '/cabin' },
  DISPATCHER_ADMIN: { narrow: '/bai', wide: '/bai' },
  MANAGER: { narrow: '/bao-cao', wide: '/bao-cao' },
} as const satisfies Record<Role, { narrow: ScreenPath; wide: ScreenPath }>

/** Màn đầu có mục menu (`ScreenPath`). */
export type HomeScreen = (typeof ROLE_HOMES)[Role]['narrow' | 'wide'] | (typeof GATE_LANE_HOMES)[keyof typeof GATE_LANE_HOMES]

/** Màn đầu, hoặc trang chọn làn khi GATE trên điện thoại chưa có làn. */
export type HomePath = HomeScreen | typeof LANE_PICKER_PATH

/** Màn đầu của người dùng ở độ rộng `wide` (cửa sổ ≥ 1024px). GATE đang trực làn: màn theo chiều
 *  làn (`me.lane`, `GATE_LANE_HOMES`); chưa có làn thì cửa sổ hẹp về trang chọn làn, rộng về G6. Ngoài
 *  React, độ rộng đọc lúc chuyển màn (`isWideNow`, src/features/shell/use-frame.ts); trong React đọc qua `useWide`. */
export function homePathFor(user: { role: Role; lane: LaneOut | null }, wide: boolean): HomePath {
  if (user.role === 'GATE' && user.lane) return GATE_LANE_HOMES[user.lane.direction]
  if (user.role === 'GATE' && !wide) return LANE_PICKER_PATH
  return ROLE_HOMES[user.role][wide ? 'wide' : 'narrow']
}

/** h1 (khóa i18n) và độ rộng của màn đầu (X1 dùng cho link "Về …" và khung). */
export function homeTitle(home: HomePath): {
  titleKey: (typeof SCREENS)[ScreenPath]['titleKey'] | (typeof PAGES)['gateLane']['titleKey']
  width: 'page' | 'full'
} {
  if (home === LANE_PICKER_PATH) return { titleKey: PAGES.gateLane.titleKey, width: PAGES.gateLane.width }
  return { titleKey: SCREENS[home].titleKey, width: screenWidth(home) }
}

/** Nhóm có đường dẫn đúng bằng `pathname` (trang chuyển hướng của nhóm, vd. `/quan-tri`); không
 *  thì null. */
export function groupOfPath(pathname: string): NavGroup | null {
  const groups = Object.keys(NAV_GROUPS) as NavGroup[]
  return groups.find((group) => NAV_GROUPS[group].path === pathname) ?? null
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

/** Các màn của nhóm mà vai trò xem được, theo thứ tự (mục subnav; màn đầu tiên là nơi đường
 *  dẫn của nhóm chuyển tới). Rỗng thì vai trò không có mục menu của nhóm. */
export function groupScreensFor(group: NavGroup, role: Role): ScreenPath[] {
  return (Object.keys(SCREENS) as ScreenPath[]).filter((path) => {
    const screen: Screen = SCREENS[path]
    return screen.group === group && canView(path, role)
  })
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

/** Mục menu của vai trò ở độ rộng `wide` (cửa sổ ≥ 1024px): chỉ các màn đã có mà vai trò được xem
 *  (không có mục xám); màn `wideOnly` chỉ có mục khi rộng, màn `laneBound` chỉ khi làn đang chọn
 *  (`lane`) làm được màn đó (`laneAllowsScreen`: G2 chỉ ở làn IN). Các màn của một nhóm gộp thành một
 *  mục nhãn riêng, đặt ở vị trí màn đầu tiên của nhóm; nhóm không có màn nào vai trò xem được thì không
 *  có mục. Cuối cùng mục chứa màn đầu của vai trò lên đầu menu (`homeFirst`). */
export function navItemsFor(role: Role, wide: boolean, lane: Pick<LaneOut, 'direction'> | null = null): NavItem[] {
  const items: NavItem[] = []
  for (const path of Object.keys(SCREENS) as ScreenPath[]) {
    if (!canView(path, role)) continue
    const screen: Screen = SCREENS[path]
    if (screen.wideOnly && !wide) continue
    if (screen.laneBound && !laneAllowsScreen(path, lane)) continue
    if (screen.group) {
      const group = NAV_GROUPS[screen.group]
      if (!items.some((item) => item.key === screen.group)) {
        items.push({ key: screen.group, to: path, labelKey: group.labelKey, prefix: group.path })
      }
      continue
    }
    items.push({ key: path, to: path, labelKey: SCREENS[path].titleKey, prefix: screen.nested ? path : undefined })
  }
  return homeFirst(items, role, wide)
}

/** Đưa mục chứa màn đầu của vai trò (`ROLE_HOMES`) lên đầu menu, các mục khác giữ thứ tự. Bỏ qua
 *  GATE: thứ tự menu của GATE đã theo làn (`laneBound`, `GATE_LANE_HOMES`). Vd. Quản lý vào S1
 *  (`/bao-cao`) nên nhóm "Báo cáo" đứng trước "Tổng quan bãi". */
function homeFirst(items: NavItem[], role: Role, wide: boolean): NavItem[] {
  if (role === 'GATE') return items
  const home: string = ROLE_HOMES[role][wide ? 'wide' : 'narrow']
  const index = items.findIndex((item) => item.to === home || (item.prefix !== undefined && isUnder(home, item.prefix)))
  if (index <= 0) return items
  return [items[index], ...items.slice(0, index), ...items.slice(index + 1)]
}
