import type { Point } from '../lib/camera'
import type { BuildingSpot, DongPinSpot, MarkerLayout, Placement } from '../lib/markers'

// 지도 위 HTML 표지(동 핀·건물 핀). 배치는 lib/markers.ts의 placeMarkers가 정한다.

const pointOf = (at: Placement): Point => [at.x ?? 0, at.y ?? 0]

interface DongPinsProps {
  pins: DongPinSpot[]
  layout: MarkerLayout
  selectedId: string | null
  hoveredId: string | null
  onSelect: (admCd10: string) => void
  onHover: (admCd10: string | null) => void
  onReveal: (admCd10: string) => void
  onZoomAt: (point: Point) => void
}

// 핀은 순위 순서의 버튼이다. 단독 점은 펼칠 자리가 있으면 펼치고, 없으면 바로 동을 고른다.
// 묶음 점("외 n곳")은 누르면 그 자리로 확대해 묶인 핀을 펼친다. 숨긴 핀은 순위 목록에서 고른다.
export function DongPins({ pins, layout, selectedId, hoveredId, onSelect, onHover, onReveal, onZoomAt }: DongPinsProps) {
  return (
    <ol className="pins" aria-label="지도 핀">
      {pins
        .filter(({ area }) => !layout.hidden.has(area.adm_cd10))
        .map(({ area: a, at, label }) => {
          const selected = a.adm_cd10 === selectedId
          const collapsed = !!layout.pills && !layout.pills.has(a.adm_cd10)
          const more = layout.extra.get(a.adm_cd10) ?? 0
          // 묶음 점은 눌러서 확대해 펼치고, 묶음이 있는 알약은 누르면 그 동을 고른다(묶인 동은 확대하거나 순위 목록에서).
          const group = more ? ` 외 ${more}곳${collapsed ? ' — 눌러서 확대' : ''}` : ''
          const name = `${a.rank}위 ${a.name}${group}, ${a.rent.median_rent}만원`
          const onClick = () => {
            if (collapsed && more) onZoomAt(pointOf(at))
            else if (collapsed && !layout.cannotExpand.has(a.adm_cd10)) onReveal(a.adm_cd10)
            else onSelect(a.adm_cd10)
          }
          return (
            <li key={a.adm_cd10} className={collapsed ? 'is-dot' : undefined} style={at.style}>
              <button
                type="button"
                className={collapsed ? (more ? 'pin is-dot is-stack' : 'pin is-dot') : 'pin'}
                aria-label={name}
                aria-pressed={selected}
                data-state={selected ? 'selected' : a.adm_cd10 === hoveredId ? 'hover' : undefined}
                onClick={onClick}
                onPointerEnter={() => onHover(a.adm_cd10)}
                onPointerLeave={() => onHover(null)}
              >
                {collapsed ? (more ? `+${more}` : null) : more ? `${label} +${more}` : label}
              </button>
            </li>
          )
        })}
    </ol>
  )
}

// 건물 핀: 순위 번호 버튼. 이름은 "n위 건물명"이고 누름 상태로 고른 건물을 알린다. 키보드는 상세 목록의 행 버튼으로도 같은 일을 한다.
export function BuildingPins({ placed, selectedId, onSelect }: { placed: BuildingSpot[]; selectedId: string | null; onSelect?: (id: string) => void }) {
  if (!placed.length) return null
  return (
    <ol className="pins building-pins" aria-label="건물 핀">
      {placed.map(({ pin, at }) => (
        <li key={pin.id} style={at.style}>
          <button type="button" className="building-pin" aria-label={pin.label} aria-pressed={pin.id === selectedId} onClick={() => onSelect?.(pin.id)}>
            {pin.rank}
          </button>
        </li>
      ))}
    </ol>
  )
}
