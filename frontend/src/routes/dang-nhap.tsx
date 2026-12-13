import { useMutation } from '@tanstack/react-query'
import { createFileRoute, Link, redirect, useNavigate } from '@tanstack/react-router'
import { ArrowRight, Info, Lock, OctagonX } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { InputField } from '@/components/ui/input-field'
import { AuthFrame } from '@/features/auth/auth-frame'
import { pathAfterLogin } from '@/features/shell/after-login'
import { login } from '@/lib/auth'
import { useDocumentTitle } from '@/lib/document-title'
import { ErrorCode, errorForStatus, toApiError, type ApiError } from '@/lib/errors'
import { parseEntry, type EntryPoint } from '@/lib/login-entry'
import { getMe, type Me } from '@/lib/me'
import { metaQuery } from '@/lib/meta'
import { internalNextPath, wholeMinutes } from '@/lib/session'

// C2 · Đăng nhập, trong khung C2 dùng chung (src/features/auth/auth-frame.tsx). Đăng nhập
// xong thì đi theo cờ của GET /api/me: còn cờ phải đổi mật khẩu thì sang bước "Đặt mật
// khẩu mới", không thì về `next` (nếu vai trò xem được) hoặc màn đầu của vai trò theo độ rộng cửa sổ
// (src/features/shell/after-login.ts). Sau khi hết phiên (story 1.5), bộ theo dõi phiên mở C2
// với `?next=<màn đang mở>&het-phien=1`: C2 hiện thông điệp hết phiên (mock trạng thái d).
// Mỗi lối chỉ nhận đúng loại tài khoản (máy chủ kiểm): sai lối thì thông báo lỗi kèm link
// chuyển sang lối kia.

interface LoginSearch {
  'loi-vao'?: EntryPoint
  /** Màn quay lại sau khi đăng nhập; chỉ nhận đường dẫn nội bộ (`internalNextPath`). */
  next?: string
  /** 1: về đây vì phiên đã hết sau thời gian không hoạt động. */
  'het-phien'?: 1
}

const HEADING_ID = 'dang-nhap-tieu-de'
const MESSAGE_ID = 'dang-nhap-thong-bao'
const EXPIRED_ID = 'dang-nhap-het-phien'

export const Route = createFileRoute('/dang-nhap')({
  // Không có `loi-vao` hoặc giá trị lạ thì là lối nội bộ. `next` ngoài (khác origin, `//`,
  // scheme, C2) bị bỏ ngay ở đây.
  validateSearch: (search: Record<string, unknown>): LoginSearch => {
    const value = search['loi-vao']
    const expired = search['het-phien']
    // Ghi rõ undefined: khóa bị bỏ đi thì router giữ lại giá trị thô của URL.
    return {
      'loi-vao': parseEntry(value),
      next: internalNextPath(search.next) ?? undefined,
      'het-phien': expired === 1 || expired === '1' ? 1 : undefined,
    }
  },
  beforeLoad: async ({ search }) => {
    let me: Me | null = null
    try {
      me = await getMe()
    } catch {
      // Máy chủ chưa trả lời: vẫn hiện form, lỗi hiện khi bấm Đăng nhập.
    }
    if (me) throw redirect(pathAfterLogin(me, search.next))
  },
  // Thông điệp hết phiên nêu số phút của SESSION_IDLE_TIMEOUT_SECONDS (GET /api/meta, không
  // viết số cứng). Không đọc được meta thì dùng câu không có số phút.
  loaderDeps: ({ search }) => ({ expired: search['het-phien'] === 1 }),
  loader: async ({ context, deps }): Promise<{ idleMinutes: number | null }> => {
    if (!deps.expired) return { idleMinutes: null }
    try {
      const meta = await context.queryClient.ensureQueryData(metaQuery)
      return { idleMinutes: wholeMinutes(meta.session_idle_timeout_seconds) }
    } catch {
      return { idleMinutes: null }
    }
  },
  component: LoginPage,
})

interface FieldErrors {
  username?: string
  password?: string
}

