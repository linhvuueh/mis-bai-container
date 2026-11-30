import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { OctagonX } from 'lucide-react'
import { useCallback, useEffect, useId, useRef, useState, type PointerEvent as ReactPointerEvent, type Ref } from 'react'
import { useTranslation } from 'react-i18next'

import {
  completeWorkOrder,
  startWorkOrder,
  type CabinActionIn,
  type CabinActionOut,
  type CabinOrderOut,
  type CabinOrdersOut,
} from '@/client'
import { Banner } from '@/components/ui/banner'
import { Button } from '@/components/ui/button'
import { FieldActions, FieldPrimaryButton } from '@/components/ui/field-actions'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { OrderCard, OrderPreviewList } from '@/components/ui/order-card'
import {
  actionErrorView,
  applyOutcome,
  COOLDOWN_MS,
  currentOrder,
  outcomeAnnouncement,
  primaryButton,
  startsCooldown,
  type ActionErrorView,
  type CabinActionKind,
} from '@/features/cabin/cabin-orders'
import {
  cabinData,
  dismissBanner,
  HOLD_RELEASE_MS,
  newOrdersMessage,
  outcomeCabin,
  receiveCabin,
  releaseCabin,
  type CabinLiveView,
  type NewOrdersMessage,
} from '@/features/cabin/cabin-live'
import { ContainerOutline } from '@/features/cabin/container-outline'
import { cabinKeys, useCabinMe, useCabinOrders } from '@/features/cabin/queries'
import { cabinState, cabinStateKey, type CabinState } from '@/features/cabin/shift-label'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS } from '@/features/shell/screens'
import { isRetryable, useAction } from '@/lib/actions'
import { useConnection } from '@/lib/connection'
import type { ApiError } from '@/lib/errors'
import { formatInteger } from '@/lib/format'
import type { Me } from '@/lib/me'
import { metaQuery } from '@/lib/meta'
import { updatePolledQueryData } from '@/lib/polled-query'
import { useServerNow } from '@/lib/server-clock'
import { useWakeLock } from '@/lib/wake-lock'

