import { useLayoutEffect, useRef, type RefObject } from 'react'
import { useTranslation } from 'react-i18next'

import { cn } from '@/lib/utils'

import { GateDevice, LaptopDevice, SweepDevice, type SweepMode } from './flow-devices'
import { flowStepTop } from './flow-model.ts'
import type { HaStore } from './ha-store.ts'
import { FLOW_SECTION_CLASS, PAGE } from './layout.ts'
import { SceneSection, SceneTitle } from './scene'
import { useActiveScene } from './scene-progress.ts'
import { DEVICE_SCENES } from './scenes.ts'
import type { StageMode } from './scroll.ts'

// Khối cảnh 1–3 (story 9.2), như `#quy-trinh` của mockup `.working/scene0` (DOM 432–540, CSS
// 193–363, script 1648–1809).
//
// Chế độ `stage` từ 900px (FlowStageBlock): một khối `card-top-arc` gồm pin dính dưới nav (dòng đếm
// "Bước N / 3" và ba nút bước) rồi ba section 126.67/76.66/126.67svh (tổng 330svh như `.flow`). Chữ
// và thiết bị của mỗi cảnh nằm trong section của cảnh đó (để `inert` đúng), nhưng trên màn hình đứng
// cùng chỗ trong pin như `.stx`/`.dev`: một rãnh `absolute` vượt ra ngoài section chứa khung
// `sticky` trùng hình học pin (kỹ thuật của ha-cards.tsx). Khung của pin và của từng section dùng
// chung một lưới (`.flow__pin`), cột trái giữ chỗ cho dòng đếm, chữ (cao bằng chữ dài nhất, như
// `.stx-wrap` xếp chồng ba thẻ) và danh sách bước, nên chữ và thiết bị khớp vị trí giữa các khung.
// Cảnh đang hiện, nút bước đang bấm và dòng đếm theo `useActiveScene()` (cùng nguồn với `inert`).
//
// Điện thoại và bản tĩnh (FlowStackedScenes): không pin; mỗi section xếp tiêu đề, thân rồi thiết bị
// ngay dưới chữ như layout điện thoại của mockup; bản tĩnh từ 900px hai cột như 9.1. Cảnh 3 tự quét.

/** Pin và khung dính: ngay dưới nav dính (96px từ 900px), cao phần còn lại của khung nhìn. */
const STICKY = 'sticky top-24 h-[calc(100svh-6rem)]'

/** `.flow__pin`: lưới hai cột căn giữa dọc. Mockup đệm trên 104px cho nav trong suốt; ở đây pin đã
 *  nằm dưới nav 96px nên đệm trên còn 8px (máy tính thấp: 0, đệm dưới 28px để tâm khung vẫn trùng
 *  mockup). */
const FRAME =
  'grid h-full grid-cols-[minmax(320px,4.4fr)_7.6fr] items-center gap-[clamp(24px,4vw,64px)] px-[clamp(16px,4vw,48px)] pt-2 pb-12 [@media(max-height:820px)]:pt-0 [@media(max-height:820px)]:pb-7'

/** `.flow__right`: cột thiết bị, cao min(700px, 100svh − 150px). */
const RIGHT = 'relative grid h-[min(700px,calc(100svh-150px))] min-w-0'

/** Giữ chỗ trong cột trái: dòng đếm (14px + cách 24px) và danh sách bước (cách 40px, 3 × 52px). */
const COUNT_SLOT = 'mb-6 h-3.5'
const STEPS_SLOT = 'mt-10 h-[156px]'

/** Rãnh chứa khung dính của chữ + thiết bị mỗi section. Rãnh cảnh 1 bắt đầu đúng mép khối (vào cùng
 *  pin), rãnh cảnh 3 dừng đúng đáy khối (ra cùng pin); rãnh cảnh 2–3 bắt đầu sớm một pin và rãnh cảnh
 *  1–2 kéo dài thêm 100svh, để lúc đổi cảnh cả hai khung đều đang dính và chỉ mờ chéo. */
const TRACK = [
  'top-0 -bottom-[100svh]',
  '-top-[calc(100svh-6rem)] -bottom-[100svh]',
  '-top-[calc(100svh-6rem)] bottom-0',
] as const

