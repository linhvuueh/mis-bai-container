// Ảnh nền khối "Vào hệ thống" (EXPERIENCE.md "Khối Vào hệ thống", story 9.1): chỉ gắn `src` khi gặp
// điều kiện đầu tiên trong ba điều kiện:
//   1. khối còn cách khoảng 1,5 màn hình (IntersectionObserver, rootMargin 150%);
//   2. 2,5 giây sau sự kiện `load` của trang (trang đã tải xong thì đếm từ lúc bắt đầu theo dõi);
//   3. bấm nút "Đăng nhập" (nav hoặc cảnh 0): `trigger()`.
// Phần điều khiển là hàm thuần nhận môi trường qua tham số, để test bằng đồng hồ giả và
// IntersectionObserver giả (test đơn vị không có DOM). Hook `useDeferredBackground` ở use-deferred-background.ts.

export const BACKGROUND_ROOT_MARGIN = '150% 0px'
export const BACKGROUND_AFTER_LOAD_MS = 2500

interface ObserverEntryLike {
  isIntersecting: boolean
}

interface ObserverLike {
  observe(target: object): void
  disconnect(): void
}

type ObserverConstructor = new (
  callback: (entries: ObserverEntryLike[]) => void,
  options: { rootMargin: string },
) => ObserverLike

export interface DeferredBackgroundEnv {
  /** Không có (trình duyệt cũ) thì gắn ảnh ngay. */
  IntersectionObserver?: ObserverConstructor
  setTimeout(callback: () => void, ms: number): unknown
  clearTimeout(handle: unknown): void
  /** `document.readyState`. */
  readyState(): string
  /** Nghe sự kiện `load` của cửa sổ; trả hàm hủy. */
  onLoad(callback: () => void): () => void
}

export interface DeferredBackground {
  /** Gắn ảnh ngay (nút "Đăng nhập"). */
  trigger(): void
  /** Thôi theo dõi (gỡ observer, hẹn giờ, listener); không gọi `onReady` nữa. */
  dispose(): void
}

export function startDeferredBackground(
  target: object,
  onReady: () => void,
  env: DeferredBackgroundEnv,
): DeferredBackground {
  let done = false
  let observer: ObserverLike | null = null
  let timer: unknown = null
  let removeLoad: (() => void) | null = null

  function cleanup() {
    observer?.disconnect()
    observer = null
    if (timer !== null) env.clearTimeout(timer)
    timer = null
    removeLoad?.()
    removeLoad = null
  }

  function fire() {
    if (done) return
    done = true
    cleanup()
    onReady()
  }

  function scheduleAfterLoad() {
    if (done || timer !== null) return
    timer = env.setTimeout(fire, BACKGROUND_AFTER_LOAD_MS)
  }

  if (!env.IntersectionObserver) {
    fire()
    return { trigger: fire, dispose: cleanup }
  }

  observer = new env.IntersectionObserver(
    (entries) => {
      if (entries.some((entry) => entry.isIntersecting)) fire()
    },
    { rootMargin: BACKGROUND_ROOT_MARGIN },
  )
  observer.observe(target)

  if (env.readyState() === 'complete') {
    scheduleAfterLoad()
  } else {
    removeLoad = env.onLoad(scheduleAfterLoad)
  }

  return {
    trigger: fire,
    dispose() {
      done = true
      cleanup()
    },
  }
}

