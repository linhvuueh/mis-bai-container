import type { RefObject } from 'react'
import { Trans, useTranslation } from 'react-i18next'

import { Chip } from '@/components/ui/chip'

import { ANCHOR } from './scene0-stage'

// Lớp 3D của pin cảnh 4–7 (story 9.4, như `#hud4` của mockup): khối chứa canvas (landing-stage.tsx
// chuyển canvas vào đầu khối này khi khối 4–7 trong khung nhìn) và nhãn HUD gắn vào vật thể: thẻ ô
// F5-31-2-3 (cảnh 4), chip "Bị giữ" (cảnh 5, icon lucide kèm chữ, không chấm màu), bốn nhãn nút
// trên vết (cảnh 7). Cả pin `aria-hidden`: ý của các nhãn đã có trong thẻ cảnh.
// Chữ đổi theo cảnh bằng `data-state` (mọi phương án render sẵn), không ghi đè text node của React.

export interface HaLayerRefs {
  rootRef: RefObject<HTMLDivElement | null>
  slotRef: RefObject<HTMLDivElement | null>
  slotMetaRef: RefObject<HTMLDivElement | null>
  holdRef: RefObject<HTMLDivElement | null>
  holdChipRef: RefObject<HTMLDivElement | null>
  nodesRef: RefObject<(HTMLDivElement | null)[]>
}

const ZONE = 'rounded-full bg-ink px-3 py-1.5 text-sm leading-[1.2] font-medium whitespace-nowrap text-panel'

export function HaLayer({ rootRef, slotRef, slotMetaRef, holdRef, holdChipRef, nodesRef }: HaLayerRefs) {
  const { t } = useTranslation('landing')
  const nodes = t('scene7.hud.nodes', { returnObjects: true })
  const bold = { b: <b className="mono-id leading-[1.4] text-ink" /> }

  return (
    <div ref={rootRef} data-ha-stage className="absolute inset-0">
      {/* canvas do port-stage tạo, chèn vào đầu khối này */}
      <div className="pointer-events-none absolute inset-0">
        <div ref={slotRef} className={ANCHOR}>
          <div className="min-w-[190px] translate-x-[14px] -translate-y-1/2 rounded-xl bg-panel px-3.5 py-2.5">
            <div className="font-mono text-base leading-[1.3] font-medium text-ink">{t('scene4.hud.slot')}</div>
            <div ref={slotMetaRef} data-state="lowering" className="group label leading-[1.4] font-normal text-slate">
              <span className="hidden group-data-[state=lowering]:inline">
                <Trans t={t} i18nKey="scene4.hud.lowering" components={bold} />
              </span>
              <span className="hidden group-data-[state=placed]:inline">
                <Trans t={t} i18nKey="scene4.hud.placed" components={bold} />
              </span>
              <span className="hidden group-data-[state=done]:inline">{t('scene4.hud.done')}</span>
            </div>
          </div>
        </div>

        {nodes.map((label, index) => (
          <div
            key={label}
            data-clamp=""
            ref={(el) => {
              nodesRef.current[index] = el
            }}
            className={ANCHOR}
          >
            <div className={`-translate-x-1/2 -translate-y-1/2 ${ZONE} ${index === 1 ? 'font-mono' : ''}`}>{label}</div>
          </div>
        ))}

        <div ref={holdRef} className={ANCHOR}>
          <div ref={holdChipRef} data-state="held" className="group -translate-x-1/2 -translate-y-[140%]">
            <Chip variant="blocked" className="whitespace-nowrap group-data-[state=cleared]:hidden">
              {t('scene5.hud.held')}
            </Chip>
            <Chip variant="success" className="hidden whitespace-nowrap group-data-[state=cleared]:inline-flex">
              {t('scene5.hud.cleared')}
            </Chip>
          </div>
        </div>
      </div>
    </div>
  )
}
