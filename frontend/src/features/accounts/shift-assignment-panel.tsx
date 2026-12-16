import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'

import {
  assignShift,
  listEquipment,
  listShiftAssignments,
  removeShiftAssignment,
  type AccountOut,
  type Shift,
  type ShiftAssignmentCreateIn,
  type ShiftAssignmentListOut,
  type ShiftAssignmentOut,
} from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { InputField } from '@/components/ui/input-field'
import { RadioGroup } from '@/components/ui/radio-group'
import { hasReason, ReasonField, ReasonMissingNote } from '@/components/ui/reason-field'
import { SelectField } from '@/components/ui/select-field'
import { accountKeys } from '@/features/accounts/queries'
import { assignmentLine, currentShift, rtgOptionLabel, rtgOptions } from '@/features/cabin/shift-label'
import { equipmentKeys } from '@/features/equipment/queries'
import { isRetryable, useAction } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import { ErrorCode, toApiError, type ApiError } from '@/lib/errors'
import { formatCalendarDate } from '@/lib/format'
import { useServerNow } from '@/lib/server-clock'
import { loginTarget } from '@/lib/session'

// Khung "Gán RTG theo ca" của D11 (FR-23, story 4.1 phần B): mở ngay dưới hàng của một tài khoản Lái
// RTG (hàng mở rộng của data-table), cùng mẫu với khối "Khóa"/"Đặt lại mật khẩu"
// (account-action-panel.tsx): mỗi lúc một khung, Esc hoặc "Đóng" đóng khung và màn trả focus về nút đã
// mở nó, đang gửi thì không đóng được và màn khóa nút của mọi hàng (`onPendingChange`). `data-slot`
// riêng (`shift-assignment-panel`), không phải khối xác nhận của tài khoản.
//
// Form gán: RTG (`<select>` từ GET /api/equipment, chỉ RTG; RTG bảo trì vẫn có, nhãn "RTG-07 · Bảo
// trì"), ngày (`type="date"`, `min` là ngày của ca hiện tại theo giờ cảng), ca Ngày/Đêm; mặc định ngày
// và ca hiện tại. "Gán" gửi qua bộ gửi hành động (Idempotency-Key). Thành công: danh sách bên dưới cập
// nhật, dòng `role="status"` "Đã gán …", form giữ nguyên. Lỗi:
// - 422: dưới đúng ô (`rtg_code`, `date`, `shift`); `user_id` (tài khoản không còn là Lái RTG) dưới
//   dòng tiêu đề của khung.
// - 409 `SHIFT_TAKEN` và lỗi khác máy chủ đã trả lời: nguyên câu của máy chủ trong alert của khung;
//   form giữ giá trị. 409 thì nạp lại danh sách ngầm.
// - Mạng, 5xx: alert kèm "Thử lại" (cùng key); sửa ô thì lần gửi sau là yêu cầu mới.
// - 401: về trang đăng nhập.
//
// Danh sách: GET /api/shift-assignments?user_id=… (không gửi `from_date`: máy chủ lọc từ ca hiện
// tại), mỗi dòng "29/11/2026 · Ca ngày · RTG-07", chip "Bảo trì" nếu RTG đang bảo trì. Dòng
// `removable` có "Bỏ gán": mở ô lý do ngay tại dòng (nhận focus), nút xác nhận `aria-disabled` kèm "Cần
// lý do để lưu" khi chưa có lý do; Esc hoặc "Giữ nguyên" đóng bước này, focus về "Bỏ gán" của dòng.
// Bỏ gán thành công: dòng biến mất, dòng `role="status"` "Đã bỏ gán …", focus về tiêu đề danh sách.
// 409 (ca vừa kết thúc) hoặc 404 (đã bị bỏ gán ở nơi khác): câu của máy chủ trong alert của danh sách,
// danh sách tải lại.

type FieldKey = 'rtg_code' | 'date' | 'shift' | 'user_id'

const FIELD_KEYS: readonly FieldKey[] = ['rtg_code', 'date', 'shift', 'user_id']

type FieldErrors = Partial<Record<FieldKey, string>>

interface FormValues {
  rtg_code: string
  date: string
  shift: Shift
}

/** Lỗi 422 của máy chủ chia theo ô của khung; lỗi không thuộc ô nào (hoặc lỗi không theo ô) thành
 *  câu của alert. */
