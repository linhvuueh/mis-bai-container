import { useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import {
  resolveContainerAlert,
  setCustomsStatus,
  type ContainerFactsOut,
  type ContainerVisitOut,
  type CustomsStatus,
  type OpenAlertOut,
} from '@/client'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { FieldExceptionButton, FieldPrimaryButton } from '@/components/ui/field-actions'
import { RadioGroup } from '@/components/ui/radio-group'
import { hasReason, ReasonField, type ReasonPresets } from '@/components/ui/reason-field'
import { blockMessagesOf, isUserResolvable, otherCustomsStatus, type FactsNotice } from '@/features/containers/facts'
import { containerKeys } from '@/features/containers/queries'
import type { FactsBlockControl } from '@/features/containers/use-facts-blocks'
import { useAction, type Action, type ActionCall, type ActionState } from '@/lib/actions'
import { ErrorCode, type ApiError } from '@/lib/errors'
import { loginTarget } from '@/lib/session'
import { cn } from '@/lib/utils'

// Khối thao tác dùng chung "Cập nhật cờ hải quan" và "Gỡ cảnh báo" (FR-05, FR-06, UX-DR49; story 3.4
// phần B), gắn vào G5 (GATE, /tra-cuu-container/<số>) và vào lượt đang mở của D7 (Điều độ/Quản trị).
// Nơi gọi quyết định hiện khối hay không theo `me.permissions` và giai đoạn lượt (facts.ts): vai trò
// không có quyền không thấy nút (ẩn hẳn, không nút xám). Khối nào đang mở và dải trên trang do nơi gọi
// giữ (use-facts-blocks.ts): mỗi lúc chỉ một khối mở; mở khối hay gửi lỗi thì dải cũ được bỏ.
//
// - Bấm nút mở thì khối mở ngay trong trang (không modal): đổi cờ có nhóm chọn "Đủ" / "Chưa đủ" (chọn
//   sẵn giá trị khác cờ hiện tại, giá trị hiện tại ghi "(hiện tại)"); cả hai có ô lý do (nhận focus).
//   Chưa có lý do, hoặc chọn đúng cờ hiện tại (kể cả khi poll vừa đổi cờ), thì nút lưu mang
//   `aria-disabled` kèm dòng ghi lý do chặn; Enter trong ô cũng gửi. "Hủy" đóng khối, focus về nút mở.
// - Cảnh báo `HC_VIOLATION` không có nút gỡ (máy chủ không cho người gỡ, hệ thống tự gỡ khi hết vi
//   phạm): thay bằng gợi ý "Dời container sang ô hợp lệ, cảnh báo tự gỡ.".
// - Gửi qua `useAction` (Idempotency-Key) với `container_id` = `id` của lượt. Thành công: làm mới tra
//   cứu (invalidate `containerKeys`, chờ đọc lại xong để chip và lý do đổi cùng lúc), đóng khối, nơi
//   gọi hiện dải `banner-success` ngay trên trang (`FactsNoticeBanner`, không toast).
// - Lỗi lý do của máy chủ (422 theo trường `reason`, `REASON_REQUIRED`) hiện dưới ô. Lỗi 422 theo trường
//   khác: câu của từng trường trong khối. 409 của đổi cờ và lỗi khác: câu của máy chủ trong khối. Gỡ
//   cảnh báo mà máy chủ trả 404/409 (người khác vừa gỡ): đóng khối, dải `banner-info` trên trang với câu
//   của máy chủ, đọc lại tra cứu. Mạng, 5xx: câu lỗi kèm "Thử lại" gửi lại cùng key (bấm lại nút lưu
//   cũng là thử lại); sửa lý do hay đổi lựa chọn sau lỗi đó thì lần gửi sau là yêu cầu mới. 401: về
//   đăng nhập.
// - Hai cỡ: `field` (khung hiện trường của G5 trên điện thoại: chữ ≥ 15px, nút hiện trường 56/48px của
//   field-actions.tsx) và cỡ app (máy tính, như D7: nút 44px trong một hàng).

/** Dải trên trang sau khi đổi cờ hoặc gỡ cảnh báo (`banner-success`), hoặc khi cảnh báo đã được gỡ
 *  trước (`banner-info`). Nhận focus khi hiện (khối vừa đóng, có khi cả dòng cảnh báo vừa biến mất:
 *  focus không rơi về `<body>`). */
export function FactsNoticeBanner({ notice }: { notice: FactsNotice | null }) {
  const ref = useRef<HTMLDivElement>(null)
  const id = notice?.id

  useEffect(() => {
    if (id !== undefined) ref.current?.focus()
  }, [id])

  if (!notice) return null
  const props = { ref, tabIndex: -1, 'data-slot': 'facts-notice', className: 'focus-visible:outline-offset-4' }
  return notice.tone === 'info' ? (
    <Banner variant="info" {...props}>
      {notice.text}
    </Banner>
  ) : (
    <Banner variant="success" {...props}>
      {notice.text}
    </Banner>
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

/** Luồng gửi chung của hai khối: `useAction`, 401 về đăng nhập, lỗi khác báo `onFail`; thành công thì
 *  làm mới tra cứu rồi mới báo `onDone` (nút lưu vẫn ở trạng thái chờ trong lúc đọc lại). */
function useFactsAction<Vars>(
  call: ActionCall<Vars, ContainerFactsOut>,
  onDone: (result: ContainerFactsOut) => void,
  onFail: (error: ApiError) => void,
): { action: Action<Vars>; pending: boolean } {
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()
  const [refreshing, setRefreshing] = useState(false)
  const mounted = useRef(true)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
    }
  }, [])

  const action = useAction(call, {
    onSuccess: (result) => {
      setRefreshing(true)
      void queryClient.invalidateQueries({ queryKey: containerKeys.all }).finally(() => {
        if (mounted.current) setRefreshing(false)
        onDone(result)
      })
    },
    onError: (error) => {
      if (error.status === 401) void navigate(loginTarget(router.state.location))
      else onFail(error)
    },
  })

  return { action, pending: action.pending || refreshing }
}

