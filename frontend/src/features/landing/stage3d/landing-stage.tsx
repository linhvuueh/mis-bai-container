import { useEffect, useRef, type RefObject } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'

import type { HaStore } from '../ha-store.ts'
import { HaLayer, type HaLayerRefs } from './ha-stage'
import { createPortStage, type PortStage } from './port-stage.ts'
import { CLIP, Scene0Layer, type Scene0LayerRefs } from './scene0-stage'
import { mobileCardTop, scene0Q, smoothFactor, type ClipInset, type LockChipState } from './timeline.ts'
import { haQ } from './timeline-ha.ts'

// Chủ sở hữu duy nhất của renderer 3D trên landing (story 9.4). Chỉ được nạp bằng dynamic import
// khi landing ở chế độ `stage` (landing.tsx), nên `three` không vào bundle nào khác. Một
// `createPortStage()`, một vòng rAF như `frame()` của mockup `.working/scene0/index.html` dòng
// 1609–1635: khối cảnh 4–7 trong khung nhìn thì canvas nằm ở pin 4–7 và chạy `renderHa(Q)`, ngược
// lại canvas về pin cảnh 0 và chạy cảnh 0 theo q. Lớp HUD của hai pin render bằng portal vào chỗ
// landing.tsx dành sẵn trong từng pin (`aria-hidden`).
//
// q cảnh 0 và Q khối 4–7 tính như mockup (`readScroll`, `readScroll4`): phần cuộn được kể từ lúc pin
// dính dưới nav. Cả hai làm mượt `k = 1 - exp(-dt*7)`; khung đầu nhận thẳng giá trị hiện tại (mở trang
// giữa chừng không quét lại từ 0). Q đã làm mượt ghi vào `haStore` để thẻ cảnh 4–7 đổi cùng nhịp.
// Chỉ vẽ khi khối đang xem nằm trong khung nhìn và tiến độ đổi.
//
// Không tạo được renderer, lỗi khi vẽ hay mất context WebGL thì `console.warn` và gọi `onError`:
// landing hiện bản tĩnh cho cả hai pin. Gỡ component thì hủy rAF, listener, ResizeObserver và
// renderer.

interface LandingStageProps {
  /** Chỗ lớp 3D trong pin cảnh 0 và pin cảnh 4–7 (phần tử rỗng do landing.tsx dựng). */
  scene0Host: HTMLElement | null
  haHost: HTMLElement | null
  /** Section cảnh 0 (vị trí, chiều cao để tính q). */
  scene0Section: RefObject<HTMLElement | null>
  /** Hàng nút hero: trên điện thoại thẻ render cảnh 0 bắt đầu ngay dưới hàng này. */
  heroActions: RefObject<HTMLElement | null>
  /** Khối bọc cảnh 4–7 (pin + bốn section). */
  haBlock: RefObject<HTMLElement | null>
  haStore: HaStore
  onReady: () => void
  onError: (error: unknown) => void
}