// R1 · Cabin RTG (/cabin; FR-13, FR-14, FR-23, UX-DR6, UX-DR19, UX-DR51; story 4.1 phần B, 4.5 phần B),
// màn đầu của Lái RTG. Bề mặt: Cabin RTG, điện thoại trong cabin · Chế độ: Hiện trường · Núm 1/1/4 ·
// Theme: theo nút Sáng/Tối. Câu hỏi chính: lệnh tiếp theo là gì, đặt ở đâu? Khối lớn nhất là thẻ lệnh
// hiện tại (order-card); chưa có lệnh thì khối trạng thái bên dưới h1 "Cabin RTG". RTG, block và ca nằm
// ở dòng đầu header hiện trường (field-header.tsx).
//
// Ca hiện tại đọc từ GET /api/me (`shift`), lệnh từ GET /api/cabin/orders; cả hai tự cập nhật mỗi 3 giây
// (src/features/cabin/queries.ts), kèm dòng độ mới. Màn không tự tính ca. Trạng thái:
// - Chưa gán: "Ca này chưa được gán RTG. Liên hệ Điều độ/Quản trị." (không đọc lệnh).
// - Đã gán, chưa có lệnh (`count` 0): "Chưa có lệnh cho RTG-07. Lệnh mới sẽ hiện ở đây." kèm hình
//   container nét đơn.
// - Đã gán, có lệnh: thẻ lệnh hiện tại (lệnh Đang làm, không thì lệnh đầu hàng đợi, do máy chủ chọn),
//   tối đa 3 dòng xem trước, thanh đáy một nút chính.
// - RTG bảo trì: `banner-warning` "RTG-07 đang bảo trì. Lệnh chưa làm đã trả về hàng đợi."; lệnh Đang làm
//   giữ RTG (nếu còn) vẫn hiện dưới dải để làm xong.
// Lệnh tải lỗi trước lần dữ liệu đầu: "Không tải được hàng đợi lệnh." kèm "Thử lại".
//
// Nút chính (FieldActions + FieldPrimaryButton; "Báo sự cố" ở story 4.7): Đã phát hành → "Bắt đầu",
// Đang làm → "Hoàn thành", gửi `{target_version, rtg_id}` của lệnh qua `useAction` (Idempotency-Key).
// Khi gửi: `pending`, chữ "Đang bắt đầu…"/"Đang hoàn thành…". Kết quả đổi trạng thái lệnh (STARTED,
// DONE) thì nút mới khóa 1 giây (`aria-disabled`). Lệnh Tạm dừng: "Bắt đầu" `aria-disabled` kèm dòng lý
// do. Thành công: dữ liệu đổi ngay theo `order` trả về (`applyOutcome`), rồi đọc lại; vùng `aria-live`
// đọc "Đã bắt đầu L-…", "Đã hoàn thành L-…" hoặc "L-… tạm dừng: {lý do}". Lỗi: dòng `role="alert"` cạnh
// nút với câu của máy chủ (ô đích đổi thì thêm "Ô đích vừa đổi, đã tải lại lệnh." và đọc lại; mạng/5xx
// thì kèm "Thử lại" cùng key); lệnh hiện tại đổi sang lệnh khác thì dòng lỗi mất.
//
// Phân công hoặc trạng thái RTG đổi trong lúc màn mở thì màn và header đổi theo ở lần poll kế tiếp
// (≤ 5 giây), và vùng `aria-live="polite"` đọc đúng một câu (câu của trạng thái mới); dải bảo trì không
// tự đọc (`announce={false}`) để không đọc hai lần.
//
// Lệnh mới tự hiện (story 4.6 phần B; UX-DR28, UX-DR35; luật thuần ở cabin-live.ts): màn hiện một bản chụp
// của danh sách lệnh (`[current, ...next]`), dựng trên bản chụp của D5. Lần tải đầu hoặc đổi RTG thay
// thẳng. Ngón tay chạm vào vùng lệnh (thẻ, dải "Lệnh mới", dòng xem trước; `pointerdown`) thì danh sách
// giữ nguyên: đổi thành phần hay thứ tự chờ, áp 1 giây sau khi thả tay (`pointerup`/`pointercancel`; chạm
// lại trong 1 giây đó thì vẫn giữ). Chỉ đổi nội dung dòng thì áp ngay. Kết quả "Bắt đầu"/"Hoàn thành" của
// chính mình áp ngay, không tính là lệnh mới. Lệnh Đang làm ở vị trí hiện tại không bao giờ bị thay. Lần áp
// có lệnh mới: `banner-info` bản gọn ngay trên khối lệnh kế tiếp ("Lệnh mới: L-1215, ở vị trí Tiếp theo";
// `announce={false}`), vùng `aria-live` đọc đúng câu đó một lần, rung 200ms nếu trình duyệt hỗ trợ (không
// bao giờ là tín hiệu duy nhất), chip "Mới" trên thẻ hoặc dòng xem trước. Dải không tự ẩn: mất khi mọi lệnh
// trong dải đã rời danh sách hoặc đã lên vị trí hiện tại, hoặc ở lần chạm (`click`) kế tiếp ngoài vùng lệnh.
// Mất kết nối thì bản chụp giữ như cũ.
//
// Mất kết nối (story 4.6 phần A; UX-DR32, src/lib/connection.ts): trình duyệt offline, hoặc ca hay lệnh
// không tải lại được quá 15 giây (`stale`). Khi đó, ở đầu khối chính: `banner-warning` "Mất kết nối, đang
// thử lại" (`role="status"`), thay dải bảo trì (mỗi màn tối đa một dải), kể cả khi chưa gán RTG; nút chính
// và "Thử lại" `aria-disabled` kèm dòng "Mất kết nối, chưa gửi được." (lệnh tạm dừng thì lý do tạm dừng
// được ưu tiên); bộ gửi hành động khóa (`locked`), yêu cầu đang bay tự xong hoặc lỗi như cũ; thẻ lệnh, lệnh
// kế tiếp, trạng thái và dòng lỗi đang có giữ nguyên. Có mạng lại (sự kiện `online`) thì đọc lại ca và lệnh
// ngay. Hết mất kết nối: `banner-success` "Đã kết nối lại" (`role="status"`) thay chỗ dải trên, mất ở lần
// chạm (`click`) hoặc phím kế tiếp, hoặc khi mất kết nối lần nữa; RTG bảo trì thì dải bảo trì hiện lại
// thay cho dải này. Lần mở màn đầu khi đang có mạng không hiện gì.
// Đã có phân công thì giữ màn hình sáng (Wake Lock, src/lib/wake-lock.ts) nếu trình duyệt hỗ trợ.
//
// Xoay ngang: nội dung bên trái, nút ở cột phải (FieldActions). Khối co theo bề rộng, chữ xuống dòng,
// nên 320px không cuộn ngang; khoảng trống cuối nội dung bằng chiều cao thanh đáy.

