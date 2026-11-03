import { createHttpClient } from './httpClient'
import { mockClient } from './mockClient'
import type { AreaClient } from './types'

// 빌드 때 정하는 API 설정. vite.config.ts의 envPrefix(VITE_API_)라 번들에 들어가도 되는 값만 둔다.
// VITE_API_MODE: live면 실제 API, mock이면 목업. 비어 있으면 VITE_API_BASE_URL이 있을 때만 실제 API다.
//   → 아무것도 없으면 목업이라 README 목업 실행법이 그대로 돌고, docs/deploy.md처럼 API 주소만 주고 빌드해도 목업이 배포되지 않는다.
// VITE_API_BASE_URL: 배포본의 API 주소. 비어 있으면 같은 출처(로컬 Vite 프록시 → uvicorn 8000).
export interface ApiEnv {
  VITE_API_MODE?: string
  VITE_API_BASE_URL?: string
}

export type ClientMode = 'mock' | 'live'

export function clientMode(env: ApiEnv = import.meta.env): ClientMode {
  const mode = env.VITE_API_MODE?.trim().toLowerCase()
  if (mode === 'live') return 'live'
  // 모르는 값은 목업으로 둔다. 화면의 "예시 데이터" 배너가 잘못 고른 것을 드러낸다.
  if (mode) return 'mock'
  return apiBaseUrl(env) ? 'live' : 'mock'
}

export const apiBaseUrl = (env: ApiEnv = import.meta.env): string => (env.VITE_API_BASE_URL ?? '').trim().replace(/\/+$/, '')

export function pickClient(env: ApiEnv = import.meta.env): AreaClient {
  return clientMode(env) === 'live' ? createHttpClient({ baseUrl: apiBaseUrl(env) }) : mockClient
}
