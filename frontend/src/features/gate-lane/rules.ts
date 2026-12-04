// Đường dẫn tương đối, chỉ nhập kiểu: test đơn vị (tests/unit/gate-lane-rules.test.ts, tsconfig.node.json
// không có alias `@/`) và src/features/shell/screens.ts (cũng thuần) import file này.
import type { LaneDirection, LaneOut, Role } from '../../client/types.gen.ts'

// Luật thuần của làn cổng phía giao diện (story 5.1 phần B; AD-18, AD-24, UX-DR8). Làn đang chọn lưu
// trong session ở máy chủ, đọc qua `me.lane` của GET /api/me (story 5.1 phần A). Không gọi API, không
// đọc i18n: chữ đã dịch được truyền vào.
//
// - GATE trên điện thoại (cửa sổ < 1024px) phải chọn làn trước khi vào màn nào khác `/chon-lan`. GATE
//   trên máy tính (≥ 1024px, nhà điều hành, vào G6) không cần làn.
// - Màn đầu sau khi có làn theo chiều làn (`GATE_LANE_HOMES`).

/** Trang chọn làn của GATE (`PAGES.gateLane` của screens.ts, route src/routes/chon-lan.tsx). */
export const LANE_PICKER_PATH = '/chon-lan'

/** Màn đầu của GATE trên điện thoại theo chiều làn đang chọn. Luật đích là làn IN mở G2 (gate-in,
 *  story 5.4), làn OUT mở G4 (gate-out, story 5.8). Hai màn đó chưa có nên cả hai chiều tạm trỏ G1 ·
 *  Chờ duyệt (người dùng quyết 04/12/2026); 5.4 và 5.8 sẽ đổi đúng dòng của mình. */
export const GATE_LANE_HOMES = {
  IN: '/cho-duyet',
  OUT: '/cho-duyet',
} as const satisfies Record<LaneDirection, string>

export type GateLaneHome = (typeof GATE_LANE_HOMES)[LaneDirection]

/** Thứ tự hai nhóm trên trang chọn làn: "Làn vào" rồi "Làn ra". */
export const LANE_DIRECTIONS: readonly LaneDirection[] = ['IN', 'OUT']

interface LaneHolder {
  role: Role
  lane: LaneOut | null
}

/** GATE ở cửa sổ hẹp (< 1024px, `wide` false) chưa có làn: phải chọn làn trước. Vai trò khác, hay GATE
 *  trên máy tính, thì không. */
export function needsLane(user: LaneHolder, wide: boolean): boolean {
  return user.role === 'GATE' && !wide && user.lane === null
}

/** Màn đầu theo chiều làn. */
export function laneHome(direction: LaneDirection): GateLaneHome {
  return GATE_LANE_HOMES[direction]
}

/** `next` của lần chuyển hướng về trang chọn làn: đường dẫn đang mở (kèm query), trừ khi đó là màn đầu
 *  theo chiều làn (chọn xong thì tự về đó) hay chính trang chọn làn; khi đó không có `next`. */
export function laneRedirectNext(pathname: string, href: string): string | undefined {
  if (pathname === LANE_PICKER_PATH) return undefined
  if ((Object.values(GATE_LANE_HOMES) as string[]).includes(pathname)) return undefined
  return href
}

/** Làn theo chiều, giữ thứ tự máy chủ trong mỗi chiều (IN-1…IN-4, OUT-1…OUT-4). */
export function lanesByDirection(lanes: readonly LaneOut[]): Record<LaneDirection, LaneOut[]> {
  return {
    IN: lanes.filter((lane) => lane.direction === 'IN'),
    OUT: lanes.filter((lane) => lane.direction === 'OUT'),
  }
}

/** Làn có trong danh sách theo mã (làn đang chọn được chọn sẵn); không có thì rỗng. */
export function preselectedLane(lanes: readonly LaneOut[], current: LaneOut | null): string {
  if (!current) return ''
  return lanes.some((lane) => lane.code === current.code) ? current.code : ''
}

/** Dòng đầu header hiện trường của GATE: tên làn ("Làn IN 3"); chưa có làn thì tên vai trò ("Cổng"). */
export function gateHeaderTitle(lane: LaneOut | null, roleLabel: string): string {
  return lane ? lane.label : roleLabel
}

/** Dòng làn trong menu toàn màn của GATE: "Làn cổng · Làn IN 3"; chưa có làn thì "Làn cổng · Chưa
 *  chọn". */
export function laneMenuLine(lane: LaneOut | null, labels: { title: string; none: string }): string {
  return `${labels.title} · ${lane ? lane.label : labels.none}`
}
