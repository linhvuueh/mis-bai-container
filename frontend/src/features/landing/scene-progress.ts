import { createContext, useContext, useSyncExternalStore } from 'react'

import type { SceneStore } from './scene-store.ts'
import type { SceneProgress } from './scroll.ts'

// Điểm đọc tiến độ cảnh cho 9.3/9.4: `const { active, progress } = useSceneProgress()`.

export const SceneStoreContext = createContext<SceneStore | null>(null)

function useStore(): SceneStore {
  const store = useContext(SceneStoreContext)
  if (!store) throw new Error('useSceneProgress phải nằm trong landing (SceneStoreContext).')
  return store
}

/** Tiến độ 0..1 của từng cảnh và cảnh đang hiện. Vẽ lại mỗi khi cuộn làm tiến độ đổi. */
export function useSceneProgress(): SceneProgress {
  const store = useStore()
  return useSyncExternalStore(store.subscribe, store.get)
}

/** Chỉ cảnh đang hiện (-1 khi không có): chỉ vẽ lại khi cảnh đổi. */
export function useActiveScene(): number {
  const store = useStore()
  return useSyncExternalStore(store.subscribe, () => store.get().active)
}
