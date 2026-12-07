import landing from '@/i18n/vi/landing.json'
import i18n from '@/lib/i18n'

// Namespace `landing` nằm trong chunk lazy của landing, không vào bundle chính: đăng ký khi module
// này được nạp, trước lần render đầu của landing.tsx (import ở dòng đầu).
if (!i18n.hasResourceBundle('vi', 'landing')) {
  i18n.addResourceBundle('vi', 'landing', landing)
}
