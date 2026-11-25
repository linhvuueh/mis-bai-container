import { createFileRoute } from '@tanstack/react-router'

import { ImportScreen } from '@/features/imports/import-screen'
import { validateImportSearch } from '@/features/imports/search'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D8 · Import, trang Quản trị (chỉ Điều độ/Quản trị; cấu hình ở src/features/shell/screens.ts).
// Loại, lần import, bộ lọc và trang nằm trong search params (src/features/imports/search.ts), giá
// trị sai bị bỏ. Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi API import.
export const Route = createFileRoute('/quan-tri/import')({
  validateSearch: validateImportSearch,
  beforeLoad: ({ location }) => guardScreen('/quan-tri/import', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <ImportScreen me={me} search={search} />
  },
})
