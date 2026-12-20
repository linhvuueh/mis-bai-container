import { Check, ChevronRight, Clock, Minus, TriangleAlert, X, type LucideIcon } from 'lucide-react'
import { useCallback, useEffect, useId, useLayoutEffect, useReducer, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'

import { Chip } from '@/components/ui/chip'
import { cn } from '@/lib/utils'

import {
  BAY_ORDER,
  BAYS,
  bayCell,
  buildStacks,
  CARGO_TYPES,
  countFor,
  FINAL,
  focusSlot,
  formatCount,
  GATE_CASES,
  gateState,
  hcStates,
  LAPTOP_CASES,
  laptopState,
  MIP_SLOT,
  ROWS,
  slotCode,
  slotSource,
  stripCell,
  stripRingShown,
  SWEEP_STEP_MS,
  sweepReducer,
  sweepStage,
  type BayKind,
  type CargoType,
  type GateCase,
  type HcState,
  type LaptopCase,
  type Stack,
  type StripFill,
} from './flow-model.ts'
import type { HaStore } from './ha-store.ts'
import { REDUCED_MOTION_QUERY } from './stage-mode.ts'
import { useMediaQuery } from './use-stage-mode.ts'

// Ba thiết bị mô phỏng của cảnh 1–3 (story 9.2), chuyển gần nguyên DOM/CSS của mockup
// `.working/scene0/index.html` (DOM 459–535, CSS 212–363): laptop cổng khách hàng, điện thoại GATE,
// dải block F5 + mặt cắt bay 31 + 8 ràng buộc. Toán thuần ở flow-model.ts.
//
// Khả năng tiếp cận (UX-DR68): mỗi thiết bị là một <figure>; figcaption (sr-only) tả thiết bị bằng
// chữ; phần mô phỏng `aria-hidden`; nút tình huống là <button aria-pressed> trong `role="group"` có
// nhãn, nằm ngoài phần `aria-hidden`; kết quả đọc qua một vùng `role="status"` (sr-only).
//
// Sửa lỗi mock (UX-DR37, UX-DR69): ✓ ✕ – › · và chấm màu đổi sang icon lucide kèm chữ; chip/badge
// dùng `Chip`; màu trạng thái lấy token bảng C (status-success/blocked/warning). Xám trung tính của
// màn thiết bị và màu sơn container giữ như mockup (dữ liệu minh họa). Cổng khách hàng chỉ có Giao
// dịch, Lượt xe (bỏ tab "Tra cứu container" của mock).

/** `.dev`: thiết bị và hàng nút tình huống xếp dọc, căn giữa. Dưới 900px và máy tính thấp cách 12px. */
const DEVICE = 'flex min-w-0 flex-col items-center justify-center gap-3 landing:gap-5 landing:[@media(max-height:820px)]:gap-3'

/** `.scen button`; nút đang chọn nền mint (chỗ đang đứng). */
const SCENARIO_BUTTON =
  'h-10 cursor-pointer rounded-full border-[1.5px] border-ash bg-panel px-4 text-sm leading-none font-medium text-slate aria-pressed:border-mint aria-pressed:bg-mint aria-pressed:text-on-mint focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink'

/** Chuyển màu của ô/dải (.3s), tắt khi giảm chuyển động. */
const CELL_TRANSITION = 'duration-300 ease-control motion-reduce:transition-none'

interface DeviceProps {
  /** Lớp thêm cho <figure> (vị trí, mờ chuyển của khối dính). */
  className?: string
  /** Đang hiện trong khối dính (data-on cho e2e). */
  on?: boolean
}

/* ---------- phần dùng chung ---------- */

interface ScenarioOption<V extends string> {
  value: V
  label: string
}

/** Nhóm nút tình huống (`.scen`): <button aria-pressed> thật trong `role="group"` có nhãn. */
function Scenarios<V extends string>({
  label,
  options,
  value,
  onChange,
  children,
}: {
  label: string
  options: readonly ScenarioOption<V>[]
  value: V
  onChange: (value: V) => void
  children?: ReactNode
}) {
  return (
    <div className="flex flex-wrap justify-center gap-2">
      <div role="group" aria-label={label} className="flex flex-wrap justify-center gap-2">
        {options.map((option) => (
          <button
            key={option.value}
            type="button"
            aria-pressed={option.value === value}
            onClick={() => onChange(option.value)}
            className={SCENARIO_BUTTON}
          >
            {option.label}
          </button>
        ))}
      </div>
      {children}
    </div>
  )
}

/** Vùng đọc kết quả cho trình đọc màn hình. */
function Status({ children }: { children: string }) {
  return (
    <p role="status" className="sr-only">
      {children}
    </p>
  )
}

/* ---------- cảnh 1: laptop cổng khách hàng ---------- */

export function LaptopDevice({ className, on }: DeviceProps) {
  const { t } = useTranslation('landing')
  const [value, setValue] = useState<LaptopCase>('ok')
  const { container, err } = laptopState(value)
  const nav = t('scene1.device.nav', { returnObjects: true })

  return (
    <figure data-device="1" data-on={on || undefined} className={cn(DEVICE, className)}>
      <figcaption className="sr-only">{t('scene1.device.caption')}</figcaption>
      <div aria-hidden="true" className="w-[min(100%,720px)] rounded-[18px] bg-graphite p-2.5">
        <div className="flex items-center gap-1.5 px-2 pt-1 pb-2.5 text-[13px] leading-none text-[#c9c9c9]">
          <i className="size-[9px] rounded-full bg-[#5a5a5a]" />
          <i className="size-[9px] rounded-full bg-[#5a5a5a]" />
          <i className="size-[9px] rounded-full bg-[#5a5a5a]" />
          <span className="ml-2.5">{t('scene1.device.bar')}</span>
        </div>
        <div className="grid min-h-[360px] grid-cols-[150px_1fr] overflow-hidden rounded-lg bg-mist max-landing:min-h-0 max-landing:grid-cols-1">
          <div className="grid content-start gap-3 bg-panel px-3.5 py-[18px] text-sm leading-normal text-slate max-landing:hidden">
            <b className="font-medium text-ink">{nav[0]}</b>
            <span>{nav[1]}</span>
          </div>
          <div className="grid content-start gap-4 px-[22px] py-5 max-landing:gap-2.5 max-landing:p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-xl leading-[1.3] font-medium text-ink">{t('scene1.device.heading')}</p>
              {err ? (
                <Chip variant="blocked">{t('scene1.device.notSent')}</Chip>
              ) : (
                <Chip variant="success">
                  {t('scene1.device.approved')} <b className="font-mono font-medium">{t('scene1.device.visit')}</b>
                </Chip>
              )}
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <Field
                wide
                error={err}
                label={t('scene1.device.fields.container')}
                value={container}
                mono
                hint={err ? t('scene1.device.hint.err') : t('scene1.device.hint.ok')}
                hintTone={err ? 'bad' : 'ok'}
              />
              <Field label={t('scene1.device.fields.booking')} value={t('scene1.device.values.booking')} mono />
              <Field label={t('scene1.device.fields.declaration')} value={t('scene1.device.values.declaration')} mono />
              <Field
                label={t('scene1.device.fields.vgm')}
                value={t('scene1.device.values.vgm')}
                hint={t('scene1.device.values.vgmHint')}
                hintTone="ok"
              />
              <Field label={t('scene1.device.fields.voyage')} value={t('scene1.device.values.voyage')} />
              <Field label={t('scene1.device.fields.date')} value={t('scene1.device.values.date')} />
            </div>
            <div className="flex items-center justify-between gap-3">
              <span className="text-sm leading-normal text-slate">{err ? t('scene1.device.note.err') : t('scene1.device.note.ok')}</span>
              <span
                className={cn(
                  'rounded-lg px-4 py-2.5 text-sm leading-none font-medium whitespace-nowrap',
                  err ? 'bg-ash text-slate' : 'bg-ink text-panel',
                )}
              >
                {t('scene1.device.send')}
              </span>
            </div>
          </div>
        </div>
      </div>
      <Scenarios
        label={t('scene1.device.scenariosLabel')}
        options={LAPTOP_CASES.map((option) => ({ value: option, label: t(`scene1.device.scenarios.${option}`) }))}
        value={value}
        onChange={setValue}
      />
      <Status>{t(`scene1.device.status.${value}`, { container })}</Status>
    </figure>
  )
}

/** Một ô của form (`.f`): nhãn, giá trị, gợi ý có icon (đúng: Check, sai: X). */
function Field({
  label,
  value,
  mono,
  wide,
  error,
  hint,
  hintTone,
}: {
  label: string
  value: string
  mono?: boolean
  wide?: boolean
  error?: boolean
  hint?: string
  hintTone?: 'ok' | 'bad'
}) {
  const HintIcon = hintTone === 'bad' ? X : Check
  return (
    <div
      className={cn(
        'grid gap-1 rounded-[10px] border-[1.5px] bg-panel px-3 py-2.5',
        error ? 'border-status-blocked' : 'border-transparent',
        wide && 'col-span-full',
      )}
    >
      <span className="text-[13px] text-slate">{label}</span>
      <span className={cn('text-[15px] font-medium text-ink', mono && 'font-mono tracking-[.01em]')}>{value}</span>
      {hint && (
        <span
          className={cn(
            'flex items-center gap-1 text-[13px]',
            hintTone === 'bad' ? 'text-status-blocked-text' : 'text-status-success-text',
          )}
        >
          <HintIcon aria-hidden="true" className="size-3.5 shrink-0" strokeWidth={2.5} />
          {hint}
        </span>
      )}
    </div>
  )
}

/* ---------- cảnh 2: điện thoại GATE ---------- */

export function GateDevice({ className, on }: DeviceProps) {
  const { t } = useTranslation('landing')
  const [value, setValue] = useState<GateCase>('ok')
  const { after, sealMismatch } = gateState(value)

  return (
    <figure data-device="2" data-on={on || undefined} className={cn(DEVICE, className)}>
      <figcaption className="sr-only">{t('scene2.device.caption')}</figcaption>
      <div
        aria-hidden="true"
        className="relative h-[min(560px,calc(100svh-260px))] min-h-[440px] w-[300px] rounded-[44px] bg-[#111] p-3 max-landing:h-[540px] max-landing:min-h-0 max-landing:w-[280px] max-landing:rounded-[40px]"
      >
        <div className="absolute top-[18px] left-1/2 z-[2] -ml-[45px] h-[22px] w-[90px] rounded-xl bg-[#111]" />
        <div
          data-gate-state={value}
          className="flex h-full flex-col overflow-hidden rounded-[34px] bg-[#fafaf8] text-ink max-landing:rounded-[30px]"
        >
          <div className="flex items-baseline justify-between border-b border-[#e3e3df] px-5 pt-11 pb-3 max-landing:pt-10">
            <b className="text-lg leading-[1.2] font-semibold">{t('scene2.device.lane')}</b>
            <span className="text-sm leading-normal text-[#3b3b3b]">{t('scene2.device.task')}</span>
          </div>
          {after ? (
            <div className="flex min-h-0 flex-1 flex-col justify-center gap-2.5 px-5 pt-3 pb-[18px] text-center">
              <p className="text-[15px] text-[#3b3b3b]">{t('scene2.device.after.lead')}</p>
              <p className="my-1 font-display text-[56px] leading-[1.1] max-landing:text-[40px]">{t('scene2.device.after.target')}</p>
              <p className="text-[15px] text-[#3b3b3b]">{t('scene2.device.after.note')}</p>
              <span className="mt-auto grid h-14 flex-none place-items-center rounded-xl border-[1.5px] border-ink text-[17px] leading-none font-semibold max-landing:h-12">
                {t('scene2.device.after.next')}
              </span>
            </div>
          ) : (
            <div className="flex min-h-0 flex-1 flex-col gap-2.5 px-5 pt-3 pb-[18px]">
              <p className="font-mono text-[22px] font-medium tracking-[.01em] max-landing:text-xl">{t('scene2.device.visit')}</p>
              <ul className="grid">
                <GateRow label={t('scene2.device.rows.container')} value={t('scene2.device.values.container')} mono tick="match" />
                <GateRow
                  label={t('scene2.device.rows.seal')}
                  value={t('scene2.device.values.seal')}
                  mono
                  tick={sealMismatch ? 'mismatch' : 'match'}
                />
                <GateRow label={t('scene2.device.rows.plate')} value={t('scene2.device.values.plate')} mono />
                <GateRow label={t('scene2.device.rows.photos')} value={t('scene2.device.values.photos')} tick="done" />
              </ul>
              {sealMismatch && (
                <p className="flex gap-2 rounded-[10px] bg-status-warning/10 px-3 py-2.5 text-sm leading-[1.45] text-status-warning-text">
                  <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                  {t('scene2.device.warn')}
                </p>
              )}
              <span
                className={cn(
                  'mt-auto grid h-14 flex-none place-items-center rounded-xl text-[17px] leading-none font-semibold max-landing:h-12',
                  sealMismatch ? 'bg-[#d9d9d4] text-[#555]' : 'bg-ink text-panel',
                )}
              >
                {t('scene2.device.confirm')}
              </span>
            </div>
          )}
        </div>
      </div>
      <Scenarios
        label={t('scene2.device.scenariosLabel')}
        options={GATE_CASES.map((option) => ({ value: option, label: t(`scene2.device.scenarios.${option}`) }))}
        value={value}
        onChange={setValue}
      />
      <Status>{t(`scene2.device.status.${value}`)}</Status>
    </figure>
  )
}

/** Một dòng đối chiếu (`.g-list li`): nhãn, giá trị và chip kết quả có icon. */
function GateRow({ label, value, mono, tick }: { label: string; value: string; mono?: boolean; tick?: 'match' | 'mismatch' | 'done' }) {
  const { t } = useTranslation('landing')
  return (
    <li className="grid grid-cols-[1fr_auto] items-center gap-x-2 border-t border-[#e3e3df] py-[7px] max-landing:py-1.5">
      <span className="col-span-full text-[13px] text-[#3b3b3b]">{label}</span>
      <b className={cn('text-base font-medium', mono && 'font-mono tracking-[.01em]')}>{value}</b>
      {tick === 'mismatch' ? (
        <Chip variant="warning" size="compact">
          {t('scene2.device.mismatch')}
        </Chip>
      ) : tick ? (
        <Chip variant="success" size="compact" icon={Check}>
          {tick === 'done' ? t('scene2.device.done') : t('scene2.device.match')}
        </Chip>
      ) : null}
    </li>
  )
}

/* ---------- cảnh 3: quét 8 ràng buộc ---------- */

const STACKS: readonly Stack[] = buildStacks()

/** Ô của dải: 20 × 20 đơn vị SVG (38 bay × 6 row: viewBox 760 × 120). */
const CW = 20
const CH = 20

const OK_FILL = 'color-mix(in srgb, var(--c-status-success) 14%, var(--c-panel))'

/** `hatchId`: id của mẫu gạch chéo (useId, không trùng khi có hai dải trên trang). */
function stripPaint(stack: Stack, fill: StripFill, hatchId: string): { fill: string; stroke: string } {
  if (fill === 'paint') return { fill: stack.color, stroke: 'none' }
  if (fill === 'empty') return { fill: '#fafaf8', stroke: '#e3e3df' }
  if (fill === 'hatch') return { fill: `url(#${hatchId})`, stroke: 'none' }
  return { fill: OK_FILL, stroke: 'var(--c-status-success)' }
}

const BAY_CELL: Record<BayKind, string> = {
  full: 'cursor-default border-solid text-[14px] text-on-dark-fill max-landing:text-[13px]',
  empty: 'cursor-default border-solid border-[#e3e3df] bg-[#fafaf8]',
  no: 'cursor-pointer border-solid border-[#d0d0cb] bg-[repeating-linear-gradient(135deg,#ececea_0_6px,#e0e0dc_6px_12px)] text-[#6b6b66]',
  ok: 'cursor-pointer border-status-success bg-status-success/10',
}

const HC_ROW: Record<HcState, { icon: LucideIcon; row: string; icon_: string }> = {
  pass: { icon: Check, row: 'text-slate', icon_: 'text-status-success-text' },
  fail: { icon: X, row: 'text-status-blocked-text', icon_: 'text-status-blocked-text' },
  na: { icon: Minus, row: 'text-slate', icon_: 'text-muted-foreground' },
  now: { icon: ChevronRight, row: 'font-medium text-ink', icon_: 'text-ink' },
  wait: { icon: Clock, row: 'text-muted-foreground', icon_: 'text-ash' },
}

export type SweepMode =
  /** Máy tính, chế độ `stage`: lượt quét theo F của khối (store). */
  | { kind: 'scroll'; store: HaStore }
  /** Điện thoại và bản tĩnh: tự quét khi dải hiện ra ≥ 40%, có nút "Quét lại". */
  | { kind: 'auto' }

export function SweepDevice({ className, on, mode }: DeviceProps & { mode: SweepMode }) {
  const { t } = useTranslation('landing')
  const reduce = useMediaQuery(REDUCED_MOTION_QUERY)
  const scrollStore = mode.kind === 'scroll' ? mode.store : null
  const [type, setType] = useState<CargoType>('gp')
  // Giảm chuyển động (chỉ có ở chế độ tự quét): tới lượt cuối ngay.
  const [sweep, dispatch] = useReducer(sweepReducer, null, () => ({
    stage: scrollStore ? sweepStage(scrollStore.get()) : reduce ? FINAL : 0,
    pick: null,
  }))
  const strip = useRef<SVGSVGElement>(null)
  // useId có thể chứa ký tự như «» hoặc :, bỏ đi để `url(#…)` luôn hợp lệ.
  const hatchId = `landing-sweep-hatch${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`
  const timers = useRef<number[]>([])

  // Máy tính: mỗi lần F đổi thì đặt lại lượt (như `__sweepScroll` gọi mỗi lần cuộn). Đăng ký trong
  // layout effect: chạy trước lần đo đầu của landing.tsx, nên không lỡ F đầu tiên.
  useLayoutEffect(() => {
    if (!scrollStore) return
    return scrollStore.subscribe(() => dispatch({ type: 'set', stage: sweepStage(scrollStore.get()) }))
  }, [scrollStore])

  // Điện thoại và bản tĩnh: `play()` của mockup, chạy mỗi khi dải hiện ra ≥ 40% và khi bấm "Quét lại".
  const play = useCallback(() => {
    for (const timer of timers.current) window.clearTimeout(timer)
    timers.current = []
    dispatch({ type: 'restart' })
    if (reduce) {
      dispatch({ type: 'set', stage: FINAL })
      return
    }
    for (let k = 1; k <= FINAL; k++) {
      timers.current.push(window.setTimeout(() => dispatch({ type: 'set', stage: k }), k * SWEEP_STEP_MS))
    }
  }, [reduce])
  useEffect(() => {
    const element = strip.current
    if (scrollStore || !element) return
    // Không có IntersectionObserver: không biết lúc dải hiện ra, hiện ngay lượt cuối.
    if (typeof IntersectionObserver === 'undefined') {
      dispatch({ type: 'set', stage: FINAL })
      return
    }
    const observer = new IntersectionObserver(
      (entries) => {
        // Lấy entry mới nhất của lô; chỉ quét khi dải hiện ≥ 40% (không quét lại lúc đang ra khỏi khung).
        const entry = entries[entries.length - 1]
        if (entry?.isIntersecting && entry.intersectionRatio >= 0.4) play()
      },
      { threshold: 0.4 },
    )
    observer.observe(element)
    return () => {
      observer.disconnect()
      for (const timer of timers.current) window.clearTimeout(timer)
      timers.current = []
    }
  }, [scrollStore, play])

  const { stage } = sweep
  const sel = sweep.pick ?? MIP_SLOT
  const focus = focusSlot(stage, sel)
  const { n, unit } = countFor(stage, type, STACKS)
  const states = hcStates(stage, type, focus)
  const source = slotSource(stage, type, focus)
  const sourceText = t(`scene3.device.source.${source}`, { n: stage })
  const names = t('scene3.device.constraints', { returnObjects: true })
  const typeLabel = (value: CargoType) => t(`scene3.device.types.${value}`)
  const status =
    stage === FINAL
      ? t('scene3.device.status', {
          type: typeLabel(type),
          n: formatCount(n),
          unit: t(`scene3.device.units.${unit}`),
          slot: slotCode(focus),
          source: sourceText,
        })
      : ''

  return (
    <figure data-device="3" data-on={on || undefined} data-sweep-stage={stage} className={cn(DEVICE, className)}>
      <figcaption className="sr-only">{t('scene3.device.caption')}</figcaption>
      <div
        aria-hidden="true"
        className="w-full max-w-[800px] rounded-3xl bg-mist px-7 pt-6 pb-[22px] text-ink max-landing:rounded-2xl max-landing:px-4 max-landing:py-[18px] landing:[@media(max-height:820px)]:px-6 landing:[@media(max-height:820px)]:pt-[18px] landing:[@media(max-height:820px)]:pb-4"
      >
        <div className="mb-4 flex items-baseline justify-between text-[15px] text-slate max-landing:flex-wrap max-landing:gap-1 landing:[@media(max-height:820px)]:mb-2.5">
          <b className="font-mono text-[19px] font-semibold tracking-[.01em] text-ink">{t('scene3.device.block')}</b>
          <span className="inline-flex items-baseline gap-1.5">
            <b
              data-sweep-count
              className="font-display text-[44px] leading-none font-normal text-ink tabular-nums max-landing:text-[32px] landing:[@media(max-height:820px)]:text-[36px]"
            >
              {formatCount(n)}
            </b>{' '}
            <span data-sweep-unit>{t(`scene3.device.units.${unit}`)}</span>
          </span>
        </div>
        <svg ref={strip} data-sweep-strip viewBox={`0 0 ${BAYS * CW} ${ROWS * CH}`} className="block h-auto w-full">
          <defs>
            <pattern id={hatchId} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="6" height="6" fill="#ececea" />
              <line x1="0" y1="0" x2="0" y2="6" stroke="#d6d6d1" strokeWidth="3" />
            </pattern>
          </defs>
          {STACKS.map((stack) => {
            const { fill, dim } = stripCell(stack, stage, type)
            const paint = stripPaint(stack, fill, hatchId)
            return (
              <rect
                key={`${stack.b}-${stack.r}`}
                x={(stack.b - 1) * CW + 0.5}
                y={(stack.r - 1) * CH + 0.5}
                width={CW - 1.5}
                height={CH - 1.5}
                rx={1.5}
                className={cn('transition-[fill,opacity,stroke]', CELL_TRANSITION)}
                style={{
                  fill: paint.fill,
                  stroke: paint.stroke,
                  strokeWidth: paint.stroke === 'none' ? 0 : 0.8,
                  opacity: dim ? 0.4 : 1,
                }}
              />
            )
          })}
          <rect
            x={30 * CW - 1}
            y={0}
            width={CW + 1}
            height={ROWS * CH}
            rx={2}
            fill="none"
            strokeWidth={1.6}
            style={{ stroke: 'var(--c-ink)' }}
          />
          <rect
            data-sweep-ring
            x={30 * CW - 3}
            y={CH - 3}
            width={CW + 5}
            height={CH + 5}
            rx={3}
            fill="none"
            strokeWidth={2.4}
            opacity={stripRingShown(stage, type) ? 1 : 0}
            style={{ stroke: 'var(--c-ink)' }}
          />
        </svg>
        <div className="relative mt-2.5 flex justify-between font-mono text-sm leading-none font-medium text-slate">
          <span>{t('scene3.device.axis.first')}</span>
          <span className="absolute -translate-x-1/2 text-ink" style={{ left: `${((30.5 / BAYS) * 100).toFixed(2)}%` }}>
            {t('scene3.device.axis.focus')}
          </span>
          <span>{t('scene3.device.axis.last')}</span>
        </div>
        <div className="mt-[18px] grid grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)] items-start gap-7 border-t border-ash pt-[18px] max-landing:grid-cols-1 max-landing:gap-[18px] landing:[@media(max-height:820px)]:mt-3 landing:[@media(max-height:820px)]:pt-3">
          <div>
            <p className="mb-2.5 font-mono text-sm leading-normal tracking-[.01em] text-slate">{t('scene3.device.zoom')}</p>
            <div className="grid grid-cols-6 gap-2">
              {BAY_ORDER.map(({ r, t: tier }) => {
                const cell = bayCell(r, tier, stage, type, sel)
                return (
                  <button
                    key={`${r}-${tier}`}
                    type="button"
                    tabIndex={-1}
                    data-cell={`${r}-${tier}`}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => {
                      // Bấm ô lúc đang tự quét: dừng các lượt còn chờ, kẻo lượt sau xóa ô vừa chọn.
                      for (const timer of timers.current) window.clearTimeout(timer)
                      timers.current = []
                      dispatch({ type: 'pick', slot: { r, t: tier } })
                    }}
                    className={cn(
                      'grid h-14 place-items-center rounded-lg border-[1.5px] border-dashed border-transparent p-0 font-mono text-[15px] leading-none font-medium text-ink transition-[background-color,border-color]',
                      'max-landing:h-11 max-landing:text-[13px] landing:[@media(max-height:820px)]:h-11',
                      CELL_TRANSITION,
                      BAY_CELL[cell.kind],
                      cell.selected && 'outline-[2.5px] outline-offset-2 outline-ink outline-solid',
                    )}
                    style={cell.color ? { backgroundColor: cell.color } : undefined}
                  >
                    {cell.label}
                  </button>
                )
              })}
            </div>
            <div className="mt-3.5 flex flex-wrap gap-[18px] text-sm leading-normal text-slate">
              <span>
                <i className="mr-1.5 inline-block size-3.5 rounded-[3px] border-[1.5px] border-dashed border-status-success bg-status-success/10 align-[-1px]" />
                {t('scene3.device.legend.ok')}
              </span>
              <span>
                <i className="mr-1.5 inline-block size-3.5 rounded-[3px] bg-[#e0e0dc] align-[-1px]" />
                {t('scene3.device.legend.no')}
              </span>
              <span>
                <i className="mr-1.5 inline-block size-3.5 rounded-[3px] bg-[#6f7276] align-[-1px]" />
                {t('scene3.device.legend.full')}
              </span>
            </div>
          </div>
          <div>
            <p className="mb-3 text-[15px] text-slate">
              <b data-sweep-slot className="mb-0.5 block font-mono text-[17px] font-semibold tracking-[.01em] text-ink">
                {slotCode(focus)}
              </b>{' '}
              <span>{sourceText}</span>
            </p>
            <ol className="grid grid-cols-1 gap-[9px] text-[15px] leading-normal landing:[@media(max-height:820px)]:gap-1.5 landing:[@media(max-height:820px)]:text-sm">
              {states.map((state, index) => {
                const { icon: Icon, row, icon_ } = HC_ROW[state]
                return (
                  <li key={index} data-hc={state} className={cn('flex items-center gap-2', row)}>
                    <Icon aria-hidden="true" className={cn('size-[18px] shrink-0', icon_)} strokeWidth={2.5} />
                    {t('scene3.device.constraint', { n: index + 1, name: names[index] })}
                  </li>
                )
              })}
            </ol>
          </div>
        </div>
      </div>
      <Scenarios
        label={t('scene3.device.typesLabel')}
        options={CARGO_TYPES.map((value) => ({ value, label: typeLabel(value) }))}
        value={type}
        onChange={setType}
      >
        {mode.kind === 'auto' && (
          <button type="button" onClick={play} className={SCENARIO_BUTTON}>
            {t('scene3.device.replay')}
          </button>
        )}
      </Scenarios>
      <Status>{status}</Status>
    </figure>
  )
}
