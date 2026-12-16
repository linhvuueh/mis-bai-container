import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useEffect, useSyncExternalStore } from 'react'

import { extendSession, getSession, type SessionOut } from '@/client'
import { onSessionExpiredResponse, pollOptions, unwrap } from '@/lib/api'
import { ErrorCode, toApiError, type ApiError } from '@/lib/errors'
import { rememberedEntrySearch } from '@/lib/login-entry'
import { metaQuery } from '@/lib/meta'

// Bộ theo dõi phiên (AD-17, AD-27, UX-DR31): nguồn duy nhất của SPA cho hạn phiên, cảnh báo
// sắp hết, gia hạn, heartbeat màn hiện trường, đồng bộ giữa các tab và luồng hết phiên.
//
// - Giờ còn lại tính theo `expires_at − server_now` của GET /api/session (hỏi kèm
//   `X-MIS-Poll: 1`, không gia hạn), cộng vào đồng hồ máy khách lúc nhận: lệch đồng hồ giữa
//   máy khách và máy chủ không làm sai hạn.
// - Tới lúc còn SESSION_EXPIRY_WARNING_SECONDS thì hỏi lại máy chủ (tab khác có thể vừa làm
//   việc), còn ít hơn ngưỡng mới bật cảnh báo. Khi cảnh báo đang hiện, hỏi lại ít nhất mỗi
//   30 giây và ngay sau lúc hết hạn để máy chủ kết luận.
// - Gia hạn (nút "Gia hạn", heartbeat) gọi POST /api/session/extend rồi phát tín hiệu
//   "đã gia hạn" cho các tab khác; tab nhận tín hiệu đóng cảnh báo và hỏi lại hạn mới.
// - Hết phiên: máy chủ trả 401 SESSION_EXPIRED ở bất kỳ API nào; hoặc đã tới hạn mà máy chủ
//   trả 401 khác hay không tới được máy chủ. Khi đó phát tín hiệu "đã hết", xóa cache
//   react-query, về C2 kèm `?next=` (đường dẫn hiện tại) và `het-phien=1`. Đã tới hạn mà máy
//   chủ trả lỗi khác (5xx, 429, 403) thì giữ cảnh báo và hỏi lại sau.
// Tín hiệu giữa các tab không mang dữ liệu phiên; không lưu gì của phiên vào localStorage.

/** Trạng thái hiển thị cho dialog (máy tính) và banner (hiện trường). */
export interface SessionWarningState {
  /** Còn ít hơn ngưỡng báo trước: hiện cảnh báo có nút "Gia hạn". */
  warning: boolean
  /** Đang gửi POST /api/session/extend. */
  extending: boolean
  /** Lỗi của lần gia hạn gần nhất (mạng, máy chủ), hiện trong dialog hoặc banner. */
  extendError: ApiError | null
}

/** Phiên kết thúc vì không hoạt động, hoặc đã bị đăng xuất ở nơi khác (máy chủ báo chưa
 *  đăng nhập). */
export type SessionEndReason = 'expired' | 'signed-out'

interface TrackerConfig {
  warningMs: number
  heartbeatMs: number
  /** Màn hiện trường: tương tác (chạm, phím) gửi heartbeat gia hạn phiên. */
  heartbeat: boolean
}

type Signal = 'extended' | 'expired'

const INITIAL_STATE: SessionWarningState = { warning: false, extending: false, extendError: null }
/** Hỏi lại máy chủ sau lúc hết hạn một chút, để máy chủ chắc chắn đã kết luận. */
const CONFIRM_DELAY_MS = 1000
/** Lần hỏi đầu không tới được máy chủ: thử lại sau chừng này. */
const RETRY_MS = 30_000
/** Cảnh báo đang hiện: hỏi lại máy chủ ít nhất mỗi chừng này. Cũng là lúc thử lại khi máy
 *  chủ trả lỗi (5xx, 429, 403) sau lúc hết hạn. */
