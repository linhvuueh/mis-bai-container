import { useTranslation } from 'react-i18next'

import { followInPageLink } from './in-page-link.ts'
import { PAGE } from './layout.ts'
import { NAV_ITEMS } from './scenes.ts'

// Footer landing: tên sản phẩm và nav lặp lại đúng thứ tự Bãi, Quy trình, Nhật ký. Nối liền khối
// "Vào hệ thống" (nền mực, focus mint). Không có dòng chân trang về đồ án hay dữ liệu minh họa
// (người dùng chốt 15/11/2026).

export function LandingFooter({ onGo }: { onGo: (id: string) => void }) {
  const { t } = useTranslation()
  const { t: tl } = useTranslation('landing')

  return (
    <footer className="bg-ink text-ash [--c-focus:var(--c-mint)]">
      <div className={`${PAGE} flex flex-wrap items-center justify-between gap-x-8 gap-y-2 border-t border-graphite py-6`}>
        <p className="body font-medium text-panel">{t('app.name')}</p>
        <nav aria-label={tl('nav.footerLabel')}>
          <ul className="flex flex-wrap gap-x-6">
            {NAV_ITEMS.map((item) => (
              <li key={item.id}>
                <a
                  href={`#${item.id}`}
                  onClick={(event) => followInPageLink(event, () => onGo(item.id))}
                  className="inline-flex min-h-11 items-center body-sm text-ash underline decoration-1 underline-offset-[3px] hover:text-panel hover:decoration-2"
                >
                  {tl(`nav.${item.key}`)}
                </a>
              </li>
            ))}
          </ul>
        </nav>
      </div>
    </footer>
  )
}