function LoginPage() {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const search = Route.useSearch()
  const { idleMinutes } = Route.useLoaderData()
  const entry: EntryPoint = search['loi-vao'] === 'khach-hang' ? 'khach-hang' : 'noi-bo'
  const other: EntryPoint = entry === 'noi-bo' ? 'khach-hang' : 'noi-bo'
  const expired = search['het-phien'] === 1

  const headingRef = useRef<HTMLHeadingElement>(null)
  const messageRef = useRef<HTMLParagraphElement>(null)
  const usernameRef = useRef<HTMLInputElement>(null)
  const passwordRef = useRef<HTMLInputElement>(null)

  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [formError, setFormError] = useState<ApiError | null>(null)
  // Khóa tạm do máy chủ báo: nút chờ điều kiện cho tới khi hết giờ khóa hoặc đổi sang
  // tên đăng nhập khác (so không phân biệt hoa thường).
  const [lock, setLock] = useState<{ username: string; until: number } | null>(null)
  // Đổi lối vào (link chuyển lối, nút lùi của trình duyệt) thì bỏ thông báo lỗi của lối cũ;
  // tên đăng nhập đã gõ vẫn giữ. Khóa tạm giữ nguyên: máy chủ khóa theo tên đăng nhập, không
  // theo lối.
  const [errorEntry, setErrorEntry] = useState(entry)
  if (errorEntry !== entry) {
    setErrorEntry(entry)
    setFormError(null)
    setFieldErrors({})
  }

  useDocumentTitle(t('login.pageTitle'))

  useEffect(() => {
    headingRef.current?.focus()
  }, [entry])

  useEffect(() => {
    if (formError) messageRef.current?.focus()
  }, [formError])

  // Hết giờ khóa thì mở nút lại (re-render qua timer).
  useEffect(() => {
    if (!lock) return
    const timer = window.setTimeout(() => setLock(null), Math.max(0, lock.until - Date.now()))
    return () => window.clearTimeout(timer)
  }, [lock])

  const signIn = useMutation({
    mutationFn: async (credentials: { username: string; password: string }) => {
      await login(credentials.username, credentials.password, entry)
      // Cờ phải đổi mật khẩu chỉ có ở /api/me (user của allauth không mang cờ này).
      const me = await getMe()
      if (!me) throw errorForStatus(401)
      return me
    },
    onSuccess: (me) => navigate(pathAfterLogin(me, search.next)),
    onError: (error, credentials) => {
      const apiError = toApiError(error)
      // Giữ tên đăng nhập, xóa mật khẩu (mock trạng thái a).
      setPassword('')
      if (apiError.code === ErrorCode.TOO_MANY_LOGIN_ATTEMPTS) {
        // n phút do máy chủ tính, lấy số đầu tiên trong câu; không đọc được thì 1 phút.
        const minutes = Number(/\d+/.exec(apiError.message)?.[0]) || 1
        setLock({
          username: credentials.username.toLowerCase(),
          until: Date.now() + minutes * 60_000,
        })
      } else {
        setLock(null)
      }
      setFormError(apiError)
    },
  })

  const isLocked = lock !== null && username.trim().toLowerCase() === lock.username

  function clearFormError() {
    setFormError(null)
    setLock(null)
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (signIn.isPending || isLocked) return

    const errors: FieldErrors = {}
    if (!username.trim()) errors.username = t('login.usernameRequired')
    if (!password) errors.password = t('login.passwordRequired')
    setFieldErrors(errors)
    if (errors.username || errors.password) {
      clearFormError()
      ;(errors.username ? usernameRef : passwordRef).current?.focus()
      return
    }
    clearFormError()
    signIn.mutate({ username: username.trim(), password })
  }

  const switchLabel = t(`login.entry.${other}.heading`)
  // Sai lối: thông báo lỗi kèm link sang lối kia (giữ `next`, thông điệp hết phiên, tên đăng nhập).
  const wrongEntry =
    formError?.code === ErrorCode.WRONG_ENTRY_STAFF ||
    formError?.code === ErrorCode.WRONG_ENTRY_CUSTOMER
  const switchWords = switchLabel.split(' ')
  const switchLastWord = switchWords.pop()

  return (
    <AuthFrame labelledBy={HEADING_ID}>
      <div>
        <h1 id={HEADING_ID} ref={headingRef} tabIndex={-1} className="display-section">
          {t(`login.entry.${entry}.heading`)}
        </h1>
        <p className="lead mt-4 max-w-[52ch] text-slate">{t(`login.entry.${entry}.lead`)}</p>
      </div>

      <form
        noValidate
        aria-labelledby={HEADING_ID}
        // Thông điệp hết phiên có sẵn từ lần vẽ đầu (focus ở h1), nên gắn làm mô tả của form
        // để trình đọc màn hình đọc nó cùng form.
        aria-describedby={expired ? EXPIRED_ID : undefined}
        onSubmit={handleSubmit}
        className="my-8 flex flex-col"
      >
        {/* Hết phiên: banner-info bản gọn (mock dang-nhap.html trạng thái d), role="status". */}
        {expired && (
          <p
            id={EXPIRED_ID}
            role="status"
            className="body mb-6 flex items-start gap-2 rounded-lg bg-status-info px-3 py-2 text-on-status"
          >
            <Info aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
            <span>
              {idleMinutes === null
                ? t('login.sessionExpiredNoMinutes')
                : t('login.sessionExpired', { minutes: idleMinutes })}
            </span>
          </p>
        )}
        {formError && (
          <p
            ref={messageRef}
            id={MESSAGE_ID}
            role="alert"
            tabIndex={-1}
            className="mb-6 flex items-start gap-2 rounded-sm text-base leading-normal font-medium text-destructive focus-visible:outline-offset-4"
          >
            {formError.code === ErrorCode.TOO_MANY_LOGIN_ATTEMPTS ? (
              <Lock aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
            ) : (
              <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
            )}
            <span>
              {formError.message}
              {wrongEntry && (
                <>
                  {' '}
                  <Link
                    to="/dang-nhap"
                    search={(previous) => ({ ...previous, 'loi-vao': other })}
                    className="rounded-sm underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
                  >
                    {t('login.switchEntry', { heading: switchLabel })}
                  </Link>
                </>
              )}
            </span>
          </p>
        )}

        <div className="flex flex-col gap-6">
          <InputField
            ref={usernameRef}
            label={t('login.username')}
            size="field"
            required
            name="username"
            autoComplete="username"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            value={username}
            onChange={(event) => {
              setUsername(event.target.value)
              setFieldErrors((errors) => ({ ...errors, username: undefined }))
            }}
            error={fieldErrors.username}
            describedBy={formError ? MESSAGE_ID : undefined}
          />
          <InputField
            ref={passwordRef}
            label={t('login.password')}
            size="field"
            type="password"
            required
            name="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => {
              setPassword(event.target.value)
              setFieldErrors((errors) => ({ ...errors, password: undefined }))
            }}
            error={fieldErrors.password}
            describedBy={formError ? MESSAGE_ID : undefined}
          />
        </div>

        <Button
          type="submit"
          size="landing"
          className="mt-8 w-full"
          pending={signIn.isPending}
          aria-disabled={isLocked || undefined}
          aria-describedby={isLocked ? MESSAGE_ID : undefined}
        >
          {signIn.isPending ? t('login.submitting') : t('login.submit')}
        </Button>
        <p className="body-sm mt-4 text-pretty text-slate">{t('login.forgotPassword')}</p>
      </form>

      <div className="border-t border-line pt-6">
        <p className="body-sm mb-1 text-slate">{t(`login.entry.${other}.group`)}</p>
        <Link
          to="/dang-nhap"
          // Đổi lối vào vẫn giữ `next` và thông điệp hết phiên.
          search={(previous) => ({ ...previous, 'loi-vao': other })}
          className="group inline rounded-md py-3 text-base leading-normal font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
        >
          {switchWords.join(' ')}{' '}
          <span className="whitespace-nowrap">
            {switchLastWord}
            <ArrowRight
              aria-hidden="true"
              className="ml-2 inline-block size-5 align-[-4px] transition-transform duration-(--m-out) ease-control group-hover:translate-x-0.5 group-hover:duration-(--m-in) motion-reduce:transition-none motion-reduce:group-hover:translate-x-0"
            />
          </span>
        </Link>
      </div>
    </AuthFrame>
  )
}