const WARNING_RECHECK_MS = 30_000
const CHANNEL_NAME = 'mis-session'
/** Khóa tín hiệu dự phòng khi trình duyệt không có BroadcastChannel (chỉ mang tên tín hiệu). */
const SIGNAL_STORAGE_KEY = 'mis-session-signal'
/** C2: màn đăng nhập và bước "Đặt mật khẩu mới". Không phân biệt hoa thường như router. */
const LOGIN_PATH = /^\/dang-nhap/i

let state: SessionWarningState = INITIAL_STATE
const stateListeners = new Set<() => void>()

let config: TrackerConfig | null = null
/** Số khung đang mở bộ theo dõi (AppShell); 0 là đang dừng. */
let users = 0
/** Tăng mỗi lần bật/tắt: kết quả trả về muộn của lần trước bị bỏ. */
let generation = 0
/** Lúc hết phiên theo đồng hồ máy khách (ms, cùng thang với Date.now()). */
let deadline: number | null = null
let timer: number | undefined
let heartbeatTimer: number | undefined
/** Lúc gửi lần gia hạn gần nhất (nút hoặc heartbeat), để heartbeat không gửi dày hơn ngưỡng. */
let lastExtendAt = Number.NEGATIVE_INFINITY
let extendPromise: Promise<void> | null = null
/** Tăng mỗi lần gia hạn xong: kết quả của lần hỏi hạn gửi trước đó đã cũ, bỏ đi. */
let extendCount = 0
/** Phiên vừa kết thúc ở tab này; đặt lại khi có phiên mới (đăng nhập, khung mở lại). */
let endedBy: SessionEndReason | null = null
let endHandler: ((reason: SessionEndReason) => void) | null = null

function setState(patch: Partial<SessionWarningState>) {
  state = { ...state, ...patch }
  for (const listener of stateListeners) listener()
}

function running(): boolean {
  return users > 0 && config !== null
}

function clearTimers() {
  window.clearTimeout(timer)
  window.clearTimeout(heartbeatTimer)
  timer = undefined
  heartbeatTimer = undefined
}

/** Hạn theo đồng hồ máy khách: giờ còn lại do máy chủ tính, cộng vào lúc nhận. */
function deadlineFrom(status: SessionOut): number {
  return Date.now() + (Date.parse(status.expires_at) - Date.parse(status.server_now))
}

/** Đã tới hoặc đã qua lúc hết phiên theo hạn đang biết. */
function pastDeadline(): boolean {
  return deadline !== null && deadline <= Date.now()
}

/** Đặt hẹn giờ kế tiếp theo hạn đang biết, bật/tắt cảnh báo. Khi cảnh báo đang hiện, hỏi
 *  lại máy chủ ít nhất mỗi WARNING_RECHECK_MS (tab khác làm việc thì cảnh báo cũ đóng); lần
 *  hỏi cuối là ngay sau lúc hết hạn. */
function schedule() {
  window.clearTimeout(timer)
  timer = undefined
  if (!running() || deadline === null || config === null) return
  const remaining = deadline - Date.now()
  if (remaining <= config.warningMs) {
    if (!state.warning) setState({ warning: true, extendError: null })
    const untilConfirm = Math.max(remaining, 0) + CONFIRM_DELAY_MS
    timer = window.setTimeout(() => void check(), Math.min(untilConfirm, WARNING_RECHECK_MS))
  } else {
    if (state.warning) setState({ warning: false, extendError: null })
    timer = window.setTimeout(() => void check(), remaining - config.warningMs)
  }
}

