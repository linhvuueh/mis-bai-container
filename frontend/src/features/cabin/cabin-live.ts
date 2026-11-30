// Đường dẫn tương đối, chỉ nhập kiểu hoặc file không dùng alias `@/`: test đơn vị
// (tests/unit/cabin-live.test.ts, tsconfig.node.json không có alias) import file này.
import type { CabinActionOut, CabinOrderOut, CabinOrdersOut } from '../../client/types.gen.ts'
import {
  applyQueue,
  diffQueue,
  receiveQueue,
  releaseQueue,
  type QueueSnapshot,
  type QueueView,
} from '../work-orders/queue.ts'
import { applyOutcome, type OutcomeStatusLabels } from './cabin-orders.ts'

// Luật thuần của R1 · Cabin RTG, phần cập nhật trực tiếp (story 4.6 phần B; UX-DR28, UX-DR35, NFR-03):
// "bản chụp đang hiện" của danh sách lệnh cabin, dựng trên bản chụp của D5 (queue.ts `receiveQueue`,
// `applyQueue`, `releaseQueue`, `diffQueue`) qua một adapter mỏng:
//
// - Danh sách cabin là `[current, ...next]` của GET /api/cabin/orders, khóa theo `rtg_code`. Lần tải đầu
//   hoặc đổi RTG: thay thẳng, không "Mới", không đọc câu nào.
// - Ngón tay đang chạm vùng lệnh (`holding`): đổi thành phần hay thứ tự thì chờ, áp khi bỏ giữ
//   (`releaseCabin`). Chỉ đổi nội dung dòng (trạng thái, lý do, ô đích) thì áp ngay, kể cả khi đang giữ, kể
//   cả khi cùng lần đó thành phần hay thứ tự đổi (`refreshShown`: dòng đang hiện lấy nội dung mới theo id).
// - Lệnh Đang làm đang hiện ở vị trí hiện tại không bao giờ bị thay hay dời (`keepInProgress`): máy chủ
//   vốn đặt lệnh Đang làm ở `current`; quy tắc này giữ nó cả khi máy chủ trả thứ tự khác mà lệnh vẫn
//   Đang làm. Lệnh hiện tại còn Đã phát hành thì theo máy chủ (lệnh ưu tiên cao hơn lên làm lệnh hiện
//   tại, khớp thứ tự D5).
// - Lần áp có lệnh mới (`freshIds`): dải "Lệnh mới: L-1215, ở vị trí Tiếp theo" (`banner`), `seq` tăng để
//   màn đọc câu đó một lần và rung, chip "Mới" (`newIds`). Chip giữ tới lần áp kế tiếp có lệnh mới hoặc
//   lệnh rời danh sách, như D5. Dải không tự ẩn: mất khi một lần áp sau đó cho thấy mọi lệnh trong dải đã
//   rời danh sách hoặc đã lên vị trí hiện tại (lệnh vào thẳng vị trí hiện tại thì dải vẫn giữ), hoặc khi
//   màn gọi `dismissBanner` (lần chạm kế tiếp ngoài vùng giữ).
// - Kết quả "Bắt đầu"/"Hoàn thành" của chính Lái RTG (`outcomeCabin`) áp ngay, kể cả khi đang giữ;
//   không tính là lệnh mới, không đọc câu "Lệnh mới". "Báo sự cố" (story 4.7 phần B) cũng vậy, và lần đọc
//   lại ngay sau đó (`receiveOwnCabin`) cũng áp ngay, không tính là lệnh mới.
//
// Không gọi API, không đọc i18n: trả khóa dịch kèm giá trị, màn tự dịch.

/** Bỏ giữ 1 giây sau khi ngón tay rời màn hình (EXPERIENCE.md "Hàng đợi và độ mới dữ liệu"). */
export const HOLD_RELEASE_MS = 1_000

/** Số lệnh kế tiếp máy chủ trả (dòng xem trước). */
const PREVIEW_SIZE = 3

export interface NewOrdersBanner {
  /** Id các lệnh mới của lần áp, theo thứ tự danh sách. */
  ids: readonly number[]
  /** Mã các lệnh đó (giữ lại cả khi lệnh đã rời danh sách). */
  codes: readonly string[]
  /** Lệnh mới vào thẳng vị trí hiện tại lúc dải hiện: đứng ở đó không làm dải mất. */
  enteredCurrent: number | null
}

export interface CabinLiveView {
  /** Bản chụp D5: khóa là `rtg_code`, dòng là `[current, ...next]`, `count` là tổng số lệnh của RTG. */
  queue: QueueView<CabinOrderOut>
  /** Id mang chip "Mới". */
  newIds: readonly number[]
  /** Dải "Lệnh mới"; null là không hiện. */
  banner: NewOrdersBanner | null
  /** Tăng mỗi lần có lệnh mới (dải mới): màn đọc câu một lần và rung. */
  seq: number
}

// ---------------------------------------------------------------------------------------
// Adapter: dữ liệu cabin ↔ dòng của bản chụp
// ---------------------------------------------------------------------------------------

