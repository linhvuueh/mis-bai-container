import './i18n.ts'

import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { Fragment, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import ctaPort from '@/assets/cta-port.jpg'
import { useDocumentTitle } from '@/lib/document-title'
import { metaQuery } from '@/lib/meta'
import { useForceLightTheme } from '@/lib/theme'
import { cn } from '@/lib/utils'

import { LandingFooter } from './landing-footer'
import { CARD, PAGE } from './layout.ts'
import { retentionSentences, type Sentence, supportContact, telHref } from './policy.ts'

// Trang công khai "Chính sách bảo vệ dữ liệu cá nhân" (/chinh-sach-du-lieu; NFR-17). Chữ theo bản của tác giả
// (14/12/2026): sáu mục đánh số, mục con là h3, phạm vi truy cập là bảng. Mở được khi chưa đăng
// nhập và khi đã đăng nhập (route không có beforeLoad chuyển hướng). Chỉ nói điều hệ thống thật sự
// làm: dữ liệu thu thập, mục đích, ai được xem đầy đủ (mis/gate/rules/personal_data.py), hạn lưu đọc
// từ GET /api/meta, yêu cầu của chủ thể dữ liệu gửi qua kênh hỗ trợ, căn cứ Luật Bảo vệ dữ liệu cá nhân
// 91/2025/QH15 và Nghị định 356/2025/NĐ-CP. Hạn lưu và kênh hỗ trợ đọc từ meta, không viết số cứng.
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
  const [visitSentence, photoSentence] = retentionSentences(meta)
  const contact = supportContact(meta)

  const strings = (
    key: 'policy.purpose.items' | 'policy.retention.visitClock' | 'policy.requests.items' | 'policy.basis.items',
  ) => tl(key, { returnObjects: true }) as unknown as string[]
  const para = (text: string, first = false) => <p className={cn(first ? 'mt-3' : 'mt-2', 'body text-justify')}>{text}</p>
  const list = (items: string[]) => (
    <ul className="mt-2 flex list-disc flex-col gap-1.5 pl-5 body text-justify marker:text-slate">
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  )
  const sub = (title: string, body: ReactNode) => (
    <div className="mt-5 pl-5">
      <h3 className="body font-semibold text-balance">{title}</h3>
      {body}
    </div>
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
  const assumed = contact?.assumed ? ` ${tl('footer.assumed')}` : ''
  const contactLink = 'underline decoration-1 underline-offset-[3px] [overflow-wrap:anywhere] hover:decoration-2 focus-visible:decoration-2'

  const groups = tl('policy.collected.groups', { returnObjects: true }) as unknown as { title: string; items: string[] }[]
  const rows = tl('policy.access.rows', { returnObjects: true }) as unknown as { group: string; scope: string }[]

  const bodies: Record<SectionKey, ReactNode> = {
    collected: (
      <>
        {para(tl('policy.collected.intro'), true)}
        {groups.map((group) => (
          <Fragment key={group.title}>{sub(group.title, list(group.items))}</Fragment>
        ))}
        {para(tl('policy.collected.photoNote'))}
      </>
    ),
    purpose: (
      <>
        {para(tl('policy.purpose.intro'), true)}
        {list(strings('policy.purpose.items'))}
        {para(tl('policy.purpose.limit'))}
        {para(tl('policy.purpose.sharing'))}
      </>
    ),
    access: (
      <>
        {para(tl('policy.access.intro'), true)}
        <div className="mt-3 min-w-0 overflow-x-auto">
          <table className="w-full border-collapse text-left body-sm">
            <thead>
              <tr className="border-b border-line">
                <th scope="col" className="py-2 pr-4 align-bottom font-semibold">
                  {tl('policy.access.headers.group')}
                </th>
                <th scope="col" className="py-2 align-bottom font-semibold">
                  {tl('policy.access.headers.scope')}
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.group} className="border-b border-line align-top">
                  <th scope="row" className="py-2 pr-4 font-medium landing:whitespace-nowrap">
                    {row.group}
                  </th>
                  <td className="py-2 text-pretty">{row.scope}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {para(tl('policy.access.audit'))}
      </>
    ),
    retention: (
      <>
        {para(tl('policy.retention.intro'), true)}
        {sub(
          tl('policy.retention.visitTitle'),
          <>
            {para(sentenceText(visitSentence))}
            {list(strings('policy.retention.visitClock'))}
          </>,
        )}
        {sub(tl('policy.retention.photoTitle'), para(sentenceText(photoSentence)))}
        {sub(tl('policy.retention.accountsTitle'), para(tl('policy.retention.accounts')))}
        {sub(tl('policy.retention.auditTitle'), para(tl('policy.retention.audit')))}
      </>
    ),
    requests: (
      <>
        {para(tl('policy.requests.intro'), true)}
        {list(strings('policy.requests.items'))}
        {para(tl('policy.requests.body'))}
        <div data-support-channels className="mt-3">
          <p className="body font-semibold">{tl('policy.requests.channel')}</p>
          {contact ? (
            <ul className="mt-1 flex list-disc flex-col gap-1 pl-5 body marker:text-slate">
              {contact.phone && (
                <li>
                  {tl('policy.requests.phone')}:{' '}
                  <a href={telHref(contact.phone)} className={contactLink}>
                    {contact.phone}
                  </a>
                  {assumed}
                </li>
              )}
              {contact.email && (
                <li>
                  {tl('policy.requests.email')}:{' '}
                  <a href={`mailto:${contact.email}`} className={contactLink}>
                    {contact.email}
                  </a>
                  {assumed}
                </li>
              )}
            </ul>
          ) : (
            <p className="mt-1 body">{tl('footer.supportFallback')}</p>
          )}
        </div>
      </>
    ),
    basis: (
      <>
        {para(tl('policy.basis.intro'), true)}
        {list(strings('policy.basis.items'))}
      </>
    ),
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
            <header className="text-center">
              <h1 className="display-section text-balance">{tl('policy.title')}</h1>
              <p className="mt-3 body font-medium">{tl('policy.system')}</p>
              <p className="mt-1 body-sm text-slate">{tl('policy.updated')}</p>
              <p className="mt-4 lead text-balance text-slate">{tl('policy.lead')}</p>
            </header>

            {SECTIONS.map((key) => (
              <section key={key} aria-labelledby={`chinh-sach-${key}`} className="mt-10">
                <h2 id={`chinh-sach-${key}`} className="title text-balance">
                  {tl(`policy.${key}.title`)}
                </h2>
                {bodies[key]}
              </section>
            ))}

            <p className="mt-10 border-t border-line pt-4 body-sm text-justify text-slate italic">
              {tl('policy.scope')}
            </p>
          </article>
        </div>
      </main>

      <LandingFooter />
    </div>
  )
}
