import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import {
  createGateTransaction,
  listVesselVisits,
  type TransactionCreateIn,
  type TransactionKind,
  type VesselVisitOut,
} from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { ContainerNumberInput } from '@/components/ui/container-number-input'
import { InputField } from '@/components/ui/input-field'
import { RadioGroup } from '@/components/ui/radio-group'
import { SelectField } from '@/components/ui/select-field'
import { useToast } from '@/components/ui/toast'
import { clearDraft, readDraft, writeDraft } from '@/features/gate-transactions/draft'
import { KIND_KEYS } from '@/features/gate-transactions/labels'
import { gateTransactionKeys, OPEN_VISIT_LIMIT } from '@/features/gate-transactions/queries'
import {
  CARGO_KINDS,
  checkValues,
  createPayload,
  dateRange,
  displayDate,
  DOCUMENT_MAX_LENGTH,
  effectiveCargo,
  EMPTY_VALUES,
  fieldsFor,
  IMDG_CLASSES,
  isFormField,
  isRequired,
  KINDS,
  LINE_MAX_LENGTH,
  vgmExcess,
  vgmExcessParams,
  vietnamDate,
  type FieldProblem,
  type FormField,
  type FormValues,
} from '@/features/gate-transactions/rules'
import { AppShell } from '@/features/shell/app-shell'
import { visitCode } from '@/features/vessel-visits/rules'
import { isRetryable, useAction } from '@/lib/actions'
import { unwrap } from '@/lib/api'
import { toApiError, type ApiError } from '@/lib/errors'
import { formatCutoff, formatInteger, formatRemaining } from '@/lib/format'
import type { Me } from '@/lib/me'
import { metaQuery, type Meta } from '@/lib/meta'
import { useServerNow } from '@/lib/server-clock'
import { loginTarget } from '@/lib/session'

// K2 · Đăng ký giao dịch (/giao-dich/dang-ky; FR-04, FR-05, UX-DR43), trang con của K1. Bề mặt: Cổng
// khách hàng, máy tính · Chế độ: Vận hành · Núm 3/2/5 · Theme: theo nút Sáng/Tối. Câu hỏi chính: gửi
// được chưa, sai ở đâu? Khối lớn nhất là form một cột (mockup dang-ky-giao-dich.html):
//
// - "Loại giao dịch": nhóm radio bốn loại, ngăn với phần dưới bằng đường kẻ. Các ô bên dưới đổi theo
//   loại (rules.ts `fieldsFor`); đổi loại thì ô chung giữ giá trị, ô bị ẩn không gửi.
// - Hạ hàng có nhóm radio "Loại hàng" (GP/RF/DG ở hạ hàng xuất, GP/RF ở hạ rỗng); DG thêm ô chọn lớp
//   IMDG, RF thêm ô nhiệt độ cài đặt.
// - Ô số container là `ContainerNumberInput` (tách nhóm, kiểm chữ số kiểm tra khi đủ 11 ký tự).
// - Ô chuyến đọc GET /api/vessel-visits?open=true: mỗi chuyến "MSC ANNA / 245N · còn 22 giờ 5 phút"
//   theo giờ máy chủ (đổi đầu mỗi phút); chuyến vừa qua cut-off thì rời khỏi danh sách.
// - Ô ngày là `<input type="date">` (chỉ ngày, không giờ), từ hôm nay tới hôm nay +
//   `transaction_max_days_ahead` (GET /api/meta), ngày theo giờ Việt Nam của máy chủ.
//
// Kiểm khi rời ô và khi gửi, cùng luật với máy chủ (rules.ts); lỗi ngay dưới ô, dữ liệu khác giữ
// nguyên. VGM vượt `max_vgm_kg` (meta) hiện `chip-warning` "VGM vượt … kg (khai … kg, giới hạn …
// kg)" dưới ô (không đỏ: đỏ chỉ cho Bị giữ). Còn ô lỗi hoặc VGM vượt thì nút "Gửi đăng ký"
// `aria-disabled`, lý do ghi cạnh nút ("Còn 1 ô lỗi: Số container.") nối bằng `aria-describedby`.
// Nút đang `aria-disabled` thì bấm không gửi (Button chặn, `handleSubmit` không chạy). Bấm gửi khi
// chưa có lỗi nào hiện mà kiểm thấy lỗi (ô chưa từng rời) thì lỗi hiện dưới các ô, focus vào ô lỗi
// đầu tiên, không gọi API. Đang gửi thì mọi ô bị khóa (`<fieldset disabled>`), để dữ liệu gửi lại
// sau lỗi mạng ("Thử lại", cùng key) đúng là dữ liệu đang hiện.
//
// Gửi qua `useAction` (Idempotency-Key; lỗi mạng hay 5xx thì "Thử lại" gửi lại cùng key, sửa dữ liệu
// thì bỏ key cũ). Kết quả: 422 có `fields` về đúng ô (trường không có ô trên form thì lên khối lỗi);
// 422 chỉ có `message` (kiểm tự động: quá cut-off, không trong bãi), 409 `VISIT_CONFLICT`,
// `TRANSACTION_OPEN` và lỗi khác hiện nguyên câu của máy chủ ở khối `role="alert"` đầu form, khối
// nhận focus; 401 về đăng nhập. Thành công: xóa nháp, K1 tải lại từ đầu, về K1 kèm toast "Đã gửi
// đăng ký. Chờ GATE duyệt.".
//
// Nháp (draft.ts): mọi thay đổi ghi vào sessionStorage theo tên đăng nhập + route; mở lại K2 thì điền
// lại. "Hủy" xóa nháp và về K1. Nút trong form đều `type="button"`, trừ nút gửi.