/** Lệnh Đang làm đang hiện ở vị trí hiện tại (`shown`) mà vẫn Đang làm trong danh sách mới thì giữ ở đầu;
 *  các lệnh khác giữ thứ tự máy chủ. */
export function keepInProgress(shown: CabinOrderOut | null, rows: readonly CabinOrderOut[]): CabinOrderOut[] {
  if (shown?.status !== 'IN_PROGRESS') return [...rows]
  const index = rows.findIndex((row) => row.id === shown.id)
  if (index <= 0 || rows[index].status !== 'IN_PROGRESS') return [...rows]
  return [rows[index], ...rows.slice(0, index), ...rows.slice(index + 1)]
}

/** Dòng của bản chụp từ dữ liệu cabin: `[current, ...next]`; `count` 0 hoặc không có lệnh hiện tại thì
 *  rỗng (như `currentOrder`). `shown`: các dòng đang hiện (cùng RTG), để giữ lệnh Đang làm. */
export function cabinRows(
  data: Pick<CabinOrdersOut, 'current' | 'next' | 'count'>,
  shown: readonly CabinOrderOut[] | null,
): CabinOrderOut[] {
  if (data.current === null || data.count <= 0) return []
  return keepInProgress(shown?.[0] ?? null, [data.current, ...data.next])
}

/** Dữ liệu cabin của bản chụp đang hiện (cùng dạng GET /api/cabin/orders). */
export function cabinData(view: CabinLiveView): CabinOrdersOut {
  const [current, ...next] = view.queue.snapshot.rows
  return {
    rtg_code: view.queue.key === '' ? null : view.queue.key,
    current: current ?? null,
    next,
    count: view.queue.snapshot.count,
  }
}

function snapshotOf(data: CabinOrdersOut, shown: readonly CabinOrderOut[] | null): QueueSnapshot<CabinOrderOut> {
  return { rows: cabinRows(data, shown), count: data.count }
}

// ---------------------------------------------------------------------------------------
// Nhận, bỏ giữ, kết quả của chính mình
// ---------------------------------------------------------------------------------------

/** Nhận dữ liệu vừa về. `holding`: ngón tay đang chạm vùng lệnh (hoặc chưa tới 1 giây sau khi thả). */
export function receiveCabin(view: CabinLiveView | null, data: CabinOrdersOut, holding: boolean): CabinLiveView {
  const key = data.rtg_code ?? ''
  if (view === null || view.queue.key !== key) {
    return { queue: receiveQueue(null, key, snapshotOf(data, null), false), newIds: [], banner: null, seq: view?.seq ?? 0 }
  }
  return settle(view, refreshShown(receiveQueue(view.queue, key, snapshotOf(data, view.queue.snapshot.rows), holding)), false)
}

/** Đang giữ và có danh sách chờ: nội dung các dòng đang hiện (trạng thái, lý do, ô đích, sự cố) vẫn lấy theo
 *  danh sách chờ (theo id), giữ nguyên thứ tự và thành phần đang hiện. Không có gì khác thì giữ nguyên. */
export function refreshShown(queue: QueueView<CabinOrderOut>): QueueView<CabinOrderOut> {
  if (queue.pending === null) return queue
  const latest = new Map(queue.pending.rows.map((row) => [row.id, row]))
  const shown = queue.snapshot.rows
  const rows = shown.map((row) => latest.get(row.id) ?? row)
  if (rows.every((row, index) => JSON.stringify(row) === JSON.stringify(shown[index]))) return queue
  return { ...queue, snapshot: { ...queue.snapshot, rows } }
}

/** Bỏ giữ: áp danh sách đang chờ (nếu có). */
export function releaseCabin(view: CabinLiveView): CabinLiveView {
  return view.queue.pending === null ? view : settle(view, releaseQueue(view.queue), false)
}

/** Kết quả "Bắt đầu"/"Hoàn thành" của chính Lái RTG: áp ngay lên bản đang hiện (`applyOutcome`), kể cả khi
 *  đang giữ; danh sách đang chờ bị bỏ (lần đọc lại ngay sau kết quả mang dữ liệu mới). Không phải lệnh mới. */
export function outcomeCabin(view: CabinLiveView, result: CabinActionOut, labels: OutcomeStatusLabels): CabinLiveView {
  const data = cabinData(view)
  const after = applyOutcome(data, result, labels)
  if (after === data) return view
  return settle(view, applyQueue(view.queue, snapshotOf(after, null)), true)
}

/** Lần đọc lại ngay sau "Báo sự cố" của chính Lái RTG (story 4.7 phần B): máy chủ đã đưa lệnh độc lập kế
 *  tiếp lên đầu; áp ngay kể cả khi đang giữ, không tính là lệnh mới (không dải, không câu, không chip "Mới").
 *  Đổi RTG thì như lần tải đầu. */
export function receiveOwnCabin(view: CabinLiveView | null, data: CabinOrdersOut): CabinLiveView {
  const key = data.rtg_code ?? ''
  if (view === null || view.queue.key !== key) return receiveCabin(view, data, false)
  return settle(view, applyQueue(view.queue, snapshotOf(data, view.queue.snapshot.rows)), true)
}

