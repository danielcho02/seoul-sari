import { memo, useEffect, useId, useMemo, useRef, useState, type MouseEvent, type PointerEvent, type RefObject } from 'react'
import type { Area } from '../api/types'
import { useDongMap } from '../hooks/useDongMap'
import { useMapCamera } from '../hooks/useMapCamera'
import { useReducedMotion } from '../hooks/useMotion'
import { useSubway } from '../hooks/useSubway'
import { scoreBucket } from '../lib/format'
import { placeLabels, type DongShape, type GuShape, type ProjectedMap } from '../lib/geo'
import { fitToSafeArea, focusBox, focusCodes, overlayInsets, routeFocusBox, type Box, type Insets, type MapFocus } from '../lib/mapFocus'
import type { BuildingPin } from '../lib/buildings'
import { layoutPins } from '../lib/pins'
import { drawRoute, projectSubway } from '../lib/subwayLayer'
import './SeoulMap.css'
import { RouteLayer, StationLabels, Stations, SubwayLines } from './SubwayLayers'

// 목적지 표시(검은 핀 + 이름 알약). 화면 상태로만 받고 어디에도 남기지 않는다.
export interface MapDestination {
  name: string
  lat: number
  lng: number
}

export interface MapProps {
  areas: Area[]
  selectedId: string | null
  hoveredId: string | null
  // 주지 않으면 선택한 동(없으면 서울 전체)을 보여 준다.
  focus?: MapFocus
  destination?: MapDestination | null
  dimmed?: boolean
  onSelect: (admCd10: string) => void
  onHover: (admCd10: string | null) => void
  onClear: () => void
  // 열린 동 상세의 건물 핀(S6b). 누르면 상세 목록의 그 행이 강조된다.
  buildingPins?: BuildingPin[]
  selectedBuildingId?: string | null
  onSelectBuilding?: (buildingId: string) => void
  // 위치 줄·"전체 보기"·새 검색 때 바뀐다. 바뀌면 사용자가 움직인 보기를 버리고 포커스로 다시 맞춘다.
  refocusKey?: number
}

const PIN_COUNT = 9
// 가장 많이 확대했을 때의 지도 폭(지도 좌표, 전체 약 1000). 역 단계(45)보다 조금 더 들어간다.
const MIN_VIEW_W = 30
// 가장 많이 축소했을 때: '서울' 단계 맞춤보다 이만큼 더 넓게.
const MAX_ZOOM_OUT = 1.3
const ZOOM_STEP = 1.5
const WIDE_QUERY = '(min-width: 1024px)'
const isWide = () => typeof window.matchMedia === 'function' && window.matchMedia(WIDE_QUERY).matches
const DEST_ID = 'destination'
const quantize = (n: number) => Math.exp(Math.round(Math.log(n) / 0.02) * 0.02)

// 카카오 키 없이 쓰는 기본 지도. 427개 동을 SVG로 그리고 추천 동만 점수 색(무채색 단계)을 입힌다.
// 그 위에 지하철 노선(배경)과 선택한 동의 경로(강조)를 얹는다.
export default function SeoulMap(props: MapProps) {
  const state = useDongMap()
  return (
    <div className={props.dimmed ? 'map is-dimmed' : 'map'}>
      {state.status === 'ready' && <MapCanvas {...props} map={state.map} />}
      {state.status === 'failed' && <p className="map-note">지도를 불러오지 못했습니다</p>}
    </div>
  )
}

