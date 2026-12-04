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

/** Màn đầu của GATE trên điện thoại theo chiều làn đang chọn. Làn IN mở G2 · Vào cổng (gate-in, story
 *  5.4 phần B). Làn OUT sẽ mở G4 (gate-out, story 5.8); màn đó chưa có nên tạm trỏ G1 · Chờ duyệt
 *  (người dùng quyết 04/12/2026), 5.8 đổi đúng dòng của mình. */
export const GATE_LANE_HOMES = {
  IN: '/vao-cong',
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

/** `next` của lần chuyển hướng về trang chọn làn: đường dẫn đang mở (kèm query), trừ chính trang chọn
 *  làn. Màn đầu của một chiều làn cũng giữ: hai chiều có màn đầu khác nhau, nên chưa biết làn sắp chọn
 *  thì chưa bỏ được (`laneNextAfterPick` bỏ lúc chọn xong). */
export function laneRedirectNext(pathname: string, href: string): string | undefined {
  if (pathname === LANE_PICKER_PATH) return undefined
  return href
}

/** `next` còn dùng sau khi chọn làn chiều `direction`: bỏ khi đúng là màn đầu của chiều đó (về màn đầu
 *  như không có `next`), giữ trong mọi trường hợp khác (link sâu tới màn đầu của chiều kia vẫn mở đúng
 *  màn đó). */
export function laneNextAfterPick(next: string | undefined, direction: LaneDirection): string | undefined {
  if (next === undefined) return undefined
  return next.split(/[?#]/, 1)[0] === GATE_LANE_HOMES[direction] ? undefined : next
}

/** Màn chỉ làm được ở một chiều làn (G2 · Vào cổng chỉ ở làn IN). */
const LANE_SCREENS: Readonly<Record<string, LaneDirection>> = { '/vao-cong': 'IN' }

/** Màn `path` có làm được với làn đang chọn không: màn không gắn chiều làn thì luôn được; màn gắn chiều
 *  thì làn phải đúng chiều đó (chưa có làn, hay GATE trên máy tính, thì không). Header hiện trường ẩn mục
 *  của màn không làm được; G2 hiện dải "Chọn làn IN…" thay cho trình 4 bước. */
export function laneAllowsScreen(path: string, lane: Pick<LaneOut, 'direction'> | null): boolean {
  const direction = LANE_SCREENS[path]
  return direction === undefined || lane?.direction === direction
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
