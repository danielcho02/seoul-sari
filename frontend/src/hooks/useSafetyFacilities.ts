import { useEffect, useState } from 'react'
import type { AreaClient, SafetyFacilitiesData } from '../api/types'

export type FacilitiesState = { status: 'loading' | 'error' } | { status: 'ready'; data: SafetyFacilitiesData }

export function useSafetyFacilities(admCd10: string | null, getFacilities: AreaClient['getSafetyFacilities']): FacilitiesState | undefined {
  const [selected, setSelected] = useState(admCd10)
  const [state, setState] = useState<FacilitiesState>({ status: 'loading' })
  // 동이 바뀐 첫 렌더부터 이전 점과 범례를 지운다. 동일한 동을 닫았다 다시 열어도 새로 읽는다.
  if (selected !== admCd10) {
    setSelected(admCd10)
    setState({ status: 'loading' })
  }
  useEffect(() => {
    if (!admCd10) return
    const controller = new AbortController()
    const { signal } = controller
    getFacilities(admCd10, signal).then((result) => {
      if (signal.aborted) return
      if (result.ok && result.data.adm_cd10 === admCd10) setState({ status: 'ready', data: result.data })
      else setState({ status: 'error' })
    }).catch(() => {
      if (!signal.aborted) setState({ status: 'error' })
    })
    return () => controller.abort()
  }, [admCd10, getFacilities])
  return admCd10 ? state : undefined
}
