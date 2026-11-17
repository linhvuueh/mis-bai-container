import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

// AD-27: Three.js chỉ dùng cho landing page công khai, không vào bundle màn nghiệp vụ.
const THREE_ONLY_IN_LANDING =
  'Luật AD-27: chỉ import three trong src/features/landing/. Màn nghiệp vụ không dùng Three.js; chuyển phần 3D vào src/features/landing/.'

export default defineConfig([
  // src/client và routeTree.gen.ts là code sinh tự động, không sửa tay.
  globalIgnores(['dist', 'src/client', 'src/routeTree.gen.ts']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      globals: globals.browser,
    },
  },
  {
    // AD-27, áp cho cả file JS: import tĩnh, `export … from` và `import()` động của
    // three, three/*, three-*, @react-three/*.
    files: ['**/*.{js,jsx,ts,tsx}'],
    rules: {
      'no-restricted-imports': [
        'error',
        {
          paths: [{ name: 'three', message: THREE_ONLY_IN_LANDING }],
          patterns: [
            {
              group: ['three/*', 'three-*', '@react-three/*'],
              message: THREE_ONLY_IN_LANDING,
            },
          ],
        },
      ],
      'no-restricted-syntax': [
        'error',
        {
          // Regex của esquery không chứa được "/" hay "\": khớp `three`, rồi hết chuỗi hoặc
          // một ký tự không phải chữ/số (`three/…`, `three-…`), và `@react-three/…`.
          selector:
            'ImportExpression[source.value=/^(three($|[^a-z0-9_])|@react-three[^a-z0-9_-])/]',
          message: THREE_ONLY_IN_LANDING,
        },
      ],
    },
  },
  {
    files: ['src/features/landing/**'],
    rules: {
      'no-restricted-imports': 'off',
      'no-restricted-syntax': 'off',
    },
  },
  {
    // File route export `Route` (plugin TanStack Router tự lo HMR và tách code);
    // component shadcn export kèm biến thể (buttonVariants...).
    files: ['src/routes/**/*.tsx', 'src/components/ui/**/*.tsx'],
    rules: {
      'react-refresh/only-export-components': 'off',
    },
  },
])
