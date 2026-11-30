import { createFileRoute } from '@tanstack/react-router'

import { RetargetScreen } from '@/features/retarget/retarget-screen'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// Chọn ô mới (/lenh/<mã>/chon-o; story 4.7 phần C): trang riêng, rộng hết khung, mở từ nút "Chọn ô mới"
// của cột "Cần xử lý" (D1). Chỉ Điều độ/Quản trị (cấu hình ở src/features/shell/screens.ts,
// `PAGES.retarget`); vai trò khác thấy X1 "không có quyền" và trang không gọi API. Mã lệnh không còn cần
// chọn ô (hay không có) thì trang báo bằng `banner-info`, không phải X1.
export const Route = createFileRoute('/lenh/$code/chon-o')({
  beforeLoad: ({ location }) => guardScreen('retarget', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    // Mã lệnh chuẩn hóa một lần (URL gõ tay viết thường, có khoảng trắng): cùng khóa cache, cùng chữ trên
    // trang, khớp mã của máy chủ.
    const code = Route.useParams().code.trim().toUpperCase()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <RetargetScreen key={code} me={me} code={code} />
  },
})