/** Khối vừa đóng bằng "Hủy": trả focus về nút mở khi nút hiện lại. */
function useReturnFocus(open: boolean) {
  const openRef = useRef<HTMLButtonElement>(null)
  const pending = useRef(false)
  useEffect(() => {
    if (open || !pending.current) return
    pending.current = false
    openRef.current?.focus()
  }, [open])
  return {
    openRef,
    requestReturn: () => {
      pending.current = true
    },
  }
}

interface BlockProps {
  /** Khung hiện trường (G5 trên điện thoại). */
  field: boolean
}

/** Nút mở khối: viền (secondary); hiện trường cao 48px, rộng hết khung. */
function OpenButton({
  field,
  buttonRef,
  onClick,
  children,
}: BlockProps & { buttonRef: Ref<HTMLButtonElement>; onClick: () => void; children: ReactNode }) {
  return (
    <Button ref={buttonRef} type="button" variant="secondary" className={field ? 'h-12 w-full' : 'self-start'} onClick={onClick}>
      {children}
    </Button>
  )
}

/** Câu lỗi chung của khối (không thuộc ô lý do), kèm "Thử lại" khi gửi lại được. */
function BlockError({ field, action, onRetry }: BlockProps & { action: ActionState; onRetry: () => void }) {
  const { t } = useTranslation()
  // 401: đang về trang đăng nhập, không hiện câu lỗi.
  if (!action.error || action.error.status === 401) return null

  return (
    <div role="alert" data-slot="facts-error" className={cn('flex flex-col gap-3', field ? 'items-stretch' : 'items-start')}>
      {blockMessagesOf(action.error).map((message, index) => (
        <p
          key={index}
          className={cn('flex items-start gap-2 text-destructive', field ? 'body-field font-semibold' : 'body-sm font-medium')}
        >
          <OctagonX aria-hidden="true" className={cn('size-5 shrink-0', field ? 'mt-1' : 'mt-px')} />
          <span className="min-w-0 break-words">{message}</span>
        </p>
      ))}
      {action.retryable && (
        <Button type="button" variant="secondary" className={field ? 'h-12' : undefined} pending={action.pending} onClick={onRetry}>
          {action.pending ? t('containerFacts.retrying') : t('containerFacts.retry')}
        </Button>
      )}
    </div>
  )
}

/** Hàng nút của khối đang mở. Hiện trường: "Hủy" (ngoại lệ) ở trên, dòng lý do chặn và nút chính ở
 *  dưới (như thanh đáy G1, nhưng nằm trong luồng trang). Máy tính: nút chính, "Hủy", dòng ghi chú trên
 *  một hàng. `blocked`: câu vì sao chưa lưu được (nút lưu `aria-disabled`, nối bằng
 *  `aria-describedby`); null là lưu được. */
