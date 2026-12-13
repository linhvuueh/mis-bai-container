import './i18n.ts'

import { MapPin } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { useTranslation } from 'react-i18next'

import ctaPort from '@/assets/cta-port.jpg'
import { Button } from '@/components/ui/button'
import { useDocumentTitle } from '@/lib/document-title'
import { useForceLightTheme } from '@/lib/theme'
import { cn } from '@/lib/utils'

import { EntryBlock } from './entry-block'
import { FlowStackedScenes, FlowStageBlock } from './flow-block'
import { flowF } from './flow-model.ts'
import { FINAL_FRAME_HEIGHT, FINAL_FRAME_WIDTH, FINAL_FRAMES } from './final-frames.ts'
import { HaStageCard, HaStaticCard } from './ha-cards'
import { createHaStore, useHaValue, type HaStore } from './ha-store.ts'
import { followInPageLink } from './in-page-link.ts'
import { LandingFooter } from './landing-footer'
import { LandingNav } from './landing-nav'
import { CARD, HA_SECTION_CLASS, LANDING_WIDE_QUERY, PAGE, SCROLL_MARGIN } from './layout.ts'
import { FinalFrameSlot, SceneSection, SceneTitle } from './scene'
import { SceneStoreContext } from './scene-progress.ts'
import { createSceneStore } from './scene-store.ts'
import {
  deepLinkTarget,
  ENTRY_ID,
  FINAL_FRAME_SCENES,
  PORT_CARD_ID,
  SCENE_COUNT,
  SCENE_IDS,
  YARD_SCENES,
} from './scenes.ts'
import { sceneProgress, type SectionBox } from './scroll.ts'
import { haQ, haScene, type HaScene } from './stage3d/timeline-ha.ts'
import { StageBoundary } from './stage-boundary'
import { StepList } from './step-list'
import { useDeferredBackground } from './use-deferred-background.ts'
import { useMediaQuery, useStageMode } from './use-stage-mode.ts'

// Renderer 3D (story 9.3, 9.4): chunk riêng chứa `three`, chỉ được tải khi component này render,
// tức chỉ ở chế độ `stage` (đã kiểm WebGL và giảm chuyển động). Một chủ sở hữu renderer cho cả
// pin cảnh 0 và pin cảnh 4–7.
const LandingStage = lazy(() => import('./stage3d/landing-stage'))

/** Renderer 3D: đang tải chunk, đã chạy, hay hỏng (cả hai pin hiện bản tĩnh). */
type StageStatus = 'loading' | 'ready' | 'failed'

// C1 · Landing công khai (story 9.1, UX-DR67–70). Bề mặt: Landing · Chế độ: Thuyết phục · Núm 5/4/3
// (chuyển động 1 ở story này: chưa có 3D) · Theme: luôn sáng (class `light` và `useForceLightTheme`,
// không theo theme-toggle).
//
// Hai chế độ (src/features/landing/stage-mode.ts):
// - `stage` (có WebGL, không giảm chuyển động): sân khấu dính phía sau các cảnh, cảnh cao hơn khung
//   nhìn, tiến độ 0..1 của từng cảnh đọc từ cuộn gốc (scroll.ts) và đưa ra qua SceneStoreContext.
//   Cảnh chưa tới hoặc đã qua đặt `inert`; danh sách bước cho người dùng bàn phím.
// - `no-stage` (bản tĩnh): mỗi cảnh một section, độ dài cuộn bình thường, không sticky, không ảnh
//   sân khấu, không cảnh nào `inert`.
// Các section cảnh liền nhau (khoảng cách nằm trong đệm của section). 9.4 cắm ảnh khung cuối vào
// FinalFrameSlot.
//
// Cảnh 1–3 (story 9.2, flow-block.tsx) như khối `#quy-trinh` của mockup: ở chế độ `stage` từ 900px
// một pin dính (dòng đếm, nút bước) rồi ba section 126.67/76.66/126.67svh, chữ và thiết bị của mỗi
// cảnh nằm trong section của nó nhưng đứng cùng chỗ trong pin và mờ chéo; cảnh 3 quét theo F của
// khối. Điện thoại và bản tĩnh: section xếp chồng, thiết bị dưới chữ, cảnh 3 tự quét.
//
// Cảnh 0 ở chế độ `stage` (story 9.3) theo bố cục ghim của mockup `.working/scene0`: một pin dính
// dưới nav chứa canvas 3D và HUD (`aria-hidden`, tải lazy, xem Scene0Pin), chữ hero nằm thẳng trên
// nền ở nửa trái, khoảng trống 250svh cho camera, rồi nhịp 170svh có thẻ "Bãi tham chiếu" ở đáy.
//
// Cảnh 4–7 ở chế độ `stage` (story 9.4) như khối `#ha-bai` của mockup: một pin dính (canvas + HUD,
// `aria-hidden`) rồi bốn section cao 445/395/395/445svh; thẻ của mỗi cảnh nằm trong section của nó
// (ha-cards.tsx) nhưng đứng cùng một chỗ trong pin và mờ chéo khi đổi cảnh. Canvas là một, chuyển
// giữa pin cảnh 0 và pin cảnh 4–7 (stage3d/landing-stage.tsx). Bản tĩnh: ảnh khung cuối cạnh thẻ.