function MapCanvas({ map, areas, selectedId, hoveredId, focus, destination, onSelect, onHover, onClear, ...b }: MapProps & { map: ProjectedMap }) {
  const frame = useRef<HTMLDivElement>(null)
  const size = useElementSize(frame)
  const sized = size.w > 0 && size.h > 0
  const clipId = useId()
  const helpId = useId()
  const reduced = useReducedMotion()
  const subwayState = useSubway()
  const subway = subwayState.status === 'ready' ? subwayState.subway : null
  const [revealed, setRevealed] = useState<string | null>(null)
  const target: MapFocus = focus ?? (selectedId ? { level: 'dong', code: selectedId } : { level: 'seoul' })

  const layer = useMemo(() => (subway ? projectSubway(subway.geo, map) : null), [subway, map])
  const selected = areas.find((a) => a.adm_cd10 === selectedId)
  const origin = selected && map.byCode.get(selected.adm_cd10)?.label
  const { lat, lng } = destination ?? {}
  const route = useMemo(() => {
    if (!subway || !layer || !selected || !origin) return null
    const end = lat !== undefined && lng !== undefined ? map.project(lng, lat) : null
    const drawn = drawRoute(subway, layer, map, selected.commute.legs, origin, end)
    // 그릴 선이 하나도 없으면(목적지를 모르는 걷기 경로 등) 경로 표시를 하지 않는다.
    return drawn.walks.length || drawn.rides.length ? drawn : null
  }, [subway, layer, map, selected, origin, lat, lng])

  // 크기를 알면 지도 위에 뜬 것들이 덮는 가장자리를 빼고 맞춘다(테스트 환경처럼 크기를 모르면 그대로).
  // 선택한 동을 볼 때는 경로 전체(목적지 포함)가 들어오게 넓힌다. 맞춤 여백은 단계마다 다르고(서울 단계는 넓게),
  // 핀 숨김·이동 한계에는 전체 여백(insets)을 쓴다.
  const wide = isWide()
  const insets = sized ? overlayInsets({ wide, panelOpen: !!selectedId }) : null
  const fitInsets = sized ? overlayInsets({ wide, panelOpen: !!selectedId, level: target.level }) : null
  const box = route && target.level === 'dong' && target.code === selectedId ? routeFocusBox(map, target.code, route.box) : focusBox(map, target)
  const whole: Box = [0, 0, map.width, map.height]
  const overview = sized ? fitToSafeArea(whole, size, overlayInsets({ wide, panelOpen: !!selectedId, level: 'seoul' })) : whole
  const { vb, moved, zoomBy } = useMapCamera({
    frame,
    target: fitInsets ? fitToSafeArea(box, size, fitInsets) : box,
    size,
    limits: { bounds: whole, minW: MIN_VIEW_W, maxW: overview[2] * MAX_ZOOM_OUT, insets: insets ?? { top: 0, right: 0, bottom: 0, left: 0 } },
    refocusKey: b.refocusKey ?? 0,
  })
  // 지도 좌표 1px의 크기(선 굵기·글자 크기를 화면 px로 맞출 때). 크기를 모르면 1.
  // 확대 중 매 프레임 바뀌지 않게 2% 단위로 끊는다(역 392개 memo가 맞도록).
  const unit = size.w && size.h ? quantize(1 / Math.min(size.w / vb[2], size.h / vb[3])) : 1
  const city = vb[2] >= map.width * CITY_ZOOM
  const scores = useMemo(() => new Map(areas.map((a) => [a.adm_cd10, a.score])), [areas])
  const bright = focusCodes(map, target)
  const highlight = [...new Set([...bright, selectedId, hoveredId])].filter((c): c is string => !!c && map.byCode.has(c))
  // 덮이는 가장자리 밖·화면 밖 핀은 빼고, 겹치는 핀은 순위가 낮은 쪽을 점으로 접는다.
  const pins = [...areas]
    .sort((a, b) => a.rank - b.rank)
    .slice(0, PIN_COUNT)
    .flatMap((a) => {
      const shape = map.byCode.get(a.adm_cd10)
      const at = shape && pinPlacement(shape.label, vb, size, insets)
      return at ? [{ area: a, at, label: `${a.rank} · ${a.rent.median_rent}만` }] : []
    })
  const dest = destination && pinPlacement(map.project(destination.lng, destination.lat), vb, size, insets)
  const pinned = new Set([selectedId, hoveredId, revealed].filter((c): c is string => !!c))
  // 목적지 알약은 늘 보이고, 결과 핀이 그 자리를 피한다.
  const expanded = insets
    ? layoutPins(
        [
          ...(dest && destination ? [{ id: DEST_ID, x: dest.x ?? 0, y: dest.y ?? 0, label: destination.name }] : []),
          ...pins.map((p) => ({ id: p.area.adm_cd10, x: p.at.x ?? 0, y: p.at.y ?? 0, label: p.label })),
        ],
        new Set([DEST_ID, ...pinned]),
      )
    : null
  const zoomed = target.level !== 'seoul' || moved

  const codeOf = (e: MouseEvent | PointerEvent) => (e.target as Element).getAttribute('data-code')
  const handleClick = (e: MouseEvent) => {
    const code = codeOf(e)
    if (code && scores.has(code)) onSelect(code)
  }
  const handleOver = (e: PointerEvent) => {
    const code = codeOf(e)
    onHover(code && scores.has(code) ? code : null)
  }

  return (
    <div
      ref={frame}
      className="map-frame"
      // 이름 붙은 영역이라 스크린 리더가 둘러보기 모드에서 범례·핀을 그대로 읽는다. 조작 안내는 설명으로 따로 둔다.
      role="region"
      aria-label="지도"
      aria-describedby={helpId}
      tabIndex={0}
    >
      <p id={helpId} className="sr-only">
        방향키로 이동, +와 −로 확대·축소. 끌거나 두 손가락으로 움직이고, 두 번 눌러 확대합니다.
      </p>
      <svg
        className={bright.length ? 'map-svg is-focused' : 'map-svg'}
        role="img"
        aria-label="서울 행정동 지도"
        viewBox={vb.join(' ')}
        preserveAspectRatio="xMidYMid meet"
      >
        {map.gus.length > 0 && (
          <defs>
            <clipPath id={clipId}>
              {map.gus.map((g) => (
                <path key={g.code} d={g.d} />
              ))}
            </clipPath>
          </defs>
        )}
        {/* 다각형은 마우스 보조 수단이다. 키보드는 아래 핀 버튼으로 같은 일을 한다. */}
        <g className="dongs" onClick={handleClick} onPointerOver={handleOver} onPointerLeave={() => onHover(null)}>
          <DongLayer shapes={map.shapes} scores={scores} />
        </g>
        <g className="dong-focus-layer" aria-hidden="true">
          {highlight.map((code) => {
            const s = map.byCode.get(code)!
            const score = scores.get(code)
            const tone = score === undefined ? '' : ` s${scoreBucket(score)}`
            return <path key={code} className={`dong-focus${tone}${code === selectedId ? ' is-selected' : ''}`} d={s.d} />
          })}
        </g>
        <GuLayer gus={map.gus} />
        {layer && <SubwayLines layer={layer} clip={map.gus.length ? clipId : null} muted={!!route} />}
        {/* 경계 바로 밖 역(광명·과천 등)도 노선처럼 잘라낸다. */}
        {layer && (
          <g clipPath={map.gus.length ? `url(#${clipId})` : undefined}>
            <Stations layer={layer} all={!city} unit={unit} />
          </g>
        )}
        {route && <RouteLayer key={selectedId} route={route} unit={unit} drawing={!reduced} />}
        {city && <GuLabels gus={map.gus} scale={1 / unit} />}
        {route && <StationLabels route={route} unit={unit} />}
      </svg>

      {dest && destination && (
        <div className="dest" style={dest.style} aria-hidden="true">
          <span className="dest-pill">{destination.name}</span>
        </div>
      )}

      {/* 핀은 순위 순서의 버튼이라 Tab으로 차례로 지나간다. 점으로 접힌 핀은 한 번 누르면 펼치고, 펼친 핀을 누르면 고른다. */}
      <ol className="pins" aria-label="지도 핀">
        {pins.map(({ area: a, at, label }) => {
          const selected = a.adm_cd10 === selectedId
          const collapsed = !!expanded && !expanded.has(a.adm_cd10)
          return (
            <li key={a.adm_cd10} className={collapsed ? 'is-dot' : undefined} style={at.style}>
              <button
                type="button"
                className={collapsed ? 'pin is-dot' : 'pin'}
                aria-label={`${a.rank}위 ${a.name}, ${a.rent.median_rent}만원`}
                aria-pressed={selected}
                data-state={selected ? 'selected' : a.adm_cd10 === hoveredId ? 'hover' : undefined}
                onClick={() => (collapsed ? setRevealed(a.adm_cd10) : onSelect(a.adm_cd10))}
                onPointerEnter={() => onHover(a.adm_cd10)}
                onPointerLeave={() => onHover(null)}
              >
                {collapsed ? null : label}
              </button>
            </li>
          )
        })}
      </ol>

      <BuildingPins pins={b.buildingPins} selectedId={b.selectedBuildingId ?? null} onSelect={b.onSelectBuilding} place={(p) => pinPlacement(map.project(p.lng, p.lat), vb, size, insets)} />

      {subwayState.status === 'failed' && <p className="map-note map-note-corner">노선도를 불러오지 못했습니다</p>}

      {zoomed && (
        <button
          type="button"
          className="map-reset"
          // 누르면 이 버튼이 사라질 수 있다(서울 단계). 초점을 지도에 남긴다.
          onClick={() => {
            frame.current?.focus()
            onClear()
          }}
        >
          전체 보기
        </button>
      )}
      {/* 끌기·두 손가락 없이 쓰는 확대·축소(WCAG 2.5.7). 이동은 방향키·더블클릭·위치 줄로도 한다. */}
      <div className="map-zoom" role="group" aria-label="확대·축소">
        <button type="button" className="icon-button" aria-label="지도 확대" onClick={() => zoomBy(ZOOM_STEP)}>
          +
        </button>
        <button type="button" className="icon-button" aria-label="지도 축소" onClick={() => zoomBy(1 / ZOOM_STEP)}>
          −
        </button>
      </div>

      {/* 점수 색은 결과가 있을 때만 뜻이 있다. 경로를 그리면 도보·지하철 표시를 더한다(노선별 색 범례는 두지 않는다). */}
      {areas.length > 0 && (
        <div className="legend" role="group" aria-label="지도 범례">
          {route && (
            <ul className="legend-route">
              <li>
                <svg className="key-walk" viewBox="0 0 20 4" aria-hidden="true">
                  <path d="M0 2H20" />
                </svg>
                도보
              </li>
              <li>
                <svg className="key-ride" viewBox="0 0 20 4" aria-hidden="true">
                  <path d="M0 2H20" />
                </svg>
                지하철
              </li>
            </ul>
          )}
          <p className="legend-score">
            <span>점수 낮음</span>
            <span className="ramp" aria-hidden="true">
              {[0, 1, 2, 3, 4].map((i) => (
                <span key={i} className={`s${i}`} />
              ))}
            </span>
            <span>높음</span>
          </p>
        </div>
      )}
    </div>
  )
}

