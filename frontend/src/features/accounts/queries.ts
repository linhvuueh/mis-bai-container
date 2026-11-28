// Khóa react-query của tài khoản (D11). Dữ liệu từ API tài khoản của story 1.7A qua client
// sinh. Mật khẩu tạm không bao giờ nằm trong các query này (src/features/accounts/
// created-account.ts).

/** Bảng nạp một lần tối đa 200 dòng (MAX_LIMIT của API), không phân trang. */
export const ACCOUNT_LIST_LIMIT = 200

export const accountKeys = {
  all: ['accounts'] as const,
  list: ['accounts', 'list'] as const,
  detail: (id: number) => ['accounts', 'detail', id] as const,
  /** Phân công RTG theo ca của một Lái RTG (khung "Gán RTG theo ca", story 4.1 phần B): GET
   *  /api/shift-assignments?user_id=…, từ ca hiện tại (không gửi `from_date`). */
  shifts: (userId: number) => ['accounts', 'shifts', userId] as const,
}