/** Hỏi hạn phiên (poll, không gia hạn) rồi hẹn lại. */
async function check() {
  const current = generation
  const extendsBefore = extendCount
  try {
    const status = await unwrap(getSession(pollOptions()))
    if (current !== generation || !running() || extendsBefore !== extendCount) return
    deadline = deadlineFrom(status)
    schedule()
  } catch (error) {
    if (current !== generation || !running() || extendsBefore !== extendCount) return
    const apiError = toApiError(error)
    // 401 SESSION_EXPIRED: bộ nghe phản hồi (api.ts) đã chạy luồng hết phiên.
    if (apiError.code === ErrorCode.SESSION_EXPIRED) return
    const late = pastDeadline()
    if (apiError.status === 401) {
      // Đã tới hạn mà máy chủ báo chưa đăng nhập: tab khác vừa nhận SESSION_EXPIRED và phiên
      // đã bị hủy, nên vẫn là hết phiên. Chưa tới hạn: bị đăng xuất ở nơi khác.
      endSession(late ? 'expired' : 'signed-out')
      return
    }
    if (late) {
      // Đã tới hạn mà không tới được máy chủ: tự kết luận hết phiên.
      if (apiError.status === null) {
        endSession('expired')
        return
      }
      // Máy chủ trả lời nhưng lỗi (5xx, 429, 403): phiên có thể còn. Giữ cảnh báo, hỏi lại.
      if (!state.warning) setState({ warning: true, extendError: null })
      timer = window.setTimeout(() => void check(), WARNING_RECHECK_MS)
      return
    }
    // Chưa tới hạn: giữ hạn đang biết.
    if (deadline === null) {
      timer = window.setTimeout(() => void check(), RETRY_MS)
      return
    }
    schedule()
  }
}

/** Gia hạn phiên (nút "Gia hạn", heartbeat). Lời gọi trùng lúc đang gửi dùng chung một
 *  request. */
function extend(): Promise<void> {
  if (extendPromise) return extendPromise
  const current = generation
  lastExtendAt = Date.now()
  setState({ extending: true, extendError: null })
  extendPromise = (async () => {
    try {
      const status = await unwrap(extendSession())
      if (current !== generation || !running()) return
      extendCount += 1
      deadline = deadlineFrom(status)
      schedule()
      broadcast('extended')
    } catch (error) {
      if (current !== generation || !running()) return
      const apiError = toApiError(error)
      if (apiError.code === ErrorCode.SESSION_EXPIRED) return
      if (apiError.status === 401) {
        endSession(pastDeadline() ? 'expired' : 'signed-out')
        return
      }
      setState({ extendError: apiError })
    } finally {
      extendPromise = null
      if (state.extending) setState({ extending: false })
    }
  })()
  return extendPromise
}

/** Heartbeat màn hiện trường: mỗi tương tác xin gia hạn, gửi tối đa một lần mỗi
 *  SESSION_HEARTBEAT_INTERVAL_SECONDS; tương tác rơi vào lúc chờ thì gửi khi hết lúc chờ. */
function onInteraction() {
  if (!running() || !config?.heartbeat || heartbeatTimer !== undefined) return
  const wait = lastExtendAt + config.heartbeatMs - Date.now()
  if (wait <= 0) {
    void extend()
    return
  }
  heartbeatTimer = window.setTimeout(() => {
    heartbeatTimer = undefined
    if (running() && config?.heartbeat) void extend()
  }, wait)
}

const INTERACTION_EVENTS = ['pointerdown', 'keydown'] as const

function attachInteractions() {
  for (const type of INTERACTION_EVENTS) {
    window.addEventListener(type, onInteraction, { capture: true, passive: true })
  }
}

function detachInteractions() {
  for (const type of INTERACTION_EVENTS) {
    window.removeEventListener(type, onInteraction, { capture: true })
  }
}

/** Kết thúc phiên ở tab này: dừng theo dõi (cả nghe tương tác, để không còn heartbeat), báo
 *  các tab khác (nếu hết phiên), rồi giao cho nơi điều hướng (`useSessionEndRedirect`). Gọi
 *  lặp chỉ chạy lần đầu. */
function endSession(reason: SessionEndReason, fromOtherTab = false) {
  if (endedBy !== null) return
  endedBy = reason
  generation += 1
  clearTimers()
  detachInteractions()
  deadline = null
  setState(INITIAL_STATE)
  if (reason === 'expired' && !fromOtherTab) broadcast('expired')
  endHandler?.(reason)
}