// 건물 핀: 순위 번호 버튼. 이름은 "n위 건물명"이고 누름 상태로 고른 건물을 알린다. 키보드는 상세 목록의 행 버튼으로도 같은 일을 한다.
interface BuildingPinsProps {
  pins?: BuildingPin[]
  selectedId: string | null
  onSelect?: (buildingId: string) => void
  place: (pin: BuildingPin) => ReturnType<typeof pinPlacement>
}

function BuildingPins({ pins = [], selectedId, onSelect, place }: BuildingPinsProps) {
  const shown = pins.flatMap((pin) => {
    const at = place(pin)
    return at ? [{ pin, at }] : []
  })
  if (!shown.length) return null
  return (
    <ol className="pins building-pins" aria-label="건물 핀">
      {shown.map(({ pin, at }) => (
        <li key={pin.id} style={at.style}>
          <button
            type="button"
            className="building-pin"
            aria-label={pin.label}
            aria-pressed={pin.id === selectedId}
            onClick={() => onSelect?.(pin.id)}
          >
            {pin.rank}
          </button>
        </li>
      ))}
    </ol>
  )
}

// 427개 경로는 결과가 바뀔 때만 다시 그린다(hover·확대 때는 그대로).
const DongLayer = memo(function DongLayer({ shapes, scores }: { shapes: DongShape[]; scores: Map<string, number> }) {
  return shapes.map((s) => {
    const score = scores.get(s.code)
    return (
      <path
        key={s.code}
        className={score === undefined ? 'dong' : `dong s${scoreBucket(score)}`}
        d={s.d}
        data-code={s.code}
        data-score={score}
      />
    )
  })
})

