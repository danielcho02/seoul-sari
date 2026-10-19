import { useEffect, useState } from 'react'
import { loadSubway, type Subway } from '../lib/subwayLayer'

// 지하철 노선·역을 한 번 받아 둔다. 못 받으면 null(지도는 노선 없이 그린다).
export function useSubway(): Subway | null {
  const [subway, setSubway] = useState<Subway | null>(null)
  useEffect(() => {
    let alive = true
    loadSubway().then(
      (s) => alive && setSubway(s),
      () => undefined,
    )
    return () => {
      alive = false
    }
  }, [])
  return subway
}