interface ActionVars {
  kind: CabinActionKind
  orderId: number
  body: CabinActionIn
}

export function CabinScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  const cabin = useCabinMe()
  const data = cabin.data
  const state = data ? cabinState(data.shift) : null
  const sentence = state ? stateSentence(state, t) : ''
  const [announcement, announce] = useAnnouncement(state ? cabinStateKey(state) : null, sentence)

  const assigned = state !== null && state.kind !== 'unassigned'
  const orders = useCabinOrders(assigned)

  // Bản chụp đang hiện (cabin-live.ts). Điều chỉnh ngay lúc render khi có dữ liệu mới hoặc khi vừa bỏ giữ;
  // lần áp có lệnh mới thì đọc câu của dải (một lần). Bỏ phân công thì bỏ bản chụp: gán lại là lần tải đầu.
  const hold = useHold()
  const regionRef = useRef<HTMLDivElement>(null)
  const [live, setLive] = useState<CabinLiveView | null>(null)
  const [received, setReceived] = useState<CabinOrdersOut | undefined>(undefined)
  const adopt = (view: CabinLiveView, previous: CabinLiveView | null) => {
    setLive(view)
    if (view.banner !== null && view.seq !== (previous?.seq ?? 0)) {
      announce(newOrdersText(newOrdersMessage(view.banner, view.queue.snapshot.rows), t))
    }
  }
  const incoming = assigned ? orders.data : undefined
  if (incoming !== undefined && incoming !== received) {
    setReceived(incoming)
    adopt(receiveCabin(live, incoming, hold.holding), live)
  } else if (incoming === undefined && !assigned && (live !== null || received !== undefined)) {
    setLive(null)
    setReceived(undefined)
  } else if (live?.queue.pending && !hold.holding) {
    adopt(releaseCabin(live), live)
  }
  const shown = assigned && live !== null ? cabinData(live) : undefined
  const current = currentOrder(shown)
  const onOutcome = useCallback(
    (result: CabinActionOut) =>
      setLive((view) =>
        view
          ? outcomeCabin(view, result, { IN_PROGRESS: t('cabin.status.IN_PROGRESS'), SUSPENDED: t('cabin.status.SUSPENDED') })
          : view,
      ),
    [t],
  )

  // Rung khi có lệnh mới (không bao giờ là tín hiệu duy nhất: còn dải, câu đọc và chip "Mới").
  const liveSeq = live?.seq ?? 0
  useEffect(() => {
    if (liveSeq > 0) vibrate()
  }, [liveSeq])

  // Dải "Lệnh mới" mất ở lần chạm kế tiếp ngoài vùng lệnh (pha capture, như "Đã kết nối lại").
  const bannerShown = live?.banner != null
  useEffect(() => {
    if (!bannerShown) return
    const onClick = (event: MouseEvent) => {
      const region = regionRef.current
      if (region && event.target instanceof Node && region.contains(event.target)) return
      setLive((view) => (view ? dismissBanner(view) : view))
    }
    const options = { capture: true, passive: true }
    window.addEventListener('click', onClick, options)
    return () => window.removeEventListener('click', onClick, options)
  }, [bannerShown])
  const liveMessage =
    live?.banner && shown ? newOrdersText(newOrdersMessage(live.banner, live.queue.snapshot.rows), t) : null

  // Độ mới của cả màn: có lệnh thì tính cả hai vùng (ca và lệnh): cũ nếu một trong hai cũ, giờ cập nhật là
  // giờ của vùng cập nhật lâu nhất.
  const withOrders = assigned && orders.data !== undefined
  const freshness = {
    updatedAt: withOrders ? olderOf(cabin.updatedAt, orders.updatedAt) : cabin.updatedAt,
    stale: cabin.stale || (withOrders && orders.stale),
  }
  const refreshAll = () => {
    cabin.refresh()
    if (assigned) orders.refresh()
  }

  // Mất kết nối: offline, hoặc một trong hai vùng tự cập nhật đã cũ. Có mạng lại thì đọc lại ngay.
  const connection = useConnection({ stale: cabin.stale || (assigned && orders.stale), onReconnect: refreshAll })
  const { lost, reconnected, dismissReconnected } = connection
  // Mỗi màn tối đa một dải: "Mất kết nối" thay dải bảo trì; "Đã kết nối lại" thì nhường dải bảo trì (dải
  // bảo trì có thể kéo dài hàng giờ), nên bỏ luôn, để không bật ra khi bảo trì kết thúc.
  const maintenance = state?.kind === 'maintenance'
  if (reconnected && maintenance) dismissReconnected()
  // "Đã kết nối lại" mất ở lần chạm (click: sau khi nhấc tay, bố cục không dời giữa lần chạm) hoặc phím kế
  // tiếp; bắt ở pha capture để thao tác chặn lan truyền cũng tính.
  useEffect(() => {
    if (!reconnected) return
    const options = { capture: true, passive: true }
    window.addEventListener('click', dismissReconnected, options)
    window.addEventListener('keydown', dismissReconnected, options)
    return () => {
      window.removeEventListener('click', dismissReconnected, options)
      window.removeEventListener('keydown', dismissReconnected, options)
    }
  }, [reconnected, dismissReconnected])

  useWakeLock(assigned)

  return (
    <AppShell me={me} heading={t(SCREENS['/cabin'].titleKey)}>
      {/* Một câu cho mỗi lần trạng thái đổi trong lúc màn mở và mỗi kết quả "Bắt đầu"/"Hoàn thành"; lần
          hiện đầu không đọc. `key` đổi để câu giống lần trước vẫn được đọc lại. */}
      <p aria-live="polite" className="sr-only" data-slot="cabin-announcement">
        {announcement.text && <span key={announcement.seq}>{announcement.text}</span>}
      </p>

      {lost ? (
        <Banner variant="warning" data-connection="lost" title={t('cabin.connection.lost')} />
      ) : (
        reconnected &&
        !maintenance && <Banner variant="success" data-connection="reconnected" title={t('cabin.connection.reconnected')} />
      )}

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <p role="status" className="label-field text-muted-foreground">
          {cabin.loading ? t('cabin.loading') : assigned && orders.loading ? t('cabin.ordersLoading') : ''}
        </p>
        {data && (
          <Freshness
            size="field"
            updatedAt={freshness.updatedAt}
            stale={freshness.stale}
            refreshing={cabin.refreshing || (assigned && orders.refreshing)}
            onRefresh={refreshAll}
          />
        )}
      </div>

      {cabin.error ? (
        <LoadError
          message={t('cabin.error')}
          error={cabin.error}
          retrying={cabin.refreshing}
          onRetry={cabin.refresh}
          field
        />
      ) : state === null ? (
        <Skeleton />
      ) : state.kind === 'unassigned' ? (
        <StateBlock state={state} sentence={sentence} />
      ) : (
        <>
          {state.kind === 'maintenance' && !lost && (
            <Banner variant="warning" announce={false} data-cabin-state={state.kind} title={sentence} />
          )}
          {orders.error ? (
            <LoadError
              message={t('cabin.ordersError')}
              error={orders.error}
              retrying={orders.refreshing}
              onRetry={orders.refresh}
              field
            />
          ) : shown === undefined ? (
            <Skeleton />
          ) : current ? (
            <CabinOrders
              current={current}
              next={shown.next}
              newIds={live?.newIds ?? []}
              liveMessage={liveMessage}
              regionRef={regionRef}
              onRegionPointerDown={hold.start}
              maintenance={state.kind === 'maintenance'}
              lost={lost}
              onAnnounce={announce}
              onOutcome={onOutcome}
              onRefresh={orders.refresh}
            />
          ) : (
            state.kind === 'idle' && <StateBlock state={state} sentence={sentence} />
          )}
        </>
      )}
    </AppShell>
  )
}