export function TransactionFormScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  // Ngưỡng VGM, số ngày tối đa và độ lệch đồng hồ. Cùng tùy chọn với bộ theo dõi phiên (thử lại
  // mãi); meta thường đã có sẵn trong cache từ lúc đăng nhập.
  const meta = useQuery({ ...metaQuery, retry: true })
  const metaFailed = meta.data === undefined && meta.failureCount >= 3

  return (
    <AppShell me={me} heading={t('shell.screens.dang-ky-giao-dich')} width="page">
      <p className="body -mt-2 text-pretty text-slate">{t('gateTransactions.form.lead')}</p>
      {meta.data ? (
        <TransactionForm me={me} meta={meta.data} />
      ) : metaFailed ? (
        <MetaError error={meta.error ?? meta.failureReason} retrying={meta.isFetching} onRetry={() => void meta.refetch()} />
      ) : (
        <FormSkeleton />
      )}
    </AppShell>
  )
}

const ALERT_ID = 'gd-loi-chung'
const REASON_ID = 'gd-ly-do-gui'
const KIND_ID = 'gd-loai'

const FIELD_IDS: Record<FormField, string> = {
  container_number: 'gd-so-container',
  cargo_kind: 'gd-loai-hang',
  imdg_class: 'gd-lop-imdg',
  set_temperature_c: 'gd-nhiet-do',
  booking_no: 'gd-booking',
  declaration_no: 'gd-to-khai',
  document_no: 'gd-chung-tu',
  vgm_kg: 'gd-vgm',
  seal_no: 'gd-seal',
  vessel_visit_id: 'gd-chuyen',
  line: 'gd-hang-tau',
  expected_date: 'gd-ngay-du-kien',
}

const CARGO_KEYS = {
  GP: 'gateTransactions.cargoKinds.GP',
  RF: 'gateTransactions.cargoKinds.RF',
  DG: 'gateTransactions.cargoKinds.DG',
} as const