// ---------------------------------------------------------------------------------------
// Đồng bộ giữa các tab: BroadcastChannel; trình duyệt không có thì dùng sự kiện `storage`
// với một khóa tín hiệu (ghi rồi xóa ngay, giá trị chỉ là tên tín hiệu kèm số ngẫu nhiên).
// Kênh và các bộ nghe của window/document chỉ tạo khi cần (lần bật đầu tiên, hoặc lần đầu
// phát tín hiệu), không tạo lúc import module.
// ---------------------------------------------------------------------------------------

let channel: BroadcastChannel | null = null
let listening = false

function ensureChannel(): BroadcastChannel | null {
  if (!channel && typeof BroadcastChannel !== 'undefined') {
    channel = new BroadcastChannel(CHANNEL_NAME)
    channel.onmessage = (event: MessageEvent<unknown>) => receive(event.data)
  }
  return channel
}

function broadcast(signal: Signal) {
  const current = ensureChannel()
  if (current) {
    current.postMessage(signal)
    return
  }
  try {
    window.localStorage.setItem(SIGNAL_STORAGE_KEY, `${signal}:${Math.random()}`)
    window.localStorage.removeItem(SIGNAL_STORAGE_KEY)
  } catch {
    // Bị chặn: các tab khác tự biết ở lần hỏi máy chủ kế tiếp.
  }
}

function receive(signal: unknown) {
  if (!running()) return
  if (signal === 'extended') {
    // Tab khác vừa gia hạn: đóng cảnh báo ngay, hỏi máy chủ hạn mới.
    window.clearTimeout(timer)
    timer = undefined
    setState({ warning: false, extendError: null })
    void check()
  } else if (signal === 'expired') {
    endSession('expired', true)
  }
}

/** Nghe tín hiệu của tab khác và việc tab hiện lại; chạy một lần ở lần bật đầu tiên. */
function listenOnce() {
  if (listening) return
  listening = true
  if (!ensureChannel()) {
    window.addEventListener('storage', (event) => {
      if (event.key === SIGNAL_STORAGE_KEY && event.newValue) receive(event.newValue.split(':')[0])
    })
  }
  // Tab quay lại (máy ngủ dậy, đổi tab): hẹn giờ có thể đã trễ, hỏi lại máy chủ ngay.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && running()) void check()
  })
}

// 401 SESSION_EXPIRED từ bất kỳ API nào của client sinh (kể cả route guard khi bộ theo dõi
// chưa bật), nên đăng ký ngay khi nạp module. Đây chỉ là một hàm trong api.ts, không phải
// bộ nghe của window/document.
onSessionExpiredResponse(() => endSession('expired'))

// ---------------------------------------------------------------------------------------
// Bật/tắt theo khung đã đăng nhập.
// ---------------------------------------------------------------------------------------

function start(next: TrackerConfig) {
  config = next
  users += 1
  if (users > 1) return
  generation += 1
  endedBy = null
  listenOnce()
  attachInteractions()
  void check()
}

function stop() {
  users = Math.max(0, users - 1)
  if (users > 0) return
  generation += 1
  clearTimers()
  detachInteractions()
  deadline = null
  setState(INITIAL_STATE)
}

/** Số phút làm tròn của một ngưỡng tính bằng giây (ít nhất 1), cho câu chữ trên màn. */
export function wholeMinutes(seconds: number): number {
  return Math.max(1, Math.round(seconds / 60))
}

/** Bật bộ theo dõi phiên khi khung đã đăng nhập đang mở (gọi ở AppShell). Ngưỡng lấy từ
 *  GET /api/meta; đọc meta lỗi thì thử lại mãi (lùi dần tới 30 giây mỗi lần), vì không có
 *  ngưỡng thì không có cảnh báo lẫn heartbeat. `heartbeat`: khi khung đang là khung hiện trường
 *  (GATE, Lái RTG dưới 1024px; src/features/shell/use-frame.ts), với Lái RTG ở mọi độ rộng (ca
 *  dài, kể cả R1 trên máy tính) và với GATE đang trực làn ở mọi độ rộng (hết phiên là mất làn đang chọn;
 *  src/features/shell/app-shell.tsx). GATE trên máy tính chưa chọn làn thì như các vai trò máy tính. */
