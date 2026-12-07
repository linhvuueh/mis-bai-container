import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import ctaPort from '@/assets/cta-port.jpg'

// Khung C2 dùng chung cho màn đăng nhập và bước "Đặt mật khẩu mới". Bề mặt: Đăng nhập ·
// Chế độ: Thuyết phục nhẹ · Núm 3/2/3 · Theme: luôn sáng (class `light`). Bố cục theo mock
// dang-nhap.html: thẻ nội dung bên trái, ảnh cảng đặt trơn bên phải; dưới 900px một cột,
// bỏ ảnh.

interface AuthFrameProps {
  /** id của tiêu đề h1 trong thẻ, dùng làm tên vùng (`aria-labelledby`). */
  labelledBy: string
  /** Nội dung thẻ: khối tiêu đề, form, khối cuối thẻ (xếp dọc, giãn đều). */
  children: ReactNode
}

export function AuthFrame({ labelledBy, children }: AuthFrameProps) {
  const { t } = useTranslation()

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
          {/* Về landing công khai (C1, story 9.1). Link chữ màu mực, gạch chân 1px cách 3px,
              hover và focus đậm 2px (DESIGN.md); vùng chạm cao 44px. */}
          <Link
            to="/"
            className="inline-flex min-h-11 items-center body-sm font-medium text-ink underline decoration-1 underline-offset-[3px] hover:decoration-2 focus-visible:decoration-2"
          >
            {t('backToLanding')}
          </Link>
        </header>

        <main id="noi-dung" className="pb-6 landing:pb-12">
          <div className="grid grid-cols-1 gap-6 landing:min-h-[max(37.5rem,calc(100svh-9rem))] landing:grid-cols-2">
            <section
              aria-labelledby={labelledBy}
              className="flex min-w-0 flex-col justify-between rounded-2xl bg-panel p-6 landing:rounded-3xl landing:p-8"
            >
              {children}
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