/** Lần chạm kế tiếp ngoài vùng giữ: dải "Lệnh mới" mất (chip "Mới" giữ nguyên). */
export function dismissBanner(view: CabinLiveView): CabinLiveView {
  return view.banner === null ? view : { ...view, banner: null }
}

/** Sau một bước của bản chụp D5: lần áp có lệnh mới thì dải mới, `seq` tăng, chip theo lệnh mới; lần áp có
 *  lệnh rời danh sách thì bỏ chip; lần áp nào cũng xét dải cũ còn đúng không. */
function settle(view: CabinLiveView, queue: QueueView<CabinOrderOut>, own: boolean): CabinLiveView {
  if (queue === view.queue) return view
  const before = view.queue.snapshot
  const after = queue.snapshot
  // Chỉ đổi danh sách đang chờ: bản đang hiện không đổi.
  if (after === before) return { ...view, queue }
  const diff = diffQueue(before.rows, after.rows)
  const fresh = own ? [] : freshIds(before, after, diff.added, diff.removed.length)
  if (fresh.length > 0) {
    const first = after.rows[0]?.id
    return {
      queue,
      newIds: fresh,
      banner: {
        ids: fresh,
        codes: fresh.map((id) => after.rows.find((row) => row.id === id)?.code ?? ''),
        enteredCurrent: first !== undefined && fresh.includes(first) ? first : null,
      },
      seq: view.seq + 1,
    }
  }
  const membership = diff.added.length > 0 || diff.removed.length > 0
  return {
    queue,
    newIds: membership ? [] : view.newIds,
    banner: resolveBanner(view.banner, after.rows),
    seq: view.seq,
  }
}

/** Id thật sự mới trong `added` (id có ở bản mới mà chưa có ở bản đang hiện). Máy chủ chỉ trả lệnh hiện
 *  tại và 3 lệnh kế tiếp, nên một lệnh cũ đang khuất có thể lộ ra khi lệnh phía trên rời đi (vd. ngay sau
 *  "Hoàn thành"): đó không phải lệnh mới. Số lệnh mới tối đa là phần `count` tăng cộng số dòng đang hiện đã
 *  rời đi (`removed`); lệnh khuất lộ ra luôn ở cuối, nên lấy các id đầu của `added`. */
export function freshIds(
  before: Pick<QueueSnapshot<unknown>, 'count'>,
  after: Pick<QueueSnapshot<unknown>, 'count'>,
  added: readonly number[],
  removed: number,
): number[] {
  const room = Math.max(0, after.count - before.count + removed)
  return added.slice(0, room)
}

/** Dải cũ còn hiện không: mất khi mọi lệnh trong dải đã rời danh sách hoặc đã lên vị trí hiện tại (lệnh vào
 *  thẳng vị trí hiện tại lúc dải hiện thì không tính). */
export function resolveBanner(banner: NewOrdersBanner | null, rows: readonly CabinOrderOut[]): NewOrdersBanner | null {
  if (banner === null) return null
  const gone = banner.ids.every((id) => {
    const index = rows.findIndex((row) => row.id === id)
    return index < 0 || (index === 0 && id !== banner.enteredCurrent)
  })
  return gone ? null : banner
}

// ---------------------------------------------------------------------------------------
// Câu của dải và vùng aria-live
// ---------------------------------------------------------------------------------------

/** Vị trí của lệnh trong danh sách cabin: lệnh hiện tại, `next[0]` "Tiếp theo", `next[1]` "thứ 2",
 *  `next[2]` "thứ 3", ngoài phần xem trước "trong hàng đợi". */
export type NewOrderPosition = 'current' | 'next' | 'second' | 'third' | 'queue'

const POSITIONS: readonly NewOrderPosition[] = ['current', 'next', 'second', 'third']

/** Vị trí theo chỉ số trong `[current, ...next]`; không có trong danh sách thì "trong hàng đợi". */
export function orderPosition(index: number): NewOrderPosition {
  return index >= 0 && index <= PREVIEW_SIZE ? POSITIONS[index] : 'queue'
}

export type NewOrdersMessage =
  | { key: 'cabin.live.one'; values: { code: string }; positionKey: `cabin.live.position.${NewOrderPosition}` }
  | { key: 'cabin.live.many'; values: { count: number; codes: string } }

/** Câu của dải (cũng là câu vùng `aria-live` đọc một lần): một lệnh thì "Lệnh mới: L-1215, ở vị trí Tiếp
 *  theo" (vị trí theo bản đang hiện); nhiều lệnh thì "2 lệnh mới: L-1215, L-1216". */
export function newOrdersMessage(banner: NewOrdersBanner, rows: readonly CabinOrderOut[]): NewOrdersMessage {
  if (banner.ids.length === 1) {
    const index = rows.findIndex((row) => row.id === banner.ids[0])
    return {
      key: 'cabin.live.one',
      values: { code: banner.codes[0] },
      positionKey: `cabin.live.position.${orderPosition(index)}`,
    }
  }
  return { key: 'cabin.live.many', values: { count: banner.ids.length, codes: banner.codes.join(', ') } }
}
