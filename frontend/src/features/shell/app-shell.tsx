import type { ReactNode, RefObject } from 'react'
import { useTranslation } from 'react-i18next'

import { FieldHeader } from '@/features/shell/field-header'
import { TopBar } from '@/features/shell/top-bar'
import { useFrame } from '@/features/shell/use-frame'
import { useScreenHeading } from '@/features/shell/use-screen-heading'
import type { Me } from '@/lib/me'
import { useSessionTracker } from '@/lib/session'
import { cn } from '@/lib/utils'

// Khung mọi màn sau đăng nhập. Bề mặt: Vận hành (top bar, máy tính) hoặc Hiện trường
// (header, điện thoại) theo vai trò · Theme: theo nút Sáng/Tối. Gồm link "Bỏ qua tới nội
// dung", header của vai trò, <main id="noi-dung"> mở đầu bằng h1 nhận focus khi đổi màn.
// Khung theo vai trò và độ rộng cửa sổ (use-frame.ts: GATE và Lái RTG ≥ 1024px dùng top bar). Bộ theo
// dõi phiên (src/lib/session.ts) chạy khi khung đang mở; khung hiện trường gửi heartbeat theo tương
// tác. Lái RTG gửi heartbeat ở mọi độ rộng, kể cả trong top bar (ca dài, R1 máy tính).

interface AppShellProps {
  me: Me
  /** h1 của màn, cũng là `document.title`. */
  heading: string
  /** Màn máy tính: `page` tối đa 1240px (cổng khách hàng), `full` rộng hết khung, lề 24px. */
  width?: 'page' | 'full'
  /** Subnav của nhóm (trang Quản trị): cột trái 240px từ 1024px, cách nội dung 16px; hẹp
   *  hơn thì nằm đầu trang, trên h1 (src/features/admin/admin-frame.tsx). */
  subnav?: ReactNode
  /** Breadcrumb của trang con (D2 "Bãi › F5 › Bay 31"), đặt ngay trên h1. */
  breadcrumb?: ReactNode
  /** Lớp thêm cho h1, vd. `font-mono` khi h1 là một mã định danh (D7 "TCXU 075954 3"). */
  headingClassName?: string
  /** Phần cạnh h1 trên cùng hàng (vd. chip "Có dữ liệu giả lập" của S1); không nằm trong h1. */
  headingAside?: ReactNode
  children: ReactNode
}

export function AppShell({
  me,
  heading,
  width = 'full',
  subnav,
  breadcrumb,
  headingClassName,
  headingAside,
  children,
}: AppShellProps) {
  const headingRef = useScreenHeading(heading)
  const field = useFrame(me.role) === 'field'
  useSessionTracker({ heartbeat: field || me.role === 'RTG_OPERATOR' || (me.role === 'GATE' && me.lane !== null) })

  const h1 = (
    <h1 ref={headingRef} tabIndex={-1} className={cn('break-words', field ? 'title' : 'heading', headingClassName)}>
      {heading}
    </h1>
  )

  const content = (
    <>
      {breadcrumb}
      {headingAside ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {h1}
          {headingAside}
        </div>
      ) : (
        h1
      )}
      {children}
    </>
  )

  return (
    <div className={cn('min-h-svh text-ink', field ? 'bg-panel' : 'bg-canvas')}>
      <SkipLink headingRef={headingRef} />
      {field ? <FieldHeader me={me} /> : <TopBar me={me} />}
      <main
        id="noi-dung"
        className={cn(
          'flex flex-col gap-4',
          field ? 'px-4 pt-6 pb-8' : 'px-4 pt-8 pb-12 sm:px-6',
          !field && width === 'page' && 'mx-auto box-content max-w-page-max',
          subnav && 'lg:grid lg:grid-cols-[240px_minmax(0,1fr)] lg:items-start',
        )}
      >
        {subnav ? (
          <>
            {subnav}
            <div className="flex min-w-0 flex-col gap-4">{content}</div>
          </>
        ) : (
          content
        )}
      </main>
    </div>
  )
}

/** Khung trần cho màn không có người dùng đăng nhập (X1 khi chưa đăng nhập): tên sản phẩm,
 *  h1, nội dung; theo theme đã chọn. */
export function BareFrame({ heading, children }: { heading: string; children: ReactNode }) {
  const { t } = useTranslation()
  const headingRef = useScreenHeading(heading)

  return (
    <div className="min-h-svh bg-canvas text-ink">
      <SkipLink headingRef={headingRef} />
      <header className="mx-auto flex h-16 max-w-page-max items-center px-4 sm:px-6">
        <p className="text-base leading-[1.25] font-semibold">{t('app.name')}</p>
      </header>
      <main id="noi-dung" className="mx-auto flex max-w-page-max flex-col gap-4 px-4 pt-8 pb-12 sm:px-6">
        <h1 ref={headingRef} tabIndex={-1} className="heading break-words">
          {heading}
        </h1>
        {children}
      </main>
    </div>
  )
}

/** Link đầu trang, chỉ hiện khi có focus. Đưa focus thẳng tới h1 (không đổi hash của URL,
 *  vì router quản lý URL). */
function SkipLink({ headingRef }: { headingRef: RefObject<HTMLHeadingElement | null> }) {
  const { t } = useTranslation()

  return (
    <a
      href="#noi-dung"
      onClick={(event) => {
        event.preventDefault()
        headingRef.current?.focus()
      }}
      className="sr-only rounded-md bg-ink px-4 py-3 font-medium text-panel no-underline focus:not-sr-only focus:fixed focus:top-2 focus:left-4 focus:z-40"
    >
      {t('skipToContent')}
    </a>
  )
}
