import { useTranslation } from 'react-i18next'

import { useTheme, type Theme } from '@/lib/theme'
import { cn } from '@/lib/utils'

// Nút Sáng/Tối (DESIGN.md theme-toggle, UX-DR4): cặp nút trong một pill nền panel, có
// `aria-pressed`. Mục đang bật nền mực chữ panel (tối: nền #f2f2f2 chữ gần đen, tức
// primary/primary-foreground): đó là trạng thái bật/tắt nên không dùng mint.

const THEMES: readonly Theme[] = ['light', 'dark']

interface ThemeToggleProps {
  /** `field`: menu toàn màn hiện trường, vùng chạm 48px, pill có viền vì nằm trên panel. */
  size?: 'default' | 'field'
  /** id của nhãn hiện trên màn; không có thì nhóm dùng nhãn ẩn "Giao diện". */
  labelledBy?: string
}

export function ThemeToggle({ size = 'default', labelledBy }: ThemeToggleProps) {
  const { t } = useTranslation()
  const [theme, setTheme] = useTheme()
  const isField = size === 'field'

  return (
    <div
      role="group"
      aria-label={labelledBy ? undefined : t('shell.theme.group')}
      aria-labelledby={labelledBy}
      className={cn(
        'inline-flex shrink-0 gap-0.5 rounded-full bg-panel p-1',
        isField && 'border border-line',
      )}
    >
      {THEMES.map((value) => (
        <button
          key={value}
          type="button"
          aria-pressed={theme === value}
          onClick={() => setTheme(value)}
          className={cn(
            'inline-flex cursor-pointer items-center justify-center rounded-full font-medium text-slate',
            'transition-[background-color,color] duration-(--m-out) ease-control motion-reduce:transition-none',
            'not-aria-pressed:hover:bg-mist not-aria-pressed:hover:text-ink hover:duration-(--m-in)',
            'aria-pressed:bg-primary aria-pressed:text-primary-foreground',
            isField ? 'label-field h-12 min-w-20 px-4' : 'h-11 px-3 text-sm leading-[1.25]',
          )}
        >
          {t(`shell.theme.${value}`)}
        </button>
      ))}
    </div>
  )
}