const MAIN_ID = 'noi-dung'

export default function Landing() {
  const { t } = useTranslation('landing')
  const mode = useStageMode()
  const stage = mode === 'stage'

  const [store] = useState(() => createSceneStore(SCENE_COUNT))
  const scenes = useRef<HTMLDivElement>(null)
  const scene0 = useRef<HTMLDivElement>(null)
  const heroActions = useRef<HTMLDivElement>(null)
  const haBlock = useRef<HTMLDivElement>(null)
  const [haStore] = useState(createHaStore)
  const [scene0Host, setScene0Host] = useState<HTMLDivElement | null>(null)
  const [haHost, setHaHost] = useState<HTMLDivElement | null>(null)
  // Khối cảnh 1–3 (story 9.2): pin dính chỉ có ở chế độ `stage` từ 900px; F của khối vào store riêng.
  const wide = useMediaQuery(LANDING_WIDE_QUERY)
  const flowPinned = stage && wide
  const flowBlock = useRef<HTMLDivElement>(null)
  const [flowPin, setFlowPin] = useState<HTMLDivElement | null>(null)
  const [flowStore] = useState(createHaStore)
  // Trạng thái renderer theo chế độ: đổi chế độ (bật/tắt giảm chuyển động) thì về `loading`.
  const [status, setStatus] = useState<StageStatus>('loading')
  const [statusMode, setStatusMode] = useState(mode)
  if (statusMode !== mode) {
    setStatusMode(mode)
    setStatus('loading')
  }
  const onStageReady = useCallback(() => setStatus((current) => (current === 'failed' ? current : 'ready')), [])
  const onStageError = useCallback(() => setStatus('failed'), [])
  const deepLinked = useRef(false)
  const { ref: entryRef, ready: backgroundReady, trigger: loadBackground } = useDeferredBackground<HTMLElement>()

  useForceLightTheme()
  useDocumentTitle(t('pageTitle'))

  const measure = useCallback(() => {
    if (!stage) {
      store.set({ progress: Array.from({ length: SCENE_COUNT }, () => 0), active: -1 })
      return
    }
    const boxes: SectionBox[] = sceneSections(scenes.current).map((element) => ({
      top: element.getBoundingClientRect().top + window.scrollY,
      height: element.offsetHeight,
    }))
    store.set(sceneProgress(window.scrollY, window.innerHeight, boxes))
    // Q của khối 4–7 cho thẻ cảnh khi renderer chưa chạy (đang tải, lỗi); renderer tự ghi Q đã làm mượt.
    const block = haBlock.current
    const pin = haHost?.parentElement
    if (block && pin && !haStore.isDriven()) {
      const nav = parseFloat(getComputedStyle(pin).top) || 0
      const top = block.getBoundingClientRect().top + window.scrollY
      haStore.set(haQ(window.scrollY, top - nav, block.offsetHeight, pin.clientHeight))
    }
    // F của khối cảnh 1–3 (như `onScroll` của mockup): lượt quét cảnh 3 theo thanh cuộn.
    const flow = flowBlock.current
    if (flow && flowPin) {
      const nav = parseFloat(getComputedStyle(flowPin).top) || 0
      const top = flow.getBoundingClientRect().top + window.scrollY
      flowStore.set(flowF(window.scrollY, top - nav, flow.offsetHeight, flowPin.clientHeight))
    }
  }, [stage, store, haStore, haHost, flowStore, flowPin])

  // Đọc tiến độ sau mỗi khung cuộn (gộp bằng requestAnimationFrame), khi đổi cỡ cửa sổ và khi section
  // đổi chiều cao. Chỉ đọc vị trí cuộn: không preventDefault, không scroll-snap.
  useLayoutEffect(() => {
    measure()
    if (!stage) return
    let frame = 0
    const schedule = () => {
      if (frame) return
      frame = window.requestAnimationFrame(() => {
        frame = 0
        measure()
      })
    }
    window.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule)
    const resize = new ResizeObserver(schedule)
    for (const element of sceneSections(scenes.current)) resize.observe(element)
    return () => {
      window.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
      resize.disconnect()
      if (frame) window.cancelAnimationFrame(frame)
    }
  }, [measure, stage])

  // Tới một neo trong trang: cuộn ngay (không làm mượt), đọc lại tiến độ đồng bộ để cảnh đích hết
  // `inert`, rồi chuyển focus vào tiêu đề của neo (hoặc chính neo nếu nó nhận focus).
  const goTo = useCallback(
    (id: string) => {
      const target = document.getElementById(id)
      if (!target) return
      target.scrollIntoView({ block: 'start' })
      flushSync(measure)
      const focusTarget = target.matches('[data-focus-target]')
        ? target
        : target.querySelector<HTMLElement>('[data-focus-target]')
      focusTarget?.focus({ preventScroll: true })
    },
    [measure],
  )

  const goToLogin = useCallback(() => {
    loadBackground()
    goTo(ENTRY_ID)
  }, [loadBackground, goTo])

  // Mở thẳng bằng neo (`/#nhat-ky`…): sau khi section đã đo, tới neo như bấm link, một lần.
  // `#dang-nhap` gắn ảnh nền ngay như nút "Đăng nhập".
  useEffect(() => {
    if (deepLinked.current) return
    const id = deepLinkTarget(window.location.hash)
    if (!id) {
      deepLinked.current = true
      return
    }
    const frame = window.requestAnimationFrame(() => {
      deepLinked.current = true
      if (id === ENTRY_ID) loadBackground()
      goTo(id)
    })
    return () => window.cancelAnimationFrame(frame)
  }, [goTo, loadBackground])

  const steps = [
    t('scene0.step'),
    t('scene1.step'),
    t('scene2.step'),
    t('scene3.step'),
    t('scene4.step'),
    t('scene5.step'),
    t('scene6.step'),
    t('scene7.step'),
  ]
  const titles = [
    t('scene0.title'),
    t('scene1.title'),
    t('scene2.title'),
    t('scene3.title'),
    t('scene4.title'),
    t('scene5.title'),
    t('scene6.title'),
    t('scene7.title'),
  ]
  const bodies = [
    t('scene0.subline'),
    t('scene1.body'),
    t('scene2.body'),
    t('scene3.body'),
    t('scene4.body'),
    t('scene5.body'),
    t('scene6.body'),
    t('scene7.body'),
  ]
  const finalFrame = (index: number) =>
    !stage && FINAL_FRAME_SCENES.includes(index) ? <FinalFrameSlot scene={index} /> : null

  return (
    <SceneStoreContext value={store}>
      <div className={cn('light min-h-svh bg-canvas text-ink', mode)} data-stage-mode={mode}>
        <a
          href={`#${MAIN_ID}`}
          onClick={(event) => followInPageLink(event, () => goTo(MAIN_ID))}
          className="sr-only rounded-md bg-ink px-4 py-3 font-medium text-panel no-underline focus:not-sr-only focus:fixed focus:top-4 focus:left-4 focus:z-40"
        >
          {t('skipToContent', { ns: 'common' })}
        </a>

        <LandingNav onGo={goTo} onLogin={goToLogin} />

        <main id={MAIN_ID} tabIndex={-1} data-focus-target className={cn(SCROLL_MARGIN, 'focus:outline-none')}>
          {stage && <StepList steps={steps} onGo={(index) => goTo(SCENE_IDS[index])} />}
          {stage && status !== 'failed' && (
            <StageBoundary fallback={null} onError={onStageError}>
              <Suspense fallback={null}>
                <LandingStage
                  scene0Host={scene0Host}
                  haHost={haHost}
                  scene0Section={scene0}
                  heroActions={heroActions}
                  haBlock={haBlock}
                  haStore={haStore}
                  onReady={onStageReady}
                  onError={onStageError}
                />
              </Suspense>
            </StageBoundary>
          )}

          <div ref={scenes}>
            {stage ? (
              /* Cảnh 0, chế độ stage: pin dính (canvas + HUD) và ba nhịp như `.ix` của mockup: hero
                 cao bằng pin, khoảng trống 250svh, nhịp 170svh có thẻ "Bãi tham chiếu" (#bai) ở đáy. */
              <SceneSection index={0} mode={mode}>
                <div ref={scene0} className="relative">
                  <Scene0Pin hostRef={setScene0Host} still={status !== 'ready'} />
                  <div className="relative -mt-[calc(100svh-4rem)] landing:-mt-[calc(100svh-6rem)]">
                    <div
                      className={cn(
                        PAGE,
                        'flex h-[calc(100svh-4rem)] flex-col pt-14 landing:grid landing:h-[calc(100svh-6rem)] landing:grid-cols-2 landing:content-center landing:gap-x-12 landing:pt-0',
                      )}
                    >
                      <div className="min-w-0">
                        <SceneTitle index={0} level={1}>
                          {titles[0]}
                        </SceneTitle>
                        <p className="mt-4 max-w-[32ch] lead text-slate landing:mt-6 landing:max-w-[34ch]">{bodies[0]}</p>
                        <div ref={heroActions} data-hero-actions className="mt-5 flex flex-wrap gap-3 landing:mt-8">
                          <HeroActions onLogin={goToLogin} onGo={goTo} />
                        </div>
                        {/* Chữ tương đương của canvas và HUD (aria-hidden), UX-DR68. */}
                        <p className="sr-only">{t('scene0.hud.srSummary')}</p>
                      </div>
                    </div>
                    <div aria-hidden="true" className="h-[250svh]" />
                    <div className={cn(PAGE, 'flex h-[170svh] items-end pb-[6svh] landing:pb-[12svh]')}>
                      <PortCard />
                    </div>
                  </div>
                </div>
              </SceneSection>
            ) : (
              /* Cảnh 0, bản tĩnh: mở màn và thẻ "Bãi tham chiếu" (#bai). Đệm dưới là khoảng cách tới cảnh 1. */
              <SceneSection index={0} mode={mode} className="pb-20">
                <div
                  className={cn(
                    PAGE,
                    'grid gap-6 pt-12 landing:grid-cols-[minmax(0,44rem)_1fr] landing:pt-20 xl:grid-cols-[minmax(0,52rem)_1fr]',
                  )}
                >
                  <div className="flex min-w-0 flex-col gap-6">
                    <div>
                      <div className={cn(CARD, 'max-w-[44rem] xl:max-w-[52rem]')}>
                        <SceneTitle index={0} level={1}>
                          {titles[0]}
                        </SceneTitle>
                        <p className="mt-4 max-w-[46ch] lead text-slate">{bodies[0]}</p>
                        <div className="mt-8 flex flex-wrap gap-3">
                          <HeroActions onLogin={goToLogin} onGo={goTo} />
                        </div>
                      </div>
                    </div>
                    <PortCard />
                  </div>
                  {finalFrame(0)}
                </div>
              </SceneSection>
            )}

            {/* Cảnh 1–3: thiết bị mô phỏng trong card-top-arc (story 9.2, flow-block.tsx). */}
            {flowPinned ? (
              <FlowStageBlock
                titles={titles}
                bodies={bodies}
                steps={steps}
                blockRef={flowBlock}
                pin={flowPin}
                onPin={setFlowPin}
                store={flowStore}
              />
            ) : (
              <FlowStackedScenes titles={titles} bodies={bodies} mode={mode} />
            )}

            {/* Cảnh 4–7: hạ bãi, bị giữ, xếp tàu, nhật ký. DOM theo thứ tự 4 → 7. */}
            {stage ? (
              /* Khối `#ha-bai` của mockup: pin dính dưới nav (canvas + HUD), bốn section 445/395/395/445svh
                 kéo lên phủ pin. Q của khối = phần cuộn được kể từ lúc pin dính. */
              <div ref={haBlock} data-ha-block className="relative">
                <HaPin hostRef={setHaHost} still={status !== 'ready'} store={haStore} />
                <div className="-mt-[calc(100svh-4rem)] landing:-mt-[calc(100svh-6rem)]">
                  {YARD_SCENES.map((index, position) => (
                    <SceneSection key={index} index={index} mode={mode} className={cn('relative', HA_SECTION_CLASS[position])}>
                      <HaStageCard index={index as HaScene} store={haStore} />
                    </SceneSection>
                  ))}
                </div>
              </div>
            ) : (
              <div className={PAGE}>
                {YARD_SCENES.map((index, position) => (
                  <SceneSection
                    key={index}
                    index={index}
                    mode={mode}
                    className={cn('grid gap-6 py-10 landing:grid-cols-[minmax(0,40rem)_1fr]', position === 0 && 'pt-20')}
                  >
                    <HaStaticCard index={index as HaScene} />
                    {finalFrame(index)}
                  </SceneSection>
                ))}
              </div>
            )}
          </div>

          <EntryBlock blockRef={entryRef} backgroundReady={backgroundReady} overlap={stage} />
        </main>

        <LandingFooter onGo={goTo} />
      </div>
    </SceneStoreContext>
  )
}

