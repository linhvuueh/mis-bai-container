// Tiến độ cuộn của từng cảnh landing (UX-DR68, story 9.1). Hàm thuần: đầu vào là vị trí cuộn gốc
// của trình duyệt, độ cao khung nhìn và hộp của từng section (tọa độ tài liệu), đầu ra là tiến độ
// 0..1 của mỗi cảnh và chỉ số cảnh đang hiện. Không chặn hay nắn cuộn: chỉ đọc.
//
// Mốc đọc là giữa khung nhìn (`scrollY + viewportH / 2`). Tiến độ cảnh i là phần section i mà mốc
// đã đi qua, kẹp vào [0, 1]. Cảnh đang hiện là section cuối cùng có mép trên ≤ mốc: mốc nằm trong
// khe giữa hai section (khoảng cách, đệm) vẫn thuộc section đứng trước, nên không có lúc cả 8 cảnh
// cùng `inert`. Chỉ khi mốc ở trên section đầu, hoặc đã qua mép dưới section cuối, mới không cảnh
// nào hiện (-1). Section cao 0 không bao giờ được chọn. Cảnh ngắn hơn khung nhìn vẫn tính được, vì
// mốc là một điểm.

export interface SectionBox {
  /** Mép trên của section, tính từ đầu tài liệu (px). */
  top: number
  /** Chiều cao section (px). */
  height: number
}

export interface SceneProgress {
  /** Tiến độ từng cảnh, mỗi giá trị trong [0, 1]. */
  progress: number[]
  /** Chỉ số cảnh đang hiện, -1 khi không có. */
  active: number
}

export type StageMode = 'stage' | 'no-stage'

function clamp01(value: number): number {
  if (Number.isNaN(value)) return 0
  return Math.min(1, Math.max(0, value))
}

export function sceneProgress(
  scrollY: number,
  viewportH: number,
  sections: readonly SectionBox[],
): SceneProgress {
  const probe = scrollY + viewportH / 2
  let active = -1
  let lastBottom = Number.NEGATIVE_INFINITY
  const progress = sections.map(({ top, height }, index) => {
    if (height <= 0) return probe >= top ? 1 : 0
    if (top <= probe) active = index
    lastBottom = top + height
    return clamp01((probe - top) / height)
  })
  if (probe >= lastBottom) active = -1
  return { progress, active }
}

/** Cảnh có bị `inert` không: chỉ ở chế độ `stage`, mọi cảnh trừ cảnh đang hiện. Bản tĩnh
 *  `no-stage` không cảnh nào `inert`. */
export function isSceneInert(mode: StageMode, active: number, index: number): boolean {
  return mode === 'stage' && index !== active
}

/** Hai kết quả có như nhau không (tránh vẽ lại khi cuộn mà không đổi gì). */
export function sameProgress(a: SceneProgress, b: SceneProgress): boolean {
  if (a.active !== b.active || a.progress.length !== b.progress.length) return false
  return a.progress.every((value, index) => value === b.progress[index])
}
