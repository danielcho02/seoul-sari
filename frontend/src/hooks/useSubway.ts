import { useEffect, useState } from 'react'
import { loadSubway, type Subway } from '../lib/subwayLayer'

export type SubwayState = { status: 'loading' } | { status: 'ready'; subway: Subway } | { status: 'failed' }

// 지하철 노선·역을 한 번 받아 둔다. 못 받으면 'failed'(지도는 노선 없이 그리고 한 줄로 알린다).
export function useSubway(): SubwayState {
  const [state, setState] = useState<SubwayState>({ status: 'loading' })
  useEffect(() => {
    let alive = true
    loadSubway().then(
      (subway) => alive && setState({ status: 'ready', subway }),
      () => alive && setState({ status: 'failed' }),
    )
    return () => {
      alive = false
    }
  }, [])
  return state
}