/** Hai nút của hero cảnh 0: "Truy cập hệ thống" (cuộn tới khối Vào hệ thống, gắn ảnh nền ngay) và
 *  nút phụ tới đầu quy trình. */
function HeroActions({ onLogin, onGo }: { onLogin: () => void; onGo: (id: string) => void }) {
  const { t } = useTranslation('landing')
  return (
    <>
      <Button asChild size="landing">
        <a href={`#${ENTRY_ID}`} onClick={(event) => followInPageLink(event, onLogin)}>
          {t('scene0.primary')}
        </a>
      </Button>
      <Button asChild size="landing" variant="secondary">
        <a href={`#${SCENE_IDS[1]}`} onClick={(event) => followInPageLink(event, () => onGo(SCENE_IDS[1]))}>
          {t('scene0.secondary')}
        </a>
      </Button>
    </>
  )
}

/** Pin dính của cảnh 0 (chế độ `stage`): nằm ngay dưới nav dính (64px, từ 900px 96px), cao phần
 *  còn lại của khung nhìn, `aria-hidden` (canvas và HUD không mang chữ nào mà thẻ cảnh không có).
 *  Lớp 3D do renderer dùng chung (stage3d/landing-stage.tsx) render vào `hostRef`; lúc đang tải, hoặc
 *  khi tải chunk hay renderer lỗi, hiện bản tĩnh. */
