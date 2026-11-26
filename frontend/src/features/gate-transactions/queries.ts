// Khóa react-query và cách đọc giao dịch cổng (K1, K2). Dữ liệu từ API của story 3.1 phần A qua
// client sinh: GET /api/gate-transactions trả từng trang (`limit` tối đa 200) mới nhất trước, kèm
// `count`; Khách hàng chỉ nhận giao dịch của doanh nghiệp mình (máy chủ lọc, frontend không lọc).
// Ô chuyến của K2 đọc GET /api/vessel-visits?open=true (chỉ chuyến còn trước cut-off, cut-off sớm
// trước).

/** K1 nạp một lần tối đa 200 dòng (MAX_LIMIT của API), không phân trang. */
export const TRANSACTION_LIST_LIMIT = 200
/** Số chuyến tối đa của ô chọn chuyến (MAX_LIMIT của API). */
export const OPEN_VISIT_LIMIT = 200

export const gateTransactionKeys = {
  all: ['gate-transactions'] as const,
  /** Bảng của K1 (poll). */
  list: ['gate-transactions', 'list'] as const,
  /** Chuyến còn trước cut-off cho ô chọn chuyến của K2. */
  openVisits: ['gate-transactions', 'open-vessel-visits'] as const,
}
