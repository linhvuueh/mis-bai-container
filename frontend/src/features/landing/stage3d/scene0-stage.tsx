import { Lock, LockOpen } from 'lucide-react'
import { useEffect, useRef, type RefObject } from 'react'
import { Trans, useTranslation } from 'react-i18next'

import { createPortStage, type PortStage } from './port-stage.ts'
import { BLOCK_NAMES, mobileCardTop, scene0Q, smoothFactor, type ClipInset, type LockChipState } from './timeline.ts'

// Cảnh 0 ở chế độ `stage` (story 9.3): canvas 3D và lớp HUD trong pin dính của cảnh 0. Chỉ được nạp
// bằng dynamic import khi landing ở chế độ `stage` (landing.tsx), nên `three` không vào bundle nào
// khác. Chuyển từ mockup `.working/scene0/index.html`: vòng vẽ (dòng 1609–1635) đọc q trong mỗi
// khung rAF, làm mượt `k = 1 - exp(-dt*7)`, chỉ vẽ khi section trong khung nhìn và q đổi.
//
// q tính như mockup, theo phần cuộn được của section trong lúc pin dính (scene0Q): pin dính dưới
// nav từ `top section - nav` tới khi đáy section chạm đáy khung nhìn. Tiến độ theo mốc giữa khung
// nhìn của scroll.ts chỉ dùng cho `inert` và danh sách bước.
//
// Không tạo được renderer (không WebGL2, GPU từ chối) thì `console.warn` và gọi `onError` để
// landing hiện bản tĩnh. Gỡ component thì hủy rAF, listener, ResizeObserver và cả renderer.

const CLIP = 'inset(var(--ct, 0px) var(--cr, 0px) var(--cb, 0px) var(--cl, 0px) round var(--crad, 0px))'

/** Neo HUD: đặt bằng transform theo điểm 3D chiếu lên khung; hiện/ẩn bằng opacity. */
const ANCHOR = 'absolute top-0 left-0 opacity-0 transition-opacity duration-200 ease-linear will-change-[transform,opacity]'

interface Scene0StageProps {
  /** Khối bọc cả section cảnh 0 (pin + chữ): cho vị trí và chiều cao để tính q. */
  sectionRef: RefObject<HTMLElement | null>
  /** Hàng nút hero: trên điện thoại thẻ render bắt đầu ngay dưới hàng này. */
  actionsRef: RefObject<HTMLElement | null>
  onError: (error: unknown) => void
}