const DOCUMENT_LABEL_KEYS = {
  // Hạ hàng xuất không có ô số chứng từ; khóa chỉ để bảng đủ loại.
  EXPORT_DROP: 'gateTransactions.form.documentNo.EMPTY_PICKUP',
  IMPORT_PICKUP: 'gateTransactions.form.documentNo.IMPORT_PICKUP',
  EMPTY_DROP: 'gateTransactions.form.documentNo.EMPTY_DROP',
  EMPTY_PICKUP: 'gateTransactions.form.documentNo.EMPTY_PICKUP',
} as const satisfies Record<TransactionKind, string>

const LABEL_KEYS = {
  container_number: 'gateTransactions.form.containerNumber',
  cargo_kind: 'gateTransactions.form.cargoKind',
  imdg_class: 'gateTransactions.form.imdgClass',
  set_temperature_c: 'gateTransactions.form.setTemperature',
  booking_no: 'gateTransactions.form.bookingNo',
  declaration_no: 'gateTransactions.form.declarationNo',
  vgm_kg: 'gateTransactions.form.vgm',
  seal_no: 'gateTransactions.form.sealNo',
  vessel_visit_id: 'gateTransactions.form.vesselVisit',
  line: 'gateTransactions.form.line',
  expected_date: 'gateTransactions.form.expectedDate',
} as const satisfies Record<Exclude<FormField, 'document_no'>, string>

type FieldErrors = Partial<Record<FormField, string>>

/** Lỗi không thuộc ô nào (kiểm tự động, 409, mạng, máy chủ): khối `role="alert"` đầu form. */
interface FormError {
  message: string
  /** Lỗi mạng hoặc 5xx: kèm "Thử lại" (gửi lại cùng key). */
  retryable: boolean
}

/** Nơi cần đưa focus sau lần gửi lỗi; `seq` tăng mỗi lần để focus lại cả khi đích không đổi. */
interface FocusRequest {
  target: FormField | 'alert'
  seq: number
}

