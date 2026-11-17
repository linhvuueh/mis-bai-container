import 'i18next'

import type common from './vi/common.json'

// Kiểm khóa dịch lúc biên dịch: t('home.heading') sai khóa thì tsc báo lỗi.
declare module 'i18next' {
  interface CustomTypeOptions {
    defaultNS: 'common'
    resources: {
      common: typeof common
    }
  }
}
