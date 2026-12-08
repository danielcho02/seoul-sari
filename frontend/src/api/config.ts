import { createHttpClient } from './httpClient'
import { mockClient } from './mockClient'
import { parseApiMode } from './mode'
import type { AreaClient } from './types'

// 빌드 때 정하는 API 설정. vite.config.ts의 envPrefix(VITE_API_)라 번들에 들어가도 되는 값만 둔다.
// VITE_API_MODE: live면 실제 API, mock이면 목업. 비어 있으면 VITE_API_BASE_URL이 있을 때만 실제 API다.
//   → 아무것도 없으면 목업이라 README 목업 실행법이 그대로 돌고, docs/deploy.md처럼 API 주소만 주고 빌드해도 목업이 배포되지 않는다.
// VITE_API_BASE_URL: 배포본의 API 주소. 비어 있으면 같은 출처(로컬 Vite 프록시 → uvicorn 8000).
export interface ApiEnv {
  VITE_API_EXPLANATIONS_ENABLED?: string
  VITE_API_MODE?: string
  VITE_API_BASE_URL?: string
}

export type ClientMode = 'mock' | 'live'

export function clientMode(env: ApiEnv = import.meta.env): ClientMode {
  const mode = parseApiMode(env.VITE_API_MODE)
  // 모르는 값은 vite.config.ts가 개발 서버·빌드 시작 때 막는다(assertApiMode). 여기까지 오면 목업으로 두고 "예시 데이터" 배너가 드러낸다.
  if (mode === 'invalid') return 'mock'
  return mode ?? (apiBaseUrl(env) ? 'live' : 'mock')
}

export const apiBaseUrl = (env: ApiEnv = import.meta.env): string => (env.VITE_API_BASE_URL ?? '').trim().replace(/\/+$/, '')

export function pickClient(env: ApiEnv = import.meta.env): AreaClient {
  if (clientMode(env) !== 'live') return mockClient
  return createHttpClient({
    baseUrl: apiBaseUrl(env),
    explanationsEnabled: env.VITE_API_EXPLANATIONS_ENABLED === 'true',
  })
}
