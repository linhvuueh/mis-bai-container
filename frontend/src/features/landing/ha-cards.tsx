import { ArrowRight, Check, Clock, Minus, X, type LucideIcon } from 'lucide-react'
import { useCallback, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { Chip, type ChipVariant } from '@/components/ui/chip'
import { cn } from '@/lib/utils'

import { useHaValue, type HaStore } from './ha-store.ts'
import { CARD } from './layout.ts'
import { SceneTitle } from './scene'
import { useActiveScene } from './scene-progress.ts'
import {
  haCard,
  haSubQ,
  TRACE7_AT,
  VOYAGE_TOTAL,
  type HaCards,
  type HaScene,
  type HoldState,
  type LogLine,
  type StepState,
} from './stage3d/timeline-ha.ts'

// Thẻ cảnh 4–7 (story 9.4): tiêu đề, thân và widget chuyển từ mockup `.working/scene0` (`.ha__card`,
// `.cabin`, `.cond`, `.route`, `.log`, `.trace`). Trạng thái widget suy ra từ Q của khối
// (stage3d/timeline-ha.ts `haCard`), cùng Q với renderer 3D (ha-store.ts), nên thẻ và khung hình đổi
// cùng nhịp. Bản tĩnh `no-stage` hiện widget ở trạng thái cuối cảnh (q = 1).
//
// Mỗi thẻ nằm trong SceneSection của cảnh đó (để `inert` đúng) nhưng trên màn hình đứng cùng một chỗ
// trong pin như `.ha__card`: một rãnh `absolute` vượt ra ngoài section chứa khung `sticky` trùng hình
// học pin (dưới nav, cao 100svh − nav). Rãnh cảnh 4 bắt đầu đúng mép khối (vào cùng pin), rãnh cảnh
// 7 dừng đúng đáy khối (ra cùng pin); rãnh cảnh 5–7 bắt đầu sớm một pin và rãnh cảnh 4–6 kéo dài
// thêm 100svh, để lúc đổi cảnh cả hai thẻ đều đang dính và chỉ mờ chéo (opacity .3s).
//
// Sửa lỗi mock: ✓ ✕ – và chấm màu đổi sang icon lucide kèm chữ (chip dùng `Chip`); màu trạng thái
// lấy từ token bảng C; widget `aria-hidden`, không `aria-live` (ý đã có trong thân thẻ). Riêng mười
// dòng nhật ký cảnh 7 là nội dung đọc được (danh sách có tên), như bản tĩnh của 9.1.

const TRACK = [
  'top-0 -bottom-[100svh]',
  '-top-[calc(100svh-4rem)] -bottom-[100svh] landing:-top-[calc(100svh-6rem)]',
  '-top-[calc(100svh-4rem)] -bottom-[100svh] landing:-top-[calc(100svh-6rem)]',
  '-top-[calc(100svh-4rem)] bottom-0 landing:-top-[calc(100svh-6rem)]',
] as const

/** `.ha__card`: máy tính ở lề trái giữa chiều cao, rộng min(440px, 40vw); dưới 900px ở đáy, cách
 *  lề 12px. */
const STAGE_CARD =
  'absolute right-3 bottom-3 left-3 z-[2] rounded-2xl bg-panel px-[18px] pt-[18px] pb-3 transition-opacity duration-300 ease-control landing:top-1/2 landing:right-auto landing:bottom-auto landing:left-[clamp(16px,4vw,48px)] landing:w-[min(440px,40vw)] landing:-translate-y-1/2 landing:rounded-3xl landing:px-7 landing:pt-7 landing:pb-5'

/** Tiêu đề thẻ: Anton clamp(34px, 3.4vw, 52px); dưới 900px không dưới 30px (sàn của Anton). */
const STAGE_TITLE = 'font-display text-[clamp(30px,7vw,34px)] leading-[1.2] font-normal text-balance landing:text-[clamp(34px,3.4vw,52px)]'

/** Khung nền của cabin và bảng điều kiện (`.cabin`, `.cond`). */
const PANEL =
  'grid gap-2.5 rounded-[18px] border border-line bg-mist px-4 py-3.5 max-landing:gap-2 max-landing:px-3 max-landing:py-2.5'

/** Thẻ cảnh 4–7 ở chế độ `stage`, đặt trong SceneSection của cảnh. Thẻ nào hiện lấy theo cảnh đang
 *  hiện (cùng nguồn với `inert`, scroll.ts), để thẻ thấy được luôn là thẻ dùng được; trạng thái widget
 *  lấy theo Q của khối (cùng nhịp renderer). */
export function HaStageCard({ index, store }: { index: HaScene; store: HaStore }) {
  const select = useCallback((Q: number) => haCard(index, haSubQ(Q, index)), [index])
  const card = useHaValue(store, select)
  const on = useActiveScene() === index

  return (
    <div className={cn('pointer-events-none absolute inset-x-0', TRACK[index - 4])}>
      <div className="sticky top-16 h-[calc(100svh-4rem)] landing:top-24 landing:h-[calc(100svh-6rem)]">
        <div data-ha-card={index} data-on={on || undefined} className={cn(STAGE_CARD, on ? 'pointer-events-auto' : 'opacity-0')}>
          <CardContent index={index} card={card} stage />
        </div>
      </div>
    </div>
  )
}

/** Thẻ cảnh 4–7 của bản tĩnh: card-landing, widget ở trạng thái cuối cảnh. */
export function HaStaticCard({ index }: { index: HaScene }) {
  return (
    <div data-ha-card={index} className={cn(CARD, 'min-w-0 max-w-[40rem]')}>
      <CardContent index={index} card={haCard(index, 1)} stage={false} />
    </div>
  )
}

function CardContent<S extends HaScene>({ index, card, stage }: { index: S; card: HaCards[S]; stage: boolean }) {
  const { t } = useTranslation('landing')
  const texts: Record<HaScene, { title: string; body: string }> = {
    4: { title: t('scene4.title'), body: t('scene4.body') },
    5: { title: t('scene5.title'), body: t('scene5.body') },
    6: { title: t('scene6.title'), body: t('scene6.body') },
    7: { title: t('scene7.title'), body: t('scene7.body') },
  }
  const { title, body } = texts[index]
  return (
    <>
      <SceneTitle index={index} sizeClass={stage ? STAGE_TITLE : undefined}>
        {title}
      </SceneTitle>
      {stage ? (
        // Dưới 900px mockup ẩn thân thẻ; ở đây chỉ ẩn khỏi màn hình, trình đọc màn hình vẫn đọc.
        <p className="mt-2 mb-[18px] text-base leading-[1.55] text-slate max-landing:sr-only landing:mt-3.5">{body}</p>
      ) : (
        <p className="mt-4 lead text-slate">{body}</p>
      )}
      <div className={stage ? 'max-landing:mt-2' : 'mt-6'}>
        <Widget index={index} card={card} stage={stage} />
      </div>
    </>
  )
}

function Widget<S extends HaScene>({ index, card, stage }: { index: S; card: HaCards[S]; stage: boolean }) {
  if (index === 4) return <Scene4Widget card={card as HaCards[4]} stage={stage} />
  if (index === 5) return <Scene5Widget card={card as HaCards[5]} stage={stage} />
  if (index === 6) return <Scene6Widget card={card as HaCards[6]} stage={stage} />
  return <TraceLog card={card as HaCards[7]} stage={stage} />
}

/* ---------- cảnh 4: cabin RTG-07 ---------- */

function Scene4Widget({ card, stage }: { card: HaCards[4]; stage: boolean }) {
  const { t } = useTranslation('landing')
  const states = t('scene4.cabin.states', { returnObjects: true })
  return (
    <div aria-hidden="true">
      <div className={PANEL}>
        <div className="flex items-baseline justify-between gap-2 text-sm leading-[1.5]">
          <b className="font-semibold">{t('scene4.cabin.machine')}</b>
          <span className="mono-id text-slate">{t('scene4.cabin.order')}</span>
        </div>
        <div className="flex items-center gap-2.5 text-[15px] leading-[1.5]">
          <span className="font-mono">{t('scene4.cabin.from')}</span>
          <ArrowRight aria-hidden="true" className="size-4 shrink-0 text-slate" />
          <b className="font-mono text-[17px] font-medium">{t('scene4.cabin.to')}</b>
        </div>
        <ol className="grid grid-cols-3 gap-1.5">
          {states.map((label, index) => (
            <li
              key={label}
              className={cn(
                'rounded-md px-1 py-[7px] text-center text-[13px] leading-[1.3] transition-colors duration-250 ease-control',
                stepClass(card.cabin[index], 'bg-ink text-panel', 'bg-canvas text-ink', 'bg-canvas text-muted-foreground'),
              )}
            >
              {label}
            </li>
          ))}
        </ol>
        <ActionBar done={card.done}>{card.done ? t('scene4.cabin.completed') : t('scene4.cabin.complete')}</ActionBar>
      </div>
      <LogList lines={t('scene4.log', { returnObjects: true })} states={card.log} hideOnPhone={(index) => stage && index < 2} />
    </div>
  )
}

/* ---------- cảnh 5: kiểm chuyến, bị giữ ---------- */

const HOLD_CHIP: Record<HoldState, ChipVariant> = { checking: 'pending', held: 'blocked', cleared: 'success' }
const HOLD_ROW: Record<HoldState, CondStatus> = { checking: 'checking', held: 'fail', cleared: 'pass' }

function Scene5Widget({ card, stage }: { card: HaCards[5]; stage: boolean }) {
  const { t } = useTranslation('landing')
  const log = t('scene5.log', { returnObjects: true })
  return (
    <div aria-hidden="true">
      <div className={PANEL}>
        <div className="flex items-center justify-between gap-2">
          <b className="font-mono text-[17px] leading-[1.3] font-medium">{t('scene5.cond.code')}</b>
          <Chip variant={HOLD_CHIP[card.hold]} className="shrink-0">
            {t(`scene5.cond.badge.${card.hold}`)}
          </Chip>
        </div>
        <p className="text-sm leading-[1.5] text-slate">
          {t('scene5.cond.voyage')}{' '}
          <b className="font-semibold text-ink tabular-nums">{t('scene5.cond.count', { n: card.count, total: VOYAGE_TOTAL })}</b>{' '}
          {t(`scene5.cond.unit.${card.unit}`)}
        </p>
        <ul className="grid">
          <CondRow status={HOLD_ROW[card.hold]} label={t('scene5.cond.customs')} value={t(`scene5.cond.customsValue.${card.hold}`)} />
          <CondRow status="pass" label={t('scene5.cond.vgm')} value={t('scene5.cond.vgmValue')} />
          <CondRow status="pass" label={t('scene5.cond.seal')} value={t('scene5.cond.sealValue')} mono />
          <CondRow status="na" label={t('scene5.cond.imdg')} value={t('scene5.cond.imdgValue')} />
        </ul>
      </div>
      <LogList lines={log} states={card.log} hideOnPhone={(index) => stage && index < log.length - 1} />
    </div>
  )
}

/* ---------- cảnh 6: duyệt kế hoạch, đường ra tàu ---------- */

function Scene6Widget({ card, stage }: { card: HaCards[6]; stage: boolean }) {
  const { t } = useTranslation('landing')
  const route = t('scene6.route', { returnObjects: true })
  const log = t('scene6.log', { returnObjects: true })
  return (
    <div aria-hidden="true">
      <div className={PANEL}>
        <b className="text-[17px] leading-[1.3] font-medium">{t('scene6.plan.title')}</b>
        <ul className="grid">
          <CondRow status="pass" label={t('scene6.plan.orders')} value={t('scene6.plan.ordersValue')} />
          <CondRow status="pass" label={t('scene6.plan.source')} value={t('scene6.plan.sourceValue')} />
          <CondRow status="pass" label={t('scene6.plan.edited')} value={t('scene6.plan.editedValue')} />
        </ul>
        <ActionBar done={card.approved} className="mt-0.5">
          {card.approved ? t('scene6.plan.approved') : t('scene6.plan.approve')}
        </ActionBar>
      </div>
      <ol className="mt-3.5 grid grid-cols-4 gap-1">
        {route.map((label, index) => (
          <li
            key={label}
            className={cn(
              'border-t-[3px] px-1 pt-2 text-[13px] leading-[1.3] transition-colors duration-300 ease-control',
              stepClass(card.route[index], 'border-ink font-semibold text-ink', 'border-status-success text-slate', 'border-line text-muted-foreground'),
              (index === 0 || index === 2) && 'font-mono',
            )}
          >
            {label}
          </li>
        ))}
      </ol>
      <LogList lines={log} states={card.log} hideOnPhone={(index) => stage && index < log.length - 1} />
    </div>
  )
}

/* ---------- cảnh 7: mười dòng nhật ký ---------- */

/** Mười dòng nhật ký (`.trace`): dòng đã tới mốc đậm lên, dòng đang tới nền mint (chỗ đang đứng).
 *  Điện thoại ở chế độ `stage` chỉ hiện ba dòng gần nhất; các dòng khác chuyển sang `sr-only` để
 *  trình đọc màn hình vẫn đọc đủ mười dòng. Mốc giờ là dữ liệu minh họa nên dùng <span>. */
function TraceLog({ card, stage }: { card: HaCards[7]; stage: boolean }) {
  const { t } = useTranslation('landing')
  const lines = t('scene7.log', { returnObjects: true })
  return (
    <ol aria-label={t('scene7.logLabel')} className="mt-1 grid">
      {lines.slice(0, TRACE7_AT.length).map((line, index) => {
        const { state, old } = card.trace[index]
        return (
          <li
            key={index}
            data-trace={state}
            className={cn(
              'grid grid-cols-[92px_1fr] gap-2.5 rounded-md border-t border-ash px-1.5 py-[7px] text-sm leading-[1.4] [transition:color_.3s_var(--ease-control),background-color_.5s_var(--ease-control)]',
              'max-landing:grid-cols-[96px_1fr] max-landing:gap-2 max-landing:px-1 max-landing:py-[5px] max-landing:text-[13px]',
              state === 'todo' ? 'text-muted-foreground' : 'text-ink',
              state === 'now' && 'bg-mint font-medium text-on-mint',
              stage && (old || state === 'todo') && 'max-landing:sr-only',
            )}
          >
            <span className={cn('font-mono text-[13px] whitespace-nowrap', state === 'done' && 'text-slate')}>{line.time}</span>
            <span>{line.text}</span>
          </li>
        )
      })}
    </ol>
  )
}

/* ---------- phần dùng chung ---------- */

function stepClass(state: StepState, now: string, done: string, todo: string): string {
  return state === 'now' ? now : state === 'done' ? done : todo
}

/** Nút trên màn cabin/kế hoạch (`.cabin__btn`): chỉ là hình minh họa, không bấm được. */
function ActionBar({ done, className, children }: { done: boolean; className?: string; children: ReactNode }) {
  return (
    <span
      className={cn(
        'grid h-12 place-items-center rounded-xl text-base leading-none font-semibold transition-colors duration-250 ease-control max-landing:h-[42px]',
        done ? 'bg-status-success text-on-status' : 'bg-ink text-panel',
        className,
      )}
    >
      {children}
    </span>
  )
}

type CondStatus = 'pass' | 'fail' | 'na' | 'checking'

const COND: Record<CondStatus, { icon: LucideIcon; row: string; icon_: string }> = {
  pass: { icon: Check, row: '', icon_: 'text-status-success-text' },
  fail: { icon: X, row: '-mx-2 rounded-lg bg-status-blocked/8 px-2 text-status-blocked-text', icon_: 'text-status-blocked-text' },
  na: { icon: Minus, row: 'text-slate', icon_: 'text-muted-foreground' },
  checking: { icon: Clock, row: '', icon_: 'text-muted-foreground' },
}

/** Một dòng điều kiện (`.cond__list li`): icon lucide thay cho ✓ ✕ –, kèm nhãn và giá trị. */
function CondRow({ status, label, value, mono }: { status: CondStatus; label: string; value: string; mono?: boolean }) {
  const { icon: Icon, row, icon_ } = COND[status]
  return (
    <li
      className={cn(
        'grid grid-cols-[20px_1fr_auto] items-center gap-2 border-t border-line py-2 text-sm leading-[1.5] max-landing:py-[5px] max-landing:text-[13px]',
        row,
      )}
    >
      <Icon aria-hidden="true" className={cn('size-4', icon_)} strokeWidth={2.5} />
      <span>{label}</span>
      <b className={cn('text-right font-medium', mono && 'font-mono')}>{value}</b>
    </li>
  )
}

/** Nhật ký của thẻ (`.log`): dòng chưa tới mốc mờ hẳn nhưng giữ chỗ, dòng vừa thêm nền mint. */
function LogList({
  lines,
  states,
  hideOnPhone,
}: {
  lines: readonly { time: string; text: string }[]
  states: LogLine[]
  hideOnPhone: (index: number) => boolean
}) {
  return (
    <ol className="mt-4 grid max-landing:mt-2">
      {lines.map((line, index) => (
        <li
          key={index}
          className={cn(
            'grid grid-cols-[72px_1fr] gap-2.5 border-t border-ash px-1.5 py-2 text-sm leading-[1.4] [transition:opacity_.3s_var(--ease-control),background-color_.6s_var(--ease-control)]',
            'max-landing:grid-cols-[62px_1fr] max-landing:px-1 max-landing:py-1.5 max-landing:text-[13px]',
            !states[index]?.shown && 'opacity-0',
            states[index]?.fresh && 'bg-mint',
            hideOnPhone(index) && 'max-landing:hidden',
          )}
        >
          <span className="pt-px font-mono text-[13px] text-slate">{line.time}</span>
          <span>{line.text}</span>
        </li>
      ))}
    </ol>
  )
}
