import { createFileRoute } from '@tanstack/react-router'

import { AssignBlocksScreen } from '@/features/equipment/assign-blocks-screen'
import { ASSIGN_RTG_BLOCKS, isEquipmentCode } from '@/features/equipment/rules'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D10 · trang gán block cho một RTG (/quan-tri/thiet-bi/<mã>/gan-block). Dấu `_` trong tên file:
// không lồng trong route của D10 hay của trang sửa; trang con của màn `/quan-tri/thiet-bi`. Chỉ
// tài khoản được gọi `assign_rtg_blocks` (theo `me.permissions`): Quản lý mở thì thấy X1 "không
// có quyền", vai trò khác cũng vậy. Mã không đúng định dạng mã thiết bị thì X1 "không tìm thấy".
// Cả hai trường hợp đều không gọi API.
export const Route = createFileRoute('/quan-tri/thiet-bi_/$code_/gan-block')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/thiet-bi', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { code } = Route.useParams()
    if (!allowed || !me.permissions.includes(ASSIGN_RTG_BLOCKS)) return <X1 kind="forbidden" me={me} />
    if (!isEquipmentCode(code)) return <X1 kind="notFound" me={me} />
    return <AssignBlocksScreen key={code} me={me} code={code} />
  },
})
