import { createFileRoute } from '@tanstack/react-router'

import { AuditScreen } from '@/features/audit/audit-screen'
import { validateAuditSearch } from '@/features/audit/search'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// S3 · Nhật ký kiểm toán (Điều độ/Quản trị, Quản lý; cấu hình ở
// src/features/shell/screens.ts). Bộ lọc và trang nằm trong search params, giá trị sai bị
// bỏ ở `validateAuditSearch`. Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi
// API nhật ký.
export const Route = createFileRoute('/nhat-ky')({
  validateSearch: validateAuditSearch,
  beforeLoad: ({ location }) => guardScreen('/nhat-ky', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <AuditScreen me={me} search={search} />
  },
})
