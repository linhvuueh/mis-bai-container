import { createFileRoute } from '@tanstack/react-router'

import { EditBlockScreen } from '@/features/blocks/block-form-screen'
import { isBlockCode, UPDATE_BLOCK_LAYOUT } from '@/features/blocks/rules'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D9 · trang sửa bố cục một block (/quan-tri/cau-hinh-bai/<mã>). Dấu `_` trong tên file: không
// lồng trong route của D9; trang con của màn `/quan-tri/cau-hinh-bai`. Chỉ tài khoản được gọi
// `update_block_layout` (theo `me.permissions`): Quản lý xem được D9 nhưng mở trang này thì thấy
// X1 "không có quyền", vai trò khác cũng vậy. Mã không phải một trong 24 mã block thì X1 "không
// tìm thấy". Cả hai trường hợp đều không gọi API block.
export const Route = createFileRoute('/quan-tri/cau-hinh-bai_/$code')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/cau-hinh-bai', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { code } = Route.useParams()
    if (!allowed || !me.permissions.includes(UPDATE_BLOCK_LAYOUT)) return <X1 kind="forbidden" me={me} />
    if (!isBlockCode(code)) return <X1 kind="notFound" me={me} />
    return <EditBlockScreen key={code} me={me} code={code} />
  },
})
