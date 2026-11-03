// VITE_API_MODE 값 검사. 브라우저 코드(config.ts)와 vite.config.ts가 같이 쓰므로 다른 모듈을 가져오지 않는다.
export const API_MODES = ['live', 'mock'] as const
export type ApiMode = (typeof API_MODES)[number]

// 비었으면 null(VITE_API_BASE_URL로 정한다). 대소문자·앞뒤 공백은 무시한다.
export function parseApiMode(raw: string | undefined): ApiMode | null | 'invalid' {
  const value = raw?.trim().toLowerCase()
  if (!value) return null
  return (API_MODES as readonly string[]).includes(value) ? (value as ApiMode) : 'invalid'
}

// 오타(예: lvie)면 목업이 조용히 빌드되므로, 개발 서버·빌드를 시작할 때 바로 멈춘다.
export function assertApiMode(raw: string | undefined): void {
  if (parseApiMode(raw) === 'invalid')
    throw new Error(`VITE_API_MODE="${raw}"는 알 수 없는 값입니다. live 또는 mock을 쓰거나 비워 두세요.`)
}