/** Mốc cũ hơn của hai lần cập nhật (ms); thiếu một bên thì lấy bên còn lại. */
function olderOf(first: number | undefined, second: number | undefined): number | undefined {
  if (first === undefined) return second
  if (second === undefined) return first
  return Math.min(first, second)
}

function Skeleton() {
  return <div aria-hidden="true" className="h-28 rounded-xl bg-mist" />
}

function StateBlock({ state, sentence }: { state: CabinState; sentence: string }) {
  return (
    <div
      data-slot="cabin-state"
      data-cabin-state={state.kind}
      className="flex flex-col items-start gap-4 rounded-xl border border-line p-4 text-slate"
    >
      {state.kind === 'idle' && <ContainerOutline />}
      <p className="body-field text-pretty break-words">{sentence}</p>
    </div>
  )
}

interface CabinOrdersProps {
  current: CabinOrderOut
  next: readonly CabinOrderOut[]
  /** Id các lệnh mới (chip "Mới"). */
  newIds: readonly number[]
  /** Câu của dải "Lệnh mới"; null là không có dải. */
  liveMessage: string | null
  /** Vùng lệnh (thẻ, dải, dòng xem trước): chạm vào thì giữ danh sách. */
  regionRef: Ref<HTMLDivElement>
  onRegionPointerDown: (event: ReactPointerEvent<HTMLDivElement>) => void
  /** RTG đang bảo trì: dải bảo trì đã mang `data-cabin-state`. */
  maintenance: boolean
  /** Mất kết nối (src/lib/connection.ts): nút chính và "Thử lại" `aria-disabled`, bộ gửi khóa. */
  lost: boolean
  onAnnounce: (text: string) => void
  /** Kết quả "Bắt đầu"/"Hoàn thành": áp ngay lên bản chụp đang hiện. */
  onOutcome: (result: CabinActionOut) => void
  onRefresh: () => void
}

