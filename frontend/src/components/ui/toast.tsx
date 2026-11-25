import { CircleCheck, OctagonX } from 'lucide-react'
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'

// Toast dùng chung (EXPERIENCE.md "Thành công", UX-DR29): chỉ hiện sau khi máy chủ trả lời
// thành công, trên máy tính (màn hiện trường dùng dải, không dùng toast). Một vùng
// `role="status"` cố định ở góc dưới phải, luôn có trong DOM để trình đọc màn hình đọc được
// toast mới thêm. Kiểu phẳng: nền panel, viền 1px ash, bo 12px, đệm 12px 16px, chữ 14px, icon
// circle-check màu status-success-text. Tự ẩn sau 5 giây, tối đa 3 cái (thêm cái thứ 4 thì
// cái cũ nhất biến mất). Không nhận bấm: không che thao tác của màn bên dưới.
//
// Toast lỗi (`{ tone: 'error' }`, story 2.10 phần C: tải file của D8 lỗi): cùng kiểu, icon octagon-x màu
// status-blocked-text. Chỉ cho lỗi của thao tác phụ không có chỗ báo lỗi riêng trên màn.
//
// `ToastProvider` gắn một lần ở gốc app (src/main.tsx), nên toast còn sau khi đổi màn. Màn
// gọi `useToast()(chữ đã dịch)`.

const TOAST_DURATION_MS = 5000
const MAX_TOASTS = 3

interface ToastItem {
  id: number
  message: string
  tone: ToastTone
}

type ToastTone = 'success' | 'error'

interface ToastOptions {
  /** `error`: toast báo lỗi (icon octagon-x). Mặc định `success`. */
  tone?: ToastTone
}

type ShowToast = (message: string, options?: ToastOptions) => void

const ToastContext = createContext<ShowToast | null>(null)

function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<readonly ToastItem[]>([])
  const nextId = useRef(0)
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>())

  const dismiss = useCallback((id: number) => {
    const timer = timers.current.get(id)
    if (timer !== undefined) clearTimeout(timer)
    timers.current.delete(id)
    setToasts((current) => current.filter((toast) => toast.id !== id))
  }, [])

  const show = useCallback<ShowToast>(
    (message, options) => {
      nextId.current += 1
      const id = nextId.current
      // Cái cũ nhất bị đẩy ra thì hẹn giờ của nó chạy vào khoảng không (dismiss không thấy id).
      setToasts((current) => [...current.slice(-(MAX_TOASTS - 1)), { id, message, tone: options?.tone ?? 'success' }])
      timers.current.set(
        id,
        setTimeout(() => dismiss(id), TOAST_DURATION_MS),
      )
    },
    [dismiss],
  )

  useEffect(() => {
    const pending = timers.current
    return () => {
      for (const timer of pending.values()) clearTimeout(timer)
      pending.clear()
    }
  }, [])

  return (
    <ToastContext value={show}>
      {children}
      <div
        role="status"
        // Chỉ đọc toast vừa thêm, không đọc lại các toast đang hiện.
        aria-atomic="false"
        data-slot="toast-region"
        className="pointer-events-none fixed right-4 bottom-4 z-40 flex w-[min(24rem,calc(100vw-2rem))] flex-col items-end gap-2"
      >
        {toasts.map((toast) => (
          <div
            key={toast.id}
            data-slot="toast"
            data-tone={toast.tone}
            className="flex max-w-full items-start gap-2 rounded-lg border border-ash bg-panel px-4 py-3 text-sm leading-normal text-ink break-words motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-1.5 motion-safe:duration-200"
          >
            {toast.tone === 'error' ? (
              <OctagonX aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-status-blocked-text" />
            ) : (
              <CircleCheck aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-status-success-text" />
            )}
            <p className="min-w-0">{toast.message}</p>
          </div>
        ))}
      </div>
    </ToastContext>
  )
}

/** Hàm hiện toast (chữ đã dịch): thành công, hoặc lỗi với `{ tone: 'error' }`. Dùng bên trong `ToastProvider`. */
function useToast(): ShowToast {
  const show = useContext(ToastContext)
  if (!show) throw new Error('useToast() cần ToastProvider ở gốc app (src/main.tsx).')
  return show
}

export { ToastProvider, useToast }
