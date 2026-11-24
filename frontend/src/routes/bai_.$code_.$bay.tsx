import { createFileRoute } from '@tanstack/react-router'

import { isBlockCode } from '@/features/blocks/rules'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { BayScreen } from '@/features/yard-block/bay-screen'
import { parseBay, validateBlockSearch } from '@/features/yard-block/search'

// D2 cấp 3 · Mặt cắt bay (/bai/<mã>/<bay>): lưới row × tier và panel ô. Trang con của màn `/bai`
// (dấu `_`: không lồng trong route của cấp 2, nên Back/Forward chuyển đúng cấp), cùng vai trò với
// D1; vai trò khác thấy X1 "không có quyền" và màn không gọi API. Ô đang chọn là `?o=row-tier`,
// cùng với bộ lọc của D1. Mã block lạ hoặc bay không phải số 1..99 thì X1 "không tìm thấy" ngay;
// bay vượt số bay của block (API trả 404) thì X1 sau khi tải.
export const Route = createFileRoute('/bai_/$code_/$bay')({
  validateSearch: validateBlockSearch,
  beforeLoad: ({ location }) => guardScreen('/bai', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { code, bay } = Route.useParams()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    const number = parseBay(bay)
    if (!isBlockCode(code) || number === null) return <X1 kind="notFound" me={me} />
    return <BayScreen key={`${code}-${number}`} me={me} code={code} bay={number} search={search} />
  },
})
