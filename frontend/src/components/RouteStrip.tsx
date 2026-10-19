import type { CSSProperties } from 'react'
import type { Area, CommuteLeg, LineId } from '../api/types'
import { badgeInk, LINE_STYLES } from '../lib/lines'
import { Icon } from './Icon'

interface Props {
  commute: Area['commute']
  variant?: 'full' | 'compact'
}

// 통근 경로 한 줄 도식. full은 상세 패널(지도 경로의 글 대체), compact는 목록 행 둘째 줄(장식).
export default function RouteStrip({ commute, variant = 'full' }: Props) {
  const walkOnly = commute.mode === 'walk_only'

  if (variant === 'compact')
    return (
      <span className="route-strip is-compact" aria-hidden="true">
        {walkOnly ? (
          <span className="leg leg-walk">
            <Icon name="walk" />
            {commute.minutes}분
          </span>
        ) : (
          commute.legs.map((leg, i) => <CompactLeg key={i} leg={leg} />)
        )}
      </span>
    )

  return (
    <div className="route-strip">
      <ol className="route-legs" aria-label="경로">
        {walkOnly ? (
          <li className="leg leg-walk">
            <Icon name="walk" />
            걸어서 <span className="num">{commute.minutes}분</span>
          </li>
        ) : (
          commute.legs.map((leg, i) => <FullLeg key={i} leg={leg} />)
        )}
      </ol>
      {!walkOnly && (
        <p className="route-total num">
          {commute.minutes}분 · 환승 {commute.transfers}
        </p>
      )}
    </div>
  )
}

function FullLeg({ leg }: { leg: CommuteLeg }) {
  if (leg.mode === 'walk')
    return (
      <li className="leg leg-walk">
        <Icon name="walk" />
        <span className="sr-only">도보</span> <span className="num">{leg.minutes}분</span>
      </li>
    )
  if (leg.mode === 'transfer')
    return (
      <li className="leg leg-transfer">
        <span className="transfer-ring" aria-hidden="true" />
        환승 <span className="num">{leg.minutes}분</span>
      </li>
    )
  // --line-color: CSS가 이 구간을 노선색 막대로 그린다(--line은 구분선 토큰이라 다른 이름).
  return (
    <li className="leg leg-ride" style={{ '--line-color': LINE_STYLES[leg.line].color } as CSSProperties}>
      <LineBadge line={leg.line} />
      <span className="leg-stations">
        {leg.from_station} → {leg.to_station}
      </span>
      <span className="leg-meta muted num">
        {leg.stops}정거장 · {leg.minutes}분
      </span>
    </li>
  )
}

function CompactLeg({ leg }: { leg: CommuteLeg }) {
  if (leg.mode === 'walk')
    return (
      <span className="leg leg-walk num">
        <Icon name="walk" />
        {leg.minutes}
      </span>
    )
  if (leg.mode === 'transfer')
    return (
      <span className="leg leg-transfer">
        <span className="transfer-ring" />
      </span>
    )
  return (
    <span className="leg leg-ride num">
      <LineBadge line={leg.line} />
      {leg.stops}정거장
    </span>
  )
}

// 색만으로 노선을 가리지 않게 배지에 늘 노선 글자를 둔다. 보조기기에는 전체 이름을 읽힌다.
function LineBadge({ line }: { line: LineId }) {
  const { name, short, color } = LINE_STYLES[line]
  return (
    <span className="line-badge" style={{ background: color, color: badgeInk(color) }}>
      <span aria-hidden="true">{short}</span>
      <span className="sr-only">{name}</span>
    </span>
  )
}
