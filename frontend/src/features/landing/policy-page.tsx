import './i18n.ts'

import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import ctaPort from '@/assets/cta-port.jpg'
import { useDocumentTitle } from '@/lib/document-title'
import { metaQuery } from '@/lib/meta'
import { useForceLightTheme } from '@/lib/theme'
import { cn } from '@/lib/utils'

import { LandingFooter } from './landing-footer'
import { CARD, PAGE } from './layout.ts'
import { retentionSentences, type Sentence } from './policy.ts'
import { SupportLine } from './support-line'

// Trang công khai "Chính sách dữ liệu cá nhân" (/chinh-sach-du-lieu; NFR-17). Mở được khi chưa đăng
// nhập và khi đã đăng nhập (route không có beforeLoad chuyển hướng). Chỉ nói điều hệ thống thật sự
// làm: dữ liệu thu thập, mục đích, ai được xem đầy đủ (mis/gate/rules/personal_data.py), hạn lưu đọc
// từ GET /api/meta, yêu cầu của chủ thể dữ liệu gửi qua kênh hỗ trợ, căn cứ Nghị định 13/2023/NĐ-CP.
// Meta lỗi hay chậm: phần còn lại vẫn hiện, câu hạn lưu không có số.
// Bề mặt: Thuyết phục (landing) · Theme: luôn sáng · Một h1, các mục là h2.

const SECTIONS = ['collected', 'purpose', 'access', 'retention', 'requests', 'basis'] as const
type SectionKey = (typeof SECTIONS)[number]

const MAIN_ID = 'noi-dung'

export default function PolicyPage() {
  const { t } = useTranslation()
  const { t: tl } = useTranslation('landing')
  useForceLightTheme()
  useDocumentTitle(tl('policy.pageTitle'))

  const { data: meta } = useQuery(metaQuery)
  const retention = retentionSentences(meta)

  const list = (items: string[]) => (
    <ul className="mt-3 flex list-disc flex-col gap-2 pl-5 body text-pretty marker:text-slate">
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  )
  const sentenceText = (sentence: Sentence): string => {
    switch (sentence.key) {
      case 'policy.retention.visit':
        return tl(sentence.key, { days: sentence.values.days })
      case 'policy.retention.photo':
        return tl(sentence.key, { hours: sentence.values.hours })
      default:
        return tl(sentence.key)
    }
  }

  const bodies: Record<SectionKey, ReactNode> = {
    collected: list(tl('policy.collected.items', { returnObjects: true }) as string[]),
    purpose: (
      <>
        <p className="mt-3 body text-pretty">{tl('policy.purpose.body')}</p>
        <p className="mt-2 body text-pretty">{tl('policy.purpose.sharing')}</p>
      </>
    ),
    access: list(tl('policy.access.items', { returnObjects: true }) as string[]),
    // Tài khoản, doanh nghiệp, nhật ký: hệ thống không xóa (tài khoản chỉ bị khóa), câu tĩnh.
    retention: list([...retention.map(sentenceText), tl('policy.retention.accounts')]),
    requests: (
      <>
        <p className="mt-3 body text-pretty">{tl('policy.requests.body')}</p>
        <SupportLine className="mt-2 body font-medium" linkClassName="text-ink" />
      </>
    ),
    basis: <p className="mt-3 body text-pretty">{tl('policy.basis.body')}</p>,
  }

  return (
    <div className="light relative isolate flex min-h-svh flex-col bg-canvas text-ink">
      {/* Nền là ảnh render bãi container (cùng ảnh khối "Vào hệ thống"), đứng yên khi cuộn. Dưới 900px
          bị ẩn; `lazy` nên điện thoại không tải ảnh (nền trơn, như luật ảnh của landing). */}
      <img
        src={ctaPort}
        alt=""
        aria-hidden="true"
        width={1920}
        height={1080}
        loading="lazy"
        decoding="async"
        data-policy-background
        className="pointer-events-none fixed inset-0 -z-10 hidden size-full object-cover object-[58%_50%] landing:block"
      />
      <a
        href={`#${MAIN_ID}`}
        className="sr-only rounded-md bg-ink px-4 py-3 font-medium text-panel no-underline focus:not-sr-only focus:fixed focus:top-4 focus:left-4 focus:z-40"
      >
        {t('skipToContent')}
      </a>

      <header className="border-b border-line bg-canvas landing:bg-canvas/85 landing:backdrop-blur-md">
        <div className={cn(PAGE, 'flex h-16 items-center justify-between gap-4 landing:h-24')}>
          <p className="text-base leading-[1.25] font-medium">{t('app.name')}</p>
          {/* Link chữ màu mực, gạch chân 1px cách 3px, hover và focus đậm 2px (DESIGN.md); cao 44px. */}
          <Link
            to="/"
            className="inline-flex min-h-11 items-center body-sm font-medium text-ink underline decoration-1 underline-offset-[3px] hover:decoration-2 focus-visible:decoration-2"
          >
            {t('backToLanding')}
          </Link>
        </div>
      </header>

      <main id={MAIN_ID} tabIndex={-1} className="flex-1 py-8 focus:outline-none landing:py-20">
        <div className={PAGE}>
          <article className={cn(CARD, 'mx-auto max-w-[52rem]')}>
            <h1 className="display-section text-balance">{tl('policy.title')}</h1>
            <p className="mt-4 max-w-[60ch] lead text-pretty text-slate">{tl('policy.lead')}</p>
            <p className="mt-2 body-sm text-slate">{tl('policy.updated')}</p>

            {SECTIONS.map((key) => (
              <section key={key} aria-labelledby={`chinh-sach-${key}`} className="mt-10 max-w-[65ch]">
                <h2 id={`chinh-sach-${key}`} className="title text-balance">
                  {tl(`policy.${key}.title`)}
                </h2>
                {bodies[key]}
              </section>
            ))}
          </article>
        </div>
      </main>

      <LandingFooter />
    </div>
  )
}
