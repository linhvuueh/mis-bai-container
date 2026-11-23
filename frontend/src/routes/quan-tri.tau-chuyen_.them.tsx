import { createFileRoute } from '@tanstack/react-router'

import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'
import { CreateVesselVisitScreen } from '@/features/vessel-visits/vessel-visit-form-screens'
import { CREATE_VESSEL_VISIT } from '@/features/vessel-visits/rules'

// D4 · trang thêm chuyến (/quan-tri/tau-chuyen/them). Dấu `_` trong tên file: không lồng trong
// route của D4; trang con của màn `/quan-tri/tau-chuyen`. Chỉ tài khoản được gọi
// `create_vessel_visit` (theo `me.permissions`): Quản lý xem được D4 nhưng mở trang này thì thấy
// X1 "không có quyền", vai trò khác cũng vậy.
export const Route = createFileRoute('/quan-tri/tau-chuyen_/them')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/tau-chuyen', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    if (!allowed || !me.permissions.includes(CREATE_VESSEL_VISIT)) return <X1 kind="forbidden" me={me} />
    return <CreateVesselVisitScreen me={me} />
  },
})
