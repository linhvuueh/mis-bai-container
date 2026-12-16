import { useQuery, useQueryClient, type QueryObserverResult } from '@tanstack/react-query'
import { Link, useNavigate, useRouter } from '@tanstack/react-router'
import { ChevronLeft, OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import {
  approveGateTransaction,
  getGateTransaction,
  rejectGateTransaction,
  type TransactionOut,
} from '@/client'
import { Banner } from '@/components/ui/banner'
import { Button, type ButtonProps } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { FieldActions, FieldExceptionButton, FieldPrimaryButton } from '@/components/ui/field-actions'
import { hasReason, ReasonField, ReasonMissingNote, type ReasonPresets } from '@/components/ui/reason-field'
import { decisionOf, documentRows, withPeriod, type DocumentRow } from '@/features/gate-transactions/approval'
import { handOverDecision } from '@/features/gate-transactions/decision-notice'
import { CARGO_KEYS, DOCUMENT_LABEL_KEYS, KIND_KEYS, LABEL_KEYS } from '@/features/gate-transactions/labels'
import { gateTransactionKeys } from '@/features/gate-transactions/queries'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import { useFrame } from '@/features/shell/use-frame'
import { useAction } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import { ErrorCode, toApiError, type ApiError } from '@/lib/errors'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'
import { cn } from '@/lib/utils'

// G1 · hồ sơ chờ duyệt (/cho-duyet/<id>; FR-04, story 3.2 phần B), trang con của G1. Bề mặt: Màn
// GATE, điện thoại · Chế độ: Hiện trường · Núm 1/1/4 · Theme: theo nút Sáng/Tối. Câu hỏi chính: hồ sơ
// này duyệt được không? Khối lớn nhất là hồ sơ: loại giao dịch, số container cỡ `mono-key`, rồi điều
// kiện container ("Bị giữ" kèm từng lý do của máy chủ, hoặc "Đủ điều kiện") và các dòng chứng từ có
// giá trị (approval.ts `documentRows`, nhãn chung với K1/K2 ở labels.ts). Đọc GET
// /api/gate-transactions/{id} một lần (không poll: thanh đáy không được tự biến mất dưới ngón tay).
//
// Thanh đáy (field-actions.tsx): "Từ chối" (ngoại lệ) ở trên, "Duyệt" (chính) ở dưới cùng. Container
// "Bị giữ" vẫn duyệt được (FR-04: GATE tự đánh giá).
//
// - Duyệt: `useAction` (Idempotency-Key). Thành công thì về danh sách, đầu danh sách có
//   `banner-success` "Đã duyệt GD-… Mã lượt LX-…" (decision-notice.ts), thẻ đó không còn.
// - Từ chối: ô lý do mở ngay trong trang (không modal) và nhận focus; thanh đáy đổi sang "Hủy"
//   (ngoại lệ) và "Gửi từ chối" (chính). Chưa có lý do thì "Gửi từ chối" `aria-disabled` kèm "Cần lý
//   do để lưu"; Enter trong ô cũng gửi. Lỗi lý do của máy chủ (422) hiện dưới ô. Thành công thì về
//   danh sách với dải "Đã từ chối giao dịch của <số container>.".
// - 409 (GATE khác đã quyết trước) hoặc 404: đọc lại hồ sơ (chưa hiện khối lỗi trong lúc đọc). Hồ sơ
//   không còn `PENDING` (kể cả mở thẳng đường dẫn) thì hiện `banner-info` "Giao dịch này đã được xử
//   lý: …", ẩn thanh đáy, có link "Về danh sách chờ duyệt" (nhận focus sau khi đọc lại).
// - Máy chủ trả lời thành công khi GATE đã rời hồ sơ: không kéo về danh sách, chỉ cập nhật cache.
// - Mạng, 5xx: khối lỗi đầu trang (nhận focus) kèm "Thử lại" gửi lại cùng key; bấm lại nút chính lúc
//   này cũng là thử lại. Sửa lý do sau lỗi đó thì lần gửi sau là yêu cầu mới. 401: về đăng nhập.
// - Không có giao dịch (404): câu không tìm thấy kèm link về danh sách.
//
// Máy tính (≥ 1024px, story 3.2 phần C; khung top bar, use-frame.ts): cùng nội dung và cùng một bản
// luồng (state, `useAction`, `finish`, `handleError` ở `Dossier`), chỉ phần trình bày đổi theo khung:
// chữ cỡ máy tính, hồ sơ là một khối panel trong khung `page`; không có thanh đáy cố định mà là hàng
// nút cỡ app (44px) ngay dưới nội dung: "Duyệt" (chính) và "Từ chối" (phụ); khi từ chối, ô lý do cỡ
// mặc định mở trong trang và hàng nút đổi sang "Gửi từ chối" (chính, `aria-disabled` kèm "Cần lý do để
// lưu") và "Hủy" (phụ). Hai khung dùng chung một `FieldActions` (chế độ `inline` ở máy tính), nên đổi
// cỡ cửa sổ qua 1024px không gỡ `Dossier` hay nội dung hồ sơ: lý do đang gõ và focus còn nguyên.

const ERROR_ID = 'g1-loi'
const REASON_ID = 'g1-ly-do'
const REJECT_FORM_ID = 'g1-tu-choi'
/** Bộ lý do từ chối có sẵn theo loại giao dịch (khách hàng đọc được lý do này). */
const REJECT_PRESETS = {
  EXPORT_DROP: 'rejectExportDrop',
  IMPORT_PICKUP: 'rejectImportPickup',
  EMPTY_DROP: 'rejectEmptyDrop',
  EMPTY_PICKUP: 'rejectEmptyPickup',
} as const satisfies Record<TransactionOut['kind'], ReasonPresets>

export function ApprovalDetailScreen({ me, id }: { me: Me; id: number }) {
  const { t } = useTranslation()
  const field = useFrame(me.role) === 'field'
  const detail = useQuery({
    queryKey: gateTransactionKeys.detail(id),
    queryFn: ({ signal }) => unwrap(getGateTransaction({ path: { transaction_id: id }, signal })),
    retry: false,
    refetchOnWindowFocus: false,
  })
  const loadError = detail.error ? toApiError(detail.error) : null
  const notFound = loadError?.status === 404

  return (
    <AppShell
      me={me}
      heading={t('shell.screens.ho-so-giao-dich')}
      width={screenWidth('/cho-duyet')}
      breadcrumb={<BackLink field={field} />}
    >
      {notFound ? (
        <div role="status" className={cn('flex flex-col gap-4', field ? 'items-stretch' : 'items-start')}>
          <p className={cn(field ? 'body-field' : 'body', 'text-pretty text-ink')}>
            {t('gateTransactions.approval.detail.notFound')}
          </p>
          <ListLink field={field} />
        </div>
      ) : detail.data ? (
        <Dossier me={me} field={field} transaction={detail.data} refetch={() => detail.refetch()} />
      ) : loadError ? (
        <div role="alert" className={cn('flex flex-col gap-3', field ? 'items-stretch' : 'items-start')}>
          <div className="flex flex-col gap-1">
            <p
              className={cn(
                'flex items-start gap-2 text-destructive',
                field ? 'body-field font-semibold' : 'body font-medium',
              )}
            >
              <OctagonX aria-hidden="true" className={cn('size-5 shrink-0', field ? 'mt-1' : 'mt-0.5')} />
              <span>{t('gateTransactions.approval.detail.loadError')}</span>
            </p>
            <p className={cn(field ? 'label-field' : 'body-sm', 'text-pretty text-slate')}>{loadError.message}</p>
          </div>
          <Button
            variant="secondary"
            className={field ? 'h-12' : undefined}
            pending={detail.isFetching}
            onClick={() => void detail.refetch()}
          >
            {detail.isFetching ? t('gateTransactions.retrying') : t('gateTransactions.retry')}
          </Button>
        </div>
      ) : (
        <DossierSkeleton field={field} />
      )}
    </AppShell>
  )
}

/** Link nhỏ trên h1 về danh sách chờ duyệt (vùng chạm 48px ở hiện trường, 44px ở máy tính). */
function BackLink({ field }: { field: boolean }) {
  const { t } = useTranslation()

  return (
    <Link
      to="/cho-duyet"
      className={cn(
        '-ml-1 inline-flex items-center gap-1 self-start rounded-md pr-2 text-slate no-underline hover:text-ink',
        field ? 'label-field min-h-12' : 'body-sm min-h-11 font-medium',
      )}
    >
      <ChevronLeft aria-hidden="true" className="size-5" />
      {t(SCREENS['/cho-duyet'].titleKey)}
    </Link>
  )
}

/** Nút "Về danh sách chờ duyệt" (hồ sơ đã xử lý, không tìm thấy): rộng hết khung ở hiện trường, cỡ
 *  app ở máy tính. */
function ListLink({ ref, field }: { ref?: Ref<HTMLAnchorElement>; field: boolean }) {
  const { t } = useTranslation()

  return (
    <Button asChild variant="secondary" className={field ? 'h-12 w-full' : 'self-start'}>
      <Link ref={ref} to="/cho-duyet">{t('gateTransactions.approval.detail.backToList')}</Link>
    </Button>
  )
}

/** Lỗi thuộc ô lý do: `REASON_REQUIRED`, hoặc lỗi theo trường `reason` của máy chủ. */
function reasonErrorOf(error: ApiError | null): string | undefined {
  if (!error) return undefined
  const messages = error.fields.reason
  if (messages && messages.length > 0) return messages.join(' ')
  if (error.code === ErrorCode.REASON_REQUIRED) return error.message
  return undefined
}

interface ReasonVars {
  reason: string
}

interface DossierProps {
  me: Me
  /** Khung hiện trường (điện thoại): thanh đáy cố định; không thì hàng nút trong trang (máy tính). */
  field: boolean
  transaction: TransactionOut
  /** Đọc lại hồ sơ (sau 409/404 khi gửi). */
  refetch: () => Promise<QueryObserverResult<TransactionOut>>
}

function Dossier({ me, field, transaction, refetch }: DossierProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()
  const missingId = useId()
  const errorRef = useRef<HTMLDivElement>(null)
  const rejectButtonRef = useRef<HTMLButtonElement>(null)
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  // Vừa đóng ô lý do ("Hủy"): trả focus về nút "Từ chối" khi nút hiện lại.
  const returnFocus = useRef(false)
  const listLinkRef = useRef<HTMLAnchorElement>(null)
  // Đang đọc lại hồ sơ sau 409/404: chưa hiện khối lỗi (hồ sơ mới có thể đã được quyết).
  const [rereading, setRereading] = useState(false)
  // Đọc lại xong và hồ sơ đã được quyết: đưa focus tới link "Về danh sách chờ duyệt".
  const focusListLink = useRef(false)
  // Hồ sơ còn hiện: GATE có thể đã rời trang (link quay lại, menu) trong lúc máy chủ chưa trả lời.
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const decision = decisionOf(transaction)

  async function finish(result: TransactionOut, notice: Parameters<typeof handOverDecision>[0]) {
    // Danh sách chờ duyệt tải lại từ đầu (không hiện thẻ cũ vừa quyết).
    void queryClient.resetQueries({ queryKey: gateTransactionKeys.pending })
    // Đã rời hồ sơ thì không kéo GATE về danh sách, chỉ cập nhật cache.
    if (mounted.current) {
      handOverDecision(notice, me.username)
      await navigate({ to: '/cho-duyet' })
    }
    // Hồ sơ trong cache là bản máy chủ vừa trả (mở lại không thấy nút cũ); số của menu và danh sách
    // "Đã xử lý" (cả hai bộ lọc) làm mới.
    queryClient.setQueryData(gateTransactionKeys.detail(transaction.id), result)
    void queryClient.invalidateQueries({ queryKey: gateTransactionKeys.pendingCount })
    void queryClient.invalidateQueries({ queryKey: gateTransactionKeys.decidedAll })
  }

  function handleError(error: ApiError) {
    // Phiên đã hết hoặc bị hủy: đăng nhập lại (hết phiên thì C2 kèm `next` và thông điệp).
    if (error.status === 401) {
      void navigate(loginTarget(router.state.location))
      return
    }
    // GATE khác đã quyết (409) hoặc giao dịch không còn (404): đọc lại hồ sơ; số của menu cũng đổi.
    if (error.status === 409 || error.status === 404) {
      setRereading(true)
      void queryClient.resetQueries({ queryKey: gateTransactionKeys.pending })
      void queryClient.invalidateQueries({ queryKey: gateTransactionKeys.pendingCount })
      void refetch().then((result) => {
        if (!mounted.current) return
        // Đã được quyết: hồ sơ hiện dải "đã được xử lý" (khối lỗi không hiện), focus tới link về
        // danh sách. Còn chờ (hoặc đọc lại lỗi): hiện khối lỗi như mọi lỗi khác.
        if (result.data && decisionOf(result.data)) focusListLink.current = true
        else setRereading(false)
      })
    }
  }

  const approve = useAction(
    (_vars: null, options) => approveGateTransaction({ path: { transaction_id: transaction.id }, ...options }),
    {
      onSuccess: (result) =>
        void finish(result, { kind: 'approved', code: result.code ?? '', truckVisitCode: result.truck_visit_code ?? '' }),
      onError: handleError,
    },
  )
  const reject = useAction(
    ({ reason: text }: ReasonVars, options) =>
      rejectGateTransaction({ path: { transaction_id: transaction.id }, body: { reason: text }, ...options }),
    {
      onSuccess: (result) => void finish(result, { kind: 'rejected', containerNumber: result.container_number_display }),
      onError: handleError,
    },
  )

  const action = rejecting ? reject : approve
  const busy = approve.pending || reject.pending
  const reasonError = rejecting ? reasonErrorOf(reject.error) : undefined
  // Lỗi chung: mọi lỗi không thuộc ô lý do (401 thì đang về trang đăng nhập).
  const blockError =
    action.error && reasonError === undefined && action.error.status !== 401 && !rereading ? action.error : null
  const missingReason = rejecting && !hasReason(reason)

  // Lỗi chung vừa hiện: đưa focus tới khối (cuộn lên đầu trang để thấy câu lỗi).
  useEffect(() => {
    if (blockError) errorRef.current?.focus()
  }, [blockError])

  const decided = decision !== null
  useEffect(() => {
    if (!decided || !focusListLink.current) return
    focusListLink.current = false
    listLinkRef.current?.focus()
  }, [decided])

  useEffect(() => {
    if (rejecting || !returnFocus.current) return
    returnFocus.current = false
    rejectButtonRef.current?.focus()
  }, [rejecting])

  function handleApprove() {
    if (busy) return
    if (approve.retryable) approve.retry()
    else approve.run(null)
  }

  function openReject() {
    if (busy) return
    approve.reset()
    setRejecting(true)
  }

  function cancelReject() {
    if (busy) return
    reject.reset()
    setReason('')
    setRejecting(false)
    returnFocus.current = true
  }

  function handleReasonChange(value: string) {
    setReason(value)
    // Lý do vừa sửa: bỏ lỗi của ô; sau lỗi mạng thì "Thử lại" (gửi lý do cũ) không còn đúng.
    if (reject.error && (reject.retryable || reasonErrorOf(reject.error) !== undefined)) reject.reset()
  }

  function handleRejectSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || missingReason) return
    if (reject.retryable) reject.retry()
    else reject.run({ reason: reason.trim() })
  }

  function retry() {
    if (rejecting) reject.retry()
    else approve.retry()
  }

  const content = (
    <>
      {decision && (
        <div className="flex flex-col items-stretch gap-4">
          <Banner variant="info" compact field={field} data-processed={decision.kind}>
            {decision.kind === 'approved'
              ? t('gateTransactions.approval.detail.processedApproved', { code: decision.code })
              : t('gateTransactions.approval.detail.processedRejected', { reason: withPeriod(decision.reason) })}
          </Banner>
          <ListLink ref={listLinkRef} field={field} />
        </div>
      )}

      {!decision && blockError && (
        <div
          ref={errorRef}
          id={ERROR_ID}
          role="alert"
          tabIndex={-1}
          className={cn(
            'flex flex-col gap-3 rounded-sm focus-visible:outline-offset-4',
            field ? 'items-stretch' : 'items-start',
          )}
        >
          <p
            className={cn(
              'flex items-start gap-2 text-destructive',
              field ? 'body-field font-semibold' : 'body font-medium',
            )}
          >
            <OctagonX aria-hidden="true" className={cn('size-5 shrink-0', field ? 'mt-1' : 'mt-0.5')} />
            <span className="min-w-0 break-words">{blockError.message}</span>
          </p>
          {action.retryable && (
            <Button
              type="button"
              variant="secondary"
              className={field ? 'h-12' : undefined}
              pending={action.pending}
              onClick={retry}
            >
              {action.pending ? t('gateTransactions.retrying') : t('gateTransactions.retry')}
            </Button>
          )}
        </div>
      )}

      <section aria-labelledby="g1-container" className="flex flex-col gap-1">
        <p className={cn(field ? 'body-field' : 'body', 'text-slate')}>{t(KIND_KEYS[transaction.kind])}</p>
        <p
          id="g1-container"
          data-slot="container-number"
          className={cn(
            'break-words text-ink',
            // Máy tính: mã định danh (JetBrains Mono) cỡ đọc được trong hồ sơ, không phải mono-key hiện trường.
            field ? 'mono-key' : 'font-mono text-[22px] leading-[1.25] font-medium tracking-[0.01em]',
          )}
        >
          {transaction.container_number_display}
        </p>
      </section>

      <Condition transaction={transaction} field={field} />

      <section aria-labelledby="g1-chung-tu" className="flex flex-col gap-2">
        <h2 id="g1-chung-tu" className={field ? 'label-field text-slate' : 'label text-muted-foreground'}>
          {t('gateTransactions.approval.detail.documents')}
        </h2>
        <dl data-slot="documents" className="flex flex-col border-t border-line">
          {documentRows(transaction).map((row) => (
            <div
              key={row.field}
              data-field={row.field}
              className={cn(
                'flex border-b border-line',
                field
                  ? 'min-h-12 flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-3'
                  : 'min-h-10 items-baseline gap-4 py-2',
              )}
            >
              <dt className={field ? 'label-field text-slate' : 'label w-48 shrink-0 text-muted-foreground'}>
                {rowLabel(row)}
              </dt>
              <dd className={cn('min-w-0 break-words text-ink', field ? 'body-field text-right' : 'body-sm')}>
                {rowValue(row)}
              </dd>
            </div>
          ))}
        </dl>
      </section>

      {!decision && rejecting && (
        <form id={REJECT_FORM_ID} noValidate onSubmit={handleRejectSubmit} aria-label={t('gateTransactions.approval.detail.reject')}>
          <ReasonField
            id={REASON_ID}
            name="reason"
            size={field ? 'field' : 'default'}
            value={reason}
            onChange={handleReasonChange}
            presets={REJECT_PRESETS[transaction.kind]}
            placeholder={t('gateTransactions.approval.detail.rejectPlaceholder')}
            error={reasonError}
            readOnly={reject.pending}
            focusOnMount
          />
        </form>
      )}
    </>
  )

  function rowLabel(row: DocumentRow): string {
    switch (row.field) {
      case 'document_no':
        return t(DOCUMENT_LABEL_KEYS[transaction.kind])
      case 'vessel_visit':
        return t(LABEL_KEYS.vessel_visit_id)
      case 'company':
        return t('gateTransactions.approval.detail.company')
      default:
        return t(LABEL_KEYS[row.field])
    }
  }

  function rowValue(row: DocumentRow): string {
    if (row.field === 'cargo_kind') return t(CARGO_KEYS[row.value])
    return row.value
  }

  // Một `FieldActions` cho cả hai khung (cùng phần tử, cùng vị trí): đổi cỡ cửa sổ qua 1024px chỉ đổi
  // lớp và hàng nút, `content` không bị gỡ (ô lý do giữ chữ và focus). Máy tính: khối panel, hàng nút
  // cỡ app trong luồng trang (`inline`); điện thoại: thanh đáy cố định với nút hiện trường.
  const PrimaryButton: ActionButton = field ? FieldPrimaryButton : Button
  const ExceptionButton: ActionButton = field ? FieldExceptionButton : SecondaryButton
  const frameProps = { inline: !field, className: field ? undefined : 'rounded-xl bg-panel p-4 sm:p-6' }

  if (decision) return <FieldActions {...frameProps}>{content}</FieldActions>

  return rejecting ? (
    <FieldActions
      {...frameProps}
      exception={
        <ExceptionButton type="button" aria-disabled={reject.pending || undefined} onClick={cancelReject}>
          {t('gateTransactions.approval.detail.cancel')}
        </ExceptionButton>
      }
      note={missingReason ? <ReasonMissingNote id={missingId} size={field ? 'field' : 'default'} /> : undefined}
      primary={
        <PrimaryButton
          type="submit"
          form={REJECT_FORM_ID}
          pending={reject.pending}
          aria-disabled={missingReason || undefined}
          aria-describedby={missingReason ? missingId : undefined}
        >
          {reject.pending ? t('gateTransactions.approval.detail.rejecting') : t('gateTransactions.approval.detail.submitReject')}
        </PrimaryButton>
      }
    >
      {content}
    </FieldActions>
  ) : (
    <FieldActions
      {...frameProps}
      exception={
        <ExceptionButton ref={rejectButtonRef} type="button" aria-disabled={approve.pending || undefined} onClick={openReject}>
          {t('gateTransactions.approval.detail.reject')}
        </ExceptionButton>
      }
      primary={
        <PrimaryButton type="button" pending={approve.pending} onClick={handleApprove}>
          {approve.pending ? t('gateTransactions.approval.detail.approving') : t('gateTransactions.approval.detail.approve')}
        </PrimaryButton>
      }
    >
      {content}
    </FieldActions>
  )
}

