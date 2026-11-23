import { useId } from 'react'
import { useTranslation } from 'react-i18next'

import type { BlockOut } from '@/client'
import { BLOCK_SIDES, sideCodes, type BlockSide } from '@/features/blocks/rules'

// Xem trước layout của D9 (UX-DR60), theo dữ liệu đã lưu, đặt như bãi thật của TCTT: dải
// "Cầu tàu" ở trên, cột F1–F12 bên trái và cột H1–H12 bên phải (F1, H1 sát cầu tàu), dải
// "Cổng" ở dưới. Mỗi ô ghi mã block, hướng hàng và khu đặc biệt bằng chữ; không tô màu theo
// loại khu (nền ô dành cho thang lấp đầy của heatmap, story 2.7). Chỉ để xem: không có control.
//
// Mỗi cột là một danh sách có nhãn, đọc theo thứ tự từ cầu tàu xuống cổng. Ô thiếu dữ liệu
// (máy chủ không trả mã đó) ghi "Chưa có". Từ 1280px khung xem trước rộng 22rem cạnh bảng,
// hẹp hơn thì nằm dưới bảng; ô chọn cách xếp theo bề rộng cột (container query).

interface YardPreviewProps {
  blocks: readonly BlockOut[]
}

const SIDE_LABEL_KEYS = {
  F: 'blocks.preview.sideF',
  H: 'blocks.preview.sideH',
} as const satisfies Record<BlockSide, string>

export function YardPreview({ blocks }: YardPreviewProps) {
  const { t } = useTranslation()
  const headingId = useId()
  const byCode = new Map(blocks.map((block) => [block.code, block]))

  return (
    <section aria-labelledby={headingId} className="flex min-w-0 flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h2 id={headingId} className="title">
          {t('blocks.preview.heading')}
        </h2>
        <p className="body-sm text-pretty text-slate">{t('blocks.preview.lead')}</p>
      </div>

      <div data-slot="yard-preview" className="flex flex-col gap-3 rounded-xl bg-panel p-3 sm:p-4">
        <Strip label={t('blocks.preview.berth')} slot="berth" />
        <div className="grid grid-cols-2 gap-3">
          {BLOCK_SIDES.map((side) => (
            <ol
              key={side}
              aria-label={t(SIDE_LABEL_KEYS[side])}
              data-side={side}
              // Container query: ô đổi cách xếp theo bề rộng cột (hai cột luôn rộng bằng nhau).
              className="@container flex min-w-0 flex-col gap-1.5"
            >
              {sideCodes(side).map((code) => (
                <BlockCell key={code} code={code} block={byCode.get(code)} />
              ))}
            </ol>
          ))}
        </div>
        <Strip label={t('blocks.preview.gate')} slot="gate" />
      </div>
    </section>
  )
}

/** Dải mốc của sơ đồ (cầu tàu, cổng): nền mist trung tính, chữ nhãn. */
function Strip({ label, slot }: { label: string; slot: string }) {
  return (
    <p data-slot={`yard-preview-${slot}`} className="label rounded-sm bg-mist px-3 py-2 text-center text-slate">
      {label}
    </p>
  )
}

function BlockCell({ code, block }: { code: string; block: BlockOut | undefined }) {
  const { t } = useTranslation()

  return (
    <li
      data-block={code}
      // Cột hẹp (dưới 12rem): mã một dòng, hướng hàng và khu dòng dưới, ở mọi ô, để ô hai cột
      // cao bằng nhau và F, H cùng số thẳng hàng. Cột rộng: tất cả trên một dòng.
      className="flex min-h-10 min-w-0 flex-col gap-0.5 rounded-sm border border-line px-2.5 py-2 @min-[12rem]:flex-row @min-[12rem]:items-baseline @min-[12rem]:gap-2"
    >
      <span className="mono-id text-ink">{code}</span>
      {block ? (
        <span className="body-sm min-w-0 text-slate">
          <span className="sr-only">, </span>
          {t(`blocks.directions.${block.direction}`)}
          {block.special_zone !== 'NONE' && (
            <>
              <span aria-hidden="true"> · </span>
              <span className="sr-only">, </span>
              <span className="font-medium text-ink">
                {t('blocks.preview.zone', { zone: t(`blocks.zones.${block.special_zone}`) })}
              </span>
            </>
          )}
        </span>
      ) : (
        <span className="body-sm text-muted-foreground">
          <span className="sr-only">, </span>
          {t('blocks.preview.missing')}
        </span>
      )}
    </li>
  )
}
