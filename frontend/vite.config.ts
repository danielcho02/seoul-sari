/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  // REST 키(KAKAO_REST_API_KEY 등)가 번들에 들어가지 않도록 노출 접두사를 좁힌다.
  envPrefix: ['VITE_API_', 'KAKAO_JS_'],
  server: {
    // 로컬에서는 uvicorn(8000)으로 프록시해 CORS 없이 개발한다.
    proxy: { '/health': 'http://localhost:8000' },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test-setup.ts'],
    coverage: { include: ['src/**/*.{ts,tsx}'], exclude: ['src/main.tsx', 'src/**/*.test.*'] },
  },
})