function Scene0Pin({ hostRef, still }: { hostRef: (element: HTMLDivElement | null) => void; still: boolean }) {
  return (
    <div
      aria-hidden="true"
      data-scene0-pin
      className="sticky top-16 h-[calc(100svh-4rem)] overflow-hidden landing:top-24 landing:h-[calc(100svh-6rem)]"
    >
      {still && <Scene0Still />}
      <div ref={hostRef} className="absolute inset-0" />
    </div>
  )
}

/** Pin dính của khối cảnh 4–7 (chế độ `stage`), cùng hình học với pin cảnh 0, `aria-hidden`. Canvas
 *  dùng chung chuyển vào đây khi khối trong khung nhìn. Bản tĩnh: ảnh khung cuối của cảnh đang hiện. */
function HaPin({ hostRef, still, store }: { hostRef: (element: HTMLDivElement | null) => void; still: boolean; store: HaStore }) {
  return (
    <div
      aria-hidden="true"
      data-ha-pin
      className="sticky top-16 h-[calc(100svh-4rem)] overflow-hidden landing:top-24 landing:h-[calc(100svh-6rem)]"
    >
      {still && <HaStill store={store} />}
      <div ref={hostRef} className="absolute inset-0" />
    </div>
  )
}

const sceneOfQ = (Q: number): HaScene => haScene(Q).scene