function FormButtons({
  field,
  formId,
  submitLabel,
  pending,
  blocked,
  onCancel,
}: BlockProps & {
  formId: string
  submitLabel: string
  pending: boolean
  blocked: string | null
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const noteId = useId()
  const note = blocked ? (
    <span id={noteId} data-slot="facts-blocked" className={cn(field ? 'label-field' : 'body-sm', 'text-slate')}>
      {blocked}
    </span>
  ) : null
  const submitProps = {
    type: 'submit' as const,
    form: formId,
    pending,
    'aria-disabled': blocked !== null || undefined,
    'aria-describedby': blocked ? noteId : undefined,
    children: submitLabel,
  }
  const cancelProps = {
    type: 'button' as const,
    'aria-disabled': pending || undefined,
    onClick: onCancel,
    children: t('containerFacts.cancel'),
  }

  if (field) {
    return (
      <div data-slot="facts-actions" className="flex flex-col gap-4">
        <FieldExceptionButton {...cancelProps} />
        <div className="flex flex-col gap-2">
          {note}
          <FieldPrimaryButton {...submitProps} />
        </div>
      </div>
    )
  }
  return (
    <div data-slot="facts-actions" className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <Button {...submitProps} />
      <Button variant="secondary" {...cancelProps} />
      {note}
    </div>
  )
}

/** Khung của khối đang mở: viền nhẹ, đệm, các phần cách nhau 16px; máy tính rộng tối đa 672px. */
function formClass(field: boolean): string {
  return cn('flex w-full flex-col gap-4 rounded-lg border border-line bg-panel p-4', !field && 'max-w-2xl')
}

interface CustomsVars {
  status: CustomsStatus
  reason: string
}

/** "Cập nhật cờ hải quan" của một lượt (nơi gọi đã kiểm quyền và giai đoạn). */
export function CustomsStatusAction({
  visit,
  field,
  control,
}: BlockProps & {
  visit: Pick<ContainerVisitOut, 'id' | 'customs_status'>
  control: FactsBlockControl
}) {
  const { t } = useTranslation()
  const formId = useId()
  const { openRef, requestReturn } = useReturnFocus(control.open)
  const [status, setStatus] = useState<CustomsStatus>(() => otherCustomsStatus(visit.customs_status))
  const [reason, setReason] = useState('')

  const { action, pending } = useFactsAction(
    ({ status: next, reason: text }: CustomsVars, options) =>
      setCustomsStatus({ path: { container_id: visit.id }, body: { status: next, reason: text }, ...options }),
    (result) => {
      control.onNotice(t('containerFacts.customs.done', { status: t(`containerFacts.customs.${result.customs_status}`) }))
      control.onClose()
    },
    () => control.onNotice(null),
  )

  function start() {
    action.reset()
    setStatus(otherCustomsStatus(visit.customs_status))
    setReason('')
    control.onOpen()
  }

  function cancel() {
    if (pending) return
    action.reset()
    requestReturn()
    control.onClose()
  }

  const reasonError = reasonErrorOf(action.error)
  // Đánh giá lại mỗi lần vẽ: poll có thể vừa đổi cờ hiện tại trong lúc khối đang mở.
  const unchanged = status === visit.customs_status
  const currentLabel = t(`containerFacts.customs.${visit.customs_status}`)
  const blocked = unchanged
    ? t('containerFacts.customs.unchanged', { status: currentLabel })
    : !hasReason(reason)
      ? t('reasonField.missing')
      : null

  function optionLabel(value: CustomsStatus): string {
    const label = t(`containerFacts.customs.${value}`)
    return value === visit.customs_status ? `${label} ${t('containerFacts.customs.current')}` : label
  }

  function changeStatus(next: CustomsStatus) {
    setStatus(next)
    // Đổi lựa chọn sau lỗi: lần gửi sau là yêu cầu mới (key mới).
    if (action.error) action.reset()
  }

  function changeReason(value: string) {
    setReason(value)
    if (action.error && (action.retryable || reasonErrorOf(action.error) !== undefined)) action.reset()
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending || blocked !== null) return
    if (action.retryable) action.retry()
    else action.run({ status, reason: reason.trim() })
  }

  if (!control.open) {
    return (
      <OpenButton field={field} buttonRef={openRef} onClick={start}>
        {t('containerFacts.customs.open')}
      </OpenButton>
    )
  }

  return (
    <form
      id={formId}
      noValidate
      onSubmit={submit}
      aria-label={t('containerFacts.customs.open')}
      data-slot="customs-form"
      className={formClass(field)}
    >
      <RadioGroup<CustomsStatus>
        name={`${formId}-co`}
        legend={t('containerFacts.customs.legend')}
        options={[
          { value: 'CLEARED', label: optionLabel('CLEARED') },
          { value: 'NOT_CLEARED', label: optionLabel('NOT_CLEARED') },
        ]}
        value={status}
        onChange={changeStatus}
        required
        size={field ? 'field' : 'default'}
      />
      <ReasonField
        name="reason"
        size={field ? 'field' : 'default'}
        value={reason}
        onChange={changeReason}
        presets={status === 'CLEARED' ? 'customsCleared' : 'customsNotCleared'}
        placeholder={t('containerFacts.customs.placeholder')}
        error={reasonError}
        readOnly={pending}
        focusOnMount
      />
      {reasonError === undefined && <BlockError field={field} action={action} onRetry={action.retry} />}
      <FormButtons
        field={field}
        formId={formId}
        submitLabel={pending ? t('containerFacts.customs.saving') : t('containerFacts.customs.save')}
        pending={pending}
        blocked={blocked}
        onCancel={cancel}
      />
    </form>
  )
}

