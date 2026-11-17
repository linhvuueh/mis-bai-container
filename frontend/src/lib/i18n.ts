import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'

import common from '@/i18n/vi/common.json'

// Khởi tạo i18n duy nhất của SPA (AD-27): giao diện 100% tiếng Việt,
// mọi chữ đi qua react-i18next, không viết chuỗi cứng trong component.
export const defaultNS = 'common'

void i18n.use(initReactI18next).init({
  lng: 'vi',
  fallbackLng: 'vi',
  supportedLngs: ['vi'],
  defaultNS,
  ns: [defaultNS],
  resources: {
    vi: { common },
  },
  interpolation: {
    // React đã tự escape.
    escapeValue: false,
  },
})

export default i18n
