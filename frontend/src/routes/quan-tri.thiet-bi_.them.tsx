import { createFileRoute } from '@tanstack/react-router'

import { CreateEquipmentScreen } from '@/features/equipment/equipment-form-screens'
import { CREATE_EQUIPMENT } from '@/features/equipment/rules'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D10 · trang thêm thiết bị (/quan-tri/thiet-bi/them). Dấu `_` trong tên file: không lồng trong
// route của D10; trang con của màn `/quan-tri/thiet-bi`. Chỉ tài khoản được gọi
// `create_equipment` (theo `me.permissions`): Quản lý xem được D10 nhưng mở trang này thì thấy
// X1 "không có quyền", vai trò khác cũng vậy.
export const Route = createFileRoute('/quan-tri/thiet-bi_/them')({
  // Khớp đúng chữ thường: mã thiết bị là chữ hoa, nên /quan-tri/thiet-bi/THEM là trang sửa của
  // thiết bị mã THEM (router mặc định so không phân biệt hoa thường).
  caseSensitive: true,
  beforeLoad: ({ location }) => guardScreen('/quan-tri/thiet-bi', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed || !me.permissions.includes(CREATE_EQUIPMENT)) return <X1 kind="forbidden" me={me} />
    return <CreateEquipmentScreen me={me} />
  },
})
