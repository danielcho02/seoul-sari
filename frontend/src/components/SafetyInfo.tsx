import type { Area, Basis } from '../api/types'
import { DONG_BASIS_LABEL } from '../lib/buildings'
import { SAFETY_PROXY_NOTE } from '../lib/safety'

type Safety = Area['safety']

const BAND_LABELS: Record<NonNullable<Safety['band']>, string> = { high: '많음', medium: '보통', low: '적음' }
const countLabel = (count: number | null | undefined) => count == null ? '모름' : `${count.toLocaleString('ko-KR')}개소`

export default function SafetyInfo({ safety, basis, id }: { safety: Safety | undefined; basis?: Basis; id?: string }) {
  const basisLabel = basis === 'building' ? '건물 기준' : basis === 'dong' ? DONG_BASIS_LABEL : null
  return (
    <span id={id} className="safety-info">
      <span className="safety-summary">
        <strong>방범시설 {safety?.band ? BAND_LABELS[safety.band] : '모름'}</strong>
        {basisLabel && <> · {basisLabel}</>}
      </span>{' '}
      <span className="safety-counts">CCTV {countLabel(safety?.cctv_count)} · 안전비상벨 {countLabel(safety?.bell_count)}</span>{' '}
      <span className="safety-proxy">{SAFETY_PROXY_NOTE}</span>
    </span>
  )
}
