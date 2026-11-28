import type { TFunction } from 'i18next'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { Banner } from '@/components/ui/banner'
import { Freshness } from '@/components/ui/freshness'
import { LoadError } from '@/components/ui/load-error'
import { ContainerOutline } from '@/features/cabin/container-outline'
import { useCabinMe } from '@/features/cabin/queries'
import { cabinState, cabinStateKey, type CabinState } from '@/features/cabin/shift-label'
import { AppShell } from '@/features/shell/app-shell'
import { SCREENS } from '@/features/shell/screens'
import type { Me } from '@/lib/me'

// R1 · Cabin RTG (/cabin; FR-23, UX-DR51, story 4.1 phần B), màn đầu của Lái RTG. Bề mặt: Cabin RTG,
// điện thoại trong cabin · Chế độ: Hiện trường · Núm 1/1/4 · Theme: theo nút Sáng/Tối. Câu hỏi chính:
// ca này tôi lái RTG nào, có lệnh chưa? Khối lớn nhất là khối trạng thái bên dưới h1 "Cabin RTG"; RTG,
// block và ca nằm ở dòng đầu header hiện trường (field-header.tsx).
//
// Ca hiện tại đọc từ GET /api/me (`shift`), tự cập nhật mỗi 3 giây (src/features/cabin/queries.ts),
// kèm dòng độ mới. Màn không tự tính ca. Ba trạng thái (`cabinState`):
// - Chưa gán: "Ca này chưa được gán RTG. Liên hệ Điều độ/Quản trị.".
// - Đã gán, RTG hoạt động: "Chưa có lệnh cho RTG-07. Lệnh mới sẽ hiện ở đây." kèm hình container nét
//   đơn. Lệnh và hàng đợi của cabin ở story 4.5.
// - RTG bảo trì: chỉ `banner-warning` "RTG-07 đang bảo trì. Lệnh chưa làm đã trả về hàng đợi.".
//
// Phân công hoặc trạng thái RTG đổi trong lúc màn mở thì màn và header đổi theo ở lần poll kế tiếp
// (≤ 5 giây), và một vùng `aria-live="polite"` riêng đọc đúng một câu (câu của trạng thái mới); dải bảo
// trì không tự đọc (`announce={false}`) để không đọc hai lần. Lần tải đầu: dòng "Đang tải…" và khung
// nền mist; lần tải đầu lỗi: câu lỗi kèm "Thử lại" (cỡ hiện trường); poll lỗi thì giữ trạng thái cũ, dòng
// độ mới báo dữ liệu có thể đã cũ.
//
// Không có thanh nút đáy (chưa có lệnh để bắt đầu): xoay ngang chỉ là một cột nội dung. Khối co theo
// bề rộng, chữ xuống dòng, nên 320px không cuộn ngang.

export function CabinScreen({ me }: { me: Me }) {
  const { t } = useTranslation()
  const cabin = useCabinMe()
  const data = cabin.data
  const state = data ? cabinState(data.shift) : null
  const sentence = state ? stateSentence(state, t) : ''
  const announcement = useAnnouncement(state ? cabinStateKey(state) : null, sentence)

  return (
    <AppShell me={me} heading={t(SCREENS['/cabin'].titleKey)}>
      {/* Một câu cho mỗi lần trạng thái đổi trong lúc màn mở; lần hiện đầu không đọc. */}
      <p aria-live="polite" className="sr-only" data-slot="cabin-announcement">
        {announcement}
      </p>

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <p role="status" className="label-field text-muted-foreground">
          {cabin.loading ? t('cabin.loading') : ''}
        </p>
        {data && (
          <Freshness
            size="field"
            updatedAt={cabin.updatedAt}
            stale={cabin.stale}
            refreshing={cabin.refreshing}
            onRefresh={cabin.refresh}
          />
        )}
      </div>

      {cabin.error ? (
        <LoadError
          message={t('cabin.error')}
          error={cabin.error}
          retrying={cabin.refreshing}
          onRetry={cabin.refresh}
          field
        />
      ) : state === null ? (
        <div aria-hidden="true" className="h-28 rounded-xl bg-mist" />
      ) : state.kind === 'maintenance' ? (
        <Banner variant="warning" announce={false} data-cabin-state={state.kind} title={sentence} />
      ) : (
        <div
          data-slot="cabin-state"
          data-cabin-state={state.kind}
          className="flex flex-col items-start gap-4 rounded-xl border border-line p-4 text-slate"
        >
          {state.kind === 'idle' && <ContainerOutline />}
          <p className="body-field text-pretty break-words">{sentence}</p>
        </div>
      )}
    </AppShell>
  )
}

function stateSentence(state: CabinState, t: TFunction): string {
  switch (state.kind) {
    case 'unassigned':
      return t('cabin.unassigned')
    case 'idle':
      return t('cabin.idle', { rtg: state.rtgCode })
    case 'maintenance':
      return t('cabin.maintenance', { rtg: state.rtgCode })
  }
}

/** Câu cho vùng `aria-live`: rỗng lúc đầu; khóa trạng thái đổi (sau lần có dữ liệu đầu tiên) thì là
 *  câu của trạng thái mới. Điều chỉnh state ngay lúc render khi khóa đổi, không qua effect. */
function useAnnouncement(key: string | null, sentence: string): string {
  const [seenKey, setSeenKey] = useState<string | null>(key)
  const [announcement, setAnnouncement] = useState('')
  if (key !== null && key !== seenKey) {
    if (seenKey !== null) setAnnouncement(sentence)
    setSeenKey(key)
  }
  return announcement
}
