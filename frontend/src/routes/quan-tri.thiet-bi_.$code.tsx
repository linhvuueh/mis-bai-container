import { createFileRoute } from '@tanstack/react-router'

import { EditEquipmentScreen } from '@/features/equipment/equipment-form-screens'
import { isEquipmentCode, UPDATE_EQUIPMENT } from '@/features/equipment/rules'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D10 · trang sửa thiết bị (/quan-tri/thiet-bi/<mã>). Dấu `_` trong tên file: không lồng trong
// route của D10; trang con của màn `/quan-tri/thiet-bi`. Chỉ tài khoản được gọi
// `update_equipment` (theo `me.permissions`): Quản lý mở thì thấy X1 "không có quyền", vai trò
// khác cũng vậy. Mã không đúng định dạng mã thiết bị như máy chủ lưu (chữ hoa, số, `-`, 2-20 ký
// tự; ví dụ `x y`, `rtg-07`) thì X1 "không tìm thấy". Cả hai trường hợp đều không gọi API.
export const Route = createFileRoute('/quan-tri/thiet-bi_/$code')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/thiet-bi', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { code } = Route.useParams()
    if (!allowed || !me.permissions.includes(UPDATE_EQUIPMENT)) return <X1 kind="forbidden" me={me} />
    if (!isEquipmentCode(code)) return <X1 kind="notFound" me={me} />
    return <EditEquipmentScreen key={code} me={me} code={code} />
  },
})
