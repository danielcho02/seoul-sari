import type { Area, Basis } from '../api/types'
import { DONG_BASIS_LABEL } from '../lib/buildings'
import { hasSafetyData } from '../lib/safety'

type Safety = Area['safety']

const BAND_LABELS: Record<NonNullable<Safety['band']>, string> = { high: '많음', medium: '보통', low: '적음' }
const countLabel = (count: number | null | undefined) => count == null ? '모름' : `${count.toLocaleString('ko-KR')}개소`

export default function SafetyInfo({ safety, basis, id, showMissing, missingLabel = "방범시설 자료 없음" }: { safety: Safety | undefined; basis?: Basis; id?: string; showMissing?: boolean; missingLabel?: string }) {
  if (!hasSafetyData(safety)) {
    return showMissing ? <span id={id} className="safety-info">{missingLabel}</span> : null
  }
  const basisLabel = basis === 'building' ? '건물 기준' : basis === 'dong' ? DONG_BASIS_LABEL : null
  return (
    <span id={id} className="safety-info">
      <span className="safety-summary">
        <strong>방범시설 {safety?.band ? BAND_LABELS[safety.band] : '모름'}</strong>
        {basisLabel && <> · {basisLabel}</>}
      </span>{' '}
      <span className="safety-counts">CCTV {countLabel(safety?.cctv_count)} · 안전비상벨 {countLabel(safety?.bell_count)}</span>{' '}
    </span>
  )
}