/** Thân chữ `.stx p` của mockup: 18px, max-width 40ch = 454px. Font Inter tự host (subset) không đo
 *  được bề rộng "0" nên `ch` rơi về 0,5em (360px); dùng em để giữ đúng bề rộng của mockup. */
const BODY = 'mt-5 max-w-[25.25em] text-lg leading-[1.55] text-pretty text-slate'

/** Chữ `.stx`: mờ dần .25s và trượt 8px. */
const TEXT = 'transition-[opacity,transform] duration-250 ease-control'
/** Thiết bị `.dev`: mờ dần .3s và thu 0,985. */
const DEVICE_MOTION = '[grid-area:1/1] transition-[opacity,transform] duration-300 ease-control'

/** Nút bước (`.steplist button`): số trong vòng tròn, nút đang bấm chữ và vòng mực. */
const STEP_BUTTON =
  'group flex h-[52px] cursor-pointer items-center gap-3.5 border-t border-ash px-1 text-left text-base leading-[1.3] font-medium text-slate transition-colors duration-150 ease-control last:border-b hover:text-ink aria-pressed:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink'
const STEP_NUMBER =
  'grid size-7 shrink-0 place-items-center rounded-full border-[1.5px] border-ash font-mono text-[13px] leading-none font-medium group-aria-pressed:border-ink group-aria-pressed:bg-ink group-aria-pressed:text-panel'

interface FlowTexts {
  /** Tiêu đề, thân, tên bước theo chỉ số cảnh (0..7). */
  titles: readonly string[]
  bodies: readonly string[]
}

/** Cảnh hiện trong khối (1..3): cảnh đang hiện; trước khối là cảnh 1, sau khối là cảnh 3. */
function shownScene(active: number): number {
  if (active >= 1 && active <= 3) return active
  return active === 0 ? 1 : 3
}

function Device({ index, mode, className, on }: { index: number; mode: SweepMode; className?: string; on?: boolean }) {
  if (index === 1) return <LaptopDevice className={className} on={on} />
  if (index === 2) return <GateDevice className={className} on={on} />
  return <SweepDevice className={className} on={on} mode={mode} />
}

interface FlowStageBlockProps extends FlowTexts {
  steps: readonly string[]
  blockRef: RefObject<HTMLDivElement | null>
  /** Pin dính (landing.tsx đọc để tính F). */
  pin: HTMLDivElement | null
  onPin: (element: HTMLDivElement | null) => void
  /** F của khối (landing.tsx ghi sau mỗi khung cuộn). */
  store: HaStore
}

