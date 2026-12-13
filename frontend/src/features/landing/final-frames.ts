import final0 from '@/assets/landing/final-0.jpg'
import final4 from '@/assets/landing/final-4.jpg'
import final5 from '@/assets/landing/final-5.jpg'
import final6 from '@/assets/landing/final-6.jpg'
import final7 from '@/assets/landing/final-7.jpg'

// Ảnh khung cuối của cảnh 0 và 4–7 (story 9.4): 1440×900, render sẵn từ mockup ở cuối mỗi cảnh, không
// có thẻ hay nav. Bản tĩnh `no-stage` đặt ảnh cạnh thẻ chữ (FinalFrameSlot); pin cảnh 4–7 dùng làm
// bản dự phòng khi renderer 3D đang tải hoặc lỗi. Khóa là chỉ số cảnh (FINAL_FRAME_SCENES).

export const FINAL_FRAMES: Readonly<Record<number, string>> = {
  0: final0,
  4: final4,
  5: final5,
  6: final6,
  7: final7,
}

export const FINAL_FRAME_WIDTH = 1440
export const FINAL_FRAME_HEIGHT = 900
