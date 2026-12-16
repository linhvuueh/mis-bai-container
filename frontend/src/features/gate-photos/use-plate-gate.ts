import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'

import { readPlateOverride, writePlateOverride } from '@/features/gate-photos/draft'
import { gatePlateQuery } from '@/features/gate-photos/queries'
import { plateCheckKey, platePhase, type PlatePhase } from '@/features/gate-photos/rules'

// Kết quả so biển số trên ảnh với biển số đã nhập và lý do cho qua của lượt đang mở (phần nhìn: `plate-check.tsx`).
//
// Lý do cho qua gắn với đúng bộ ảnh và biển số lúc chọn (`plateCheckKey`): đổi ảnh hay biển số thì lý do cũ hết
// hiệu lực. Lý do nằm trong nháp của tab, gửi kèm lần xác nhận cổng (`plate_override_reason`).

export interface PlateGate {
  /** Lần so đang xét (`plateCheckKey`). */
  key: string
  phase: PlatePhase
  /** Câu của máy chủ khi ảnh chưa đạt. */
  message: string | null
  /** Lý do cho qua đang có hiệu lực. */
  reason: string | null
  /** Bước Ảnh chưa đi tiếp được vì biển số. */
  blocked: boolean
  allow: (reason: string | null) => void
  recheck: () => void
  /** Máy chủ từ chối lúc xác nhận: coi bộ ảnh này là chưa đạt, hiện câu của máy chủ. */
  refuse: (message: string) => void
}

interface PlateGateInput {
  username: string
  route: string
  visitCode: string
  plateNo: string
  photoIds: readonly number[]
  /** Đã có hồ sơ lượt và đang từ bước Ảnh trở đi. */
  active: boolean
}

export function usePlateGate({ username, route, visitCode, plateNo, photoIds, active }: PlateGateInput): PlateGate {
  const plate = plateNo.trim()
  const key = plateCheckKey(visitCode, plate, photoIds)
  const enabled = active && plate !== '' && photoIds.length > 0
  const queryClient = useQueryClient()
  const options = gatePlateQuery(visitCode, plate, photoIds)
  const query = useQuery({ ...options, enabled })
  const [override, setOverride] = useState(() => readPlateOverride(username, route, visitCode))
  // Mở lượt khác: đọc nháp của lượt đó.
  const [draftOf, setDraftOf] = useState(visitCode)
  if (draftOf !== visitCode) {
    setDraftOf(visitCode)
    setOverride(readPlateOverride(username, route, visitCode))
  }
  const phase = platePhase({
    enabled,
    status: query.data?.status ?? null,
    failed: query.isError && !query.isFetching,
  })
  const reason = override?.key === key ? override.reason : null
  return {
    key,
    phase,
    message: query.data?.message ?? null,
    reason,
    blocked: phase === 'checking' || (phase === 'refused' && reason === null),
    allow: (next) => {
      const value = next === null ? null : { key, reason: next }
      setOverride(value)
      writePlateOverride(username, route, visitCode, value)
    },
    recheck: () => void query.refetch(),
    refuse: (message) => queryClient.setQueryData(options.queryKey, { status: 'NOT_FOUND', message }),
  }
}