// 구 경계선은 동 경계보다 진한 1px 선. 확대해도 늘 그린다.
const GuLayer = memo(function GuLayer({ gus }: { gus: GuShape[] }) {
  return (
    <g className="gu-layer" aria-hidden="true">
      {gus.map((g) => (
        <path key={g.code} className="gu" d={g.d} />
      ))}
    </g>
  )
})

// 서울 전체가 보일 때만 구 이름을 단다. 화면 글자 크기(12px)를 지도 단위로 바꿔 겹치는 이름은 뺀다.
const CITY_ZOOM = 0.9
const LABEL_PX = 12
function GuLabels({ gus, scale }: { gus: GuShape[]; scale: number }) {
  const size = LABEL_PX / scale
  const kept = placeLabels(
    gus.map((g) => {
      const w = g.name.length * size
      return { id: g.code, x: g.label[0] - w / 2, y: g.label[1] - size / 2, w, h: size }
    }),
  )
  return (
    <g className="gu-labels" aria-hidden="true" style={{ fontSize: size }}>
      {gus
        .filter((g) => kept.has(g.code))
        .map((g) => (
          <text key={g.code} className="gu-label" x={g.label[0]} y={g.label[1]} textAnchor="middle" dominantBaseline="central">
            {g.name}
          </text>
        ))}
    </g>
  )
}