/** Lệnh hiện tại, lệnh kế tiếp và thanh đáy với nút chính. */
function CabinOrders({
  current,
  next,
  newIds,
  liveMessage,
  regionRef,
  onRegionPointerDown,
  maintenance,
  lost,
  onAnnounce,
  onOutcome,
  onRefresh,
}: CabinOrdersProps) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const now = useServerNow()
  const meta = useQuery(metaQuery)
  const noteId = useId()
  const offlineNoteId = useId()

  const [sending, setSending] = useState<CabinActionKind | null>(null)
  const [cooling, setCooling] = useState(false)
  const [failure, setFailure] = useState<{ orderId: number; kind: CabinActionKind; view: ActionErrorView } | null>(null)

  // Lệnh hiện tại đổi sang lệnh khác (làm xong, poll đổi thứ tự): dòng lỗi của lệnh cũ không còn đúng, và
  // nút khóa 1 giây để một lần chạm đang tới không "Bắt đầu" nhầm lệnh vừa hiện.
  const [seenOrderId, setSeenOrderId] = useState(current.id)
  if (current.id !== seenOrderId) {
    setSeenOrderId(current.id)
    setFailure(null)
    setCooling(true)
  }

  // Khóa 1 giây sau khi trạng thái lệnh đổi: chạm đúp không nhảy sang bước sau.
  useEffect(() => {
    if (!cooling) return
    const timer = window.setTimeout(() => setCooling(false), COOLDOWN_MS)
    return () => window.clearTimeout(timer)
  }, [cooling])

  const action = useAction<ActionVars, CabinActionOut>(
    ({ kind, orderId, body }, options) =>
      kind === 'start'
        ? startWorkOrder({ path: { order_id: orderId }, body, ...options })
        : completeWorkOrder({ path: { order_id: orderId }, body, ...options }),
    {
      onSuccess: (result) => {
        setSending(null)
        setFailure(null)
        // Bản đang hiện đổi ngay (kể cả khi đang giữ), rồi dữ liệu của query: lần nhận sau đó không khác gì.
        onOutcome(result)
        updatePolledQueryData<CabinOrdersOut>(queryClient, cabinKeys.orders, (value) =>
          applyOutcome(value, result, { IN_PROGRESS: t('cabin.status.IN_PROGRESS'), SUSPENDED: t('cabin.status.SUSPENDED') }),
        )
        if (startsCooldown(result)) setCooling(true)
        const sentence = outcomeAnnouncement(result)
        onAnnounce(t(sentence.key, sentence.values))
        onRefresh()
      },
      onError: (error: ApiError, vars) => {
        setSending(null)
        const view = actionErrorView(error, isRetryable(error))
        setFailure(view ? { orderId: vars.orderId, kind: vars.kind, view } : null)
        if (view?.reload) onRefresh()
      },
      // Mất kết nối: không gửi gì (không lưu để gửi sau); yêu cầu đang bay tự xong hoặc lỗi.
      locked: lost,
    },
  )

  const button = primaryButton(current, { sending: action.pending ? sending : null, cooling, offline: lost })
  // Lỗi chỉ còn đúng khi lệnh và thao tác của nút vẫn như lúc gửi (poll có thể đã đưa lệnh sang Đang làm).
  const shownFailure =
    failure !== null && failure.orderId === current.id && failure.kind === button?.action ? failure.view : null
  const suspended = button?.blocked === 'suspended'
  // Dòng "Mất kết nối, chưa gửi được." khi nút chính hoặc "Thử lại" đang khóa vì mất kết nối.
  const offlineNote = lost && (button?.blocked === 'offline' || shownFailure?.retry === true)

  function run(kind: CabinActionKind) {
    if (lost || current.rtg_id === null) return
    setFailure(null)
    setSending(kind)
    action.run({ kind, orderId: current.id, body: { target_version: current.target_version, rtg_id: current.rtg_id } })
  }

  /** "Thử lại" sau lỗi mạng/5xx: cùng Idempotency-Key, cùng thân (bộ gửi hành động giữ lần gửi đó). */
  function retry() {
    if (lost || !action.retryable || failure === null || action.pending) return
    setSending(failure.kind)
    action.retry()
  }

  const note =
    suspended || shownFailure || offlineNote ? (
      <div className="flex flex-col gap-2">
        {suspended && (
          <p id={noteId} data-slot="cabin-blocked" className="label-field text-pretty text-slate">
            {t('cabin.action.suspended')}
          </p>
        )}
        {shownFailure && (
          <div role="alert" data-slot="cabin-action-error" className="flex flex-col gap-2">
            <p className="body-field flex items-start gap-2 font-semibold text-destructive">
              <OctagonX aria-hidden="true" className="mt-1 size-5 shrink-0" />
              <span className="min-w-0 break-words">
                {shownFailure.message}
                {shownFailure.extraKey && <> {t(shownFailure.extraKey)}</>}
              </span>
            </p>
            {shownFailure.retry && (
              <Button
                type="button"
                variant="secondary"
                className="h-12"
                pending={action.pending}
                aria-disabled={lost || undefined}
                aria-describedby={offlineNote ? offlineNoteId : undefined}
                onClick={retry}
              >
                {action.pending ? t('cabin.action.retrying') : t('cabin.action.retry')}
              </Button>
            )}
          </div>
        )}
        {offlineNote && (
          <p id={offlineNoteId} data-slot="cabin-offline" className="label-field text-pretty text-slate">
            {t('cabin.connection.blocked')}
          </p>
        )}
      </div>
    ) : undefined

  return (
    <FieldActions
      note={note}
      primary={
        button && (
          <FieldPrimaryButton
            type="button"
            data-slot="cabin-primary"
            data-action={button.action}
            pending={button.pending}
            aria-disabled={button.blocked !== null || undefined}
            aria-describedby={suspended ? noteId : button.blocked === 'offline' ? offlineNoteId : undefined}
            onClick={() => run(button.action)}
          >
            {t(button.labelKey)}
          </FieldPrimaryButton>
        )
      }
    >
      <div
        ref={regionRef}
        data-slot="cabin-orders"
        data-cabin-state={maintenance ? undefined : 'orders'}
        className="flex min-w-0 flex-col gap-4"
        onPointerDown={onRegionPointerDown}
      >
        <OrderCard order={current} now={now} warningHours={meta.data?.cutoff_warning_hours} newIds={newIds} />
        {liveMessage && (
          <Banner variant="info" compact field announce={false} data-live="new-orders">
            {liveMessage}
          </Banner>
        )}
        <OrderPreviewList orders={next} newIds={newIds} />
      </div>
    </FieldActions>
  )
}

