import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { useActiveScene } from './scene-progress.ts'
import { stepCounter } from './scenes.ts'

// Danh sách bước của chế độ `stage` (UX-DR68): lối chuyển cảnh cho người dùng bàn phím, vì cảnh
// chưa tới hoặc đã qua bị `inert`. Mỗi bước là một <button> mang tên cảnh; bấm thì trang cuộn tới
// đầu cảnh, cảnh hết `inert` và focus vào tiêu đề cảnh. Bước của cảnh đang hiện: nền mint (chỗ đang
// đứng), chữ đậm 600 và `aria-current`. Bộ đếm "00 / 07" chỉ trang trí (`aria-hidden`).
// Máy tính: cột cố định ở mép phải. Dưới 900px: ẩn khỏi màn hình cho tới khi nhận focus.
// Không cảnh nào hiện (đã cuộn xuống khối "Vào hệ thống") thì ẩn hẳn, trừ khi focus đang ở trong
// danh sách (không để focus rơi về body).

interface StepListProps {
  steps: readonly string[]
  onGo: (index: number) => void
}

export function StepList({ steps, onGo }: StepListProps) {
  const { t } = useTranslation('landing')
  const active = useActiveScene()
  const [focusWithin, setFocusWithin] = useState(false)

  return (
    <nav
      aria-label={t('steps.label')}
      hidden={active < 0 && !focusWithin}
      onFocus={() => setFocusWithin(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setFocusWithin(false)
      }}
      className="fixed top-1/2 right-[clamp(16px,4vw,48px)] z-20 flex -translate-y-1/2 flex-col items-end gap-2 max-landing:not-focus-within:sr-only"
    >
      <p aria-hidden="true" className="rounded-full bg-panel px-3 py-1 label text-slate tabular-nums">
        {stepCounter(active, steps.length)}
      </p>
      <ol className="flex flex-col rounded-3xl bg-panel p-1">
        {steps.map((name, index) => (
          <li key={name}>
            <button
              type="button"
              aria-current={index === active ? 'step' : undefined}
              onClick={() => onGo(index)}
              className="flex h-11 w-full cursor-pointer items-center rounded-full px-4 text-left body-sm font-medium text-slate hover:bg-mist hover:text-ink aria-[current=step]:bg-mint aria-[current=step]:font-semibold aria-[current=step]:text-on-mint"
            >
              {name}
            </button>
          </li>
        ))}
      </ol>
    </nav>
  )
}
