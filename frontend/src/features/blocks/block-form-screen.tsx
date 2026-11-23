import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { Fragment, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { listBlocks, updateBlockLayout, type BlockOut } from '@/client'
import { Button } from '@/components/ui/button'
import { InputField } from '@/components/ui/input-field'
import { SelectField } from '@/components/ui/select-field'
import { useToast } from '@/components/ui/toast'
import { DIRECTIONS, SPECIAL_ZONES } from '@/features/blocks/labels'
import { blockKeys } from '@/features/blocks/queries'
import {
  BLOCK_FIELDS,
  checkValues,
  maxReeferPlugs,
  updatePayload,
  valuesOf,
  type BlockField,
  type BlockFormValues,
  type FieldProblem,
} from '@/features/blocks/rules'
import { AdminFrame } from '@/features/admin/admin-frame'
import { unwrap } from '@/lib/api'
import { ErrorCode, toApiError } from '@/lib/errors'
import { formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

// Trang sửa bố cục một block của D9 (/quan-tri/cau-hinh-bai/<mã>, FR-02), trong trang Quản trị
// (subnav "Cấu hình bãi" đang chọn). Bề mặt: Vận hành, máy tính · Núm 2/2/8 · Theme: theo nút
// Sáng/Tối. Chỉ Điều độ/Quản trị (route kiểm `update_block_layout`).
//
// Không có API đọc một block: mỗi lần mở trang đọc lại GET /api/blocks (không dùng bản cũ trong
// cache, để `layout_version` gửi lên là bản vừa đọc) rồi lọc theo mã. Bãi chưa có block đó thì
// báo không tìm thấy kèm link về D9.
//
// Form một cột theo mẫu form tài khoản (src/features/accounts/account-form.tsx, UX-DR13): mã
// block chỉ đọc; row, bay, tier, giới hạn tier, hướng hàng, khu đặc biệt, số ổ cắm reefer.
// Không có ô lý do. Kiểm khi rời ô và khi gửi, cùng luật với máy chủ (rules.ts); lỗi ngay dưới
// ô, gửi lỗi thì focus vào dòng tổng ở đầu form (có link tới từng ô lỗi). Khu đặc biệt khác
// Reefer: ô số ổ cắm reefer tự về 0 và `aria-disabled` kèm lý do; đổi lại Reefer thì trả giá
// trị đang có trước đó. Gửi `layout_version` kèm các trường đã đổi.
//
// Lỗi của máy chủ: 422 `fields` hiện đúng ô; 409 (STALE_VERSION, và từ story 2.5 khi bố cục mới
// vi phạm claim đang có) hiện nguyên câu của máy chủ ở đầu form; STALE_VERSION có "Tải lại" (bỏ
// thay đổi đang nhập). Lưu xong (máy chủ đã trả lời) mới về D9 và hiện toast.

export function EditBlockScreen({ me, code }: { me: Me; code: string }) {
  const { t } = useTranslation()
  const blocks = useQuery({
    queryKey: blockKeys.edit(code),
    queryFn: () => unwrap(listBlocks()),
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
  // dựng lại thì focus vào ô sửa được đầu tiên.
  const [reloads, setReloads] = useState(0)
  // Đã bấm "Tải lại": tải lại lỗi thì form vẫn hiện (lỗi nằm ở dòng tổng của form).
  const [reloadRequested, setReloadRequested] = useState(false)
  const ready = blocks.data !== undefined && blocks.isFetchedAfterMount && (blocks.isSuccess || reloadRequested)
  const block = blocks.data?.items.find((item) => item.code === code)

  return (
    <AdminFrame me={me} heading={t('blocks.form.heading', { code })}>
      {ready ? (
        block ? (
          <BlockForm
            key={reloads}
            block={block}
            focusOnMount={reloads > 0}
            onReload={async () => {
              setReloadRequested(true)
              await blocks.refetch({ throwOnError: true })
              setReloads((count) => count + 1)
            }}
          />
        ) : (
          <BlockNotFound code={code} />
        )
      ) : blocks.isError ? (
        <EditLoadError error={blocks.error} retrying={blocks.isFetching} onRetry={() => void blocks.refetch()} />
      ) : (
        <FormSkeleton />
      )}
    </AdminFrame>
  )
}

const SUMMARY_ID = 'block-tong-loi'

const FIELD_IDS: Record<BlockField, string> = {
  rows: 'block-so-row',
  bays: 'block-so-bay',
  tiers: 'block-so-tier',
  tier_limit: 'block-gioi-han-tier',
  direction: 'block-huong-hang',
  special_zone: 'block-khu-dac-biet',
  reefer_plugs: 'block-so-o-reefer',
}

const LABEL_KEYS = {
  rows: 'blocks.form.rows',
  bays: 'blocks.form.bays',
  tiers: 'blocks.form.tiers',
  tier_limit: 'blocks.form.tierLimit',
  direction: 'blocks.form.direction',
  special_zone: 'blocks.form.specialZone',
  reefer_plugs: 'blocks.form.reeferPlugs',
} as const satisfies Record<BlockField, string>

type NumberField = Exclude<BlockField, 'direction' | 'special_zone'>

const PLACEHOLDER_KEYS = {
  rows: 'blocks.form.placeholders.rows',
  bays: 'blocks.form.placeholders.bays',
  tiers: 'blocks.form.placeholders.tiers',
  tier_limit: 'blocks.form.placeholders.tierLimit',
  reefer_plugs: 'blocks.form.placeholders.reeferPlugs',
} as const satisfies Record<NumberField, string>

const REQUIRED_KEYS = {
  rows: 'blocks.form.errors.rowsRequired',
  bays: 'blocks.form.errors.baysRequired',
  tiers: 'blocks.form.errors.tiersRequired',
  tier_limit: 'blocks.form.errors.tierLimitRequired',
  reefer_plugs: 'blocks.form.errors.reeferPlugsRequired',
} as const satisfies Record<NumberField, string>

/** Ô phụ thuộc ô khác: rời ô này thì kiểm lại các ô phụ thuộc đang báo lỗi (lỗi cũ có thể đã
 *  hết, hoặc cận trong câu lỗi đã đổi). */
const DEPENDENTS: Partial<Record<BlockField, readonly BlockField[]>> = {
  rows: ['reefer_plugs'],
  bays: ['reefer_plugs'],
  tiers: ['tier_limit', 'reefer_plugs'],
  tier_limit: ['reefer_plugs'],
}

type FieldErrors = Partial<Record<BlockField, string>>

/** Lỗi không thuộc ô nào (409, mạng, máy chủ): câu hiện ở dòng tổng, không có link. */
interface FormError {
  message: string
  /** STALE_VERSION: kèm nút "Tải lại". */
  reload: boolean
}

function isBlockField(key: string): key is BlockField {
  return Object.hasOwn(FIELD_IDS, key)
}

function isNumberField(field: BlockField): field is NumberField {
  return Object.hasOwn(REQUIRED_KEYS, field)
}

interface BlockFormProps {
  block: BlockOut
  /** Nạp lại block (nút "Tải lại"); xong thì màn dựng lại form với giá trị mới. Lỗi thì ném. */
  onReload: () => Promise<unknown>
  /** Form vừa dựng lại sau "Tải lại": focus vào ô sửa được đầu tiên. */
  focusOnMount: boolean
}

function BlockForm({ block, onReload, focusOnMount }: BlockFormProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()
  const toast = useToast()

  const [values, setValues] = useState<BlockFormValues>(() => valuesOf(block))
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [formError, setFormError] = useState<FormError | null>(null)
  // Tăng mỗi lần gửi bị lỗi để focus lại dòng tổng, kể cả khi nội dung lỗi không đổi.
  const [failedSubmits, setFailedSubmits] = useState(0)
  const [reloading, setReloading] = useState(false)
  // Số ổ cắm reefer đang có lúc đổi khu đặc biệt khỏi Reefer: đổi lại Reefer thì trả về.
  const stashedPlugs = useRef<string | null>(null)

  const summaryRef = useRef<HTMLDivElement>(null)
  const controls = useRef<Partial<Record<BlockField, HTMLInputElement | HTMLSelectElement | null>>>({})

  const isReefer = values.special_zone === 'REEFER'

  useEffect(() => {
    if (failedSubmits > 0) summaryRef.current?.focus()
  }, [failedSubmits])

  // Form vừa dựng lại sau "Tải lại": nút vừa bấm đã mất, focus vào ô sửa được đầu tiên. Chỉ đọc
  // một lần lúc dựng.
  const mountFocus = useRef(focusOnMount)
  useEffect(() => {
    if (mountFocus.current) controls.current[BLOCK_FIELDS[0]]?.focus()
  }, [])

  function messageFor(field: BlockField, problem: FieldProblem): string {
    switch (problem.kind) {
      case 'required':
        return isNumberField(field) ? t(REQUIRED_KEYS[field]) : t('blocks.form.errors.notInList')
      case 'notInteger':
        return t('blocks.form.errors.notInteger')
      case 'notInList':
        return t('blocks.form.errors.notInList')
      case 'dimensionRange':
        return t('blocks.form.errors.dimensionRange')
      case 'tierLimitRange':
        return t('blocks.form.errors.tierLimitRange', { tiers: problem.tiers })
      case 'reeferPlugsNegative':
        return t('blocks.form.errors.reeferPlugsNegative')
      case 'reeferPlugsRange':
        return t('blocks.form.errors.reeferPlugsRange', { max: formatInteger(problem.max) })
      case 'reeferPlugsNotReefer':
        return t('blocks.form.errors.reeferPlugsNotReefer')
    }
  }

  /** Lỗi của các ô `fields` theo giá trị `current`. */
  function check(fields: readonly BlockField[], current: BlockFormValues = values): FieldErrors {
    const problems = checkValues(current)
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
    mutationFn: (submitted: BlockFormValues) =>
      unwrap(updateBlockLayout({ path: { code: block.code }, body: updatePayload(block, submitted) })),
    gcTime: 0,
    onSuccess: async (updated) => {
      // D9 tải lại từ đầu (skeleton) để có giá trị mới, kể cả khi D9 đã mở (người dùng về D9
      // trong lúc máy chủ chưa trả lời).
      void queryClient.resetQueries({ queryKey: blockKeys.list })
      await navigate({ to: '/quan-tri/cau-hinh-bai' })
      toast(t('blocks.toast.saved', { code: updated.code }))
    },
    onError: async (error) => {
      const apiError = toApiError(error)
      // Phiên đã hết hoặc bị hủy: đăng nhập lại (hết phiên thì C2 kèm `next` và thông điệp).
      if (apiError.status === 401) {
        await navigate(loginTarget(router.state.location))
        return
      }
      // 422: lỗi theo ô của máy chủ. Trường không có ô trên form thì câu của nó lên dòng tổng.
      const errors: FieldErrors = {}
      const other: string[] = []
      for (const [key, messages] of Object.entries(apiError.fields)) {
        if (isBlockField(key)) errors[key] = messages.join(' ')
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
    const errors = check(BLOCK_FIELDS)
    if (Object.keys(errors).length > 0) {
      showErrors(errors, null)
      return
    }
    setFieldErrors({})
    setFormError(null)
    save.mutate(values)
  }

  function handleChange(field: BlockField, value: string) {
    if (field === 'reefer_plugs' && !isReefer) return
    const next: BlockFormValues = { ...values, [field]: value }
    const cleared: BlockField[] = [field]
    if (field === 'special_zone') {
      if (value !== 'REEFER' && values.special_zone === 'REEFER') {
        // Rời khu Reefer: số ổ về 0 (máy chủ chỉ nhận 0 ngoài khu Reefer).
        stashedPlugs.current = values.reefer_plugs
        next.reefer_plugs = '0'
        cleared.push('reefer_plugs')
      } else if (value === 'REEFER' && values.special_zone !== 'REEFER' && stashedPlugs.current !== null) {
        next.reefer_plugs = stashedPlugs.current
        stashedPlugs.current = null
        cleared.push('reefer_plugs')
      }
    }
    setValues(next)
    // Giữ nguyên giá trị đã nhập; chỉ xóa lỗi của ô vừa sửa (và của ô số ổ khi nó đổi theo).
    setFieldErrors((errors) => {
      const rest = { ...errors }
      for (const key of cleared) delete rest[key]
      return rest
    })
  }

  /** Kiểm khi rời ô: báo lỗi của ô đó (hoặc xóa lỗi cũ), và kiểm lại các ô phụ thuộc đang lỗi. */
  function handleBlur(field: BlockField) {
    const fresh = check([field, ...(DEPENDENTS[field] ?? [])])
    setFieldErrors((errors) => {
      const next: FieldErrors = { ...errors, [field]: fresh[field] }
      for (const dependent of DEPENDENTS[field] ?? []) {
        if (errors[dependent]) next[dependent] = fresh[dependent]
      }
      return next
    })
  }

  async function reload() {
    setReloading(true)
    try {
      await onReload()
    } catch (error) {
      showErrors({}, { message: toApiError(error).message, reload: true })
    } finally {
      setReloading(false)
    }
  }

  const errorFields = BLOCK_FIELDS.filter((field) => fieldErrors[field])
  const showSummary = formError !== null || errorFields.length > 0
  const describedBy = formError ? SUMMARY_ID : undefined
  const heading = t('blocks.form.heading', { code: block.code })

  function renderNumber(field: NumberField): ReactNode {
    const error = fieldErrors[field]
    const blocked = field === 'reefer_plugs' && !isReefer
    let hint: ReactNode
    if (blocked) {
      hint = t('blocks.form.reeferOnly')
    } else if (!error) {
      // Luật hiện sẵn dưới ô; khi ô đang lỗi thì dòng lỗi đã nêu luật, không lặp lại.
      if (field === 'tier_limit') hint = t('blocks.form.tierLimitHint')
      else if (field === 'reefer_plugs') {
        const max = maxReeferPlugs(values)
        hint = max === null ? t('blocks.form.reeferPlugsHintNoMax') : t('blocks.form.reeferPlugsHint', { max: formatInteger(max) })
      } else hint = t('blocks.form.dimensionHint')
    }
    return (
      <InputField
        key={field}
        ref={(element) => {
          controls.current[field] = element
        }}
        id={FIELD_IDS[field]}
        name={field}
        label={t(LABEL_KEYS[field])}
        required
        inputMode="numeric"
        autoComplete="off"
        placeholder={t(PLACEHOLDER_KEYS[field])}
        value={values[field]}
        onChange={(event) => handleChange(field, event.target.value)}
        onBlur={() => handleBlur(field)}
        // Khu khác Reefer: số ổ cố định 0, ô vẫn nhận focus để đọc lý do.
        readOnly={blocked || undefined}
        aria-disabled={blocked || undefined}
        error={error}
        describedBy={describedBy}
        hint={hint}
        inputClassName="tabular-nums"
      />
    )
  }

  function renderSelect(field: 'direction' | 'special_zone'): ReactNode {
    const options =
      field === 'direction'
        ? DIRECTIONS.map((value) => ({ value, label: t(`blocks.directions.${value}`) }))
        : SPECIAL_ZONES.map((value) => ({ value, label: t(`blocks.zones.${value}`) }))
    return (
      <SelectField
        key={field}
        ref={(element) => {
          controls.current[field] = element
        }}
        id={FIELD_IDS[field]}
        name={field}
        label={t(LABEL_KEYS[field])}
        required
        value={values[field]}
        onChange={(event) => handleChange(field, event.target.value)}
        onBlur={() => handleBlur(field)}
        error={fieldErrors[field]}
        describedBy={describedBy}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </SelectField>
    )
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
                  {t('blocks.form.summary')}{' '}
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
              type="button"
              variant="secondary"
              className="min-w-40"
              pending={reloading}
              onClick={() => void reload()}
            >
              {reloading ? t('blocks.form.reloading') : t('blocks.form.reload')}
            </Button>
          )}
        </div>
      )}

      <div className="flex flex-col gap-6">
        <InputField
          id="block-ma"
          label={t('blocks.form.code')}
          value={block.code}
          readOnly
          inputClassName="font-mono"
          hint={t('blocks.form.codeReadOnly')}
        />
        {renderNumber('rows')}
        {renderNumber('bays')}
        {renderNumber('tiers')}
        {renderNumber('tier_limit')}
        {renderSelect('direction')}
        {renderSelect('special_zone')}
        {renderNumber('reefer_plugs')}
      </div>

      <div className="flex flex-wrap gap-3">
        <Button type="submit" className="min-w-64" pending={save.isPending}>
          {save.isPending ? t('blocks.form.submitting') : t('blocks.form.submit')}
        </Button>
        <Button
          // `type="button"`: nút trong form mặc định là nút gửi; "Hủy" không được gửi form.
          type="button"
          variant="secondary"
          // Đang gửi: không rời trang giữa chừng (máy chủ có thể vừa lưu xong).
          aria-disabled={busy || undefined}
          onClick={() => void navigate({ to: '/quan-tri/cau-hinh-bai' })}
        >
          {t('blocks.form.cancel')}
        </Button>
      </div>
    </form>
  )
}

/** Bãi chưa có block mang mã này (chưa nạp cấu hình mặc định): báo và link về D9. */
function BlockNotFound({ code }: { code: string }) {
  const { t } = useTranslation()

  return (
    <div role="status" className="flex w-full max-w-xl flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <p className="body text-pretty text-ink">{t('blocks.form.notFound', { code })}</p>
      <Button asChild variant="secondary">
        <Link to="/quan-tri/cau-hinh-bai">{t('blocks.form.backToList')}</Link>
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
        {t('blocks.form.loading')}
      </p>
      {Array.from({ length: 4 }, (_, index) => (
        <div key={index} aria-hidden="true" className="flex flex-col gap-2">
          <span className="block h-3.5 w-28 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="block h-11 w-full rounded-md bg-mist motion-safe:animate-pulse" />
        </div>
      ))}
      <span aria-hidden="true" className="block h-11 w-64 rounded-md bg-mist motion-safe:animate-pulse" />
    </div>
  )
}

/** Không tải được danh sách block: câu chung, câu của máy chủ, "Thử lại". */
function EditLoadError({ error, retrying, onRetry }: { error: unknown; retrying: boolean; onRetry: () => void }) {
  const { t } = useTranslation()
  const apiError = toApiError(error)

  return (
    <div role="alert" className="flex w-full max-w-xl flex-col items-start gap-3 rounded-xl bg-panel p-4 sm:p-6">
      <div className="flex flex-col gap-1">
        <p className="body flex items-start gap-2 font-medium text-destructive">
          <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
          <span>{t('blocks.form.loadError')}</span>
        </p>
        <p className="body-sm text-pretty text-slate">{apiError.message}</p>
      </div>
      <Button variant="secondary" pending={retrying} onClick={onRetry}>
        {retrying ? t('blocks.retrying') : t('blocks.retry')}
      </Button>
    </div>
  )
}
