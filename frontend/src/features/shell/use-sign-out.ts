import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'

import { logout } from '@/lib/auth'

/** Đăng xuất từ menu tài khoản (top bar) hoặc menu toàn màn (hiện trường): hủy phiên ở máy
 *  chủ, xóa dữ liệu của phiên trong bộ nhớ SPA rồi về C2. */
export function useSignOut() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  return useMutation({
    mutationFn: logout,
    onSuccess: async () => {
      queryClient.clear()
      await navigate({ to: '/dang-nhap', replace: true })
    },
  })
}
