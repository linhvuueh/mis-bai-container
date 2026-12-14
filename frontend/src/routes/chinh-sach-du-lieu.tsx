import { createFileRoute, lazyRouteComponent } from '@tanstack/react-router'

// Trang công khai "Chính sách dữ liệu cá nhân" (NFR-17), link từ footer landing. Không có
// `beforeLoad` chuyển hướng: chưa đăng nhập hay đã đăng nhập đều mở được (guard nằm ở từng route).
// Component tải lazy, cùng nhóm chunk landing, không vào bundle của app (AD-27).
export const Route = createFileRoute('/chinh-sach-du-lieu')({
  component: lazyRouteComponent(() => import('@/features/landing/policy-page')),
})
