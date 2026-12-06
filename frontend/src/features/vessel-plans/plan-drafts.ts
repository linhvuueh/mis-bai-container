import { useCallback, useState } from 'react'

import {
  adoptVersion,
  keepEditableDrafts,
  newDraft,
  updateDraft,
  type PlanActionRow,
  type PlanDraft,
  type PlanLockInfo,
} from '@/features/vessel-plans/rules'

// Bản nháp "Sửa dòng" của D3 · Kế hoạch tàu (story 6.3 phần B): mỗi panel "Sửa dòng" đang mở là một bản
// nháp `{orderId, target, reason}` giữ ở state của màn chi tiết (poll 3 giây không xóa; rời màn thì mất).
// Thanh tóm tắt đếm "thiếu lý do" từ đây (`missingReasonCount` ở rules.ts); story 6.4 dùng lại cho nút
// "Duyệt N lệnh". Tách file .ts để Fast Refresh chỉ thấy component ở plan-actions.tsx.

export interface PlanDrafts {
  /** Bản nháp đang mở, theo thứ tự mở. */
  drafts: readonly PlanDraft[]
  /** Dòng đang gửi "Lưu ô đích" (id lệnh). */
  pending: ReadonlySet<number>
  isOpen: (orderId: number) => boolean
  /** Mở "Sửa dòng" (bản nháp mới, ghi `version` của dòng lúc mở); đã mở thì giữ nguyên. */
  open: (orderId: number, version: number) => void
  /** Panel báo ô đã chọn và lý do đang gõ (giữ `version` đã ghi). Tham chiếu không đổi giữa các lần render. */
  update: (draft: Omit<PlanDraft, 'version'>) => void
  /** "Tải lại" sau 409: bản nháp nhận `version` mới của dòng. */
  adoptVersion: (orderId: number, version: number) => void
  /** Đóng panel của dòng (bỏ bản nháp). */
  close: (orderId: number) => void
  /** Bỏ mọi bản nháp (vd. sau khi hủy kế hoạch). */
  clear: () => void
  /** Panel báo bắt đầu/thôi gửi. Tham chiếu không đổi giữa các lần render. */
  setPending: (orderId: number, pending: boolean) => void
  /** Gọi lúc render khi có dữ liệu kế hoạch mới: bỏ bản nháp của dòng không còn sửa được (trừ dòng đang
   *  gửi; `plan` gồm cả khóa của kế hoạch thay thế, `planLocked`). Trả id lệnh của các bản nháp vừa bỏ (màn báo người dùng). */
  prune: (plan: PlanLockInfo, items: readonly (Pick<PlanActionRow, 'kind' | 'status'> & { id: number })[]) => number[]
}

export function usePlanDrafts(): PlanDrafts {
  const [drafts, setDrafts] = useState<readonly PlanDraft[]>([])
  const [pending, setPendingSet] = useState<ReadonlySet<number>>(() => new Set())

  const open = useCallback((orderId: number, version: number) => {
    setDrafts((previous) =>
      previous.some((draft) => draft.orderId === orderId) ? previous : [...previous, newDraft(orderId, version)],
    )
  }, [])

  const update = useCallback((next: Omit<PlanDraft, 'version'>) => {
    setDrafts((previous) => updateDraft(previous, next))
  }, [])

  const adopt = useCallback((orderId: number, version: number) => {
    setDrafts((previous) => adoptVersion(previous, orderId, version))
  }, [])

  const close = useCallback((orderId: number) => {
    setDrafts((previous) => previous.filter((draft) => draft.orderId !== orderId))
  }, [])

  const clear = useCallback(() => setDrafts([]), [])

  const setPending = useCallback((orderId: number, value: boolean) => {
    setPendingSet((previous) => {
      if (previous.has(orderId) === value) return previous
      const next = new Set(previous)
      if (value) next.add(orderId)
      else next.delete(orderId)
      return next
    })
  }, [])

  function prune(plan: PlanLockInfo, items: readonly (Pick<PlanActionRow, 'kind' | 'status'> & { id: number })[]) {
    const kept = keepEditableDrafts(drafts, plan, items, pending)
    if (kept === drafts) return []
    setDrafts(kept)
    return drafts.filter((draft) => !kept.includes(draft)).map((draft) => draft.orderId)
  }

  return {
    drafts,
    pending,
    isOpen: (orderId) => drafts.some((draft) => draft.orderId === orderId),
    open,
    update,
    adoptVersion: adopt,
    close,
    clear,
    setPending,
    prune,
  }
}
