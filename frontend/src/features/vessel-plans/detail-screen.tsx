import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ChevronLeft, Map as MapIcon, TriangleAlert } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { getVesselPlan, type VesselPlanDetailOut, type VesselPlanItemOut } from '@/client'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { DataTable, type DataTableColumn } from '@/components/ui/data-table'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { useToast } from '@/components/ui/toast'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { ApproveAction, CancelPlanPanel, EditRowPanel, RecomputeAction } from '@/features/vessel-plans/plan-actions'
import { usePlanDrafts, type PlanDrafts } from '@/features/vessel-plans/plan-drafts'
import { forgetPlanForMap, refreshAfterPlanWrite, reloadPlan, reloadPlanData, vesselPlanKeys } from '@/features/vessel-plans/queries'
import {
  approveAction,
  canCancelPlan,
  canDo,
  canEditRow,
  canRecomputePlan,
  computingNote,
  failureLabelKey,
  hasOpenReplacement,
  isPlanFinal,
  isPlanHighlightable,
  isReplacement,
  issueDisplay,
  itemTargetDisplay,
  mapBlock,
  missingReasonCount,
  planJobLimit,
  planStatusChip,
  reasonNote,
  showRtgColumn,
  type ApproveActionInfo,
  type PlanStatusFilter,
} from '@/features/vessel-plans/rules'
import { jobStatusKey, rowNote } from '@/features/work-orders/optimizer'
import { sourceChip, statusChip } from '@/features/work-orders/queue'
import { SOURCE_ICONS } from '@/features/work-orders/source-icons'
import { unwrap } from '@/lib/api'
import { toApiError } from '@/lib/errors'
import { formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'
import { metaQuery } from '@/lib/meta'
import { usePolledQuery } from '@/lib/polled-query'
import { useServerNow } from '@/lib/server-clock'
import { cn } from '@/lib/utils'

// D3 · Kế hoạch tàu, chi tiết (/ke-hoach-tau/<mã KH>; FR-12(a), FR-10, UX-DR8/24/52/53/54; story 6.2 phần
// B), trang con của D3. Câu hỏi chính (EXPERIENCE.md): duyệt được cả lô chưa, dòng nào cần sửa? Khối lớn
// nhất là bảng lệnh. Sửa dòng, tính lại, hủy ở story 6.3 phần B; duyệt ở story 6.4 phần B (xem dưới).
//
// - Đầu trang: mã (h1 `font-mono`), chuyến, trạng thái. Đang COMPUTING: chip `in-progress` "Đang tạo gợi ý
//   vị trí…" kèm dòng "Tối đa N giây" (hạn đọc từ GET /api/meta); quá hạn job (`job_deadline` trước giờ
//   máy chủ) thì dòng đổi thành "Đã quá hạn tính, MIS đang áp dụng luật dự phòng…".
// - Đọc GET /api/vessel-plans/{code} qua `usePolledQuery` (3 giây); kế hoạch đã hủy hay đã bị thay thì
//   thôi poll (dòng độ mới ghi "Đã tạm dừng cập nhật"; "Làm mới" vẫn dùng được). Poll lỗi thì giữ dữ liệu
//   cũ, dòng độ mới báo cũ.
// - `fallback_used`: `banner-info` "Bộ tối ưu không trả kết quả trong N giây. Kế hoạch dùng luật dự
//   phòng."
// - Thanh tóm tắt: Số lệnh, Đã sửa tay, Nguồn dự phòng, Cảnh báo.
// - Bảng lệnh theo thứ tự máy chủ trả: mã lệnh, loại, container, ô đích ("—" khi chưa có), nguồn (chip
//   nguồn như D5), trạng thái lệnh, vấn đề (chip chặn với câu của máy chủ). Không có lệnh nào: "Kế hoạch
//   chưa có lệnh nào.".
// - "Xem trên sơ đồ bãi" (chỉ khi kế hoạch chờ duyệt hay đã duyệt và có ô đích): mở D2 ở block có nhiều ô
//   đích nhất, `?ke-hoach=<mã>` để D2 tô các bay và ô giữ chỗ của kế hoạch. Bấm thì bỏ bản kế hoạch D2 đã
//   đọc trước đó, để D2 đọc bản mới.
// - 404: "Không tìm thấy kế hoạch này." kèm link về danh sách. Lỗi khác lần đầu: câu lỗi kèm "Thử lại".
//
// Thao tác (story 6.3 phần B; panel và nút ở plan-actions.tsx), mỗi nút chỉ hiện khi `me.permissions` có
// đúng operation id của nó:
// - "Sửa dòng" (`retarget_vessel_plan_item`): cột "Thao tác" cuối bảng, chỉ ở dòng dỡ chờ duyệt của kế
//   hoạch chờ duyệt hay đã duyệt (dòng ở lại sau khi duyệt); bấm mở panel ngay dưới dòng (bấm lại thì
//   đóng), mở được nhiều dòng cùng lúc. Mỗi panel đang mở là một bản nháp (plan-drafts.ts) giữ ở màn: poll
//   không xóa; dòng không còn sửa được thì panel đóng (trừ khi đang gửi).
// - Thanh tóm tắt: dưới "Đã sửa tay" thêm "Còn n dòng sửa thiếu lý do" (bản nháp đã chọn ô mà lý do
//   trống), không thiếu mà đã có dòng sửa tay thì "đủ lý do".
// - Vùng thao tác đầu trang: trước hết nút duyệt (`approve_vessel_plan`, story 6.4 phần B): nút chính
//   "Duyệt N lệnh" (kế hoạch chờ duyệt) hay nút phụ "Phát hành N lệnh còn lại" (kế hoạch đã duyệt), chỉ khi
//   `approve_count > 0`; `aria-disabled` kèm "Còn n dòng sửa thiếu lý do" hay "Lưu hoặc bỏ các dòng đang
//   sửa trước khi duyệt."; rồi "Yêu cầu tính lại" (`recompute_vessel_plan`, kế hoạch chờ duyệt) và "Hủy kế
//   hoạch" (`cancel_vessel_plan`, kế hoạch đang tạo gợi ý hay chờ duyệt; mở panel xác nhận ngay dưới đầu
//   trang).
// - Cột "RTG" (RTG nhận lệnh, sau cột trạng thái) khi có dòng đã có RTG hay kế hoạch đã duyệt.
// - Mỗi lúc một thao tác ghi: đang gửi duyệt, tính lại, hủy hay lưu một dòng (và sau khi duyệt/tính lại/hủy
//   thành công, tới khi đọc lại xong) thì mọi nút thao tác khác `aria-disabled`, bấm không làm gì.
// - Lưu dòng gửi `version` ghi lúc mở panel (bản nháp), nên dòng bị người khác sửa trong lúc mở thì máy chủ
//   trả 409 STALE_VERSION; "Tải lại" nhận `version` mới.
// - Panel đóng vì kế hoạch hay dòng đã đổi (không do người dùng): một toast nói lý do. Panel đang gửi thì
//   giữ tới khi có phản hồi.
// - Sau mỗi lần ghi: toast, làm mới D3, D2 (bỏ bản tô kế hoạch, đọc lại ô giữ chỗ) và D1
//   (`refreshAfterPlanWrite`). Duyệt/tính lại/hủy xong thì focus về vùng thông tin kế hoạch (chỗ đứng cố
//   định sau mọi lần ghi trên cả kế hoạch, dù nút vừa bấm còn hay mất).
// - Nút duyệt giữ tới khi có phản hồi và tới khi alert lỗi của nó được bỏ, kể cả khi poll vừa làm kế hoạch
//   hết dòng để duyệt; lúc nút mất mà focus đang ở trong nút (hay alert) thì focus về vùng thông tin.
//
// Kế hoạch thay thế (tàu đổi lịch; story 6.6 phần C; luật ở rules.ts):
// - Kế hoạch thay thế: đầu trang thêm "Kế hoạch thay thế cho KH-…" (link tới kế hoạch cũ). Còn mở (đang
//   tạo gợi ý hay chờ duyệt): banner info nói ô đề xuất chưa giữ chỗ và điều xảy ra khi duyệt; không có
//   "Sửa dòng"/"Yêu cầu tính lại" (máy chủ từ chối), vẫn có "Duyệt N lệnh" và "Hủy kế hoạch". Đang tạo gợi
//   ý mà quá hạn: câu riêng (không dùng luật dự phòng; job không có kết quả thì kế hoạch này bị hủy).
//   MIS đã thôi áp dụng kết quả (`gave_up`, mọi kế hoạch): chip "Không tạo được gợi ý vị trí" và câu nhờ hủy. Bị
//   hủy vì job không có kết quả (`failure`): banner cảnh báo kèm nhãn lỗi, câu của máy chủ và link về kế
//   hoạch cũ. Không bao giờ có banner "dùng luật dự phòng".
// - Kế hoạch cũ có kế hoạch thay thế mở (`replacement_code`, nguồn của khóa): banner info kèm link tới kế
//   hoạch thay thế, câu "đang tạo gợi ý"/"đang chờ duyệt" theo `latest_replacement.status`; sửa dòng, tính
//   lại bị khóa trước; duyệt không có (`approve_count` 0); câu hỏi hủy thêm vế kế hoạch thay thế cũng bị
//   hủy. Kế hoạch đã bị thay (chỉ bằng cách duyệt kế hoạch thay thế mới nhất): dòng "Đã được thay bằng KH-…". Kế
//   hoạch còn chờ duyệt/đã duyệt mà kế hoạch thay thế mới nhất bị hủy vì không có kết quả: banner cảnh báo
//   kèm link tới kế hoạch thay thế. Hủy chính kế hoạch thay thế đang mở: câu hỏi riêng (ô đề xuất chưa giữ
//   chỗ, kế hoạch cũ giữ nguyên).
// - Link sang kế hoạch khác giữ `?trang-thai=` của danh sách.
// - Cột "Ô đích": ô đề xuất kèm nhãn "đề xuất" (chưa duyệt) hay "đề xuất không giữ được" (bị từ chối lúc
//   duyệt) khi dòng chưa có ô đích; dòng hay kế hoạch đã hủy/đã bị thay thì gạch ngang; dòng thay lệnh cũ
//   có dòng phụ "thay L-…" dưới mã lệnh.
//
// Lý do của bộ tối ưu (story 7.3 phần B; luật thuần ở features/work-orders/optimizer.ts):
// - Đầu trang (khi kế hoạch có job): dòng "Job tối ưu: J-… · trạng thái", thêm "Kết quả về muộn" khi job về
//   muộn và "Bộ tối ưu báo lỗi: …" khi job FAILED hay có lý do lỗi (báo lỗi muộn).
// - Mỗi dòng có lý do MIP_REJECTED/NO_MIP_RESULT/LATE/FAILED/EXPIRED: dòng phụ ngắn dưới chip nguồn. Bị
//   loại kèm vi phạm: "Bị loại: HC-1" là `<details>` gốc của trình duyệt (bấm hay Enter/Space mở câu đầy
//   đủ từng vi phạm). Các banner thay thế của 6.6 không đổi.

export function VesselPlanDetailScreen({ me, code, filter }: { me: Me; code: string; filter: PlanStatusFilter | undefined }) {
  const { t } = useTranslation()
  // Kế hoạch đã hủy hay đã bị thay thì thôi poll (không đổi nữa); "Làm mới" vẫn tải lại.
  const [final, setFinal] = useState(false)
  const plan = usePolledQuery<VesselPlanDetailOut>({
    queryKey: vesselPlanKeys.detail(code),
    queryFn: (request) => unwrap(getVesselPlan({ path: { code }, ...request })),
    paused: final,
  })
  if (plan.data && isPlanFinal(plan.data.status) && !final) setFinal(true)
  const loadError = plan.error ? toApiError(plan.error) : null
  const notFound = loadError?.status === 404

  return (
    <AppShell
      me={me}
      heading={plan.data?.code ?? code}
      headingClassName="font-mono"
      width={screenWidth('/ke-hoach-tau')}
      breadcrumb={<BackLink filter={filter} />}
    >
      {notFound ? (
        <div role="status" className="flex flex-col items-start gap-4 rounded-xl bg-panel p-4 sm:p-6">
          <p className="body text-pretty text-ink">{t('vesselPlans.detail.notFound')}</p>
          <Button asChild variant="secondary">
            <Link to="/ke-hoach-tau" search={{ 'trang-thai': filter }}>
              {t('vesselPlans.detail.backToList')}
            </Link>
          </Button>
        </div>
      ) : plan.data ? (
        <PlanDetail
          me={me}
          plan={plan.data}
          filter={filter}
          freshness={
            <Freshness
              updatedAt={plan.updatedAt}
              stale={plan.stale}
              refreshing={plan.refreshing}
              onRefresh={plan.refresh}
              paused={final}
            />
          }
        />
      ) : loadError ? (
        <LoadError message={t('vesselPlans.detail.loadError')} error={plan.error} retrying={plan.refreshing} onRetry={plan.refresh} />
      ) : (
        <DetailSkeleton />
      )}
    </AppShell>
  )
}

/** Link nhỏ trên h1 về danh sách D3, giữ bộ lọc. */
function BackLink({ filter }: { filter: PlanStatusFilter | undefined }) {
  const { t } = useTranslation()
  return (
    <Link
      to="/ke-hoach-tau"
      search={{ 'trang-thai': filter }}
      className="body-sm -ml-1 inline-flex min-h-11 items-center gap-1 self-start rounded-md pr-2 font-medium text-slate no-underline hover:text-ink"
    >
      <ChevronLeft aria-hidden="true" className="size-5" />
      {t(SCREENS['/ke-hoach-tau'].titleKey)}
    </Link>
  )
}

/** id của nút "Sửa dòng" (trả focus về đây khi panel đóng) và của panel dưới dòng (`aria-controls`). */
function editOpenerId(orderId: number): string {
  return `ke-hoach-${orderId}-sua`
}

function editPanelId(orderId: number): string {
  return `ke-hoach-${orderId}-sua-khoi`
}

const CANCEL_OPENER_ID = 'ke-hoach-huy'
const CANCEL_PANEL_ID = 'ke-hoach-huy-khoi'

function PlanDetail({
  me,
  plan,
  filter,
  freshness,
}: {
  me: Me
  plan: VesselPlanDetailOut
  /** Bộ lọc của danh sách (`?trang-thai=`), giữ trên link sang kế hoạch khác. */
  filter: PlanStatusFilter | undefined
  freshness: ReactNode
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const toast = useToast()
  const now = useServerNow()
  const headerRef = useRef<HTMLElement>(null)
  const computing = plan.status === 'COMPUTING'
  const note = computingNote(plan, now)
  const block = isPlanHighlightable(plan.status) ? mapBlock(plan.items) : null

  const showRecompute = canDo(me.permissions, 'recompute') && canRecomputePlan(plan)
  const replacement = isReplacement(plan)
  const openReplacement = plan.open_replacement
  const latest = plan.latest_replacement
  const jobLimit = planJobLimit(useQuery({ ...metaQuery, retry: true }).data?.job_deadline_vessel_batch_seconds)
  const n = jobLimit === null ? null : formatInteger(jobLimit)
  const showCancel = canDo(me.permissions, 'cancel') && canCancelPlan(plan.status)
  const canEdit = canDo(me.permissions, 'retarget')
  const approve = approveAction(plan, me.permissions)

  // Câu báo người dùng vì sao panel tự đóng (kế hoạch hay dòng đã đổi); toast ở effect dưới (không gọi toast
  // lúc render). `seq` tăng mỗi lần.
  const [notice, setNotice] = useState<{ text: string; seq: number } | null>(null)
  const shownNotice = useRef(0)
  useEffect(() => {
    if (notice === null || notice.seq === shownNotice.current) return
    shownNotice.current = notice.seq
    toast(notice.text)
  }, [notice, toast])
  function announce(text: string) {
    setNotice((previous) => ({ text, seq: (previous?.seq ?? 0) + 1 }))
  }

  // Bản nháp "Sửa dòng": dòng không còn sửa được (kế hoạch hết chờ duyệt, dòng đã đổi) thì bỏ, trừ dòng
  // đang gửi; báo một câu.
  const drafts = usePlanDrafts()
  const dropped = drafts.prune(plan, plan.items)
  if (dropped.length > 0) {
    const codes = dropped.map((id) => plan.items.find((item) => item.id === id)?.code ?? `#${id}`)
    announce(t('vesselPlans.actions.retarget.dropped', { code: codes.join(', ') }))
  }

  // Panel "Hủy kế hoạch": kế hoạch không còn hủy được (đã duyệt, đã hủy ở nơi khác) thì đóng, trừ khi đang
  // gửi; báo một câu.
  const [cancelOpen, setCancelOpen] = useState(false)
  const [cancelPending, setCancelPending] = useState(false)
  const [recomputePending, setRecomputePending] = useState(false)
  const [approvePending, setApprovePending] = useState(false)
  const [approveFailed, setApproveFailed] = useState(false)
  // Nút duyệt lần cuối hiện: poll trong lúc đang gửi (hay lúc alert lỗi đang hiện) có thể làm `approve`
  // thành null (vd. mọi dòng vừa phát hành), nút vẫn giữ tới khi có phản hồi (phản hồi phải về tới nút để
  // toast và làm mới) và tới khi alert lỗi được bỏ (người dùng phải đọc được câu lỗi).
  const [lastApprove, setLastApprove] = useState<ApproveActionInfo | null>(approve)
  if (approve !== null && (approve.kind !== lastApprove?.kind || approve.count !== lastApprove.count)) setLastApprove(approve)
  const shownApprove = approve ?? (approvePending || approveFailed ? lastApprove : null)
  // Focus đang ở trong nút duyệt hay alert của nó: nút mất thì focus về vùng thông tin kế hoạch (không rơi
  // về body). Bỏ khi focus sang chỗ khác ngoài nút.
  const approveFocused = useRef(false)
  const approveShown = shownApprove !== null
  useEffect(() => {
    if (approveShown || !approveFocused.current) return
    approveFocused.current = false
    const active = document.activeElement
    if (active === null || active === document.body) headerRef.current?.focus()
  }, [approveShown])
  if (cancelOpen && !showCancel && !cancelPending) {
    setCancelOpen(false)
    announce(t('vesselPlans.actions.cancel.planChanged'))
  }

  // Duyệt/tính lại/hủy vừa xong mà chi tiết chưa đọc lại: vẫn khóa (bấm lại lúc này chỉ nhận 409).
  const [settling, setSettling] = useState(0)
  // Một thao tác ghi đang chạy: mọi nút thao tác khác khóa.
  const writing = drafts.pending.size > 0 || recomputePending || cancelPending || approvePending || settling > 0

  const code = plan.code
  const afterWrite = useCallback(
    (text: string) => {
      toast(text)
      void refreshAfterPlanWrite(queryClient, code)
    },
    [toast, queryClient, code],
  )
  /** Sau duyệt/tính lại/hủy: focus về vùng thông tin kế hoạch (chỗ đứng cố định sau mọi lần ghi trên cả kế
   *  hoạch, dù nút vừa bấm còn hay mất); khóa tới khi đọc lại xong. */
  function afterPlanWrite(text: string) {
    headerRef.current?.focus()
    toast(text)
    setSettling((value) => value + 1)
    void refreshAfterPlanWrite(queryClient, code).finally(() => setSettling((value) => value - 1))
  }
  const reloadDetail = useCallback(() => void reloadPlan(queryClient, code), [queryClient, code])
  const { adoptVersion } = drafts
  /** "Tải lại" của panel dòng: đọc lại chi tiết, bản nháp nhận `version` mới của dòng. */
  const reloadRow = useCallback(
    async (orderId: number) => {
      const fresh = await reloadPlanData(queryClient, code)
      if (fresh === null) return false
      const row = fresh.items.find((item) => item.id === orderId)
      if (row) adoptVersion(orderId, row.version)
      return true
    },
    [queryClient, code, adoptVersion],
  )

  function closeEdit(orderId: number) {
    // Panel (đang có focus) sắp biến mất: focus về nút "Sửa dòng" của dòng.
    document.getElementById(editOpenerId(orderId))?.focus()
    drafts.close(orderId)
  }

  function toggleEdit(row: VesselPlanItemOut) {
    if (writing) return
    if (drafts.isOpen(row.id)) closeEdit(row.id)
    else drafts.open(row.id, row.version)
  }

  function closeCancel() {
    document.getElementById(CANCEL_OPENER_ID)?.focus()
    setCancelOpen(false)
  }

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
        <section
          ref={headerRef}
          tabIndex={-1}
          aria-label={t('vesselPlans.detail.headerLabel')}
          data-slot="plan-header"
          className="flex flex-col items-start gap-2 rounded-sm focus-visible:outline-offset-4"
        >
          <p data-slot="plan-visit" className="body font-medium text-ink">
            {t('vesselPlans.detail.visit', { visit: plan.visit_code })}
          </p>
          {replacement && plan.supersedes_code !== null && (
            <p data-slot="plan-replacement-of" className="body-sm text-slate">
              {withLink(
                t('vesselPlans.replacement.supersedes', { code: plan.supersedes_code }),
                <PlanLink code={plan.supersedes_code} slot="plan-supersedes-link" filter={filter} />,
              )}
            </p>
          )}
          {plan.job && <PlanJobLine job={plan.job} />}
          {computing ? (
            <div data-slot="plan-computing" className="flex flex-wrap items-center gap-x-3 gap-y-1">
              {note === 'gaveUp' ? (
                <Chip variant="warning">{t('vesselPlans.detail.gaveUpChip')}</Chip>
              ) : (
                <Chip variant="in-progress">{t('vesselPlans.detail.computing')}</Chip>
              )}
              <span data-slot="plan-computing-limit" data-note={note} className="body-sm text-pretty text-slate">
                {note === 'gaveUp'
                  ? openReplacement
                    ? t('vesselPlans.detail.replacementGaveUp', { code: plan.supersedes_code ?? '' })
                    : t('vesselPlans.detail.gaveUp')
                  : note === 'overdue'
                    ? t('vesselPlans.detail.computingOverdue')
                    : note === 'replacementOverdue'
                      ? t('vesselPlans.detail.replacementComputingOverdue', { code: plan.supersedes_code ?? '' })
                      : n !== null && t('vesselPlans.detail.computingLimit', { n })}
              </span>
            </div>
          ) : (
            <span data-slot="plan-status" data-status={plan.status}>
              <Chip variant={planStatusChip(plan.status)}>{plan.status_label}</Chip>
            </span>
          )}
        </section>
        <div className="flex flex-col items-end gap-y-2">
          <div className="flex flex-wrap items-center justify-end gap-x-3 gap-y-2">
            {freshness}
            {block !== null && (
              <Button asChild variant="secondary" size="row">
                <Link
                  to="/bai/$code"
                  params={{ code: block }}
                  search={{ 'ke-hoach': plan.code }}
                  data-slot="plan-map-link"
                  onClick={() => forgetPlanForMap(queryClient, plan.code)}
                >
                  <MapIcon aria-hidden="true" className="size-4" />
                  {t('vesselPlans.detail.viewOnMap')}
                </Link>
              </Button>
            )}
          </div>
          {(shownApprove !== null || showRecompute || showCancel) && (
            <div
              role="group"
              aria-label={t('vesselPlans.actions.headerLabel')}
              data-slot="plan-actions"
              className="flex flex-wrap items-start justify-end gap-x-3 gap-y-2"
            >
              {shownApprove !== null && (
                <div
                  className="contents"
                  onFocus={() => {
                    approveFocused.current = true
                  }}
                  onBlur={(event) => {
                    // Phần tử có focus bị gỡ khỏi DOM: `relatedTarget` null, vẫn coi là ở trong nút.
                    const next = event.relatedTarget
                    if (next instanceof Node && !event.currentTarget.contains(next)) approveFocused.current = false
                  }}
                >
                  <ApproveAction
                    plan={plan}
                    action={shownApprove}
                    drafts={drafts.drafts}
                    locked={writing}
                    onDone={afterPlanWrite}
                    onStale={reloadDetail}
                    onPendingChange={setApprovePending}
                    onFailureChange={setApproveFailed}
                  />
                </div>
              )}
              {showRecompute && (
                <RecomputeAction
                  plan={plan}
                  draftCount={drafts.drafts.length}
                  locked={writing}
                  onDone={afterPlanWrite}
                  onStale={reloadDetail}
                  onPendingChange={setRecomputePending}
                />
              )}
              {showCancel && (
                <Button
                  id={CANCEL_OPENER_ID}
                  type="button"
                  variant="secondary"
                  size="row"
                  data-slot="plan-cancel-open"
                  aria-expanded={cancelOpen}
                  aria-controls={cancelOpen ? CANCEL_PANEL_ID : undefined}
                  aria-disabled={writing || undefined}
                  onClick={() => {
                    if (writing) return
                    if (cancelOpen) closeCancel()
                    else setCancelOpen(true)
                  }}
                >
                  {t('vesselPlans.actions.cancel.open')}
                </Button>
              )}
            </div>
          )}
        </div>
      </div>

      {cancelOpen && (
        <CancelPlanPanel
          id={CANCEL_PANEL_ID}
          plan={plan}
          locked={writing}
          onClose={closeCancel}
          onDone={(text) => {
            setCancelOpen(false)
            drafts.clear()
            afterPlanWrite(text)
          }}
          onStale={reloadDetail}
          onPendingChange={setCancelPending}
        />
      )}

      {hasOpenReplacement(plan) && plan.replacement_code !== null && (
        <Banner variant="info" data-slot="plan-replacement-open" data-computing={latest?.status === 'COMPUTING' || undefined}>
          {withLink(
            t(latest?.status === 'COMPUTING' ? 'vesselPlans.replacement.openComputing' : 'vesselPlans.replacement.open', {
              code: plan.replacement_code,
            }),
            <PlanLink code={plan.replacement_code} slot="plan-replacement-link" filter={filter} inBanner />,
          )}
        </Banner>
      )}

      {plan.status === 'SUPERSEDED' && latest !== null && (
        <Banner variant="info" data-slot="plan-superseded-by">
          {withLink(
            t('vesselPlans.replacement.supersededBy', { code: latest.code }),
            <PlanLink code={latest.code} slot="plan-superseded-by-link" filter={filter} inBanner />,
          )}
        </Banner>
      )}

      {(plan.status === 'PENDING_APPROVAL' || plan.status === 'APPROVED') &&
        latest?.status === 'CANCELLED' &&
        latest.failure_code != null && (
          <Banner variant="warning" data-slot="plan-latest-replacement-failed">
            {withLink(
              t('vesselPlans.replacement.latestFailed', {
                code: latest.code,
                label: t(failureLabelKey(latest.failure_code)),
              }),
              <PlanLink code={latest.code} slot="plan-latest-replacement-link" filter={filter} inBanner />,
            )}
          </Banner>
        )}

      {openReplacement && plan.supersedes_code !== null && (
        <Banner variant="info" data-slot="plan-replacement-note">
          {t('vesselPlans.replacement.note', { code: plan.supersedes_code })}
        </Banner>
      )}

      {plan.failure && (
        <Banner variant="warning" data-slot="plan-replacement-failure" title={t(failureLabelKey(plan.failure.code))}>
          <span data-slot="plan-replacement-failure-message">{plan.failure.message}</span>
          {plan.supersedes_code !== null && (
            <>
              {' '}
              {withLink(
                t('vesselPlans.replacement.failureBack', { code: plan.supersedes_code }),
                <PlanLink code={plan.supersedes_code} slot="plan-replacement-back" filter={filter} inBanner />,
              )}
            </>
          )}
        </Banner>
      )}

      {plan.fallback_used && (
        <Banner variant="info" data-slot="plan-fallback">
          {n === null ? t('vesselPlans.detail.fallbackNoLimit') : t('vesselPlans.detail.fallback', { n })}
        </Banner>
      )}

      <SummaryBar plan={plan} missing={missingReasonCount(drafts.drafts)} />

      <ItemsTable
        planCode={plan.code}
        planStatus={plan.status}
        openReplacement={openReplacement}
        items={plan.items}
        showRtg={showRtgColumn(plan.status, plan.items)}
        edit={
          canEdit
            ? {
                drafts,
                locked: writing,
                editable: (row) => canEditRow(plan, row),
                onToggle: toggleEdit,
                onClose: closeEdit,
                onDone: (orderId, text) => {
                  document.getElementById(editOpenerId(orderId))?.focus()
                  drafts.close(orderId)
                  afterWrite(text)
                },
                onStale: reloadDetail,
                onReload: reloadRow,
              }
            : undefined
        }
      />
    </div>
  )
}

/** Dòng job tối ưu ở đầu trang: mã, trạng thái; về muộn; lý do bộ tối ưu báo lỗi (job FAILED, hay có
 *  lý do dù job EXPIRED vì báo lỗi muộn). */
function PlanJobLine({ job }: { job: NonNullable<VesselPlanDetailOut['job']> }) {
  const { t } = useTranslation()
  return (
    <p data-slot="plan-job" data-status={job.status} className="body-sm flex flex-wrap items-baseline gap-x-2 gap-y-1 text-slate">
      <span>{t('optimizer.planJob')}</span>
      <span data-slot="plan-job-code" className="mono-id text-ink">
        {job.code}
      </span>
      <span aria-hidden="true">·</span>
      <span data-slot="plan-job-status">{t(jobStatusKey(job.status))}</span>
      {job.late && (
        <>
          <span aria-hidden="true">·</span>
          <span data-slot="plan-job-late" className="font-medium text-status-warning-text">
            {t('optimizer.planLate')}
          </span>
        </>
      )}
      {/* Báo lỗi muộn được lưu EXPIRED kèm `late` và lý do: lý do hiện mọi khi có. */}
      {(job.status === 'FAILED' || Boolean(job.fail_reason?.trim())) && (
        <>
          <span aria-hidden="true">·</span>
          <span data-slot="plan-job-failed" className="text-ink">
            {t('optimizer.planFailed', { reason: job.fail_reason?.trim() || t('optimizer.noReason') })}
          </span>
        </>
      )}
    </p>
  )
}

/** Dòng phụ dưới chip nguồn của một dòng D3: vì sao bộ tối ưu không đóng góp ô cho dòng này. */
function ItemOptimizerNote({ row }: { row: VesselPlanItemOut }) {
  const { t } = useTranslation()
  const note = rowNote(row.optimizer)
  if (note === null) return null
  if (note.kind === 'text') {
    return (
      <span data-slot="item-optimizer" data-reason={row.optimizer?.reason_kind} className="body-sm whitespace-normal text-slate">
        {t(note.key)}
      </span>
    )
  }
  return (
    <details data-slot="item-optimizer" data-reason="MIP_REJECTED" className="body-sm whitespace-normal">
      <summary className="cursor-pointer rounded-sm font-medium text-status-warning-text marker:text-slate">
        {t('optimizer.short.rejected', { codes: note.codes })}
      </summary>
      <ul data-slot="item-optimizer-violations" className="mt-1 flex max-w-80 flex-col gap-0.5 text-ink">
        {note.lines.map((line, index) => (
          <li key={`${index}-${line}`}>{line}</li>
        ))}
      </ul>
    </details>
  )
}

/** Link mã kế hoạch (`font-mono`, gạch chân) tới chi tiết D3 của kế hoạch khác: kế hoạch cũ hay kế hoạch
 *  thay thế; giữ bộ lọc của danh sách (`?trang-thai=`) để link về danh sách ở trang đó vẫn đúng bộ lọc.
 *  Trong banner thì chữ cùng màu chữ của dải. `children` do `Trans` điền (mã kế hoạch). */
/** Câu dịch có một đoạn `<link>…</link>`: thay đoạn đó bằng `link` (không dùng `Trans`: react-i18next coi
 *  component không có children là thẻ rỗng, rồi in lại chữ bên trong sau link). */
function withLink(text: string, link: ReactNode): ReactNode {
  const match = /^([\s\S]*?)<link>[\s\S]*?<\/link>([\s\S]*)$/.exec(text)
  if (!match) return text
  return (
    <>
      {match[1]}
      {link}
      {match[2]}
    </>
  )
}

function PlanLink({
  code,
  slot,
  filter,
  inBanner = false,
  children,
}: {
  code: string
  slot: string
  filter: PlanStatusFilter | undefined
  inBanner?: boolean
  children?: ReactNode
}) {
  return (
    <Link
      to="/ke-hoach-tau/$code"
      params={{ code }}
      search={{ 'trang-thai': filter }}
      data-slot={slot}
      className={cn(
        'mono-id rounded-sm underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2',
        inBanner ? 'text-current' : 'text-ink',
      )}
    >
      {children ?? code}
    </Link>
  )
}

/** Thanh tóm tắt (EXPERIENCE.md "Thanh tóm tắt duyệt"): số lệnh, số dòng sửa tay (kèm còn bao nhiêu dòng
 *  sửa thiếu lý do, hay "Đã đủ lý do"), số dòng dự phòng, số cảnh báo. */
function SummaryBar({ plan, missing }: { plan: VesselPlanDetailOut; missing: number }) {
  const { t } = useTranslation()
  const note = reasonNote(plan.summary.edited_count, missing)
  const items = [
    { key: 'orders', term: t('vesselPlans.summary.orders'), value: plan.summary.order_count },
    { key: 'edited', term: t('vesselPlans.summary.edited'), value: plan.summary.edited_count },
    { key: 'fallback', term: t('vesselPlans.summary.fallback'), value: plan.summary.fallback_count },
    { key: 'warnings', term: t('vesselPlans.summary.warnings'), value: plan.summary.warning_count },
  ]
  return (
    <section aria-label={t('vesselPlans.summary.label')} data-slot="plan-summary" className="rounded-xl bg-panel p-4">
      <dl className="flex flex-wrap gap-x-8 gap-y-2">
        {items.map((item) => (
          <div key={item.key} data-slot={`summary-${item.key}`} className="flex flex-col">
            <dt className="label text-muted-foreground">{item.term}</dt>
            <dd data-slot="summary-value" className="body font-medium text-ink tabular-nums">
              {formatInteger(item.value)}
            </dd>
            {item.key === 'edited' && note !== null && (
              <dd
                data-slot="summary-reasons"
                data-state={note.kind}
                className={
                  note.kind === 'missing'
                    ? 'body-sm flex items-start gap-1.5 font-medium text-status-warning-text'
                    : 'body-sm text-slate'
                }
              >
                {note.kind === 'missing' ? (
                  <>
                    <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                    <span>{t('vesselPlans.summary.missingReason', { count: formatInteger(note.count) })}</span>
                  </>
                ) : (
                  t('vesselPlans.summary.reasonsComplete')
                )}
              </dd>
            )}
          </div>
        ))}
      </dl>
    </section>
  )
}

/** Cột "Thao tác" và panel "Sửa dòng" dưới dòng (người có quyền). Cột chỉ có khi ít nhất một dòng sửa
 *  được; panel của bản nháp đang mở vẫn hiện (bản nháp đang gửi giữ tới khi có phản hồi, kể cả khi kế
 *  hoạch vừa hết chờ duyệt). */
interface ItemsTableEdit {
  drafts: PlanDrafts
  /** Một thao tác ghi đang chạy: nút "Sửa dòng" và nút lưu của panel khác khóa. */
  locked: boolean
  /** Dòng có nút "Sửa dòng". */
  editable: (row: VesselPlanItemOut) => boolean
  onToggle: (row: VesselPlanItemOut) => void
  onClose: (orderId: number) => void
  onDone: (orderId: number, toast: string) => void
  onStale: () => void
  /** "Tải lại" sau 409 của panel dòng; false khi đọc lỗi. */
  onReload: (orderId: number) => Promise<boolean>
}

function ItemsTable({
  planCode,
  planStatus,
  openReplacement,
  items,
  showRtg,
  edit,
}: {
  planCode: string
  planStatus: VesselPlanDetailOut['status']
  openReplacement: boolean
  items: readonly VesselPlanItemOut[]
  /** Có cột "RTG" (RTG nhận lệnh): ít nhất một dòng đã có RTG, hay kế hoạch đã duyệt. */
  showRtg: boolean
  edit?: ItemsTableEdit
}) {
  const { t } = useTranslation()
  if (items.length === 0) {
    return (
      <p data-slot="plan-items-empty" className="body rounded-xl bg-panel p-4 text-pretty text-slate">
        {t('vesselPlans.items.empty')}
      </p>
    )
  }
  const columns: DataTableColumn<VesselPlanItemOut>[] = [
    {
      id: 'code',
      header: t('vesselPlans.items.columns.code'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <span className="flex flex-col">
          <span data-slot="item-code" className="mono-id text-ink">
            {row.code}
          </span>
          {row.replaces_code !== null && (
            <span data-slot="item-replaces" className="body-sm text-slate">
              {t('vesselPlans.items.replaces', { code: row.replaces_code })}
            </span>
          )}
        </span>
      ),
    },
    { id: 'kind', header: t('vesselPlans.items.columns.kind'), className: 'whitespace-nowrap', cell: (row) => row.kind_label },
    {
      id: 'container',
      header: t('vesselPlans.items.columns.container'),
      className: 'whitespace-nowrap',
      cell: (row) => (
        <span data-slot="item-container" className="mono-id text-ink">
          {row.container.number_display}
        </span>
      ),
    },
    {
      id: 'target',
      header: t('vesselPlans.items.columns.target'),
      className: 'whitespace-nowrap',
      cell: (row) => {
        // Story 6.6 phần C: dòng chưa có ô đích mà có ô đề xuất hiện ô đề xuất kèm nhãn nhỏ: "đề xuất" (kế
        // hoạch thay thế chưa duyệt, ô chưa giữ chỗ) hay "đề xuất không giữ được" (bị từ chối lúc duyệt).
        // Dòng hay kế hoạch đã hủy/đã bị thay thì gạch ngang.
        const display = itemTargetDisplay(row, { status: planStatus, open_replacement: openReplacement })
        if (display.kind === 'target') {
          return (
            <span data-slot="item-target" className="mono-id text-ink">
              {display.code}
            </span>
          )
        }
        if (display.kind === 'proposed' || display.kind === 'refused') {
          const refused = display.kind === 'refused'
          return (
            <span className="inline-flex items-baseline gap-1.5">
              <span data-slot="item-proposed" className="mono-id">
                {display.code}
              </span>
              <span data-slot={refused ? 'item-refused-label' : 'item-proposed-label'} className="label text-slate">
                {t(refused ? 'vesselPlans.items.refused' : 'vesselPlans.items.proposed')}
              </span>
            </span>
          )
        }
        return (
          <span data-slot="item-target" className="text-slate">
            {t('vesselPlans.dash')}
          </span>
        )
      },
    },
    {
      id: 'source',
      header: t('vesselPlans.items.columns.source'),
      className: 'whitespace-nowrap [overflow-wrap:normal]',
      cell: (row) => {
        const source = sourceChip(row.target_source)
        const chip = source ? (
          <Chip variant="source" icon={SOURCE_ICONS[source.icon]} data-slot="item-source" data-source={row.target_source ?? undefined}>
            {t(source.labelKey)}
          </Chip>
        ) : null
        if (rowNote(row.optimizer) === null) return chip
        return (
          <span className="flex flex-col items-start gap-1">
            {chip}
            <ItemOptimizerNote row={row} />
          </span>
        )
      },
    },
    {
      id: 'status',
      header: t('vesselPlans.items.columns.status'),
      className: 'max-xl:min-w-32',
      cell: (row) => (
        <span data-slot="item-status" data-status={row.status}>
          <Chip variant={statusChip(row.status)}>{row.status_label}</Chip>
        </span>
      ),
    },
    ...(showRtg
      ? [
          {
            id: 'rtg',
            header: t('vesselPlans.items.columns.rtg'),
            className: 'whitespace-nowrap',
            cell: (row: VesselPlanItemOut) =>
              row.rtg_code ? (
                <span data-slot="item-rtg" className="mono-id text-ink">
                  {row.rtg_code}
                </span>
              ) : (
                <span data-slot="item-rtg" className="text-slate">
                  {t('vesselPlans.dash')}
                </span>
              ),
          },
        ]
      : []),
    {
      id: 'issue',
      header: t('vesselPlans.items.columns.issue'),
      className: 'max-xl:min-w-48',
      cell: (row) => {
        if (!row.issue) return null
        // Story 6.5 phần B: dòng bị giữ ghi "Bị giữ" trong chip, câu lý do cạnh chip bằng chữ thường.
        const issue = issueDisplay(row.issue, t('containers.detail.held'))
        const chip = (
          <Chip
            variant="blocked"
            data-slot="item-issue"
            data-reason={row.issue.reason_code}
            data-held={issue.held || undefined}
          >
            {issue.chipText}
          </Chip>
        )
        if (issue.detail === null) return chip
        return (
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {chip}
            <span data-slot="item-issue-detail" className="body-sm whitespace-normal text-ink">
              {issue.detail}
            </span>
          </span>
        )
      },
    },
  ]

  if (edit && items.some(edit.editable)) {
    columns.push({
      id: 'actions',
      header: t('vesselPlans.actions.column'),
      className: 'whitespace-nowrap [overflow-wrap:normal]',
      cell: (row) => {
        if (!edit.editable(row)) return null
        const open = edit.drafts.isOpen(row.id)
        return (
          <Button
            id={editOpenerId(row.id)}
            type="button"
            variant="secondary"
            size="row"
            data-slot="item-edit"
            aria-label={t('vesselPlans.actions.editRowLabel', { code: row.code })}
            aria-expanded={open}
            aria-controls={open ? editPanelId(row.id) : undefined}
            aria-disabled={edit.locked || undefined}
            onClick={() => edit.onToggle(row)}
          >
            {t('vesselPlans.actions.editRow')}
          </Button>
        )
      },
    })
  }

  return (
    <DataTable
      label={t('vesselPlans.items.tableLabel')}
      columns={columns}
      rows={items}
      rowKey={(row) => row.id}
      rowProps={(row) => ({ 'data-order': row.code })}
      minWidthClassName="min-w-240"
      expandedRow={
        edit
          ? (row) => {
              const draft = edit.drafts.drafts.find((entry) => entry.orderId === row.id)
              return draft ? (
                <EditRowPanel
                  id={editPanelId(row.id)}
                  planCode={planCode}
                  row={row}
                  version={draft.version}
                  locked={edit.locked}
                  items={items}
                  onClose={() => edit.onClose(row.id)}
                  onDone={(text) => edit.onDone(row.id, text)}
                  onStale={edit.onStale}
                  onReload={() => edit.onReload(row.id)}
                  onDraftChange={edit.drafts.update}
                  onPendingChange={edit.drafts.setPending}
                />
              ) : null
            }
          : undefined
      }
    />
  )
}

/** Đang tải: khung đúng hình nền mist, kèm chữ trạng thái. */
function DetailSkeleton() {
  const { t } = useTranslation()
  return (
    <div aria-busy="true" className="flex flex-col gap-4 rounded-xl bg-panel p-4 sm:p-6">
      <p role="status" className="label text-muted-foreground">
        {t('vesselPlans.detail.loading')}
      </p>
      <span aria-hidden="true" className="block h-8 w-48 max-w-full rounded-sm bg-mist motion-safe:animate-pulse" />
      {Array.from({ length: 6 }, (_, index) => (
        <span key={index} aria-hidden="true" className="block h-5 w-full rounded-sm bg-mist motion-safe:animate-pulse" />
      ))}
    </div>
  )
}