function TransactionForm({ me, meta }: { me: Me; meta: Meta }) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()
  const toast = useToast()

  const [values, setValues] = useState<FormValues>(() => readDraft(me.username) ?? EMPTY_VALUES)
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  // VGM vượt chỉ báo sau khi rời ô VGM hoặc bấm gửi (như lỗi của ô); gõ lại thì ẩn tới lần kiểm sau.
  const [vgmChecked, setVgmChecked] = useState(false)
  const [formError, setFormError] = useState<FormError | null>(null)
  const [focusRequest, setFocusRequest] = useState<FocusRequest | null>(null)
  const formRef = useRef<HTMLFormElement>(null)
  const alertRef = useRef<HTMLDivElement>(null)

  // Giờ máy chủ, đổi đầu mỗi phút: khoảng ngày dự kiến và "còn n giờ" của chuyến.
  const now = useServerNow()
  const dates = dateRange(now, meta.transaction_max_days_ahead)

  // Nháp: ghi lại mỗi lần đổi giá trị.
  useEffect(() => {
    writeDraft(me.username, values)
  }, [me.username, values])

  const openVisits = useQuery({
    queryKey: gateTransactionKeys.openVisits,
    queryFn: () => unwrap(listVesselVisits({ query: { open: true, limit: OPEN_VISIT_LIMIT } })),
    enabled: values.kind === 'EXPORT_DROP',
    retry: false,
    refetchOnWindowFocus: false,
  })
  // Chuyến còn trước cut-off theo giờ máy chủ lúc này (danh sách đọc lúc mở form có thể đã cũ).
  const visits = (openVisits.data?.items ?? []).filter((visit) => Date.parse(visit.cutoff) > now)
  // Chuyến chỉ tính là đã chọn khi danh sách đã tải và có chuyến đó (đang tải, lỗi tải, vừa qua
  // cut-off, nháp cũ: coi như chưa chọn, không gửi). Giá trị gốc vẫn giữ trong `values`, nên tải
  // xong thì hiện lại.
  const selectedVisit = visits.find((visit) => String(visit.id) === values.vessel_visit_id)
  const vesselValue = selectedVisit ? values.vessel_visit_id : ''
  const effective: FormValues = { ...values, vessel_visit_id: vesselValue }
  const visible = fieldsFor(effective)
  const cutoffDate = selectedVisit ? vietnamDate(selectedVisit.cutoff) : null
  const excess = vgmChecked ? vgmExcess(effective, meta.max_vgm_kg) : null

  useEffect(() => {
    if (!focusRequest) return
    if (focusRequest.target === 'alert') {
      alertRef.current?.focus()
      return
    }
    const id = FIELD_IDS[focusRequest.target]
    const form = formRef.current
    const control =
      form?.querySelector<HTMLElement>(`#${id} input:checked`) ??
      form?.querySelector<HTMLElement>(`#${id} input`) ??
      document.getElementById(id)
    control?.focus()
  }, [focusRequest])

  function requestFocus(target: FocusRequest['target']) {
    setFocusRequest((current) => ({ target, seq: (current?.seq ?? 0) + 1 }))
  }

  const containerMessages = {
    required: t('containers.number.required'),
    format: t('containers.number.format'),
    checkDigit: t('containers.number.checkDigit'),
  }

  function labelOf(field: FormField): string {
    return field === 'document_no' ? t(DOCUMENT_LABEL_KEYS[values.kind]) : t(LABEL_KEYS[field])
  }

  function messageFor(field: FormField, problem: FieldProblem): string {
    switch (problem.kind) {
      case 'required':
        if (field === 'cargo_kind') return t('gateTransactions.form.errors.cargoRequired')
        if (field === 'vessel_visit_id') return t('gateTransactions.form.errors.vesselVisitRequired')
        if (field === 'expected_date') return t('gateTransactions.form.errors.expectedDateRequired')
        return t('gateTransactions.form.errors.required')
      case 'containerNumber':
        return containerMessages[problem.problem]
      case 'imdgRequired':
        return t('gateTransactions.form.errors.imdgRequired')
      case 'imdgInvalid':
        return t('gateTransactions.form.errors.imdgInvalid')
      case 'temperatureRequired':
        return t('gateTransactions.form.errors.temperatureRequired')
      case 'temperatureInvalid':
        return t('gateTransactions.form.errors.temperatureInvalid')
      case 'vgmInvalid':
        return t('gateTransactions.form.errors.vgmInvalid')
      case 'sealInvalid':
        return t('gateTransactions.form.errors.sealInvalid')
      case 'tooLong':
        return t('gateTransactions.form.errors.tooLong', { max: problem.max })
      case 'invalidCharacter':
        return t('gateTransactions.form.errors.invalidCharacter')
      case 'datePast':
        return t('gateTransactions.form.errors.datePast')
      case 'dateTooFar':
        return t('gateTransactions.form.errors.dateTooFar', { days: problem.days, last: problem.last })
      case 'dateAfterCutoff':
        return t('gateTransactions.form.errors.dateAfterCutoff', { cutoff: problem.cutoff })
    }
  }

  function check(fields: readonly FormField[]): FieldErrors {
    const problems = checkValues(effective, fields, { dates, cutoffDate })
    const errors: FieldErrors = {}
    for (const field of fields) {
      const problem = problems[field]
      if (problem) errors[field] = messageFor(field, problem)
    }
    return errors
  }

  const action = useAction(
    (body: TransactionCreateIn, options) => createGateTransaction({ body, ...options }),
    {
      onSuccess: () => void finish(),
      onError: (error) => void fail(error),
    },
  )

  async function finish() {
    clearDraft(me.username)
    // K1 tải lại từ đầu (skeleton) để có dòng mới, kể cả khi K1 đã mở trước đó.
    void queryClient.resetQueries({ queryKey: gateTransactionKeys.list })
    await navigate({ to: '/giao-dich' })
    toast(t('gateTransactions.toast.created'))
  }

  async function fail(error: ApiError) {
    // Phiên đã hết hoặc bị hủy: đăng nhập lại (hết phiên thì C2 kèm `next` và thông điệp).
    if (error.status === 401) {
      await navigate(loginTarget(router.state.location))
      return
    }
    // 422 `fields`: lỗi về đúng ô đang hiện; trường không có ô thì câu lên khối lỗi đầu form.
    const errors: FieldErrors = {}
    const other: string[] = []
    for (const [key, messages] of Object.entries(error.fields)) {
      if (isFormField(key) && visible.includes(key)) errors[key] = messages.join(' ')
      else other.push(...messages)
    }
    const firstField = visible.find((field) => errors[field])
    setFieldErrors((current) => ({ ...current, ...errors }))
    const message = other.length > 0 ? other.join(' ') : firstField ? null : error.message
    setFormError(message === null ? null : { message, retryable: isRetryable(error) })
    requestFocus(message === null && firstField ? firstField : 'alert')
  }

  /** Dữ liệu đổi sau lỗi mạng: lần gửi sau là một yêu cầu mới (key mới), khối "Thử lại" ẩn đi. */
  function dropRetry() {
    if (!action.retryable) return
    action.reset()
    setFormError(null)
  }

  function handleChange(field: FormField, value: string) {
    // Giữ nguyên giá trị đã nhập; chỉ xóa lỗi của ô vừa sửa.
    setValues((current) => ({ ...current, [field]: value }))
    setFieldErrors((errors) => ({ ...errors, [field]: undefined }))
    if (field === 'vgm_kg') setVgmChecked(false)
    // Đổi chuyến: ngày dự kiến đã nhập kiểm lại theo ngày cut-off của chuyến mới.
    if (field === 'vessel_visit_id' && values.expected_date !== '') {
      const visit = visits.find((item) => String(item.id) === value)
      const problem = checkValues({ ...effective, vessel_visit_id: value }, ['expected_date'], {
        dates,
        cutoffDate: visit ? vietnamDate(visit.cutoff) : null,
      }).expected_date
      setFieldErrors((errors) => ({ ...errors, expected_date: problem && messageFor('expected_date', problem) }))
    }
    dropRetry()
  }

  function handleKind(kind: TransactionKind) {
    setValues((current) => ({ ...current, kind }))
    dropRetry()
  }

  /** Kiểm khi rời ô: báo lỗi của ô đó, hoặc xóa lỗi cũ nếu đã đúng; VGM thì kiểm cả mức vượt. */
  function handleBlur(field: FormField) {
    const errors = check([field])
    setFieldErrors((current) => ({ ...current, [field]: errors[field] }))
    if (field === 'vgm_kg') setVgmChecked(true)
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.pending) return
    const errors = check(visible)
    const over = vgmExcess(effective, meta.max_vgm_kg)
    setFieldErrors(errors)
    setVgmChecked(true)
    const firstField = visible.find((field) => errors[field])
    if (firstField || over) {
      requestFocus(firstField ?? 'vgm_kg')
      return
    }
    setFormError(null)
    if (action.retryable) action.retry()
    else action.run(createPayload(effective))
  }

  function cancel() {
    clearDraft(me.username)
    void navigate({ to: '/giao-dich' })
  }

  const errorFields = visible.filter((field) => fieldErrors[field])
  const blockedReasons = [
    errorFields.length > 0
      ? t('gateTransactions.form.blockedFields', {
          count: errorFields.length,
          fields: errorFields.map(labelOf).join(', '),
        })
      : null,
    excess ? t('gateTransactions.form.blockedVgm') : null,
  ].filter((reason): reason is string => reason !== null)
  const blocked = blockedReasons.length > 0
  const describedBy = formError ? ALERT_ID : undefined
  const heading = t('shell.screens.dang-ky-giao-dich')
  const cargoOptions = CARGO_KINDS[values.kind].map((cargo) => ({ value: cargo, label: t(CARGO_KEYS[cargo]) }))

  /** Thuộc tính chung của một ô chữ. */
  function bind(field: FormField) {
    return {
      id: FIELD_IDS[field],
      name: field,
      label: labelOf(field),
      required: isRequired(field),
      value: values[field],
      error: fieldErrors[field],
      describedBy,
      onBlur: () => handleBlur(field),
      onChange: (event: { target: { value: string } }) => handleChange(field, event.target.value),
    }
  }

  const vgmLimit = formatInteger(meta.max_vgm_kg)

  return (
    <form
      ref={formRef}
      noValidate
      aria-label={heading}
      onSubmit={handleSubmit}
      className="flex w-full max-w-2xl flex-col rounded-xl bg-panel p-4 sm:p-6"
    >
      {formError && (
        <div
          ref={alertRef}
          id={ALERT_ID}
          role="alert"
          tabIndex={-1}
          className="mb-6 flex flex-col items-start gap-3 rounded-sm focus-visible:outline-offset-4"
        >
          <p className="body flex items-start gap-2 font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
            <span className="min-w-0 break-words">{formError.message}</span>
          </p>
          {formError.retryable && (
            <Button type="button" variant="secondary" pending={action.pending} onClick={() => action.retry()}>
              {action.pending ? t('gateTransactions.retrying') : t('gateTransactions.retry')}
            </Button>
          )}
        </div>
      )}

      {/* Đang gửi: khóa mọi ô (fieldset không viền, không đệm; chỉ để `disabled`). */}
      <fieldset disabled={action.pending} className="min-w-0">
      <RadioGroup
        id={KIND_ID}
        name="kind"
        legend={t('gateTransactions.form.kind')}
        required
        columns={4}
        options={KINDS.map((kind) => ({ value: kind, label: t(KIND_KEYS[kind]) }))}
        value={values.kind}
        onChange={handleKind}
        hint={t('gateTransactions.form.kindHint')}
        className="border-b border-line pb-6"
      />

      <div className="mt-6 flex flex-col gap-6">
        {visible.map((field) => {
          switch (field) {
            case 'container_number':
              return (
                <ContainerNumberInput
                  key={field}
                  id={FIELD_IDS[field]}
                  name={field}
                  label={labelOf(field)}
                  required
                  value={values.container_number}
                  onValueChange={(value) => handleChange(field, value)}
                  onBlur={() => handleBlur(field)}
                  error={fieldErrors.container_number}
                  className="max-w-72"
                />
              )
            case 'cargo_kind':
              return (
                <RadioGroup
                  key={field}
                  id={FIELD_IDS[field]}
                  name={field}
                  legend={labelOf(field)}
                  required
                  columns={3}
                  options={cargoOptions}
                  value={effectiveCargo(values)}
                  onChange={(value) => handleChange(field, value)}
                  onBlur={() => handleBlur(field)}
                  error={fieldErrors.cargo_kind}
                  hint={
                    values.kind === 'EMPTY_DROP'
                      ? t('gateTransactions.form.cargoHintEmpty')
                      : t('gateTransactions.form.cargoHintExport')
                  }
                  className="max-w-lg"
                />
              )
            case 'imdg_class':
              return (
                <SelectField key={field} {...bind(field)} className="max-w-72">
                  <option value="" disabled>
                    {t('gateTransactions.form.imdgPlaceholder')}
                  </option>
                  {IMDG_CLASSES.map((imdg) => (
                    <option key={imdg} value={imdg}>
                      {imdg}
                    </option>
                  ))}
                </SelectField>
              )
            case 'set_temperature_c':
              return (
                <InputField
                  key={field}
                  {...bind(field)}
                  inputMode="decimal"
                  autoComplete="off"
                  placeholder={t('gateTransactions.form.setTemperaturePlaceholder')}
                  hint={t('gateTransactions.form.setTemperatureHint')}
                  className="max-w-72"
                  inputClassName="tabular-nums"
                />
              )
            case 'booking_no':
              return (
                <InputField
                  key={field}
                  {...bind(field)}
                  autoComplete="off"
                  autoCapitalize="characters"
                  spellCheck={false}
                  placeholder={t('gateTransactions.form.bookingNoPlaceholder')}
                  hint={t('gateTransactions.form.documentNoHint', { max: DOCUMENT_MAX_LENGTH })}
                  className="max-w-72"
                  inputClassName="font-mono"
                />
              )
            case 'declaration_no':
              return (
                <InputField
                  key={field}
                  {...bind(field)}
                  autoComplete="off"
                  spellCheck={false}
                  hint={t('gateTransactions.form.declarationNoHint', { max: DOCUMENT_MAX_LENGTH })}
                  className="max-w-72"
                  inputClassName="font-mono"
                />
              )
            case 'document_no':
              return (
                <InputField
                  key={field}
                  {...bind(field)}
                  autoComplete="off"
                  spellCheck={false}
                  hint={t('gateTransactions.form.documentNoHint', { max: DOCUMENT_MAX_LENGTH })}
                  className="max-w-72"
                  inputClassName="font-mono"
                />
              )
            case 'vgm_kg':
              return (
                <InputField
                  key={field}
                  {...bind(field)}
                  inputMode="numeric"
                  autoComplete="off"
                  placeholder={t('gateTransactions.form.vgmPlaceholder')}
                  hint={
                    <div className="flex flex-col items-start gap-2">
                      {excess && (
                        <Chip variant="warning">
                          {t('gateTransactions.form.errors.vgmOver', vgmExcessParams(excess))}
                        </Chip>
                      )}
                      <span>{t('gateTransactions.form.vgmHint', { limit: vgmLimit })}</span>
                    </div>
                  }
                  className="max-w-72"
                  inputClassName="tabular-nums"
                />
              )
            case 'seal_no':
              return (
                <InputField
                  key={field}
                  {...bind(field)}
                  autoComplete="off"
                  autoCapitalize="characters"
                  spellCheck={false}
                  placeholder={t('gateTransactions.form.sealNoPlaceholder')}
                  hint={t('gateTransactions.form.sealNoHint')}
                  className="max-w-72"
                  inputClassName="font-mono"
                />
              )
            case 'vessel_visit_id':
              return (
                <VesselVisitField
                  key={field}
                  {...bind(field)}
                  value={vesselValue}
                  visits={visits}
                  now={now}
                  loading={openVisits.isPending}
                  loadError={openVisits.isError}
                  retrying={openVisits.isFetching}
                  onRetry={() => void openVisits.refetch()}
                />
              )
            case 'line':
              return (
                <InputField
                  key={field}
                  {...bind(field)}
                  autoComplete="off"
                  placeholder={t('gateTransactions.form.linePlaceholder')}
                  hint={t('gateTransactions.form.lineHint', { max: LINE_MAX_LENGTH })}
                  className="max-w-lg"
                />
              )
            case 'expected_date':
              return (
                <InputField
                  key={field}
                  {...bind(field)}
                  type="date"
                  min={dates.min}
                  max={dates.max}
                  hint={t('gateTransactions.form.expectedDateHint', {
                    min: displayDate(dates.min),
                    max: displayDate(dates.max),
                  })}
                  className="max-w-72"
                  inputClassName="tabular-nums"
                />
              )
          }
        })}
      </div>
      </fieldset>

      <div className="mt-8 flex flex-wrap items-center gap-x-4 gap-y-3 border-t border-line pt-6">
        <Button
          type="submit"
          className="min-w-44"
          pending={action.pending}
          aria-disabled={blocked || undefined}
          aria-describedby={blocked ? REASON_ID : undefined}
        >
          {action.pending ? t('gateTransactions.form.submitting') : t('gateTransactions.form.submit')}
        </Button>
        <Button
          // Nút trong form mặc định là nút gửi: "Hủy" không được gửi form.
          type="button"
          variant="secondary"
          // Đang gửi: không rời trang giữa chừng (máy chủ có thể vừa ghi xong).
          aria-disabled={action.pending || undefined}
          onClick={cancel}
        >
          {t('gateTransactions.form.cancel')}
        </Button>
        {blocked && (
          <p id={REASON_ID} className="body-sm text-pretty text-slate">
            {blockedReasons.join(' ')}
          </p>
        )}
      </div>
    </form>
  )
}

