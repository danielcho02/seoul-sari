import { memo } from 'react'
import { placeLabels, type LabelBox } from '../lib/geo'
import { dropCovered } from '../lib/pins'
import { badgeInk, lineStyle } from '../lib/lines'
import type { RouteDrawing, SubwayLayer } from '../lib/subwayLayer'

// 지도 위 지하철 층. 크기는 화면 px로 정하고 unit(지도 좌표 1px 크기)을 곱해 확대와 무관하게 같은 굵기로 그린다.

// 배경 노선: 16개 노선을 얇게(1.5px) 흐리게. 경로가 있으면 더 물러난다(is-muted). 서울 밖은 잘라낸다.
export const SubwayLines = memo(function SubwayLines({ layer, clip, muted }: { layer: SubwayLayer; clip: string | null; muted: boolean }) {
  return (
    <g className={muted ? 'subway is-muted' : 'subway'} clipPath={clip ? `url(#${clip})` : undefined} aria-hidden="true">
      {layer.lines.map((l) => (
        <path key={l.id} className="line" data-line={l.id} d={l.d} stroke={l.color} />
      ))}
    </g>
  )
})

// 서울 전체에서는 환승역만, 확대하면 모든 역을 작은 흰 점(진한 테두리)으로. 392개라 확대 단계가 바뀔 때만 다시 그린다.
export const Stations = memo(function Stations({ layer, all, unit }: { layer: SubwayLayer; all: boolean; unit: number }) {
  return (
    <g className="stations" aria-hidden="true">
      {layer.stations
        .filter((s) => all || s.transfer)
        .map((s) => (
          <circle
            key={s.key}
            className={s.transfer ? 'station is-transfer' : 'station'}
            cx={s.at[0]}
            cy={s.at[1]}
            r={(s.transfer ? 3 : 2.25) * unit}
          />
        ))}
    </g>
  )
})

const BADGE_H = 16
const BADGE_CHAR = 7

// 선택한 동의 경로: 점선 도보 → 노선색 탑승 구간(어두운 테두리 위 4px) + 노선 배지 → 환승 표시 → 점선 도보.
// is-drawing이면 처음 한 번 선을 그리며 나타난다(동작 줄이기면 붙이지 않는다).
export function RouteLayer({ route, unit, drawing }: { route: RouteDrawing; unit: number; drawing: boolean }) {
  return (
    <g className={drawing ? 'route is-drawing' : 'route'} aria-hidden="true">
      {route.walks.map((d, i) => (
        <g key={`w${i}`}>
          <path className="route-walk-halo" d={d} strokeWidth={5 * unit} />
          <path className="route-walk" d={d} strokeWidth={2 * unit} strokeDasharray={`${4 * unit} ${3 * unit}`} />
        </g>
      ))}
      {route.rides.map((r, i) => (
        <g key={`r${i}`}>
          <path className="route-casing" d={r.d} strokeWidth={6 * unit} pathLength={1} />
          <path className="route-ride" d={r.d} stroke={r.color} strokeWidth={4 * unit} pathLength={1} />
        </g>
      ))}
      {route.transfers.map(([x, y], i) => (
        <circle key={`t${i}`} className="route-transfer" cx={x} cy={y} r={4.5 * unit} strokeWidth={2 * unit} />
      ))}
      <circle className="route-origin" cx={route.origin[0]} cy={route.origin[1]} r={4.5 * unit} strokeWidth={2 * unit} />
      {route.rides.map((r, i) => {
        const short = lineStyle(r.line).short
        const w = Math.max(BADGE_H, 8 + [...short].length * BADGE_CHAR) * unit
        const h = BADGE_H * unit
        return (
          <g key={`b${i}`} className="route-badge">
            <rect x={r.badgeAt[0] - w / 2} y={r.badgeAt[1] - h / 2} width={w} height={h} rx={h / 2} fill={r.color} strokeWidth={1.5 * unit} />
            <text x={r.badgeAt[0]} y={r.badgeAt[1]} fill={badgeInk(r.color)} fontSize={10 * unit} textAnchor="middle" dominantBaseline="central">
              {short}
            </text>
          </g>
        )
      })}
    </g>
  )
}

const LABEL_PX = 12

// 경로의 승차·환승·하차 역 이름. 겹치면 뒤의 것을 뺀다.
// covers: 핀·알약이 덮는 자리(지도 좌표). 그 밑의 이름표는 읽을 수 없으니 뺀다(QA Q5).
export function StationLabels({ route, unit, covers = [] }: { route: RouteDrawing; unit: number; covers?: LabelBox[] }) {
  const size = LABEL_PX * unit
  const boxes = route.labels.map((l) => {
    const w = [...l.name].length * size
    return { id: l.name, x: l.at[0] + 6 * unit, y: l.at[1] - size / 2, w, h: size }
  })
  const open = dropCovered(boxes, covers)
  const kept = new Set([...placeLabels(boxes.filter((b) => open.has(b.id)))])
  return (
    <g className="station-labels" aria-hidden="true" style={{ fontSize: size }}>
      {route.labels
        .filter((l) => kept.has(l.name))
        .map((l) => (
          <text key={l.name} className="station-label" x={l.at[0] + 6 * unit} y={l.at[1]} dominantBaseline="central">
            {l.name}
          </text>
        ))}
    </g>
  )
}
