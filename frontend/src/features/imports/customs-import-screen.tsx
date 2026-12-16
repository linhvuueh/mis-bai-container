import { useTranslation } from 'react-i18next'

import { ImportFlow } from '@/features/imports/import-screen'
import type { FixedKindImportSearch } from '@/features/imports/search'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS, screenWidth } from '@/features/shell/screens'
import type { Me } from '@/lib/me'

// G6 · Import cờ hải quan (FR-25, UX-DR8, UX-DR50; story 3.5 phần B) của GATE, mục trên top bar và
// màn đầu của GATE từ 1024px khi chưa chọn làn. Bề mặt: Vận hành, máy tính · Núm 2/2/8 · Theme: theo nút Sáng/Tối.
// Cùng luồng với D8 (thân màn `ImportFlow`, src/features/imports/import-screen.tsx), khóa vào loại
// `CUSTOMS_STATUS`: không có ô chọn loại, chỉ dòng "Loại dữ liệu: Cờ hải quan" kèm "Tải file mẫu".
// Kiểm từng dòng, tổng "N dòng hợp lệ · M dòng lỗi", "Nhập N dòng hợp lệ", "Tải danh sách lỗi", tiến độ,
// lỗi giữa chừng kèm "Thử lại", sai mẫu kèm "Tải file mẫu" như D8. Nhập xong: dữ liệu container đọc lại
// (G5, D7 hiện cờ mới) và link "Tra cứu container" sang G5.
//
// URL (search.ts): `?lan=<id>&loc=loi&trang=<n>`, không có `loai`. Máy chủ quyết GATE dùng được loại nào
// (GET /api/imports/kinds chỉ trả loại này cho GATE; loại khác 403/404). Trên điện thoại (< 1024px) màn
// vẫn mở được trong khung hiện trường, nhưng không có mục menu.

/** Mã loại import cờ hải quan (mis/gate/imports.py). */
const CUSTOMS_KIND = 'CUSTOMS_STATUS'

export function CustomsImportScreen({ me, search }: { me: Me; search: FixedKindImportSearch }) {
  const { t } = useTranslation()

  return (
    <AppShell me={me} heading={t(SCREENS['/import-co-hai-quan'].titleKey)} width={screenWidth('/import-co-hai-quan')}>
      <ImportFlow
        basePath="/import-co-hai-quan"
        fixedKind={{ kind: CUSTOMS_KIND, label: t('imports.customs.label'), templateName: t('imports.customs.templateName') }}
        search={search}
      />
    </AppShell>
  )
}
