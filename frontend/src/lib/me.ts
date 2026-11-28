import { getMe as requestMe, type MeOut } from '@/client'
import { unwrap } from '@/lib/api'
import { ApiError } from '@/lib/errors'

// Người dùng đang đăng nhập theo GET /api/me (thuộc `reporting`): tên, vai trò, cờ phải
// đặt mật khẩu mới, `permissions` (danh sách operation_id vai trò được gọi, sinh từ ma
// trận ở máy chủ). Route gọi lại mỗi lần vào (không cache). Màn sau đăng nhập
// (`pathAfterLogin`) nằm ở src/features/shell/after-login.ts: src/lib không import features.

export type Me = MeOut

export const INITIAL_PASSWORD_PATH = '/dang-nhap/mat-khau-moi'

/** null khi chưa đăng nhập (401); lỗi khác ném ApiError. */
export async function getMe(): Promise<Me | null> {
  try {
    return await unwrap(requestMe())
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null
    throw error
  }
}