/** Bộ lý do có sẵn theo loại cảnh báo (`HC_VIOLATION` không gỡ tay được, không có ô lý do). */
const ALERT_PRESETS = {
  ATTRIBUTE_MISMATCH: 'alertAttribute',
  VGM_EXCEEDED: 'alertWeight',
  SEAL_MISMATCH: 'alertSeal',
  CONTAINER_MISMATCH: 'alertContainer',
  HC_VIOLATION: 'alertAttribute',
} as const satisfies Record<OpenAlertOut['kind'], ReasonPresets>

/** "Gỡ cảnh báo" của một cảnh báo mở (nơi gọi đã kiểm quyền). `HC_VIOLATION`: chỉ gợi ý, không nút. */
export function AlertResolveAction({
  containerId,
  alert,
  kindLabel,
  field,
  control,
}: BlockProps & {
  /** `id` của lượt chứa cảnh báo. */
  containerId: number
  alert: Pick<OpenAlertOut, 'id' | 'kind'>
  /** Tên loại cảnh báo đã dịch (câu của dải xác nhận, tên khối). */
  kindLabel: string
  control: FactsBlockControl
}) {
  const { t } = useTranslation()
  const formId = useId()
  const queryClient = useQueryClient()
  const { openRef, requestReturn } = useReturnFocus(control.open)
  const [reason, setReason] = useState('')

  const { action, pending } = useFactsAction(
    ({ reason: text }: { reason: string }, options) =>
      resolveContainerAlert({ path: { container_id: containerId, alert_id: alert.id }, body: { reason: text }, ...options }),
    () => {
      control.onNotice(t('containerFacts.alert.done', { kind: kindLabel }))
      control.onClose()
    },
    (error) => {
      // Người khác vừa gỡ (409) hoặc cảnh báo không còn (404): báo trên trang, đóng khối, đọc lại ngay
      // (không chờ poll gỡ dòng cùng câu lỗi).
      if (error.status === 404 || error.status === 409) {
        control.onNotice(error.message, 'info')
        control.onClose()
        void queryClient.invalidateQueries({ queryKey: containerKeys.all })
      } else {
        control.onNotice(null)
      }
    },
  )

  if (!isUserResolvable(alert.kind)) {
    return (
      <p data-slot="alert-hint" className={cn(field ? 'label-field' : 'body-sm', 'text-pretty text-slate')}>
        {t('containerFacts.alert.hcHint')}
      </p>
    )
  }

  function start() {
    action.reset()
    setReason('')
    control.onOpen()
  }

  function cancel() {
    if (pending) return
    action.reset()
    requestReturn()
    control.onClose()
  }

  const reasonError = reasonErrorOf(action.error)
  const blocked = hasReason(reason) ? null : t('reasonField.missing')

  function changeReason(value: string) {
    setReason(value)
    if (action.error && (action.retryable || reasonErrorOf(action.error) !== undefined)) action.reset()
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending || blocked !== null) return
    if (action.retryable) action.retry()
    else action.run({ reason: reason.trim() })
  }

  if (!control.open) {
    return (
      <OpenButton field={field} buttonRef={openRef} onClick={start}>
        {t('containerFacts.alert.open')}
      </OpenButton>
    )
  }

  return (
    <form
      id={formId}
      noValidate
      onSubmit={submit}
      aria-label={t('containerFacts.alert.formLabel', { kind: kindLabel })}
      data-slot="alert-form"
      className={formClass(field)}
    >
      <ReasonField
        name="reason"
        size={field ? 'field' : 'default'}
        value={reason}
        onChange={changeReason}
        presets={ALERT_PRESETS[alert.kind]}
        placeholder={t('containerFacts.alert.placeholder')}
        error={reasonError}
        readOnly={pending}
        focusOnMount
      />
      {reasonError === undefined && <BlockError field={field} action={action} onRetry={action.retry} />}
      <FormButtons
        field={field}
        formId={formId}
        submitLabel={pending ? t('containerFacts.alert.submitting') : t('containerFacts.alert.submit')}
        pending={pending}
        blocked={blocked}
        onCancel={cancel}
      />
    </form>
  )
}
