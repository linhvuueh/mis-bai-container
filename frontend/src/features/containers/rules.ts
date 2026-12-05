// Đường dẫn tương đối, chỉ nhập kiểu (và hàm thuần của facts.ts): test đơn vị
// (tests/unit/container-timeline.test.ts, tsconfig.node.json không có alias `@/`) import file này.
import type { TFunction } from 'i18next'

import type { BlockDirection, ContainerEventOut, ContainerVisitOut, Stage } from '../../client/types.gen.ts'
import { isOpenStage } from './facts.ts'

// Luật hiển thị của D7 · Container (story 2.9), hàm thuần: điều kiện cần hiện của một lượt và dòng
// thời gian vòng đời (mốc chữ, không chip). Story 6.5 phần B thêm khối "Lệnh xếp tàu". Số liệu do máy chủ
// tính; ở đây chỉ soạn chữ.

/** Điều kiện cần hiện: hàng xuất xét "xếp", hàng nhập và rỗng xét "giao" (cùng luật "bị giữ" của
 *  máy chủ, `held`). */
export function conditionKind(direction: BlockDirection): 'load' | 'deliver' {
  return direction === 'EXPORT' ? 'load' : 'deliver'
}

/** Lượt đã đóng (DEPARTED, VOID): không hiện chip điều kiện mà ghi "—", vì máy chủ tính điều kiện
 *  không theo giai đoạn (quyết định review 2.9B). */
export function isClosedStage(stage: Stage): boolean {
  return !isOpenStage(stage)
}

/** Một mốc của dòng thời gian. */
export interface Milestone {
  key: string
  /** Câu của mốc, vd. "Dời F5-31-2-3 → F5-32-1-1". */
  label: string
  /** Giờ máy chủ (ISO); null khi không có giờ ("Ra cổng"). */
  time: string | null
  /** Nguồn thao tác đã dịch (Dữ liệu mẫu, Import, Lệnh, Sửa tồn bãi, Hoàn tác); null khi không có. */
  source: string | null
}

/** Dòng thời gian của một lượt, cũ trước: "Tạo lượt", rồi mỗi sự kiện vị trí theo thứ tự ghi
 *  (GATE_IN "Vào cổng" (story 5.4 phần A), PLACE "Vào bãi tại …", MOVE "Dời … → …", REMOVE "Rời bãi lên
 *  tàu/xe", REMOVE do sửa tồn bãi "Gỡ khỏi bãi", GATE_OUT "Ra cổng" có giờ (story 5.8 phần A)), và với lượt đã rời qua GATE
 *  mà chưa có sự kiện GATE_OUT (rời trước story 5.8) thì mốc cuối "Ra cổng" không giờ. Lượt có sự
 *  kiện REMOVE cuối mang nguồn CORRECTION (gỡ khỏi bãi do sửa tồn bãi; máy chủ vẫn ghi lượt rời qua cổng,
 *  story 4.9 phần A) không có mốc "Ra cổng": container không thật sự qua cổng. */
export function timelineOf(t: TFunction, visit: ContainerVisitOut): Milestone[] {
  const milestones: Milestone[] = [
    { key: 'created', label: t('containers.detail.timeline.created'), time: visit.created_at, source: null },
  ]
  for (const event of visit.events) {
    milestones.push({
      key: `event-${event.id}`,
      label: eventLabel(t, event),
      time: event.occurred_at,
      source: t(`yardBlock.panel.causes.${event.cause}`, { defaultValue: event.cause }),
    })
  }
  const gatedOut = visit.events.some((event) => event.kind === 'GATE_OUT')
  if (visit.stage === 'DEPARTED' && visit.exit_via === 'GATE' && !gatedOut && !removedByCorrection(visit)) {
    milestones.push({ key: 'gate-out', label: t('containers.detail.timeline.gateOut'), time: null, source: null })
  }
  return milestones
}

/** Lượt rời cảng vì "Gỡ khỏi bãi" khi sửa tồn bãi (story 4.9): đã rời cảng và sự kiện REMOVE cuối có
 *  nguồn CORRECTION. Máy chủ ghi lượt này rời qua cổng, nhưng container không thật sự qua cổng: D7 không
 *  có mốc "Ra cổng", dòng "Rời cảng qua" ghi nguồn "Sửa tồn bãi". */
export function removedByCorrection(visit: Pick<ContainerVisitOut, 'stage' | 'events'>): boolean {
  if (visit.stage !== 'DEPARTED') return false
  return visit.events.findLast((event) => event.kind === 'REMOVE')?.cause === 'CORRECTION'
}

function eventLabel(t: TFunction, event: ContainerEventOut): string {
  const dash = t('containers.dash')
  switch (event.kind) {
    case 'PLACE':
      return t('containers.detail.timeline.place', { slot: event.dst?.code ?? dash })
    case 'MOVE':
      return t('containers.detail.timeline.move', { from: event.src?.code ?? dash, to: event.dst?.code ?? dash })
    case 'REMOVE':
      if (event.cause === 'CORRECTION') return t('containers.detail.timeline.removeCorrection')
      if (event.exit_via === 'VESSEL') return t('containers.detail.timeline.removeVESSEL')
      if (event.exit_via === 'TRUCK') return t('containers.detail.timeline.removeTRUCK')
      return t('containers.detail.timeline.remove')
    case 'GATE_IN':
      return t('containers.detail.timeline.gateIn')
    case 'GATE_OUT':
      return t('containers.detail.timeline.gateOut')
  }
}

/** Khối "Lệnh xếp tàu" của một lượt (story 6.5 phần B): mã lệnh, nhãn trạng thái, chip "Bị giữ" khi
 *  `held` và các câu lý do của máy chủ. */
export interface LoadOrderBlock {
  code: string
  statusLabel: string
  held: boolean
  reasons: string[]
}

/** Lượt có lệnh xếp tàu còn hoạt động (`load_order`) thì có khối; null hay thiếu (máy chủ cũ) thì không
 *  khối. `held` do máy chủ tính (chưa phát hành mà bị giữ, hay đã phát hành rồi tạm dừng vì container bị
 *  giữ); lý do hiện khi máy chủ trả câu. */
export function loadOrderBlock(visit: Pick<ContainerVisitOut, 'load_order'>): LoadOrderBlock | null {
  const order = visit.load_order
  if (!order) return null
  return { code: order.code, statusLabel: order.status_label, held: order.held, reasons: order.reasons }
}
