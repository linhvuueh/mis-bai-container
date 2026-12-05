import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { Fragment, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { createVesselVisit, updateVesselVisit, type VesselVisitOut } from '@/client'
import { Button } from '@/components/ui/button'
import { InputField } from '@/components/ui/input-field'
import { SelectField } from '@/components/ui/select-field'
import { useToast } from '@/components/ui/toast'
import { AdminFrame } from '@/features/admin/admin-frame'
import { isCancelled } from '@/features/vessel-visits/cancel-rules'
import { findVesselVisit, vesselVisitKeys } from '@/features/vessel-visits/queries'
import {
  BERTHS,
  checkValues,
  createPayload,
  EMPTY_VALUES,
  isMomentField,
  isVisitField,
  LINE_MAX_LENGTH,
  MOMENT_FIELDS,
  updatePayload,
  valuesOf,
  VESSEL_NAME_MAX_LENGTH,
  visitCode,
  VISIT_FIELDS,
  VOYAGE_NO_MAX_LENGTH,
  type FieldProblem,
  type MomentField,
  type VisitField,
  type VisitFormValues,
} from '@/features/vessel-visits/rules'
import { unwrap } from '@/lib/api'
import { ErrorCode, toApiError } from '@/lib/errors'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

// Trang thêm (/quan-tri/tau-chuyen/them) và trang sửa (/quan-tri/tau-chuyen/<id>) của D4 (FR-01),
// trong trang Quản trị (subnav "Tàu/chuyến" đang chọn). Bề mặt: Vận hành, máy tính · Núm 2/2/8 ·
// Theme: theo nút Sáng/Tối. Chỉ Điều độ/Quản trị (route kiểm `create_vessel_visit`,
// `update_vessel_visit`).
//
// Form một cột theo mẫu form tài khoản (src/features/accounts/account-form.tsx, UX-DR13): nhãn
// có "(bắt buộc)", placeholder "Ví dụ:", kiểm khi rời ô và khi gửi, cùng luật với máy chủ
// (rules.ts); lỗi ngay dưới ô; gửi lỗi thì focus vào dòng tổng ở đầu form (có link tới từng ô
// lỗi). Không có ô lý do. Các ô: tên tàu, số chuyến, hãng tàu, bến, rồi nhóm "Lịch tàu" gồm ETA,
// ETB, ETD, cut-off. Ô ngày giờ là `datetime-local`, luôn hiểu theo giờ Việt Nam (+07:00) dù
// trình duyệt ở múi giờ nào; gửi ISO-8601 kèm `+07:00`. Rời một ô ngày giờ thì kiểm lại cả thứ
// tự của các ô ngày giờ đã nhập (lỗi nằm ở ô đứng sau).
//
// - Thêm: gửi mọi trường.
// - Sửa: gửi `version` và các trường đã đổi; luật thứ tự kiểm trên bản sau khi sửa.
//
// Lỗi của máy chủ: 422 `fields` hiện dưới đúng ô (trùng tàu + số chuyến: ô số chuyến); 409 và lỗi
// khác hiện nguyên câu của máy chủ ở đầu form; STALE_VERSION có "Tải lại" (bỏ thay đổi đang
// nhập). Lưu xong (máy chủ đã trả lời) mới về D4 và hiện toast. Nút trong form đều
// `type="button"`, trừ nút gửi.
//
// Không có API đọc một chuyến: trang sửa đọc lại danh sách mỗi lần mở (không dùng bản cũ trong
// cache, để `version` gửi lên là bản vừa đọc) rồi lọc theo id. Không có chuyến mang id đó thì
// báo không tìm thấy kèm link về D4.
//
// Chuyến đã hủy (story 6.6 phần B, `cancelled_at` khác null): trang sửa không dựng form, chỉ báo chuyến đã
// hủy, không sửa được, kèm link về D4 (máy chủ cũng từ chối PATCH bằng 409).

export function CreateVesselVisitScreen({ me }: { me: Me }) {
  const { t } = useTranslation()

  return (
    <AdminFrame me={me} heading={t('vesselVisits.form.createHeading')}>
      <VesselVisitForm mode="create" />
    </AdminFrame>
  )
}

export function EditVesselVisitScreen({ me, id }: { me: Me; id: number }) {
  const { t } = useTranslation()
  const visit = useQuery({
    queryKey: vesselVisitKeys.edit(id),
    queryFn: () => findVesselVisit(id),
    retry: false,
    staleTime: Infinity,
    refetchOnMount: 'always',
    // Không nạp lại ngầm (quay lại tab, có mạng lại), để không mất chữ đang gõ; chỉ "Tải lại"
    // (STALE_VERSION) nạp lại rồi dựng lại form với giá trị mới.
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
  })
  // Số lần "Tải lại" xong: là `key` của form (dựng lại form chỉ khi người dùng tải lại), và form
  // dựng lại thì focus vào ô đầu.
  const [reloads, setReloads] = useState(0)
  // Đã bấm "Tải lại": tải lại lỗi thì form vẫn hiện (lỗi nằm ở dòng tổng của form).
  const [reloadRequested, setReloadRequested] = useState(false)
  const ready = visit.data !== undefined && visit.isFetchedAfterMount && (visit.isSuccess || reloadRequested)

  return (
    <AdminFrame me={me} heading={t('vesselVisits.form.editHeading')}>
      {ready ? (
        visit.data && isCancelled(visit.data) ? (
          <VesselVisitCancelledNotice visit={visit.data} />
        ) : visit.data ? (
          <VesselVisitForm
            key={reloads}
            mode="edit"
            visit={visit.data}
            focusOnMount={reloads > 0}
            onReload={async () => {
              setReloadRequested(true)
              await visit.refetch({ throwOnError: true })
              setReloads((count) => count + 1)
            }}
          />
        ) : (
          <VesselVisitNotFound />
        )
      ) : visit.isError ? (
        <EditLoadError error={visit.error} retrying={visit.isFetching} onRetry={() => void visit.refetch()} />
      ) : (
        <FormSkeleton />
      )}
    </AdminFrame>
  )
}

const SUMMARY_ID = 'tau-chuyen-tong-loi'
const SCHEDULE_HINT_ID = 'tau-chuyen-lich-goi-y'

const FIELD_IDS: Record<VisitField, string> = {
  vessel_name: 'tau-chuyen-ten-tau',
  voyage_no: 'tau-chuyen-so-chuyen',
  line: 'tau-chuyen-hang-tau',
  berth: 'tau-chuyen-ben',
  eta: 'tau-chuyen-eta',
  etb: 'tau-chuyen-etb',
  etd: 'tau-chuyen-etd',
  cutoff: 'tau-chuyen-cut-off',
}

const LABEL_KEYS = {
  vessel_name: 'vesselVisits.form.vesselName',
  voyage_no: 'vesselVisits.form.voyageNo',
  line: 'vesselVisits.form.line',
  berth: 'vesselVisits.form.berth',
  eta: 'vesselVisits.form.eta',
  etb: 'vesselVisits.form.etb',
  etd: 'vesselVisits.form.etd',
  cutoff: 'vesselVisits.form.cutoff',
} as const satisfies Record<VisitField, string>

const REQUIRED_KEYS = {
  vessel_name: 'vesselVisits.form.errors.vesselNameRequired',
  voyage_no: 'vesselVisits.form.errors.voyageNoRequired',
  line: 'vesselVisits.form.errors.lineRequired',
  berth: 'vesselVisits.form.errors.berthRequired',
  eta: 'vesselVisits.form.errors.etaRequired',
  etb: 'vesselVisits.form.errors.etbRequired',
  etd: 'vesselVisits.form.errors.etdRequired',
  cutoff: 'vesselVisits.form.errors.cutoffRequired',
} as const satisfies Record<VisitField, string>

const MOMENT_HINT_KEYS = {
  eta: 'vesselVisits.form.etaHint',
  etb: 'vesselVisits.form.etbHint',
  etd: 'vesselVisits.form.etdHint',
  cutoff: 'vesselVisits.form.cutoffHint',
} as const satisfies Record<MomentField, string>

type FieldErrors = Partial<Record<VisitField, string>>

/** Lỗi không thuộc ô nào (409, mạng, máy chủ): câu hiện ở dòng tổng, không có link. */
interface FormError {
  message: string
  /** STALE_VERSION: kèm nút "Tải lại". */
  reload: boolean
}

type VesselVisitFormProps =
  | { mode: 'create' }
  | {
      mode: 'edit'
      visit: VesselVisitOut
      /** Nạp lại chuyến (nút "Tải lại"); xong thì màn dựng lại form với giá trị mới. Lỗi thì ném. */
      onReload: () => Promise<unknown>
      /** Form vừa dựng lại sau "Tải lại": focus vào ô đầu. */
      focusOnMount: boolean
    }

function VesselVisitForm(props: VesselVisitFormProps) {
  const { mode } = props
  const visit = props.mode === 'edit' ? props.visit : null
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()
  const toast = useToast()

  const [values, setValues] = useState<VisitFormValues>(() => (visit ? valuesOf(visit) : EMPTY_VALUES))
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [formError, setFormError] = useState<FormError | null>(null)
  // Tăng mỗi lần gửi bị lỗi để focus lại dòng tổng, kể cả khi nội dung lỗi không đổi.
  const [failedSubmits, setFailedSubmits] = useState(0)
  const [reloading, setReloading] = useState(false)

  const summaryRef = useRef<HTMLDivElement>(null)
  const controls = useRef<Partial<Record<VisitField, HTMLInputElement | HTMLSelectElement | null>>>({})

  useEffect(() => {
    if (failedSubmits > 0) summaryRef.current?.focus()
  }, [failedSubmits])

  // Form vừa dựng lại sau "Tải lại": nút vừa bấm đã mất, focus vào ô đầu. Chỉ đọc một lần lúc dựng.
  const mountFocus = useRef(props.mode === 'edit' && props.focusOnMount)
  useEffect(() => {
    if (mountFocus.current) controls.current.vessel_name?.focus()
  }, [])

  function messageFor(field: VisitField, problem: FieldProblem): string {
    switch (problem.kind) {
      case 'required':
        return t(REQUIRED_KEYS[field])
      case 'tooLong':
        return t('vesselVisits.form.errors.tooLong', { max: problem.max })
      case 'invalidCharacter':
        return t('vesselVisits.form.errors.invalidCharacter')
      case 'voyageNoInvalid':
        return t('vesselVisits.form.errors.voyageNoInvalid', { max: VOYAGE_NO_MAX_LENGTH })
      case 'momentInvalid':
        return t('vesselVisits.form.errors.momentInvalid')
      case 'etbBeforeEta':
        return t('vesselVisits.form.errors.etbBeforeEta')
      case 'etdBeforeEtb':
        return t('vesselVisits.form.errors.etdBeforeEtb')
      case 'cutoffNotBeforeEtb':
        return t('vesselVisits.form.errors.cutoffNotBeforeEtb')
    }
  }

  function check(fields: readonly VisitField[]): FieldErrors {
    const problems = checkValues(values, fields, visit)
    const errors: FieldErrors = {}
    for (const field of fields) {
      const problem = problems[field]
      if (problem) errors[field] = messageFor(field, problem)
    }
    return errors
  }

  function showErrors(errors: FieldErrors, error: FormError | null) {
    setFieldErrors(errors)
    setFormError(error)
    setFailedSubmits((count) => count + 1)
  }

  const save = useMutation({
    mutationFn: (submitted: VisitFormValues) =>
      visit
        ? unwrap(
            updateVesselVisit({ path: { vessel_visit_id: visit.id }, body: updatePayload(visit, submitted) }),
          )
        : unwrap(createVesselVisit({ body: createPayload(submitted) })),
    gcTime: 0,
    onSuccess: async (saved) => {
      // D4 tải lại từ đầu (skeleton) để có dòng mới hay giá trị mới, kể cả khi D4 đã mở (người
      // dùng về D4 trong lúc máy chủ chưa trả lời).
      void queryClient.resetQueries({ queryKey: vesselVisitKeys.list })
      await navigate({ to: '/quan-tri/tau-chuyen' })
      const code = visitCode(saved)
      toast(
        mode === 'create' ? t('vesselVisits.toast.created', { code }) : t('vesselVisits.toast.updated', { code }),
      )
    },
    onError: async (error) => {
      const apiError = toApiError(error)
      // Phiên đã hết hoặc bị hủy: đăng nhập lại (hết phiên thì C2 kèm `next` và thông điệp).
      if (apiError.status === 401) {
        await navigate(loginTarget(router.state.location))
        return
      }
      // 422: lỗi theo ô của máy chủ (trùng tàu + số chuyến, sai định dạng, sai thứ tự). Trường
      // không có ô trên form thì câu của nó lên dòng tổng.
      const errors: FieldErrors = {}
      const other: string[] = []
      for (const [key, messages] of Object.entries(apiError.fields)) {
        if (isVisitField(key)) errors[key] = messages.join(' ')
        else other.push(...messages)
      }
      const hasFieldErrors = Object.keys(errors).length > 0
      const message = other.length > 0 ? other.join(' ') : hasFieldErrors ? null : apiError.message
      showErrors(errors, message === null ? null : { message, reload: apiError.code === ErrorCode.STALE_VERSION })
    },
  })

  const busy = save.isPending || reloading

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const errors = check(VISIT_FIELDS)
    if (Object.keys(errors).length > 0) {
      showErrors(errors, null)
      return
    }
    setFieldErrors({})
    setFormError(null)
    save.mutate(values)
  }

  function handleChange(field: VisitField, value: string) {
    // Giữ nguyên giá trị đã nhập; chỉ xóa lỗi của ô vừa sửa.
    setValues((current) => ({ ...current, [field]: value }))
    setFieldErrors((errors) => ({ ...errors, [field]: undefined }))
  }

  /** Kiểm khi rời ô: báo lỗi của ô đó, hoặc xóa lỗi cũ nếu đã đúng. Ô ngày giờ: kiểm lại cả các ô
   *  ngày giờ đã nhập, vì lỗi thứ tự nằm ở ô đứng sau (đổi ETA có thể sinh hay xóa lỗi ở ETB). */
  function handleBlur(field: VisitField) {
    const fields: VisitField[] = isMomentField(field)
      ? MOMENT_FIELDS.filter((other) => other === field || values[other] !== '')
      : [field]
    const errors = check(fields)
    setFieldErrors((current) => {
      const next = { ...current }
      for (const checked of fields) next[checked] = errors[checked]
      return next
    })
  }

  async function reload() {
    if (props.mode !== 'edit') return
    setReloading(true)
    try {
      await props.onReload()
    } catch (error) {
      showErrors({}, { message: toApiError(error).message, reload: true })
    } finally {
      setReloading(false)
    }
  }

  const errorFields = VISIT_FIELDS.filter((field) => fieldErrors[field])
  const showSummary = formError !== null || errorFields.length > 0
  const describedBy = formError ? SUMMARY_ID : undefined
  const heading = mode === 'create' ? t('vesselVisits.form.createHeading') : t('vesselVisits.form.editHeading')

  /** Thuộc tính chung của một ô (trừ `ref`: ref gắn thẳng trong JSX của từng ô). */
  function bind(field: VisitField) {
    return {
      id: FIELD_IDS[field],
      name: field,
      label: t(LABEL_KEYS[field]),
      required: true,
      value: values[field],
      error: fieldErrors[field],
      describedBy,
      onBlur: () => handleBlur(field),
    }
  }

  /** Ô chữ được lưu chữ hoa (tên tàu, số chuyến): gợi ý luật; khi ô đang lỗi thì dòng lỗi đã nêu
   *  luật, chỉ còn câu viết hoa. */
  function upperHint(field: 'vessel_name' | 'voyage_no', rule: string): ReactNode {
    const uppercase = t('vesselVisits.form.uppercase')
    return fieldErrors[field] ? uppercase : `${rule} ${uppercase}`
  }

  return (
    <form
      noValidate
      aria-label={heading}
      onSubmit={handleSubmit}
      className="flex w-full max-w-xl flex-col gap-6 rounded-xl bg-panel p-4 sm:p-6"
    >
      {showSummary && (
        <div
          ref={summaryRef}
          id={SUMMARY_ID}
          role="alert"
          tabIndex={-1}
          className="flex flex-col items-start gap-3 rounded-sm focus-visible:outline-offset-4"
        >
          <div className="flex items-start gap-2 text-base leading-normal font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
            <div className="flex min-w-0 flex-col gap-1">
              {formError && <p className="break-words">{formError.message}</p>}
              {errorFields.length > 0 && (
                <p>
                  {mode === 'create' ? t('vesselVisits.form.summaryCreate') : t('vesselVisits.form.summaryUpdate')}{' '}
                  {errorFields.map((field, index) => (
                    <Fragment key={field}>
                      {index > 0 && ', '}
                      <a
                        href={`#${FIELD_IDS[field]}`}
                        onClick={(event) => {
                          // Không đổi hash của URL (router); chỉ đưa focus tới ô lỗi.
                          event.preventDefault()
                          controls.current[field]?.focus()
                        }}
                        className="rounded-sm underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
                      >
                        {t(LABEL_KEYS[field])}
                      </a>
                    </Fragment>
                  ))}
                  .
                </p>
              )}
            </div>
          </div>
          {formError?.reload && (
            <Button
              // Nút trong form mặc định là nút gửi: "Tải lại" chỉ nạp lại, không gửi form.
              type="button"
              variant="secondary"
              className="min-w-40"
              pending={reloading}
              onClick={() => void reload()}
            >
              {reloading ? t('vesselVisits.form.reloading') : t('vesselVisits.form.reload')}
            </Button>
          )}
        </div>
      )}

      <div className="flex flex-col gap-6">
        <InputField
          {...bind('vessel_name')}
          ref={(element) => {
            controls.current.vessel_name = element
          }}
          autoComplete="off"
          placeholder={t('vesselVisits.form.vesselNamePlaceholder')}
          onChange={(event) => handleChange('vessel_name', event.target.value)}
          hint={upperHint('vessel_name', t('vesselVisits.form.maxLength', { max: VESSEL_NAME_MAX_LENGTH }))}
          autoCapitalize="characters"
          spellCheck={false}
        />
        <InputField
          {...bind('voyage_no')}
          ref={(element) => {
            controls.current.voyage_no = element
          }}
          autoComplete="off"
          placeholder={t('vesselVisits.form.voyageNoPlaceholder')}
          onChange={(event) => handleChange('voyage_no', event.target.value)}
          hint={upperHint('voyage_no', t('vesselVisits.form.voyageNoHint', { max: VOYAGE_NO_MAX_LENGTH }))}
          // Số chuyến là mã định danh: chữ mono, không sửa chính tả.
          autoCapitalize="characters"
          autoCorrect="off"
          spellCheck={false}
          inputClassName="font-mono"
        />
        <InputField
          {...bind('line')}
          ref={(element) => {
            controls.current.line = element
          }}
          autoComplete="off"
          placeholder={t('vesselVisits.form.linePlaceholder')}
          onChange={(event) => handleChange('line', event.target.value)}
          hint={fieldErrors.line ? undefined : t('vesselVisits.form.maxLength', { max: LINE_MAX_LENGTH })}
        />
        <SelectField
          {...bind('berth')}
          ref={(element) => {
            controls.current.berth = element
          }}
          onChange={(event) => handleChange('berth', event.target.value)}
          hint={t('vesselVisits.form.berthHint')}
        >
          <option value="" disabled>
            {t('vesselVisits.form.berthPlaceholder')}
          </option>
          {BERTHS.map((berth) => (
            <option key={berth} value={String(berth)}>
              {t('vesselVisits.berth', { berth })}
            </option>
          ))}
        </SelectField>

        {/* Lịch tàu: bốn ô ngày giờ theo giờ Việt Nam; tên nhóm và câu múi giờ đọc kèm khi vào
            nhóm. */}
        <fieldset aria-describedby={SCHEDULE_HINT_ID} className="min-w-0">
          <legend className="body font-medium text-ink">{t('vesselVisits.form.schedule')}</legend>
          <p id={SCHEDULE_HINT_ID} className="body-sm mt-1 text-pretty text-slate">
            {t('vesselVisits.form.scheduleHint')}
          </p>
          <div className="mt-6 flex flex-col gap-6">
            {MOMENT_FIELDS.map((field) => (
              <InputField
                key={field}
                {...bind(field)}
                ref={(element) => {
                  controls.current[field] = element
                }}
                type="datetime-local"
                onChange={(event) => handleChange(field, event.target.value)}
                hint={t(MOMENT_HINT_KEYS[field])}
                inputClassName="tabular-nums"
              />
            ))}
          </div>
        </fieldset>
      </div>

      <div className="flex flex-wrap gap-3">
        <Button type="submit" className={mode === 'create' ? 'min-w-52' : 'min-w-48'} pending={save.isPending}>
          {mode === 'create'
            ? save.isPending
              ? t('vesselVisits.form.submittingCreate')
              : t('vesselVisits.form.submitCreate')
            : save.isPending
              ? t('vesselVisits.form.submittingUpdate')
              : t('vesselVisits.form.submitUpdate')}
        </Button>
        <Button
          // Nút trong form mặc định là nút gửi: "Hủy" không được gửi form.
          type="button"
          variant="secondary"
          // Đang gửi: không rời trang giữa chừng (máy chủ có thể vừa lưu xong).
          aria-disabled={busy || undefined}
          onClick={() => void navigate({ to: '/quan-tri/tau-chuyen' })}
        >
          {t('vesselVisits.form.cancel')}
        </Button>
      </div>
    </form>
  )
}

