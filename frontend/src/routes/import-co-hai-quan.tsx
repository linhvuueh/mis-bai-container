import { createFileRoute } from '@tanstack/react-router'

import { CustomsImportScreen } from '@/features/imports/customs-import-screen'
import { validateFixedKindImportSearch } from '@/features/imports/search'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// G6 · Import cờ hải quan của GATE (story 3.5 phần B; cấu hình ở src/features/shell/screens.ts). Lần
// import, bộ lọc và trang nằm trong search params (src/features/imports/search.ts, không có `loai`), giá
// trị sai bị bỏ. Vai trò khác mở thì thấy X1 "không có quyền" và màn không gọi API import (Điều độ/Quản
// trị dùng D8 /quan-tri/import).
export const Route = createFileRoute('/import-co-hai-quan')({
  validateSearch: validateFixedKindImportSearch,
  beforeLoad: ({ location }) => guardScreen('/import-co-hai-quan', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const search = Route.useSearch()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    return <CustomsImportScreen me={me} search={search} />
  },
})
