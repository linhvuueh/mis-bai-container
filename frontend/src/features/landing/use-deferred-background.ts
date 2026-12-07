import { useCallback, useEffect, useRef, useState } from 'react'

import { startDeferredBackground, type DeferredBackground, type DeferredBackgroundEnv } from './deferred-background.ts'

function browserEnv(): DeferredBackgroundEnv {
  return {
    IntersectionObserver: 'IntersectionObserver' in window ? window.IntersectionObserver : undefined,
    setTimeout: (callback, ms) => window.setTimeout(callback, ms),
    clearTimeout: (handle) => window.clearTimeout(handle as number),
    readyState: () => document.readyState,
    onLoad(callback) {
      window.addEventListener('load', callback, { once: true })
      return () => window.removeEventListener('load', callback)
    },
  }
}

/** Ảnh nền khối "Vào hệ thống" (src/features/landing/deferred-background.ts): gắn `ref` vào khối,
 *  đọc `ready` để đặt `src`, gọi `trigger` khi bấm "Đăng nhập". */
export function useDeferredBackground<T extends Element>() {
  const ref = useRef<T>(null)
  const controller = useRef<DeferredBackground | null>(null)
  const [ready, setReady] = useState(false)

  useEffect(() => {
    const element = ref.current
    if (!element) return
    const started = startDeferredBackground(element, () => setReady(true), browserEnv())
    controller.current = started
    return () => {
      started.dispose()
      controller.current = null
    }
  }, [])

  const trigger = useCallback(() => {
    if (controller.current) controller.current.trigger()
    else setReady(true)
  }, [])

  return { ref, ready, trigger }
}
