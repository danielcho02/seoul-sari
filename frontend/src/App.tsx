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
  error: '',
}

export default function App() {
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
    <main className="shell">
      <h1>seoul-sari</h1>
      <p className="tagline">예산·통근·생활편의로 고르는 서울 동네 추천</p>
      {/* 상태 영역은 계속 두고 글자만 바꿔야 스크린 리더가 변화를 읽는다. */}
      <p role="status" className={health.state === 'ok' ? 'badge badge-ok' : undefined}>
        {STATUS_TEXT[health.state]}
      </p>
      {health.state === 'error' && (
        <p role="alert" className="badge badge-error">
          API 연결 실패: {health.message}
        </p>
      )}
    </main>
  )
}
