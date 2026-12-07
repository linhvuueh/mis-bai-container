import { useTranslation } from 'react-i18next'

import { GroupSubnav } from '@/features/shell/group-subnav'
import type { Me } from '@/lib/me'

/** Subnav của nhóm "Báo cáo" (story 8.3 phần A): S1 · Dashboard vận hành và S2 · Báo cáo KPI, dọc từ
 *  1024px, ô chọn khi hẹp hơn. Đặt qua `AppShell subnav=` của cả hai màn. */
export function ReportSubnav({ me }: { me: Me }) {
  const { t } = useTranslation()
  return <GroupSubnav me={me} group="bao-cao" label={t('kpiReport.subnav')} hint={t('kpiReport.subnavHint')} />
}