// 핀은 SVG 밖 HTML 버튼이라 viewBox 변환을 직접 계산한다(meet: 짧은 쪽에 맞추고 가운데 정렬).
// 덮이는 가장자리나 화면 밖이면 null(보이지 않는 탭 정지를 만들지 않는다).
function pinPlacement([lx, ly]: [number, number], [x, y, w, h]: Box, size: { w: number; h: number }, insets: Insets | null) {
  if (!size.w || !size.h || !insets) return { style: { left: `${((lx - x) / w) * 100}%`, top: `${((ly - y) / h) * 100}%` } }
  const scale = Math.min(size.w / w, size.h / h)
  const px = (size.w - w * scale) / 2 + (lx - x) * scale
  const py = (size.h - h * scale) / 2 + (ly - y) * scale
  if (px < insets.left || py < insets.top || px > size.w - insets.right || py > size.h - insets.bottom) return null
  return { x: px, y: py, style: { transform: `translate(${px}px, ${py}px)` } }
}

function useElementSize(ref: RefObject<HTMLElement | null>) {
  const [size, setSize] = useState({ w: 0, h: 0 })
  useEffect(() => {
    const el = ref.current
    if (!el) return
    // 첫 그림부터 핀 자리가 맞도록 바로 한 번 잰다.
    const rect = el.getBoundingClientRect()
    setSize({ w: rect.width, h: rect.height })
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(([entry]) => setSize({ w: entry.contentRect.width, h: entry.contentRect.height }))
    ro.observe(el)
    return () => ro.disconnect()
  }, [ref])
  return size
}
