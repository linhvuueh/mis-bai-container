import { Suspense, type ComponentType } from 'react'

import ctaPort from '@/assets/cta-port.jpg'

import { LANDING_WIDE_QUERY } from './layout.ts'
import { useMediaQuery } from './use-stage-mode.ts'

// Sân khấu của chế độ `stage`: vùng `aria-hidden` dính phía sau thẻ chữ, cao một khung nhìn. Mọi ý
// trên sân khấu đều có chữ tương đương trong thẻ cảnh. Story 9.1 chỉ hiện ảnh tĩnh, không chuyển
// động, và chỉ từ 900px: dưới mốc này sân khấu là mặt phẳng mist, ảnh không được render nên không
// bị tải (điện thoại có WebGL cũng ở chế độ `stage`; ảnh của khối "Vào hệ thống" vẫn tải trễ).
// Từ story 9.3 sân khấu này chỉ nằm sau cảnh 1–7: cảnh 0 có pin riêng với renderer 3D
// (landing.tsx Scene0Pin, stage3d/). Điểm cắm `renderer` (component tải bằng dynamic import) còn
// để 9.4 thay ảnh tĩnh cho cảnh 4–7, hoặc 9.4 chuyển canvas dùng chung bằng `attachTo`. Khi
// renderer đang tải, ảnh tĩnh (hoặc mặt phẳng) giữ chỗ.

interface StageProps {
  renderer?: ComponentType
}

export function Stage({ renderer: Renderer }: StageProps) {
  const wide = useMediaQuery(LANDING_WIDE_QUERY)
  const still = wide ? (
    <img
      src={ctaPort}
      alt=""
      width={1920}
      height={1080}
      decoding="async"
      className="block size-full object-cover object-[58%_50%]"
    />
  ) : null

  return (
    <div aria-hidden="true" data-stage className="sticky top-0 h-svh overflow-hidden bg-mist">
      {Renderer ? (
        <Suspense fallback={still}>
          <Renderer />
        </Suspense>
      ) : (
        still
      )}
    </div>
  )
}
