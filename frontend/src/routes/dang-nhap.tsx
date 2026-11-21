import { useMutation } from '@tanstack/react-query'
import { createFileRoute, Link, redirect, useNavigate } from '@tanstack/react-router'
import { ArrowRight, Lock, OctagonX } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'

import ctaPort from '@/assets/cta-port.jpg'
import { Button } from '@/components/ui/button'
import { InputField } from '@/components/ui/input-field'
import { getSession, login } from '@/lib/auth'
import { useDocumentTitle } from '@/lib/document-title'
import { ErrorCode, toApiError, type ApiError } from '@/lib/errors'

// C2 · Đăng nhập. Bề mặt: Đăng nhập · Chế độ: Thuyết phục nhẹ · Núm 3/2/3 · Theme: luôn
// sáng (class `light`). Bố cục theo mock dang-nhap.html: thẻ form bên trái, ảnh cảng
// đặt trơn bên phải; dưới 900px một cột, bỏ ảnh.

type EntryPoint = 'noi-bo' | 'khach-hang'

interface LoginSearch {
  'loi-vao'?: EntryPoint
}

const HEADING_ID = 'dang-nhap-tieu-de'
const MESSAGE_ID = 'dang-nhap-thong-bao'

export const Route = createFileRoute('/dang-nhap')({
  // Không có `loi-vao` hoặc giá trị lạ thì là lối nội bộ.
  validateSearch: (search: Record<string, unknown>): LoginSearch => {
    const value = search['loi-vao']
    // Ghi rõ undefined: khóa bị bỏ đi thì router giữ lại giá trị thô của URL.
    return { 'loi-vao': value === 'khach-hang' || value === 'noi-bo' ? value : undefined }
  },
  beforeLoad: async () => {
    let signedIn = false
    try {
      signedIn = (await getSession()) !== null
    } catch {
      // Máy chủ chưa trả lời: vẫn hiện form, lỗi hiện khi bấm Đăng nhập.
    }
    if (signedIn) throw redirect({ to: '/trang-chao', replace: true })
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
  const entry: EntryPoint = Route.useSearch()['loi-vao'] === 'khach-hang' ? 'khach-hang' : 'noi-bo'
  const other: EntryPoint = entry === 'noi-bo' ? 'khach-hang' : 'noi-bo'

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
    mutationFn: (credentials: { username: string; password: string }) =>
      login(credentials.username, credentials.password),
    onSuccess: () => navigate({ to: '/trang-chao', replace: true }),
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
  const switchWords = switchLabel.split(' ')
  const switchLastWord = switchWords.pop()

  return (
    <div className="light min-h-svh bg-canvas text-ink">
      <a
        href="#noi-dung"
        className="sr-only rounded-md bg-ink px-4 py-3 font-medium text-panel no-underline focus:not-sr-only focus:absolute focus:top-4 focus:left-4 focus:z-10"
      >
        {t('skipToContent')}
      </a>

      <div className="mx-auto box-content max-w-[560px] px-[clamp(16px,4vw,48px)] landing:max-w-page-max">
        <header className="flex h-16 items-center justify-between gap-4 landing:h-24">
          <p className="text-base leading-[1.25] font-medium">{t('app.name')}</p>
          {/* Nút "Về trang chủ" ẩn cho tới khi có landing (Epic 9). */}
        </header>

        <main id="noi-dung" className="pb-6 landing:pb-12">
          <div className="grid grid-cols-1 gap-6 landing:min-h-[max(37.5rem,calc(100svh-9rem))] landing:grid-cols-2">
            <section
              aria-labelledby={HEADING_ID}
              className="flex min-w-0 flex-col justify-between rounded-2xl bg-panel p-6 landing:rounded-3xl landing:p-8"
            >
              <div>
                <h1 id={HEADING_ID} ref={headingRef} tabIndex={-1} className="display-section">
                  {t(`login.entry.${entry}.heading`)}
                </h1>
                <p className="lead mt-4 max-w-[52ch] text-slate">{t(`login.entry.${entry}.lead`)}</p>
              </div>

              <form
                noValidate
                aria-labelledby={HEADING_ID}
                onSubmit={handleSubmit}
                className="my-8 flex flex-col"
              >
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
                    <span>{formError.message}</span>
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
                  search={{ 'loi-vao': other }}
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
            </section>

            {/* Ảnh render cảnh 0 của landing, đặt trơn: không phủ, không chữ đè.
                Dưới 900px bị ẩn; `lazy` để điện thoại không tải ảnh. */}
            <figure className="m-0 hidden min-w-0 overflow-hidden rounded-3xl bg-mist landing:block">
              <img
                src={ctaPort}
                alt=""
                width={1920}
                height={1080}
                loading="lazy"
                decoding="async"
                className="block size-full object-cover object-[58%_50%]"
              />
            </figure>
          </div>
        </main>
      </div>
    </div>
  )
}
