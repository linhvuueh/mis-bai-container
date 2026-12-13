import type { ReactNode } from 'react'

import { cn } from '@/lib/utils'

import { FINAL_FRAME_HEIGHT, FINAL_FRAME_WIDTH, FINAL_FRAMES } from './final-frames.ts'
import { SCROLL_MARGIN } from './layout.ts'
import { useActiveScene } from './scene-progress.ts'
import { SCENE_IDS, sceneTitleId } from './scenes.ts'
import { isSceneInert, type StageMode } from './scroll.ts'

// Khung của một cảnh landing: section có neo riêng, tên vùng là tiêu đề cảnh, `inert` khi cảnh
// chưa tới hoặc đã qua (chỉ chế độ `stage`, đọc cảnh đang hiện từ SceneStoreContext). Tiêu đề nhận
// focus khi bấm bước hay link trong trang. Các section liền nhau: khoảng cách giữa cảnh nằm trong
// đệm của chính section, để mốc cuộn không rơi vào khe (src/features/landing/scroll.ts).

interface SceneSectionProps {
  index: number
  mode: StageMode
  className?: string
  children: ReactNode
}

export function SceneSection({ index, mode, className, children }: SceneSectionProps) {
  const active = useActiveScene()
  return (
    <section
      id={SCENE_IDS[index]}
      inert={isSceneInert(mode, active, index)}
      data-scene={index}
      aria-labelledby={sceneTitleId(index)}
      className={cn(SCROLL_MARGIN, className)}
    >
      {children}
    </section>
  )
}

interface SceneTitleProps {
  index: number
  /** Cảnh 0 là h1 của trang. */
  level?: 1 | 2
  /** Cỡ chữ thay cho `display-section` (thẻ cảnh 4–7 trong pin, story 9.4). */
  sizeClass?: string
  children: ReactNode
}

export function SceneTitle({ index, level = 2, sizeClass, children }: SceneTitleProps) {
  const Heading = level === 1 ? 'h1' : 'h2'
  return (
    <Heading
      id={sceneTitleId(index)}
      tabIndex={-1}
      data-focus-target
      className={cn(level === 1 ? 'display-hero' : (sizeClass ?? 'display-section'), 'text-ink')}
    >
      {children}
    </Heading>
  )
}

/** Ảnh khung cuối của cảnh 0 và 4–7 ở bản tĩnh `.no-stage` (FINAL_FRAME_SCENES, story 9.4): ảnh
 *  trang trí (`alt=""`, ý đã có trong thẻ chữ bên cạnh), tải lười, bo góc như card-landing. */
export function FinalFrameSlot({ scene }: { scene: number }) {
  const src = FINAL_FRAMES[scene]
  if (!src) return null
  return (
    <img
      src={src}
      alt=""
      width={FINAL_FRAME_WIDTH}
      height={FINAL_FRAME_HEIGHT}
      loading="lazy"
      decoding="async"
      data-final-frame={scene}
      className="block h-auto w-full min-w-0 self-start rounded-2xl landing:rounded-3xl"
    />
  )
}

/** Chỗ thiết bị mô phỏng của cảnh 1–3 trong `card-top-arc` (DEVICE_SCENES). Story 9.2 lắp
 *  `<figure>`; 9.1 để trống. */
export function DeviceSlot({ scene }: { scene: number }) {
  return <div data-device-slot={scene} aria-hidden="true" className="hidden min-h-96 landing:block" />
}
