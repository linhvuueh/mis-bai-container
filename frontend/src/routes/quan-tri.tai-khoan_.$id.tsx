import { createFileRoute } from '@tanstack/react-router'

import { EditAccountScreen } from '@/features/accounts/account-form-screens'
import { guardScreen } from '@/features/shell/guard'
import { X1 } from '@/features/shell/x1'

// D11 · trang sửa tài khoản (/quan-tri/tai-khoan/<id>). Dấu `_` trong tên file: không lồng
// trong route của bảng; cùng vai trò với bảng. Sai vai trò thì X1 "không có quyền" (không gọi
// API); id không phải số nguyên dương thì X1 "không tìm thấy".
export const Route = createFileRoute('/quan-tri/tai-khoan_/$id')({
  beforeLoad: ({ location }) => guardScreen('/quan-tri/tai-khoan', location),
  component: function Page() {
    const { me, allowed } = Route.useRouteContext()
    const { id } = Route.useParams()
    if (!allowed) return <X1 kind="forbidden" me={me} />
    const accountId = parseAccountId(id)
    if (accountId === null) return <X1 kind="notFound" me={me} />
    return <EditAccountScreen key={accountId} me={me} id={accountId} />
  },
})

/** id của tài khoản: số nguyên dương viết thường (không dấu, không số 0 đầu), trong khoảng an
 *  toàn của số JS. Không thì null. */
function parseAccountId(value: string): number | null {
  if (!/^[1-9][0-9]{0,15}$/.test(value)) return null
  const id = Number(value)
  return Number.isSafeInteger(id) ? id : null
}
