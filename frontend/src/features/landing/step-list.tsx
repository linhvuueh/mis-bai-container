import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { useActiveScene } from './scene-progress.ts'
import { stepCounter } from './scenes.ts'

// Danh sách bước của chế độ `stage` (UX-DR68): lối chuyển cảnh cho người dùng bàn phím, vì cảnh
// chưa tới hoặc đã qua bị `inert`. Mỗi bước là một <button> mang tên cảnh; bấm thì trang cuộn tới
// đầu cảnh, cảnh hết `inert` và focus vào tiêu đề cảnh. Bước của cảnh đang hiện: nền mint (chỗ đang
// đứng), chữ đậm 600 và `aria-current`. Ở mọi bề rộng danh sách ẩn khỏi màn hình (sr-only) cho tới
// khi nhận focus, để không che khung 3D và HUD (story 9.3); khi có focus nó hiện thành cột ở mép
// phải. Bộ đếm "00 / 07" chỉ trang trí (`aria-hidden`), ở góc dưới phải như `.counter` của mockup,
// chỉ từ 900px (mockup ẩn trên điện thoại).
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
    <>
      <p
        aria-hidden="true"
        data-step-counter
        hidden={active < 0}
        className="fixed right-[clamp(16px,4vw,48px)] bottom-[18px] z-20 hidden font-mono text-[13px] leading-none font-medium text-slate tabular-nums landing:block"
      >
        {stepCounter(active, steps.length)}
      </p>
      <nav
        aria-label={t('steps.label')}
        hidden={active < 0 && !focusWithin}
        onFocus={() => setFocusWithin(true)}
        onBlur={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget)) setFocusWithin(false)
        }}
        className="fixed top-1/2 right-[clamp(16px,4vw,48px)] z-20 flex -translate-y-1/2 flex-col items-end gap-2 not-focus-within:sr-only"
      >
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
    </>
  )
}
