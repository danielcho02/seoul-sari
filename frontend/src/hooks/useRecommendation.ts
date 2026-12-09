import { useCallback, useEffect, useRef, useState } from 'react'
import { clientError } from '../api/envelope'
import type { ApiError, Area, AreaMeta, AreaRequest, ExplainAreas, RecommendAreas } from '../api/types'

export type RecommendationState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'success'; areas: Area[]; meta: AreaMeta }
  | { status: 'error'; error: ApiError }

// 요청 하나만 살아 있게 한다. 새 요청이나 언마운트 때 이전 요청을 취소하고 그 결과는 버린다.
export function useRecommendation(recommend: RecommendAreas, explainAreas?: ExplainAreas) {
  const [state, setState] = useState<RecommendationState>({ status: 'idle' })
  const [explanations, setExplanations] = useState<ReadonlyMap<string, string>>()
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
      setExplanations(undefined)
      setState({ status: 'loading' })
      recommend(request, current.signal)
        .then(async (res) => {
          if (current.signal.aborted) return
          if (!res.ok) {
            setState({ status: 'error', error: res.error })
            return
          }
          setState({ status: 'success', areas: res.areas, meta: res.meta })
          if (!explainAreas || !res.areas.length) return
          try {
            const texts = await explainAreas(res.areas, current.signal)
            if (!current.signal.aborted) setExplanations(texts)
          } catch {
            // 설명만 실패하면 추천 결과와 기존 이유 문장을 계속 표시한다.
          }
        })
        // 클라이언트는 실패를 결과로 돌려준다. 여기 오는 것은 예상 밖 예외라 연결 실패로 보이고, 예외 메시지는 옮기지 않는다.
        .catch(() => {
          if (current.signal.aborted) return
          setState({ status: 'error', error: clientError('network') })
        })
    },
    [recommend, explainAreas],
  )

  const retry = useCallback(() => {
    if (lastRequest.current) submit(lastRequest.current)
  }, [submit])

  return { state, explanations, submit, retry }
}
