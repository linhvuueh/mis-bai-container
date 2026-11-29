import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { validateQueueSearch } from '@/features/work-orders/queue'
import { QueueScreen } from '@/features/work-orders/queue-screen'

// D5 · Hàng đợi (Điều độ/Quản trị, Quản lý; cấu hình ở src/features/shell/screens.ts). Lọc RTG nằm trong
// search param `?rtg=` (mã RTG hoặc `none`), giá trị lạ bị bỏ ở `validateQueueSearch`. Vai trò khác mở
// thì thấy X1 "không có quyền" và màn không gọi API.
export const Route = createFileRoute('/hang-doi')({
  validateSearch: validateQueueSearch,
  beforeLoad: ({ location }) => guardScreen('/hang-doi', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <QueueScreen me={me} search={search} />
  },
})