interface VesselVisitFieldProps {
  id: string
  name: string
  label: string
  required: boolean
  value: string
  error: string | undefined
  describedBy: string | undefined
  onBlur: () => void
  onChange: (event: { target: { value: string } }) => void
  visits: readonly VesselVisitOut[]
  /** Giờ máy chủ (ms), đổi đầu mỗi phút. */
  now: number
  loading: boolean
  loadError: boolean
  retrying: boolean
  onRetry: () => void
}

/** Ô chọn chuyến: chỉ chuyến còn trước cut-off, mỗi chuyến kèm "còn n giờ m phút" (giờ máy chủ). Gợi
 *  ý dưới ô: cut-off của chuyến đang chọn, hoặc đang tải, lỗi tải (kèm "Thử lại"), chưa có chuyến. */
function VesselVisitField({ visits, now, loading, loadError, retrying, onRetry, ...field }: VesselVisitFieldProps) {
  const { t } = useTranslation()
  const selected = visits.find((visit) => String(visit.id) === field.value)

  const hint = loading ? (
    t('gateTransactions.form.vesselVisitLoading')
  ) : loadError ? (
    <div className="flex flex-col items-start gap-2">
      <span className="font-medium text-destructive">{t('gateTransactions.form.vesselVisitError')}</span>
      <Button type="button" variant="secondary" size="row" pending={retrying} onClick={onRetry}>
        {retrying ? t('gateTransactions.retrying') : t('gateTransactions.retry')}
      </Button>
    </div>
  ) : visits.length === 0 ? (
    t('gateTransactions.form.vesselVisitEmpty')
  ) : selected ? (
    `${t('gateTransactions.form.vesselVisitCutoff', { cutoff: formatCutoff(selected.cutoff, now) })} ${t('gateTransactions.form.vesselVisitHint')}`
  ) : (
    t('gateTransactions.form.vesselVisitHint')
  )

  return (
    <SelectField {...field} hint={hint} className="max-w-lg">
      <option value="" disabled>
        {t('gateTransactions.form.vesselVisitPlaceholder')}
      </option>
      {visits.map((visit) => (
        <option key={visit.id} value={String(visit.id)}>
          {t('gateTransactions.form.vesselVisitOption', {
            code: visitCode(visit),
            remaining: formatRemaining(Date.parse(visit.cutoff) - now) ?? '',
          })}
        </option>
      ))}
    </SelectField>
  )
}

