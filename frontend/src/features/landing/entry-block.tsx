import { Link } from '@tanstack/react-router'
import type { Ref } from 'react'
import { useTranslation } from 'react-i18next'

import ctaPort from '@/assets/cta-port.jpg'

import { PAGE, SCROLL_MARGIN } from './layout.ts'
import { ENTRIES, ENTRY_ID } from './scenes.ts'

// Khối "Vào hệ thống" (DESIGN.md card-inverted, EXPERIENCE.md "Khối Vào hệ thống"): nền mực bo 64px
// hai góc trên (điện thoại 32px), ảnh cảng chìm dưới lớp đen chuyển dần, hai thẻ kính mờ ngang hàng
// (điện thoại xếp dọc). Cả hai lối tới C2, chỉ khác `loi-vao`; không có bộ chọn vai trò. Ảnh nền
// chỉ có `src` khi `backgroundReady` (src/features/landing/deferred-background.ts). Kính mờ và lớp
// đen chuyển dần chỉ dùng ở khối này (ngoại lệ đã ghi ở DESIGN.md).

const ENTRY_TITLE_ID = 'dang-nhap-tieu-de'

interface EntryBlockProps {
  blockRef: Ref<HTMLElement>
  backgroundReady: boolean
  /** Chế độ `stage` (story 9.4): từ 900px mép cong 64px trùm lên khung cuối cảnh 7 như
   *  `.cta { margin-top: -64px }` của mockup `.working/scene0`. */
  overlap?: boolean
}

const ACTION =
  'inline-flex h-12 items-center justify-center rounded-md px-6 text-base leading-[1.25] font-medium no-underline transition-[background-color,border-color,color] duration-(--m-out) ease-control hover:duration-(--m-in) motion-reduce:transition-none'

export function EntryBlock({ blockRef, backgroundReady, overlap = false }: EntryBlockProps) {
  const { t } = useTranslation('landing')

  return (
    <section
      id={ENTRY_ID}
      ref={blockRef}
      aria-labelledby={ENTRY_TITLE_ID}
      className={`${SCROLL_MARGIN} relative isolate mt-20 overflow-hidden rounded-t-3xl bg-ink text-panel [--c-focus:var(--c-mint)] landing:rounded-t-arc ${overlap ? 'z-[3] landing:-mt-16' : ''}`}
    >
      <img
        src={backgroundReady ? ctaPort : undefined}
        hidden={!backgroundReady}
        alt=""
        aria-hidden="true"
        width={1920}
        height={1080}
        decoding="async"
        data-entry-background
        className="absolute inset-0 -z-10 size-full object-cover object-[58%_50%]"
      />
      <div aria-hidden="true" className="absolute inset-0 -z-10 bg-linear-to-b from-ink/60 via-ink/85 to-ink" />

      <div className={`${PAGE} py-16 landing:py-20`}>
        <h2 id={ENTRY_TITLE_ID} tabIndex={-1} data-focus-target className="display text-panel">
          {t('entry.title')}
        </h2>

        <div className="mt-10 grid gap-6 landing:mt-12 landing:grid-cols-2">
          {ENTRIES.map(({ key, entry }) => (
            <article
              key={key}
              aria-labelledby={`loi-vao-${entry}`}
              className="flex flex-col items-start gap-4 rounded-3xl border border-entry-edge bg-entry-glass p-6 backdrop-blur-[18px] landing:p-8"
            >
              <h3 id={`loi-vao-${entry}`} className="heading text-panel">
                {t(`entry.${key}.title`)}
              </h3>
              <p className="body text-ash">{t(`entry.${key}.body`)}</p>
              <Link
                to="/dang-nhap"
                search={{ 'loi-vao': entry }}
                className={
                  key === 'customer'
                    ? `${ACTION} mt-2 bg-panel text-ink hover:bg-mint`
                    : `${ACTION} mt-2 border-[1.5px] border-panel text-panel hover:border-mint hover:text-mint`
                }
              >
                {t(`entry.${key}.action`)}
              </Link>
              {key === 'customer' && <p className="body-sm text-inverted-meta">{t('entry.customer.note')}</p>}
            </article>
          ))}
        </div>
      </div>
    </section>
  )
}
