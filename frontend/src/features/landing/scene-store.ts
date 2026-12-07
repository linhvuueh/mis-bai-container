import { sameProgress, type SceneProgress } from './scroll.ts'

// Kho tiến độ cảnh dùng chung (story 9.1): Landing ghi sau mỗi khung cuộn, renderer 3D của
// 9.3/9.4 đọc qua `useSceneProgress()` (scene-progress.ts) để điều khiển camera mà không phải viết
// lại phần cuộn. Ghi vào kho chỉ báo cho người nghe khi kết quả đổi. Hàm thuần, không React.

export interface SceneStore {
  get(): SceneProgress
  set(next: SceneProgress): void
  subscribe(listener: () => void): () => void
}

export function createSceneStore(count: number): SceneStore {
  let snapshot: SceneProgress = { progress: Array.from({ length: count }, () => 0), active: -1 }
  const listeners = new Set<() => void>()
  return {
    get: () => snapshot,
    set(next) {
      if (sameProgress(snapshot, next)) return
      snapshot = next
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
