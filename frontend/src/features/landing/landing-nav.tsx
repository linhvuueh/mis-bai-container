import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'

import { PAGE } from './layout.ts'
import { ENTRY_ID, NAV_ITEMS, SCENE_IDS } from './scenes.ts'
import { followInPageLink } from './in-page-link.ts'

// Nav dính của landing (UX-DR67): tên sản phẩm · pill Tổng quan bãi, Quy trình khai thác, Nhật ký vận hành
// · nút "Truy cập hệ thống".
// Dải cao spacing.24 (điện thoại 64px như C2), nền canvas đặc, tách bằng đường 1px line, không blur
// (DESIGN.md Elevation). Dưới 900px ẩn pill. Nút "Truy cập hệ thống" cuộn xuống khối "Vào hệ thống" và gắn
// ảnh nền ngay, không mở thẳng form.

interface LandingNavProps {
  onGo: (id: string) => void
  onLogin: () => void
}

export function LandingNav({ onGo, onLogin }: LandingNavProps) {
  const { t } = useTranslation()
  const { t: tl } = useTranslation('landing')

  return (
    <header className="sticky top-0 z-30 border-b border-line bg-canvas">
      <div
        className={`${PAGE} grid h-16 grid-cols-[1fr_auto] items-center gap-4 landing:h-24 landing:grid-cols-[1fr_auto_1fr]`}
      >
        <a
          href={`#${SCENE_IDS[0]}`}
          onClick={(event) => followInPageLink(event, () => onGo(SCENE_IDS[0]))}
          className="justify-self-start text-base leading-[1.25] font-medium text-ink no-underline"
        >
          {t('app.name')}
        </a>

        <nav aria-label={tl('nav.label')} className="hidden landing:block">
          <ul className="flex items-center rounded-full bg-panel p-1">
            {NAV_ITEMS.map((item) => (
              <li key={item.id}>
                <a
                  href={`#${item.id}`}
                  onClick={(event) => followInPageLink(event, () => onGo(item.id))}
                  className="flex h-11 items-center rounded-full px-4 text-[15px] leading-[1.25] font-medium text-slate no-underline hover:bg-mist hover:text-ink"
                >
                  {tl(`nav.${item.key}`)}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <Button asChild size="landing" className="justify-self-end">
          <a href={`#${ENTRY_ID}`} onClick={(event) => followInPageLink(event, onLogin)}>
            {tl('nav.login')}
          </a>
        </Button>
      </div>
    </header>
  )
}
