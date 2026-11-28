import { cn } from '@/lib/utils'

// Hình container nét đơn của trạng thái "Chưa có lệnh" ở cabin R1 (UX-DR51): SVG inline, nét
// `currentColor` (màu chữ của khối chứa, nên đúng ở cả theme sáng và tối), không tô nền, `aria-hidden`
// (câu bên cạnh đã nói đủ). Khung 20 ft nhìn ngang: viền, ray trên/dưới, sóng vách và hai thanh khóa
// cửa ở đầu phải. Co theo bề rộng khối chứa (không bao giờ gây cuộn ngang ở 320px).

const RIBS = [24, 36, 48, 60, 72, 84, 96, 108]

export function ContainerOutline({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 160 80"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      data-slot="container-outline"
      className={cn('h-auto w-40 max-w-full', className)}
    >
      <rect x="4" y="8" width="152" height="64" rx="2" />
      <path d="M4 16h152M4 64h152" />
      {RIBS.map((x) => (
        <path key={x} d={`M${x} 20v40`} />
      ))}
      {/* Cửa: đường chia hai cánh và hai thanh khóa. */}
      <path d="M120 16v48M138 16v48M129 20v40M147 20v40" />
    </svg>
  )
}
