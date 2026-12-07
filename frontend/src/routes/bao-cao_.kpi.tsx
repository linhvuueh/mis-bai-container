import { createFileRoute } from '@tanstack/react-router'
import { useTranslation } from 'react-i18next'

import { guardScreen } from '@/features/shell/guard'
import { HomeScreen } from '@/features/shell/home-screen'

// S2 · Báo cáo KPI: trang giữ chỗ cho nút "Mở báo cáo" của S1 (story 8.2); story 8.3 thay route này bằng
// màn thật. Trang con của /bao-cao (cùng vai trò, mục "Báo cáo" đang chọn); vai trò khác thấy X1.
export const Route = createFileRoute('/bao-cao_/kpi')({
  beforeLoad: ({ location }) => guardScreen('/bao-cao', location),
  component: function Page() {
    const { t } = useTranslation()
    const { me, allowed } = Route.useRouteContext()
    return (
      <HomeScreen
        path="/bao-cao"
        me={me}
        allowed={allowed}
        heading={t('shell.screens.bao-cao-kpi')}
        message={t('shell.kpiReportPending')}
      />
    )
  },
})
