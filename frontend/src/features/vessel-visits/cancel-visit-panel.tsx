import { useQuery, useQueryClient } from '@tanstack/react-query'
import { OctagonX } from 'lucide-react'
import { useId, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import { cancelVesselVisit, getVesselVisitCancelImpact, type VesselVisitRowOut } from '@/client'
import { Button } from '@/components/ui/button'
import { ReasonField } from '@/components/ui/reason-field'
import { vesselVisitKeys } from '@/features/vessel-visits/queries'
import { cancelVisitBlock, cancelVisitPrompt, isCancelled } from '@/features/vessel-visits/cancel-rules'
import { visitCode } from '@/features/vessel-visits/rules'
import { FailureAlert, PanelActions, PanelFrame } from '@/features/work-orders/action-panel'
import { usePanelAction } from '@/features/work-orders/action-panel-state'
import { actionFailure } from '@/features/work-orders/queue-actions'
import { unwrap } from '@/lib/api'
import { toApiError } from '@/lib/errors'
import { formatInteger } from '@/lib/format'

// Khối "Hủy chuyến" của D4 · Tàu/chuyến (story 6.6 phần B, FR-17): mở ngay dưới hàng của chuyến (hàng mở
// rộng của bảng, không modal), cùng khung, alert lỗi và hàng nút với "Hủy kế hoạch" của D3
// (work-orders/action-panel.tsx).
//
// - Mở là đọc xem trước GET /api/vessel-visits/{id}/cancel-impact (không cache lại giữa các lần mở).
// - Tiêu đề là câu hỏi một bước: số kế hoạch và số lệnh bị hủy, số container chờ vào bị hủy lượt; dòng
//   phụ khi có lệnh đang làm được giữ. Còn giao dịch cổng mở thì nút gửi `aria-disabled` kèm câu chặn.
// - Ô lý do bắt buộc ("Cần lý do để hủy chuyến"). Gửi POST …/cancel `{version, reason}` (version của xem
//   trước) kèm Idempotency-Key (`useAction`).
// - Lỗi: mọi 409 (STALE_VERSION, đã hủy, còn giao dịch cổng) và 404 hiện câu trong khối và đọc lại xem
//   trước (lần gửi sau mang `version` mới); 422 lý do hiện dưới ô; lỗi mạng/5xx có "Thử lại" (cùng key).
//   Đọc xem trước lỗi (kể cả lần đọc lại sau 409, khi bản cũ còn trong cache) thì hiện lỗi kèm "Thử lại"
//   và khóa nút gửi (không gửi `version` cũ).
// - Chuyến đã hủy (`cancelled_at` của xem trước): tiêu đề "Chuyến … đã hủy.", nút gửi khóa.
// - Xong: màn hiện toast, đóng khối, đọc lại bảng.

interface CancelVars {
  version: number
  reason: string
}

export function CancelVisitPanel({
  id,
  visit,
  onClose,
  onDone,
  onPendingChange,
}: {
  id: string
  visit: VesselVisitRowOut
  /** "Giữ chuyến", Esc: đóng khối, trả focus về nút "Hủy chuyến". */
  onClose: () => void
  /** Máy chủ đã hủy chuyến; `toast` là câu toast. */
  onDone: (toast: string) => void
  /** Bắt đầu hoặc thôi chờ máy chủ. Tham chiếu không đổi giữa các lần render. */
  onPendingChange: (pending: boolean) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const reasonId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)
  const code = visitCode(visit)
  const visitId = visit.id

  const impact = useQuery({
    queryKey: vesselVisitKeys.cancelImpact(visitId),
    queryFn: () => unwrap(getVesselVisitCancelImpact({ path: { vessel_visit_id: visitId } })),
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
  })

  async function reloadImpact(): Promise<boolean> {
    const result = await impact.refetch()
    return result.isSuccess
  }

  const panel = usePanelAction<CancelVars, VesselVisitRowOut>({
    call: (body, options) => cancelVesselVisit({ path: { vessel_visit_id: visitId }, body, ...options }),
    toast: () => t('vesselVisits.cancel.done', { code }),
    props: {
      onDone,
      onPendingChange,
      onReload: reloadImpact,
      // 409 (dữ liệu cũ, đã hủy, còn giao dịch cổng) hay 404: đọc lại xem trước và bảng.
      onStale: () => {
        void impact.refetch()
        void queryClient.invalidateQueries({ queryKey: vesselVisitKeys.list })
      },
    },
    // Mọi 409 (kể cả STALE_VERSION) là `other`: câu của máy chủ, đọc lại xem trước ngay (không chờ bấm
    // "Tải lại").
    classify: (error) => {
      const kind = actionFailure(error)
      return kind === 'stale' ? 'other' : kind
    },
    goneMessage: t('vesselVisits.cancel.gone'),
  })
  const busy = panel.action.pending
  const data = impact.data
  const alreadyCancelled = data !== undefined && isCancelled(data)
  // Đọc xem trước lỗi (cả khi bản cũ còn trong cache): không dùng bản cũ để gửi.
  const impactFailed = impact.isError

  const prompt =
    data && !alreadyCancelled
      ? cancelVisitPrompt(code, data, {
          question: (counts) =>
            t('vesselVisits.cancel.question', {
              code: counts.code,
              plans: formatInteger(counts.plans),
              orders: formatInteger(counts.orders),
              containers: formatInteger(counts.containers),
            }),
          questionEmpty: (visitCode) => t('vesselVisits.cancel.questionEmpty', { code: visitCode }),
          kept: (count) => t('vesselVisits.cancel.kept', { count: formatInteger(count) }),
          keptContainers: (count) => t('vesselVisits.cancel.keptContainers', { count: formatInteger(count) }),
          blocked: (count) => t('vesselVisits.cancel.blocked', { count: formatInteger(count) }),
        })
      : null
  // Chưa đọc xong xem trước, đọc lỗi, đang đọc lại, chuyến đã hủy: nút gửi khóa, không có câu chặn riêng.
  const waiting = prompt === null || impactFailed || impact.isFetching
  const block = data && !waiting ? cancelVisitBlock(data, panel.reason) : null
  const heading = alreadyCancelled
    ? t('vesselVisits.cancel.already', { code })
    : (prompt?.question ?? t('vesselVisits.cancel.heading', { code }))

  function submit() {
    if (busy || waiting || block !== null || data === undefined) return
    panel.submit({ version: data.version, reason: panel.reason.trim() })
  }

  return (
    <PanelFrame
      id={id}
      kind="cancel-visit"
      slot="vessel-visit-cancel-panel"
      heading={heading}
      pending={busy}
      onClose={onClose}
    >
      {impact.isPending ? (
        <p role="status" className="body-sm text-slate">
          {t('vesselVisits.cancel.loading')}
        </p>
      ) : impactFailed ? (
        <div role="alert" className="flex flex-col items-start gap-2">
          <p className="body-sm flex items-start gap-2 font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span className="min-w-0 break-words">
              {toApiError(impact.error).status === 404 ? t('vesselVisits.cancel.gone') : toApiError(impact.error).message}
            </span>
          </p>
          <Button type="button" variant="secondary" size="row" pending={impact.isFetching} onClick={() => void impact.refetch()}>
            {impact.isFetching ? t('vesselVisits.retrying') : t('vesselVisits.retry')}
          </Button>
        </div>
      ) : alreadyCancelled ? (
        <p role="status" className="body-sm text-slate">
          {t('vesselVisits.cancel.alreadyHint')}
        </p>
      ) : (
        [prompt?.kept, prompt?.keptContainers].map(
          (line) =>
            line && (
              <p key={line} className="body-sm text-pretty text-slate">
                {line}
              </p>
            ),
        )
      )}
      <ReasonField
        id={reasonId}
        value={panel.reason}
        onChange={panel.changeReason}
        error={panel.reasonError ?? undefined}
        presets="vesselCancel"
        placeholder={t('vesselVisits.cancel.reasonPlaceholder')}
        readOnly={busy}
        focusOnMount
      />
      <FailureAlert panel={panel} submitRef={submitRef} />
      <PanelActions
        submitRef={submitRef}
        submitLabel={busy ? t('vesselVisits.cancel.submitting') : t('vesselVisits.cancel.submit')}
        pending={busy}
        locked={waiting && !busy}
        block={block}
        blockText={prompt?.blocked ?? undefined}
        reasonText={t('vesselVisits.cancel.needReason')}
        danger
        closeLabel={t('vesselVisits.cancel.keep')}
        onSubmit={submit}
        onClose={onClose}
      />
    </PanelFrame>
  )
}
