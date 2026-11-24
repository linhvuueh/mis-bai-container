import { createFileRoute } from '@tanstack/react-router'

import { isBlockCode } from '@/features/blocks/rules'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { BlockScreen } from '@/features/yard-block/block-screen'
import { validateBlockSearch } from '@/features/yard-block/search'

// D2 cấp 2 · Block (/bai/<mã>): dải bay. Trang con của màn `/bai` (dấu `_` trong tên file: không
// lồng trong route của D1), cùng vai trò với D1; vai trò khác thấy X1 "không có quyền". Search
// params là bộ lọc của D1 (breadcrumb "Bãi" quay về giữ nguyên) và cách xem `xem-bay`. Mã không
// phải một trong 24 mã block thì X1 "không tìm thấy" và không gọi API; mã hợp lệ mà bãi chưa có
// block đó (API trả 404) thì X1 sau khi tải.
export const Route = createFileRoute('/bai_/$code')({
  validateSearch: validateBlockSearch,
  beforeLoad: ({ location }) => guardScreen('/bai', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { code } = Route.useParams()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    if (!isBlockCode(code)) return <X1 kind="notFound" me={me} />
    return <BlockScreen key={code} me={me} code={code} search={search} />
  },
})
