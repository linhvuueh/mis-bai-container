import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'

import { AppShell, BareFrame } from '@/features/shell/app-shell'
import { frameFor } from '@/features/shell/frame'
import { homePathFor, homeTitle, type HomePath } from '@/features/shell/screens'
import { useWide } from '@/features/shell/use-frame'
import { rememberedEntrySearch } from '@/lib/login-entry'
import { getMe, INITIAL_PASSWORD_PATH, type Me } from '@/lib/me'
import { cn } from '@/lib/utils'

// X1 (UX-DR29, UX-DR66): một màn cho hai trường hợp, "không có quyền" (route của vai trò
// khác) và "không tìm thấy" (đường dẫn không có). Thông điệp chính là câu chữ, không phải
// "403"/"404". Có link về màn đầu của vai trò; chưa đăng nhập thì về C2. Đã đăng nhập thì
// nằm trong khung của vai trò (vẫn có menu, Sáng/Tối, Đăng xuất).

type X1Kind = 'forbidden' | 'notFound'

export function X1({ kind, me }: { kind: X1Kind; me: Me | null }) {
  const { t } = useTranslation()
  const heading = t(`x1.${kind}.heading`)
  const hint = t(`x1.${kind}.hint`)
  // Gọi hook trước mọi nhánh (khung chỉ dùng khi đã đăng nhập).
  const wide = useWide()

  if (me && !me.must_change_password) {
    // Màn đầu theo độ rộng cửa sổ (GATE: màn theo chiều làn; chưa có làn thì G6 khi ≥ 1024px,
    // hẹp hơn thì trang chọn làn).
    const home = homePathFor(me, wide)
    const { titleKey, width } = homeTitle(home)
    // Cùng độ rộng với màn đầu của vai trò, để nội dung không nhảy dưới cùng một top bar.
    return (
      <AppShell me={me} heading={heading} width={width}>
        <X1Body
          hint={hint}
          to={home}
          label={t('x1.backTo', { page: t(titleKey) })}
          field={frameFor(me.role, wide) === 'field'}
        />
      </AppShell>
    )
  }

  // Còn cờ phải đổi mật khẩu thì đường về là bước "Đặt mật khẩu mới".
  return (
    <BareFrame heading={heading}>
      {me ? (
        <X1Body
          hint={hint}
          to={INITIAL_PASSWORD_PATH}
          label={t('x1.backTo', { page: t('initialPassword.pageTitle') })}
        />
      ) : (
        <X1Body hint={hint} to="/dang-nhap" search={rememberedEntrySearch()} label={t('x1.toLogin')} />
      )}
    </BareFrame>
  )
}

interface X1BodyProps {
  hint: string
  to: HomePath | typeof INITIAL_PASSWORD_PATH | '/dang-nhap'
  /** Chỉ cho C2: lối khách hàng đã nhớ ở máy này (`rememberedEntrySearch`). */
  search?: { 'loi-vao'?: 'khach-hang' }
  label: string
  field?: boolean
}

function X1Body({ hint, to, search, label, field = false }: X1BodyProps) {
  return (
    <div className="flex flex-col items-start gap-2">
      <p className={cn('text-pretty text-slate', field ? 'body-field' : 'body')}>{hint}</p>
      <Link
        to={to}
        search={search}
        className={cn(
          'inline-flex items-center rounded-sm font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2',
          field ? 'body-field min-h-12' : 'body min-h-11',
        )}
      >
        {label}
      </Link>
    </div>
  )
}

/** `notFoundComponent` của route gốc: hỏi máy chủ ai đang đăng nhập để chọn khung và đường
 *  về. Lỗi mạng thì coi như chưa đăng nhập. */
export function NotFoundPage() {
  const me = useQuery({ queryKey: ['x1', 'me'], queryFn: getMe, retry: false, gcTime: 0 })

  if (me.isPending) return <div className="min-h-svh bg-canvas" />
  return <X1 kind="notFound" me={me.data ?? null} />
}
