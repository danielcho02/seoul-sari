import { useEffect, useState } from 'react'
import { loadDongMap, type ProjectedMap } from '../lib/geo'

export type DongMapState = { status: 'loading' } | { status: 'ready'; map: ProjectedMap } | { status: 'failed' }

// 행정동 경계를 한 번 받아 투영한 결과. 지도·목록 실루엣·상세 패널이 같은 캐시를 쓴다.
export function useDongMap(): DongMapState {
  const [state, setState] = useState<DongMapState>({ status: 'loading' })
  useEffect(() => {
    let alive = true
    loadDongMap().then(
      (map) => alive && setState({ status: 'ready', map }),
      () => alive && setState({ status: 'failed' }),
    )
    return () => {
      alive = false
    }
  }, [])
  return state
}
