import { readFileSync } from 'node:fs'

// Ảnh một đầu kéo mang biển 51C-123.45 (vẽ bằng `mis/gate/tests/truck_pictures.py`): dùng ở các test chạy máy
// chủ thật, nơi AI đọc biển số trên ảnh trước khi cho vào cổng. Test dùng API giả vẫn gửi ảnh PNG 1×1.
export const TRUCK_PLATE = '51C-123.45'

export const truckPhoto = () => ({
  name: 'dau-xe.jpg',
  mimeType: 'image/jpeg',
  buffer: readFileSync(new URL('./dau-xe-51c-12345.jpg', import.meta.url)),
})
