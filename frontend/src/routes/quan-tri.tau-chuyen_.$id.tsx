import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { EditVesselVisitScreen } from '@/features/vessel-visits/vessel-visit-form-screens'
import { parseVisitId, UPDATE_VESSEL_VISIT } from '@/features/vessel-visits/rules'

// D4 · trang sửa chuyến (/quan-tri/tau-chuyen/<id>). Dấu `_` trong tên file: không lồng trong
// route của D4; trang con của màn `/quan-tri/tau-chuyen`. Chỉ tài khoản được gọi
// `update_vessel_visit` (theo `me.permissions`): Quản lý mở thì thấy X1 "không có quyền", vai trò
// khác cũng vậy. id không phải số nguyên dương thì X1 "không tìm thấy". Cả hai trường hợp đều
// không gọi API.
export const Route = createFileRoute('/quan-tri/tau-chuyen_/$id')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/tau-chuyen', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { id } = Route.useParams()
    if (!allowed || !me.permissions.includes(UPDATE_VESSEL_VISIT)) return <X1 kind="forbidden" me={me} />
    const visitId = parseVisitId(id)
    if (visitId === null) return <X1 kind="notFound" me={me} />
    return <EditVesselVisitScreen key={visitId} me={me} id={visitId} />
  },
})
