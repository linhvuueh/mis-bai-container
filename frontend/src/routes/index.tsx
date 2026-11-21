import { createFileRoute, redirect } from '@tanstack/react-router'

// Chưa có landing (Epic 9): trang gốc chuyển thẳng tới C2.
export const Route = createFileRoute('/')({
  beforeLoad: () => {
    throw redirect({ to: '/dang-nhap', replace: true })
  },
})
