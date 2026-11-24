import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createRouter, RouterProvider } from '@tanstack/react-router'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { ToastProvider } from '@/components/ui/toast'
import '@/lib/i18n'
// Cấu hình client sinh (header X-CSRFToken, no-store) trước lời gọi API đầu tiên.
import '@/lib/api'
import './index.css'
import { routeTree } from './routeTree.gen'

const queryClient = new QueryClient()

const router = createRouter({
  routeTree,
  context: { queryClient },
  defaultPreload: 'intent',
  // Back/Forward khôi phục vị trí cuộn của trang và của khung cuộn riêng (vd. quay về D1 từ D2);
  // điều hướng mới vẫn lên đầu trang.
  scrollRestoration: true,
})

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router
  }
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      {/* Toast dùng chung (src/components/ui/toast.tsx): còn sau khi đổi màn. */}
      <ToastProvider>
        <RouterProvider router={router} />
      </ToastProvider>
    </QueryClientProvider>
  </StrictMode>,
)