/** Không có chuyến mang id này (gõ tay đường dẫn): báo và link về D4. */
function VesselVisitNotFound() {
  const { t } = useTranslation()

  return (
    <div role="status" className="flex w-full max-w-xl flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <p className="body text-pretty text-ink">{t('vesselVisits.form.notFound')}</p>
      <Button asChild variant="secondary">
        <Link to="/quan-tri/tau-chuyen">{t('vesselVisits.form.backToList')}</Link>
      </Button>
    </div>
  )
}

/** Chuyến đã hủy: chỉ đọc, báo không sửa được và link về D4. */
function VesselVisitCancelledNotice({ visit }: { visit: VesselVisitOut }) {
  const { t } = useTranslation()

  return (
    <div
      role="status"
      data-slot="vessel-visit-cancelled-notice"
      className="flex w-full max-w-xl flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6"
    >
      <p className="body text-pretty text-ink">{t('vesselVisits.form.cancelledReadOnly', { code: visitCode(visit) })}</p>
      <Button asChild variant="secondary">
        <Link to="/quan-tri/tau-chuyen">{t('vesselVisits.form.backToList')}</Link>
      </Button>
    </div>
  )
}

/** Đang tải: khung form đúng hình (nhãn, ô, nút) nền mist, kèm chữ trạng thái. */
function FormSkeleton() {
  const { t } = useTranslation()

  return (
    <div aria-busy="true" className="flex w-full max-w-xl flex-col gap-6 rounded-xl bg-panel p-4 sm:p-6">
      <p role="status" className="label text-muted-foreground">
        {t('vesselVisits.form.loading')}
      </p>
      {Array.from({ length: 4 }, (_, index) => (
        <div key={index} aria-hidden="true" className="flex flex-col gap-2">
          <span className="block h-3.5 w-28 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="block h-11 w-full rounded-md bg-mist motion-safe:animate-pulse" />
        </div>
      ))}
      <span aria-hidden="true" className="block h-11 w-48 rounded-md bg-mist motion-safe:animate-pulse" />
    </div>
  )
}

/** Không tải được danh sách chuyến: câu chung, câu của máy chủ, "Thử lại". */
function EditLoadError({ error, retrying, onRetry }: { error: unknown; retrying: boolean; onRetry: () => void }) {
  const { t } = useTranslation()
  const apiError = toApiError(error)

  return (
    <div role="alert" className="flex w-full max-w-xl flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('vesselVisits.form.loadError')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{apiError.message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('vesselVisits.retrying') : t('vesselVisits.retry')}
      </Button>
    </div>
  )
}
