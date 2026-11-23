import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { Fragment, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { createAccount, updateAccount, type AccountOut, type Role } from '@/client'
import { Button } from '@/components/ui/button'
import { InputField } from '@/components/ui/input-field'
import { SelectField } from '@/components/ui/select-field'
import { useToast } from '@/components/ui/toast'
import { handOverCreatedAccount } from '@/features/accounts/created-account'
import { accountKeys } from '@/features/accounts/queries'
import {
  ALL_ROLES,
  checkFields,
  createPayload,
  EMPTY_VALUES,
  formFields,
  STAFF_ROLES,
  updatePayload,
  valuesOf,
  type AccountField,
  type AccountFormValues,
  type FieldProblem,
} from '@/features/accounts/rules'
import { suggestUsername } from '@/features/accounts/suggest-username'
import { canView } from '@/features/shell/screens'
import { unwrap } from '@/lib/api'
import { ErrorCode, toApiError } from '@/lib/errors'
import type { Me } from '@/lib/me'
import { loginTarget } from '@/lib/session'

// Form tạo và sửa tài khoản (D11, FR-22, FR-23), trang riêng, một cột theo UX-DR13 (mẫu
// src/routes/dang-nhap_.mat-khau-moi.tsx): nhãn có "(bắt buộc)", placeholder "Ví dụ:", kiểm
// khi rời ô và khi gửi, lỗi ngay dưới ô; gửi lỗi thì focus vào dòng tổng ở đầu form, có link
// tới từng ô lỗi. Lỗi theo trường của máy chủ (trùng tên đăng nhập, trùng mã số thuế...) hiện
// đúng ô, dữ liệu đã nhập giữ nguyên. Một nút chính, nút phụ "Hủy" về bảng; đang gửi thì nút
// chính ghi tên thao tác đang chạy.
//
// - Tạo: "Vai trò" đứng đầu, các ô còn lại theo vai trò. Khách hàng: tên đăng nhập gợi ý từ
//   tên doanh nghiệp cho tới khi người dùng tự sửa ô đó.
// - Sửa: tên đăng nhập chỉ đọc; vai trò chỉ đổi giữa các vai trò nhân viên (Khách hàng không
//   đổi được); Điều độ/Quản trị cuối cùng còn hoạt động thì ô vai trò `aria-disabled` kèm lý
//   do. Gửi kèm `version`, chỉ trường đã đổi. 409 (STALE_VERSION, LAST_ACTIVE_ADMIN) hiện
//   nguyên thông điệp máy chủ ở đầu form; STALE_VERSION có "Tải lại" (bỏ thay đổi đang nhập).
//
// Lưu xong (máy chủ đã trả lời) mới về bảng và hiện toast. Mật khẩu tạm của tài khoản mới đi
// thẳng vào bộ nhớ của tab (created-account.ts), không nằm trong kết quả mutation.

const SUMMARY_ID = 'tai-khoan-tong-loi'

const FIELD_IDS: Record<AccountField, string> = {
  role: 'tai-khoan-vai-tro',
  name: 'tai-khoan-ho-ten',
  username: 'tai-khoan-ten-dang-nhap',
  'company.name': 'tai-khoan-ten-doanh-nghiep',
  'company.tax_code': 'tai-khoan-ma-so-thue',
  'company.contact_person': 'tai-khoan-nguoi-lien-he',
  'company.contact_phone': 'tai-khoan-so-dien-thoai',
}

const LABEL_KEYS = {
  role: 'accounts.form.role',
  name: 'accounts.form.name',
  username: 'accounts.form.username',
  'company.name': 'accounts.form.companyName',
  'company.tax_code': 'accounts.form.taxCode',
  'company.contact_person': 'accounts.form.contactPerson',
  'company.contact_phone': 'accounts.form.contactPhone',
} as const satisfies Record<AccountField, string>

const PLACEHOLDER_KEYS = {
  name: 'accounts.form.placeholders.name',
  username: 'accounts.form.placeholders.username',
  'company.name': 'accounts.form.placeholders.companyName',
  'company.tax_code': 'accounts.form.placeholders.taxCode',
  'company.contact_person': 'accounts.form.placeholders.contactPerson',
  'company.contact_phone': 'accounts.form.placeholders.contactPhone',
} as const satisfies Record<Exclude<AccountField, 'role'>, string>

const REQUIRED_KEYS = {
  role: 'accounts.form.errors.roleRequired',
  name: 'accounts.form.errors.nameRequired',
  username: 'accounts.form.errors.usernameRequired',
  'company.name': 'accounts.form.errors.companyNameRequired',
  'company.tax_code': 'accounts.form.errors.taxCodeRequired',
  'company.contact_person': 'accounts.form.errors.contactPersonRequired',
  'company.contact_phone': 'accounts.form.errors.contactPhoneRequired',
} as const satisfies Record<AccountField, string>

type FieldErrors = Partial<Record<AccountField, string>>

/** Lỗi không thuộc ô nào (409, mạng, máy chủ): câu hiện ở dòng tổng, không có link. */
interface FormError {
  message: string
  /** STALE_VERSION: kèm nút "Tải lại". */
  reload: boolean
}

type AccountFormProps =
  | { mode: 'create'; me: Me }
  | {
      mode: 'edit'
      me: Me
      account: AccountOut
      /** Nạp lại tài khoản (nút "Tải lại"); xong thì màn dựng lại form với giá trị mới. Lỗi thì ném. */
      onReload: () => Promise<unknown>
      /** Form vừa dựng lại sau "Tải lại": focus vào ô sửa được đầu tiên. */
      focusOnMount?: boolean
    }

function isAccountField(key: string): key is AccountField {
  return Object.hasOwn(FIELD_IDS, key)
}

export function AccountForm(props: AccountFormProps) {
  const { mode, me } = props
  const account = props.mode === 'edit' ? props.account : null
  const { t } = useTranslation()
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()
  const toast = useToast()

  const [initial] = useState<AccountFormValues>(() => (account ? valuesOf(account) : EMPTY_VALUES))
  const [values, setValues] = useState<AccountFormValues>(initial)
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [formError, setFormError] = useState<FormError | null>(null)
  // Tăng mỗi lần gửi bị lỗi để focus lại dòng tổng, kể cả khi nội dung lỗi không đổi.
  const [failedSubmits, setFailedSubmits] = useState(0)
  // Người dùng đã tự sửa ô tên đăng nhập: ngừng gợi ý từ tên doanh nghiệp.
  const [usernameEdited, setUsernameEdited] = useState(false)
  const [reloading, setReloading] = useState(false)

  const summaryRef = useRef<HTMLDivElement>(null)
  const controls = useRef<Partial<Record<AccountField, HTMLInputElement | HTMLSelectElement | null>>>({})

  const isCustomer = values.role === 'CUSTOMER'
  const roleLocked = account?.is_last_active_admin === true
  const fields = formFields(mode, values.role)
  const readOnly = (field: AccountField) =>
    mode === 'edit' && (field === 'username' || (field === 'role' && account?.role === 'CUSTOMER'))
  const editableFields = fields.filter((field) => !readOnly(field))

  useEffect(() => {
    if (failedSubmits > 0) summaryRef.current?.focus()
  }, [failedSubmits])

  // Form vừa dựng lại sau "Tải lại": nút vừa bấm đã mất, focus vào ô sửa được đầu tiên. Chỉ
  // đọc một lần lúc dựng.
  const mountFocus = useRef(props.mode === 'edit' && props.focusOnMount === true ? editableFields[0] : undefined)
  useEffect(() => {
    const field = mountFocus.current
    if (field) controls.current[field]?.focus()
  }, [])

  /** Ô cần kiểm. Sửa: chỉ ô đã đổi, vì máy chủ chỉ kiểm trường được gửi (tài khoản cũ chưa có
   *  họ tên vẫn đổi được vai trò); ô vai trò chỉ có lựa chọn hợp lệ. */
  function needsCheck(field: AccountField): boolean {
    if (mode === 'create') return true
    if (field === 'role') return false
    return values[field].trim() !== initial[field].trim()
  }

  function messageFor(field: AccountField, problem: FieldProblem): string {
    switch (problem.kind) {
      case 'required':
        return t(REQUIRED_KEYS[field])
      case 'tooLong':
        return t('accounts.form.errors.tooLong', { max: problem.max })
      case 'invalidCharacter':
        return t('accounts.form.errors.invalidCharacter')
      case 'usernameInvalid':
        return t('accounts.form.errors.usernameInvalid')
      case 'taxCodeInvalid':
        return t('accounts.form.errors.taxCodeInvalid')
      case 'contactPhoneInvalid':
        return t('accounts.form.errors.contactPhoneInvalid')
    }
  }

  function check(fieldsToCheck: readonly AccountField[]): FieldErrors {
    const problems = checkFields(fieldsToCheck.filter(needsCheck), values)
    const errors: FieldErrors = {}
    for (const [field, problem] of Object.entries(problems) as [AccountField, FieldProblem][]) {
      errors[field] = messageFor(field, problem)
    }
    return errors
  }

  function showErrors(errors: FieldErrors, error: FormError | null) {
    setFieldErrors(errors)
    setFormError(error)
    setFailedSubmits((count) => count + 1)
  }

  const save = useMutation({
    mutationFn: async (submitted: AccountFormValues): Promise<{ username: string; role: Role }> => {
      if (account) {
        const body = updatePayload(account, submitted, roleLocked)
        const updated = await unwrap(updateAccount({ path: { account_id: account.id }, body }))
        return { username: updated.username, role: updated.role }
      }
      const created = await unwrap(createAccount({ body: createPayload(submitted) }))
      // Mật khẩu tạm vào bộ nhớ của tab ngay tại đây: kết quả mutation (giữ trong cache của
      // react-query) chỉ còn tên đăng nhập.
      handOverCreatedAccount({
        username: created.username,
        temporaryPassword: created.temporary_password,
        kind: 'created',
        createdBy: me.username,
      })
      return { username: created.username, role: created.role }
    },
    gcTime: 0,
    onSuccess: async ({ username, role }) => {
      // Bảng tải lại từ đầu (skeleton) để có dòng mới hay giá trị mới, kể cả khi bảng đã mở
      // (người dùng về bảng trong lúc máy chủ chưa trả lời).
      void queryClient.resetQueries({ queryKey: accountKeys.list })
      // Điều độ/Quản trị vừa tự đổi vai trò của mình sang vai trò không xem được bảng: về màn
      // đầu của vai trò mới (route `/`), không rơi vào X1.
      const leftAdmin = account?.username === me.username && !canView('/quan-tri/tai-khoan', role)
      await navigate({ to: leftAdmin ? '/' : '/quan-tri/tai-khoan' })
      toast(
        mode === 'create'
          ? t('accounts.toast.created', { username })
          : t('accounts.toast.updated', { username }),
      )
    },
    onError: async (error) => {
      const apiError = toApiError(error)
      // Phiên đã hết hoặc bị hủy: đăng nhập lại (hết phiên thì C2 kèm `next` và thông điệp).
      if (apiError.status === 401) {
        await navigate(loginTarget(router.state.location))
        return
      }
      // 422: lỗi theo ô của máy chủ (trùng tên đăng nhập, mã số thuế...). Trường không có ô
      // trên form (ví dụ `company`) thì câu của nó lên dòng tổng.
      const errors: FieldErrors = {}
      const other: string[] = []
      for (const [key, messages] of Object.entries(apiError.fields)) {
        if (isAccountField(key) && editableFields.includes(key)) errors[key] = messages.join(' ')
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

  function handleChange(field: AccountField, value: string) {
    // Giữ nguyên giá trị đã nhập; chỉ xóa lỗi của ô vừa sửa (và của ô tên đăng nhập khi gợi ý
    // đổi theo tên doanh nghiệp).
    const suggest = mode === 'create' && field === 'company.name' && !usernameEdited
    setValues((current) => ({
      ...current,
      [field]: value,
      ...(suggest ? { username: suggestUsername(value) } : {}),
    }))
    setFieldErrors((errors) => ({ ...errors, [field]: undefined, ...(suggest ? { username: undefined } : {}) }))
    if (field === 'username') setUsernameEdited(true)
  }

  /** Kiểm khi rời ô: báo lỗi của ô đó, hoặc xóa lỗi cũ nếu đã đúng. */
  function handleBlur(field: AccountField) {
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
  const heading = mode === 'create' ? t('accounts.form.createHeading') : t('accounts.form.editHeading')

  function renderRole(): ReactNode {
    if (readOnly('role')) {
      return (
        <InputField
          key="role"
          id={FIELD_IDS.role}
          label={t(LABEL_KEYS.role)}
          value={t('roles.CUSTOMER')}
          readOnly
          hint={t('accounts.form.customerRoleFixed')}
        />
      )
    }
    const options = mode === 'create' ? ALL_ROLES : STAFF_ROLES
    const hint = roleLocked
      ? t('accounts.form.lastAdmin')
      : mode === 'edit'
        ? t('accounts.form.staffRoleHint')
        : values.role === ''
          ? t('accounts.form.roleHint')
          : undefined
    return (
      <SelectField
        key="role"
        ref={(element) => {
          controls.current.role = element
        }}
        id={FIELD_IDS.role}
        name="role"
        label={t(LABEL_KEYS.role)}
        required
        value={values.role}
        onChange={(event) => handleChange('role', event.target.value)}
        onBlur={() => handleBlur('role')}
        aria-disabled={roleLocked || undefined}
        error={fieldErrors.role}
        describedBy={describedBy}
        hint={hint}
      >
        {mode === 'create' && (
          <option value="" disabled>
            {t('accounts.form.rolePlaceholder')}
          </option>
        )}
        {options.map((role) => (
          <option key={role} value={role}>
            {t(`roles.${role}`)}
          </option>
        ))}
      </SelectField>
    )
  }

  function renderField(field: AccountField): ReactNode {
    if (field === 'role') return renderRole()
    if (field === 'username' && readOnly('username')) {
      return (
        <InputField
          key={field}
          id={FIELD_IDS.username}
          label={t(LABEL_KEYS.username)}
          value={values.username}
          readOnly
          inputClassName="font-mono"
          hint={t('accounts.form.usernameReadOnly')}
        />
      )
    }
    const suggesting = field === 'username' && mode === 'create' && isCustomer && !usernameEdited
    // Luật định dạng hiện sẵn dưới ô; khi ô đang lỗi thì dòng lỗi đã nêu luật, không lặp lại.
    const showRule = !fieldErrors[field]
    const hint =
      field === 'username' ? (
        <>
          {showRule && <>{t('accounts.form.usernameHint')} </>}
          {t('accounts.form.usernameFixed')}
          {suggesting && <> {t('accounts.form.usernameSuggested')}</>}
        </>
      ) : field === 'company.tax_code' && showRule ? (
        t('accounts.form.taxCodeHint')
      ) : field === 'company.contact_phone' && showRule ? (
        t('accounts.form.contactPhoneHint')
      ) : undefined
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
        type={field === 'company.contact_phone' ? 'tel' : 'text'}
        autoComplete="off"
        placeholder={t(PLACEHOLDER_KEYS[field])}
        value={values[field]}
        onChange={(event) => handleChange(field, event.target.value)}
        onBlur={() => handleBlur(field)}
        error={fieldErrors[field]}
        describedBy={describedBy}
        hint={hint}
        // Tên đăng nhập là mã định danh: chữ mono, không tự viết hoa, không sửa chính tả.
        autoCapitalize={field === 'username' ? 'none' : undefined}
        autoCorrect={field === 'username' ? 'off' : undefined}
        spellCheck={field === 'username' ? false : undefined}
        inputClassName={field === 'username' ? 'font-mono' : undefined}
      />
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
                  {mode === 'create' ? t('accounts.form.summaryCreate') : t('accounts.form.summaryUpdate')}{' '}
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
              {reloading ? t('accounts.form.reloading') : t('accounts.form.reload')}
            </Button>
          )}
        </div>
      )}

      <div className="flex flex-col gap-6">{fields.map(renderField)}</div>

      <div className="flex flex-wrap gap-3">
        <Button type="submit" className={mode === 'create' ? 'min-w-56' : 'min-w-52'} pending={save.isPending}>
          {mode === 'create'
            ? save.isPending
              ? t('accounts.form.submittingCreate')
              : t('accounts.form.submitCreate')
            : save.isPending
              ? t('accounts.form.submittingUpdate')
              : t('accounts.form.submitUpdate')}
        </Button>
        <Button
          // Nút trong form mặc định là nút gửi: "Hủy" không được gửi form (lưu thay đổi).
          type="button"
          variant="secondary"
          // Đang gửi: không rời trang (tài khoản có thể vừa được tạo, mật khẩu tạm sẽ mất).
          aria-disabled={busy || undefined}
          onClick={() => void navigate({ to: '/quan-tri/tai-khoan' })}
        >
          {t('accounts.form.cancel')}
        </Button>
      </div>
    </form>
  )
}
