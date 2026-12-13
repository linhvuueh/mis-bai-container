import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'

import { clearCreatedAccount } from '@/features/accounts/created-account'
import { logout } from '@/lib/auth'
import { rememberedEntrySearch } from '@/lib/login-entry'

/** Đăng xuất từ menu tài khoản (top bar) hoặc menu toàn màn (hiện trường): hủy phiên ở máy
 *  chủ, xóa dữ liệu của phiên trong bộ nhớ SPA (cache, mật khẩu tạm chưa nhận của D11) rồi về
 *  C2. */
export function useSignOut() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()

  return useMutation({
    mutationFn: logout,
    onSuccess: async () => {
      queryClient.clear()
      clearCreatedAccount()
      await navigate({ to: '/dang-nhap', search: rememberedEntrySearch(), replace: true })
    },
  })
}
