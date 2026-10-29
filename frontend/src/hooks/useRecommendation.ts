import { useCallback, useEffect, useRef, useState } from 'react'
import type { ApiError, Area, AreaMeta, AreaRequest, RecommendAreas } from '../api/types'

export type RecommendationState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'success'; areas: Area[]; meta: AreaMeta }
  | { status: 'error'; error: ApiError }

// 요청 하나만 살아 있게 한다. 새 요청이나 언마운트 때 이전 요청을 취소하고 그 결과는 버린다.
export function useRecommendation(recommend: RecommendAreas) {
  const [state, setState] = useState<RecommendationState>({ status: 'idle' })
  const controller = useRef<AbortController | null>(null)
  // 다시 시도용. 목적지 좌표는 메모리에만 있고 저장하지 않는다.
  const lastRequest = useRef<AreaRequest | null>(null)

  useEffect(() => () => controller.current?.abort(), [])

  const submit = useCallback(
    (request: AreaRequest) => {
      controller.current?.abort()
      const current = new AbortController()
      controller.current = current
      lastRequest.current = request
      setState({ status: 'loading' })
      recommend(request, current.signal)
        .then((res) => {
          if (current.signal.aborted) return
          setState(res.success ? { status: 'success', areas: res.data.areas, meta: res.meta } : { status: 'error', error: res.error })
        })
        .catch((error: unknown) => {
          if (current.signal.aborted) return
          setState({
            status: 'error',
            error: { code: 'NETWORK_ERROR', message: error instanceof Error ? error.message : '알 수 없는 오류', fields: [] },
          })
        })
    },
    [recommend],
  )

  const retry = useCallback(() => {
    if (lastRequest.current) submit(lastRequest.current)
  }, [submit])

  return { state, submit, retry }
}
