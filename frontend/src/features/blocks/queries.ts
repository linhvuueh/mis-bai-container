// Khóa react-query của cấu hình bãi (D9). Dữ liệu từ API block của story 2.1A qua client sinh:
// GET /api/blocks trả cả 24 block (không phân trang); không có API đọc một block, nên trang sửa
// đọc lại danh sách rồi lọc theo mã.

export const blockKeys = {
  all: ['blocks'] as const,
  /** Bảng và xem trước của D9. */
  list: ['blocks', 'list'] as const,
  /** Trang sửa: danh sách đọc lại mỗi lần mở trang (khóa riêng, không đụng cache của D9). */
  edit: (code: string) => ['blocks', 'edit', code] as const,
}