export default function Scene0Stage({ sectionRef, actionsRef, onError }: Scene0StageProps) {
  const { t } = useTranslation('landing')
  const rootRef = useRef<HTMLDivElement>(null)
  const lockRef = useRef<HTMLDivElement>(null)
  const chipRef = useRef<HTMLSpanElement>(null)
  const lockTextRef = useRef<HTMLSpanElement>(null)
  const idRef = useRef<HTMLDivElement>(null)
  const quayRef = useRef<HTMLDivElement>(null)
  const gateRef = useRef<HTMLDivElement>(null)
  const blockRefs = useRef<(HTMLDivElement | null)[]>([])
  const live = useRef({ t, onError })

  useEffect(() => {
    live.current = { t, onError }
  })

  useEffect(() => {
    const root = rootRef.current
    const section = sectionRef.current
    const pin = root?.parentElement
    const lock = lockRef.current
    const id = idRef.current
    const quay = quayRef.current
    const gate = gateRef.current
    if (!root || !section || !pin || !lock || !id || !quay || !gate) return

    let stage: PortStage
    try {
      stage = createPortStage()
    } catch (error) {
      console.warn('Không tạo được renderer 3D, dùng bản tĩnh:', error)
      live.current.onError(error)
      return
    }
    stage.canvas.style.clipPath = CLIP
    stage.attachTo(root)

    const lockText = (state: LockChipState, n: number) => {
      const { t: tr } = live.current
      return state === 'locked' ? tr('scene0.hud.locked') : state === 'locking' ? tr('scene0.hud.locking', { n }) : tr('scene0.hud.lockOpen')
    }
    stage.setScene0Hud({
      lock,
      id,
      quay,
      gate,
      blocks: blockRefs.current.filter((el): el is HTMLDivElement => el !== null),
      setLock(state, n) {
        chipRef.current?.setAttribute('data-state', state)
        if (lockTextRef.current) lockTextRef.current.textContent = lockText(state, n)
      },
    })

    /* hình học section, đọc lại khi đổi cỡ */
    const geo = { stickStart: 0, height: 1, pinH: 1, cardTop: 0 }
    let dirty = true
    const measure = () => {
      const navOffset = parseFloat(getComputedStyle(pin).top) || 0
      const height = root.clientHeight
      stage.resize(root.clientWidth, height, navOffset)
      const sectionTop = section.getBoundingClientRect().top + window.scrollY
      geo.stickStart = sectionTop - navOffset
      geo.height = section.offsetHeight
      geo.pinH = height
      const actions = actionsRef.current
      const actionsBottom = actions ? actions.getBoundingClientRect().bottom + window.scrollY - geo.stickStart : null
      geo.cardTop = mobileCardTop(actionsBottom, stage.view.h)
      dirty = true
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(root)
    observer.observe(section)
    window.addEventListener('resize', measure)
    // Phông web nạp xong làm hàng nút hero đổi chỗ (điện thoại: mép trên thẻ render).
    let alive = true
    document.fonts?.ready.then(() => {
      if (alive) measure()
    })

    const applyClip = (clip: ClipInset) => {
      const style = root.style
      style.setProperty('--ct', `${clip.top}px`)
      style.setProperty('--cr', `${clip.right}px`)
      style.setProperty('--cb', `${clip.bottom}px`)
      style.setProperty('--cl', `${clip.left}px`)
      style.setProperty('--crad', `${clip.radius}px`)
    }

    /* vòng vẽ */
    // Khung đầu nhận thẳng q hiện tại: mở/tải lại trang khi đã cuộn vào giữa cảnh 0 thì camera
    // không quét lại từ q = 0.
    const P = { smooth: 0, last: -1, started: false }
    let lastT = performance.now()
    let raf = 0
    let stopped = false
    /** Hỏng giữa chừng (lỗi khi vẽ, mất context WebGL): dừng vòng vẽ, landing hiện bản tĩnh. */
    const fail = (message: string, error: unknown) => {
      if (stopped) return
      stopped = true
      window.cancelAnimationFrame(raf)
      console.warn(message, error)
      live.current.onError(error)
    }
    const onContextLost = (event: Event) => fail('Mất context WebGL, dùng bản tĩnh:', event)
    stage.canvas.addEventListener('webglcontextlost', onContextLost)
    const inView = () => {
      const rect = section.getBoundingClientRect()
      return rect.bottom > 0 && rect.top < window.innerHeight
    }
    const frame = (now: number) => {
      if (stopped) return
      const dt = (now - lastT) / 1000
      lastT = now
      const target = scene0Q(window.scrollY, geo.stickStart, geo.height, geo.pinH)
      if (P.started) P.smooth += (target - P.smooth) * smoothFactor(dt)
      else {
        P.smooth = target
        P.started = true
      }
      if (inView() && (Math.abs(P.smooth - P.last) > 1e-5 || dirty)) {
        try {
          applyClip(stage.updateScene0(P.smooth, { scrolled: window.scrollY - geo.stickStart, cardTop: geo.cardTop }))
          stage.render()
        } catch (error) {
          fail('Renderer 3D lỗi khi vẽ, dùng bản tĩnh:', error)
          return
        }
        P.last = P.smooth
        dirty = false
      }
      raf = window.requestAnimationFrame(frame)
    }
    raf = window.requestAnimationFrame(frame)

    return () => {
      alive = false
      stopped = true
      window.cancelAnimationFrame(raf)
      stage.canvas.removeEventListener('webglcontextlost', onContextLost)
      observer.disconnect()
      window.removeEventListener('resize', measure)
      stage.setScene0Hud(null)
      stage.dispose()
    }
  }, [sectionRef, actionsRef])

  const [codePrefix, ...codeRest] = t('scene0.hud.code').split(' ')

  return (
    <div ref={rootRef} data-scene0-stage className="absolute inset-0">
      {/* canvas do port-stage tạo, chèn vào đầu khối này */}
      <div className="pointer-events-none absolute inset-0" style={{ clipPath: CLIP }}>
        <div ref={lockRef} className={ANCHOR}>
          <span
            ref={chipRef}
            data-state="open"
            className="group inline-flex min-h-7 -translate-x-1/2 -translate-y-[140%] items-center gap-1.5 rounded-full bg-panel py-[3px] pr-2.5 pl-2 label leading-[1.25] whitespace-nowrap text-ink"
          >
            <LockOpen aria-hidden="true" className="size-[15px] shrink-0 text-status-warning-text group-data-[state=locked]:hidden" />
            <Lock aria-hidden="true" className="hidden size-[15px] shrink-0 text-status-success-text group-data-[state=locked]:block" />
            <span ref={lockTextRef}>{t('scene0.hud.lockOpen')}</span>
          </span>
        </div>

        <div ref={idRef} className={ANCHOR}>
          <div className="min-w-[190px] translate-x-[14px] -translate-y-1/2 rounded-xl bg-panel px-3.5 py-2.5">
            <div className="font-mono text-[15px] leading-[1.3] font-medium tracking-[.02em] text-ink">
              {codePrefix}
              {codeRest.map((part, index) => (
                <span key={index} className="ml-[.45em]">
                  {part}
                </span>
              ))}
            </div>
            <div className="label leading-[1.4] font-normal text-slate">
              <Trans t={t} i18nKey="scene0.hud.target" components={{ b: <b className="mono-id leading-[1.4] text-ink" /> }} />
            </div>
          </div>
        </div>

        {BLOCK_NAMES.map((name, index) => (
          <div
            key={name}
            ref={(el) => {
              blockRefs.current[index] = el
            }}
            className={ANCHOR}
          >
            <div className="-translate-x-1/2 -translate-y-1/2 rounded-[6px] bg-panel/85 px-1.5 py-[3px] mono-id leading-none text-ink">
              {name}
            </div>
          </div>
        ))}

        <div ref={quayRef} className={ANCHOR}>
          <div className="-translate-x-1/2 -translate-y-1/2 rounded-full bg-ink px-3 py-1.5 text-sm leading-[1.2] font-medium whitespace-nowrap text-panel">
            {t('scene0.hud.quay')}
          </div>
        </div>
        <div ref={gateRef} className={ANCHOR}>
          <div className="-translate-x-1/2 -translate-y-1/2 rounded-full bg-ink px-3 py-1.5 text-sm leading-[1.2] font-medium whitespace-nowrap text-panel">
            {t('scene0.hud.gate')}
          </div>
        </div>
      </div>
    </div>
  )
}