function splitErrors(error: ApiError): { fields: FieldErrors; message: string | null } {
  const fields: FieldErrors = {}
  const other: string[] = []
  for (const [key, messages] of Object.entries(error.fields)) {
    if ((FIELD_KEYS as readonly string[]).includes(key)) fields[key as FieldKey] = messages.join(' ')
    else other.push(...messages)
  }
  const hasFields = Object.keys(fields).length > 0
  return { fields, message: other.length > 0 ? other.join(' ') : hasFields ? null : error.message }
}

/** Lỗi thuộc ô lý do: `REASON_REQUIRED`, hoặc lỗi theo trường `reason`. */
function reasonErrorOf(error: ApiError | null): string | undefined {
  if (!error) return undefined
  const messages = error.fields.reason
  if (messages && messages.length > 0) return messages.join(' ')
  if (error.code === ErrorCode.REASON_REQUIRED) return error.message
  return undefined
}

const SHIFT_ORDER: Record<Shift, number> = { DAY: 0, NIGHT: 1 }

/** Thứ tự của máy chủ: ngày, ca (ngày trước đêm), rồi mã RTG. */
function compareAssignments(a: ShiftAssignmentOut, b: ShiftAssignmentOut): number {
  if (a.date !== b.date) return a.date < b.date ? -1 : 1
  if (a.shift !== b.shift) return SHIFT_ORDER[a.shift] - SHIFT_ORDER[b.shift]
  return a.rtg_code.localeCompare(b.rtg_code)
}

interface ShiftAssignmentPanelProps {
  account: AccountOut
  /** id của khung, cho `aria-controls` của nút đã mở nó. */
  id: string
  /** Esc hoặc "Đóng": đóng khung, trả focus về nút đã mở. */
  onClose: () => void
  /** Bắt đầu hoặc thôi chờ máy chủ (gán hay bỏ gán). */
  onPendingChange: (pending: boolean) => void
}

