import { useCallback, useEffect, useRef, useState } from 'react'
import { clientError } from '../api/envelope'
import type { ApiError, BuildingDong, BuildingMeta, BuildingRequest, RecommendBuildings } from '../api/types'

export type BuildingsState =
  | { status: 'idle' }
  | { status: 'loading' }
  // maxDeposit = 이 답을 낸 요청의 보증금 상한. 예상 월세 단계를 이유 문장과 같게 고른다.
  | { status: 'success'; dongs: BuildingDong[]; meta: BuildingMeta; maxDeposit: number }
  | { status: 'error'; error: ApiError }

interface Done {
  key: string
  attempt: number
  state: Extract<BuildingsState, { status: 'success' | 'error' }>
}

// 동 상세의 건물 후보. 결과 동 전체(request.adm_cd10s)를 한 요청에 묶어, 상세가 처음 열릴 때 한 번 부른다.
// 같은 요청(내용이 같으면 같다)은 다시 부르지 않으므로 동을 바꾸거나 상세를 닫았다 열어도 요청이 늘지 않는다(스로틀 2 rps).
// 답이 오기 전에 상세를 닫아도 요청은 이어 가고, 다시 열면 그 답을 쓴다.
// 요청이 바뀌면(새 검색·건축연도·다시 시도) 이전 응답을 버리고 진행 중인 요청을 취소한다. 목적지 좌표는 이 메모리에만 있다.
export function useBuildings(recommend: RecommendBuildings, request: BuildingRequest | null, active: boolean) {
  const key = request ? JSON.stringify(request) : null
  const [attempt, setAttempt] = useState(0)
  const [done, setDone] = useState<Done | null>(null)
  const fresh = done !== null && done.key === key && done.attempt === attempt
  const id = key === null ? null : `${attempt}:${key}`
  const inflight = useRef<{ id: string; controller: AbortController } | null>(null)

  // 요청이 바뀌거나 화면이 사라질 때만 취소한다. 상세를 닫는 것(active=false)으로는 취소하지 않는다.
  useEffect(
    () => () => {
      inflight.current?.controller.abort()
      inflight.current = null
    },
    [id],
  )
  useEffect(() => {
    if (!active || key === null || id === null || fresh || inflight.current?.id === id) return
    const controller = new AbortController()
    inflight.current = { id, controller }
    const settle = (state: Done['state']) => {
      if (controller.signal.aborted) return
      if (inflight.current?.controller === controller) inflight.current = null
      setDone({ key, attempt, state })
    }
    // key에서 다시 만든 요청을 보낸다: 내용이 같은 새 객체가 와도 효과가 다시 돌지 않는다.
    const sent = JSON.parse(key) as BuildingRequest
    recommend(sent, controller.signal).then(
      (res) =>
        settle(
          res.ok
            ? { status: 'success', dongs: res.dongs, meta: res.meta, maxDeposit: sent.budget.max_deposit }
            : { status: 'error', error: res.error },
        ),
      // 클라이언트는 실패를 결과로 돌려준다. 여기 오는 것은 취소이거나 예상 밖 예외이고, 예외 메시지는 옮기지 않는다.
      () => settle({ status: 'error', error: clientError('network') }),
    )
  }, [recommend, key, active, fresh, attempt, id])

  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  const state: BuildingsState = fresh ? done.state : active && key !== null ? { status: 'loading' } : { status: 'idle' }
  return { state, retry }
}
