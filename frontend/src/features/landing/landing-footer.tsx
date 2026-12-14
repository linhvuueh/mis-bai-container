import { Link } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'

import { followInPageLink } from './in-page-link.ts'
import { PAGE } from './layout.ts'
import { POLICY_PATH } from './policy.ts'
import { NAV_ITEMS } from './scenes.ts'
import { SupportLine } from './support-line'

// Footer landing: tên sản phẩm và nav lặp lại đúng thứ tự Bãi, Quy trình, Nhật ký; dòng dưới là link
// "Chính sách dữ liệu cá nhân", "Hỗ trợ khách hàng" (số, email từ GET /api/meta) và dòng bản quyền.
// Nối liền khối "Vào hệ thống" (nền mực, focus mint). Không có dòng chân trang về đồ án hay dữ liệu
// minh họa (người dùng chốt 15/11/2026).
//
// Trên landing, nav cuộn trong trang (`onGo`). Ở trang khác (trang chính sách) không có `onGo`: nav
// về landing kèm neo (`/#bai`…), landing tự tới neo khi mở.

const LINK = 'inline-flex min-h-11 items-center body-sm text-ash underline decoration-1 underline-offset-[3px] hover:text-panel hover:decoration-2 focus-visible:decoration-2'

export function LandingFooter({ onGo }: { onGo?: (id: string) => void }) {
  const { t } = useTranslation()
  const { t: tl } = useTranslation('landing')

  return (
    <footer className="bg-ink text-ash [--c-focus:var(--c-mint)]">
      <div className={`${PAGE} flex flex-col gap-4 border-t border-graphite py-6`}>
        <div className="flex flex-wrap items-center justify-between gap-x-8 gap-y-2">
          <p className="body font-medium text-panel">{t('app.name')}</p>
          <nav aria-label={tl('nav.footerLabel')}>
            <ul className="flex flex-wrap gap-x-6">
              {NAV_ITEMS.map((item) => (
                <li key={item.id}>
                  {onGo ? (
                    <a
                      href={`#${item.id}`}
                      onClick={(event) => followInPageLink(event, () => onGo(item.id))}
                      className={LINK}
                    >
                      {tl(`nav.${item.key}`)}
                    </a>
                  ) : (
                    <Link to="/" hash={item.id} className={LINK}>
                      {tl(`nav.${item.key}`)}
                    </Link>
                  )}
                </li>
              ))}
            </ul>
          </nav>
        </div>

        <div className="flex flex-col gap-y-1 body-sm landing:flex-row landing:flex-wrap landing:items-center landing:gap-x-8">
          <Link to={POLICY_PATH} className={`${LINK} self-start landing:self-auto`}>
            {tl('footer.policy')}
          </Link>
          <SupportLine className="text-ash" linkClassName="text-ash hover:text-panel" />
          <p className="flex min-h-11 items-center text-ash landing:ml-auto">
            {tl('footer.copyright', { name: t('app.name') })}
          </p>
        </div>
      </div>
    </footer>
  )
}
