import { createFileRoute } from '@tanstack/react-router'

import { ApprovalDetailScreen } from '@/features/gate-transactions/approval-detail-screen'
import { parseTransactionId } from '@/features/gate-transactions/approval'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// G1 · hồ sơ chờ duyệt (/cho-duyet/<id>). Dấu `_` trong tên file: không lồng trong route của danh
// sách; trang con của màn `/cho-duyet`. Vai trò khác mở thì thấy X1 "không có quyền"; id không phải
// số nguyên dương thì X1 "không tìm thấy". Cả hai trường hợp đều không gọi API.
export const Route = createFileRoute('/cho-duyet_/$id')({
  beforeLoad: ({ location }) => guardScreen('/cho-duyet', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { id } = Route.useParams()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    const transactionId = parseTransactionId(id)
    if (transactionId === null) return <X1 kind="notFound" me={me} />
    return <ApprovalDetailScreen key={transactionId} me={me} id={transactionId} />
  },
})