export function useSessionTracker({ heartbeat }: { heartbeat: boolean }) {
  const meta = useQuery({ ...metaQuery, retry: true }).data
  const warningSeconds = meta?.session_expiry_warning_seconds
  const heartbeatSeconds = meta?.session_heartbeat_interval_seconds

  useEffect(() => {
    if (warningSeconds === undefined || heartbeatSeconds === undefined) return
    start({ warningMs: warningSeconds * 1000, heartbeatMs: heartbeatSeconds * 1000, heartbeat })
    return stop
  }, [warningSeconds, heartbeatSeconds, heartbeat])
}

function subscribe(listener: () => void) {
  stateListeners.add(listener)
  return () => stateListeners.delete(listener)
}

/** Trạng thái cảnh báo và hàm gia hạn cho dialog (top bar) và banner (header hiện trường). */
export function useSessionWarning(): SessionWarningState & { extend: () => Promise<void> } {
  const current = useSyncExternalStore(subscribe, () => state)
  return { ...current, extend }
}

// ---------------------------------------------------------------------------------------
// Về C2 sau khi phiên kết thúc, và quay lại đúng chỗ.
// ---------------------------------------------------------------------------------------

/** `next` hợp lệ: đường dẫn nội bộ bắt đầu bằng đúng một dấu `/`, không có `//`, không có
 *  scheme, không có ký tự điều khiển hay `\` (trình duyệt đổi `\` thành `/`), không phải C2.
 *  Sai thì null. Màn có tồn tại và vai trò có xem được không thì src/features/shell/after-login.ts
 *  xét tiếp (`nextScreenFor`). */
export function internalNextPath(value: unknown): string | null {
  if (typeof value !== 'string' || !value.startsWith('/') || value.includes('//')) return null
  for (const char of value) {
    const code = char.charCodeAt(0)
    if (code < 0x20 || code === 0x7f || char === '\\') return null
  }
  if (LOGIN_PATH.test(value)) return null
  try {
    if (new URL(value, window.location.origin).origin !== window.location.origin) return null
  } catch {
    return null
  }
  return value
}

interface LocationLike {
  pathname: string
  href: string
  search: unknown
}

/** Nơi về khi chưa đăng nhập. Phiên vừa hết ở tab này: C2 kèm `het-phien=1` và `next` là
 *  đường dẫn hiện tại (đang ở C2 thì giữ `next` sẵn có); không thì C2 trơn. Dùng cho cả
 *  `redirect()` trong `beforeLoad` lẫn `navigate()`, để hai nơi cùng về một chỗ. Khách hàng đã
 *  đăng nhập ở máy này thì về lối khách hàng (`rememberedEntrySearch`). */
export function loginTarget(location: LocationLike) {
  const entry = rememberedEntrySearch()
  if (endedBy !== 'expired') return { to: '/dang-nhap', search: entry, replace: true } as const
  const onLogin = LOGIN_PATH.test(location.pathname)
  const search = location.search as { next?: unknown } | null | undefined
  const next = internalNextPath(onLogin ? search?.next : location.href) ?? undefined
  return { to: '/dang-nhap', search: { ...entry, next, 'het-phien': 1 }, replace: true } as const
}

/** Đăng nhập thành công (src/lib/auth.ts): bắt đầu phiên mới. */
export function markSessionStarted() {
  endedBy = null
}

/** Gọi một lần ở route gốc: phiên kết thúc (hết hạn, hoặc bị đăng xuất ở nơi khác) thì xóa
 *  dữ liệu của phiên trong bộ nhớ SPA rồi về C2 (`loginTarget`). */
export function useSessionEndRedirect() {
  const router = useRouter()
  const queryClient = useQueryClient()

  useEffect(() => {
    endHandler = () => {
      queryClient.clear()
      void router.navigate(loginTarget(router.state.location))
    }
    return () => {
      endHandler = null
    }
  }, [router, queryClient])
}
