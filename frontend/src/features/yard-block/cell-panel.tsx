import { useQueryClient } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowRight, OctagonX } from 'lucide-react'
import { useEffect, useId, useRef, useState, type ReactNode, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import type { CellContainerOut, PositionOut } from '@/client'
import { Button } from '@/components/ui/button'
import { Chip } from '@/components/ui/chip'
import { CorrectionPanel, type CorrectionClose } from '@/features/yard-block/correction-panel'
import { canCorrect, type CorrectionCell } from '@/features/yard-block/correction-rules'
import { yardBlockKeys } from '@/features/yard-block/queries'
import { conditionOf, type SectionCell } from '@/features/yard-block/rules'
import { TransferPicker, type PickerClose } from '@/features/yard-block/transfer-picker'
import { containerNumberParts } from '@/lib/container-number'
import { formatDateTime, formatDecimal, formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'

// Panel ô của cấp 3 D2 (UX-DR53): cột 380px bên phải mặt cắt từ 1280px, hẹp hơn thì nằm dưới lưới.
// Chưa chọn ô thì chỉ đường; ô trống ghi "Ô trống"; ô giữ chỗ ghi "Ô giữ chỗ cho lệnh <mã>"; ô có
// container hiện số container, loại hàng, hướng hàng, chuyến, POD, VGM, lớp IMDG, nhiệt độ (nếu
// có), cờ hải quan, điều kiện xếp/giao (chip kèm lý do bị giữ), cảnh báo mở, nguồn vị trí và link
// "Xem container" sang D7 (/container/<số>, story 2.9; router Link, không tải lại trang).
//
// Ô có container có nút "Dời container" (story 4.3 phần B, FR-10, UX-DR23) khi `me.permissions` có
// `create_transfer` (Điều độ/Quản trị; Quản lý không thấy nút). Container đã có lệnh đang hoạt động thì
// nút `aria-disabled` kèm câu lý do (`aria-describedby`). Container bị đè vẫn dời được (story 5.6 phần B):
// máy chủ tạo lệnh dời ở trạng thái Đang lập và tự dựng chuỗi lệnh đảo cho container phía trên
// (transfer-picker.tsx báo bằng toast). Bấm thì bộ chọn ô (transfer-picker.tsx) thay phần chi tiết
// container ngay trong panel; "Hủy", Esc hay tạo lệnh xong thì đóng bộ chọn và trả focus về nút. Máy chủ
// trả 409 `CONTAINER_HAS_ORDER` lúc tạo lệnh: bộ chọn đóng, câu của máy chủ hiện dưới nút, D2 tải lại.
//
// Nút "Sửa tồn bãi" (story 4.9 phần B, FR-15, UX-DR53, UX-DR16) khi `me.permissions` có `correct_inventory`
// (Điều độ/Quản trị; Quản lý không thấy nút): ở ô có container (cạnh "Dời container"), ô trống và ô giữ
// chỗ; dáng nút phụ. Bấm thì khối sửa (correction-panel.tsx: kiểu sửa, ô mới hay số container, lý do) thay
// phần chi tiết ngay trong panel; "Hủy", Esc hay lưu xong thì đóng khối và trả focus về nút. Lưu xong thì D2
// đọc lại; ô thường đổi container nên phần chi tiết gắn lại, và nút "Sửa tồn bãi" của phần mới nhận focus
// (nếu focus đã rơi về <body>). Máy chủ trả 409 `STALE_VERSION`: khối đóng, câu của máy chủ hiện dưới nút
// (giữ qua lần gắn lại), D2 tải lại. Vòng poll đổi container của ô khi bộ chọn hay khối sửa đang mở: phần
// chi tiết gắn lại (khóa `detailsKey`), khối đóng, focus về tiêu đề panel.

/** Quyền tạo lệnh dời container (operation_id trong `me.permissions`). */
const CREATE_TRANSFER = 'create_transfer'

/** Khối "Sửa tồn bãi" vừa đóng vì lưu xong hay vị trí đã đổi: ô nào, câu báo (vị trí đã đổi; lưu xong thì
 *  null). */
interface Corrected {
  code: string
  message: string | null
  /** Phần chi tiết gắn lại lần tới nhận focus về nút "Sửa tồn bãi"; dùng một lần rồi bỏ. */
  refocus: boolean
}

/** `loading`: mặt cắt chưa tải xong mà URL đã có ô đang chọn (skeleton thay cho câu chỉ đường).
 *  `code`, `bay`: block và bay của mặt cắt (bộ chọn ô mở ở đúng bay này). */
export function CellPanel({
  me,
  code,
  bay,
  cell,
  loading = false,
}: {
  me: Me
  code: string
  bay: number
  cell: SectionCell | null
  loading?: boolean
}) {
  const { t } = useTranslation()
  const headingId = useId()
  const headingRef = useRef<HTMLHeadingElement>(null)
  // Khóa của phần chi tiết: ô + trạng thái + container. Vòng poll thay container trong ô (hay ô hết
  // container) thì phần chi tiết gắn lại, nên bộ chọn hay khối sửa không lặng lẽ đổi sang container khác.
  const detailsKey = cell
    ? `${cell.code}:${cell.state}:${cell.state === 'empty' ? '' : (cell.container?.id ?? '')}`
    : null
  /** Khóa của phần chi tiết đang mở bộ chọn hay khối sửa; null là không mở. */
  const [openFor, setOpenFor] = useState<string | null>(null)
  const [lostAt, setLostAt] = useState(0)
  // Giữ ở đây, không ở phần chi tiết: sửa tồn bãi xong D2 đọc lại thường đổi container của ô, phần chi tiết
  // gắn lại mà câu báo vẫn hiện và nút "Sửa tồn bãi" của phần mới nhận focus. Chọn ô khác thì bỏ.
  const [corrected, setCorrected] = useState<Corrected | null>(null)
  if (openFor !== null && openFor !== detailsKey) {
    setOpenFor(null)
    // Cùng ô mà không còn đúng container: bộ chọn (khối sửa) vừa đóng, focus về tiêu đề panel (không rơi
    // về <body>). Người dùng chọn ô khác thì focus đã ở ô đó, không kéo đi.
    if (cell !== null && openFor.startsWith(`${cell.code}:`)) setLostAt((count) => count + 1)
  }
  if (corrected !== null && corrected.code !== cell?.code) setCorrected(null)

  useEffect(() => {
    if (lostAt > 0) headingRef.current?.focus()
  }, [lostAt])

  return (
    <section
      aria-labelledby={headingId}
      data-slot="cell-panel"
      className="flex min-w-0 flex-col gap-3 rounded-xl bg-panel p-4 sm:p-5"
    >
      <h2 ref={headingRef} id={headingId} tabIndex={-1} className="title">
        {t('yardBlock.panel.heading')}
      </h2>
      {loading ? (
        <div aria-hidden="true" data-slot="panel-skeleton" className="flex flex-col gap-3">
          <span className="block h-4 w-28 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="block h-6 w-44 rounded-sm bg-mist motion-safe:animate-pulse" />
          <span className="block h-4 w-36 rounded-sm bg-mist motion-safe:animate-pulse" />
        </div>
      ) : cell === null ? (
        <p className="body text-pretty text-slate">{t('yardBlock.panel.none')}</p>
      ) : (
        // Đổi ô (hay container trong ô) thì bộ chọn, khối sửa đang mở và câu báo của ô cũ bỏ đi.
        <CellDetails
          key={detailsKey}
          cell={cell}
          block={code}
          bay={bay}
          canTransfer={me.permissions.includes(CREATE_TRANSFER)}
          correctable={canCorrect(me.permissions, correctionCellOf(cell))}
          correctionNotice={corrected?.code === cell.code ? corrected.message : null}
          refocusCorrection={corrected?.code === cell.code && corrected.refocus}
          onOpenChange={(open) => {
            setOpenFor(open ? detailsKey : null)
            if (open) setCorrected(null)
          }}
          onCorrected={(message) => setCorrected({ code: cell.code, message, refocus: true })}
          // Lần gắn lại ngay sau khi đóng khối đã dùng cờ: lần gắn lại sau (vd. vòng poll đổi container nhiều
          // phút sau) không kéo focus nữa. Câu báo giữ nguyên.
          onRefocused={() => setCorrected((current) => (current && current.refocus ? { ...current, refocus: false } : current))}
        />
      )}
    </section>
  )
}

/** Phần của ô mà khối "Sửa tồn bãi" đọc (correction-rules.ts). */
function correctionCellOf(cell: SectionCell): CorrectionCell {
  return {
    code: cell.code,
    state: cell.state,
    container: cell.state === 'occupied' ? cell.container : null,
    activeOrderCode: cell.state === 'occupied' ? (cell.activeOrder?.code ?? null) : null,
    holderOrderCode: cell.state === 'reserved' ? cell.holderOrderCode : null,
  }
}

type Opened = 'transfer' | 'correction'

function CellDetails({
  cell,
  block,
  bay,
  canTransfer,
  correctable,
  correctionNotice,
  refocusCorrection,
  onOpenChange,
  onCorrected,
  onRefocused,
}: {
  cell: SectionCell
  block: string
  bay: number
  canTransfer: boolean
  correctable: boolean
  /** Câu của máy chủ khi khối sửa vừa đóng vì vị trí đã đổi (giữ ở panel, qua lần gắn lại). */
  correctionNotice: string | null
  /** Khối sửa của ô này vừa đóng (lưu xong, vị trí đã đổi): lúc gắn lại mà focus đã rơi về <body> (phần
   *  chi tiết cũ bị gỡ) thì nút "Sửa tồn bãi" nhận focus. */
  refocusCorrection: boolean
  /** Báo panel bộ chọn / khối sửa mở hay đóng (để biết khi vòng poll làm chúng biến mất). */
  onOpenChange: (open: boolean) => void
  /** Khối sửa đóng vì lưu xong (null) hay vị trí đã đổi (câu của máy chủ). */
  onCorrected: (message: string | null) => void
  /** Đã dùng `refocusCorrection` lúc gắn (dù focus có chuyển hay không): panel bỏ cờ. */
  onRefocused: () => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const transferRef = useRef<HTMLButtonElement>(null)
  const correctionRef = useRef<HTMLButtonElement>(null)
  const [opened, setOpened] = useState<Opened | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  // Khối vừa đóng: trả focus về nút đã mở nó sau khi nút hiện lại (mỗi lần đóng một số mới).
  const [closed, setClosed] = useState<{ opener: Opened; count: number } | null>(null)
  // Chỉ đọc lúc gắn, dùng một lần.
  const focusOnMount = useRef(refocusCorrection)

  useEffect(() => {
    if (closed === null) return
    const opener = closed.opener === 'transfer' ? transferRef : correctionRef
    opener.current?.focus()
  }, [closed])

  useEffect(() => {
    if (!focusOnMount.current) return
    focusOnMount.current = false
    const active = document.activeElement
    if (active === null || active === document.body) correctionRef.current?.focus()
    onRefocused()
  }, [onRefocused])

  function open(which: Opened) {
    setNotice(null)
    setOpened(which)
    onOpenChange(true)
  }

  function closeBlock(opener: Opened) {
    setOpened(null)
    onOpenChange(false)
    setClosed((current) => ({ opener, count: (current?.count ?? 0) + 1 }))
  }

  function refreshYard() {
    void queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBays })
    void queryClient.invalidateQueries({ queryKey: yardBlockKeys.allBlocks })
  }

  function closeTransfer(result: PickerClose) {
    closeBlock('transfer')
    if (result.kind === 'gone') {
      // Container vừa bị đè hay vừa có lệnh: câu của máy chủ dưới nút, D2 tải lại để nút đổi theo.
      setNotice(result.message)
      refreshYard()
    }
  }

  function closeCorrection(result: CorrectionClose) {
    closeBlock('correction')
    // Lưu xong: khối đã cho D2 đọc lại. Vị trí đã đổi (409 STALE_VERSION): câu của máy chủ dưới nút, D2 đọc
    // lại (đường "gone" như bộ chọn ô).
    if (result.kind === 'done') onCorrected(null)
    if (result.kind === 'gone') {
      onCorrected(result.message)
      refreshYard()
    }
  }

  const correctionCell = correctionCellOf(cell)
  const correctionPanel = <CorrectionPanel cell={correctionCell} onClose={closeCorrection} />
  const correction = correctable ? { notice: correctionNotice, onOpen: () => open('correction') } : null

  return (
    <div className="flex flex-col gap-3" data-cell-code={cell.code}>
      <p className="flex flex-col gap-0.5">
        <span className="label text-muted-foreground">{t('yardBlock.panel.fields.slot')}</span>
        <span className="font-mono text-base font-medium text-ink" data-slot="panel-slot">
          {cell.code}
        </span>
      </p>
      {cell.state === 'empty' && (
        <p className="body font-medium text-ink" data-slot="panel-state">
          {t('yardBlock.panel.empty')}
        </p>
      )}
      {cell.state === 'reserved' && (
        <p className="body font-medium text-ink" data-slot="panel-state">
          {cell.holderOrderCode === null
            ? t('yardBlock.panel.reservedNoOrder')
            : t('yardBlock.panel.reserved', { code: cell.holderOrderCode })}
        </p>
      )}
      {cell.state === 'reserved' && cell.container && <ContainerNumber container={cell.container} />}
      {cell.state !== 'occupied' &&
        (opened === 'correction' ? correctionPanel : (
          <CellActions transfer={null} correction={correction} transferRef={transferRef} correctionRef={correctionRef} />
        ))}
      {cell.state === 'occupied' &&
        (cell.container ? (
          <>
            <ContainerNumber container={cell.container} />
            {opened === 'transfer' ? (
              <TransferPicker
                container={cell.container}
                source={cell.code}
                block={block}
                bay={bay}
                onClose={closeTransfer}
              />
            ) : opened === 'correction' ? (
              correctionPanel
            ) : (
              <>
                <CellActions
                  transfer={
                    canTransfer
                      ? {
                          activeOrder: cell.activeOrder?.code ?? null,
                          notice,
                          onOpen: () => open('transfer'),
                        }
                      : null
                  }
                  correction={correction}
                  transferRef={transferRef}
                  correctionRef={correctionRef}
                />
                <ContainerDetails container={cell.container} source={cell.source} />
              </>
            )}
          </>
        ) : (
          <p className="body text-slate" data-slot="panel-state">
            {t('yardBlock.panel.occupiedUnknown')}
          </p>
        ))}
    </div>
  )
}

/** Hàng nút của panel ô: "Dời container" rồi "Sửa tồn bãi" (cả hai dáng nút phụ), các câu bên dưới.
 *
 *  - "Dời container": container đã có lệnh đang hoạt động (nêu mã lệnh) thì nút `aria-disabled` kèm câu lý
 *    do nối bằng `aria-describedby`; container bị đè vẫn bấm được (story 5.6 phần B: máy chủ dựng chuỗi đảo).
 *    `notice`: câu của máy chủ khi bộ chọn vừa đóng vì lỗi của container (đã có lệnh, không còn trong bãi);
 *    câu lý do đã nói đúng câu đó thì không lặp lại.
 *  - "Sửa tồn bãi": `notice` là câu của máy chủ khi khối sửa vừa đóng vì vị trí đã đổi. */
function CellActions({
  transfer,
  correction,
  transferRef,
  correctionRef,
}: {
  transfer: {
    activeOrder: string | null
    notice: string | null
    onOpen: () => void
  } | null
  correction: { notice: string | null; onOpen: () => void } | null
  transferRef: Ref<HTMLButtonElement>
  correctionRef: Ref<HTMLButtonElement>
}) {
  const { t } = useTranslation()
  const noteId = useId()
  if (transfer === null && correction === null) return null
  const blocked =
    transfer === null || transfer.activeOrder === null
      ? null
      : t('yardBlock.transfer.hasOrder', { code: transfer.activeOrder })

  return (
    <div className="flex flex-col items-start gap-2" data-slot="cell-actions">
      <div className="flex flex-wrap gap-2">
        {transfer && (
          <Button
            ref={transferRef}
            type="button"
            variant="secondary"
            aria-disabled={blocked !== null || undefined}
            aria-describedby={blocked ? noteId : undefined}
            onClick={transfer.onOpen}
          >
            {t('yardBlock.transfer.open')}
          </Button>
        )}
        {correction && (
          <Button ref={correctionRef} type="button" variant="secondary" onClick={correction.onOpen}>
            {t('yardBlock.correction.open')}
          </Button>
        )}
      </div>
      {blocked && (
        <p id={noteId} data-slot="transfer-blocked" className="body-sm text-pretty text-slate">
          {blocked}
        </p>
      )}
      {transfer?.notice && transfer.notice !== blocked && <Notice slot="transfer-notice" message={transfer.notice} />}
      {correction?.notice && <Notice slot="correction-notice" message={correction.notice} />}
    </div>
  )
}

function Notice({ slot, message }: { slot: string; message: string }) {
  return (
    <p role="alert" data-slot={slot} className="body-sm flex items-start gap-2 font-medium text-destructive">
      <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
      <span className="min-w-0 break-words">{message}</span>
    </p>
  )
}

function ContainerDetails({ container, source }: { container: CellContainerOut; source: PositionOut | null }) {
  const { t } = useTranslation()
  const dash = t('yardBlock.panel.dash')
  const condition = conditionOf(container)

  const rows: { key: string; term: string; value: ReactNode }[] = [
    { key: 'kind', term: t('yardBlock.panel.fields.kind'), value: t(`yardOverview.kinds.${container.kind}`) },
    { key: 'direction', term: t('yardBlock.panel.fields.direction'), value: t(`blocks.directions.${container.direction}`) },
    { key: 'vessel', term: t('yardBlock.panel.fields.vessel'), value: container.vessel_visit?.label ?? dash },
    { key: 'pod', term: t('yardBlock.panel.fields.pod'), value: container.pod ?? dash },
    {
      key: 'vgm',
      term: t('yardBlock.panel.fields.vgm'),
      value: container.vgm_kg === null ? dash : t('yardBlock.panel.vgm', { value: formatInteger(container.vgm_kg) }),
    },
  ]
  if (container.kind === 'DG' || container.imdg_class !== null) {
    rows.push({ key: 'imdg', term: t('yardBlock.panel.fields.imdg'), value: container.imdg_class ?? dash })
  }
  if (container.set_temperature_c !== null) {
    rows.push({
      key: 'temperature',
      term: t('yardBlock.panel.fields.temperature'),
      value: t('yardBlock.panel.temperature', {
        value: formatDecimal(container.set_temperature_c),
      }),
    })
  }
  rows.push({
    key: 'customs',
    term: t('yardBlock.panel.fields.customs'),
    value: t(`yardBlock.panel.customs.${container.customs_status}`, { defaultValue: container.customs_status }),
  })
  rows.push({
    key: 'source',
    term: t('yardBlock.panel.fields.source'),
    value: source
      ? t('yardBlock.panel.source', {
          cause: t(`yardBlock.panel.causes.${source.cause}`, { defaultValue: source.cause }),
          time: formatDateTime(source.occurred_at),
        })
      : dash,
  })

  return (
    <>
      <div className="flex flex-col gap-1.5" data-slot="panel-condition">
        <span className="label text-muted-foreground">{t('yardBlock.panel.fields.condition')}</span>
        <span>
          <Chip variant={condition.ok ? 'success' : 'blocked'}>
            {t(`yardBlock.panel.condition.${condition.kind}.${condition.ok ? 'ok' : 'no'}`)}
          </Chip>
        </span>
        {container.held_reasons.length > 0 && (
          <div className="flex flex-col gap-1">
            <span className="label text-muted-foreground">{t('yardBlock.panel.fields.heldReasons')}</span>
            <ul className="body-sm flex list-disc flex-col gap-1 pl-5 text-ink" data-slot="panel-held-reasons">
              {container.held_reasons.map((reason, index) => (
                <li key={`${reason.code}-${index}`}>{reason.message}</li>
              ))}
            </ul>
          </div>
        )}
      </div>

      <div className="flex flex-col gap-1.5" data-slot="panel-alerts">
        <span className="label text-muted-foreground">{t('yardBlock.panel.fields.alerts')}</span>
        {container.open_alerts.length === 0 ? (
          <span className="body-sm text-slate">{t('yardBlock.panel.noAlerts')}</span>
        ) : (
          <ul className="flex flex-col gap-2">
            {container.open_alerts.map((alert, index) => (
              <li key={`${alert.kind}-${index}`} className="flex flex-col items-start gap-1">
                <Chip variant="warning">{t(`yardBlock.alertKinds.${alert.kind}`, { defaultValue: alert.kind })}</Chip>
                <span className="body-sm text-pretty text-ink">{alert.detail}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-2" data-slot="panel-facts">
        {rows.map((row) => (
          <div key={row.key} className="contents">
            <dt className="label self-baseline text-muted-foreground">{row.term}</dt>
            <dd className="body-sm self-baseline text-ink tabular-nums [overflow-wrap:anywhere]" data-field={row.key}>
              {row.value}
            </dd>
          </div>
        ))}
      </dl>

      <Link
        to="/container/$number"
        params={{ number: container.number }}
        className="body inline-flex min-h-11 items-center gap-1.5 self-start rounded-sm font-medium underline decoration-1 underline-offset-3 hover:decoration-2 focus-visible:decoration-2"
      >
        {t('yardBlock.panel.viewContainer')}
        <ArrowRight aria-hidden="true" className="size-4" />
      </Link>
    </>
  )
}

/** Số container: tách nhóm bằng khoảng cách CSS, không phải ký tự, nên sao chép ra chuỗi liền; số
 *  không đúng dạng thì hiện nguyên dạng máy chủ trả. Tách nhóm qua src/lib/container-number.ts. */
function ContainerNumber({ container }: { container: CellContainerOut }) {
  const { t } = useTranslation()
  const parts = containerNumberParts(container.number)

  return (
    <p className="flex flex-col gap-0.5">
      <span className="label text-muted-foreground">{t('yardBlock.panel.fields.container')}</span>
      <span className="font-mono text-lg font-medium text-ink" data-slot="panel-number">
        {parts ? (
          <>
            {/* Trình đọc màn hình đọc dạng tách nhóm; phần này không vào bản sao chép. */}
            <span className="sr-only select-none">{container.number_display}</span>
            <span aria-hidden="true">
              {parts[0]}
              <span className="ml-[0.5ch]">{parts[1]}</span>
              <span className="ml-[0.5ch]">{parts[2]}</span>
            </span>
          </>
        ) : (
          container.number_display
        )}
      </span>
    </p>
  )
}