export default function LandingStage({
  scene0Host,
  haHost,
  scene0Section,
  heroActions,
  haBlock,
  haStore,
  onReady,
  onError,
}: LandingStageProps) {
  const { t } = useTranslation('landing')
  const s0: Scene0LayerRefs = {
    rootRef: useRef<HTMLDivElement>(null),
    lockRef: useRef<HTMLDivElement>(null),
    chipRef: useRef<HTMLSpanElement>(null),
    lockTextRef: useRef<HTMLSpanElement>(null),
    idRef: useRef<HTMLDivElement>(null),
    quayRef: useRef<HTMLDivElement>(null),
    gateRef: useRef<HTMLDivElement>(null),
    blocksRef: useRef<(HTMLDivElement | null)[]>([]),
  }
  const ha: HaLayerRefs = {
    rootRef: useRef<HTMLDivElement>(null),
    slotRef: useRef<HTMLDivElement>(null),
    slotMetaRef: useRef<HTMLDivElement>(null),
    holdRef: useRef<HTMLDivElement>(null),
    holdChipRef: useRef<HTMLDivElement>(null),
    nodesRef: useRef<(HTMLDivElement | null)[]>([]),
  }
  const refs = useRef({ s0, ha })
  const live = useRef({ t, onReady, onError })

  useEffect(() => {
    live.current = { t, onReady, onError }
  })

  useEffect(() => {
    const { s0: r0, ha: rh } = refs.current
    const s0Root = r0.rootRef.current
    const haRoot = rh.rootRef.current
    const s0Pin = scene0Host?.parentElement
    const haPin = haHost?.parentElement
    const section = scene0Section.current
    const block = haBlock.current
    const lock = r0.lockRef.current
    const id = r0.idRef.current
    const quay = r0.quayRef.current
    const gate = r0.gateRef.current
    const slot = rh.slotRef.current
    const hold = rh.holdRef.current
    if (!s0Root || !haRoot || !s0Pin || !haPin || !section || !block || !lock || !id || !quay || !gate || !slot || !hold) return

    let stage: PortStage
    try {
      stage = createPortStage()
    } catch (error) {
      console.warn('Không tạo được renderer 3D, dùng bản tĩnh:', error)
      live.current.onError(error)
      return
    }
    stage.canvas.style.clipPath = CLIP
    stage.attachTo(s0Root)

    const lockText = (state: LockChipState, n: number) => {
      const { t: tr } = live.current
      return state === 'locked' ? tr('scene0.hud.locked') : state === 'locking' ? tr('scene0.hud.locking', { n }) : tr('scene0.hud.lockOpen')
    }
    stage.setScene0Hud({
      lock,
      id,
      quay,
      gate,
      blocks: r0.blocksRef.current.filter((el): el is HTMLDivElement => el !== null),
      setLock(state, n) {
        r0.chipRef.current?.setAttribute('data-state', state)
        if (r0.lockTextRef.current) r0.lockTextRef.current.textContent = lockText(state, n)
      },
    })
    stage.setHaHud({
      slot,
      hold,
      nodes: rh.nodesRef.current.filter((el): el is HTMLDivElement => el !== null),
      setSlotMeta(state) {
        rh.slotMetaRef.current?.setAttribute('data-state', state)
      },
      setHold(state) {
        rh.holdChipRef.current?.setAttribute('data-state', state)
      },
    })
    haStore.setDriven(true)

    /* hình học hai khối, đọc lại khi đổi cỡ */
    const navOf = (pin: HTMLElement) => parseFloat(getComputedStyle(pin).top) || 0
    // Mép bắt đầu dính đọc lại mỗi khung như `ha.offsetTop` của mockup (nội dung phía trên đổi cao
    // mà không làm khối đổi cỡ thì ResizeObserver không báo); phần còn lại đọc khi đổi cỡ.
    const geo0 = { nav: 0, stickStart: 0, height: 1, pinH: 1, cardTop: 0 }
    const geoHa = { nav: 0, stickStart: 0, height: 1, pinH: 1 }
    let dirty0 = true
    let dirtyHa = true
    /** Cỡ canvas theo pin đang chứa nó (hai pin cùng cỡ; resize bỏ qua khi không đổi). */
    const fitCanvas = () => {
      const inHa = stage.canvas.parentElement === haRoot
      const root = inHa ? haRoot : s0Root
      stage.resize(root.clientWidth, root.clientHeight, navOf(inHa ? haPin : s0Pin))
    }
    const measure = () => {
      fitCanvas()
      geo0.nav = navOf(s0Pin)
      geo0.stickStart = section.getBoundingClientRect().top + window.scrollY - geo0.nav
      geo0.height = section.offsetHeight
      geo0.pinH = s0Root.clientHeight
      const actions = heroActions.current
      const actionsBottom = actions ? actions.getBoundingClientRect().bottom + window.scrollY - geo0.stickStart : null
      geo0.cardTop = mobileCardTop(actionsBottom, stage.view.h)
      geoHa.nav = navOf(haPin)
      geoHa.stickStart = block.getBoundingClientRect().top + window.scrollY - geoHa.nav
      geoHa.height = block.offsetHeight
      geoHa.pinH = haRoot.clientHeight
      dirty0 = true
      dirtyHa = true
    }
    measure()
    const observer = new ResizeObserver(measure)
    for (const element of [s0Root, haRoot, section, block]) observer.observe(element)
    window.addEventListener('resize', measure)
    // Phông web nạp xong làm hàng nút hero đổi chỗ (điện thoại: mép trên thẻ render).
    let alive = true
    document.fonts?.ready.then(() => {
      if (alive) measure()
    })

    const applyClip = (clip: ClipInset) => {
      const style = s0Root.style
      style.setProperty('--ct', `${clip.top}px`)
      style.setProperty('--cr', `${clip.right}px`)
      style.setProperty('--cb', `${clip.bottom}px`)
      style.setProperty('--cl', `${clip.left}px`)
      style.setProperty('--crad', `${clip.radius}px`)
    }

    /* vòng vẽ: một renderer, canvas chuyển giữa pin cảnh 0 và pin cảnh 4–7 */
    const P0 = { smooth: 0, last: -1, started: false }
    const P4 = { smooth: 0, last: -1, started: false }
    let lastT = performance.now()
    let raf = 0
    let stopped = false
    /** `onReady` gọi một lần, sau lần vẽ đầu thành công (bản tĩnh chỉ gỡ khi canvas đã có hình). */
    let ready = false
    const markReady = () => {
      if (ready) return
      ready = true
      live.current.onReady()
    }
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
    /** Khối trong khung nhìn; kèm cập nhật mép bắt đầu dính (tọa độ trang) của khối đó. */
    const inView = (element: HTMLElement, geo: { nav: number; stickStart: number }) => {
      const rect = element.getBoundingClientRect()
      geo.stickStart = rect.top + window.scrollY - geo.nav
      return rect.bottom > 0 && rect.top < window.innerHeight
    }
    const smooth = (P: { smooth: number; started: boolean }, target: number, k: number) => {
      if (P.started) P.smooth += (target - P.smooth) * k
      else {
        P.smooth = target
        P.started = true
      }
    }
    const frame = (now: number) => {
      if (stopped) return
      const k = smoothFactor((now - lastT) / 1000)
      lastT = now
      try {
        if (inView(block, geoHa)) {
          if (stage.canvas.parentElement !== haRoot) {
            stage.attachTo(haRoot)
            fitCanvas()
            P4.last = -1
          }
          smooth(P4, haQ(window.scrollY, geoHa.stickStart, geoHa.height, geoHa.pinH), k)
          if (Math.abs(P4.smooth - P4.last) > 1e-5 || dirtyHa) {
            stage.updateHa(P4.smooth)
            stage.render()
            markReady()
            P4.last = P4.smooth
            dirtyHa = false
            dirty0 = true
          }
          haStore.set(P4.smooth)
        } else {
          if (stage.canvas.parentElement !== s0Root) {
            stage.attachTo(s0Root)
            fitCanvas()
            dirty0 = true
          }
          const sectionInView = inView(section, geo0)
          smooth(P0, scene0Q(window.scrollY, geo0.stickStart, geo0.height, geo0.pinH), k)
          if (sectionInView && (Math.abs(P0.smooth - P0.last) > 1e-5 || dirty0)) {
            applyClip(stage.updateScene0(P0.smooth, { scrolled: window.scrollY - geo0.stickStart, cardTop: geo0.cardTop }))
            stage.render()
            markReady()
            P0.last = P0.smooth
            dirty0 = false
          }
        }
      } catch (error) {
        fail('Renderer 3D lỗi khi vẽ, dùng bản tĩnh:', error)
        return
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
      haStore.setDriven(false)
      stage.setScene0Hud(null)
      stage.setHaHud(null)
      stage.dispose()
    }
  }, [scene0Host, haHost, scene0Section, heroActions, haBlock, haStore])

  return (
    <>
      {scene0Host && createPortal(<Scene0Layer {...s0} />, scene0Host)}
      {haHost && createPortal(<HaLayer {...ha} />, haHost)}
    </>
  )
}
