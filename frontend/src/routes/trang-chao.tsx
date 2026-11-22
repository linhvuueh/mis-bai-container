import { useMutation, useQueryClient } from '@tanstack/react-query'
import { createFileRoute, redirect, useNavigate } from '@tanstack/react-router'
import { OctagonX } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { logout } from '@/lib/auth'
import { useDocumentTitle } from '@/lib/document-title'
import { toApiError } from '@/lib/errors'
import { getMe, INITIAL_PASSWORD_PATH } from '@/lib/me'

// Trang chào tạm sau đăng nhập: tên và vai trò, nút Đăng xuất. Story 1.4 thay bằng khung
// và màn đầu theo vai trò.

export const Route = createFileRoute('/trang-chao')({
  // Hỏi máy chủ mỗi lần vào (không cache): đã đăng xuất thì về C2, kể cả khi bấm Back;
  // còn cờ phải đổi mật khẩu thì về bước "Đặt mật khẩu mới".
  beforeLoad: async () => {
    const me = await getMe()
    if (!me) throw redirect({ to: '/dang-nhap', replace: true })
    if (me.must_change_password) throw redirect({ to: INITIAL_PASSWORD_PATH, replace: true })
    return { me }
  },
  component: WelcomePage,
})

function WelcomePage() {
  const { t } = useTranslation()
  const { me } = Route.useRouteContext()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const headingRef = useRef<HTMLHeadingElement>(null)

  useDocumentTitle(t('welcome.pageTitle'))

  useEffect(() => {
    headingRef.current?.focus()
  }, [])

  const signOut = useMutation({
    mutationFn: logout,
    onSuccess: async () => {
      // Không để dữ liệu của phiên cũ nằm lại trong bộ nhớ của SPA.
      queryClient.clear()
      await navigate({ to: '/dang-nhap', replace: true })
    },
  })

  return (
    <div className="min-h-svh bg-canvas text-ink">
      <header className="mx-auto flex h-16 max-w-page-max items-center px-4 sm:px-6">
        <p className="text-base leading-[1.25] font-medium">{t('app.name')}</p>
      </header>

      <main className="mx-auto max-w-page-max px-4 pb-12 sm:px-6">
        <section
          aria-labelledby="trang-chao-tieu-de"
          className="flex max-w-2xl flex-col items-start gap-4 rounded-xl bg-panel p-4 sm:p-6"
        >
          <h1
            id="trang-chao-tieu-de"
            ref={headingRef}
            tabIndex={-1}
            className="heading break-words"
          >
            {t('welcome.heading', { name: me.display_name })}
          </h1>
          <p className="body text-slate">
            {t('welcome.role')} <span className="font-semibold text-ink">{me.role_label}</span>
          </p>

          {signOut.isError && (
            <p role="alert" className="flex items-start gap-2 font-medium text-destructive">
              <OctagonX aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
              <span>{toApiError(signOut.error).message}</span>
            </p>
          )}

          <Button
            variant="secondary"
            // Đủ rộng cho "Đang đăng xuất…": nút giữ nguyên cỡ khi đổi chữ.
            className="min-w-44"
            pending={signOut.isPending}
            onClick={() => signOut.mutate()}
          >
            {signOut.isPending ? t('welcome.loggingOut') : t('welcome.logout')}
          </Button>
        </section>
      </main>
    </div>
  )
}
