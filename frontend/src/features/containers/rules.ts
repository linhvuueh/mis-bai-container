import type { TFunction } from 'i18next'

import type { BlockDirection, ContainerEventOut, ContainerVisitOut, Stage } from '@/client'
import { isOpenStage } from '@/features/containers/facts'

// Luật hiển thị của D7 · Container (story 2.9), hàm thuần: điều kiện cần hiện của một lượt và dòng
// thời gian vòng đời (mốc chữ, không chip). Số liệu do máy chủ tính; ở đây chỉ soạn chữ.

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
 *  (PLACE "Vào bãi tại …", MOVE "Dời … → …", REMOVE "Rời bãi lên tàu/xe"), và với lượt đã rời qua
 *  GATE thì mốc cuối "Ra cổng" (máy chủ chưa ghi giờ ra cổng). */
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
  if (visit.stage === 'DEPARTED' && visit.exit_via === 'GATE') {
    milestones.push({ key: 'gate-out', label: t('containers.detail.timeline.gateOut'), time: null, source: null })
  }
  return milestones
}

function eventLabel(t: TFunction, event: ContainerEventOut): string {
  const dash = t('containers.dash')
  switch (event.kind) {
    case 'PLACE':
      return t('containers.detail.timeline.place', { slot: event.dst?.code ?? dash })
    case 'MOVE':
      return t('containers.detail.timeline.move', { from: event.src?.code ?? dash, to: event.dst?.code ?? dash })
    case 'REMOVE':
      if (event.exit_via === 'VESSEL') return t('containers.detail.timeline.removeVESSEL')
      if (event.exit_via === 'TRUCK') return t('containers.detail.timeline.removeTRUCK')
      return t('containers.detail.timeline.remove')
  }
}