/** Nút của hàng thao tác hồ sơ: kiểu và cỡ do khung chọn. */
type ActionButton = (props: Omit<ButtonProps, 'variant' | 'size'>) => ReactNode

/** Nút phụ cỡ app (máy tính), vị trí của nút ngoại lệ hiện trường. */
function SecondaryButton(props: Omit<ButtonProps, 'variant' | 'size'>) {
  return <Button variant="secondary" {...props} />
}

/** Điều kiện hiện tại của container (đọc từ máy chủ, không tự tính). */
function Condition({ transaction, field }: { transaction: TransactionOut; field: boolean }) {
  const { t } = useTranslation()
  const { held, held_reasons: reasons } = transaction.container_condition
  const chipSize = field ? 'field' : 'default'

  return (
    <section aria-labelledby="g1-dieu-kien" data-slot="condition" className="flex flex-col items-start gap-2">
      <h2 id="g1-dieu-kien" className={field ? 'label-field text-slate' : 'label text-muted-foreground'}>
        {t('gateTransactions.approval.detail.condition')}
      </h2>
      {held ? (
        <>
          <Chip variant="blocked" size={chipSize}>
            {t('gateTransactions.approval.held')}
          </Chip>
          {reasons.length > 0 && (
            <ul className="flex list-disc flex-col gap-1 pl-6">
              {/* Nhiều cảnh báo mở cùng mã OPEN_ALERT (mỗi loại Alert một lý do): khóa theo mã và vị trí. */}
              {reasons.map((reason, index) => (
                <li key={`${reason.code}-${index}`} className={cn(field ? 'body-field' : 'body-sm', 'text-pretty text-ink')}>
                  {reason.message}
                </li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <Chip variant="success" size={chipSize}>
          {t('gateTransactions.approval.detail.eligible')}
        </Chip>
      )}
    </section>
  )
}

/** Đang tải hồ sơ: khung đúng hình nền mist, kèm chữ trạng thái. */
function DossierSkeleton({ field }: { field: boolean }) {
  const { t } = useTranslation()

  return (
    <div aria-busy="true" className={cn('flex flex-col gap-4', !field && 'rounded-xl bg-panel p-4 sm:p-6')}>
      <p role="status" className={cn(field ? 'label-field' : 'label', 'text-muted-foreground')}>
        {t('gateTransactions.approval.detail.loading')}
      </p>
      <span aria-hidden="true" className="block h-5 w-32 rounded-sm bg-mist motion-safe:animate-pulse" />
      <span aria-hidden="true" className="block h-8 w-56 max-w-full rounded-sm bg-mist motion-safe:animate-pulse" />
      {Array.from({ length: 4 }, (_, index) => (
        <span key={index} aria-hidden="true" className="block h-12 w-full rounded-sm bg-mist motion-safe:animate-pulse" />
      ))}
    </div>
  )
}