/** Khối cảnh 1–3 ở chế độ `stage` từ 900px. */
export function FlowStageBlock({ titles, bodies, steps, blockRef, pin, onPin, store }: FlowStageBlockProps) {
  const { t } = useTranslation('landing')
  const active = useActiveScene()
  const shown = shownScene(active)
  const texts = useRef<(HTMLDivElement | null)[]>([])

  // Chiều cao chữ dài nhất của ba cảnh (`.stx-wrap` xếp chồng ba thẻ) vào biến `--stx-h` của khối:
  // pin và cả ba khung giữ cùng một chỗ cho chữ, nên tâm dọc của chúng trùng nhau.
  useLayoutEffect(() => {
    const block = blockRef.current
    const elements = texts.current.filter((element): element is HTMLDivElement => element !== null)
    if (!block || elements.length === 0) return
    const update = () => {
      const height = Math.max(...elements.map((element) => element.offsetHeight))
      block.style.setProperty('--stx-h', `${height}px`)
    }
    update()
    const observer = new ResizeObserver(update)
    for (const element of elements) observer.observe(element)
    return () => observer.disconnect()
  }, [blockRef])

  // `goStep` của mockup: cuộn mượt tới giữa phần ba tương ứng của khối.
  const goStep = (position: number) => {
    const block = blockRef.current
    if (!block || !pin) return
    const nav = parseFloat(getComputedStyle(pin).top) || 0
    const stickStart = block.getBoundingClientRect().top + window.scrollY - nav
    window.scrollTo({ top: flowStepTop(stickStart, block.offsetHeight, pin.clientHeight, position), behavior: 'smooth' })
  }

  const sweepMode: SweepMode = { kind: 'scroll', store }

  return (
    <div ref={blockRef} data-flow-block className="relative rounded-t-arc bg-panel">
      <div ref={onPin} data-flow-pin className={STICKY}>
        <div className={FRAME}>
          <div className="min-w-0">
            <p aria-hidden="true" data-flow-count className="mb-6 text-sm leading-none font-medium text-slate tabular-nums">
              {t('flow.count', { n: shown })}
            </p>
            <div className="min-h-[var(--stx-h)]" />
            <div role="group" aria-label={t('flow.stepsLabel')} className="mt-10 grid max-w-[420px]">
              {DEVICE_SCENES.map((index, position) => (
                <button
                  key={index}
                  type="button"
                  aria-pressed={index === shown}
                  onClick={() => goStep(position)}
                  className={STEP_BUTTON}
                >
                  <b aria-hidden="true" className={STEP_NUMBER}>
                    {position + 1}
                  </b>
                  {steps[index]}
                </button>
              ))}
            </div>
          </div>
          <div className={RIGHT} />
        </div>
      </div>
      <div className="-mt-[calc(100svh-6rem)]">
        {DEVICE_SCENES.map((index, position) => {
          // Như mockup: trước khối vẫn thấy cảnh 1, sau khối vẫn thấy cảnh 3 (section đó còn `inert`, focus vẫn ở
          // cảnh đang hiện bên ngoài khối).
          const on = shown === index
          return (
            // Section phủ lên pin: không nhận chuột (nút bước của pin bấm được), chỉ chữ và thiết bị
            // đang hiện nhận chuột.
            <SceneSection
              key={index}
              index={index}
              mode="stage"
              className={cn('pointer-events-none relative', FLOW_SECTION_CLASS[position])}
            >
              <div className={cn('pointer-events-none absolute inset-x-0', TRACK[position])}>
                <div className={STICKY}>
                  <div className={FRAME}>
                    <div className="min-w-0">
                      <div aria-hidden="true" className={COUNT_SLOT} />
                      <div className="min-h-[var(--stx-h)]">
                        <div
                          ref={(element) => {
                            texts.current[position] = element
                          }}
                          data-flow-text={index}
                          data-on={on || undefined}
                          className={cn(TEXT, on ? 'pointer-events-auto' : 'translate-y-2 opacity-0')}
                        >
                          <SceneTitle index={index} sizeClass="display-section max-w-[11em]">
                            {titles[index]}
                          </SceneTitle>
                          <p className={BODY}>{bodies[index]}</p>
                        </div>
                      </div>
                      <div aria-hidden="true" className={STEPS_SLOT} />
                    </div>
                    <div className={RIGHT}>
                      <Device
                        index={index}
                        mode={sweepMode}
                        on={on}
                        className={cn(DEVICE_MOTION, on ? 'pointer-events-auto' : 'scale-[.985] opacity-0')}
                      />
                    </div>
                  </div>
                </div>
              </div>
            </SceneSection>
          )
        })}
      </div>
    </div>
  )
}

/** Cảnh 1–3 trên điện thoại (cả chế độ `stage`) và ở bản tĩnh: section xếp chồng, thiết bị ngay dưới
 *  chữ; từ 900px (bản tĩnh) chữ trái, thiết bị phải. Cảnh 3 tự quét khi hiện ra. */
export function FlowStackedScenes({ titles, bodies, mode }: FlowTexts & { mode: StageMode }) {
  return (
    <div className="rounded-t-3xl bg-panel pb-10 landing:rounded-t-arc landing:pb-0">
      <div className={PAGE}>
        {DEVICE_SCENES.map((index) => (
          <SceneSection
            key={index}
            index={index}
            mode={mode}
            className="grid gap-6 pt-14 pb-2 landing:grid-cols-2 landing:gap-8 landing:py-20"
          >
            <div className="min-w-0">
              <SceneTitle index={index}>{titles[index]}</SceneTitle>
              <p className="mt-2.5 max-w-[38rem] lead text-slate landing:mt-6">{bodies[index]}</p>
            </div>
            <Device index={index} mode={AUTO} />
          </SceneSection>
        ))}
      </div>
    </div>
  )
}

const AUTO: SweepMode = { kind: 'auto' }
