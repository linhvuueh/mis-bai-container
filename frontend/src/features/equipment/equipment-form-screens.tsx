import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { Fragment, useEffect, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { createEquipment, listEquipment, updateEquipment, type EquipmentOut } from '@/client'
import { Button } from '@/components/ui/button'
import { InputField } from '@/components/ui/input-field'
import { SelectField } from '@/components/ui/select-field'
import { useToast } from '@/components/ui/toast'
import { AdminFrame } from '@/features/admin/admin-frame'
import { equipmentKeys } from '@/features/equipment/queries'
import {
  checkValues,
  CODE_MAX_LENGTH,
  CODE_MIN_LENGTH,
  createPayload,
  EMPTY_VALUES,
  EQUIPMENT_TYPES,
  updatePayload,
  type EquipmentField,
  type EquipmentFormValues,
  type FieldProblem,
} from '@/features/equipment/rules'
import { unwrap } from '@/lib/api'
import { ErrorCode, toApiError } from '@/lib/errors'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

// Trang thêm (/quan-tri/thiet-bi/them) và trang sửa (/quan-tri/thiet-bi/<mã>) của D10 (FR-03),
// trong trang Quản trị (subnav "Thiết bị" đang chọn). Bề mặt: Vận hành, máy tính · Núm 2/2/8 ·
// Theme: theo nút Sáng/Tối. Chỉ Điều độ/Quản trị (route kiểm `create_equipment`,
// `update_equipment`).
//
// Form một cột theo mẫu form tài khoản (src/features/accounts/account-form.tsx, UX-DR13): nhãn
// có "(bắt buộc)", placeholder "Ví dụ:", kiểm khi rời ô và khi gửi, cùng luật mã với máy chủ
// (rules.ts); lỗi ngay dưới ô; gửi lỗi thì focus vào dòng tổng ở đầu form (có link tới từng ô
// lỗi). Không có ô lý do.
// - Thêm: mã, loại (STS/RTG; không đổi được sau).
// - Sửa: mã sửa được; loại chỉ đọc. Gửi kèm `version`, mã mới chỉ khi mã đổi.
//
// Lỗi của máy chủ: 422 `fields.code` (mã trùng, kể cả khác hoa thường) hiện dưới ô mã; 409 và
// lỗi khác hiện nguyên câu của máy chủ ở đầu form; STALE_VERSION có "Tải lại" (bỏ thay đổi đang
// nhập). Lưu xong (máy chủ đã trả lời) mới về D10 và hiện toast.
//
// Không có API đọc một thiết bị: trang sửa đọc lại GET /api/equipment mỗi lần mở (không dùng
// bản cũ trong cache, để `version` gửi lên là bản vừa đọc) rồi lọc theo mã. Không có thiết bị
// mang mã đó (vừa đổi mã, gõ tay đường dẫn) thì báo không tìm thấy kèm link về D10.

export function CreateEquipmentScreen({ me }: { me: Me }) {
  const { t } = useTranslation()

  return (
    <AdminFrame me={me} heading={t('equipment.form.createHeading')}>
      <EquipmentForm mode="create" />
    </AdminFrame>
  )
}

export function EditEquipmentScreen({ me, code }: { me: Me; code: string }) {
  const { t } = useTranslation()
  const equipment = useQuery({
    queryKey: equipmentKeys.edit(code),
    queryFn: () => unwrap(listEquipment()),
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
  // dựng lại thì focus vào ô mã.
  const [reloads, setReloads] = useState(0)
  // Đã bấm "Tải lại": tải lại lỗi thì form vẫn hiện (lỗi nằm ở dòng tổng của form).
  const [reloadRequested, setReloadRequested] = useState(false)
  const ready =
    equipment.data !== undefined && equipment.isFetchedAfterMount && (equipment.isSuccess || reloadRequested)
  const item = equipment.data?.items.find((entry) => entry.code === code)

  return (
    <AdminFrame me={me} heading={t('equipment.form.editHeading', { code })}>
      {ready ? (
        item ? (
          <EquipmentForm
            key={reloads}
            mode="edit"
            equipment={item}
            focusOnMount={reloads > 0}
            onReload={async () => {
              setReloadRequested(true)
              await equipment.refetch({ throwOnError: true })
              setReloads((count) => count + 1)
            }}
          />
        ) : (
          <EquipmentNotFound code={code} />
        )
      ) : equipment.isError ? (
        <EditLoadError error={equipment.error} retrying={equipment.isFetching} onRetry={() => void equipment.refetch()} />
      ) : (
        <FormSkeleton />
      )}
    </AdminFrame>
  )
}

const SUMMARY_ID = 'thiet-bi-tong-loi'

const FIELD_IDS: Record<EquipmentField, string> = {
  code: 'thiet-bi-ma',
  type: 'thiet-bi-loai',
}

const LABEL_KEYS = {
  code: 'equipment.form.code',
  type: 'equipment.form.type',
} as const satisfies Record<EquipmentField, string>

type FieldErrors = Partial<Record<EquipmentField, string>>

/** Lỗi không thuộc ô nào (409, mạng, máy chủ): câu hiện ở dòng tổng, không có link. */
interface FormError {
  message: string
  /** STALE_VERSION: kèm nút "Tải lại". */
  reload: boolean
}

function isEquipmentField(key: string): key is EquipmentField {
  return Object.hasOwn(FIELD_IDS, key)
}

type EquipmentFormProps =
  | { mode: 'create' }
  | {
      mode: 'edit'
      equipment: EquipmentOut
      /** Nạp lại thiết bị (nút "Tải lại"); xong thì màn dựng lại form với giá trị mới. Lỗi thì ném. */
      onReload: () => Promise<unknown>
      /** Form vừa dựng lại sau "Tải lại": focus vào ô mã. */
      focusOnMount: boolean
    }

function EquipmentForm(props: EquipmentFormProps) {
  const { mode } = props
  const equipment = props.mode === 'edit' ? props.equipment : null
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()
  const toast = useToast()

  const [values, setValues] = useState<EquipmentFormValues>(() =>
    equipment ? { code: equipment.code, type: equipment.type } : EMPTY_VALUES,
  )
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [formError, setFormError] = useState<FormError | null>(null)
  // Tăng mỗi lần gửi bị lỗi để focus lại dòng tổng, kể cả khi nội dung lỗi không đổi.
  const [failedSubmits, setFailedSubmits] = useState(0)
  const [reloading, setReloading] = useState(false)

  const summaryRef = useRef<HTMLDivElement>(null)
  const controls = useRef<Partial<Record<EquipmentField, HTMLInputElement | HTMLSelectElement | null>>>({})

  // Sửa: loại chỉ đọc, chỉ ô mã được kiểm và nhận lỗi.
  const editableFields: readonly EquipmentField[] = mode === 'create' ? ['code', 'type'] : ['code']

  useEffect(() => {
    if (failedSubmits > 0) summaryRef.current?.focus()
  }, [failedSubmits])

  // Form vừa dựng lại sau "Tải lại": nút vừa bấm đã mất, focus vào ô mã. Chỉ đọc một lần lúc dựng.
  const mountFocus = useRef(props.mode === 'edit' && props.focusOnMount)
  useEffect(() => {
    if (mountFocus.current) controls.current.code?.focus()
  }, [])

  function messageFor(field: EquipmentField, problem: FieldProblem): string {
    if (field === 'type') return t('equipment.form.errors.typeRequired')
    return problem === 'required'
      ? t('equipment.form.errors.codeRequired')
      : t('equipment.form.errors.codeInvalid', { min: CODE_MIN_LENGTH, max: CODE_MAX_LENGTH })
  }

  function check(fields: readonly EquipmentField[]): FieldErrors {
    const problems = checkValues(values, fields)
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
    mutationFn: (submitted: EquipmentFormValues) =>
      equipment
        ? unwrap(updateEquipment({ path: { code: equipment.code }, body: updatePayload(equipment, submitted) }))
        : unwrap(createEquipment({ body: createPayload(submitted) })),
    gcTime: 0,
    onSuccess: async (saved) => {
      // D10 tải lại từ đầu (skeleton) để có dòng mới hay mã mới, kể cả khi D10 đã mở (người dùng
      // về D10 trong lúc máy chủ chưa trả lời).
      void queryClient.resetQueries({ queryKey: equipmentKeys.list })
      await navigate({ to: '/quan-tri/thiet-bi' })
      toast(
        mode === 'create'
          ? t('equipment.toast.created', { code: saved.code })
          : t('equipment.toast.updated', { code: saved.code }),
      )
    },
    onError: async (error) => {
      const apiError = toApiError(error)
      // Phiên đã hết hoặc bị hủy: đăng nhập lại (hết phiên thì C2 kèm `next` và thông điệp).
      if (apiError.status === 401) {
        await navigate(loginTarget(router.state.location))
        return
      }
      // 422: lỗi theo ô của máy chủ (mã trùng, sai định dạng). Trường không có ô sửa được trên
      // form thì câu của nó lên dòng tổng.
      const errors: FieldErrors = {}
      const other: string[] = []
      for (const [key, messages] of Object.entries(apiError.fields)) {
        if (isEquipmentField(key) && editableFields.includes(key)) errors[key] = messages.join(' ')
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
    const errors = check(editableFields)
    if (Object.keys(errors).length > 0) {
      showErrors(errors, null)
      return
    }
    setFieldErrors({})
    setFormError(null)
    save.mutate(values)
  }

  function handleChange(field: EquipmentField, value: string) {
    // Giữ nguyên giá trị đã nhập; chỉ xóa lỗi của ô vừa sửa.
    setValues((current) => ({ ...current, [field]: value }))
    setFieldErrors((errors) => ({ ...errors, [field]: undefined }))
  }

  /** Kiểm khi rời ô: báo lỗi của ô đó, hoặc xóa lỗi cũ nếu đã đúng. */
  function handleBlur(field: EquipmentField) {
    const error = check([field])[field]
    setFieldErrors((errors) => ({ ...errors, [field]: error }))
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

  const errorFields = editableFields.filter((field) => fieldErrors[field])
  const showSummary = formError !== null || errorFields.length > 0
  const describedBy = formError ? SUMMARY_ID : undefined
  const heading =
    mode === 'create'
      ? t('equipment.form.createHeading')
      : t('equipment.form.editHeading', { code: equipment?.code ?? '' })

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
                  {mode === 'create' ? t('equipment.form.summaryCreate') : t('equipment.form.summaryUpdate')}{' '}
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
              {reloading ? t('equipment.form.reloading') : t('equipment.form.reload')}
            </Button>
          )}
        </div>
      )}

      <div className="flex flex-col gap-6">
        <InputField
          ref={(element) => {
            controls.current.code = element
          }}
          id={FIELD_IDS.code}
          name="code"
          label={t(LABEL_KEYS.code)}
          required
          autoComplete="off"
          placeholder={t('equipment.form.codePlaceholder')}
          value={values.code}
          onChange={(event) => handleChange('code', event.target.value)}
          onBlur={() => handleBlur('code')}
          error={fieldErrors.code}
          describedBy={describedBy}
          // Luật hiện sẵn dưới ô; khi ô đang lỗi thì dòng lỗi đã nêu luật, chỉ còn câu viết hoa.
          hint={
            fieldErrors.code
              ? t('equipment.form.codeUppercase')
              : `${t('equipment.form.codeHint', { min: CODE_MIN_LENGTH, max: CODE_MAX_LENGTH })} ${t('equipment.form.codeUppercase')}`
          }
          // Mã định danh: chữ mono, không sửa chính tả.
          autoCapitalize="characters"
          autoCorrect="off"
          spellCheck={false}
          inputClassName="font-mono"
        />

        {equipment ? (
          <InputField
            id={FIELD_IDS.type}
            label={t(LABEL_KEYS.type)}
            value={t(`equipment.types.${equipment.type}`)}
            readOnly
            hint={t('equipment.form.typeReadOnly')}
          />
        ) : (
          <SelectField
            ref={(element) => {
              controls.current.type = element
            }}
            id={FIELD_IDS.type}
            name="type"
            label={t(LABEL_KEYS.type)}
            required
            value={values.type}
            onChange={(event) => handleChange('type', event.target.value)}
            onBlur={() => handleBlur('type')}
            error={fieldErrors.type}
            describedBy={describedBy}
            hint={t('equipment.form.typeHint')}
          >
            <option value="" disabled>
              {t('equipment.form.typePlaceholder')}
            </option>
            {EQUIPMENT_TYPES.map((type) => (
              <option key={type} value={type}>
                {t(`equipment.types.${type}`)}
              </option>
            ))}
          </SelectField>
        )}
      </div>

      <div className="flex flex-wrap gap-3">
        <Button type="submit" className={mode === 'create' ? 'min-w-56' : 'min-w-52'} pending={save.isPending}>
          {mode === 'create'
            ? save.isPending
              ? t('equipment.form.submittingCreate')
              : t('equipment.form.submitCreate')
            : save.isPending
              ? t('equipment.form.submittingUpdate')
              : t('equipment.form.submitUpdate')}
        </Button>
        <Button
          // Nút trong form mặc định là nút gửi: "Hủy" không được gửi form.
          type="button"
          variant="secondary"
          // Đang gửi: không rời trang giữa chừng (máy chủ có thể vừa lưu xong).
          aria-disabled={busy || undefined}
          onClick={() => void navigate({ to: '/quan-tri/thiet-bi' })}
        >
          {t('equipment.form.cancel')}
        </Button>
      </div>
    </form>
  )
}

/** Không có thiết bị mang mã này (vừa đổi mã, gõ tay đường dẫn): báo và link về D10. */
export function EquipmentNotFound({ code }: { code: string }) {
  const { t } = useTranslation()

  return (
    <div role="status" className="flex w-full max-w-xl flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <p className="body text-pretty text-ink">{t('equipment.form.notFound', { code })}</p>
      <Button asChild variant="secondary">
        <Link to="/quan-tri/thiet-bi">{t('equipment.form.backToList')}</Link>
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
        {t('equipment.form.loading')}
      </p>
      {Array.from({ length: 2 }, (_, index) => (
        <div key={index} aria-hidden="true" className="flex flex-col gap-2">
          <span className="block h-3.5 w-28 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="block h-11 w-full rounded-md bg-mist motion-safe:animate-pulse" />
        </div>
      ))}
      <span aria-hidden="true" className="block h-11 w-52 rounded-md bg-mist motion-safe:animate-pulse" />
    </div>
  )
}

/** Không tải được danh sách thiết bị: câu chung, câu của máy chủ, "Thử lại". */
function EditLoadError({ error, retrying, onRetry }: { error: unknown; retrying: boolean; onRetry: () => void }) {
  const { t } = useTranslation()
  const apiError = toApiError(error)

  return (
    <div role="alert" className="flex w-full max-w-xl flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('equipment.form.loadError')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{apiError.message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('equipment.retrying') : t('equipment.retry')}
      </Button>
    </div>
  )
}
