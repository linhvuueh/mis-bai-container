import {
  hashKey,
  isCancelledError,
  keepPreviousData,
  skipToken,
  useQuery,
  useQueryClient,
  type QueryClient,
  type QueryKey,
} from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'

import { pollOptions } from '@/lib/api'
import { ApiError } from '@/lib/errors'
import { metaQuery } from '@/lib/meta'
import { pollDelay, POLL_INTERVAL_MS, type FastPoll } from '@/lib/poll-interval'
import { serverNow } from '@/lib/server-clock'

// Nơi duy nhất làm poll trong SPA (AD-27, UX-DR27): mọi vùng tự cập nhật (D1, sau này D2, R1,
// D5, S1, hàng đợi G2/K3) dùng `usePolledQuery`, không gọi `setInterval` hay `refetchInterval`
// ở chỗ khác.
//
// - Lần tải đầu (và khi đổi khóa, vd. đổi bộ lọc) do react-query tự chạy, không gắn header poll.
//   Nút "Làm mới" (`refresh`) cũng không gắn: đó là thao tác của người dùng.
// - Có dữ liệu rồi thì poll mỗi `POLL_INTERVAL_MS`, gắn `X-MIS-Poll: 1` (máy chủ không tính là
//   hoạt động, không gia hạn phiên, AD-17). Lần sau hẹn sau khi lần trước xong, nên không chồng
//   request khi máy chủ chậm.
// - `fastPoll` (nhịp nhanh có trần, src/lib/poll-interval.ts): poll mỗi `intervalMs` cho tới `untilMs`
//   rồi về nhịp thường. Chỉ G2 dùng (chờ gợi ý vị trí sau gate-in: 1 giây trong 30 giây, story 5.4
//   phần B). Không truyền thì nhịp 3 giây như cũ.
// - Tab ẩn (`document.visibilityState`) thì dừng; hiện lại thì poll ngay một lần rồi tiếp tục
//   nhịp cũ.
// - Poll lỗi thì giữ dữ liệu cũ. `updatedAt` là giờ máy chủ (src/lib/server-clock.ts) lúc nhận
//   lần cập nhật thành công gần nhất. `stale` bật khi poll lỗi mạng hoặc 5xx liên tục quá
//   `STALE_AFTER_MS` kể từ lần lỗi đầu (dòng độ mới đổi sang "Dữ liệu có thể đã cũ"); tuổi của
//   dữ liệu trong cache không tính. Tab ẩn thì bỏ đếm; hiện lại thì đếm lại từ lần lỗi kế tiếp.
//   `stale` đã bật thì giữ qua lúc ẩn/hiện tab, tới khi tải được (poll, hoặc `refresh` thành công:
//   cũng hủy hẹn giờ "cũ" đang chờ).
// - Poll trả 401/403: dừng poll, để luồng phiên (src/lib/session.ts) và route guard xử lý.
// - `paused` (nút "Tạm dừng cập nhật" của bảng dày, D5): không poll, hủy lần tải đang chạy, giữ dữ
//   liệu đang có; bỏ tạm dừng thì tải ngay một lần (không gắn header poll) rồi poll tiếp.
//
// Chờ GET /api/meta (độ lệch đồng hồ) trước lần tải đầu, để `updatedAt` và "n giây trước" cùng
// một thang giờ máy chủ ngay từ đầu. Meta lỗi `META_MAX_FAILURES` lần thì báo lỗi tải (`error`),
// "Thử lại" (`refresh`) tải lại meta.

/** Nhịp poll mặc định (3 giây; định nghĩa ở src/lib/poll-interval.ts, hàm thuần có test). */
export { POLL_INTERVAL_MS }
export type { FastPoll }

/** Quá ngưỡng này không có lần cập nhật thành công thì dữ liệu coi như cũ `[GIẢ ĐỊNH]`, epic
 *  context (UX-DR27). GET /api/meta chưa trả số này. */
export const STALE_AFTER_MS = 15_000

/** GET /api/meta lỗi chừng này lần (mỗi lần react-query thử lại có giãn cách) thì màn thôi chờ và
 *  báo lỗi tải kèm "Thử lại". Bộ theo dõi phiên vẫn tiếp tục thử ở nền. */
const META_MAX_FAILURES = 3

/** Tùy chọn cho một lần gọi: `headers` chỉ có ở lần poll; `signal` để hủy khi đổi khóa. */
export interface PollRequest {
  headers?: Record<string, string>
  signal: AbortSignal
}

