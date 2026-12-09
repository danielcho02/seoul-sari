/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { defineConfig, loadEnv, type Plugin, type UserConfig } from 'vite'
import { assertApiMode } from './src/api/mode.ts'
import { photoIndex as indexOf } from './src/media/photoIndex.ts'

// 앱은 사진 출처 전체(450개 가까이) 대신 사진이 있는 구·동 코드만 받는다. 목록은 손으로 쓰지 않고 credits.json에서 만든다.
function photoIndex(): Plugin {
  const id = 'virtual:photo-index'
  const file = fileURLToPath(new URL('./src/media/credits.json', import.meta.url))
  return {
    name: 'photo-index',
    resolveId: (source) => (source === id ? `\0${id}` : undefined),
    load(source) {
      if (source !== `\0${id}`) return
      this.addWatchFile(file)
      const { gu, dong } = indexOf(JSON.parse(readFileSync(file, 'utf8')).slots)
      return `export const gu = ${JSON.stringify(gu)}\nexport const dong = ${JSON.stringify(dong)}\n`
    },
  }
}

const config: UserConfig = {
  plugins: [react(), photoIndex()],
  // REST 키(KAKAO_REST_API_KEY 등)가 번들에 들어가지 않도록 노출 접두사를 좁힌다.
  envPrefix: ['VITE_API_', 'VITE_MAP_PROVIDER', 'KAKAO_JS_'],
  // 앱(index.html)과 사진 출처 페이지(credits.html). 출처 페이지만 credits.json 전체를 읽는다.
  build: {
    rolldownOptions: {
      input: {
        main: fileURLToPath(new URL('./index.html', import.meta.url)),
        credits: fileURLToPath(new URL('./credits.html', import.meta.url)),
      },
    },
  },
  server: {
    // 로컬에서는 uvicorn(8000)으로 프록시해 CORS 없이 개발한다(VITE_API_MODE=live, VITE_API_BASE_URL 비움).
    proxy: { '/health': 'http://localhost:8000', '/v1': 'http://localhost:8000' },
  },
  test: {
    environment: 'jsdom',
    // 개발자의 .env.local 값이 테스트 결과를 바꾸지 않게 고정한다.
    // 기본 지도는 SVG다. 카카오 지도 경로는 테스트에서 명시적으로 켠다.
    env: {
      VITE_API_BASE_URL: '',
      VITE_API_MODE: '',
      VITE_MAP_PROVIDER: '',
      KAKAO_JS_KEY: '',
    },
    setupFiles: ['./src/test-setup.ts'],
    // 화면 전체를 도는 jsdom 테스트는 바쁜 PC·CI에서 5초 기본값을 넘기곤 한다(실패가 아니라 시간 초과).
    testTimeout: 15_000,
    coverage: {
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/main.tsx', 'src/credits/main.tsx','src/**/*.test.*', 'src/test-setup.ts', 'src/vite-env.d.ts'],
      thresholds: { statements: 80, branches: 80, functions: 80, lines: 80 },
    },
  },
}

export default defineConfig(({ mode }) => {
  // VITE_API_MODE 오타면 목업이 조용히 빌드된다. 개발 서버·빌드를 시작할 때 막는다(.env 파일과 셸 환경변수 모두).
  assertApiMode(loadEnv(mode, process.cwd(), 'VITE_API_').VITE_API_MODE)
  return config
})