/** Đang tải meta: khung form đúng hình (nhãn, ô, nút) nền mist, kèm chữ trạng thái. */
function FormSkeleton() {
  const { t } = useTranslation()

  return (
    <div aria-busy="true" className="flex w-full max-w-2xl flex-col gap-6 rounded-xl bg-panel p-4 sm:p-6">
      <p role="status" className="label text-muted-foreground">
        {t('gateTransactions.form.loading')}
      </p>
      {Array.from({ length: 4 }, (_, index) => (
        <div key={index} aria-hidden="true" className="flex flex-col gap-2">
          <span className="block h-3.5 w-28 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="block h-11 w-full max-w-72 rounded-md bg-mist motion-safe:animate-pulse" />
        </div>
      ))}
      <span aria-hidden="true" className="block h-11 w-44 rounded-md bg-mist motion-safe:animate-pulse" />
    </div>
  )
}

/** Không đọc được GET /api/meta (ngưỡng VGM, số ngày): câu chung, câu lỗi, "Thử lại". */
function MetaError({ error, retrying, onRetry }: { error: unknown; retrying: boolean; onRetry: () => void }) {
  const { t } = useTranslation()

  return (
    <div role="alert" className="flex w-full max-w-2xl flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('gateTransactions.form.loadError')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{toApiError(error).message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('gateTransactions.retrying') : t('gateTransactions.retry')}
      </Button>
    </div>
  )
}