/** Bản dự phòng của pin 4–7 khi renderer đang tải hoặc lỗi: ảnh khung cuối của cảnh đang hiện, phủ
 *  cả pin, tải lười. Dưới 900px là mặt phẳng nền (không tải ảnh), như bản dự phòng của cảnh 0. */
function HaStill({ store }: { store: HaStore }) {
  const wide = useMediaQuery(LANDING_WIDE_QUERY)
  const scene = useHaValue(store, sceneOfQ)
  if (!wide) return null
  return (
    <img
      src={FINAL_FRAMES[scene]}
      alt=""
      width={FINAL_FRAME_WIDTH}
      height={FINAL_FRAME_HEIGHT}
      loading="lazy"
      decoding="async"
      className="absolute inset-0 block size-full object-cover"
    />
  )
}

/** Bản tĩnh của khung cảnh 0 (ảnh cảng của 9.1) ở đúng chỗ khung 3D lúc q = 0: nửa phải, cách mép
 *  trên khung nhìn 112px, mép dưới 72px, bo 32px. Dưới 900px là mặt phẳng nền (không tải ảnh). */
function Scene0Still() {
  const wide = useMediaQuery(LANDING_WIDE_QUERY)
  if (!wide) return null
  return (
    <img
      src={ctaPort}
      alt=""
      width={1920}
      height={1080}
      decoding="async"
      className="absolute inset-0 block size-full object-cover object-[58%_50%] [clip-path:inset(16px_clamp(16px,4vw,48px)_72px_50%_round_32px)]"
    />
  )
}

