import type { FacilitiesState } from '../hooks/useSafetyFacilities'
import { FACILITY_COORDINATE_NOTE, FACILITY_KINDS } from '../lib/safety'

const LABELS = { cctv: 'CCTV', bell: '안전비상벨' }

export default function FacilityLegend({ state, isSample }: { state?: FacilitiesState; isSample?: boolean }) {
  if (!state) return null
  return (
    <div className="facility-legend" role="group" aria-label="선택한 동 방범시설" aria-live="polite">
      <strong>선택한 동의 방범시설</strong>
      {state.status === 'ready' ? (
        <ul className="legend-route">
          {FACILITY_KINDS.map((kind) => {
            const points = state.data[kind]
            return (
              <li key={kind}>
                <span aria-hidden="true" className={`facility-mark facility-${kind}`} />
                {LABELS[kind]} {points === null ? '모름' : `${points.length}개소`}
              </li>
            )
          })}
        </ul>
      ) : <span>{state.status === 'loading' ? '방범시설 위치를 불러오는 중…' : '방범시설 위치를 불러오지 못했어요.'}</span>}
      <span>시설 분포 대리지표 · {isSample ? '예시 자료' : '출처 행정안전부'}</span>
      {!isSample && <span>{FACILITY_COORDINATE_NOTE}</span>}
    </div>
  )
}
