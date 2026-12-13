// Đường dẫn C2 đúng lối vào cho từng vai trò. Máy chủ chỉ cho tài khoản Khách hàng đăng nhập ở lối
// khách hàng và tài khoản nhân viên cảng ở lối nội bộ (mis/identity/adapters.py `wrong_entry_code`),
// nên spec đăng nhập `e2e-khach-hang` qua form phải mở /dang-nhap?loi-vao=khach-hang.

export const CUSTOMER_LOGIN_PATH = '/dang-nhap?loi-vao=khach-hang'
export const STAFF_LOGIN_PATH = '/dang-nhap'

/** C2 của lối hợp với vai trò `role` (khóa vai trò của spec, ví dụ 'CUSTOMER'); thiếu là lối nội bộ. */
export function loginPath(role?: string): string {
  return role === 'CUSTOMER' ? CUSTOMER_LOGIN_PATH : STAFF_LOGIN_PATH
}