function stateSentence(state: CabinState, t: TFunction): string {
  switch (state.kind) {
    case 'unassigned':
      return t('cabin.unassigned')
    case 'idle':
      return t('cabin.idle', { rtg: state.rtgCode })
    case 'maintenance':
      return t('cabin.maintenance', { rtg: state.rtgCode })
  }
}

/** Câu của dải "Lệnh mới" (cũng là câu vùng `aria-live` đọc một lần). */
function newOrdersText(message: NewOrdersMessage, t: TFunction): string {
  if (message.key === 'cabin.live.one') return t(message.key, { ...message.values, position: t(message.positionKey) })
  return t(message.key, { count: formatInteger(message.values.count), codes: message.values.codes })
}

/** Rung 200ms nếu trình duyệt hỗ trợ; thiếu API hoặc lỗi thì bỏ qua lặng lẽ. */
function vibrate() {
  try {
    navigator.vibrate?.(200)
  } catch {
    // Trình duyệt chặn rung (vd. chưa có tương tác): không làm gì.
  }
}

/** Giữ danh sách khi chạm. `start` (pointerdown trong vùng lệnh) ghi con trỏ theo `pointerId`, bật giữ và hủy
 *  hẹn bỏ giữ đang chờ. Hết con trỏ đang chạm thì hẹn bỏ giữ sau `HOLD_RELEASE_MS`:
 *  - chuột, bút: `pointerup`/`pointercancel` của con trỏ đó;
 *  - ngón tay: `pointerup`; `pointercancel` không tính (kéo thành cuộn thì trình duyệt hủy con trỏ ngay khi
 *    ngón tay còn trên màn), mà chờ `touchend`/`touchcancel` khi không còn ngón nào (`touches` rỗng);
 *  - trang ẩn (`visibilitychange` → hidden) hoặc cửa sổ mất focus (`blur`): coi như mọi con trỏ đã nhấc, để
 *    giữ không kẹt mãi khi không bao giờ có sự kiện nhấc tay. */
