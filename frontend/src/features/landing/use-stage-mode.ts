import { useCallback, useState, useSyncExternalStore } from 'react'

import { detectStageMode, hasWebGL, matchesMedia, REDUCED_MOTION_QUERY, watchMedia, type StageMode } from './stage-mode.ts'

/** Media query có khớp không, cập nhật khi đổi (src/features/landing/stage-mode.ts có lớp bảo vệ). */
export function useMediaQuery(query: string): boolean {
  const subscribe = useCallback((onChange: () => void) => watchMedia(window, query, onChange), [query])
  return useSyncExternalStore(subscribe, () => matchesMedia(window, query))
}

function subscribeReducedMotion(onChange: () => void) {
  return watchMedia(window, REDUCED_MOTION_QUERY, onChange)
}

/** Chế độ landing hiện tại. WebGL kiểm một lần khi mở trang; giảm chuyển động theo dõi liên tục: bật
 *  trong lúc đang xem thì chuyển sang `no-stage`. */
export function useStageMode(): StageMode {
  const [webgl] = useState(() => hasWebGL(document))
  return useSyncExternalStore(subscribeReducedMotion, () => detectStageMode(window, webgl))
}
