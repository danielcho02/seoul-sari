import { createHttpClient } from './httpClient'
import { mockClient } from './mockClient'
import type { AreaClient } from './types'

// 빌드 때 정하는 API 설정. vite.config.ts의 envPrefix(VITE_API_)라 번들에 들어가도 되는 값만 둔다.
// VITE_API_MODE: live면 실제 API, 그 밖(비었거나 mock)은 목업. 기본이 목업이라 README 목업 실행법이 그대로 돈다.
// VITE_API_BASE_URL: 배포본의 API 주소. 비어 있으면 같은 출처(로컬 Vite 프록시 → uvicorn 8000).
export interface ApiEnv {
  VITE_API_MODE?: string
  VITE_API_BASE_URL?: string
}

export type ClientMode = 'mock' | 'live'

export const clientMode = (env: ApiEnv = import.meta.env): ClientMode =>
  env.VITE_API_MODE?.trim().toLowerCase() === 'live' ? 'live' : 'mock'

export const apiBaseUrl = (env: ApiEnv = import.meta.env): string => (env.VITE_API_BASE_URL ?? '').trim().replace(/\/+$/, '')

export function pickClient(env: ApiEnv = import.meta.env): AreaClient {
  return clientMode(env) === 'live' ? createHttpClient({ baseUrl: apiBaseUrl(env) }) : mockClient
}