function useHold(): { holding: boolean; start: (event: ReactPointerEvent<HTMLDivElement>) => void } {
  const [holding, setHolding] = useState(false)
  const pointers = useRef(new Map<number, string>())
  const timer = useRef<number | null>(null)

  const cancelRelease = useCallback(() => {
    if (timer.current === null) return
    window.clearTimeout(timer.current)
    timer.current = null
  }, [])

  useEffect(() => {
    const active = pointers.current
    const scheduleRelease = () => {
      cancelRelease()
      timer.current = window.setTimeout(() => {
        timer.current = null
        setHolding(false)
      }, HOLD_RELEASE_MS)
    }
    /** Bỏ các con trỏ khớp `lifted`; vừa hết con trỏ thì hẹn bỏ giữ. */
    const lift = (lifted: (id: number, type: string) => boolean) => {
      if (active.size === 0) return
      for (const [id, type] of active) if (lifted(id, type)) active.delete(id)
      if (active.size === 0) scheduleRelease()
    }
    const onPointerUp = (event: PointerEvent) => lift((id) => id === event.pointerId)
    const onPointerCancel = (event: PointerEvent) => lift((id, type) => id === event.pointerId && type !== 'touch')
    const onTouchEnd = (event: TouchEvent) => {
      if ((event.touches?.length ?? 0) > 0) return
      lift((_, type) => type === 'touch')
    }
    // Cửa sổ mất focus (chỉ sự kiện của chính window: blur của phần tử không nổi bọt) hoặc trang ẩn.
    const onBlur = () => lift(() => true)
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') lift(() => true)
    }
    const options = { capture: true, passive: true }
    window.addEventListener('pointerup', onPointerUp, options)
    window.addEventListener('pointercancel', onPointerCancel, options)
    window.addEventListener('touchend', onTouchEnd, options)
    window.addEventListener('touchcancel', onTouchEnd, options)
    window.addEventListener('blur', onBlur)
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      window.removeEventListener('pointerup', onPointerUp, options)
      window.removeEventListener('pointercancel', onPointerCancel, options)
      window.removeEventListener('touchend', onTouchEnd, options)
      window.removeEventListener('touchcancel', onTouchEnd, options)
      window.removeEventListener('blur', onBlur)
      document.removeEventListener('visibilitychange', onVisibility)
      cancelRelease()
    }
  }, [cancelRelease])

  const start = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      pointers.current.set(event.pointerId, event.pointerType)
      cancelRelease()
      setHolding(true)
    },
    [cancelRelease],
  )

  return { holding, start }
}

interface Announcement {
  text: string
  seq: number
}

/** Câu cho vùng `aria-live`: rỗng lúc đầu; khóa trạng thái đổi (sau lần có dữ liệu đầu tiên) thì là câu
 *  của trạng thái mới; `announce` đặt câu của một kết quả thao tác. Điều chỉnh state ngay lúc render khi
 *  khóa đổi, không qua effect. */
function useAnnouncement(key: string | null, sentence: string): [Announcement, (text: string) => void] {
  const [seenKey, setSeenKey] = useState<string | null>(key)
  const [announcement, setAnnouncement] = useState<Announcement>({ text: '', seq: 0 })
  if (key !== null && key !== seenKey) {
    if (seenKey !== null) setAnnouncement((previous) => ({ text: sentence, seq: previous.seq + 1 }))
    setSeenKey(key)
  }
  const announce = useCallback((text: string) => setAnnouncement((previous) => ({ text, seq: previous.seq + 1 })), [])
  return [announcement, announce]
}
