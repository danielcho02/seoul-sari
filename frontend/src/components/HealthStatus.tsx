import { useEffect, useState } from 'react'

// 배포본은 빌드 때 API URL을 받는다. 비어 있으면 같은 출처(로컬 Vite 프록시)로 부른다.
const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')
const HEALTH_TIMEOUT_MS = 10_000

type Health =
  | { state: 'loading' }
  | { state: 'ok' }
  | { state: 'error'; message: string }

function errorMessage(error: unknown): string {
  if (error instanceof DOMException && error.name === 'TimeoutError') return '응답 시간 초과'
  return error instanceof Error ? error.message : '알 수 없는 오류'
}

const STATUS_TEXT: Record<Health['state'], string> = {
  loading: 'API 확인 중…',
  ok: 'API 정상',
  error: 'API 오프라인',
}

const STATUS_CLASS: Record<Health['state'], string> = {
  loading: 'is-checking',
  ok: 'is-online',
  error: 'is-offline',
}

// S0의 /health 확인. 화면을 열 때마다 저절로 하는 확인이라 경고로 띄우지 않는다:
// 바닥글에 작은 점과 짧은 이름만, 자세한 이유는 title(마우스)과 스크린 리더용 글자에 둔다.
// 빨간색은 사용자가 한 일이 실패했을 때(결과 화면의 오류 줄)만 쓴다.
export default function HealthStatus() {
  const [health, setHealth] = useState<Health>({ state: 'loading' })

  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(HEALTH_TIMEOUT_MS)])
    fetch(`${API_BASE}/health`, { signal })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        const body: unknown = await res.json()
        const isOk = typeof body === 'object' && body !== null && 'status' in body && body.status === 'ok'
        if (!isOk) throw new Error('예상하지 못한 응답')
        setHealth({ state: 'ok' })
      })
      .catch((error: unknown) => {
        // 언마운트(StrictMode 포함)로 취소한 요청은 상태를 바꾸지 않는다.
        if (controller.signal.aborted) return
        setHealth({ state: 'error', message: errorMessage(error) })
      })
    return () => controller.abort()
  }, [])

  return (
    <div className="health">
      {/* 상태 영역은 계속 두고 글자만 바꿔야 스크린 리더가 변화를 읽는다. */}
      <p
        role="status"
        className={`health-status ${STATUS_CLASS[health.state]}`}
        title={health.state === 'error' ? `API 연결 실패: ${health.message}` : undefined}
      >
        <span className="health-dot" aria-hidden="true" />
        {STATUS_TEXT[health.state]}
        {health.state === 'error' && <span className="sr-only"> ({health.message})</span>}
      </p>
    </div>
  )
}
