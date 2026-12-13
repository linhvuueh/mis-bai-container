import { useMutation, useQueryClient } from '@tanstack/react-query'
import { createFileRoute, redirect, useNavigate, useRouter } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { Fragment, useEffect, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { setInitialPassword } from '@/client'
import { Button } from '@/components/ui/button'
import { InputField } from '@/components/ui/input-field'
import { AuthFrame } from '@/features/auth/auth-frame'
import { pathAfterLogin } from '@/features/shell/after-login'
import { unwrap } from '@/lib/api'
import { logout } from '@/lib/auth'
import { useDocumentTitle } from '@/lib/document-title'
import { ErrorCode, toApiError } from '@/lib/errors'
import { rememberedEntrySearch } from '@/lib/login-entry'
import { getMe } from '@/lib/me'
import { metaQuery } from '@/lib/meta'
import { internalNextPath, loginTarget } from '@/lib/session'

// C2 · bước "Đặt mật khẩu mới" ở lần đăng nhập đầu (FR-23, UX-DR31), cùng khung C2 với
// màn đăng nhập. Route riêng `/dang-nhap/mat-khau-moi` (dấu `_` trong tên file: không lồng
// trong layout của /dang-nhap). Còn cờ phải đổi mật khẩu thì mọi route đăng nhập đều dẫn
// về đây; máy chủ cũng chặn mọi API khác (403 PASSWORD_CHANGE_REQUIRED).

const HEADING_ID = 'mat-khau-moi-tieu-de'
const SUMMARY_ID = 'mat-khau-moi-tong-loi'

type Field = 'new_password' | 'new_password_confirm'
type FieldErrors = Partial<Record<Field, string>>

// Thứ tự ô trong form, cũng là thứ tự link trong dòng tổng lỗi.
const FIELDS: readonly Field[] = ['new_password', 'new_password_confirm']
const FIELD_IDS: Record<Field, string> = {
  new_password: 'mat-khau-moi',
  new_password_confirm: 'mat-khau-moi-nhap-lai',
}

interface InitialPasswordSearch {
  /** Màn quay lại sau khi lưu (mang từ C2, story 1.5); chỉ nhận đường dẫn nội bộ. */
  next?: string
}

export const Route = createFileRoute('/dang-nhap_/mat-khau-moi')({
  validateSearch: (search: Record<string, unknown>): InitialPasswordSearch => ({
    next: internalNextPath(search.next) ?? undefined,
  }),
  // Hỏi máy chủ mỗi lần vào: chưa đăng nhập thì về C2, không còn cờ thì vào `next` (nếu
  // vai trò xem được) hoặc màn đầu của vai trò.
  beforeLoad: async ({ location, search }) => {
    const me = await getMe()
    if (!me) throw redirect(loginTarget(location))
    if (!me.must_change_password) throw redirect(pathAfterLogin(me, search.next))
    return { me }
  },
  // Số ký tự tối thiểu lấy từ GET /api/meta, không viết số cứng (AD-19).
  loader: ({ context }) => context.queryClient.ensureQueryData(metaQuery),
  component: InitialPasswordPage,
})

/** Độ dài theo ký tự (code point), giống len() của Python ở máy chủ. */
function characterCount(value: string): number {
  return [...value].length
}

function InitialPasswordPage() {
  const { t } = useTranslation()
  const { me } = Route.useRouteContext()
  const minLength = Route.useLoaderData().password_min_length
  const { next } = Route.useSearch()
  const navigate = useNavigate()
  const router = useRouter()
  const queryClient = useQueryClient()
  // Cờ đã tắt (vừa lưu, hoặc đã lưu ở tab khác): về `next` nếu vai trò xem được, không thì
  // màn đầu (theo độ rộng cửa sổ lúc chuyển, nên tính ngay lúc đi).
  const afterSave = () => pathAfterLogin({ ...me, must_change_password: false }, next)

  const headingRef = useRef<HTMLHeadingElement>(null)
  const summaryRef = useRef<HTMLDivElement>(null)
  const inputRefs = {
    new_password: useRef<HTMLInputElement>(null),
    new_password_confirm: useRef<HTMLInputElement>(null),
  }

  const [values, setValues] = useState<Record<Field, string>>({
    new_password: '',
    new_password_confirm: '',
  })
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  // Lỗi không thuộc ô nào (mạng, máy chủ): hiện trong dòng tổng, không có link.
  const [formError, setFormError] = useState<string | null>(null)
  // Tăng mỗi lần gửi bị lỗi để focus lại dòng tổng, kể cả khi nội dung lỗi không đổi.
  const [failedSubmits, setFailedSubmits] = useState(0)

  useDocumentTitle(t('initialPassword.pageTitle'))

  useEffect(() => {
    headingRef.current?.focus()
  }, [])

  useEffect(() => {
    if (failedSubmits > 0) summaryRef.current?.focus()
  }, [failedSubmits])

  function showErrors(errors: FieldErrors, message: string | null) {
    setFieldErrors(errors)
    setFormError(message)
    setFailedSubmits((count) => count + 1)
  }

  const save = useMutation({
    mutationFn: (body: Record<Field, string>) => unwrap(setInitialPassword({ body })),
    onSuccess: () => navigate(afterSave()),
    onError: async (error) => {
      const apiError = toApiError(error)
      // Cờ đã tắt (ví dụ đã lưu ở tab khác): vào màn sau đăng nhập. Chỉ PERMISSION_DENIED;
      // CSRF_FAILED (cũng 403) hiện message "tải lại trang" trong dòng tổng như lỗi khác.
      if (apiError.code === ErrorCode.PERMISSION_DENIED) {
        await navigate(afterSave())
        return
      }
      // Phiên đã hết hoặc bị hủy (401: NOT_AUTHENTICATED, SESSION_EXPIRED): đăng nhập lại;
      // hết phiên thì C2 kèm thông điệp và `next` đang mang (`loginTarget`).
      if (apiError.status === 401) {
        await navigate(loginTarget(router.state.location))
        return
      }
      // 422: lỗi theo ô do máy chủ soạn (gồm "trùng mật khẩu tạm", chỉ máy chủ kiểm được).
      const errors: FieldErrors = {}
      for (const field of FIELDS) {
        const messages = apiError.fields[field]
        if (messages?.length) errors[field] = messages.join(' ')
      }
      showErrors(errors, Object.keys(errors).length ? null : apiError.message)
    },
  })

  const signOut = useMutation({
    mutationFn: logout,
    onSuccess: async () => {
      queryClient.clear()
      await navigate({ to: '/dang-nhap', search: rememberedEntrySearch(), replace: true })
    },
  })

  /** Kiểm sớm cùng luật với máy chủ (mis/identity/rules/passwords.py); máy chủ vẫn kết luận. */
  function validate(): FieldErrors {
    const errors: FieldErrors = {}
    if (characterCount(values.new_password) < minLength) {
      errors.new_password = t('initialPassword.tooShort', { min: minLength })
    }
    if (values.new_password_confirm !== values.new_password) {
      errors.new_password_confirm = t('initialPassword.mismatch')
    }
    return errors
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (save.isPending) return
    const errors = validate()
    if (Object.keys(errors).length) {
      showErrors(errors, null)
      return
    }
    setFieldErrors({})
    setFormError(null)
    save.mutate(values)
  }

  function handleChange(field: Field, value: string) {
    // Giữ nguyên giá trị đã nhập; chỉ xóa lỗi của ô vừa sửa.
    setValues((current) => ({ ...current, [field]: value }))
    setFieldErrors((errors) => ({ ...errors, [field]: undefined }))
  }

  const labels: Record<Field, string> = {
    new_password: t('initialPassword.newPassword'),
    new_password_confirm: t('initialPassword.confirm'),
  }
  const errorFields = FIELDS.filter((field) => fieldErrors[field])
  const showSummary = formError !== null || errorFields.length > 0

  return (
    <AuthFrame labelledBy={HEADING_ID}>
      <div>
        <h1 id={HEADING_ID} ref={headingRef} tabIndex={-1} className="display-section">
          {t('initialPassword.heading')}
        </h1>
        <p className="lead mt-4 max-w-[52ch] break-words text-slate">
          {t('initialPassword.lead', { role: me.role_label })}
        </p>
      </div>

      <form noValidate aria-labelledby={HEADING_ID} onSubmit={handleSubmit} className="my-8 flex flex-col">
        {showSummary && (
          <div
            ref={summaryRef}
            id={SUMMARY_ID}
            role="alert"
            tabIndex={-1}
            className="mb-6 flex items-start gap-2 rounded-sm text-base leading-normal font-medium text-destructive focus-visible:outline-offset-4"
          >
            <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
            <p>
              {formError ?? (
                <>
                  {t('initialPassword.summary')}{' '}
                  {errorFields.map((field, index) => (
                    <Fragment key={field}>
                      {index > 0 && ', '}
                      <a
                        href={`#${FIELD_IDS[field]}`}
                        onClick={(event) => {
                          // Không đổi hash của URL (router); chỉ đưa focus tới ô lỗi.
                          event.preventDefault()
                          inputRefs[field].current?.focus()
                        }}
                        className="rounded-sm underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
                      >
                        {labels[field]}
                      </a>
                    </Fragment>
                  ))}
                  .
                </>
              )}
            </p>
          </div>
        )}

        {/* Tên đăng nhập ẩn để trình quản lý mật khẩu biết mật khẩu mới thuộc tài khoản nào. */}
        <input type="text" name="username" autoComplete="username" value={me.username} readOnly hidden />

        <div className="flex flex-col gap-6">
          {FIELDS.map((field) => (
            <InputField
              key={field}
              ref={inputRefs[field]}
              id={FIELD_IDS[field]}
              label={labels[field]}
              size="field"
              type="password"
              required
              name={field}
              autoComplete="new-password"
              value={values[field]}
              onChange={(event) => handleChange(field, event.target.value)}
              error={fieldErrors[field]}
              describedBy={formError ? SUMMARY_ID : undefined}
              // Luật hiện sẵn dưới ô "Mật khẩu mới" trước khi gõ, đọc kèm khi focus ô.
              hint={field === 'new_password' ? t('initialPassword.rules', { min: minLength }) : undefined}
            />
          ))}
        </div>

        <Button
          type="submit"
          size="landing"
          // Nhãn dài: ở 320px được xuống dòng (cao tối thiểu 48px) thay vì làm trang cuộn ngang.
          className="mt-8 h-auto min-h-12 w-full py-2.5 text-balance whitespace-normal"
          pending={save.isPending}
        >
          {save.isPending ? t('initialPassword.submitting') : t('initialPassword.submit')}
        </Button>
      </form>

      <div className="border-t border-line pt-6">
        {signOut.isError && (
          <p role="alert" className="mb-3 flex items-start gap-2 font-medium text-destructive">
            <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
            <span>{toApiError(signOut.error).message}</span>
          </p>
        )}
        <Button
          variant="secondary"
          size="landing"
          // Đủ rộng cho "Đang đăng xuất…": nút giữ nguyên cỡ khi đổi chữ.
          className="min-w-44"
          pending={signOut.isPending}
          onClick={() => signOut.mutate()}
        >
          {signOut.isPending ? t('initialPassword.loggingOut') : t('initialPassword.logout')}
        </Button>
      </div>
    </AuthFrame>
  )
}