export function ShiftAssignmentPanel({ account, id, onClose, onPendingChange }: ShiftAssignmentPanelProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const router = useRouter()
  const headingId = useId()
  const userErrorId = useId()
  const listHeadingRef = useRef<HTMLParagraphElement>(null)
  const rtgRef = useRef<HTMLSelectElement>(null)
  const dateRef = useRef<HTMLInputElement>(null)
  const submitRef = useRef<HTMLButtonElement>(null)
  const listKey = accountKeys.shifts(account.id)

  // Ca hiện tại theo giờ máy chủ (đổi ở đầu mỗi phút): `min` của ô ngày. Giá trị mặc định lấy một lần
  // lúc mở khung.
  const now = useServerNow()
  const minDate = currentShift(now).date
  const [values, setValues] = useState<FormValues>(() => {
    const current = currentShift(now)
    return { rtg_code: '', date: current.date, shift: current.shift }
  })
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [formError, setFormError] = useState<string | null>(null)
  const [notice, setNotice] = useState('')
  const [listAlert, setListAlert] = useState<string | null>(null)
  const [removingId, setRemovingId] = useState<number | null>(null)
  const [removePending, setRemovePending] = useState(false)

  const equipment = useQuery({
    queryKey: equipmentKeys.list,
    queryFn: () => unwrap(listEquipment()),
    retry: false,
    refetchOnWindowFocus: false,
  })
  const assignments = useQuery({
    queryKey: listKey,
    queryFn: () => unwrap(listShiftAssignments({ query: { user_id: account.id } })),
    retry: false,
    refetchOnWindowFocus: false,
  })

  function signIn() {
    void navigate(loginTarget(router.state.location))
  }

  function refreshList() {
    void queryClient.invalidateQueries({ queryKey: listKey })
  }

  const assign = useAction<ShiftAssignmentCreateIn, ShiftAssignmentOut>(
    (body, options) => assignShift({ body, ...options }),
    {
      onSuccess: (result) => {
        queryClient.setQueryData<ShiftAssignmentListOut>(listKey, (current) => {
          if (!current) return current
          const items = [...current.items.filter((item) => item.id !== result.id), result].sort(compareAssignments)
          return { count: items.length, items }
        })
        refreshList()
        setFieldErrors({})
        setFormError(null)
        setListAlert(null)
        setNotice(
          t('accounts.shift.assigned', {
            rtg: result.rtg_code,
            username: account.username,
            shift: result.shift_label,
            date: formatCalendarDate(result.date),
          }),
        )
      },
      onError: (error) => {
        if (error.status === 401) {
          signIn()
          return
        }
        // Gửi lại được (mạng, 5xx): alert kèm "Thử lại", không chia theo ô.
        if (isRetryable(error)) {
          setFormError(error.message)
          return
        }
        const { fields, message } = splitErrors(error)
        setFieldErrors(fields)
        setFormError(message)
        // Ca vừa bị người khác giữ: danh sách có thể đã khác.
        if (error.status === 409) refreshList()
        focusFirstError(fields)
      },
    },
  )

  const pending = assign.pending || removePending

  // Mở khung: focus vào ô RTG (ô đầu của form).
  useEffect(() => {
    rtgRef.current?.focus()
  }, [])

  // Báo màn: đang chờ máy chủ thì nút của mọi hàng bị khóa. Khung gỡ đi thì thôi chờ.
  useEffect(() => {
    onPendingChange(pending)
  }, [pending, onPendingChange])
  useEffect(() => () => onPendingChange(false), [onPendingChange])

  function focusFirstError(fields: FieldErrors) {
    if (fields.rtg_code) rtgRef.current?.focus()
    else if (fields.date) dateRef.current?.focus()
    else if (fields.shift) document.getElementById(`${id}-ca`)?.querySelector<HTMLInputElement>('input:checked, input')?.focus()
  }

  function change<K extends keyof FormValues>(field: K, value: FormValues[K]) {
    setValues((current) => ({ ...current, [field]: value }))
    // Lỗi của ô vừa sửa, lỗi `user_id` và alert của lần gửi trước (409, lỗi mạng) không còn đúng.
    setFieldErrors((current) => ({ ...current, [field]: undefined, user_id: undefined }))
    setFormError(null)
    // Sau lỗi mạng: "Thử lại" (gửi giá trị cũ) không còn đúng; lần bấm sau là yêu cầu mới.
    if (assign.retryable) assign.reset()
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    // Vừa lỗi mạng hoặc 5xx và chưa sửa ô nào: gửi lại cùng key, như "Thử lại".
    if (assign.retryable) {
      setFormError(null)
      assign.retry()
      return
    }
    const errors: FieldErrors = {}
    if (values.rtg_code === '') errors.rtg_code = t('accounts.shift.errors.rtgRequired')
    if (values.date === '') errors.date = t('accounts.shift.errors.dateRequired')
    setFieldErrors(errors)
    setNotice('')
    if (Object.keys(errors).length > 0) {
      setFormError(null)
      focusFirstError(errors)
      return
    }
    setFormError(null)
    assign.run({ user_id: account.id, rtg_code: values.rtg_code, date: values.date, shift: values.shift })
  }

  function retryAssign() {
    // "Thử lại" biến mất khi đang gửi lại: focus sang nút "Gán" (đang ghi "Đang gán…").
    submitRef.current?.focus()
    setFormError(null)
    assign.retry()
  }

  function closeRemove(assignmentId: number) {
    setRemovingId(null)
    document.getElementById(removeOpenerId(id, assignmentId))?.focus()
  }

  function removed(item: ShiftAssignmentOut) {
    queryClient.setQueryData<ShiftAssignmentListOut>(listKey, (current) => {
      if (!current) return current
      const items = current.items.filter((entry) => entry.id !== item.id)
      return { count: items.length, items }
    })
    refreshList()
    setRemovingId(null)
    setListAlert(null)
    setNotice(
      t('accounts.shift.removed', {
        rtg: item.rtg_code,
        shift: item.shift_label,
        date: formatCalendarDate(item.date),
      }),
    )
    listHeadingRef.current?.focus()
  }

  function gone(message: string) {
    setRemovingId(null)
    setListAlert(message)
    refreshList()
    listHeadingRef.current?.focus()
  }

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Escape' || pending) return
    event.preventDefault()
    // Đang mở bước bỏ gán: Esc chỉ đóng bước đó.
    if (removingId !== null) closeRemove(removingId)
    else onClose()
  }

  const rtgs = equipment.data ? rtgOptions(equipment.data.items) : []
  const maintenance = t('equipment.status.MAINTENANCE')
  const rtgHint = equipment.isPending
    ? t('accounts.shift.rtgLoading')
    : equipment.isError
      ? undefined
      : rtgs.length === 0
        ? t('accounts.shift.rtgEmpty')
        : undefined
  const list = assignments.data

  return (
    <div
      id={id}
      role="group"
      aria-labelledby={headingId}
      onKeyDown={handleKeyDown}
      data-slot="shift-assignment-panel"
      className="flex max-w-3xl flex-col gap-5 rounded-xl border border-line bg-panel p-4"
    >
      <div className="flex flex-col gap-1">
        <p id={headingId} className="body font-medium text-pretty text-ink">
          {t('accounts.shift.heading', { username: account.username })}
        </p>
        <p className="body-sm text-pretty text-slate">{t('accounts.shift.intro')}</p>
        {fieldErrors.user_id && (
          <p id={userErrorId} className="body-sm mt-1 flex items-start gap-2 font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span>{fieldErrors.user_id}</span>
          </p>
        )}
      </div>

      <form noValidate onSubmit={handleSubmit} className="flex flex-col gap-4">
        {formError && (
          <div role="alert" className="flex flex-col items-start gap-3">
            <p className="body-sm flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span className="min-w-0 break-words">{formError}</span>
            </p>
            {assign.retryable && (
              <Button type="button" variant="secondary" className="min-w-32" onClick={retryAssign}>
                {t('accounts.shift.retry')}
              </Button>
            )}
          </div>
        )}

        {equipment.isError && (
          <div role="alert" className="flex flex-col items-start gap-3">
            <p className="body-sm flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span className="min-w-0 break-words">
                {t('accounts.shift.rtgLoadError')} {toApiError(equipment.error).message}
              </span>
            </p>
            <Button
              type="button"
              variant="secondary"
              className="min-w-32"
              pending={equipment.isFetching}
              onClick={() => void equipment.refetch()}
            >
              {equipment.isFetching ? t('accounts.shift.retrying') : t('accounts.shift.retry')}
            </Button>
          </div>
        )}

        <div className="grid gap-4 sm:grid-cols-3">
          <SelectField
            ref={rtgRef}
            id={`${id}-rtg`}
            name="rtg_code"
            label={t('accounts.shift.rtg')}
            required
            value={values.rtg_code}
            onChange={(event) => change('rtg_code', event.target.value)}
            error={fieldErrors.rtg_code}
            hint={rtgHint}
            aria-busy={equipment.isPending || undefined}
          >
            <option value="">{t('accounts.shift.rtgPlaceholder')}</option>
            {rtgs.map((rtg) => (
              <option key={rtg.code} value={rtg.code}>
                {rtgOptionLabel(rtg, maintenance)}
              </option>
            ))}
          </SelectField>
          <InputField
            ref={dateRef}
            id={`${id}-ngay`}
            name="date"
            type="date"
            label={t('accounts.shift.date')}
            required
            min={minDate}
            value={values.date}
            onChange={(event) => change('date', event.target.value)}
            error={fieldErrors.date}
            hint={t('accounts.shift.dateHint')}
            inputClassName="tabular-nums"
          />
          <RadioGroup<Shift>
            id={`${id}-ca`}
            name={`${id}-ca`}
            legend={t('accounts.shift.shift')}
            required
            options={[
              { value: 'DAY', label: t('accounts.shift.options.DAY') },
              { value: 'NIGHT', label: t('accounts.shift.options.NIGHT') },
            ]}
            value={values.shift}
            onChange={(value) => change('shift', value)}
            error={fieldErrors.shift}
          />
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <Button
            ref={submitRef}
            type="submit"
            className="min-w-32"
            pending={assign.pending}
            aria-disabled={(removePending && !assign.pending) || undefined}
            aria-describedby={fieldErrors.user_id ? userErrorId : undefined}
          >
            {assign.pending ? t('accounts.shift.submitting') : t('accounts.shift.submit')}
          </Button>
          <Button
            type="button"
            variant="secondary"
            aria-disabled={pending || undefined}
            onClick={() => {
              if (!pending) onClose()
            }}
          >
            {t('accounts.shift.close')}
          </Button>
          {/* Kết quả gán, bỏ gán gần nhất: luôn có trong DOM để trình đọc màn hình đọc câu mới. */}
          <p role="status" data-slot="shift-assignment-notice" className="body-sm min-w-0 text-pretty text-ink">
            {notice}
          </p>
        </div>
      </form>

      <section aria-labelledby={`${id}-ds`} className="flex flex-col gap-3 border-t border-line pt-4">
        <p ref={listHeadingRef} id={`${id}-ds`} tabIndex={-1} className="label text-slate">
          {t('accounts.shift.listHeading')}
        </p>

        {listAlert && (
          <p role="alert" className="body-sm flex items-start gap-2 font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span className="min-w-0 break-words">{listAlert}</span>
          </p>
        )}

        {assignments.isPending ? (
          <p role="status" className="body-sm text-muted-foreground">
            {t('accounts.shift.listLoading')}
          </p>
        ) : assignments.isError && list === undefined ? (
          <div role="alert" className="flex flex-col items-start gap-3">
            <p className="body-sm flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span className="min-w-0 break-words">
                {t('accounts.shift.listError')} {toApiError(assignments.error).message}
              </span>
            </p>
            <Button
              type="button"
              variant="secondary"
              className="min-w-32"
              pending={assignments.isFetching}
              onClick={() => void assignments.refetch()}
            >
              {assignments.isFetching ? t('accounts.shift.retrying') : t('accounts.shift.retry')}
            </Button>
          </div>
        ) : list && list.items.length === 0 ? (
          <p className="body-sm text-slate">{t('accounts.shift.listEmpty')}</p>
        ) : (
          <ul
            aria-label={t('accounts.shift.listLabel', { username: account.username })}
            aria-busy={assignments.isFetching || undefined}
            className="flex flex-col divide-y divide-line"
          >
            {list?.items.map((item) => (
              <AssignmentRow
                key={item.id}
                panelId={id}
                item={item}
                removing={removingId === item.id}
                disabled={pending}
                onStartRemove={() => {
                  setNotice('')
                  setRemovingId((current) => (current === item.id ? null : item.id))
                }}
                onCancelRemove={() => closeRemove(item.id)}
                onRemoved={() => removed(item)}
                onGone={gone}
                onSignIn={signIn}
                onPendingChange={setRemovePending}
              />
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}

function removeOpenerId(panelId: string, assignmentId: number): string {
  return `${panelId}-bo-gan-${assignmentId}`
}

interface AssignmentRowProps {
  panelId: string
  item: ShiftAssignmentOut
  /** Bước bỏ gán (ô lý do) đang mở ở dòng này. */
  removing: boolean
  /** Một thao tác của khung đang chờ máy chủ. */
  disabled: boolean
  onStartRemove: () => void
  onCancelRemove: () => void
  onRemoved: () => void
  /** 409 (ca vừa kết thúc) hoặc 404: dòng không còn bỏ gán được; khung tải lại danh sách. */
  onGone: (message: string) => void
  onSignIn: () => void
  onPendingChange: (pending: boolean) => void
}

/** Một phân công: "29/11/2026 · Ca ngày · RTG-07", chip "Bảo trì", nút "Bỏ gán" và bước lý do. */
function AssignmentRow({ panelId, item, removing, disabled, onStartRemove, ...step }: AssignmentRowProps) {
  const { t } = useTranslation()
  const line = assignmentLine(formatCalendarDate(item.date), item.shift_label, item.rtg_code)
  const openerId = removeOpenerId(panelId, item.id)
  const stepId = `${openerId}-ly-do`

  return (
    <li data-slot="shift-assignment" className="flex flex-col gap-3 py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span className="body min-w-0 tabular-nums">{line}</span>
        {item.rtg_status === 'MAINTENANCE' && <Chip variant="paused">{t('equipment.status.MAINTENANCE')}</Chip>}
        {item.removable && (
          <Button
            id={openerId}
            type="button"
            variant="secondary"
            size="row"
            className="ml-auto"
            aria-label={t('accounts.shift.removeLabel', { line })}
            aria-expanded={removing}
            aria-controls={removing ? stepId : undefined}
            aria-disabled={disabled || undefined}
            onClick={() => {
              if (!disabled) onStartRemove()
            }}
          >
            {t('accounts.shift.remove')}
          </Button>
        )}
      </div>

      {removing && <RemoveStep id={stepId} item={item} line={line} {...step} />}
    </li>
  )
}

interface RemoveStepProps {
  id: string
  item: ShiftAssignmentOut
  line: string
  onCancelRemove: () => void
  onRemoved: () => void
  onGone: (message: string) => void
  onSignIn: () => void
  onPendingChange: (pending: boolean) => void
}

/** Bước bỏ gán ngay tại dòng: câu xác nhận, ô lý do (nhận focus), "Bỏ gán" và "Giữ nguyên". Dựng mới
 *  mỗi lần mở, nên lý do và lỗi cũ không còn. */
function RemoveStep({ id, item, line, onCancelRemove, onRemoved, onGone, onSignIn, onPendingChange }: RemoveStepProps) {
  const { t } = useTranslation()
  const [reason, setReason] = useState('')
  const missingId = useId()
  const questionId = useId()
  const submitRef = useRef<HTMLButtonElement>(null)

  const remove = useAction<{ reason: string }, void>(
    ({ reason: text }, options) =>
      removeShiftAssignment({ path: { assignment_id: item.id }, body: { reason: text }, ...options }),
    {
      onSuccess: () => onRemoved(),
      onError: (error) => {
        if (error.status === 401) {
          onSignIn()
          return
        }
        if (error.status === 409 || error.status === 404) onGone(error.message)
      },
    },
  )

  // Báo khung lúc bắt đầu và thôi chờ máy chủ (kể cả khi bước bị gỡ vì dòng đã biến mất).
  useEffect(() => {
    if (!remove.pending) return
    onPendingChange(true)
    return () => onPendingChange(false)
  }, [remove.pending, onPendingChange])

  const missingReason = !hasReason(reason)
  const reasonError = reasonErrorOf(remove.error)
  const status = remove.error?.status
  // 409, 404 và 401 do khung xử lý (alert của danh sách, trang đăng nhập).
  const stepError =
    remove.error && reasonError === undefined && status !== 409 && status !== 404 && status !== 401
      ? remove.error
      : null

  function handleReasonChange(value: string) {
    setReason(value)
    if (remove.error && (remove.retryable || reasonErrorOf(remove.error) !== undefined)) remove.reset()
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (remove.pending || missingReason) return
    // Vừa lỗi mạng hoặc 5xx, lý do chưa sửa: gửi lại cùng key, như "Thử lại".
    if (remove.retryable) {
      remove.retry()
      return
    }
    remove.run({ reason: reason.trim() })
  }

  function retry() {
    submitRef.current?.focus()
    remove.retry()
  }

  return (
    <form
      id={id}
      noValidate
      aria-labelledby={questionId}
      onSubmit={handleSubmit}
      className="flex flex-col gap-3 rounded-lg bg-mist p-3"
    >
      <p id={questionId} className="body-sm text-pretty text-ink">
        {t('accounts.shift.removeQuestion', { line })}
      </p>
      {stepError && (
        <div role="alert" className="flex flex-col items-start gap-3">
          <p className="body-sm flex items-start gap-2 font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
            <span className="min-w-0 break-words">{stepError.message}</span>
          </p>
          {remove.retryable && (
            <Button type="button" variant="secondary" className="min-w-32" onClick={retry}>
              {t('accounts.shift.retry')}
            </Button>
          )}
        </div>
      )}
      <ReasonField
        id={`${id}-o`}
        name="reason"
        value={reason}
        onChange={handleReasonChange}
        presets="shiftRemove"
        placeholder={t('accounts.shift.removePlaceholder')}
        error={reasonError}
        focusOnMount
      />
      <div className="flex flex-wrap items-center gap-3">
        <Button
          ref={submitRef}
          type="submit"
          className="min-w-32"
          pending={remove.pending}
          aria-disabled={missingReason || undefined}
          aria-describedby={missingReason ? missingId : undefined}
        >
          {remove.pending ? t('accounts.shift.removing') : t('accounts.shift.removeSubmit')}
        </Button>
        {missingReason && <ReasonMissingNote id={missingId} />}
        <Button
          type="button"
          variant="secondary"
          aria-disabled={remove.pending || undefined}
          onClick={() => {
            if (!remove.pending) onCancelRemove()
          }}
        >
          {t('accounts.shift.keep')}
        </Button>
      </div>
    </form>
  )
}
