import { useEffect, useState } from 'react'

// 배포본은 빌드 때 API URL을 받는다. 비어 있으면 같은 출처(로컬 Vite 프록시)로 부른다.
const API_BASE = import.meta.env.VITE_API_BASE_URL ?? ''

type Health =
  | { state: 'loading' }
  | { state: 'ok' }
  | { state: 'error'; message: string }

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : '알 수 없는 오류'
}

export default function App() {
  const [health, setHealth] = useState<Health>({ state: 'loading' })

  useEffect(() => {
    const controller = new AbortController()
    fetch(`${API_BASE}/health`, { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        const body: unknown = await res.json()
        const isOk = typeof body === 'object' && body !== null && 'status' in body && body.status === 'ok'
        if (!isOk) throw new Error('예상하지 못한 응답')
        setHealth({ state: 'ok' })
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        setHealth({ state: 'error', message: errorMessage(error) })
      })
    return () => controller.abort()
  }, [])

  return (
    <main className="shell">
      <h1>seoul-sari</h1>
      <p className="tagline">예산·통근·생활편의로 고르는 서울 동네 추천</p>
      {health.state === 'loading' && <p role="status">API 확인 중…</p>}
      {health.state === 'ok' && (
        <p role="status" className="badge badge-ok">
          API 정상
        </p>
      )}
      {health.state === 'error' && (
        <p role="alert" className="badge badge-error">
          API 연결 실패: {health.message}
        </p>
      )}
    </main>
  )
}
