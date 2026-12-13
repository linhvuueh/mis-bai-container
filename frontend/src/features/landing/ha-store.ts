import { useCallback, useRef, useSyncExternalStore } from 'react'

// Tiến độ Q (0..1) của khối cảnh 4–7 (story 9.4), dùng chung cho thẻ cảnh (ha-cards.tsx), ảnh tĩnh
// dự phòng của pin 4–7 và renderer 3D. Có hai nguồn ghi:
// - renderer 3D (stage3d/landing-stage.tsx) ghi Q đã làm mượt như `P4.smooth` của mockup, để thẻ và
//   khung hình đổi cùng nhịp; lúc đó `driven` bật;
// - khi chưa có renderer (đang tải, lỗi), landing.tsx ghi Q thô sau mỗi khung cuộn.

export interface HaStore {
  get(): number
  set(q: number): void
  subscribe(listener: () => void): () => void
  /** Renderer 3D đang ghi Q (landing.tsx thôi ghi Q thô). */
  isDriven(): boolean
  setDriven(driven: boolean): void
}

export function createHaStore(): HaStore {
  let q = 0
  let driven = false
  const listeners = new Set<() => void>()
  return {
    isDriven: () => driven,
    setDriven(next) {
      driven = next
    },
    get: () => q,
    set(next) {
      if (next === q) return
      q = next
      for (const listener of listeners) listener()
    },
    subscribe(listener) {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
  }
}

/** Giá trị suy ra từ Q; chỉ vẽ lại khi giá trị đổi (so bằng JSON, giá trị nhỏ). */
export function useHaValue<T>(store: HaStore, select: (q: number) => T): T {
  const cache = useRef<{ key: string; value: T } | null>(null)
  const getSnapshot = useCallback(() => {
    const value = select(store.get())
    const key = JSON.stringify(value)
    if (cache.current?.key !== key) cache.current = { key, value }
    return cache.current.value
  }, [store, select])
  return useSyncExternalStore(store.subscribe, getSnapshot)
}