interface Stamped<T> {
  value: T
  /** Giờ máy chủ (ms) lúc nhận. */
  updatedAt: number
}

interface PolledQueryOptions<T> {
  queryKey: QueryKey
  /** Gọi API qua client sinh, ví dụ `(request) => unwrap(getYardOverview({ query, ...request }))`. */
  queryFn: (request: PollRequest) => Promise<T>
  enabled?: boolean
  /** Tạm dừng cập nhật (nút "Tạm dừng cập nhật" của bảng dày, D5): không poll, hủy lần tải đang chạy
   *  lúc bấm dừng, giữ dữ liệu đang có, `stale` tắt. Lần tải đầu và lần đổi khóa vẫn chạy. Bỏ tạm dừng
   *  thì tải ngay một lần (không gắn header poll: đó là thao tác của người dùng) rồi poll tiếp. */
  paused?: boolean
  /** Nhịp nhanh có trần (`{ intervalMs, untilMs }`, giờ máy khách như `Date.now()`): poll mỗi
   *  `intervalMs` tới `untilMs`, rồi về `POLL_INTERVAL_MS`. Đổi giá trị không khởi động lại vòng poll:
   *  lần hẹn kế tiếp dùng giá trị mới. Mặc định không có (nhịp thường). */
  fastPoll?: FastPoll | null
}

export interface PolledQuery<T> {
  /** Dữ liệu đang hiện: của khóa hiện tại, hoặc của khóa trước trong lúc khóa mới đang tải. */
  data: T | undefined
  /** Giờ máy chủ (ms) của lần cập nhật thành công gần nhất. */
  updatedAt: number | undefined
  /** Quá `STALE_AFTER_MS` không cập nhật được. */
  stale: boolean
  /** Lần tải đầu đang chạy: chưa có dữ liệu nào để hiện (skeleton). */
  loading: boolean
  /** Lỗi khi chưa có dữ liệu nào (lần tải đầu lỗi); lỗi lúc poll không đặt trường này. */
  error: unknown
  /** Đang tải khóa mới (đổi bộ lọc) trong lúc vẫn hiện dữ liệu cũ. */
  switching: boolean
  /** Đang tải lại theo yêu cầu (`refresh`). */
  refreshing: boolean
  /** Tải lại ngay, không gắn header poll ("Làm mới", "Thử lại"). */
  refresh: () => void
}

