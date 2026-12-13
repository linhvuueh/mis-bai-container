import { Lock, LockOpen } from 'lucide-react'
import type { RefObject } from 'react'
import { Trans, useTranslation } from 'react-i18next'

import { BLOCK_NAMES } from './timeline.ts'

// Lớp 3D của pin cảnh 0 (story 9.3; 9.4 tách khỏi vòng vẽ): khối chứa canvas (canvas do port-stage
// tạo, landing-stage.tsx chèn vào đầu khối này khi khối cảnh 4–7 không trong khung nhìn) và lớp HUD
// gắn vào vật thể. Cả hai cắt theo inset clip `--ct/--cr/--cb/--cl/--crad` mà vòng vẽ đặt trên
// `[data-scene0-stage]`. Không tự tạo renderer: landing-stage.tsx là chủ sở hữu duy nhất và render
// khối này vào pin cảnh 0 bằng portal.

export const CLIP = 'inset(var(--ct, 0px) var(--cr, 0px) var(--cb, 0px) var(--cl, 0px) round var(--crad, 0px))'

/** Neo HUD: đặt bằng transform theo điểm 3D chiếu lên khung; hiện/ẩn bằng opacity. */
export const ANCHOR = 'absolute top-0 left-0 opacity-0 transition-opacity duration-200 ease-linear will-change-[transform,opacity]'

export interface Scene0LayerRefs {
  rootRef: RefObject<HTMLDivElement | null>
  lockRef: RefObject<HTMLDivElement | null>
  chipRef: RefObject<HTMLSpanElement | null>
  lockTextRef: RefObject<HTMLSpanElement | null>
  idRef: RefObject<HTMLDivElement | null>
  quayRef: RefObject<HTMLDivElement | null>
  gateRef: RefObject<HTMLDivElement | null>
  blocksRef: RefObject<(HTMLDivElement | null)[]>
}

export function Scene0Layer({ rootRef, lockRef, chipRef, lockTextRef, idRef, quayRef, gateRef, blocksRef }: Scene0LayerRefs) {
  const { t } = useTranslation('landing')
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
              blocksRef.current[index] = el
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
