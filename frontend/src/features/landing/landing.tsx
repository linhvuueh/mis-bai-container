import './i18n.ts'

import { MapPin } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { useTranslation } from 'react-i18next'

import { Button } from '@/components/ui/button'
import { useDocumentTitle } from '@/lib/document-title'
import { useForceLightTheme } from '@/lib/theme'
import { cn } from '@/lib/utils'

import { EntryBlock } from './entry-block'
import { followInPageLink } from './in-page-link.ts'
import { LandingFooter } from './landing-footer'
import { LandingNav } from './landing-nav'
import { CARD, PAGE, SCROLL_MARGIN } from './layout.ts'
import { DeviceSlot, FinalFrameSlot, SceneSection, SceneTitle } from './scene'
import { SceneStoreContext } from './scene-progress.ts'
import { createSceneStore } from './scene-store.ts'
import {
  deepLinkTarget,
  DEVICE_SCENES,
  ENTRY_ID,
  FINAL_FRAME_SCENES,
  LOG_LINE_COUNT,
  PORT_CARD_ID,
  SCENE_COUNT,
  SCENE_IDS,
  YARD_SCENES,
} from './scenes.ts'
import { sceneProgress, type SectionBox } from './scroll.ts'
import { Stage } from './stage'
import { StepList } from './step-list'
import { useDeferredBackground } from './use-deferred-background.ts'
import { useStageMode } from './use-stage-mode.ts'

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
// Các section cảnh liền nhau (khoảng cách nằm trong đệm của section). Story này không tải `three`;
// 9.2–9.4 cắm vào DeviceSlot, Stage `renderer`, FinalFrameSlot.

const MAIN_ID = 'noi-dung'

export default function Landing() {
  const { t } = useTranslation('landing')
  const mode = useStageMode()
  const stage = mode === 'stage'

  const [store] = useState(() => createSceneStore(SCENE_COUNT))
  const scenes = useRef<HTMLDivElement>(null)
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
  }, [stage, store])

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
  const lastScene = SCENE_COUNT - 1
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

          <div className={cn(stage && 'relative')}>
            {stage && <Stage />}

            <div ref={scenes} className={cn(stage && 'relative -mt-[100svh]')}>
              {/* Cảnh 0: mở màn và thẻ "Bãi tham chiếu" (#bai). Đệm dưới là khoảng cách tới cảnh 1. */}
              <SceneSection index={0} mode={mode} className="pb-20">
                <div
                  className={cn(
                    PAGE,
                    !stage &&
                      'grid gap-6 pt-12 landing:grid-cols-[minmax(0,44rem)_1fr] landing:pt-20 xl:grid-cols-[minmax(0,52rem)_1fr]',
                  )}
                >
                  <div className="flex min-w-0 flex-col gap-6">
                    <div
                      className={cn(
                        stage && 'flex min-h-[calc(100svh-4rem)] flex-col justify-center py-8 landing:min-h-[calc(100svh-6rem)]',
                      )}
                    >
                      <div className={cn(CARD, 'max-w-[44rem] xl:max-w-[52rem]')}>
                        <SceneTitle index={0} level={1}>
                          {titles[0]}
                        </SceneTitle>
                        <p className="mt-4 max-w-[46ch] lead text-slate">{bodies[0]}</p>
                        <div className="mt-8 flex flex-wrap gap-3">
                          <Button asChild size="landing">
                            <a href={`#${ENTRY_ID}`} onClick={(event) => followInPageLink(event, goToLogin)}>
                              {t('scene0.primary')}
                            </a>
                          </Button>
                          <Button asChild size="landing" variant="secondary">
                            <a href={`#${SCENE_IDS[1]}`} onClick={(event) => followInPageLink(event, () => goTo(SCENE_IDS[1]))}>
                              {t('scene0.secondary')}
                            </a>
                          </Button>
                        </div>
                      </div>
                    </div>
                    {stage && <div aria-hidden="true" className="h-[30svh]" />}
                    <PortCard />
                    {stage && <div aria-hidden="true" className="h-[20svh]" />}
                  </div>
                  {finalFrame(0)}
                </div>
              </SceneSection>

              {/* Cảnh 1–3: thẻ chữ trong card-top-arc, chỗ trống cho thiết bị mô phỏng (9.2). */}
              <div className="rounded-t-3xl bg-panel landing:rounded-t-arc">
                <div className={PAGE}>
                  {DEVICE_SCENES.map((index) => (
                    <SceneSection
                      key={index}
                      index={index}
                      mode={mode}
                      className={cn('grid gap-8 py-16 landing:grid-cols-2 landing:py-20', stage && 'min-h-[140svh] content-start')}
                    >
                      <div className={cn('min-w-0', stage && 'sticky top-24 self-start landing:top-32')}>
                        <SceneTitle index={index}>{titles[index]}</SceneTitle>
                        <p className="mt-6 max-w-[38rem] lead text-slate">{bodies[index]}</p>
                      </div>
                      <DeviceSlot scene={index} />
                    </SceneSection>
                  ))}
                </div>
              </div>

              {/* Cảnh 4–7: hạ bãi, bị giữ, xếp tàu, nhật ký. DOM theo thứ tự 4 → 7. */}
              <div className={PAGE}>
                {YARD_SCENES.map((index, position) => (
                  <SceneSection
                    key={index}
                    index={index}
                    mode={mode}
                    className={cn(
                      stage
                        ? 'flex min-h-[140svh] flex-col py-16 max-landing:justify-end'
                        : cn('grid gap-6 py-10 landing:grid-cols-[minmax(0,40rem)_1fr]', position === 0 && 'pt-20'),
                    )}
                  >
                    <div
                      className={cn(
                        CARD,
                        'min-w-0 max-w-[40rem]',
                        stage && (index === lastScene ? 'landing:sticky landing:top-32' : 'sticky max-landing:bottom-4 landing:top-32'),
                      )}
                    >
                      <SceneTitle index={index}>{titles[index]}</SceneTitle>
                      <p className="mt-4 lead text-slate">{bodies[index]}</p>
                      {index === lastScene && <TraceLog />}
                    </div>
                    {finalFrame(index)}
                  </SceneSection>
                ))}
              </div>
            </div>
          </div>

          <EntryBlock blockRef={entryRef} backgroundReady={backgroundReady} />
        </main>

        <LandingFooter onGo={goTo} />
      </div>
    </SceneStoreContext>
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

/** Mười dòng nhật ký (LOG_LINE_COUNT) của container nhân vật (cảnh 7), đủ cả mười ở cả hai chế độ;
 *  hiệu ứng sáng dần theo đoạn đường thuộc 9.4. Mốc giờ là dữ liệu minh họa nên dùng <span>, không
 *  <time dateTime>. */
function TraceLog() {
  const { t } = useTranslation('landing')
  const lines = t('scene7.log', { returnObjects: true }).slice(0, LOG_LINE_COUNT)

  return (
    <ol aria-label={t('scene7.logLabel')} className="mt-6 flex flex-col">
      {lines.map((line, index) => (
        <li
          key={index}
          className="grid grid-cols-[6.5rem_1fr] gap-3 border-t border-line py-1.5 body-sm text-ink"
        >
          <span className="mono-id leading-[1.5] text-muted-foreground">{line.time}</span>
          <span>{line.text}</span>
        </li>
      ))}
    </ol>
  )
}

/** Section của 8 cảnh theo thứ tự DOM. */
function sceneSections(container: HTMLElement | null): HTMLElement[] {
  return container ? Array.from(container.querySelectorAll<HTMLElement>('section[data-scene]')) : []
}
