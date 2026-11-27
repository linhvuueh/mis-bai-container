// Khóa react-query và cách đọc giao dịch cổng (K1, K2, G1, K3, "Đã xử lý" của GATE). Dữ liệu từ
// API của story 3.1 phần A và 3.2 phần A qua client sinh: GET /api/gate-transactions trả từng trang
// (`limit` tối đa 200) mới nhất trước (G1 đổi sang cũ nhất trước bằng `ordering=created_at`, "Đã xử
// lý" mới xử lý trước bằng `ordering=-decided_at`), kèm `count`; Khách hàng chỉ nhận giao dịch của
// doanh nghiệp mình (máy chủ lọc, frontend không lọc). Ô chuyến của K2 đọc GET
// /api/vessel-visits?open=true (chỉ chuyến còn trước cut-off, cut-off sớm trước).
//
// Sau khi GATE duyệt hoặc từ chối, mọi khóa dưới `gateTransactionKeys.all` được làm mới (danh sách
// chờ duyệt, số "Chờ duyệt (n)" của menu, danh sách "Đã xử lý", hồ sơ).

/** K1 nạp một lần tối đa 200 dòng (MAX_LIMIT của API), không phân trang. */
export const TRANSACTION_LIST_LIMIT = 200
/** Số chuyến tối đa của ô chọn chuyến (MAX_LIMIT của API). */
export const OPEN_VISIT_LIMIT = 200
/** G1 nạp một lần tối đa 200 thẻ chờ duyệt (MAX_LIMIT của API), cũ nhất trước. */
export const PENDING_LIST_LIMIT = 200
/** "Đã xử lý" nạp một lần tối đa 200 dòng đã duyệt hoặc từ chối (MAX_LIMIT của API), mới xử lý
 *  trước (`ordering=-decided_at`); `count` lớn hơn thì màn ghi "Đang hiện n/m". */
export const DECIDED_LIST_LIMIT = 200

export const gateTransactionKeys = {
  all: ['gate-transactions'] as const,
  /** Bảng của K1 (poll). */
  list: ['gate-transactions', 'list'] as const,
  /** Chuyến còn trước cut-off cho ô chọn chuyến của K2. */
  openVisits: ['gate-transactions', 'open-vessel-visits'] as const,
  /** Danh sách thẻ chờ duyệt của G1 (poll). */
  pending: ['gate-transactions', 'pending'] as const,
  /** Số giao dịch chờ duyệt cho mục "Chờ duyệt (n)" của menu GATE (poll, `limit=1`). */
  pendingCount: ['gate-transactions', 'pending-count'] as const,
  /** Danh sách "Đã xử lý" của GATE (poll), theo bộ lọc "Của tôi" (`mine`) hay "Tất cả". */
  decided: (mine: boolean) => ['gate-transactions', 'decided', mine ? 'mine' : 'all'] as const,
  /** Cả hai bộ lọc của "Đã xử lý" (làm mới sau khi duyệt hoặc từ chối). */
  decidedAll: ['gate-transactions', 'decided'] as const,
  /** Hồ sơ một giao dịch (G1 /cho-duyet/<id>). */
  detail: (id: number) => ['gate-transactions', 'detail', id] as const,
}

/** Lượt xe theo mã (K3 /luot-xe/<mã>, poll; GET /api/truck-visits/{code}, story 3.3). Danh sách K3
 *  /luot-xe đọc cùng khóa `gateTransactionKeys.list` với K1 (cùng một request). */
export const truckVisitKeys = {
  all: ['truck-visits'] as const,
  detail: (code: string) => ['truck-visits', 'detail', code] as const,
}