export function usePolledQuery<T>({
  queryKey,
  queryFn,
  enabled = true,
  paused = false,
  fastPoll = null,
}: PolledQueryOptions<T>): PolledQuery<T> {
  const queryClient = useQueryClient()
  const fetcher = useRef(queryFn)
  const fast = useRef(fastPoll)
  useEffect(() => {
    fetcher.current = queryFn
    fast.current = fastPoll
  })
  // Cùng tùy chọn với bộ theo dõi phiên (src/lib/session.ts: thử lại mãi); thường đã có sẵn. Màn
  // chỉ chờ `META_MAX_FAILURES` lần lỗi, sau đó báo lỗi tải kèm "Thử lại" thay vì skeleton mãi.
  const meta = useQuery({ ...metaQuery, retry: true })
  const metaFailed = meta.data === undefined && (meta.isError || meta.failureCount >= META_MAX_FAILURES)
  const active = enabled && meta.data !== undefined
  const key = hashKey(queryKey)

  const query = useQuery({
    queryKey,
    queryFn: ({ signal }) => stamp(fetcher.current, { signal }),
    enabled: active,
    // Đổi khóa: giữ dữ liệu cũ cho tới khi khóa mới về (không nháy về skeleton).
    placeholderData: keepPreviousData,
    // Lỗi thì báo ngay; tự cập nhật là việc của vòng poll bên dưới.
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
  const hasData = query.data !== undefined && !query.isPlaceholderData

  // Khóa (băm) đang "cũ": quá `STALE_AFTER_MS` kể từ lần poll lỗi đầu tiên của chuỗi lỗi hiện
  // tại. Chỉ đặt trong hẹn giờ và bộ nghe sự kiện của vòng poll bên dưới; tuổi của dữ liệu trong
  // cache (vd. quay lại màn, đổi về bộ lọc cũ) không làm `stale` bật.
  const [staleKey, setStaleKey] = useState<string | null>(null)
  // Hẹn giờ bật `stale` của chuỗi lỗi hiện tại; dùng chung giữa vòng poll và `refresh` (tải được thì hủy).
  const staleTimer = useRef<number | undefined>(undefined)

  useEffect(() => {
    if (!active || !hasData || paused) return
    let timer: number | undefined
    let stopped = false

    function schedule(delay: number) {
      window.clearTimeout(timer)
      timer = undefined
      if (stopped || document.visibilityState !== 'visible') return
      timer = window.setTimeout(() => void poll(), delay)
    }

    /** Bỏ hẹn giờ "cũ" đang chờ (nếu có); `stale` đã bật thì giữ nguyên. */
    function cancelStaleClock() {
      window.clearTimeout(staleTimer.current)
      staleTimer.current = undefined
    }

    /** Chuỗi lỗi kết thúc (poll được, hoặc 401/403): bỏ hẹn giờ "cũ", tắt `stale`. */
    function resetStale() {
      cancelStaleClock()
      setStaleKey((current) => (current === key ? null : current))
    }

    /** Lần lỗi đầu của một chuỗi lỗi: hẹn bật `stale` sau `STALE_AFTER_MS` nếu vẫn chưa poll được. */
    function startStaleClock() {
      if (staleTimer.current !== undefined) return
      staleTimer.current = window.setTimeout(() => {
        staleTimer.current = undefined
        setStaleKey(key)
      }, STALE_AFTER_MS)
    }

    async function poll() {
      timer = undefined
      if (stopped || document.visibilityState !== 'visible') return
      // Đang có lần tải khác (lần đầu của khóa, "Làm mới"): để nó xong, hẹn lần sau.
      if (queryClient.getQueryState(queryKey)?.fetchStatus !== 'fetching') {
        try {
          await queryClient.fetchQuery({
            queryKey,
            queryFn: ({ signal }) => stamp(fetcher.current, { ...pollOptions(), signal }),
            staleTime: 0,
            retry: false,
          })
          if (!stopped) resetStale()
        } catch (error) {
          if (stopped) return
          const status = error instanceof ApiError ? error.status : null
          // 401, 403: phiên hết hay mất quyền. Dừng poll; luồng phiên (src/lib/session.ts) và
          // route guard lo phần còn lại. Dữ liệu cũ vẫn hiện, không báo "đang thử kết nối lại".
          if (status === 401 || status === 403) {
            stopped = true
            resetStale()
            return
          }
          // Chỉ lỗi mạng và 5xx tính là mất kết nối; lỗi khác (422, 429) cứ poll tiếp. Lần poll bị
          // hủy ("Làm mới" chen ngang) không phải lỗi.
          if (!isCancelledError(error) && (status === null || status >= 500)) startStaleClock()
        }
      }
      schedule(pollDelay(Date.now(), fast.current))
    }

    function onVisibilityChange() {
      if (stopped) return
      window.clearTimeout(timer)
      timer = undefined
      // Tab ẩn: không poll nên cũng không tính giờ "cũ". Hiện lại: poll ngay; lỗi thì đếm lại từ đầu.
      // `stale` đã bật thì giữ tới khi poll được (máy chủ có thể vẫn chưa trả lời).
      cancelStaleClock()
      if (document.visibilityState === 'visible') void poll()
    }

    document.addEventListener('visibilitychange', onVisibilityChange)
    schedule(pollDelay(Date.now(), fast.current))
    return () => {
      stopped = true
      window.clearTimeout(timer)
      cancelStaleClock()
      document.removeEventListener('visibilitychange', onVisibilityChange)
    }
    // `key` là băm của `queryKey`: đổi khóa thì vòng poll mới.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, hasData, key, paused, queryClient])

  const [refreshing, setRefreshing] = useState(false)
  const { refetch } = query

  // Bỏ tạm dừng: tải ngay một lần. Dữ liệu chưa có thì lần tải đầu của react-query đã lo. Tải được
  // thì bỏ dấu "cũ" của chuỗi lỗi trước lúc tạm dừng (nếu có).
  const wasPaused = useRef(paused)
  useEffect(() => {
    const resumed = wasPaused.current && !paused
    const pausing = !wasPaused.current && paused
    wasPaused.current = paused
    // Vừa tạm dừng: hủy lần tải đang chạy (poll, "Làm mới"), để kết quả về sau lúc dừng không đổi dữ
    // liệu đang hiện (react-query trả lại trạng thái trước lần tải đó). Khóa chưa có dữ liệu (lần tải
    // đầu sau khi đổi lọc) thì để lần tải đó xong, không thì màn chờ mãi.
    if (pausing) {
      if (hasData) void queryClient.cancelQueries({ queryKey, exact: true })
      return
    }
    if (!resumed || !active || !hasData) return
    void refetch({ cancelRefetch: false }).then((result) => {
      if (result.isSuccess) setStaleKey((current) => (current === key ? null : current))
    })
    // `key` là băm của `queryKey`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paused, active, hasData, key, queryClient, refetch])

  const { refetch: refetchMeta } = meta
  const refresh = useCallback(() => {
    setRefreshing(true)
    // Meta chưa có (lỗi): tải lại meta; có meta thì lần tải đầu của khóa tự chạy theo sau.
    const pending = metaFailed ? refetchMeta({ cancelRefetch: true }) : refetch({ cancelRefetch: true })
    void pending
      .then((result) => {
        // Tải được: chuỗi lỗi kết thúc (như một lần poll được), không chờ nhịp poll kế tiếp.
        if (metaFailed || !result.isSuccess) return
        window.clearTimeout(staleTimer.current)
        staleTimer.current = undefined
        setStaleKey((current) => (current === key ? null : current))
      })
      .finally(() => setRefreshing(false))
  }, [key, metaFailed, refetch, refetchMeta])

  const firstLoadError = query.data === undefined && query.isError ? query.error : null
  return {
    data: query.data?.value,
    updatedAt: query.data?.updatedAt,
    stale: staleKey === key && hasData && !paused,
    loading: query.data === undefined && !query.isError && !metaFailed,
    error: firstLoadError ?? (metaFailed && query.data === undefined ? (meta.error ?? meta.failureReason) : null),
    switching: query.isPlaceholderData,
    refreshing,
    refresh,
  }
}

/** Chỉ đọc dữ liệu đang có của một vùng tự cập nhật (cùng `queryKey` với `usePolledQuery` ở nơi khác),
 *  không tải và không poll: ví dụ header hiện trường của Lái RTG đọc `/api/me` mà màn cabin R1 đang
 *  poll, để header và màn đổi cùng lúc mà không gọi API hai lần. Chưa có dữ liệu (màn poll chưa mở,
 *  hoặc cache đã bị dọn) thì undefined. */
export function usePolledQueryData<T>(queryKey: QueryKey): T | undefined {
  const query = useQuery<Stamped<T>>({ queryKey, queryFn: skipToken })
  return query.data?.value
}

/** Đọc (không hook) dữ liệu đang có của một vùng tự cập nhật, ví dụ ngay sau `refetchQueries` ("Tải lại"
 *  của D3 cần `version` mới của dòng). Chưa có dữ liệu thì undefined. */
export function readPolledQueryData<T>(queryClient: QueryClient, queryKey: QueryKey): T | undefined {
  return queryClient.getQueryData<Stamped<T>>(queryKey)?.value
}

/** Đặt ngay dữ liệu đang có của một vùng tự cập nhật theo kết quả một thao tác (ví dụ cabin R1 sau
 *  "Bắt đầu"), trước lần đọc lại (`refresh`). Giữ `updatedAt` của lần tải gần nhất: độ mới vẫn là của
 *  lần đọc từ máy chủ. Chưa có dữ liệu thì không làm gì. */
export function updatePolledQueryData<T>(queryClient: QueryClient, queryKey: QueryKey, update: (value: T) => T) {
  queryClient.setQueryData<Stamped<T>>(queryKey, (previous) =>
    previous === undefined ? previous : { ...previous, value: update(previous.value) },
  )
}

/** Đặt dữ liệu đầu của một vùng tự cập nhật từ phản hồi của một thao tác (ví dụ G2: phản hồi 200 của
 *  "Xác nhận gate-in" đã là trạng thái gate-in), để `usePolledQuery` cùng khóa poll tiếp từ đó thay vì
 *  chờ lần tải đầu. `updatedAt` là giờ máy chủ lúc nhận phản hồi. */
export function setPolledQueryData<T>(queryClient: QueryClient, queryKey: QueryKey, value: T) {
  queryClient.setQueryData<Stamped<T>>(queryKey, { value, updatedAt: serverNow() })
}

async function stamp<T>(fetch: (request: PollRequest) => Promise<T>, request: PollRequest): Promise<Stamped<T>> {
  const value = await fetch(request)
  return { value, updatedAt: serverNow() }
}