/** Thẻ "Bãi tham chiếu" của cảnh 0 (neo #bai). Nhãn mint đánh dấu chỗ đang đứng, không mang nghĩa
 *  trạng thái. Cấu trúc mỗi block và tổng số vị trí lưu bãi còn là giả định (`data-assumed`);
 *  ghi chú cuối thẻ nói rõ. */
function PortCard() {
  const { t } = useTranslation('landing')
  const facts: { label: string; value: string; assumed?: boolean }[] = [
    { label: t('scene0.port.blocksLabel'), value: t('scene0.port.blocksValue') },
    { label: t('scene0.port.slotsPerBlockLabel'), value: t('scene0.port.slotsPerBlockValue'), assumed: true },
    { label: t('scene0.port.slotsLabel'), value: t('scene0.port.slotsValue'), assumed: true },
    { label: t('scene0.port.stsLabel'), value: t('scene0.port.stsValue') },
  ]

  return (
    <article
      id={PORT_CARD_ID}
      aria-labelledby="bai-tieu-de"
      className={cn(CARD, SCROLL_MARGIN, 'max-w-[30rem]')}
    >
      <p className="inline-flex min-h-7 items-center gap-1.5 rounded-full bg-mint py-[3px] pr-2.5 pl-2 label leading-[1.25] text-on-mint">
        <MapPin aria-hidden="true" className="size-[15px]" />
        {t('scene0.port.tag')}
      </p>
      <h2 id="bai-tieu-de" tabIndex={-1} data-focus-target className="mt-4 heading text-ink">
        {t('scene0.port.title')}
      </h2>
      <p className="mt-3 body text-slate">{t('scene0.port.body')}</p>
      <dl aria-label={t('scene0.port.factsLabel')} className="mt-6 grid gap-y-3">
        {facts.map((fact) => (
          <div key={fact.label} className="flex items-baseline justify-between gap-4 border-t border-line pt-3">
            <dt className="body-sm text-muted-foreground">{fact.label}</dt>
            <dd className="title text-right text-ink tabular-nums" data-assumed={fact.assumed || undefined}>
              {fact.value}
            </dd>
          </div>
        ))}
      </dl>
      <p className="mt-4 body-sm text-muted-foreground">{t('scene0.port.note')}</p>
    </article>
  )
}

/** Section của 8 cảnh theo thứ tự DOM. */
function sceneSections(container: HTMLElement | null): HTMLElement[] {
  return container ? Array.from(container.querySelectorAll<HTMLElement>('section[data-scene]')) : []
}
